"""Automatic work of a plan, drawn as a scheme of blocks (Beta 1.3 UI, see ``flow.py``).

When the automation is on, new frames of the plan arrive by themselves (watched
folder or smart telescope, the "Внасяне" block) or are taken from a group of the
project ("Използвай"). A run then follows the arrows block by block:

* wait for the end of the night, AI rating (plugin ``inspector.quality.v1``) and
  Siril stacking (plugin ``processing.siril.auto.v1``), sending to a program;
* "if", "confirm", "filter" and "log" decide and record;
* "notify" shows a notice and "output" files the results.

Nothing is deleted; rejected frames stay in the archive marked "excluded". The
runner is a state machine advanced by ``tick()``, so a long step never blocks
the program and a restart continues at the block where it stopped.
"""
from __future__ import annotations
import json, math, os, re, sys, threading, time, urllib.parse
from Backend.Plans import flow as flows

AI = 'inspector.quality.v1'
SIRIL = 'processing.siril.auto.v1'
TICK_SECONDS = 15
HISTORY = 20
LOG = 200
DEFAULTS = dict(enabled=False)
BUSY = ('rating', 'stacking')          # a plugin is working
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


def worst(scores, nights, percent):
    """IDs of the worst ``percent`` per night; frames without a score are kept."""
    by_night = {}
    for ident, value in scores.items():
        if value is not None:
            by_night.setdefault(nights.get(ident, ''), []).append((value, ident))
    removed = []
    for rated in by_night.values():
        rated.sort()
        removed += [ident for _, ident in rated[:math.floor(len(rated) * percent / 100)]]
    return removed


