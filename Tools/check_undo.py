"""Phase 3 (docs/PLAN-Rust-storage.md): Ctrl+Z for moving in the archive and for the trash.

    python Tools/check_undo.py

Works only in temporary folders. Imports frames into an empty archive, then:
  - moves one into another folder (its header follows the folder), undoes the move: the file
    is back in its place byte for byte, with its record (same id); redoes: it is moved again,
    exactly as after the first move;
  - an undo stops before touching anything when the moved file was changed since;
  - a move whose bytes stay (renaming the files of a folder) is a hard link, not a copy: the file is the
    saved original under another name; its undo and redo copy nothing either; an error while
    installing puts the file back (rollback of a linked install);
  - paste as copy, undone: the copies go to the trash, the originals stay; redo brings the
    copies back; a copy changed since stops the undo;
  - sends files to the trash, undoes (restored, same bytes), redoes (in the trash again)."""
from __future__ import annotations
import hashlib
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(1, str(ROOT / 'Tools'))
from Backend.Foundation.runtime import Store, Settings, Events  # noqa: E402
from Backend.Archive import archives  # noqa: E402
from Backend.Archive.catalog import Catalog  # noqa: E402
from Backend.Archive.editing import ArchiveEditor  # noqa: E402
from check_scan import fits  # noqa: E402

failures = []


def check(name, condition, detail=''):
    print(('OK   ' if condition else 'FAIL ') + name + (f'  ({detail})' if detail else ''), flush=True)
    if not condition:
        failures.append(name)


def sha256(path):
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def row(catalog, ident):
    with catalog.store.db() as db:
        found = db.execute('SELECT archive, relative, deleted FROM files WHERE id=?', (ident,)).fetchone()
    return tuple(found) if found else None


