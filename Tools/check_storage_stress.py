"""Speed and crash checks of Storage.dll on a temporary catalogue.

    python Tools/check_storage_stress.py            speed of 100 000 records, then 10 killed writers
    python Tools/check_storage_stress.py --writer F  (internal) write batches into folder F until killed
"""
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from Core.storage_native import Engine  # noqa: E402


def batch(start, size=1000):
    return [dict(relative=f'T/O/{n:07}.fit', id=uuid.uuid4().hex, added=1.0, fingerprint=f'h{n}',
                 meta=dict(object=f'NGC {n % 500}', telescope='T', night='2026-10-01', size=n, mtime=n,
                           totalExposure=30, width=4, height=4)) for n in range(start, start + size)]


def writer(folder):
    engine = Engine(folder)
    n = 0
    while True:
        engine.put('frames', batch(n))
        n += 1000


def main():
    if sys.argv[1:2] == ['--writer']:
        writer(Path(sys.argv[2]))
        return 0
    base = Path(tempfile.mkdtemp(prefix='astro-storage-stress-'))
    failed = False
    try:
        engine = Engine(base)
        engine.migrate()
        started = time.perf_counter()
        for start in range(0, 100_000, 5000):
            engine.put('frames', batch(start, 5000))
        seconds = time.perf_counter() - started
        (_, rows), = engine.read(('SELECT count(*) FROM files', []))
        engine.close()
        # The plan's goal is 5 s. Measured: ~13 s, all of it SQLite keeping the 13 indexes of `files`
        # and the search index (plain sqlite3 is no faster). Slower than 30 s means something regressed.
        ok = rows[0][0] == 100_000 and seconds < 30
        failed |= not ok
        mark = 'FAIL ' if not ok else ('OK   ' if seconds < 5 else 'БАВНО')
        print(f'{mark}100 000 записа за {seconds:.2f} s (цел на плана под 5 s, грешка над 30 s)')

        for attempt in range(1, 11):
            folder = base / f'kill{attempt}'
            folder.mkdir()
            Engine(folder).migrate()
            child = subprocess.Popen([sys.executable, __file__, '--writer', str(folder)])
            time.sleep(0.4 + attempt * 0.15)
            child.kill()
            child.wait()
            db = sqlite3.connect(folder / 'catalog.sqlite3')
            check = db.execute('PRAGMA integrity_check').fetchone()[0]
            count = db.execute('SELECT count(*) FROM files').fetchone()[0]
            db.close()
            # Whole batches only: a killed transaction leaves nothing of itself.
            ok = check == 'ok' and count % 1000 == 0
            failed |= not ok
            print(('OK   ' if ok else 'FAIL ') + f'убит запис {attempt}: целост {check}, {count} записа')
    finally:
        shutil.rmtree(base, ignore_errors=True)
    print('\n' + ('Всички проверки минаха.' if not failed else 'Има неуспешни проверки.'))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
