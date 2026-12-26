"""Cleaning a source: an original is removed only after its copy was read back from the disk.

    python Tools/check_cleanup.py

Works only in temporary folders. Checks:
  - "Всичко и почисти" with sound copies: the source is gone, nothing is stored twice, and a
    restore from the trash brings every file back byte for byte;
  - an archive copy damaged on the disk (same size and date, so its record looks right) never
    costs the original: an import, copying or moving, leaves it in place; clean() and discard()
    of a file with no copy named by the import keep its own bytes in the trash;
  - a file that exists nowhere else is listed in the trash before its original is removed;
  - an original changed while its copy is read stays in place;
  - a file that cannot be removed stays, and is not listed as removed;
  - a read-only copy is not trusted unseen and its attribute and date stay as they were;
  - the list of a large folder is not written again after every file."""
from __future__ import annotations
import contextlib
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(1, str(ROOT / 'Tools'))
from Backend.Foundation.runtime import Store, Settings, Events, digest  # noqa: E402
from Backend.Archive import archives  # noqa: E402
from Backend.Archive.catalog import Catalog  # noqa: E402
from Backend.Archive.sources import importer, layouts  # noqa: E402
from check_scan import fits  # noqa: E402

failures = []
NONE, STEP = threading.Event(), (lambda *a: None)


def check(name, condition, detail=''):
    print(('OK   ' if condition else 'FAIL ') + name + (f'  ({detail})' if detail else ''), flush=True)
    if not condition:
        failures.append(name)


@contextlib.contextmanager
def world(frames=3, notes=1):
    """An empty archive and a source folder: (catalog, archive folder, source folder, its bytes)."""
    base = Path(tempfile.mkdtemp(prefix='astro-cleanup-check-'))
    data, root, source = base / 'Data', base / 'Archive', base / 'Source' / 'M42'
    for folder in (data, root, source):
        folder.mkdir(parents=True)
    store = Store(data)
    try:
        settings = Settings(store)
        entry = next(a for a in settings.value['archives'] if a['id'] == 'frames')
        entry.update(archives.normalize(dict(entry, path=str(root))))
        for n in range(frames):
            (source / f'light_{n:03}.fit').write_bytes(fits('M42', '2026-10-01') + os.urandom(50_000))
        for n in range(notes):  # no archive takes this format: its only other copy is in the trash
            (source / f'note_{n:03}.xyz').write_bytes(os.urandom(5_000))
        yield Catalog(store, settings, Events(settings.core)), root, source, {p.name: p.read_bytes() for p in source.iterdir()}
    finally:
        store.close()
        for path in base.rglob('*'):
            if path.is_file():
                path.chmod(stat.S_IWRITE)
        shutil.rmtree(base, ignore_errors=True)


def bring_in(catalog, source):
    outcome = catalog.import_files(sorted(str(p) for p in source.glob('*.fit')), NONE, STEP, forced_archive='frames', mode='copy')
    catalog.wait_verified(60)
    return [Path(root_of(catalog)) / r for r in relatives(catalog)] if not outcome['errors'] else []


def root_of(catalog):
    return next(a for a in catalog.settings.value['archives'] if a['id'] == 'frames')['path']


def relatives(catalog):
    with catalog.store.db() as db:
        return [r[0] for r in db.execute("SELECT relative FROM files WHERE archive='frames' AND deleted=0 ORDER BY relative")]


def damage(path):
    """Other bytes at the same size and date, as a bad disk or a power cut leaves them."""
    before = path.stat()
    with path.open('r+b') as stream:
        stream.seek(-1000, os.SEEK_END)
        stream.write(b'\0' * 1000)
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))


def same(source, original):
    return {p.name: p.read_bytes() for p in source.iterdir()} == original if source.is_dir() else False


def all_clean(catalog, source):
    return importer.run(catalog, layouts.detect(source), dict(preset='all-clean', archiveId='frames'), NONE, STEP)


def entries(catalog):
    return [e for e in catalog.trash_list() if e.get('kind') == 'source']


