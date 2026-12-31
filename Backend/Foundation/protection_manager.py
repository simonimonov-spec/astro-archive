"""Protection of local archives. Configuration and scheduling live with this profile."""
from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time

from Backend.Foundation import datalocation as loc
from Backend.Foundation.branding import companion
from Backend.Foundation.protection import (
    DB, Vault, ProtectionError, check_catalog, check_stop, checksum, directory, recover,
    regular, require, stamp, valid_name,
)
from Backend.Foundation.runtime import atomic_json

CONFIG = 'protection.json'
MASS = 10
RETRY = 15 * 60


def disks(path):
    """Report physical Windows disk numbers, never infer independence from letters."""
    if os.name != 'nt':
        return set()
    import ctypes as c
    from ctypes import wintypes as win

    anchor = str(Path(path).anchor)
    if len(anchor) != 3 or anchor[1] != ':':
        return set()
    kernel = c.WinDLL('kernel32', use_last_error=True)
    mount = c.create_unicode_buffer(32768)
    if not kernel.GetVolumePathNameW(str(path), mount, len(mount)) or mount.value.lower() != anchor.lower():
        return set()
    create = kernel.CreateFileW
    create.argtypes = [win.LPCWSTR, win.DWORD, win.DWORD, c.c_void_p, win.DWORD, win.DWORD, win.HANDLE]
    create.restype = win.HANDLE
    handle = create('\\\\.\\' + anchor[:2], 0, 7, None, 3, 0, None)
    if handle == c.c_void_p(-1).value:
        return set()
    try:
        # IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS, VOLUME_DISK_EXTENTS on Windows x64.
        class Extent(c.Structure):
            _fields_ = [('disk', win.DWORD), ('offset', c.c_int64), ('length', c.c_int64)]

        class Volume(c.Structure):
            _fields_ = [('count', win.DWORD), ('extents', Extent * 64)]

        out, n = Volume(), win.DWORD()
        ok = kernel.DeviceIoControl(win.HANDLE(handle), 0x00560000, None, 0,
                                    c.byref(out), c.sizeof(out), c.byref(n), None)
        if ok and 0 < out.count <= 64 and n.value >= Volume.extents.offset + out.count * c.sizeof(Extent):
            return {e.disk for e in out.extents[:out.count]}
        return set()
    finally:
        kernel.CloseHandle(win.HANDLE(handle))


def inventory(data, roots):
    """Include sidecars, hidden trash and the user's project data. Never follow links."""
    files = {}

    def add(source, name):
        require(not loc._is_link(source), 'Връзките се пропускат само след ръчен преглед: ' + name)
        if source.is_dir():
            for child in source.iterdir():
                add(child, name + '/' + child.name)
        else:
            regular(source)
            files[valid_name(name)] = (source, stamp(source))

    for name in loc.OWNED_FILES + loc.OWNED_DIRS:
        if name not in (CONFIG, 'Backups') and os.path.lexists(data / name):
            add(data / name, 'Data/' + name)
    require('Data/profile.json' in files, 'Първо запази настройките на архивите.')
    for folder, source in roots.items():
        add(source, folder)
    return files


def sqlite_snapshot(source, target, cancel):
    def progress(*args):
        check_stop(cancel)

    with contextlib.closing(sqlite3.connect(regular(source).as_uri() + '?mode=ro', uri=True)) as src:
        with contextlib.closing(sqlite3.connect(target)) as dst:
            src.backup(dst, pages=512, progress=progress)
            dst.execute('PRAGMA journal_mode=DELETE')


