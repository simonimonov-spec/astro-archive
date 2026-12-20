"""Automatic work of a plan, drawn as a scheme of blocks (Beta 1.3 UI, see ``flow.py``).

When the automation is on, new frames of the plan arrive by themselves (watched
folder or smart telescope, the "Внасяне" block) or are taken from a group of the
project ("Използвай"). A run then follows the arrows block by block:

* wait for the end of the night, blocks that plugins offer (their capability runs
  them with block-start, block-status and block-cancel), a tool ("Run a program");
* "if", "confirm", "filter" and "log" decide and record;
* "notify" shows a notice and "output" files the results.

Nothing is deleted; rejected frames stay in the archive marked "excluded". The
runner is advanced by ``tick()``. A checkpoint records the block before its effects.
"""
from __future__ import annotations
import errno, json, os, re, sqlite3, sys, threading, time, urllib.parse, uuid
from Backend.Plans import flow as flows
from Core.native import group_request

TICK_SECONDS = 15
HISTORY = 20
LOG = 200
DEFAULTS = dict(enabled=False)
BUSY = ('working',)                    # a plugin block is working
PAUSED = ('confirm', 'program', 'review')  # the run waits for the user


def _derived(flow):
    """The watched folder and telescope switch that the shared source watcher reads."""
    start = flows.start(flow)
    settings = start['settings'] if start and start['type'] == 'import' else {}
    source = settings.get('source')
    folder = settings.get('folder') if source == 'folder' else settings.get('cloud', {}).get('folder') if source == 'cloud' else ''
    wait = flows.find(flow, 'wait')
    return dict(telescope=source == 'telescope', watchFolder=folder or '', watchKind=settings.get('watchKind', 'folder') if source == 'folder' else 'folder',
                watchAsk=bool(settings.get('ask')), quietMinutes=wait['settings']['quietMinutes'] if wait else 0)


def validate(document):
    if not isinstance(document, dict):
        raise ValueError('Невалидни настройки на автоматизацията.')
    flow = flows.validate(document['flow']) if document.get('flow') else flows.from_legacy(document)
    # askStart: new work waits for "Start" in a notice (Beta 1.3 UI); older plans run by themselves.
    return dict(enabled=bool(document.get('enabled')), askStart=document.get('askStart') is True, flow=flow, **_derived(flow))


