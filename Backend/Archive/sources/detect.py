"""Background watching: new drives (smart telescopes) and watched capture folders.

* Drives: every few seconds the list of Windows drives is compared with the
  previous one. A newly connected drive (or a configured network path that
  became reachable) is checked for a known layout and announced with the event
  ``source.detected``. Nothing is imported without the user's choice.
* Watched folders (N.I.N.A., ASIAIR, any capture program): when switched on, new
  FITS files whose size has stopped changing are imported automatically, or, with
  ``ask``, announced with ``source.watch.ready`` and imported only after "Внеси".
"""
from __future__ import annotations
import os, string, sys, threading, time, uuid
from pathlib import Path
from Backend.Archive.sources import layouts
from Backend.Fits.images import IMAGES

POLL_SECONDS = 3
WATCH_SECONDS = 10


def drives():
    """Currently mounted drive roots with their type (removable, fixed, remote)."""
    if sys.platform != 'win32':
        return {}
    import ctypes
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    names = {2: 'removable', 3: 'fixed', 4: 'remote', 5: 'cdrom', 6: 'ram'}
    result = {}
    for index, letter in enumerate(string.ascii_uppercase):
        if mask & (1 << index):
            root = letter + ':\\'
            result[root] = names.get(ctypes.windll.kernel32.GetDriveTypeW(root), 'unknown')
    return result


def validate_watch(value):
    if not isinstance(value, list) or len(value) > 12:
        raise ValueError('Най-много 12 наблюдавани папки.')
    result = []
    for item in value:
        if not isinstance(item, dict) or not isinstance(item.get('path'), str) or not item['path'].strip():
            raise ValueError('Избери папка за наблюдение.')
        kind = item.get('kind', 'nina')
        if kind not in ('nina', 'asiair', 'siril', 'folder'):
            raise ValueError('Непознат вид наблюдавана папка.')
        result.append(dict(id=str(item.get('id') or 'watch-' + uuid.uuid4().hex)[:60], path=item['path'].strip(), kind=kind,
                           enabled=bool(item.get('enabled', False)), archiveId=item.get('archiveId') or None, ask=bool(item.get('ask', False))))
    return result


def accepted(catalog, archive_id, path):
    """Whether the archive a file would go to takes its format. Without a chosen
    archive the file is routed by its kind at import, so it is offered."""
    if not archive_id:
        return True
    if catalog.shared_sources and catalog.shared_sources.get(archive_id):
        return True  # a shared archive keeps its own rules
    row = next((a for a in catalog.settings.value['archives'] if a.get('id') == archive_id), None)
    return row is None or catalog.accepts_file(row, path)


def validate_network(value):
    if not isinstance(value, list) or len(value) > 8 or any(not isinstance(v, str) or not v.strip() for v in value):
        raise ValueError('Невалидни мрежови пътища на телескопите.')
    return [v.strip() for v in value]