def main():
    with world(notes=0) as (catalog, root, source, original):
        report = all_clean(catalog, source)
        check('почистване: здрави копия, източникът е в кошчето', report['cleaned'] and not source.exists(), str(report['kept'] or report['errors'] or ''))
        items = [i for e in entries(catalog) for i in e['items']]
        check('почистване: снимка с копие в архива не се пази два пъти', len(items) == len(original) and not any(i['stored'] for i in items))
        for entry in report['trash']:
            catalog.restore(entry)
        check('връщане: всеки файл е на мястото си байт по байт', same(source, original))

    with world(notes=0) as (catalog, root, source, original):
        damage(bring_in(catalog, source)[0])
        report = all_clean(catalog, source)
        check('внос с почистване: повредено копие в архива, източникът остава', same(source, original) and report['kept'])

    for name in ('clean', 'discard'):
        with world() as (catalog, root, source, original):
            copies = bring_in(catalog, source)
            damage(copies[0])
            if name == 'clean':
                entry = catalog.source_cleanup.clean(source)['entry']
            else:
                entry = catalog.source_cleanup.discard(sorted(source.iterdir()), 'проба')['entry']
            try:
                catalog.restore(entry)
            except (OSError, ValueError) as error:
                print('     ', error)
            check(f'{name}: повредено копие в архива, оригиналът се връща от кошчето', same(source, original))

    with world(notes=0) as (catalog, root, source, original):
        bring_in(catalog, source)
        path = source / 'light_000.fit'
        copy = catalog.archived_path(digest(path), owned=True)
        damage(copy)
        outcome = catalog.source_cleanup.discard([path], 'проба', copies={str(path): copy})
        check('преместване: копието му в архива е повредено, оригиналът остава на място', same(source, original) and len(outcome['errors']) == 1 and not entries(catalog))

    for name in ('clean', 'discard'):
        with world(frames=0, notes=3) as (catalog, root, source, original):
            unlisted, unlink = [], os.unlink
            def watched(path, *args, **kwargs):
                if Path(path).parent == source:
                    listed = {i['relative'] for e in entries(catalog) for i in e['items']}
                    if Path(path).name not in listed:
                        unlisted.append(Path(path).name)
                return unlink(path, *args, **kwargs)
            os.unlink = watched
            try:
                getattr(catalog.source_cleanup, name)(source if name == 'clean' else sorted(source.iterdir()), 'проба')
            finally:
                os.unlink = unlink
            check(f'{name}: файлът е записан в кошчето, преди да се изтрие', not unlisted and not any(source.glob('*')), ', '.join(unlisted))

    with world(frames=0, notes=2) as (catalog, root, source, original):
        with (source / 'note_001.xyz').open('rb'):  # open without delete sharing: Windows refuses to remove it
            outcome = catalog.source_cleanup.discard(sorted(source.iterdir()), 'проба')
        listed = [i['relative'] for e in entries(catalog) for i in e['items']]
        check('отказано триене: файлът остава и не е записан като изтрит',
              (source / 'note_001.xyz').read_bytes() == original['note_001.xyz'] and listed == ['note_000.xyz'] and len(outcome['errors']) == 1, str(listed))

    for name in ('clean', 'discard'):
        with world(frames=1, notes=0) as (catalog, root, source, original):
            bring_in(catalog, source)
            path, verified = source / 'light_000.fit', catalog.source_cleanup.verified_copy
            def edited(*args, **kwargs):  # another program saves the original while its copy is read
                with path.open('ab') as stream:
                    stream.write(b'new')
                return verified(*args, **kwargs)
            catalog.source_cleanup.verified_copy = edited
            with contextlib.suppress(OSError):
                getattr(catalog.source_cleanup, name)(source if name == 'clean' else [path], 'проба')
            check(f'{name}: оригинал, променен по време на проверката, остава', path.is_file() and path.read_bytes().endswith(b'new'))

    with world(notes=0) as (catalog, root, source, original):
        copies = bring_in(catalog, source)
        copies[0].chmod(stat.S_IREAD)
        before = [(p.stat().st_mtime_ns, p.stat().st_mode) for p in copies]
        entry = catalog.source_cleanup.clean(source)['entry']
        check('копие само за четене: датата и правата му не се променят', before == [(p.stat().st_mtime_ns, p.stat().st_mode) for p in copies])
        catalog.restore(entry)
        check('копие само за четене: оригиналите се връщат', same(source, original))

    with world(frames=150, notes=0) as (catalog, root, source, original):
        bring_in(catalog, source)
        saves, save = [], catalog.source_cleanup._save
        catalog.source_cleanup._save = lambda *a: (saves.append(1), save(*a))
        catalog.source_cleanup.clean(source)
        check('голяма папка: списъкът не се записва след всеки файл', len(saves) < 50, f'{len(saves)} записа за 150 файла')

    print('ГРЕШКИ: ' + ', '.join(failures) if failures else 'Всичко е наред.')
    return 1 if failures else 0


if __name__ == '__main__':
    raise SystemExit(main())