class Automation:
    def __init__(self, plans, capabilities, events, watcher=None, clock=time.time, editor=None, run_program=None):
        self.plans, self.capabilities, self.events, self.watcher, self.clock = plans, capabilities, events, watcher, clock
        self.editor, self.run_program = editor, run_program  # callables, so the service can create them later
        self.catalog = plans.catalog
        self.store = plans.store
        self.session = uuid.uuid4().hex
        self.lock = threading.RLock()
        self.stop_event = threading.Event()
        self.thread = None
        if watcher is not None:
            watcher.listeners.append(self.on_source)

    # Settings ---------------------------------------------------------------------------------
    def _row(self, plan):
        with self.store.db() as db:
            row = db.execute('SELECT document, state FROM plan_automation WHERE plan=?', (plan,)).fetchone()
        document = validate(dict(DEFAULTS, **(json.loads(row[0]) if row else {})))  # old settings become a scheme
        return document, json.loads(row[1]) if row else {}

    def get(self, plan):
        self.plans._load(plan)
        document, state = self._row(plan)
        return dict(settings=document, state=state, steps=self.steps())

    def steps(self):
        """Which blocks can run now (their plugins are installed and switched on)."""
        return dict(blocks=self.capabilities.blocks(),
                    quality=False, programs=[dict(id=p['id'], name=p['name']) for p in self.catalog.settings.value.get('programs', [])])

    def save(self, plan, document):
        if self.plans._load(plan).get('locked'):
            raise ValueError('Групата е заключена.')
        clean = validate(document)
        self._rule('graph',flow=clean['flow'])
        start=flows.start(clean['flow'])
        group=start['settings'].get('group') if start and start['type']=='use' else None
        if group and group not in {g['id'] for g in self.plans.groups(plan)}:
            raise ValueError('Избраната входна подгрупа липсва.')
        with self.lock:
            _, state = self._row(plan)
            if state.get('run'):
                raise ValueError('Приключи или спри изпълнението преди редакция на схемата.')
            if clean['enabled'] and not state.get('processedUntil'):
                state['processedUntil'] = self.clock()  # start with frames that arrive from now on
            busy = state.get('status') in BUSY + PAUSED
            if not clean['enabled'] and not busy:
                state['status'] = 'off'
            elif clean['enabled'] and state.get('status') in (None, 'off'):
                state['status'] = 'waiting'
            self._write(plan, clean, state)
        self._sync_watch(plan, clean)
        return self.get(plan)

    def _write(self, plan, document, state):
        with self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute("SELECT 1 FROM plans WHERE id=? AND coalesce(json_extract(document,'$.locked'),0)=0",(plan,)).fetchone():
                raise ValueError('Групата липсва или е заключена.')
            db.execute('INSERT OR REPLACE INTO plan_automation VALUES(?,?,?)',
                       (plan, json.dumps({k: document[k] for k in ('enabled', 'askStart', 'flow')}, ensure_ascii=False), json.dumps(state, ensure_ascii=False)))
        self.events.emit('plans.automation', id=plan, status=state.get('status'), progress=self._progress(document, state))

    @staticmethod
    def _progress(document, state):
        """Share of the scheme already passed in the current run (0–100), for the bar in Plans."""
        run, blocks = state.get('run'), document['flow']['blocks']
        if not run or not blocks:
            return 100 if state.get('status') == 'done' else 0
        return round(100 * len(run.get('passed', [])) / len(blocks))

    def _sync_watch(self, plan, document):
        """The plan's watched folder lives in the shared list of watched folders."""
        settings = self.catalog.settings
        with settings.lock:
            watch = [w for w in settings.value.get('watchFolders', []) if w.get('id') != 'plan-' + plan]
            if document.get('watchFolder'):
                watch.append(dict(id='plan-' + plan, path=document['watchFolder'], kind=document['watchKind'], enabled=document['enabled'], archiveId=None, ask=document.get('watchAsk', False)))
            settings.value['watchFolders'] = watch[:12]
            settings.save()

    def remove(self, plan):
        with self.store.db() as db:
            db.execute('DELETE FROM plan_automation WHERE plan=?', (plan,))
        self._sync_watch(plan, dict(DEFAULTS))

    # Control ---------------------------------------------------------------------------------
    def run_now(self, plan, confirmed=False):
        with self.lock:
            if not self.plans.accepting(plan):
                raise ValueError('Групата е на пауза, приключена, фиксирана или заключена.')
            document, state = self._row(plan)
            stale = state.get('owner')!=self.session
            if stale and state.get('recoverable') and state.get('status') in ('working','review'):
                self.tick_plan(plan)
                document,state=self._row(plan)
                if not state.get('run'):
                    return self.get(plan)
            elif state.get('status') in ('running','rating','stacking') or (stale and state.get('status') in ('working','review')):
                self._interrupted(plan,document,state)
                document, state = self._row(plan)
            if state.get('run'):
                if state.get('status') in ('error','checkpoint','suspended','pluginPaused','programPaused'):
                    return self.retry(plan,confirmed=confirmed)
                raise ValueError('Автоматизацията вече работи или чака отговор.')
            if state.get('status') in BUSY + PAUSED:
                raise ValueError('Автоматизацията вече работи по този план.')
            if state.get('interrupted'):
                raise ValueError('Липсва контролна точка от старата версия. Спри изпълнението, преди да започнеш ново.')
            state.update(runNow=True,status='waiting')
            state.pop('interrupted',None)
            self._write(plan, document, state)
            self.tick_plan(plan)
        return self.get(plan)

    def answer(self, plan, accept):
        """The user answered a paused block: "confirm", "send to program" or a stack review."""
        with self.lock:
            if not self.plans.accepting(plan):
                raise ValueError('Първо активирай и отключи групата.')
            document, state = self._row(plan)
            if state.get('status') not in ('confirm', 'program') or not state.get('run'):
                raise ValueError('Няма въпрос, който чака отговор.')  # a plugin block is answered in its own tool
            block = self._block(document, state['run']['at'])
            if block and flows.BLOCKS[block['type']][0] == 'input':  # "start the new work?"
                if not accept:
                    state['declined'] = state.pop('run')['until']
                    state.update(status='waiting', message='Отложено до нови файлове.')
                    self._write(plan, document, state)
                    return self.get(plan)
                self._advance(plan,document,state,block,text='Потвърден старт')
                self.tick_plan(plan)
                return self.get(plan)
            if state['status'] == 'confirm':
                port = 'yes' if accept else 'no'
            elif accept:
                port = 'out'
            else:
                return self._finish(plan, document, state, 'off', 'Спряно от теб.') or self.get(plan)
            self._advance(plan,document,state,block,port,text='Потвърдено' if accept else 'Отказано')
            self.tick_plan(plan)
        return self.get(plan)

    def stop(self, plan):
        """Switch off; a working plugin block is asked to stop (it may finish its own part)."""
        with self.lock:
            document, state = self._row(plan)
            ticket, capability = state.get('ticket'), state.get('capability')
            document['enabled'] = False
            if state.get('status') in ('program','programPaused'):
                state.update(status='programPaused',message='Схемата е на пауза. Външната програма може да остане отворена.')
                self._write(plan,document,state)
                self._sync_watch(plan,document)
                return self.get(plan)
            if ticket and capability and state.get('recoverable'):
                self.capabilities.call(capability,dict(operation='block-cancel',ticket=ticket))
                state.update(status='pluginPaused',retryAt=None,message='Схемата е на пауза. Готовите части са запазени.')
                self._write(plan,document,state)
                self._sync_watch(plan,document)
                return self.get(plan)
            if ticket and capability and state.get('owner')==self.session:
                try:
                    self.capabilities.call(capability, dict(operation='block-cancel', ticket=ticket))
                except Exception:
                    pass
            document['enabled'] = False
            state.pop('interrupted',None)
            self._finish(plan, document, state, 'off', 'Спряно от теб.')
            self._sync_watch(plan, document)
            return self.get(plan)

    def start(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self._loop, name='AstroArchive-automation', daemon=True)
            self.thread.start()

    def shutdown(self):
        self.stop_event.set()

    def _loop(self):
        while not self.stop_event.wait(TICK_SECONDS):
            try:
                self.tick()
            except Exception:
                pass

    # Runner ---------------------------------------------------------------------------------------
    def tick(self):
        with self.store.db() as db:
            plans = [r[0] for r in db.execute("""SELECT plan FROM plan_automation UNION
                SELECT id FROM plans WHERE json_extract(document,'$.type')='auto'
                AND json_extract(document,'$.status')='active'
                AND json_extract(document,'$.end.kind')!='never'
                AND json_extract(document,'$.snapshotAt') IS NULL""")]
        for plan in plans:
            try:
                self.tick_plan(plan)
            except ValueError:
                continue
        self.plans.remind_tasks()

    def tick_plan(self, plan):
        with self.lock:
            document, state = self._row(plan)
            action=self._rule('tick',group=self.plans.automation_group(plan),status=state.get('status'),
                              manual=bool(state.get('runNow')),stale=state.get('owner')!=self.session,
                              recoverable=bool(state.get('recoverable')),
                              retryDue=bool(state.get('run') and state.get('retryAt') is not None
                                            and state['retryAt']<=self.clock()))
            if action=='idle':
                if state.get('status')=='error' and not state.get('run') and self.plans.accepting(plan):
                    self.plans.check_end(plan)
                return None
            try:
                if action=='interrupted':
                    return self._interrupted(plan,document,state)
                if action=='reattach':
                    return self._working(plan,document,state)
                if action=='poll':
                    return self._working(plan, document, state)
                if action=='resume':
                    return self._resume(plan,document,state)
                if action=='retry':
                    if self._recovery(document,state)['uncertain']:
                        return self._save_failure(plan,document,state,'Резултатът не може да бъде потвърден след рестарта.')
                    return self._retry(plan,document,state)
                if self.plans.check_end(plan):
                    return None
                if document['enabled'] or state.get('runNow'):
                    return self._waiting(plan, document, state)
            except Exception as error:
                self._failed(plan,error)

    def _rule(self,op,**payload):
        return group_request(self.catalog.settings.core,automation=dict(op=op,**payload))

    def _next(self,document,block,port='out'):
        ident=self._rule('route',links=document['flow']['links'],**{'from':block,'port':port})
        return self._block(document,ident)

    def _interrupted(self,plan,document,state):
        if not state.get('run'):
            state['interrupted']=True
            return self._finish(plan,document,state,'error','Старото изпълнение няма контролна точка.')
        return self._save_failure(plan,document,state,'Изпълнението е прекъснато.',transient=True)

    def _recovery(self,document,state,transient=False):
        run=state['run']
        return self._rule('recover',run={k:run.get(k) for k in ('at','phase','passed') if k in run},
                          block=self._block(document,run.get('at')),attempts=run.get('retries',0),
                          transient=transient,liveTicket=bool(state.get('ticket') and state.get('capability')
                                                             and state.get('owner')==self.session))

    def _failed(self,plan,error):
        # Read the committed state. A handler can have changed its in-memory run before failing.
        document,state=self._row(plan)
        transient=isinstance(error,TimeoutError) or (isinstance(error,OSError) and (
            error.errno in (errno.EAGAIN,errno.EBUSY,errno.ETIMEDOUT)
            or getattr(error,'winerror',None) in (32,33,121)))
        transient |= isinstance(error,sqlite3.OperationalError) and 'locked' in str(error).lower()
        if state.get('run'):
            self._save_failure(plan,document,state,str(error),transient=transient)
        else:
            self._finish(plan,document,state,'error',str(error))

    def _save_failure(self,plan,document,state,message,transient=False):
        block=self._block(document,state['run'].get('at'))
        title=(block['name'] or block['type']) if block else 'Завършване'
        try:
            recovery=self._recovery(document,state,transient)
        except ValueError:
            recovery=dict(uncertain=True,poll=False,markDone=False,delay=None,invalid=True)
        delay=recovery.pop('delay')
        text=f'{title} · {message}'[:500]
        self._log(state,None,text)
        if delay is not None:
            text+=f' Следващ опит след {delay} сек.'
        elif recovery['uncertain']:
            text+=' Провери резултата на тази стъпка.'
        state.update(status='error',message=text,recovery=recovery,
                     retryAt=None if delay is None else self.clock()+delay)
        self._write(plan,document,state)
        self._notify(plan,document,'error',text)
        self.events.emit('plans.notify',id=plan,text=text,kind='error')

    def retry(self,plan,confirmed=False,mark_done=False):
        with self.lock:
            if not self.plans.accepting(plan):
                raise ValueError('Първо активирай и отключи групата.')
            document,state=self._row(plan)
            if state.get('status') not in ('error','checkpoint','suspended','pluginPaused','programPaused') or not state.get('run'):
                raise ValueError('Няма изпълнение за възобновяване.')
            if state['status']=='programPaused':
                state.update(status='program',message='Продължи, когато приключиш във външната програма.')
                self._write(plan,document,state)
                return self.get(plan)
            if state.get('recoverable') and state.get('ticket') and state['status'] in ('pluginPaused','error'):
                self.capabilities.call(state['capability'],dict(operation='block-resume',ticket=state['ticket']))
                state.update(status='working',owner=self.session,retryAt=None)
                state.pop('recovery',None)
                self._write(plan,document,state)
                return self.get(plan)
            recovery=self._recovery(document,state)
            if mark_done and (not recovery['markDone'] or confirmed is not True):
                raise ValueError('Тази стъпка не може да се отбележи като завършена.')
            if recovery['uncertain'] and confirmed is not True:
                raise ValueError('Провери резултата и потвърди повторението само на текущата стъпка.')
            try:
                self._retry(plan,document,state,mark_done)
            except Exception as error:
                self._failed(plan,error)
        return self.get(plan)

    def _retry(self,plan,document,state,mark_done=False):
        recovery=self._recovery(document,state)
        run=state['run']
        run['retries']=run.get('retries',0)+1
        state.pop('retryAt',None)
        state.pop('recovery',None)
        if mark_done:
            self._advance(plan,document,state,self._block(document,run['at']),text='Завършено след ръчна проверка')
        elif recovery['poll']:
            self._write(plan,document,state)
            return self._working(plan,document,state)
        else:
            for key in ('ticket','capability','blockName'):
                state.pop(key,None)
            state['status']='checkpoint'
            run['phase']='ready'
            self._write(plan,document,state)
        return self._resume(plan,document,state)

    def _resume(self,plan,document,state):
        self._recovery(document,state)
        return self._goto(plan,document,state,self._block(document,state['run'].get('at')))

    def _new_frames(self, plan, since, scope=None):
        rows, offset = [], 0
        scope = scope or dict(self.plans._scope(self.plans._load(plan)), category=['frame'])
        while True:
            page = self.catalog.search.search(dict(scope, since=since), [['added', 'asc']], 1000, offset)
            if page['total']>20000:
                raise ValueError('Автоматизацията обработва до 20 000 файла наведнъж. Стесни входната група.')
            rows += page['rows']
            offset += 1000
            if offset >= page['total']:
                return rows

    def _input(self, plan, document, since, everything=False):
        """Files for a new run: new frames of the plan, or a group of the project ("Използвай").
        "Run now" with "Използвай" takes the whole group, also files added before."""
        start = flows.start(document['flow'])
        if start and start['type'] == 'use':
            since = 0 if everything else since
            settings, loaded = start['settings'], self.plans._load(plan)
            group = settings['group'] or loaded.get('materials') or None
            scope = dict(self.plans._scope(loaded, group), **({'category': [settings['category']]} if settings['category'] else {}))
            return start, [r for r in self._new_frames(plan, since, scope) if r['added'] > since]
        rows = [r for r in self._new_frames(plan, since) if r['added'] > since]  # strictly newer than the last run
        materials = self.plans._load(plan).get('materials')
        if rows and materials:  # everything brought in lands in the project's materials group
            try:
                self.plans.add_items(plan, [dict(source='files', id=r['id']) for r in rows], materials)
            except ValueError:
                pass
        return start, rows

    def _waiting(self, plan, document, state):
        self._rule('graph',flow=document['flow'])
        since = state.get('processedUntil') or 0
        start, rows = self._input(plan, document, since, bool(state.get('runNow')))
        newest = max((r['added'] for r in rows),default=None)
        trigger = self._rule('trigger',newest=newest,now=self.clock(),quiet=document['quietMinutes']*60,
                             declined=state.get('declined'),ask=bool(document['askStart'] and start),
                             manual=bool(state.get('runNow')))
        action = trigger['action']
        if action=='empty' or not start:
            if state.get('status')=='waiting' and state.get('message')=='Чака нови кадри.' and not state.get('runNow'):
                return None
            state.update(status='waiting', message='Чака нови кадри.', runNow=False)
            return self._write(plan, document, state)
        if action=='quiet':
            minutes = trigger['minutes']
            state.update(status='waiting', message=f'{len(rows)} нови кадъра. Стартира след {minutes} мин. без нови кадри.')
            return self._write(plan, document, state)
        if action=='declined':
            state.update(status='waiting', message='Отложено до нови файлове.')
            return self._write(plan, document, state)
        state.update(status='running',owner=self.session,runNow=False,log=[], run=dict(started=self.clock(), ids=[r['id'] for r in rows], until=newest,
                     nights={r['id']: r['night'] or '' for r in rows}, excluded=[], stacks=[], passed=[], at=None))
        if action=='confirm':
            # "There is work": the run waits at its input until the user starts it.
            state['run']['at'] = start['id']
            state.update(status='confirm', message=f'Има нова работа: {len(rows)} файла. Да започна ли?')
            self._write(plan,document,state)
            self.events.emit('plans.notify', id=plan, text=state['message'], kind='question')
            return None
        state['runNow'] = False
        self._advance(plan,document,state,start,text=f'{len(rows)} файла')
        return self._resume(plan,document,state)

    # Blocks ---------------------------------------------------------------------------------------
    @staticmethod
    def _block(document, ident):
        return next((b for b in document['flow']['blocks'] if b['id'] == ident), None)

    def _log(self, state, block, text):
        run = state.get('run') or {}
        if block:
            run.setdefault('passed', []).append(block['id'])
        state['log'] = (state.get('log', []) + [dict(at=self.clock(), block=(block or {}).get('name') or (block or {}).get('type', ''), text=text)])[-LOG:]

    def _kept(self, state):
        run = state['run']
        excluded = set(run['excluded'])
        return [i for i in run['ids'] if i not in excluded]

    def _advance(self,plan,document,state,block,port='out',text=''):
        run=state['run']
        self._log(state,block,text)
        following=self._next(document,block['id'],port)
        run.update(at=following['id'] if following else None,phase='ready',retries=0)
        state.update(status='checkpoint',owner=self.session)
        for key in ('retryAt','recovery','interrupted'):
            state.pop(key,None)
        self._write(plan,document,state)
        return following

    def _goto(self, plan, document, state, block):
        """Run blocks one after another until one has to wait or the scheme ends."""
        for _ in range(len(document['flow']['blocks']) + 1):
            if block is None:
                run = state['run']
                return self._finish(plan, document, state, 'done', ' '.join([f'Готово: {len(run["ids"])} файла, отхвърлени {len(run["excluded"])}, стакове {len(run["stacks"])}.'] + run.get('skipped', [])))
            if not self.plans.accepting(plan):
                state.update(status='suspended',message='Групата е на пауза.')
                return self._write(plan,document,state)
            self._recovery(document,state)
            state['run']['phase']='dispatch'
            state.update(status='running',owner=self.session)
            self._write(plan,document,state)
            port = getattr(self, '_do_' + block['type'])(plan, document, state, block)
            if port is None:  # the block waits (plugin, answer, review)
                self._write(plan,document,state)
                if state['status'] in ('confirm','program'):
                    self.events.emit('plans.notify',id=plan,text=state['message'],kind='question')
                return None
            block=self._advance(plan,document,state,block,port,state.pop('note',''))
        raise RuntimeError('Схемата се върти в кръг.')

    def _do_import(self, plan, document, state, block):
        return 'out'

    _do_use = _do_import

    def _do_wait(self, plan, document, state, block):
        return 'out'  # the quiet period is checked before the run starts

    def _do_log(self, plan, document, state, block):
        self.catalog.store.history('plan.flow', plan=plan, log=state.get('log', [])[-50:])
        return 'out'

    def _do_quality(self, plan, document, state, block):
        return self._skip(state, 'Вградената оценка идва с общата функция; блокът е пропуснат.')

    @staticmethod
    def _skip(state, text):
        state['run'].setdefault('skipped', []).append(text)
        state['note'] = text
        return 'out'

    # Plugin blocks ----------------------------------------------------------------------------
    def _provider(self, key):
        """The capability behind a plugin block: "capability" or "role:<role>"."""
        blocks = self.capabilities.blocks()
        if key.startswith('role:'):
            return next((b for b in blocks if b['role'] == key[5:]), None)
        return next((b for b in blocks if b['id'] == key), None)

    def _do_plugin(self, plan, document, state, block):
        provider = self._provider(block['settings']['block'])
        if not provider:
            return self._skip(state, f'Плъгинът на блока „{block["name"] or "плъгин"}“ не е включен; блокът е пропуснат.')
        kept = self._kept(state)
        if not kept:
            state['note'] = 'няма файлове'
            return 'out'
        values = {s['key']: block['settings']['values'].get(s['key'], s['default']) for s in provider['settings']}
        started = self.capabilities.call(provider['id'], dict(operation='block-start', ids=kept, settings=values,
                                                              nights={i: state['run']['nights'].get(i, '') for i in kept}))
        state.update(status='working', ticket=started.get('ticket'), capability=provider['id'], blockName=provider['name'],
                     recoverable=started.get('recoverable') is True,
                     message=str(started.get('message') or provider['name'] + '…')[:300])
        return None

    def _working(self, plan, document, state):
        block = self._block(document, state['run']['at'])
        status = self.capabilities.call(state['capability'], dict(operation='block-status', ticket=state.get('ticket')))
        message = str(status.get('message') or '')[:300]
        reattached=state.get('owner')!=self.session
        state['owner']=self.session
        if status.get('state')=='paused' and state.get('recoverable'):
            state.update(status='pluginPaused',message=message,retryAt=None)
            return self._write(plan,document,state)
        if status.get('state') == 'running':
            state.update(status='working', message=message or state.get('message', ''))
            return self._write(plan, document, state)
        if status.get('state') == 'review':  # the plugin waits for the user in its own tool
            if reattached or state.get('status') != 'review' or state.get('message') != message:
                state.update(status='review', message=message or 'Чака преглед в инструмента на плъгина.')
                self._write(plan, document, state)
            return None
        if status.get('state') != 'done':
            if not state.get('recoverable'):
                for key in ('ticket','capability','blockName'):
                    state.pop(key,None)
            self._write(plan,document,state)
            raise RuntimeError(message or 'Блокът на плъгина не завърши.')
        run = state['run']
        known = set(run['ids'])
        excluded = [i for i in status.get('exclude') or [] if i in known and i not in run['excluded']]
        if excluded:
            self.catalog.decide(excluded, 'excluded')  # marked "excluded", never deleted
            run['excluded'] += excluded
        run['stacks'] += [i for i in (status.get('stacks') or [])[:1000] if isinstance(i, str) and 0 < len(i) <= 128]
        name = state.pop('blockName', '')
        for key in ('ticket', 'capability','recoverable'):
            state.pop(key, None)
        self._advance(plan,document,state,dict(block,name=block['name'] or name),
                      text=message or f'отхвърлени {len(excluded)}')
        return self._resume(plan,document,state)

    def _do_filter(self, plan, document, state, block):
        field, value = block['settings']['field'], block['settings']['value']
        if not value:
            return 'out'
        kept = self._kept(state)
        query = dict(ids=kept, **{field: float(value) if field.startswith('exposure') else value})
        with self.store.db() as db:
            found = {ident for _,ident,_ in self.catalog.search.group_links(db,query,len(kept))}
        dropped = [i for i in kept if i not in found]
        state['run']['excluded'] += dropped  # out of this run only; the archive is not changed
        state['note'] = f'махнати {len(dropped)}'
        return 'out'

    def _do_if(self, plan, document, state, block):
        run, settings = state['run'], block['settings']
        return self._rule('condition',kind=settings['kind'],threshold=settings['value'],
                          total=len(run['ids']),excluded=len(set(run['excluded'])))

    def _do_confirm(self, plan, document, state, block):
        state.update(status='confirm', message=block['settings']['text'] or 'Продължи?')
        return None

    def _do_notify(self, plan, document, state, block):
        for item in block['settings']['items']:
            if item['when'] == 'reached':
                self.events.emit('plans.notify', id=plan, text=item['text'], kind='notice')
        return 'out'

    def _notify(self, plan, document, when, detail=''):
        """"Notify" blocks that ask for the end or for errors of a run."""
        for block in document['flow']['blocks']:
            if block['type'] == 'notify':
                for item in block['settings']['items']:
                    if item['when'] == when:
                        self.events.emit('plans.notify', id=plan, text=item['text'] + (f' {detail}' if detail else ''), kind=when)

    def _results(self, state):
        return state['run']['stacks'] or self._kept(state)

    def _do_tool(self, plan, document, state, block):
        """Run a program with the results; the run waits until the user presses "Continue"."""
        programs = self.catalog.settings.value.get('programs', [])
        program = next((p for p in programs if p['id'] == block['settings']['program']), None)
        if not program:
            raise RuntimeError('Избери програма в блока „Инструмент“.')
        if not self.run_program:
            raise RuntimeError('Пускането на програми не е достъпно.')
        self.run_program(program['id'], self._results(state))
        state.update(status='program', message=f'Пусната е {program["name"]}. Натисни „Продължи“, когато програмата е готова.')
        return None

    def _do_output(self, plan, document, state, block):
        settings, results = block['settings'], self._results(state)
        group = self._results_group(plan, block)
        known = [i for i in results if re.fullmatch(r'[0-9a-f]{32}', str(i))]  # archive files only
        if known and group:
            self.plans.add_items(plan, [dict(source='files', id=i) for i in known], group)
        target = settings['target']
        if target == 'archive' and settings['folder'] and results and self.editor:
            self._place(results, settings['folder'])
        elif target in ('folder', 'cloud'):
            if target == 'cloud' and settings['provider'] != 'folder':
                raise RuntimeError('Директната връзка с облака още не е готова. Избери синхронизирана папка.')
            if not settings['folder']:
                raise RuntimeError('Избери папка в блока „Изход“.')
            self.plans.export(plan, settings['folder'], threading.Event(), lambda *a: None, [dict(source='files', id=i) for i in results])
        elif target == 'email':
            self._email(plan, settings, len(results))
        state['note'] = f'резултати {len(results)}'
        return 'out'

    def _results_group(self, plan, block):
        """Every output keeps its results in a group of the project, seen from the archive too."""
        return self.plans.results_group(plan, 'Резултати' + (f' · {block["name"]}' if block['name'] else ''))

    def _place(self, ids, folder):
        """Move the results into a folder of their archive; the archive sorts them below it."""
        rows = self.catalog.search.search(dict(ids=ids), limit=max(1, len(ids)))['rows']
        editor = self.editor()
        by_archive = {}
        for row in rows:
            by_archive.setdefault(row['archive'], []).append(row['relative'])
        target = '/'.join(part for part in re.split(r'[\\/]', folder) if part)
        for archive, relatives in by_archive.items():
            # Missing folders are made level by level, with the same name checks as "Нова папка".
            current = ''
            for part in target.split('/'):
                try:
                    editor.local_path(archive, f'{current}/{part}'.strip('/'))
                except FileNotFoundError:
                    editor.create_folder(archive, current, part)
                current = f'{current}/{part}'.strip('/')
            preview = editor.move_preview(archive, relatives, archive, target)
            editor.commit(preview['token'], threading.Event(), lambda *a: None, True)

    def _email(self, plan, settings, count):
        """Open a ready letter in the mail program; the user presses Send there."""
        if not settings['to']:
            raise RuntimeError('Въведи получател в блока „Изход“.')
        name = self.plans._load(plan)['name']
        fill = lambda text: text.replace('{project}', name).replace('{count}', str(count))
        query = urllib.parse.urlencode(dict(subject=fill(settings['subject'] or '{project}'), body=fill(settings['body'] or 'Готово: {count} файла.')), quote_via=urllib.parse.quote)
        url = f'mailto:{urllib.parse.quote(settings["to"], safe="@,")}?{query}'
        if sys.platform == 'win32':
            os.startfile(url)  # noqa: S606 - opens the user's own mail program
        self.events.emit('plans.notify', id=plan, text='Писмото е отворено в пощенската програма.', kind='notice')

    def _finish(self, plan, document, state, status, message):
        run = state.pop('run', None)
        state.pop('ticket', None)
        state.pop('capability',None)
        state.pop('blockName',None)
        state.pop('recoverable',None)
        state.pop('retryAt',None)
        state.pop('recovery',None)
        if run and status == 'done':
            state['processedUntil'] = max(state.get('processedUntil') or 0, run['until'])
        entry = dict(finished=self.clock(), status=status, message=message)
        if run:
            entry.update(started=run['started'], frames=len(run['ids']), excluded=len(run['excluded']), stacks=len(run.get('stacks') or []))
        state['history'] = ([entry] + state.get('history', []))[:HISTORY]
        state.update(status=status if status != 'done' or not document['enabled'] else 'waiting', message=message, lastRun=self.clock(), runNow=False)
        if status == 'done':
            state['ready'] = True  # Plans shows a green dot until the project is opened
        self._write(plan, document, state)
        if status in ('done','error'):
            self._notify(plan,document,status,message if status=='error' else '')
        if run and status in ('done', 'error'):
            self.events.emit('plans.notify', id=plan, text=message, kind=status)
        if run:
            try:
                self.catalog.store.history('plan.automation', plan=plan, status=status, message=message)
            except sqlite3.Error:
                pass  # The committed run already contains its history entry.

    def states(self):
        """Status, progress and "ready" of every automated project, for the list in Plans."""
        with self.store.db() as db:
            rows = db.execute('SELECT plan FROM plan_automation').fetchall()
        result = {}
        for (plan,) in rows:
            document, state = self._row(plan)
            result[plan] = dict(status=state.get('status', 'off'), message=state.get('message', ''), progress=self._progress(document, state),
                                ready=bool(state.get('ready')), at=(state.get('run') or {}).get('at'))
        return result

    def seen(self, plan):
        """The project was opened: its result is no longer new."""
        with self.lock:
            document, state = self._row(plan)
            if state.pop('ready', None):
                self._write(plan, document, state)
        return dict(seen=True)

    # Sources ---------------------------------------------------------------------------------------
    def on_source(self, item):
        """A smart telescope was connected: import options for the first plan that asks for it
        (only FITS frames or everything; clean the card afterwards), or None."""
        with self.store.db() as db:
            rows = db.execute('SELECT plan, document FROM plan_automation').fetchall()
        for plan, raw in rows:
            if not self.plans.accepting(plan):
                continue
            document = validate(json.loads(raw))
            start = flows.start(document['flow'])
            scope = start['settings'].get('telescope', {}) if start and start['type'] == 'import' else {}
            # The model is enough to recognise the telescope ("Seestar S50" in "Seestar S50 (E:)"); the brand only without a model.
            name = (scope.get('model') or scope.get('brand') or '').lower()
            label = str(item.get('label') or item.get('kind') or '').lower()
            if document['enabled'] and document['telescope'] and (not name or name in label) and (not scope.get('device') or scope['device'] == item.get('path')):
                try:
                    self._rule('graph',flow=document['flow'])
                except ValueError:
                    continue
                return dict(preset='frames' if scope.get('fitsOnly', True) else 'materials', clean=bool(scope.get('deleteAfter')))
        return None
