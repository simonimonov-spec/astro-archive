"""Recoverable cleanup of a source folder after its import.

A cleaned folder becomes one entry in the program's trash. Files that already
have an exact copy (same SHA-256) in an archive are not copied again: the entry
remembers the hash and a restore takes the bytes from the archive copy. Every
other file (previews, Siril intermediates, unknown files) is copied into the
trash and verified before its original is removed.
"""
from __future__ import annotations
import json, os, shutil, time, uuid
from pathlib import Path
from Backend.Foundation.runtime import digest, within
from Backend.Foundation.branding import companion as companion_path
from Backend.Archive.sources.layouts import walk


class SourceCleanup:
    def __init__(self, catalog):
        self.catalog = catalog
        self.store = catalog.store

    @property
    def folder(self):
        folder = self.store.folder / 'Trash'
        folder.mkdir(exist_ok=True)
        return folder

    def clean(self, root, label=None, cancel=None, progress=None):
        """Move every file below root into one trash entry; returns the entry id."""
        root = Path(root).resolve(strict=True)
        if root.anchor == str(root) or root == self.store.folder or root.is_relative_to(self.store.folder):
            raise ValueError('Тази папка не може да се почисти.')
        for archive in self.catalog.settings.value['archives']:
            if archive.get('path') and (root == Path(archive['path']).resolve() or root.is_relative_to(Path(archive['path']).resolve()) or Path(archive['path']).resolve().is_relative_to(root)):
                raise ValueError('Папка от архива не може да се почиства като източник.')
        files = list(walk(root))
        entry = uuid.uuid4().hex
        storage = self.folder / ('source-' + entry)
        items = []
        manifest = dict(id=entry, kind='source', root=str(root), zip=storage.name, created=time.time(),
                        originalName=(label or root.name) + f' ({len(files)})',
                        file=dict(archive='source', relative=str(root)), items=items, hash='')
        with self.store.db() as db:
            db.execute('INSERT INTO trash VALUES(?,?,?)', (entry, json.dumps(manifest, ensure_ascii=False), 'staged'))
        removed = 0
        try:
            for index, path in enumerate(files, 1):
                if cancel is not None and cancel.is_set():
                    raise InterruptedError('Почистването е спряно.')
                relative = path.relative_to(root).as_posix()
                stat = path.stat()
                value = digest(path)
                item = dict(relative=relative, hash=value, size=stat.st_size, mtime=stat.st_mtime_ns, stored=False)
                if not self.catalog.archived(value, outside=root, owned=True):
                    target = within(storage, relative, existing=False)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, target)
                    if digest(target) != value:
                        target.unlink(missing_ok=True)
                        raise OSError('Копието в кошчето не съвпада: ' + relative)
                    item['stored'] = True
                if digest(path) != value:
                    raise OSError('Файлът се промени по време на почистването: ' + relative)
                path.unlink()
                items.append(item)
                removed += 1
                self._save(manifest, 'staged')
                if progress:
                    progress(index, len(files), 'Почистване на източника (в кошчето)')
        finally:
            self._save(manifest, 'trashed' if items else 'staged')
            if not items:
                with self.store.db() as db:
                    db.execute('DELETE FROM trash WHERE id=?', (entry,))
                shutil.rmtree(storage, ignore_errors=True)
            self._prune(root)
        self.catalog.events.emit('archive.changed')
        return dict(entry=entry if items else None, removed=removed, stored=sum(i['stored'] for i in items))

    def protected(self, path):
        """'data' for a path inside the program's data folder, 'archive' for one inside
        the folder of any archive, otherwise None. ``path`` must already be resolved."""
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
        SHA-256 is only remembered by hash, any other file is copied into the trash
        and verified, and every original is hashed again right before it is removed.
        ``expected`` maps a path to the hash its archive copy was verified against;
        a changed original stays in place. ``copies`` maps a path to its verified
        archive copy; that copy is hashed again before the original is only remembered
        by hash. ``referenced`` may hold the result of referenced() already read for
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

    def _verified_copy(self, path, value, target):
        """Whether an archive copy other than ``path`` holds exactly these bytes."""
        if target is not None:
            try:
                return target.is_file() and target.resolve() != path and digest(target) == value
            except OSError:
                return False
        copy = self.catalog.archived_path(value, owned=True)
        return copy is not None and copy.resolve() != path

    def _discard_group(self, files, wanted, label, errors, targets=None, *, progress=None, offset=0, total=None):
        targets = targets or {}
        root = Path(os.path.commonpath([p.parent for p in files]))
        entry = uuid.uuid4().hex
        storage = self.folder / ('source-' + entry)
        items = []
        manifest = dict(id=entry, kind='source', root=str(root), zip=storage.name, created=time.time(),
                        originalName=(label or root.name) + f' ({len(files)})',
                        file=dict(archive='source', relative=str(root)), items=items, hash='')
        with self.store.db() as db:
            db.execute('INSERT INTO trash VALUES(?,?,?)', (entry, json.dumps(manifest, ensure_ascii=False), 'staged'))
        removed, emptied = 0, []
        try:
            for index, path in enumerate(files, 1):
                # Report between files, outside the verified removal and its manifest update.
                if progress:
                    progress(offset + index, total)
                try:
                    value = digest(path)
                    if wanted.get(path) and value != wanted[path]:
                        raise OSError('Файлът е променен след копирането; оставен е на мястото си.')
                    keep = self._verified_copy(path, value, targets.get(path))
                    self._remove(path, root, storage, items, manifest, value, keep=keep)
                    removed += 1
                    emptied.append(path.parent)
                except (OSError, ValueError) as error:
                    errors.append(dict(path=str(path), problem=str(error)))
                    continue
                side = companion_path(path)
                if side.exists() and not side.is_symlink() and side.resolve() not in wanted:
                    try:
                        self._remove(side.resolve(), root, storage, items, manifest, digest(side), keep=False)
                    except (OSError, ValueError) as error:
                        errors.append(dict(path=str(side), problem=str(error)))
        finally:
            self._save(manifest, 'trashed' if items else 'staged')
            if not items:
                with self.store.db() as db:
                    db.execute('DELETE FROM trash WHERE id=?', (entry,))
                shutil.rmtree(storage, ignore_errors=True)
        for folder in sorted(set(emptied), key=lambda f: -len(f.parts)):
            while folder != root and folder.is_relative_to(root):
                try:
                    folder.rmdir()
                except OSError:
                    break
                folder = folder.parent
        return (entry if items else None), removed

    def _remove(self, path, root, storage, items, manifest, value, keep):
        """Store (unless an owned archive copy exists), verify, re-hash and unlink one file."""
        relative = path.relative_to(root).as_posix()
        stat = path.stat()
        item = dict(relative=relative, hash=value, size=stat.st_size, mtime=stat.st_mtime_ns, stored=False)
        if not keep:
            target = within(storage, relative, existing=False)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
            if digest(target) != value:
                target.unlink(missing_ok=True)
                raise OSError('Копието в кошчето не съвпада: ' + relative)
            item['stored'] = True
        if digest(path) != value:
            raise OSError('Файлът се промени по време на преместването: ' + relative)
        path.unlink()
        items.append(item)
        self._save(manifest, 'staged')

    def restore(self, manifest):
        root = Path(manifest['root'])
        storage = self.folder / manifest['zip']
        restored, problems = 0, []
        for item in manifest['items']:
            target = root / item['relative']
            try:
                if target.exists():
                    if digest(target) == item['hash']:
                        restored += 1
                        continue
                    raise FileExistsError('На мястото вече има друг файл.')
                source = within(storage, item['relative']) if item['stored'] else self.catalog.archived_path(item['hash'])
                if source is None:
                    raise FileNotFoundError('Копието в архива вече го няма.')
                target.parent.mkdir(parents=True, exist_ok=True)
                temporary = target.with_name('.astroarchive-' + uuid.uuid4().hex + '.partial')
                try:
                    shutil.copy2(source, temporary)
                    if digest(temporary) != item['hash']:
                        raise OSError('Възстановеното копие не съвпада.')
                    os.replace(temporary, target)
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
        shutil.rmtree(self.folder / manifest['zip'], ignore_errors=True)

    def _save(self, manifest, state):
        with self.store.db() as db:
            db.execute('UPDATE trash SET manifest=?, state=? WHERE id=?', (json.dumps(manifest, ensure_ascii=False), state, manifest['id']))

    @staticmethod
    def _prune(root: Path):
        """Remove folders left empty, deepest first, including root itself."""
        for parent, dirs, files in sorted(os.walk(root), key=lambda e: -len(Path(e[0]).parts)):
            try:
                Path(parent).rmdir()
            except OSError:
                pass