class Automation:
    def __init__(self, plans, capabilities, events, watcher=None, clock=time.time, editor=None, open_program=None):
        self.plans, self.capabilities, self.events, self.watcher, self.clock = plans, capabilities, events, watcher, clock
        self.editor, self.open_program = editor, open_program  # callables, so the service can create them later
        self.catalog = plans.catalog
        self.store = plans.store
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
        return dict(ai=self.capabilities.has(AI), siril=self.capabilities.has(SIRIL),
                    quality=False, programs=[dict(id=p['id'], name=p['name']) for p in self.catalog.settings.value.get('programs', [])])

    def save(self, plan, document):
        self.plans._load(plan)
        clean = validate(document)
        with self.lock:
            _, state = self._row(plan)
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
    def run_now(self, plan):
        document, state = self._row(plan)
        if state.get('status') in BUSY + PAUSED:
            raise ValueError('Автоматизацията вече работи по този план.')
        state['runNow'] = True
        if state.get('status') in (None, 'off', 'error', 'done'):
            state['status'] = 'waiting'
        self._write(plan, document, state)
        self.tick_plan(plan)
        return self.get(plan)

    def answer(self, plan, accept):
        """The user answered a paused block: "confirm", "send to program" or a stack review."""
        with self.lock:
            document, state = self._row(plan)
            if state.get('status') not in ('confirm', 'program') or not state.get('run'):
                raise ValueError('Няма въпрос, който чака отговор.')  # stacks are approved in Preparation → Siril
            block = self._block(document, state['run']['at'])
            if block and flows.BLOCKS[block['type']][0] == 'input':  # "start the new work?"
                if not accept:
                    state['declined'] = state.pop('run')['until']
                    state.update(status='waiting', message='Отложено до нови файлове.')
                    self._write(plan, document, state)
                    return self.get(plan)
                state['status'] = 'running'
                self._goto(plan, document, state, flows.following(document['flow'], block['id']))
                return self.get(plan)
            if state['status'] == 'confirm':
                port = 'yes' if accept else 'no'
            elif accept:
                port = 'out'
            else:
                return self._finish(plan, document, state, 'off', 'Спряно от теб.') or self.get(plan)
            state['status'] = 'running'
            self._goto(plan, document, state, flows.following(document['flow'], block['id'], port))
        return self.get(plan)

    def stop(self, plan):
        """Switch off; an AI job is cancelled, a Siril batch finishes in Preparation."""
        document, state = self._row(plan)
        ticket = state.get('ticket')
        if ticket:
            try:
                self.capabilities.call(AI, dict(operation='score-cancel', ticket=ticket))
            except Exception:
                pass
        document['enabled'] = False
        self._finish(plan, document, state, 'off', 'Спряно от теб.' + (' Започнатото стакване продължава в Подготовка.' if state.get('status') == 'stacking' else ''))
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
            plans = [r[0] for r in db.execute('SELECT plan FROM plan_automation')]
        for plan in plans:
            try:
                self.tick_plan(plan)
            except ValueError:
                continue

    def tick_plan(self, plan):
        with self.lock:
            document, state = self._row(plan)
            status = state.get('status')
            if status == 'error' and not state.get('runNow'):
                return None  # wait for "Run now" instead of failing again every tick
            try:
                if status == 'rating':
                    return self._rating(plan, document, state)
                if status in ('stacking', 'review'):
                    return self._stacking(plan, document, state)
                if status in ('confirm', 'program'):
                    return None  # waits for an answer
                if document['enabled'] and self.plans.check_end(plan):
                    # A finite project stops when it reaches its end.
                    document['enabled'] = False
                    self._finish(plan, document, state, 'off', 'Проектът стигна края си.')
                    self._sync_watch(plan, document)
                    return None
                if document['enabled'] or state.get('runNow'):
                    return self._waiting(plan, document, state)
            except Exception as error:  # a block failed: report it, keep the plan safe
                self._notify(plan, document, 'error', str(error))
                self._finish(plan, document, state, 'error', str(error))

    def _new_frames(self, plan, since, scope=None):
        rows, offset = [], 0
        scope = scope or dict(self.plans._scope(self.plans._load(plan)), category=['frame'])
        while True:
            page = self.catalog.search.search(dict(scope, since=since), [['added', 'asc']], 1000, offset)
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
        since = state.get('processedUntil') or 0
        start, rows = self._input(plan, document, since, bool(state.get('runNow')))
        if not rows:
            state.update(status='waiting', message='Чака нови кадри.', runNow=False)
            return self._write(plan, document, state)
        newest = max(r['added'] for r in rows)
        quiet = document['quietMinutes'] * 60
        if not state.get('runNow') and self.clock() - newest < quiet:
            minutes = math.ceil((quiet - (self.clock() - newest)) / 60)
            state.update(status='waiting', message=f'{len(rows)} нови кадъра. Стартира след {minutes} мин. без нови кадри.')
            return self._write(plan, document, state)
        if state.get('declined') and newest <= state['declined'] and not state.get('runNow'):
            state.update(status='waiting', message='Отложено до нови файлове.')
            return self._write(plan, document, state)
        state.update(status='running', log=[], run=dict(started=self.clock(), ids=[r['id'] for r in rows], until=newest,
                     nights={r['id']: r['night'] or '' for r in rows}, excluded=[], stacks=[], passed=[], at=None))
        if document['askStart'] and not state.pop('runNow', False) and start:
            # "There is work": the run waits at its input until the user starts it.
            state['run']['at'] = start['id']
            state.update(status='confirm', message=f'Има нова работа: {len(rows)} файла. Да започна ли?')
            self.events.emit('plans.notify', id=plan, text=state['message'], kind='question')
            return self._write(plan, document, state)
        state['runNow'] = False
        self._log(state, start, f'{len(rows)} файла')
        return self._goto(plan, document, state, flows.following(document['flow'], start['id']) if start else None)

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

    def _goto(self, plan, document, state, block):
        """Run blocks one after another until one has to wait or the scheme ends."""
        for _ in range(len(document['flow']['blocks']) + 1):
            if block is None:
                run = state['run']
                return self._finish(plan, document, state, 'done', ' '.join([f'Готово: {len(run["ids"])} файла, отхвърлени {len(run["excluded"])}, стакове {len(run["stacks"])}.'] + run.get('skipped', [])))
            state['run']['at'] = block['id']
            port = getattr(self, '_do_' + block['type'])(plan, document, state, block)
            if port is None:  # the block waits (plugin, answer, review)
                return self._write(plan, document, state)
            self._log(state, block, state.pop('note', ''))
            block = flows.following(document['flow'], block['id'], port)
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

    def _do_ai(self, plan, document, state, block):
        if not self.capabilities.has(AI):
            return self._skip(state, 'AI оценителят не е включен; блокът е пропуснат.')
        if not block['settings']['dropPercent']:
            return 'out'
        ticket = self.capabilities.call(AI, dict(operation='score-start', ids=self._kept(state)))['ticket']
        state.update(status='rating', ticket=ticket, message=f'AI оценка на {len(self._kept(state))} кадъра…')
        return None

    def _rating(self, plan, document, state):
        ticket, block = state['ticket'], self._block(document, state['run']['at'])
        status = self.capabilities.call(AI, dict(operation='score-status', ticket=ticket))
        if status['state'] == 'running':
            state['message'] = f"AI оценка · {round(100 * status.get('fraction', 0))} %"
            return self._write(plan, document, state)
        if status['state'] != 'completed':
            raise RuntimeError('AI оценката не завърши: ' + str(status.get('message', '')))
        scores = self.capabilities.call(AI, dict(operation='score-result', ticket=ticket))['scores']
        run = state['run']
        excluded = worst(scores, run['nights'], block['settings']['dropPercent'])
        if excluded:
            self.catalog.decide(excluded, 'excluded')
        run['excluded'] += excluded
        state.pop('ticket', None)
        state.update(status='running', note=f'отхвърлени {len(excluded)}')
        self._log(state, block, state.pop('note'))
        return self._goto(plan, document, state, flows.following(document['flow'], block['id']))

    def _do_filter(self, plan, document, state, block):
        field, value = block['settings']['field'], block['settings']['value']
        if not value:
            return 'out'
        kept = self._kept(state)
        query = dict(ids=kept, **{field: float(value) if field.startswith('exposure') else value})
        found = {r['id'] for r in self.catalog.search.search(query, limit=max(1, len(kept)))['rows']}
        dropped = [i for i in kept if i not in found]
        state['run']['excluded'] += dropped  # out of this run only; the archive is not changed
        state['note'] = f'махнати {len(dropped)}'
        return 'out'

    def _do_if(self, plan, document, state, block):
        run, settings = state['run'], block['settings']
        if settings['kind'] == 'count':
            ok = len(self._kept(state)) >= settings['value']
        else:  # excluded share at most the value in %
            ok = 100 * len(run['excluded']) / max(1, len(run['ids'])) <= settings['value']
        return 'yes' if ok else 'no'

    def _do_confirm(self, plan, document, state, block):
        state.update(status='confirm', message=block['settings']['text'] or 'Продължи?')
        self.events.emit('plans.notify', id=plan, text=state['message'], kind='question')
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

    def _do_siril(self, plan, document, state, block):
        kept = self._kept(state)
        if not self.capabilities.has(SIRIL):
            return self._skip(state, 'Siril плъгинът не е включен; блокът е пропуснат.')
        if not kept:
            state['note'] = 'няма кадри за стакване'
            return 'out'
        started = self.capabilities.call(SIRIL, dict(operation='start', ids=kept))
        state.update(status='stacking', message=f"Siril стакова {started.get('days', 0)} нощи…")
        return None

    def _stacking(self, plan, document, state):
        block = self._block(document, state['run']['at'])
        status = self.capabilities.call(SIRIL, dict(operation='status'))
        run = state['run']
        if status['state'] == 'running':
            done = sum(d['state'] in ('review', 'approved') for d in status['days'])
            state['message'] = f'Siril стакова · {done}/{len(status["days"])} нощи готови'
            return self._write(plan, document, state)
        if status['state'] == 'error':
            problem = next((d['problem'] for d in status['days'] if d['problem']), '')
            raise RuntimeError('Siril не завърши всички нощи. ' + problem + ' Виж Подготовка.')
        if status['state'] == 'review' and block['settings']['autoAccept']:
            accepted = self.capabilities.call(SIRIL, dict(operation='accept'))
            run['stacks'] = accepted['accepted']
            if accepted['problems']:
                raise RuntimeError(accepted['problems'][0])
            status = self.capabilities.call(SIRIL, dict(operation='status'))
        if status['state'] == 'review':  # the stacks wait for review in Preparation → Siril
            if state.get('status') != 'review':
                state.update(status='review', message=f'{len(status["days"])} стака чакат преглед в Подготовка → Siril.')
                self._write(plan, document, state)
            return None
        run['stacks'] = run['stacks'] or [d['accepted'] for d in status['days'] if d.get('accepted')]
        state.update(status='running')
        self._log(state, block, f'стакове {len(run["stacks"])}')
        return self._goto(plan, document, state, flows.following(document['flow'], block['id']))

    def _results(self, state):
        return state['run']['stacks'] or self._kept(state)

    def _do_program(self, plan, document, state, block):
        programs = self.catalog.settings.value.get('programs', [])
        program = next((p for p in programs if p['id'] == block['settings']['program']), None)
        if not program:
            raise RuntimeError('Избери програма в блока „Към програма“.')
        folder = self.plans.program_folder(plan, program)
        self.plans.export(plan, folder, threading.Event(), lambda *a: None, [dict(source='files', id=i) for i in self._results(state)])
        if self.open_program:
            try:
                self.open_program(program['id'])
            except Exception:
                pass
        state.update(status='program', message=f'Изпратено към {program["name"]}. Натисни „Продължи“, когато програмата е готова.')
        self.events.emit('plans.notify', id=plan, text=state['message'], kind='question')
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
        name = 'Резултати' + (f' · {block["name"]}' if block['name'] else '')
        found = next((g for g in self.plans.groups(plan) if g['kind'] == 'manual' and g['name'] == name), None)
        try:
            return (found or self.plans.save_group(plan, dict(name=name, kind='manual')))['id']
        except ValueError:
            return None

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
        if run and status == 'done':
            state['processedUntil'] = max(state.get('processedUntil') or 0, run['until'])
        entry = dict(finished=self.clock(), status=status, message=message)
        if run:
            entry.update(started=run['started'], frames=len(run['ids']), excluded=len(run['excluded']), stacks=len(run.get('stacks') or []))
        state['history'] = ([entry] + state.get('history', []))[:HISTORY]
        state.update(status=status if status != 'done' or not document['enabled'] else 'waiting', message=message, lastRun=self.clock(), runNow=False)
        if status == 'done':
            state['ready'] = True  # Plans shows a green dot until the project is opened
            self._notify(plan, document, 'done')
        if run and status in ('done', 'error'):
            self.events.emit('plans.notify', id=plan, text=message, kind=status)
        if status == 'off':
            state['status'] = 'off'
        self._write(plan, document, state)
        if run:
            self.catalog.store.history('plan.automation', plan=plan, status=status, message=message)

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
            document = validate(json.loads(raw))
            start = flows.start(document['flow'])
            scope = start['settings'].get('telescope', {}) if start and start['type'] == 'import' else {}
            # The model is enough to recognise the telescope ("Seestar S50" in "Seestar S50 (E:)"); the brand only without a model.
            name = (scope.get('model') or scope.get('brand') or '').lower()
            label = str(item.get('label') or item.get('kind') or '').lower()
            if document['enabled'] and document['telescope'] and (not name or name in label) and (not scope.get('device') or scope['device'] == item.get('path')):
                return dict(preset='frames' if scope.get('fitsOnly', True) else 'materials', clean=bool(scope.get('deleteAfter')))
        return None
