"""Recoverable cleanup of a source folder after its import.

A cleaned folder becomes one entry in the program's trash. Files that already
have an exact copy (same SHA-256) in an archive are not copied again: the entry
remembers the hash and a restore takes the bytes from the archive copy. Every
other file (previews, Siril intermediates, unknown files) is copied into the
trash. Either copy is read back from the disk before the original is removed.
"""
from __future__ import annotations
import contextlib, json, os, shutil, time, uuid
from pathlib import Path
from Backend.Foundation.runtime import digest, within
from Backend.Foundation.branding import companion as companion_path
from Backend.Archive.sources.layouts import walk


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

    def clean(self, root, label=None, cancel=None, progress=None, fresh=None):
        """Move every file below root into one trash entry; returns the entry id.
        ``fresh`` holds the archive copies verified_copy() has just read back."""
        root = Path(root).resolve(strict=True)
        if root.anchor == str(root) or root == self.store.folder or root.is_relative_to(self.store.folder):
            raise ValueError('Тази папка не може да се почисти.')
        for archive in self.catalog.settings.value['archives']:
            if archive.get('path') and (root == Path(archive['path']).resolve() or root.is_relative_to(Path(archive['path']).resolve()) or Path(archive['path']).resolve().is_relative_to(root)):
                raise ValueError('Папка от архива не може да се почиства като източник.')
        files = list(walk(root))
        try:
            with self._entry(root, label, len(files)) as (manifest, storage):
                for index, path in enumerate(files, 1):
                    if cancel is not None and cancel.is_set():
                        raise InterruptedError('Почистването е спряно.')
                    stat, value = path.stat(), digest(path)
                    self._remove(path, stat, root, storage, manifest, value, keep=self.verified_copy(path, value, fresh=fresh, outside=root))
                    if progress:
                        progress(index, len(files), 'Почистване на източника (в кошчето)')
        finally:
            self._prune(root)
        self.catalog.events.emit('archive.changed')
        items = manifest['items']
        return dict(entry=manifest['id'] if items else None, removed=len(items), stored=sum(i['stored'] for i in items))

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

    def discard(self, paths, label, expected=None, copies=None, referenced=None, progress=None, fresh=None):
        """Send imported originals to the trash, one restorable entry per drive.

        Same safety as clean(): files inside an archive, the data folder or a
        reference archive are refused, a file with an owned archive copy of the same
        SHA-256 is only remembered by hash and any other file is copied into the trash;
        the copy is read back from the disk before the original is removed.
        ``expected`` maps a path to the hash its archive copy was verified against;
        a changed original stays in place. ``copies`` maps a path to its verified
        archive copy; that copy is read again, and unless it is sound the original stays. ``referenced`` may hold the result of referenced() already read for
        this import, so the reference records are read once. ``fresh`` maps an archive copy
        just read back from the disk by the import to (size, mtime, sha256): while its size and
        date are unchanged it is not read again. Problems are reported per file."""
        fresh = {os.path.normcase(str(k)): v for k, v in (fresh or {}).items()}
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
                                               progress=progress, offset=offset, total=len(files), fresh=fresh)
            offset += len(group)
            removed += count
            if entry:
                entries.append(entry)
        if entries:
            self.catalog.events.emit('archive.changed')
        return dict(entry=entries[0] if entries else None, entries=entries, removed=removed, errors=errors)

    @staticmethod
    def _unchanged_original(path, value, target, fresh):
        """The hash of an original whose bytes the import has just copied, read back from the
        disk and recorded, while it keeps the size and date of that copy (which took the
        original's date): it is not read again. None means: read it."""
        known = fresh and target is not None and value and fresh.get(os.path.normcase(str(target)))
        if not known or known[2] != value:
            return None
        try:
            stat = path.stat()
        except OSError:
            return None
        return value if (stat.st_size, stat.st_mtime_ns) == known[:2] else None

    def verified_copy(self, path, value, target=None, fresh=None, outside=None):
        """Whether an archive copy other than ``path`` (``target``, or the one recorded with this
        SHA-256 outside the folder ``outside``) holds exactly these bytes on the disk. A copy read
        back is remembered in ``fresh``: unchanged since, it is not read again."""
        try:
            target = target or self.catalog.archived_path(value, outside, owned=True)
            if target is None or not target.is_file() or target.resolve() == path:
                return False
            fresh, key, stat = {} if fresh is None else fresh, os.path.normcase(str(target)), target.stat()
            known = fresh.get(key)
            if known and (stat.st_size, stat.st_mtime_ns) == known[:2]:
                return known[2] == value
            if not on_disk(target, value):
                return False
            fresh[key] = (stat.st_size, stat.st_mtime_ns, value)
            return True
        except OSError:
            return False

    def _discard_group(self, files, wanted, label, errors, targets=None, *, progress=None, offset=0, total=None, fresh=None):
        targets = targets or {}
        root = Path(os.path.commonpath([p.parent for p in files]))
        removed, emptied = 0, []
        with self._entry(root, label, len(files)) as (manifest, storage):
            for index, path in enumerate(files, 1):
                # Report between files, outside the verified removal and its manifest update.
                if progress:
                    progress(offset + index, total)
                try:
                    stat = path.stat()
                    value = self._unchanged_original(path, wanted.get(path), targets.get(path), fresh) or digest(path)
                    if wanted.get(path) and value != wanted[path]:
                        raise OSError('Файлът е променен след копирането; оставен е на мястото си.')
                    keep = self.verified_copy(path, value, targets.get(path), fresh)
                    if path in targets and not keep:
                        raise OSError('няма проверено копие на ' + path.name)
                    self._remove(path, stat, root, storage, manifest, value, keep=keep)
                    removed += 1
                    emptied.append(path.parent)
                except (OSError, ValueError) as error:
                    errors.append(dict(path=str(path), problem=str(error)))
                    continue
                side = companion_path(path)
                if side.exists() and not side.is_symlink() and side.resolve() not in wanted:
                    try:
                        self._remove(side.resolve(), side.stat(), root, storage, manifest, digest(side), keep=False)
                    except (OSError, ValueError) as error:
                        errors.append(dict(path=str(side), problem=str(error)))
        for folder in sorted(set(emptied), key=lambda f: -len(f.parts)):
            while folder != root and folder.is_relative_to(root):
                try:
                    folder.rmdir()
                except OSError:
                    break
                folder = folder.parent
        return (manifest['id'] if manifest['items'] else None), removed

    def _remove(self, path, stat, root, storage, manifest, value, keep):
        """Store one file in the trash (unless its archive copy was verified), list it, unlink it.
        ``stat`` was taken before its SHA-256: with another size or date now it has changed."""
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
        # The manifest is the way back, so it is written before the file goes: at once for a file
        # kept only here, at most every 2 s for files whose bytes are in the archive.
        manifest['items'].append(item)
        saved = self.__dict__.setdefault('_saved', {})  # entry id -> time of its last save
        if not keep or time.monotonic() - saved.get(manifest['id'], 0) >= 2:
            saved[manifest['id']] = time.monotonic()
            self._save(manifest, 'staged')
        try:
            path.unlink()
        except OSError:  # open in another program or read-only: it stays, so it is not listed
            manifest['items'].pop()
            raise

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
                    if not on_disk(temporary, item['hash']):  # the copy in the trash goes next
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
