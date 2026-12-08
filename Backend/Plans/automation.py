"""Automatic workflow of a plan: import → AI rating → Siril stacking.

Each plan can switch its automation on or off. When on:

1. **Import** — new frames arrive by themselves: from a watched capture folder
   (N.I.N.A., ASIAIR…) or from a smart telescope as soon as it is connected.
2. **Wait** — a run starts only after no new frame has arrived for the quiet
   period (the night is over), or at once with "Run now".
3. **AI rating** — the AI evaluator plugin (``inspector.quality.v1``) scores the
   new frames; the worst percentage of each night is marked "excluded".
4. **Stacking** — the Siril plugin (``processing.siril.auto.v1``) stacks the
   kept frames per night. The stacks wait for review in Preparation unless
   "accept automatically" is on.

Every step is optional. Nothing is deleted; excluded frames stay in the archive.
The runner is a state machine advanced by ``tick()``, so a long step never
blocks the program and a restart continues where it stopped.
"""
from __future__ import annotations
import json, math, threading, time

AI = 'inspector.quality.v1'
SIRIL = 'processing.siril.auto.v1'
TICK_SECONDS = 15
HISTORY = 20
DEFAULTS = dict(enabled=False, telescope=False, watchFolder='', watchKind='nina', watchAsk=False, quietMinutes=45,
                rate=dict(enabled=True, dropPercent=10), stack=dict(enabled=True, autoAccept=False))