def main():
    base = Path(tempfile.mkdtemp(prefix='astro-undo-check-'))
    data, root, source = base / 'Data', base / 'Archive', base / 'Source'
    for folder in (data, root, source):
        folder.mkdir()
    store = Store(data)
    try:
        settings = Settings(store)
        frames = next(a for a in settings.value['archives'] if a['id'] == 'frames')
        frames.update(archives.normalize(dict(frames, path=str(root))))
        catalog = Catalog(store, settings, Events(settings.core))
        editor = ArchiveEditor(catalog)
        none, step = threading.Event(), (lambda *a: None)
        for n, name in enumerate(('M42', 'M42', 'M31', 'M31')):
            (source / f'light_{n}.fit').write_bytes(fits(name, '2026-10-01') + os.urandom(200_000))
        catalog.import_files(sorted(str(p) for p in source.iterdir()), none, step, forced_archive='frames', mode='copy')
        catalog.wait_verified(60)
        catalog.scan('frames', none, step, wait=True)
        with store.db() as db:
            rows = [dict(r) for r in db.execute("SELECT id, relative FROM files WHERE archive='frames' AND deleted=0 ORDER BY relative")]
        m42 = next(r for r in rows if '/M42/' in r['relative'])
        m31 = next(r for r in rows if '/M31/' in r['relative'])
        before = root / m42['relative']
        original = sha256(before)

        # Move an M42 frame into the M31 folder: its OBJECT follows the folder.
        target_folder = (root / m31['relative']).parent.relative_to(root).as_posix()
        preview = editor.move_preview('frames', [m42['relative']], 'frames', target_folder)
        moved = editor.commit(preview['token'], none, step, confirmed=True)
        catalog.scan('frames', none, step, wait=True)
        where = row(catalog, m42['id'])
        after = root / where[1]
        moved_hash = sha256(after)
        check('преместването: файлът е в новата папка', where[1].startswith(target_folder + '/') and not before.exists())
        check('преместването промени заглавката (OBJECT следва папката)', moved_hash != original)

        undone = editor.undo('frames', moved['token'], none, step)
        catalog.scan('frames', none, step, wait=True)
        check('отмяна: файлът е на мястото си байт по байт', before.exists() and sha256(before) == original and not after.exists())
        check('отмяна: записът е същият (същият номер), на старото място', row(catalog, m42['id']) == ('frames', m42['relative'], 0))
        check('отмяна: в архива няма скрити остатъци освен резервните копия',
              not [p for p in root.rglob('*.partial')] and not [p for p in root.rglob('.astroarchive-staged*')])

        redone = editor.undo('frames', undone['token'], none, step)
        catalog.scan('frames', none, step, wait=True)
        check('повтори: файлът е преместен отново, точно както след първото преместване',
              after.exists() and sha256(after) == moved_hash and not before.exists() and row(catalog, m42['id']) == ('frames', where[1], 0))

        # A file changed after the move: its undo stops and touches nothing.
        with after.open('r+b') as stream:
            stream.seek(-10, os.SEEK_END)
            stream.write(b'0123456789')
        changed = sha256(after)
        try:
            editor.undo('frames', redone['token'], none, step)
            stopped = False
        except (ValueError, OSError):
            stopped = True
        check('отмяна след промяна на файла: спряна, нищо не е пипнато', stopped and sha256(after) == changed and not before.exists())

        # A move whose bytes stay: a second name of the file, no copy.
        catalog.scan('frames', none, step, wait=True)
        with store.db() as db:
            rows = [dict(r) for r in db.execute("SELECT id, relative FROM files WHERE archive='frames' AND deleted=0 ORDER BY relative")]
        plain = next(r for r in rows if '/M42/' in r['relative'])
        start = root / plain['relative']
        start_hash = sha256(start)
        night = Path(plain['relative']).parent.as_posix()
        preview = editor.rename_preview('frames', night, [], 'r-{filename}')
        linked = editor.commit(preview['token'], none, step, confirmed=True)
        catalog.scan('frames', none, step, wait=True)
        moved_to = root / row(catalog, plain['id'])[1]
        backup = root / '.astroarchive-edits' / linked['token'] / 'originals' / plain['relative']
        check('преместване без промяна: връзка към същия файл, без копие',
              moved_to.exists() and not start.exists() and sha256(moved_to) == start_hash and moved_to.samefile(backup),
              row(catalog, plain['id'])[1])
        back = editor.undo('frames', linked['token'], none, step)
        catalog.scan('frames', none, step, wait=True)
        check('отмяна на връзката: файлът е на мястото си, пак без копие',
              start.exists() and not moved_to.exists() and sha256(start) == start_hash and start.samefile(backup)
              and row(catalog, plain['id']) == ('frames', plain['relative'], 0))
        again = editor.undo('frames', back['token'], none, step)
        catalog.scan('frames', none, step, wait=True)
        check('повтори: преместен отново, същият файл', moved_to.exists() and not start.exists() and moved_to.samefile(backup))
        editor.undo('frames', again['token'], none, step)
        catalog.scan('frames', none, step, wait=True)

        # An error while installing a linked move: the file goes back, nothing is lost.
        def failing(done, total, text):
            if text == 'Записване и подреждане':
                raise OSError('изкуствена грешка')
        preview = editor.rename_preview('frames', night, [], 'r-{filename}')
        try:
            editor.commit(preview['token'], none, failing, confirmed=True)
            failed = False
        except OSError:
            failed = True
        check('грешка при поставяне на връзка: файлът е върнат, целта е махната',
              failed and start.exists() and sha256(start) == start_hash and not moved_to.exists() and not editor.pending_edits('frames'))

        # Simulate another filesystem by refusing only the final hard link.
        from unittest.mock import patch
        link = os.link
        def other_disk(source_path, dest_path, *args, **kwargs):
            if Path(dest_path) == moved_to:
                raise OSError('other volume')
            return link(source_path, dest_path, *args, **kwargs)
        preview = editor.rename_preview('frames', night, [], 'r-{filename}')
        failed = False
        with patch.object(os, 'link', side_effect=other_disk):
            try:
                editor.commit(preview['token'], none, failing, confirmed=True)
            except OSError:
                failed = True
        check('отказ след копиране на друг том: върнат оригинал и освободен журнал',
              failed and start.exists() and sha256(start) == start_hash and not moved_to.exists() and not editor.pending_edits('frames'))

        # Paste as copy, undone: the copies go to the trash, the originals stay.
        catalog.scan('frames', none, step, wait=True)
        target_folder = (root / m31['relative']).parent.relative_to(root).as_posix()
        preview = editor.move_preview('frames', [plain['relative']], 'frames', target_folder, as_copy=True)
        copied = editor.commit(preview['token'], none, step, confirmed=True)
        catalog.scan('frames', none, step, wait=True)
        with store.db() as db:
            count = lambda: db.execute("SELECT COUNT(*) FROM files WHERE archive='frames' AND deleted=0").fetchone()[0]
            with_copy = count()
        copies = [p for p in (root / target_folder).iterdir() if p.suffix == '.fit' and p.name.startswith(start.stem)]
        copy_hash = sha256(copies[0]) if copies else None
        undone = editor.undo('frames', copied['token'], none, step)
        catalog.scan('frames', none, step, wait=True)
        with store.db() as db:
            without = db.execute("SELECT COUNT(*) FROM files WHERE archive='frames' AND deleted=0").fetchone()[0]
        check('отмяна на копие: копието е в кошчето, оригиналът е на мястото си',
              len(copies) == 1 and not copies[0].exists() and start.exists() and sha256(start) == start_hash
              and without == with_copy - 1 and len(undone['trashed']) == 1)
        for entry in undone['trashed']:
            catalog.restore(entry)
        check('повтори копието: върнато от кошчето', copies[0].exists() and sha256(copies[0]) == copy_hash)

        preview = editor.move_preview('frames', [plain['relative']], 'frames', target_folder, as_copy=True)
        copied = editor.commit(preview['token'], none, step, confirmed=True)
        catalog.scan('frames', none, step, wait=True)
        fresh = [p for p in (root / target_folder).iterdir() if p.suffix == '.fit' and p.name.startswith(start.stem) and p != copies[0]]
        with fresh[0].open('r+b') as stream:
            stream.seek(-10, os.SEEK_END)
            stream.write(b'9876543210')
        try:
            editor.undo('frames', copied['token'], none, step)
            stopped = False
        except ValueError:
            stopped = True
        check('отмяна на променено копие: спряна, копието е на мястото си', stopped and fresh[0].exists())

        # The trash: undo restores, redo sends back.
        catalog.scan('frames', none, step, wait=True)
        victim = root / m31['relative']
        kept = sha256(victim)
        entries = catalog.trash([m31['id']], confirmed=True)['trashed']
        check('в кошчето: файлът го няма в архива', not victim.exists() and len(entries) == 1)
        places = [(m['file']['archive'], m['file']['relative']) for e in entries for m in catalog.trash_list(e)]
        for entry in entries:
            catalog.restore(entry)
        with store.db() as db:
            ids = [r[0] for a, rel in places for r in db.execute('SELECT id FROM files WHERE archive=? AND relative=? AND deleted=0', (a, rel))]
        check('отмяна на кошчето: файлът е върнат същият, със запис', victim.exists() and sha256(victim) == kept and len(ids) == 1)
        again = catalog.trash(ids, confirmed=True)['trashed']
        check('повтори: файлът е в кошчето отново', not victim.exists() and len(again) == 1)
    finally:
        store.close()
        shutil.rmtree(base, ignore_errors=True)
    print('\n' + ('Всички проверки минаха.' if not failures else f'Неуспешни: {len(failures)}'))
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