class Manager:
    def __init__(self, catalog, events):
        self.catalog, self.events = catalog, events
        self.data = catalog.store.folder.resolve()
        self.path = self.data / CONFIG
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.wake = threading.Event()
        self.cancel = threading.Event()
        self.thread = None
        self.progress = None
        self.config = dict(targets=[], hours=24, automatic=False)
        self.problem = ''
        self.retry_after = 0
        if os.path.lexists(self.path):
            try:
                config = json.loads(regular(self.path).read_text(encoding='utf8'))
                require(isinstance(config['targets'], list) and 1 <= len(config['targets']) <= 2,
                        'Невалидни резервни папки.')
                require(config['hours'] in (1, 6, 12, 24, 168) and isinstance(config['automatic'], bool),
                        'Невалиден график.')
                for entry in config['targets']:
                    require(isinstance(entry['id'], str) and Path(entry['path']).is_absolute(),
                            'Невалидна резервна папка.')
                    for key in ('backup', 'verified'):
                        stamp_value = entry.get(key, 0)
                        require(type(stamp_value) in (float, int) and 0 <= stamp_value <= time.time() + 300,
                                'Провери датата на компютъра и датата на копието.')
                require(len({t['id'] for t in config['targets']}) == len(config['targets']),
                        'Едно и също хранилище е избрано два пъти.')
                self.config = config
            except (OSError, KeyError, TypeError, ValueError) as error:
                self.problem = 'Грешка в настройките за защита: ' + str(error)

    def start(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self._loop, name='archive-protection', daemon=True)
            self.wake.set()
            self.thread.start()

    def close(self):
        self.stop_event.set()
        self.cancel.set()
        self.wake.set()
        if self.thread:
            self.thread.join()
        # The store must outlive manual operations too.
        with self.lock:
            pass

    @contextlib.contextmanager
    def _exclusive(self):
        if not self.lock.acquire(False):
            raise ProtectionError('Вече се изпълнява задача за защита.')
        try:
            self.cancel.clear()
            require(not self.stop_event.is_set(), 'Програмата се затваря.')
            yield
        finally:
            self.progress = None
            self.lock.release()

    def _tick(self, done, total):
        self.progress = (done, total)

    def _active(self):
        return [self.data] + [Path(a['path']).resolve() for a in self.catalog.settings.value['archives']
                              if a.get('path')]

    def _safe(self, path):
        from Backend.Foundation.runtime import ROOT
        require(not any(loc._overlap(path, p) for p in [ROOT, *self._active()]),
                'Избери отделна папка извън програмата, каталога и архивите.')
        for watch in self.catalog.settings.value.get('watchFolders', []):
            if watch.get('path'):
                require(not loc._overlap(path, Path(watch['path']).resolve()),
                        'Папката се наблюдава за автоматичен внос.')

    def independent(self):
        """Conservative status. Physical offsite placement still needs human confirmation."""
        try:
            used = set()
            for source in self._active():
                found = disks(directory(source))
                if not found:
                    return False
                used.update(found)
            targets = self.config['targets']
            if len(targets) != 2:
                return False
            for entry in targets:
                dest = self._vault(entry)
                found = disks(dest.path)
                if not found or found & used:
                    return False
                used.update(found)
            return True
        except (ValueError, OSError):
            return False

    def _vault(self, entry):
        target = Vault.open(Path(entry['path']), entry['id'])
        self._safe(target.path)
        return target

    def configure(self, paths, hours=24, automatic=True):
        with self._exclusive():
            require(1 <= len(paths) <= 2 and hours in (1, 6, 12, 24, 168), 'Избери папка и период.')
            roots = [directory(path) for path in paths]
            selected = []
            for n, folder in enumerate(roots):
                self._safe(folder)
                require(not any(loc._overlap(folder, p) for p in roots[:n]), 'Папките се припокриват.')
                saved = next((t for t in self.config['targets'] if Path(t['path']) == folder), None)
                if saved:
                    selected.append((self._vault(saved), saved))
                else:
                    require(not any(folder.iterdir()), 'За ново хранилище избери празна папка.')
                    selected.append((None, {}))
            targets = []
            for folder, (vault, entry) in zip(roots, selected):
                if vault is None:
                    vault = Vault.create(folder)
                targets.append(dict(entry, path=str(folder), id=vault.ident))
            self._persist(dict(targets=targets, hours=hours, automatic=bool(automatic)))
            self.retry_after = 0
        self.wake.set()

    def _persist(self, config):
        require(not loc._is_link(self.path), 'Не може да се запише конфигурацията.')
        atomic_json(self.path, config)
        self.config = config
        self.problem = ''

    def _loop(self):
        while not self.stop_event.is_set():
            self.wake.wait(60)
            self.wake.clear()
            if self.stop_event.is_set():
                break
            try:
                self.run_due()
            except Exception as exc:
                self.retry_after = time.time() + RETRY
                self._notify(str(exc))

    def _notify(self, message):
        if not self.stop_event.is_set():
            self.events.emit('action.problem', id='archive-protection', message='Защита на данните: ' + message)

    def run_due(self):
        now = time.time()
        cfg = self.config
        if not cfg['automatic'] or self.lock.locked() or self.retry_after > now:
            return
        result = None
        for action, key, period in (('backup', 'backup', cfg['hours'] * 3600), ('verify', 'verified', 86400)):
            if self.stop_event.is_set() or self.cancel.is_set() and result is not None:
                break
            due = {t['id'] for t in self.config['targets'] if now - t.get(key, 0) >= period}
            if due:
                current = self.run(action, due)
                if not current['ok']:
                    self.retry_after = now + RETRY
                if result is None or not current['ok']:
                    result = current
        return result

    @contextlib.contextmanager
    def _capture(self, temp):
        c = self.catalog
        archives, roots = {}, {}
        # Lock only for the consistent catalogue snapshot. Changes during transfer
        # are detected before the new version is made visible.
        with contextlib.ExitStack() as locks:
            require(c.operation_lock.acquire(False), 'Изчакай текущата архивна операция.')
            locks.callback(c.operation_lock.release)
            external = set()
            for a in c.settings.value['archives']:
                if a.get('storage') == 'reference' or a.get('ownerPlugin') or a.get('sharedSource'):
                    external.add(a['id'])
                    continue
                if not a.get('path'):
                    continue
                locks.enter_context(c._pause_scan(a['id']))
                path = directory(Path(a['path']))
                c._check_archive(a['id'], path)
                require(not any(loc._overlap(path, other) for other in [self.data, *roots.values()]),
                        'Припокриващи се архиви.')
                folder = 'Archive-' + str(len(roots) + 1)
                archives[a['id']] = folder
                roots[folder] = path
            require(roots, 'Няма избран локален архив.')
            before = inventory(self.data, roots)
            profile = json.loads((self.data / 'profile.json').read_text(encoding='utf-8-sig'))
            stored_external = {a['id'] for a in profile['archives'] if a.get('storage') == 'reference'
                               or a.get('ownerPlugin') or a.get('sharedSource')}
            require(stored_external == external, 'Запази настройките за външните архиви.')
            paths = {a['id']: Path(a['path']).resolve() for a in profile['archives']
                     if a.get('path') and a['id'] not in external}
            require(paths == {k: roots[v] for k, v in archives.items()}, 'Запази текущите настройки и опитай отново.')
            db = temp / loc.DATABASE
            sqlite_snapshot(c.store.path, db, self.cancel)
        yield archives, before | {DB: (db, stamp(db))}, external
        check_stop(self.cancel)
        require(inventory(self.data, roots) == before, 'Архивът е променен по време на проверката. Опитай отново.')

    def _rescue(self, vault, previous, last, dbfile, archives, files, sources):
        # Only known matching user files. This is never a catalogue recovery point
        # and cannot authorize deletion. Leave every complete version untouched.
        from Backend.Foundation.protection import database
        selected = {}
        with database(dbfile) as db:
            for table in ('files', 'assets'):
                for ident, rel, expected in db.execute(
                        f'SELECT archive,relative,fingerprint FROM {table} WHERE deleted=0'):
                    check_stop(self.cancel)
                    key = archives.get(ident, '') + '/' + rel
                    if not expected and last:
                        old = last['archives'].get(ident, '') + '/' + rel
                        expected = last['files'].get(old, [None])[0]
                    if key in files and files[key][0] == expected:
                        selected[key] = files[key]
        require(selected, 'Няма потвърдени кадри за аварийно копие.')
        for i, (name, (sha, _, _)) in enumerate(selected.items(), 1):
            self._tick(i, len(selected))
            vault.put(sources[name][0], sha, self.cancel)
        check_stop(self.cancel)
        partials = vault.versions(partial=True)
        if partials:
            prior = vault.manifest(partials[0])
            if prior['files'] == selected and prior['archives'] == archives:
                return len(selected)
        vault.commit(dict(archives=archives, files=selected, previous=previous, partial=True))
        return len(selected)

    def _collect(self, targets, backup):
        results = [dict(ok=False, written=0) for _ in targets]
        active = {}
        for i, t in enumerate(targets):
            try:
                v = self._vault(t)
                versions = v.versions()
                if t.get('lastVersion'):
                    require(t['lastVersion'] in versions, 'Липсва последната записана версия.')
                last = v.manifest(versions[0]) if versions else None
                if not backup:
                    require(last, 'Няма завършено резервно копие.')
                active[i] = (v, last, versions[0] if versions else None)
            except Exception as exc:
                results[i]['error'] = str(exc)
        if not active:
            return results

        files, unique = {}, set()
        with tempfile.TemporaryDirectory(prefix='astro-index-') as name:
            with self._capture(Path(name)) as (archives, sources, external):
                for i, (logical, (path, info)) in enumerate(sources.items(), 1):
                    check_stop(self.cancel)
                    self._tick(i, len(sources))
                    require(stamp(regular(path)) == info, 'Променен файл: ' + logical)
                    try:
                        sha = checksum(path, self.cancel)
                    except InterruptedError:
                        raise
                    except OSError:
                        if not backup or not logical.startswith('Archive-'):
                            raise
                        continue
                    files[logical] = [sha, info[2], info[3]]
                dbfile = sources[DB][0]
                issue = ''
                try:
                    require(not external, 'Външните архиви изискват отделно копие.')
                    require(len(files) == len(sources), 'Нечетим файл в архива.')
                    stats = check_catalog(dbfile, archives, files)
                except ProtectionError as exc:
                    issue = str(exc)
                for index, (v, last, previous) in list(active.items()):
                    try:
                        try:
                            require(not issue, issue)
                            if last:
                                self._check_baseline(dbfile, files, archives, last)
                        except ProtectionError as problem:
                            if not backup:
                                v.verify_all(self.cancel, self._tick)
                                raise
                            count = self._rescue(v, previous, last, dbfile, archives, files, sources)
                            results[index].update(partial=count, error=f'Аварийно копие · {count} файла. {problem}')
                            del active[index]
                            continue
                        if backup:
                            unique.clear()
                            for i, (logical, (path, info)) in enumerate(sources.items(), 1):
                                self._tick(i, len(sources))
                                check_stop(self.cancel)
                                sha = files[logical][0]
                                if sha not in unique:
                                    results[index]['written'] += v.put(path, sha, self.cancel)
                                    unique.add(sha)
                        else:
                            v.verify_all(self.cancel, self._tick)
                    except InterruptedError:
                        raise
                    except Exception as exc:
                        results[index]['error'] = str(exc)
                        del active[index]
            for index, (v, _, previous) in active.items():
                try:
                    check_stop(self.cancel)
                    if backup:
                        results[index]['version'] = v.commit(dict(archives=archives, files=files, previous=previous, **stats))
                    results[index].update(stats, ok=True)
                except InterruptedError:
                    raise
                except Exception as exc:
                    results[index]['error'] = str(exc)
        return results

    @staticmethod
    def _check_baseline(dbfile, files, archives, last):
        # A scanner may initially have no fingerprint. Preserve the first measured
        # value in the immutable manifest, without rewriting the trusted catalogue.
        from Backend.Foundation.protection import database
        with database(dbfile) as db:
            for table in ('files', 'assets'):
                for ident, rel in db.execute(f'SELECT archive,relative FROM {table} WHERE deleted=0 AND fingerprint IS NULL'):
                    old = last['archives'].get(ident)
                    if old:
                        prior = last['files'].get(old + '/' + rel)
                        require(not prior or prior[0] == files[archives[ident] + '/' + rel][0],
                                'Промяна спрямо запазената версия: ' + rel)

    def run(self, action, due=None):
        require(action in ('backup', 'verify'), 'Невалидна операция.')
        with self._exclusive():
            configured = [dict(t) for t in self.config['targets']]
            targets = [t for t in configured if due is None or t['id'] in due]
            require(targets, 'Избери папка за резервно копие.')
            try:
                results = self._collect(targets, action == 'backup')
            except Exception as exc:
                results = [dict(ok=False, error=str(exc)) for _ in targets]
            now = time.time()
            for target, result in zip(targets, results):
                if result['ok']:
                    target['backup' if action == 'backup' else 'verified'] = now
                    if action == 'backup':
                        target['lastVersion'] = result['version']
                    target['records'] = result['records']
                    target['withoutBaseline'] = result['withoutBaseline']
                target[action + 'Error'] = result.get('error', '')
            self._persist(dict(self.config, targets=configured))
            errors = [r['error'] for r in results if not r['ok']]
            if errors:
                if self.cancel.is_set():
                    self.retry_after = now + RETRY
                self._notify(errors[0])
            return dict(ok=not errors, results=results)

    def _output(self, path):
        resolved = Path(path).resolve()
        self._safe(resolved)
        self.check_separate(resolved)

    def check_separate(self, path):
        resolved = Path(path).resolve()
        for t in self.config['targets']:
            require(not loc._overlap(resolved, Path(t['path']).resolve()), 'Избери място извън резервните папки.')

    def extract(self, vault, version, name, target):
        with self._exclusive():
            self._output(target)
            return Vault.open(vault.path, vault.ident).extract(version, name, target, self.cancel)

    def restore(self, vault, version, destination):
        with self._exclusive():
            self._output(destination)
            primary = Vault.open(vault.path, vault.ident)
            others = []
            for item in self.config['targets']:
                if item['id'] != primary.ident:
                    with contextlib.suppress(ValueError, OSError):
                        others.append(self._vault(item))
            return recover(primary, version, destination, others, self.cancel, self._tick)

    def _copies(self, hashes, independent=False):
        # A partial upload without a completed manifest is not a recovery set.
        needed = set(hashes)
        used = set()
        if independent:
            for source in self._active():
                physical = disks(directory(source))
                require(physical, 'Не може да се потвърди физическият диск на архива.')
                used.update(physical)
        for target in self.config['targets']:
            try:
                vault = self._vault(target)
                if independent:
                    physical = disks(vault.path)
                    if not physical or used & physical:
                        continue
                tried = set()
                for version in vault.versions():
                    if not needed:
                        return
                    try:
                        doc = vault.manifest(version)
                    except (OSError, ValueError, KeyError, TypeError):
                        continue
                    present = {row[0] for row in doc['files'].values()}
                    for sha in (needed & present) - tried:
                        tried.add(sha)
                        try:
                            blob = regular(vault.object(sha))
                            if checksum(blob) == sha:
                                needed.remove(sha)
                                yield sha, blob
                        except (OSError, ValueError):
                            continue
            except (OSError, ValueError):
                continue

    def healthy_copy(self, sha):
        return next((blob for _, blob in self._copies([sha])), None)

    @property
    def copied(self):
        """At least one backup of the frames was finished."""
        return any(target.get('backup') for target in self.config['targets'])

    @property
    def enabled(self):
        return bool(self.config['targets'] or self.problem)

    def guard_selection(self, ids, materials):
        if not self.enabled or len(ids) + len(materials) < MASS:
            return
        hashes = set()
        for item in [*ids, *materials]:
            row = self.catalog.record(item) if isinstance(item, str) else self.catalog.material(*item)
            source = self.catalog.resolve(row['archive'], row['relative'])
            hashes.add(checksum(regular(source)))
            side = companion(source)
            if side.exists():
                hashes.add(checksum(regular(side)))
        self.guard(hashes)

    @staticmethod
    def _check_trash(folder, expected):
        # Recursive removal must not include other files added after trashing.
        if not os.path.lexists(folder):
            return
        directory(folder)
        for root, dirs, names in os.walk(folder, onerror=Manager._walk_error):
            root = Path(root)
            for name in dirs:
                directory(root / name)
            for name in names:
                path = regular(root / name)
                sha = expected.get(path.relative_to(folder).as_posix())
                require(sha and checksum(path) == sha, 'Променено съдържание на кошчето: ' + name)

    @staticmethod
    def _walk_error(error):
        raise error

    def guard_purge(self, entries):
        if not self.enabled:
            return
        hashes = set()
        for entry in entries:
            if entry['state'] not in ('trashed', 'purging'):
                continue
            if entry.get('kind') == 'source':
                folder = self.catalog.source_cleanup._storage(entry)
                self._check_trash(folder, {item['relative']: item['hash'] for item in entry['items'] if item['stored']})
                hashes.update(item['hash'] for item in entry['items'])
            elif entry.get('storage') == 'folder':
                expected = {entry['image']: entry['hash']}
                if entry.get('sideHash'):
                    expected['metadata.json'] = entry['sideHash']
                for purging in (False, True):
                    self._check_trash(self.catalog._trash_folder(entry, purging=purging), expected)
                hashes.update(expected.values())
            else:
                hashes.add(checksum(regular(self.data / 'Trash' / valid_name(entry['zip']))))
        self.guard(hashes, independent=True)

    def guard(self, hashes, independent=False):
        if not hashes:
            return
        missing = set(hashes) - {sha for sha, _ in self._copies(hashes, independent)}
        if independent and missing:
            raise ProtectionError(f'Нужно е проверено копие на друг физически диск за {len(missing)} файла.')
        require(not missing, f'Изтриването е спряно. Без проверено копие: {len(missing)} файла. '
                'Направи резервно копие от Настройки → Резервни копия.')