def validate(document):
    if not isinstance(document, dict):
        raise ValueError('Невалидни настройки на автоматизацията.')
    rate, stack = document.get('rate') or {}, document.get('stack') or {}
    try:
        drop = float(rate.get('dropPercent', 10))
        quiet = int(document.get('quietMinutes', 45))
    except (TypeError, ValueError):
        raise ValueError('Невалидно число в автоматизацията.') from None
    if not 0 <= drop <= 60:
        raise ValueError('Отхвърлянето е между 0 и 60 %.')
    if not 0 <= quiet <= 24 * 60:
        raise ValueError('Изчакването е между 0 минути и 24 часа.')
    folder = str(document.get('watchFolder') or '').strip()
    if len(folder) > 400:
        raise ValueError('Пътят е твърде дълъг.')
    kind = document.get('watchKind') or 'nina'
    if kind not in ('nina', 'asiair', 'siril', 'folder'):
        raise ValueError('Непознат вид наблюдавана папка.')
    return dict(enabled=bool(document.get('enabled')), telescope=bool(document.get('telescope')), watchFolder=folder, watchKind=kind, watchAsk=bool(document.get('watchAsk')),
                quietMinutes=quiet, rate=dict(enabled=bool(rate.get('enabled', True)), dropPercent=drop),
                stack=dict(enabled=bool(stack.get('enabled', True)), autoAccept=bool(stack.get('autoAccept', False))))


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
    def __init__(self, plans, capabilities, events, watcher=None, clock=time.time):
        self.plans, self.capabilities, self.events, self.watcher, self.clock = plans, capabilities, events, watcher, clock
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
        document = dict(DEFAULTS, **(json.loads(row[0]) if row else {}))
        return document, json.loads(row[1]) if row else {}

    def get(self, plan):
        self.plans._load(plan)
        document, state = self._row(plan)
        return dict(settings=document, state=state, steps=self.steps())

    def steps(self):
        """Which steps can run now (their plugins are installed and switched on)."""
        return dict(rate=self.capabilities.has(AI), stack=self.capabilities.has(SIRIL))

    def save(self, plan, document):
        self.plans._load(plan)
        clean = validate(document)
        with self.lock:
            _, state = self._row(plan)
            if clean['enabled'] and not state.get('processedUntil'):
                state['processedUntil'] = self.clock()  # start with frames that arrive from now on
            state.setdefault('status', 'waiting' if clean['enabled'] else 'off')
            if not clean['enabled'] and state.get('status') not in ('rating', 'stacking'):
                state['status'] = 'off'
            elif clean['enabled'] and state.get('status') == 'off':
                state['status'] = 'waiting'
            self._write(plan, clean, state)
        self._sync_watch(plan, clean)
        return self.get(plan)

    def _write(self, plan, document, state):
        with self.store.db() as db:
            db.execute('INSERT OR REPLACE INTO plan_automation VALUES(?,?,?)',
                       (plan, json.dumps(document, ensure_ascii=False), json.dumps(state, ensure_ascii=False)))
        self.events.emit('plans.automation', id=plan, status=state.get('status'))

    def _sync_watch(self, plan, document):
        """The plan's watched folder lives in the shared list of watched folders."""
        settings = self.catalog.settings
        with settings.lock:
            watch = [w for w in settings.value.get('watchFolders', []) if w.get('id') != 'plan-' + plan]
            if document['watchFolder']:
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
        if state.get('status') in ('rating', 'stacking'):
            raise ValueError('Автоматизацията вече работи по този план.')
        state['runNow'] = True
        if state.get('status') in (None, 'off', 'error'):
            state['status'] = 'waiting'
        self._write(plan, document, state)
        self.tick_plan(plan)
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
                if status == 'stacking':
                    return self._stacking(plan, document, state)
                if document['enabled'] and self.plans.check_end(plan):
                    # Beta 1.3 UI: a finite project stops when it reaches its end.
                    document['enabled'] = False
                    self._finish(plan, document, state, 'off', 'Проектът стигна края си.')
                    self._sync_watch(plan, document)
                    return None
                if document['enabled'] or state.get('runNow'):
                    return self._waiting(plan, document, state)
            except Exception as error:  # a step failed: report it, keep the plan safe
                self._finish(plan, document, state, 'error', str(error))

    def _new_frames(self, plan, since):
        rows, offset = [], 0
        scope = self.plans._scope(self.plans._load(plan))
        while True:
            page = self.catalog.search.search(dict(scope, category=['frame'], since=since), [['added', 'asc']], 1000, offset)
            rows += page['rows']
            offset += 1000
            if offset >= page['total']:
                return rows

    def _waiting(self, plan, document, state):
        since = state.get('processedUntil') or 0
        rows = [r for r in self._new_frames(plan, since) if r['added'] > since]  # strictly newer than the last run
        if not rows:
            if state.get('status') == 'review' and not state.get('runNow'):
                return None  # keep "stacks wait for review" visible until new frames arrive
            state.update(status='waiting', message='Чака нови кадри.', runNow=False)
            return self._write(plan, document, state)
        newest = max(r['added'] for r in rows)
        quiet = document['quietMinutes'] * 60
        if not state.get('runNow') and self.clock() - newest < quiet:
            minutes = math.ceil((quiet - (self.clock() - newest)) / 60)
            state.update(status='waiting', message=f'{len(rows)} нови кадъра. Стартира след {minutes} мин. без нови кадри.')
            return self._write(plan, document, state)
        state.update(run=dict(started=self.clock(), ids=[r['id'] for r in rows], until=newest,
                              nights={r['id']: r['night'] or '' for r in rows}, excluded=[], stacks=[]), runNow=False)
        if document['rate']['enabled'] and document['rate']['dropPercent'] > 0 and self.capabilities.has(AI):
            ticket = self.capabilities.call(AI, dict(operation='score-start', ids=state['run']['ids']))['ticket']
            state.update(status='rating', ticket=ticket, message=f'AI оценка на {len(rows)} кадъра…')
            return self._write(plan, document, state)
        return self._start_stack(plan, document, state)

    def _rating(self, plan, document, state):
        ticket = state['ticket']
        status = self.capabilities.call(AI, dict(operation='score-status', ticket=ticket))
        if status['state'] == 'running':
            state['message'] = f"AI оценка · {round(100 * status.get('fraction', 0))} %"
            return self._write(plan, document, state)
        if status['state'] != 'completed':
            raise RuntimeError('AI оценката не завърши: ' + str(status.get('message', '')))
        scores = self.capabilities.call(AI, dict(operation='score-result', ticket=ticket))['scores']
        run = state['run']
        excluded = worst(scores, run['nights'], document['rate']['dropPercent'])
        if excluded:
            self.catalog.decide(excluded, 'excluded')
        run['excluded'] = excluded
        state.pop('ticket', None)
        return self._start_stack(plan, document, state)

    def _start_stack(self, plan, document, state):
        run = state['run']
        kept = [i for i in run['ids'] if i not in set(run['excluded'])]
        if not (document['stack']['enabled'] and kept and self.capabilities.has(SIRIL)):
            note = '' if not document['stack']['enabled'] else ' Siril плъгинът не е включен.' if kept else ''
            return self._finish(plan, document, state, 'done', f'Готово: {len(run["ids"])} кадъра, отхвърлени {len(run["excluded"])}.' + note)
        started = self.capabilities.call(SIRIL, dict(operation='start', ids=kept))
        state.update(status='stacking', message=f"Siril стакова {started.get('days', 0)} нощи…")
        return self._write(plan, document, state)

    def _stacking(self, plan, document, state):
        status = self.capabilities.call(SIRIL, dict(operation='status'))
        run = state['run']
        if status['state'] == 'running':
            done = sum(d['state'] in ('review', 'approved') for d in status['days'])
            state['message'] = f'Siril стакова · {done}/{len(status["days"])} нощи готови'
            return self._write(plan, document, state)
        if status['state'] == 'error':
            problem = next((d['problem'] for d in status['days'] if d['problem']), '')
            raise RuntimeError('Siril не завърши всички нощи. ' + problem + ' Виж Подготовка.')
        if status['state'] == 'review' and document['stack']['autoAccept']:
            accepted = self.capabilities.call(SIRIL, dict(operation='accept'))
            run['stacks'] = accepted['accepted']
            if accepted['problems']:
                raise RuntimeError(accepted['problems'][0])
            status = self.capabilities.call(SIRIL, dict(operation='status'))
        if status['state'] == 'review':
            return self._finish(plan, document, state, 'review', f'{len(status["days"])} стака чакат преглед в Подготовка → Siril.')
        run['stacks'] = run['stacks'] or [d['accepted'] for d in status['days'] if d.get('accepted')]
        return self._finish(plan, document, state, 'done', f'Готово: {len(run["stacks"])} стака в архива, отхвърлени {len(run["excluded"])} кадъра.')

    def _finish(self, plan, document, state, status, message):
        run = state.pop('run', None)
        state.pop('ticket', None)
        if run and status in ('done', 'review'):
            state['processedUntil'] = max(state.get('processedUntil') or 0, run['until'])
        entry = dict(finished=self.clock(), status=status, message=message)
        if run:
            entry.update(started=run['started'], frames=len(run['ids']), excluded=len(run['excluded']), stacks=len(run.get('stacks') or []))
        state['history'] = ([entry] + state.get('history', []))[:HISTORY]
        state.update(status=status if status != 'done' or not document['enabled'] else 'waiting', message=message, lastRun=self.clock(), runNow=False)
        if status == 'off':
            state['status'] = 'off'
        self._write(plan, document, state)
        if run:
            self.catalog.store.history('plan.automation', plan=plan, status=status, message=message)

    # Sources ---------------------------------------------------------------------------------------
    def on_source(self, item):
        """A smart telescope was connected: import it for plans that ask for it."""
        with self.store.db() as db:
            rows = db.execute('SELECT plan, document FROM plan_automation').fetchall()
        wanted = [r[0] for r in rows if json.loads(r[1]).get('enabled') and json.loads(r[1]).get('telescope')]
        return wanted
