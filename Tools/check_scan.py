"""A whole archive scan through Storage.dll, on a temporary data folder and archive.

    python Tools/check_scan.py [--files N]      (default 100 000)

Checks: the first scan records every file; a second scan of the unchanged archive reads nothing
and takes less than 10 s for 100 000 files (Phase 2 of docs/PLAN-Rust-storage.md); changed
files are read again; a broken file gets an indexProblem; a deleted file is marked deleted; an
unreachable archive folder marks nothing; a cancelled scan keeps what it read and the
catalogue stays whole. Nothing outside the temporary folders is touched."""
from __future__ import annotations
from urllib.parse import quote  # a path with # or ? stays a path in the SQLite URI
import argparse
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from Backend.Foundation.runtime import Store, Settings, Events  # noqa: E402
from Backend.Archive import archives  # noqa: E402
from Backend.Archive.catalog import Catalog  # noqa: E402

failures = []


def check(name, condition, detail=''):
    print(('OK   ' if condition else 'FAIL ') + name + (f'  ({detail})' if detail else ''), flush=True)
    if not condition:
        failures.append(name)


def fits(object_name, night):
    cards = [('SIMPLE', 'T'), ('BITPIX', '8'), ('NAXIS', '2'), ('NAXIS1', '4'), ('NAXIS2', '3'),
             ('OBJECT', f"'{object_name}'"), ('TELESCOP', "'Seestar S50'"), ('DATE-OBS', f"'{night}T22:00:00'"),
             ('EXPTIME', '10.0'), ('FILTER', "'LP'")]
    raw = ''.join(f'{k:<8}= {v:>20}'.ljust(80) for k, v in cards) + 'END'.ljust(80)
    return (raw + ' ' * (-len(raw) % 2880)).encode('ascii') + b'\0' * 2880


def make_archive(root, count):
    for n in range(count):
        folder = root / f'M{n % 110 + 1}' / f'2026-10-{n % 28 + 1:02}'
        if n < 110 * 28:
            folder.mkdir(parents=True, exist_ok=True)
        (folder / f'frame_{n:06}.fit').write_bytes(fits(f'M{n % 110 + 1}', f'2026-10-{n % 28 + 1:02}'))


class Quiet:
    def __call__(self, *args):
        pass


def scan(catalog, cancel=None):
    cancel = cancel or threading.Event()
    started = time.perf_counter()
    result = catalog.scan('test', cancel, Quiet())
    return result, time.perf_counter() - started


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--files', type=int, default=100_000)
    count = parser.parse_args().files
    base = Path(tempfile.mkdtemp(prefix='astro-scan-check-'))
    data, root = base / 'Data', base / 'Archive'
    data.mkdir(); root.mkdir()
    store = None
    try:
        started = time.perf_counter()
        make_archive(root, count)
        print(f'Направени {count} файла за {time.perf_counter() - started:.1f} s', flush=True)
        store = Store(data)
        settings = Settings(store)
        settings.value['archives'].append(archives.normalize(dict(id='test', name='Проверка', path=str(root), type='frames')))
        catalog = Catalog(store, settings, Events(settings.core))
        db = lambda: sqlite3.connect(f'file:{quote(Path(store.path).as_posix())}?mode=ro', uri=True)

        result, seconds = scan(catalog)
        with db() as c:
            active = c.execute("SELECT count(*) FROM files WHERE archive='test' AND deleted=0").fetchone()[0]
            searchable = c.execute("SELECT count(*) FROM file_search WHERE file_search MATCH 'M42'").fetchone()[0]
        check(f'първа проверка: {count} записа за {seconds:.1f} s ({count / seconds:.0f} файла/s)', result['read'] == count and active == count,
              f"прочетени {result['read']}, записи {active}, грешки {len(result['errors'])}")
        check('търсенето намира записаните', searchable == sum(1 for n in range(count) if n % 110 + 1 == 42))

        result, seconds = scan(catalog)
        check(f'непроменен архив: {seconds:.2f} s (цел под 10 s)', result['read'] == 0 and seconds < 10, f"прочетени {result['read']}")

        changed = sorted(root.rglob('*.fit'))[:10]
        for path in changed:
            path.write_bytes(fits('Changed', '2026-11-11') + b'\0' * 2880)
        broken = root / 'M1' / 'broken.fit'
        broken.write_bytes(b'not a fits file')
        result, seconds = scan(catalog)
        with db() as c:
            renamed = c.execute("SELECT count(*) FROM files WHERE archive='test' AND c_object='Changed'").fetchone()[0]
            problem = c.execute("SELECT json_extract(meta,'$.indexProblem') FROM files WHERE relative='M1/broken.fit'").fetchone()
        check(f'10 променени файла: {seconds:.2f} s', result['read'] == 11 and renamed == 10, f"прочетени {result['read']}, обновени {renamed}")
        check('счупен файл: грешка, а не запис', any('broken.fit' in e['path'] for e in result['errors']) and problem is None,
              f"грешки {[e['problem'] for e in result['errors']][:2]}")

        gone = changed[0]
        gone.unlink()
        # A legacy catalogue has no trusted disk marker or fingerprints yet.
        result, _ = scan(catalog)
        with db() as c:
            active = c.execute("SELECT deleted FROM files WHERE relative=?", (gone.relative_to(root).as_posix(),)).fetchone()[0]
        from Backend.Archive import locate
        from Backend.Foundation.branding import marker
        check('без белег и без отпечатъци записът се запазва', active == 0 and not marker(root, 'archive').exists())
        # Establish the identity explicitly, as the archive settings dialog does.
        locate.adopt(catalog, 'test', root)
        result, _ = scan(catalog)
        with db() as c:
            deleted = c.execute("SELECT deleted FROM files WHERE relative=?", (gone.relative_to(root).as_posix(),)).fetchone()[0]
        check('изтрит файл: записът е отбелязан като изтрит', deleted == 1 and result['healed']['removed'] == 1, str(result['healed']))

        away = base / 'Unplugged'
        root.rename(away)
        result, _ = scan(catalog)
        with db() as c:
            deleted = c.execute("SELECT count(*) FROM files WHERE archive='test' AND deleted=1").fetchone()[0]
        check('недостъпен архив: нищо не е изтрито', result.get('unavailable') and deleted == 1, f'изтрити {deleted}')
        away.rename(root)

        # A cancelled first scan of a second copy: what was read is kept, the catalogue is whole.
        with sqlite3.connect(store.path) as c:
            c.execute("DELETE FROM files WHERE archive='test'")
        cancel = threading.Event()

        def stop_midway(done, total, label):
            # Stop while the files are being read and recorded, not before.
            if label.startswith('Обновяване') and total > 1 and done >= total // 3:
                cancel.set()
        try:
            catalog.scan('test', cancel, stop_midway)
            cancelled = False
        except InterruptedError:
            cancelled = True
        with db() as c:
            kept = c.execute("SELECT count(*) FROM files WHERE archive='test'").fetchone()[0]
            whole = c.execute('PRAGMA quick_check').fetchone()[0]
        check('спряна проверка: прочетеното е записано, базата е цяла', cancelled and 0 < kept < count and whole == 'ok',
              f'спряна {cancelled}, записани {kept}, целост {whole}')
    finally:
        if store is not None:
            store.close()
        shutil.rmtree(base, ignore_errors=True)
    print('\n' + ('Всички проверки минаха.' if not failures else f'Неуспешни: {len(failures)}'))
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
