"""The daily copy of the catalogue (Backend/Foundation/backup.py).

    python Tools/check_backup.py

Works only in temporary folders. Checks:
  - one sound copy a day, in one file; the second time the same day nothing is written;
  - put back in place of the catalogue it opens with the same records and decisions;
  - the last 7 copies stay, the oldest goes, other files in the folder are not touched;
  - a copy finishes while the program keeps writing;
  - a damaged catalogue or a full disk gives a message and never costs a good copy;
  - the background thread makes the copy, reports a problem and stops at once."""
from __future__ import annotations
import collections
import contextlib
import datetime
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from Backend.Foundation import backup  # noqa: E402
from Backend.Foundation.runtime import Store  # noqa: E402
from Core import archive_native  # noqa: E402

failures = []
DAY = datetime.date(2026, 12, 23)


def check(name, condition, detail=''):
    print(('OK   ' if condition else 'FAIL ') + name + (f'  ({detail})' if detail else ''), flush=True)
    if not condition:
        failures.append(name)


@contextlib.contextmanager
def catalogue(records=1000):
    base = Path(tempfile.mkdtemp(prefix='astro-backup-check-'))
    store = Store(base / 'Data')
    try:
        for start in range(0, records, 1000):
            ids = archive_native.put_files(store.path, 'frames', [
                dict(relative=f'M31/{n}.fit', id=uuid.uuid4().hex, added=1.0, fingerprint=f'h{n}',
                     meta=dict(object='M31', night='2026-10-01', size=n, mtime=n, totalExposure=1, width=4, height=4,
                               headers={'NOTE': 'x' * 500})) for n in range(start, start + 1000)])
        with store.db() as db:
            db.execute("INSERT INTO decisions VALUES(?,'approved',1)", (ids[0],))
        yield store
    finally:
        store.close()
        shutil.rmtree(base, ignore_errors=True)


def content(path):
    db = sqlite3.connect(path)
    try:
        return [db.execute(f'SELECT * FROM {table} ORDER BY 1').fetchall() for table in ('files', 'decisions')]
    finally:
        db.close()


def names(store):
    return sorted(p.name for p in (store.folder / 'Backups').iterdir())


def main():
    with catalogue() as store:
        made = backup.daily(store, DAY)
        check('първо копие: един файл с датата', names(store) == ['catalog-2026-12-23.sqlite3'] and made.name == names(store)[0], str(names(store)))
        check('първо копие: същите записи и оценки', content(made) == content(store.path))
        before = made.stat().st_mtime_ns
        check('същия ден: не се копира пак', backup.daily(store, DAY) is None and made.stat().st_mtime_ns == before)

        restored = store.folder.parent / 'Restored'
        restored.mkdir()
        shutil.copy2(made, restored / 'catalog.sqlite3')
        again = Store(restored)
        try:
            again.history('check')
            check('върнато копие: програмата го отваря и записва в него', content(again.path) == content(store.path))
        finally:
            again.close()

        other = store.folder / 'Backups' / 'catalog-моето копие.sqlite3'
        other.write_bytes(b'mine')
        for n in range(1, 10):
            backup.daily(store, DAY + datetime.timedelta(n))
        copies = [n for n in names(store) if n != other.name]
        check('пазят се последните 7', copies == [f'catalog-{DAY + datetime.timedelta(n)}.sqlite3' for n in range(3, 10)], str(copies))
        check('чужд файл в папката остава', other.read_bytes() == b'mine')

        # A clock set back: today's copy is kept although the others carry later dates.
        early = backup.daily(store, DAY - datetime.timedelta(400))
        check('върнат часовник: днешното копие остава', early.is_file() and len(names(store)) == 8)

    with catalogue(records=10_000) as store:
        stop = threading.Event()
        def write():
            while not stop.is_set():
                store.history('check')
        writer = threading.Thread(target=write)
        writer.start()
        made = []
        copier = threading.Thread(target=lambda: made.append(backup.daily(store, DAY)), daemon=True)
        started = time.perf_counter()
        copier.start()
        copier.join(10)
        seconds = time.perf_counter() - started
        stop.set()
        writer.join()
        copier.join()
        check('копието свършва, докато програмата пише', seconds < 10 and made and made[0].is_file(), f'{seconds:.2f} s')

    with catalogue() as store:
        good = backup.daily(store, DAY)
        usage = shutil.disk_usage
        shutil.disk_usage = lambda path: collections.namedtuple('usage', 'total used free')(10**12, 10**12 - 1000, 1000)
        try:
            backup.daily(store, DAY + datetime.timedelta(1))
            problem = ''
        except OSError as error:
            problem = str(error)
        finally:
            shutil.disk_usage = usage
        check('пълен диск: съобщение и нито един нов файл', 'място' in problem and names(store) == [good.name], problem)

        for n in range(1, 7):
            backup.daily(store, DAY + datetime.timedelta(n))
        kept = names(store)
        with store.db() as db:
            db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
            page = db.execute("SELECT rootpage FROM sqlite_master WHERE name='files'").fetchone()[0]
            size = db.execute('PRAGMA page_size').fetchone()[0]
        with store.path.open('r+b') as stream:  # a bad place on the disk, inside the table of the frames
            stream.seek((page - 1) * size)
            stream.write(b'\xff' * size)
        problems = []
        service = backup.Daily(store, type('Events', (), dict(emit=lambda self, name, **fields: problems.append((name, fields))))(), delay=0)
        service.today = lambda: DAY + datetime.timedelta(30)
        service.start()
        for _ in range(100):
            if problems:
                break
            time.sleep(0.05)
        started = time.perf_counter()
        service.stop()
        check('повредена база: добрите копия остават', names(store) == kept and len(kept) == 7, str(names(store)))
        check('повредена база: идва съобщение', bool(problems) and problems[0][0] == 'action.problem' and problems[0][1]['message'], str(problems[:1]))
        check('нишката спира веднага', time.perf_counter() - started < 2 and not service.thread.is_alive())

    with catalogue() as store:
        service = backup.Daily(store, None, delay=0)
        service.start()
        for _ in range(100):
            if (store.folder / 'Backups').is_dir() and any(n.endswith('.sqlite3') for n in names(store)):
                break
            time.sleep(0.05)
        service.stop()
        check('във фона: днешното копие е направено', names(store) == [f'catalog-{datetime.date.today()}.sqlite3'], str(names(store)))
        idle = backup.Daily(store, None)
        idle.start()
        started = time.perf_counter()
        idle.stop()
        check('затваряне преди копието: без чакане', time.perf_counter() - started < 1)

    print('ГРЕШКИ: ' + ', '.join(failures) if failures else 'Всичко е наред.')
    return 1 if failures else 0


if __name__ == '__main__':
    raise SystemExit(main())
