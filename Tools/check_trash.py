"""The trash of decision Р1 (docs/PLAN-Rust-storage.md): (б) a rename into the archive's hidden
.astroarchive-trash folder, with (а) the ZIP in Data/Trash as the fallback.

    python Tools/check_trash.py

Works only in temporary folders. Checks: a file goes to the trash without being copied and comes
back with the same fingerprint; scans neither see nor lose it; a damaged copy in the trash or an
occupied original place stops a restore without changing anything; an interrupted move (journal
row 'staged') can still be restored; a permanent delete removes only that entry; another disk
falls back to the ZIP, which restores too; the time for a large file, (б) against (а)."""
from __future__ import annotations
from urllib.parse import quote  # a path with # or ? stays a path in the SQLite URI
import ctypes
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(1, str(ROOT / 'Tools'))
from Backend.Foundation.runtime import Store, Settings, Events, digest  # noqa: E402
from Backend.Archive import archives  # noqa: E402
from Backend.Archive.catalog import Catalog  # noqa: E402
from Core import storage_native  # noqa: E402
from check_scan import fits  # noqa: E402

failures = []


def check(name, condition, detail=''):
    print(('OK   ' if condition else 'FAIL ') + name + (f'  ({detail})' if detail else ''), flush=True)
    if not condition:
        failures.append(name)


def hidden(path):
    return bool(ctypes.windll.kernel32.GetFileAttributesW(str(path)) & 0x2)


