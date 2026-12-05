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
                if not self.catalog.archived(value):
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