class Watcher:
    def __init__(self, catalog, events, jobs):
        self.catalog, self.events, self.jobs = catalog, events, jobs
        self.known = None
        self.reachable = set()
        self.detected = {}
        self.pending = {}
        self.busy = set()
        self.waiting = {}  # watch id -> files found while the folder asks first
        self.listeners = []  # callables(item) -> truthy when the item should be imported at once
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.thread = None

    @property
    def settings(self):
        return self.catalog.settings

    def start(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self._loop, name='AstroArchive-sources', daemon=True)
            self.thread.start()

    def stop(self):
        self.stop_event.set()

    def list(self):
        with self.lock:
            return dict(detected=list(self.detected.values()), watch=self.settings.value.get('watchFolders', []),
                        network=self.settings.value.get('telescopeShares', []),
                        waiting=[self._waiting_event(ident, paths) for ident, paths in self.waiting.items()])

    def _waiting_event(self, ident, paths):
        watch = next((w for w in self.settings.value.get('watchFolders', []) if w['id'] == ident), {})
        return dict(id=ident, path=watch.get('path', ''), count=len(paths))

    def answer(self, ident, accept):
        """"Внеси" or "Пропусни" for files a watched folder found while asking first.
        Skipped files are recorded as handled, so they are not offered again."""
        with self.lock:
            offered = self.waiting.pop(ident, None)
        paths = []
        for path, stamp in (offered or {}).items():
            try:
                if layouts.signature(os.stat(path)) == stamp:
                    paths.append(path)
            except OSError:
                continue
        watch = next((w for w in self.settings.value.get('watchFolders', []) if w['id'] == ident), None)
        if not paths or not watch:
            return dict(answered=False)
        if accept:
            self.busy.add(ident)
            self.jobs.submit('archive', 'Внасяне: ' + Path(watch['path']).name,
                             lambda cancel, progress: self._import(paths, watch, cancel, progress), 'normal',
                             on_skip=lambda: self.busy.discard(ident))
        else:
            from Backend.Archive.sources import importer
            source = importer.register(self.catalog, dict(kind=watch['kind'], root=watch['path'], label=watch['path']))
            importer.record(self.catalog, source, [dict(path=p, signature=offered[p]) for p in paths])
        return dict(answered=True, count=len(paths))

    def dismiss(self, path):
        with self.lock:
            item = self.detected.get(path)
            if item:
                item['dismissed'] = True
        return dict(dismissed=bool(item))

    def _loop(self):
        last_watch = 0
        while not self.stop_event.wait(POLL_SECONDS):
            try:
                self.check_drives()
            except Exception:
                pass
            if time.monotonic() - last_watch >= WATCH_SECONDS:
                last_watch = time.monotonic()
                try:
                    self.check_watched()
                except Exception:
                    pass

    def check_drives(self):
        current = drives()
        new = [] if self.known is None else [root for root, kind in current.items() if root not in self.known and kind in ('removable', 'fixed', 'remote')]
        gone = [] if self.known is None else [root for root in self.known if root not in current]
        self.known = current
        candidates = list(new)
        for share in self.settings.value.get('telescopeShares', []):
            ok = Path(share).is_dir()
            if ok and share not in self.reachable:
                candidates.append(share)
            (self.reachable.add if ok else self.reachable.discard)(share)
        for root in candidates:
            found = layouts.recognise(root)
            if found:
                item = dict(found, drive=root, label=dict(seestar='ZWO Seestar', dwarf='DWARFLAB Dwarf', asiair='ZWO ASIAIR').get(found['kind'], found['kind']),
                            seen=time.time(), dismissed=False)
                with self.lock:
                    self.detected[found['path']] = item
                if self._automatic(item):
                    continue
                self.events.emit('source.detected', **{k: v for k, v in item.items() if k != 'dismissed'})
        if gone:
            with self.lock:
                for key in [k for k, v in self.detected.items() if v['drive'] in gone]:
                    self.detected.pop(key)
            self.events.emit('source.removed', drives=gone)

    def _automatic(self, item):
        """Import a connected telescope at once when an automated plan asks for it (no cleanup)."""
        wanted = [w for w in (self._wants(listener, item) for listener in self.listeners) if w]
        if not wanted:
            return False
        # A listener may say what to take and whether to clean the card (Beta 1.3 UI: the "Внасяне" block).
        options = next((w for w in wanted if isinstance(w, dict)), dict(preset='materials'))
        from Backend.Archive.sources import importer
        item['dismissed'] = True
        def work(cancel, progress):
            plan = layouts.detect(item['path'], item['kind'])
            result = importer.run(self.catalog, plan, options, cancel, progress)
            self.events.emit('source.imported', path=item['path'], imported=result['imported'], duplicates=result['duplicates'], errors=len(result['errors']))
            return result
        self.jobs.submit('archive', 'Автоматично внасяне: ' + item['label'], work, 'normal',
                         on_skip=lambda: item.update(dismissed=False))
        return True

    @staticmethod
    def _wants(listener, item):
        try:
            return listener(item)
        except Exception:
            return False

    def _watch_active(self, watch):
        ident = watch['id']
        if not ident.startswith('plan-'):
            return True
        from Backend.Plans.plans import Plans
        current=next((item for item in self.settings.value.get('watchFolders',[]) if item['id']==ident),None)
        if not current or not current.get('enabled') or current['path']!=watch['path'] or current['kind']!=watch['kind']:
            return False
        plan=ident[5:]
        with self.catalog.store.db() as db:
            row=db.execute("SELECT json_extract(document,'$.enabled') FROM plan_automation WHERE plan=?",(plan,)).fetchone()
        return bool(row and row[0] and Plans(self.catalog).accepting(plan))

    def check_watched(self):
        seen = {}
        for watch in self.settings.value.get('watchFolders', []):
            if not watch.get('enabled') or watch['id'] in self.busy or watch['id'] in self.waiting:
                continue
            if not self._watch_active(watch):
                continue
            folder = Path(watch['path'])
            if not folder.is_dir():
                continue
            ready = []
            for path in layouts.walk(folder, limit=50_000):
                if path.suffix.lower() not in IMAGES or 'process' in (p.lower() for p in path.relative_to(folder).parts[:-1]):
                    continue
                if not accepted(self.catalog, watch.get('archiveId'), path):
                    continue  # the chosen archive does not take this format
                try:
                    stat = path.stat()
                except OSError:
                    continue
                key = str(path)
                signature = layouts.signature(stat)
                if self.pending.get(key) == signature and not self._imported(key, signature):
                    ready.append(key)
                seen[key] = signature
            if ready and watch.get('ask'):
                with self.lock:
                    self.waiting[watch['id']] = {path: seen[path] for path in ready}
                self.events.emit('source.watch.ready', **self._waiting_event(watch['id'], ready))
            elif ready:
                self.busy.add(watch['id'])
                self.jobs.submit('archive', 'Автоматично внасяне: ' + folder.name,
                                 lambda cancel, progress, ready=ready, watch=watch: self._import(ready, watch, cancel, progress), 'ambient',
                                 on_skip=lambda ident=watch['id']: self.busy.discard(ident))
        # Only files still present are remembered (bounded memory).
        self.pending = seen

    def _imported(self, path, signature):
        with self.catalog.store.db() as db:
            return db.execute('SELECT 1 FROM source_imports WHERE original_path=? AND signature=?', (path, signature)).fetchone() is not None

    def _import(self, paths, watch, cancel, progress):
        try:
            if not self._watch_active(watch):
                raise InterruptedError('Приемането на файлове е спряно.')
            return self._import_ready(paths, watch, cancel, progress)
        finally:
            self.busy.discard(watch['id'])

    def _import_ready(self, paths, watch, cancel, progress):
        from Backend.Archive.sources import importer
        # Remember the files offered to the importer, never newer files found after it returns.
        offered = []
        for path in paths:
            try:
                offered.append(dict(path=path, signature=layouts.signature(os.stat(path))))
            except OSError:
                continue
        result = self.catalog.import_files(paths, cancel, progress, forced_archive=watch.get('archiveId'), gather=True)
        failed = {e['path'] for e in result['errors']}
        plan = dict(kind=watch['kind'], root=watch['path'], label=watch['path'])
        source = importer.register(self.catalog, plan)
        importer.record(self.catalog, source, [f for f in offered if f['path'] not in failed])
        self.events.emit('source.imported', path=watch['path'], imported=len(result['imported']), duplicates=len(result['duplicates']), errors=len(result['errors']))
        return result
