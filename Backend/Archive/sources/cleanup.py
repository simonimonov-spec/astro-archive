"""Recoverable cleanup of a source folder after its import.

A cleaned folder becomes one entry in the program's trash. Files that already
have an exact copy (same SHA-256) in an archive are not copied again: the entry
remembers the hash and a restore takes the bytes from the archive copy. Every
other file (previews, Siril intermediates, unknown files) is copied into the
trash. Either copy is read back from the disk before the original is removed.
"""
from __future__ import annotations
import contextlib, json, os, shutil, time, uuid
from itertools import batched
from pathlib import Path
from Backend.Foundation.runtime import digest, within
from Backend.Foundation.branding import companion as companion_path
from Backend.Archive.sources.layouts import signature, walk


def on_disk(path, value):
    """Whether the disk itself holds a copy with this SHA-256: what Windows still keeps in memory
    is written first (FlushFileBuffers), then the file is read back without the cache."""
    from Core.storage_native import verify_many
    if os.access(path, os.W_OK):  # a read-only file cannot be opened for the flush; it is only read back
        with open(path, 'r+b') as stream:
            os.fsync(stream.fileno())
    result = verify_many([dict(path=path, sha256=value)], 1)[0][0]
    return bool(result and result.get('same'))


class SourceCleanup:
    def __init__(self, catalog):
        self.catalog = catalog
        self.store = catalog.store

    @property
    def folder(self):
        folder = self.store.folder / 'Trash'
        folder.mkdir(exist_ok=True)
        return folder

    @contextlib.contextmanager
    def _entry(self, root, label, count):
        """A new trash entry: (its manifest, the folder of its copies). Left empty, it is removed."""
        entry = uuid.uuid4().hex
        storage = self.folder / ('source-' + entry)
        manifest = dict(id=entry, kind='source', root=str(root), zip=storage.name, created=time.time(),
                        originalName=(label or root.name) + f' ({count})',
                        file=dict(archive='source', relative=str(root)), items=[], hash='')
        with self.store.db() as db:
            db.execute('INSERT INTO trash VALUES(?,?,?)', (entry, json.dumps(manifest, ensure_ascii=False), 'staged'))
        try:
            yield manifest, storage
        finally:
            if manifest['items']:
                self._save(manifest, 'trashed')
            else:
                with self.store.db() as db:
                    db.execute('DELETE FROM trash WHERE id=?', (entry,))
                shutil.rmtree(storage, ignore_errors=True)

    def clean(self, root, label=None, cancel=None, progress=None, *, planned=None, checked=None):
        """Move every file below root into one trash entry; returns the entry id."""
        root = Path(root).resolve(strict=True)
        if manager := getattr(self.catalog, 'protection', None):
            manager.check_separate(root)
        if root.anchor == str(root) or root.is_relative_to(self.store.folder) or self.store.folder.is_relative_to(root):
            raise ValueError('Тази папка не може да се почисти.')
        for archive in self.catalog.settings.value['archives']:
            if archive.get('path') and (root == Path(archive['path']).resolve() or root.is_relative_to(Path(archive['path']).resolve()) or Path(archive['path']).resolve().is_relative_to(root)):
                raise ValueError('Папка от архива не може да се почиства като източник.')
        files = list(walk(root))
        if planned is not None and set(files) != planned.keys():
            raise ValueError('Съдържанието на папката се промени. Прегледай я отново.')
        referenced = self.referenced()
        if referenced and any(self._key(path) in referenced for path in files):
            raise ValueError('Папката съдържа оригинали на архив без преместване.')
        if manager and manager.enabled:
            manager.guard({checked[path][0] if checked and path in checked else digest(path) for path in files}, independent=True)
        try:
            with self._entry(root, label, len(files)) as (manifest, storage):
                for group in batched(files, 64):
                    pending = []
                    for path in group:
                        if cancel is not None and cancel.is_set():
                            raise InterruptedError('Почистването е спряно.')
                        stat = path.stat()
                        if planned is not None and signature(stat) != planned[path]:
                            raise ValueError('Променен файл след прегледа: ' + path.name)
                        if checked and path in checked:
                            # Recheck both handles against the approved hash during removal.
                            value, keep = checked[path]
                        else:
                            value = digest(path)
                            keep = self.verified_copy(path, value, outside=root)
                        pending.append(self._prepare(path, stat, root, storage, value, keep))
                    self._remove_batch(manifest, pending, cancel=cancel)
                    if progress:
                        progress(len(manifest['items']), len(files), 'Почистване на източника (в кошчето)')
        finally:
            self._prune(root)
        self.catalog.events.emit('archive.changed')
        items = manifest['items']
        return dict(entry=manifest['id'] if items else None, removed=len(items), stored=sum(i['stored'] for i in items))

    def protected(self, path):
        """'data' for a path inside the program's data folder, 'archive' for one inside
        the folder of any archive, otherwise None. ``path`` must already be resolved."""
        manager = getattr(self.catalog, 'protection', None)
        if manager and any(path.is_relative_to(Path(t['path'])) for t in manager.config['targets']):
            return 'backup'
        data = Path(self.store.folder).resolve()
        if path == data or path.is_relative_to(data):
            return 'data'
        for archive in self.catalog.settings.value['archives']:
            if archive.get('path') and path.is_relative_to(Path(archive['path']).resolve()):
                return 'archive'
        return None

    @staticmethod
    def _key(path):
        return os.path.normcase(str(Path(path).resolve()))

    def referenced(self):
        """Normalised locations of every active record of a reference archive."""
        found = set()
        with self.store.db() as db:
            for table in ('files', 'assets'):
                for row in db.execute(f"SELECT archive,json_extract(meta,'$.location') FROM {table} WHERE deleted=0 AND json_valid(meta) AND json_extract(meta,'$.location') IS NOT NULL"):
                    if self.catalog.is_reference(row[0]):
                        try:
                            found.add(self._key(row[1]))
                        except (OSError, ValueError, RuntimeError):
                            continue
        return found

    def refuse(self, path, referenced=None):
        """Raise for a file that must never be removed as an import source.
        ``referenced`` may hold the result of referenced() for a batch of files."""
        path = Path(path)
        if path.is_symlink():
            raise ValueError('Връзките към файлове не се преместват.')
        path = path.resolve(strict=True)
        kind = self.protected(path)
        if kind == 'backup':
            raise ValueError('Резервните копия не могат да се местят като източници.')
        if kind == 'data':
            raise ValueError('Файл от папката с базата не може да се премести.')
        if kind == 'archive':
            raise ValueError('Файл от архив не може да се премести като източник.')
        if self._key(path) in (self.referenced() if referenced is None else referenced):
            raise ValueError('Файлът е в архив без преместване и не може да се премести.')
        return path

    @staticmethod
    def groups(files):
        """Files grouped by drive, so each drive gets its own trash entry."""
        result = {}
        for path in files:
            result.setdefault(Path(path).anchor, []).append(Path(path))
        return list(result.values())

    def discard(self, paths, label, expected=None, copies=None, referenced=None, progress=None):
        """Send imported originals to the trash, one restorable entry per drive.

        Same safety as clean(): files inside an archive, the data folder or a
        reference archive are refused, a file with an owned archive copy of the same
        SHA-256 is only remembered by hash and any other file is copied into the trash;
        the copy is read back from the disk before the original is removed.
        ``expected`` maps a path to the hash its archive copy was verified against;
        a changed original stays in place. ``copies`` maps a path to its verified
        archive copy; that copy is read again, and unless it is sound the original stays. ``referenced`` may hold the result of referenced() already read for
        this import, so the reference records are read once. Problems are reported per file."""
        expected = {str(Path(k)): v for k, v in (expected or {}).items()}
        copies = {str(Path(k)): Path(v) for k, v in (copies or {}).items()}
        errors, files, wanted, targets = [], [], {}, {}
        referenced = self.referenced() if referenced is None else referenced
        for original in dict.fromkeys(map(Path, paths)):
            try:
                path = self.refuse(original, referenced)
            except (OSError, ValueError) as error:
                errors.append(dict(path=str(original), problem=str(error)))
                continue
            if path not in wanted:
                wanted[path] = expected.get(str(original))
                if str(original) in copies:
                    targets[path] = copies[str(original)]
                files.append(path)
        manager = getattr(self.catalog, 'protection', None)
        if manager and manager.enabled:
            manager.guard({wanted[p] or digest(p) for p in files}, independent=True)
        entries, removed = [], 0
        offset = 0
        for group in self.groups(files):
            entry, count = self._discard_group(group, wanted, label, errors, targets,
                                               progress=progress, offset=offset, total=len(files))
            offset += len(group)
            removed += count
            if entry:
                entries.append(entry)
        if entries:
            self.catalog.events.emit('archive.changed')
        return dict(entry=entries[0] if entries else None, entries=entries, removed=removed, errors=errors)

    def verified_copy(self, path, value, target=None, outside=None):
        """Return the copy to lock and recheck when removing the original."""
        try:
            if target is not None:
                # The import already verified this file on disk. Check both live
                # handles once more at removal, after the journal write.
                return target
            target = self.catalog.archived_path(value, outside, owned=True)
            if target and target.is_file() and not target.samefile(path) and on_disk(target, value):
                return target
        except OSError:
            pass
        return None

    def _discard_group(self, files, wanted, label, errors, targets=None, *, progress=None, offset=0, total=None):
        targets = targets or {}
        root = Path(os.path.commonpath([p.parent for p in files]))
        removed, emptied = 0, []
        with self._entry(root, label, len(files)) as (manifest, storage):
            for group in batched(enumerate(files, 1), 64):
                pending = []
                for index, path in group:
                    if progress:
                        progress(offset + index, total)
                    try:
                        stat = path.stat()
                        value = wanted.get(path) if path in targets else None
                        if not value:
                            value = digest(path)
                            if wanted.get(path) and value != wanted[path]:
                                raise OSError('Файлът е променен след копирането.')
                        keep = self.verified_copy(path, value, targets.get(path))
                        if path in targets and not keep:
                            raise OSError('няма проверено копие на ' + path.name)
                        pending.append(self._prepare(path, stat, root, storage, value, keep))
                    except (OSError, ValueError) as error:
                        errors.append(dict(path=str(path), problem=str(error)))
                sides = []
                for path in self._remove_batch(manifest, pending, errors):
                    removed += 1
                    emptied.append(path.parent)
                    side = companion_path(path)
                    if side.exists() and not side.is_symlink() and side.resolve() not in wanted:
                        try:
                            sides.append(self._prepare(side.resolve(), side.stat(), root, storage, digest(side), None))
                        except (OSError, ValueError) as error:
                            errors.append(dict(path=str(side), problem=str(error)))
                self._remove_batch(manifest, sides, errors)
        for folder in sorted(set(emptied), key=lambda f: -len(f.parts)):
            while folder != root and folder.is_relative_to(root):
                try:
                    folder.rmdir()
                except OSError:
                    break
                folder = folder.parent
        return (manifest['id'] if manifest['items'] else None), removed

    @staticmethod
    def _prepare(path, stat, root, storage, value, keep):
        """Locate or make a recovery copy without removing anything."""
        relative = path.relative_to(root).as_posix()
        item = dict(relative=relative, hash=value, size=stat.st_size, mtime=stat.st_mtime_ns, stored=False)
        if not keep:
            target = within(storage, relative, existing=False)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
            if not on_disk(target, value):
                target.unlink(missing_ok=True)
                raise OSError('Копието в кошчето не съвпада: ' + relative)
            item['stored'] = True
        now = path.stat()
        if (now.st_size, now.st_mtime_ns) != (stat.st_size, stat.st_mtime_ns):
            raise OSError('Файлът се промени по време на преместването: ' + relative)
        return path, keep or target, item

    def _remove_batch(self, manifest, pending, errors=None, cancel=None):
        # Commit all paths before the first removal. After a crash, restore
        # accepts an unremoved file only when its saved hash still matches.
        from Core.storage_native import remove_verified
        if not pending:
            return []
        items = manifest['items']
        self._save(dict(manifest, items=items + [item for _, _, item in pending]), 'staged')
        removed = []
        for path, target, item in pending:
            if cancel is not None and cancel.is_set():
                raise InterruptedError('Почистването е спряно.')
            items.append(item)
            try:
                remove_verified(path, target, item['hash'])
            except (OSError, ValueError) as error:
                items.pop()
                if errors is None:
                    raise
                errors.append(dict(path=str(path), problem=str(error)))
            else:
                removed.append(path)
        return removed

    def _storage(self, manifest):
        entry = manifest['id']
        if len(entry) != 32 or not entry.isalnum() or manifest.get('zip') != 'source-' + entry:
            raise ValueError('Невалиден запис в кошчето.')
        return within(self.folder, manifest['zip'], existing=False)

    def restore(self, manifest):
        root = Path(manifest['root'])
        storage = self._storage(manifest)
        restored, problems = 0, []
        for item in manifest['items']:
            target = root
            try:
                target = within(root, item['relative'], existing=False)
                if self.protected(target):
                    raise ValueError('Целта за възстановяване вече се използва от архива.')
                if target.exists():
                    if digest(target) == item['hash']:
                        restored += 1
                        continue
                    raise FileExistsError('На мястото вече има друг файл.')
                try:
                    source = within(storage, item['relative']) if item['stored'] else self.catalog.archived_path(item['hash'])
                except FileNotFoundError:
                    source = None
                if source is None or not source.is_file() or digest(source) != item['hash']:
                    manager = getattr(self.catalog, 'protection', None)
                    source = manager.healthy_copy(item['hash']) if manager else None
                if source is None:
                    raise FileNotFoundError('Не е намерено здраво копие за възстановяване.')
                target.parent.mkdir(parents=True, exist_ok=True)
                temporary = target.with_name('.astroarchive-' + uuid.uuid4().hex + '.partial')
                try:
                    shutil.copy2(source, temporary)
                    if not on_disk(temporary, item['hash']):  # the copy in the trash goes next
                        raise OSError('Възстановеното копие не съвпада.')
                    from Core.storage_native import move
                    if move(temporary, target):
                        raise FileExistsError('Мястото за възстановяване е заето.')
                finally:
                    temporary.unlink(missing_ok=True)
                restored += 1
            except (OSError, ValueError) as error:
                problems.append(dict(path=str(target), problem=str(error)))
        if problems:
            raise ValueError(f'Възстановени {restored} файла; {len(problems)} не можаха: ' + problems[0]['problem'])
        shutil.rmtree(storage, ignore_errors=True)
        with self.store.db() as db:
            db.execute('DELETE FROM trash WHERE id=?', (manifest['id'],))
        return dict(restored=True, files=restored)

    def empty(self, manifest):
        shutil.rmtree(self._storage(manifest), ignore_errors=True)

    def _save(self, manifest, state):
        with self.store.db() as db:
            saved = db.execute('UPDATE trash SET manifest=?, state=? WHERE id=?', (json.dumps(manifest, ensure_ascii=False), state, manifest['id']))
            if saved.rowcount != 1:
                raise OSError('Записът за възстановяване вече не е наличен.')

    @staticmethod
    def _prune(root: Path):
        """Remove folders left empty, deepest first, including root itself."""
        for parent, dirs, files in sorted(os.walk(root), key=lambda e: -len(Path(e[0]).parts)):
            try:
                Path(parent).rmdir()
            except OSError:
                pass