def review_of_91ff712(catalog, store, settings, root, trash_root, db):
    """Findings 1-7 of the review of commit 91ff712 (Codex)."""
    import types
    import Backend.Archive.catalog as catalog_module
    def active():
        return {rel: ident for ident, rel in db().execute("SELECT id,relative FROM files WHERE deleted=0")}
    def write(sql, *args):
        with sqlite3.connect(store.path) as connection:
            connection.execute(sql, args)
    def manifest_of(entry):
        return json.loads(db().execute('SELECT manifest FROM trash WHERE id=?', (entry,)).fetchone()[0])
    def refused(action, kinds=(OSError, ValueError)):
        try:
            action()
        except kinds:
            return True
        return False
    rel = 'M42/2026-10-06/frame_5.fit'
    image, side = root / rel, root / (rel + '.astroarchive.json')
    side.write_text('{"object": "M42"}', encoding='utf-8')
    catalog.scan('test', threading.Event(), lambda *a: None)
    image_hash, side_hash = digest(image), digest(side)

    # № 1. The metadata were moved, then reading them fails: both files come back, no row is left.
    real_digest = catalog_module.digest
    def failing(path):
        if Path(path).name == 'metadata.json':
            raise OSError('четенето е неуспешно')
        return real_digest(path)
    catalog_module.digest = failing
    try:
        failed = refused(lambda: catalog.trash([active()[rel]], confirmed=True))
    finally:
        catalog_module.digest = real_digest
    check('№ 1: грешка след преместването на метаданните връща и двата файла',
          failed and digest(image) == image_hash and digest(side) == side_hash and not catalog.trash_list()
          and not any(trash_root.glob('*/metadata.json')))
    # № 1, the old place of the metadata taken meanwhile: the row stays and still restores.
    def failing_taken(path):
        if Path(path).name == 'metadata.json':
            side.write_text('{"object": "друг"}', encoding='utf-8')
            raise OSError('четенето е неуспешно')
        return real_digest(path)
    catalog_module.digest = failing_taken
    try:
        failed = refused(lambda: catalog.trash([active()[rel]], confirmed=True))
    finally:
        catalog_module.digest = real_digest
    kept = catalog.trash_list()
    check('№ 1: заето място на метаданните: записът остава и сочи към тях',
          failed and len(kept) == 1 and (trash_root / kept[0]['id'] / 'metadata.json').exists()
          and digest(image) == image_hash and side.read_text(encoding='utf-8') == '{"object": "друг"}')
    side.unlink()
    catalog.restore(kept[0]['id'])
    check('№ 1: след освобождаване метаданните се възстановяват', digest(side) == side_hash and not catalog.trash_list())

    # № 2. A purge interrupted after the rename: the row says 'purging' and the next one finishes it.
    entry, = catalog.trash([active()[rel]], confirmed=True)['trashed']
    real_rmtree = catalog_module.shutil.rmtree
    def die(*a, **k):
        raise SystemExit('убит')
    catalog_module.shutil.rmtree = die
    try:
        catalog.empty_trash(True, entry)
    except SystemExit:
        pass
    finally:
        catalog_module.shutil.rmtree = real_rmtree
    state = catalog.trash_list(entry)[0]['state']
    check('№ 2: прекъснато изтриване: записът е "purging", папката е purge-<id>',
          state == 'purging' and (trash_root / ('purge-' + entry)).exists() and not (trash_root / entry).exists())
    check('№ 2: започнато изтриване не се възстановява', refused(lambda: catalog.restore(entry)))
    catalog.empty_trash(True)
    check('№ 2: следващото изпразване го завършва', not catalog.trash_list(entry) and not (trash_root / ('purge-' + entry)).exists())

    # № 3. The stored name in the manifest points outside: restore refuses and touches nothing.
    rel = 'M42/2026-10-05/frame_4.fit'
    outside = root / 'M42' / '2026-10-02' / 'frame_1.fit'
    outside_hash = digest(outside)
    entry, = catalog.trash([active()[rel]], confirmed=True)['trashed']
    good = manifest_of(entry)
    for bad in ('../../M42/2026-10-02/frame_1.fit', str(outside), 'sub/image.fit', 'image.fit/..'):
        write('UPDATE trash SET manifest=? WHERE id=?', json.dumps(dict(good, image=bad), ensure_ascii=False), entry)
        check(f'№ 3: път извън записа ({bad[:30]}): отказ', refused(lambda: catalog.restore(entry))
              and digest(outside) == outside_hash and not (root / rel).exists())
    write('UPDATE trash SET manifest=? WHERE id=?', json.dumps(good, ensure_ascii=False), entry)

    # № 4. Entry A names the folder of entry B: neither purge nor restore reaches B.
    other, = catalog.trash([active()['M42/2026-10-02/frame_1.fit']], confirmed=True)['trashed']
    write('UPDATE trash SET manifest=? WHERE id=?', json.dumps(dict(good, folder=Catalog.TRASH_FOLDER + '/' + other), ensure_ascii=False), entry)
    check('№ 4: чужда папка в записа: отказ при изтриване', refused(lambda: catalog.empty_trash(True, entry))
          and (trash_root / other).exists() and catalog.trash_list(other))
    write('UPDATE trash SET manifest=? WHERE id=?', json.dumps(dict(good, id=other), ensure_ascii=False), entry)
    check('№ 4: чужд номер в записа не води до чужда папка', catalog.trash_list(entry)[0]['id'] == entry)
    write('UPDATE trash SET manifest=? WHERE id=?', json.dumps(good, ensure_ascii=False), entry)
    # A bulk empty passes over the unfinished one ('staged') and purges only finished entries.
    write("UPDATE trash SET state='staged' WHERE id=?", other)
    # № 5. A folder purge-<anything> that is no entry's survives.
    notes = trash_root / 'purge-notes'
    notes.mkdir(); (notes / 'бележка.txt').write_text('мое', encoding='utf-8')
    catalog.empty_trash(True)
    check('№ 4: незавършен запис оцелява при изпразване', (trash_root / other).exists() and catalog.trash_list(other))
    check('№ 5: несвързана папка purge-notes оцелява', (notes / 'бележка.txt').exists() and not (trash_root / entry).exists())
    shutil.rmtree(notes)
    write("UPDATE trash SET state='trashed' WHERE id=?", other)
    catalog.restore(other)

    # № 6. An archive with entries in the trash is not removed from the settings.
    from Core.app import App
    entry, = catalog.trash([active()['M42/2026-10-02/frame_1.fit']], confirmed=True)['trashed']
    fake = types.SimpleNamespace(settings=settings, catalog=catalog, store=store, events=catalog.events)
    check('№ 6: архив с кадри в кошчето не се премахва',
          refused(lambda: App.remove_archive(fake, dict(archiveId='test', confirmed=True)), (ValueError,))
          and any(a['id'] == 'test' for a in settings.value['archives']))
    catalog.restore(entry)

    # № 7. A scan's write of a file that went to the trash after it was read does not bring it back.
    rel = 'M42/2026-10-02/frame_1.fit'
    row = catalog.record(active()[rel])
    entry, = catalog.trash([row['id']], confirmed=True)['trashed']
    late = dict(relative=rel, path=str(root / rel), meta=dict(row['meta']), added=1.0, fingerprint=None, reference=False, id='0' * 32)
    store.engine.put('test', [late])
    check('№ 7: закъснял запис от сканиране не връща кадъра от кошчето',
          db().execute('SELECT deleted FROM files WHERE relative=?', (rel,)).fetchone()[0] == 1)
    catalog.restore(entry)
    check('№ 7: след възстановяване има точно един активен кадър',
          db().execute('SELECT count(*) FROM files WHERE relative=? AND deleted=0', (rel,)).fetchone()[0] == 1)


