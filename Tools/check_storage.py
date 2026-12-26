"""Checks of Storage.dll against the Python code it replaces. Works only on temporary copies.

    python Tools/check_storage.py [path to a catalog.sqlite3 to test on a copy of]
"""
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import threading
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from Backend.Foundation import runtime  # noqa: E402
from Core import archive_native  # noqa: E402
from Core.storage_native import Engine, for_catalog  # noqa: E402

failures = []


def check(name, condition, detail=''):
    print(('OK   ' if condition else 'FAIL ') + name + (f' ({detail})' if detail and not condition else ''))
    if not condition:
        failures.append(name)


def schema_of(path):
    db = sqlite3.connect(path)
    try:
        rows = sorted(db.execute("SELECT type,name,tbl_name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"))
        return rows, db.execute('PRAGMA user_version').fetchone()[0]
    finally:
        db.close()


def python_catalog(folder, upto=None):
    path = folder / 'catalog.sqlite3'
    db = sqlite3.connect(path)
    db.executescript(runtime.SCHEMA)
    if upto is None:
        runtime.migrate(db)
    else:
        for number, step in enumerate(runtime.MIGRATIONS[:upto], 1):
            db.executescript('BEGIN;' + step + f'PRAGMA user_version={number};COMMIT;')
    db.close()
    return path


def main():
    base = Path(tempfile.mkdtemp(prefix='astro-storage-check-'))
    try:
        # 1. A new catalogue: the same tables, indexes, triggers and version as the Python migrations.
        py, rs = base / 'py', base / 'rs'
        py.mkdir(), rs.mkdir()
        expected = schema_of(python_catalog(py))
        engine = Engine(rs)
        check('нов каталог: версия', engine.migrate() == len(runtime.MIGRATIONS))
        engine.close()
        actual = schema_of(rs / 'catalog.sqlite3')
        check('нов каталог: схемата е същата като от Python', actual == expected,
              f'{len(set(actual[0]) ^ set(expected[0]))} разлики')

        # 2. Old catalogues of every version are brought up to date, with a copy taken first.
        for version in range(1, len(runtime.MIGRATIONS)):
            folder = base / f'old{version}'
            folder.mkdir()
            python_catalog(folder, upto=version)
            engine = Engine(folder)
            engine.migrate(folder / 'catalog.before-update.sqlite3')
            engine.close()
            same = schema_of(folder / 'catalog.sqlite3') == expected
            copied = schema_of(folder / 'catalog.before-update.sqlite3')[1] == version
            check(f'стар каталог v{version}: обновен и копиран', same and copied)

        # 3. Store opens the engine; catalogue writes and reads of the program go through it.
        folder = base / 'store'
        folder.mkdir()
        store = runtime.Store(folder)
        check('Store: двигателят е отворен', for_catalog(store.path) is store.engine)
        items = [dict(relative=f'S50/M31/Нощ/{n}.fit', id=uuid.uuid4().hex, added=1.0, fingerprint=f'h{n}',
                      meta=dict(object='M31', telescope='S50', night='2026-10-01', size=n, mtime=n,
                                totalExposure=10, width=4, height=4)) for n in range(1, 2001)]
        ids = archive_native.put_files(store.path, 'frames', items)
        check('Store: 2000 записа', len(ids) == 2000)
        rows = archive_native.read_rows(store.path, 'SELECT count(*) AS n FROM files WHERE c_object=?', ('M31',))
        check('Store: четене през двигателя', rows == [dict(n=2000)], rows)
        with store.db() as db:
            seen = db.execute('SELECT count(*) FROM files').fetchone()[0]
        check('Store: Python вижда записите на двигателя', seen == 2000)

        # Python writers and engine readers at the same time (WAL).
        errors = []

        def write():
            try:
                for n in range(200):
                    store.history('check', n=n)
            except Exception as error:
                errors.append(error)

        def read():
            try:
                for _ in range(200):
                    archive_native.read_rows(store.path, 'SELECT count(*) AS n FROM history', ())
            except Exception as error:
                errors.append(error)
        threads = [threading.Thread(target=write), threading.Thread(target=read), threading.Thread(target=read)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        check('едновременен запис от Python и четене от двигателя', not errors, errors[:1])

        # Python's own writes (Store.db) keep the search index current through the queue.
        with store.db() as db:
            db.execute("UPDATE files SET meta=json_set(meta,'$.object','Андромеда') WHERE relative=?", ('S50/M31/Нощ/7.fit',))
        rows = archive_native.read_rows(store.path, "SELECT file FROM file_search WHERE file_search MATCH ?", ('Андромеда',))
        with store.db() as db:
            pending = db.execute('SELECT count(*) FROM file_search_pending').fetchone()[0]
            total = db.execute('SELECT count(*) FROM file_search').fetchone()[0]
        check('търсене след запис от Python', len(rows) == 1 and pending == 0 and total == 2000, (len(rows), pending, total))

        copy = folder / 'copy.sqlite3'
        store.engine.backup(copy)
        db = sqlite3.connect(copy)
        check('копие на каталога докато е отворен', db.execute('SELECT count(*) FROM files').fetchone()[0] == 2000)
        db.close()
        store.close()
        check('Store.close: двигателят е затворен', for_catalog(store.path) is None)

        # 4. A real catalogue (on a copy): the same answers as plain sqlite3.
        if len(sys.argv) > 1:
            real = base / 'real'
            real.mkdir()
            shutil.copy2(sys.argv[1], real / 'catalog.sqlite3')
            search = 'SELECT source,file,text FROM file_search'
            db = sqlite3.connect(real / 'catalog.sqlite3')
            before = sorted(db.execute(search))
            db.close()
            store = runtime.Store(real)
            with store.db() as db:
                after = sorted(tuple(r) for r in db.execute(search))
            check('истински каталог: същият текст за търсене след стъпка 14', before == after,
                  f'{len(before)} преди, {len(after)} след')
            for table in ('files', 'assets', 'trash', 'history', 'plans'):
                (cols, rows), = archive_native.read(store.path, (f'SELECT count(*) FROM {table}', []))
                with store.db() as db:
                    plain = db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
                check(f'истински каталог: {table}', rows[0][0] == plain, f'{rows[0][0]} != {plain}')
            store.close()
    finally:
        shutil.rmtree(base, ignore_errors=True)
    print('\n' + ('Всички проверки минаха.' if not failures else f'Неуспешни: {len(failures)}'))
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