def main():
    base = Path(tempfile.mkdtemp(prefix='astro-trash-check-'))
    data, root = base / 'Data', base / 'Archive'
    data.mkdir(); root.mkdir()
    store = None
    try:
        for n in range(6):
            folder = root / 'M42' / f'2026-10-0{n + 1}'
            folder.mkdir(parents=True)
            (folder / f'frame_{n}.fit').write_bytes(fits('M42', f'2026-10-0{n + 1}') + bytes([n]) * 2880)
        side = root / 'M42' / '2026-10-01' / 'frame_0.fit.astroarchive.json'
        side.write_text(json.dumps(dict(tag=dict(kind='astro'))), encoding='utf-8')
        big = root / 'M31' / 'big.fit'
        big.parent.mkdir()
        with big.open('wb') as out:
            out.write(fits('M31', '2026-10-10'))
            for _ in range(50):
                out.write(os.urandom(8 * 1024 * 1024))  # 400 MB that does not compress
        store = Store(data)
        settings = Settings(store)
        settings.value['archives'].append(archives.normalize(dict(id='test', name='Проверка', path=str(root), type='frames')))
        catalog = Catalog(store, settings, Events(settings.core))
        catalog.scan('test', threading.Event(), lambda *a: None)
        db = lambda: sqlite3.connect(f'file:{quote(Path(store.path).as_posix())}?mode=ro', uri=True)
        ids = {rel: ident for ident, rel in db().execute("SELECT id,relative FROM files WHERE deleted=0")}
        trash_root = root / Catalog.TRASH_FOLDER

        # 1. Into the trash and back.
        rel = 'M42/2026-10-01/frame_0.fit'
        original = root / rel
        before, side_before = digest(original), digest(side)
        entry, = catalog.trash([ids[rel]], confirmed=True)['trashed']
        manifest, = catalog.trash_list(entry)
        stored = trash_root / entry / manifest['image']
        check('кошче (б): файлът е преместен в скритата папка на архива',
              manifest.get('storage') == 'folder' and stored.exists() and not original.exists() and not side.exists()
              and (trash_root / entry / 'metadata.json').exists() and hidden(trash_root) and manifest['state'] == 'trashed')
        check('кошче (б): записът е изтрит от каталога',
              db().execute('SELECT deleted FROM files WHERE id=?', (ids[rel],)).fetchone()[0] == 1)
        scan = catalog.scan('test', threading.Event(), lambda *a: None)
        check('проверка на архива не вижда кошчето', scan['read'] == 0 and
              db().execute("SELECT count(*) FROM files WHERE relative LIKE '.astroarchive-trash%'").fetchone()[0] == 0)
        catalog.restore(entry)
        check('възстановяване: същият отпечатък, на същото място, записът е активен',
              digest(original) == before and digest(side) == side_before and not (trash_root / entry).exists()
              and db().execute('SELECT deleted FROM files WHERE relative=?', (rel,)).fetchone()[0] == 0
              and not catalog.trash_list(entry))

        # 2. A damaged copy in the trash: nothing is restored.
        ids = {rel: ident for ident, rel in db().execute("SELECT id,relative FROM files WHERE deleted=0")}
        rel = 'M42/2026-10-02/frame_1.fit'
        entry, = catalog.trash([ids[rel]], confirmed=True)['trashed']
        stored = trash_root / entry / catalog.trash_list(entry)[0]['image']
        good = stored.read_bytes()
        stored.write_bytes(good[:-1] + b'X')
        try:
            catalog.restore(entry); refused = False
        except OSError:
            refused = True
        check('повреден файл в кошчето: отказ, нищо не е пипнато', refused and stored.exists() and not (root / rel).exists()
              and catalog.trash_list(entry)[0]['state'] == 'trashed')
        stored.write_bytes(good)

        # 3. The original place is taken by another file: nothing is replaced.
        (root / rel).write_bytes(b'other file')
        try:
            catalog.restore(entry); refused = False
        except FileExistsError:
            refused = True
        check('заето старо място: отказ, другият файл е непокътнат', refused and (root / rel).read_bytes() == b'other file' and stored.exists())
        (root / rel).unlink()
        catalog.restore(entry)
        check('след освобождаване се възстановява', (root / rel).read_bytes() == good)

        # 4. Interrupted after the rename (journal 'staged'): it can be restored.
        ids = {rel: ident for ident, rel in db().execute("SELECT id,relative FROM files WHERE deleted=0")}
        rel = 'M42/2026-10-03/frame_2.fit'
        real_execute = None
        original_trash_in_place = Catalog._trash_in_place

        def crash_after_move(self, row, source, side_path, manifest):
            # The rename happens, then the process "dies" before the journal says 'trashed'.
            real_move = storage_native.move
            def move_then_die(a, b, hide_parent=False):
                result = real_move(a, b, hide_parent)
                raise SystemExit('убит')
            storage_native.move = move_then_die
            try:
                return original_trash_in_place(self, row, source, side_path, manifest)
            finally:
                storage_native.move = real_move
        Catalog._trash_in_place = crash_after_move
        try:
            catalog.trash([ids[rel]], confirmed=True)
        except SystemExit:
            pass
        finally:
            Catalog._trash_in_place = original_trash_in_place
        staged = [m for m in catalog.trash_list() if m['state'] == 'staged']
        check('прекъснато след преместването: записът в дневника остава', len(staged) == 1 and not (root / rel).exists())
        try:
            catalog.empty_trash(True, staged[0]['id']); purged = True
        except ValueError:
            purged = False
        check('незавършен запис не се трие окончателно', not purged and (trash_root / staged[0]['id']).exists())
        catalog.restore(staged[0]['id'])
        check('незавършеният запис се възстановява', (root / rel).exists()
              and db().execute('SELECT deleted FROM files WHERE relative=?', (rel,)).fetchone()[0] == 0)

        # 5. A permanent delete removes only its entry.
        ids = {rel: ident for ident, rel in db().execute("SELECT id,relative FROM files WHERE deleted=0")}
        one = catalog.trash([ids['M42/2026-10-04/frame_3.fit']], confirmed=True)['trashed'][0]
        two = catalog.trash([ids['M42/2026-10-05/frame_4.fit']], confirmed=True)['trashed'][0]
        catalog.empty_trash(True, one)
        check('окончателно изтриване: само избраният запис', not (trash_root / one).exists() and (trash_root / two).exists()
              and [m['id'] for m in catalog.trash_list()] == [two])
        catalog.restore(two)

        # 5б. A read-only file (archived FITS often are) is purged whole, with its metadata.
        ids = {rel: ident for ident, rel in db().execute("SELECT id,relative FROM files WHERE deleted=0")}
        rel = 'M42/2026-10-01/frame_0.fit'
        os.chmod(root / rel, 0o444); os.chmod(side, 0o444)
        entry, = catalog.trash([ids[rel]], confirmed=True)['trashed']
        catalog.empty_trash(True, entry)
        check('окончателно изтриване на файл само за четене', not (trash_root / entry).exists()
              and not list(trash_root.glob('purge-*')) and not catalog.trash_list(entry))

        review_of_91ff712(catalog, store, settings, root, trash_root, db)

        # 6. Another disk: the ZIP in Data/Trash, which restores too. Then the time of both for 400 MB.
        ids = {rel: ident for ident, rel in db().execute("SELECT id,relative FROM files WHERE deleted=0")}
        real_move = storage_native.move
        storage_native.move = lambda a, b, hide_parent=False: 'otherDisk'
        try:
            started = time.perf_counter()
            entry, = catalog.trash([ids['M31/big.fit']], confirmed=True)['trashed']
            zip_seconds = time.perf_counter() - started
        finally:
            storage_native.move = real_move
        manifest, = catalog.trash_list(entry)
        check('друг диск: резерва (а), ZIP в Data/Trash', manifest.get('storage') is None and (data / 'Trash' / manifest['zip']).exists()
              and not big.exists() and not (trash_root / entry).exists())
        big_hash = manifest['hash']
        catalog.restore(entry)
        check('ZIP се възстановява със същия отпечатък', digest(big) == big_hash)
        ids = {rel: ident for ident, rel in db().execute("SELECT id,relative FROM files WHERE deleted=0")}
        started = time.perf_counter()
        entry, = catalog.trash([ids['M31/big.fit']], confirmed=True)['trashed']
        folder_seconds = time.perf_counter() - started
        check(f'400 MB: (б) {folder_seconds:.2f} s, (а) ZIP {zip_seconds:.2f} s', folder_seconds < zip_seconds / 2)
        catalog.restore(entry)
        check('базата е цяла', db().execute('PRAGMA quick_check').fetchone()[0] == 'ok')
    finally:
        if store is not None:
            store.close()
        shutil.rmtree(base, ignore_errors=True)
    print('\n' + ('Всички проверки минаха.' if not failures else f'Неуспешни: {len(failures)}'))
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
