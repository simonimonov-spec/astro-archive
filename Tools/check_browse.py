"""Storage.dll's browse index (Rust/Storage/src/browse.rs) against browse.py's Python rules.

    python Tools/check_browse.py [catalog.sqlite3 to copy]

Works on a temporary copy of the catalogue (default: the newest backup's) plus made-up records
of every kind, and compares the rows with Catalog.query(slim=True) and the folder totals with
BrowseIndex.build."""
from __future__ import annotations
from urllib.parse import quote  # a path with # or ? stays a path in the SQLite URI
import json
import math
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from Backend.Foundation.runtime import Store, Settings, Events  # noqa: E402
from Backend.Archive import archives  # noqa: E402
from Backend.Archive.catalog import Catalog  # noqa: E402


def same(a, b):
    if isinstance(a, float) and isinstance(b, float):
        return a == b or (math.isnan(a) and math.isnan(b))
    if isinstance(a, dict) and isinstance(b, dict):
        return list(a) == list(b) and all(same(a[k], b[k]) for k in a)  # the same keys in the same order
    if isinstance(a, (list, set)) and isinstance(b, type(a)):
        return len(a) == len(b) and (a == b if isinstance(a, set) else all(same(x, y) for x, y in zip(a, b)))
    return type(a) is type(b) and a == b


VARIANTS = [
    dict(object='M31', telescope='S50', night='2026-10-01', totalExposure=300.5, frames=3, kind='stack', framesKnown=True),
    dict(object='M31', night='', observed='2026-10-02T03:00:00', totalExposure=None, frames='x', framesKnown=False),
    dict(object='M42', sourceNights=['2026-09-01', '2026-08-01', ''], totalExposure=-5, frames=2.7, tag=dict(kind='astro', type=None, label=None)),
    dict(object='M42', tag=dict(kind='photometry', type='other', label='Звезда "x"'), telescopes=['A', 'B', ''], filter='', sensor=None),
    dict(object='', missingFields=['object'], created='2025-01-01T00:00:00', resolution='4 × 3', totalExposure='12.5'),
    dict(indexProblem='broken', totalExposure=0, frames=0, kind='frame'),
    dict(object=42, telescope=True, night=None, observed='', created='', totalExposure=1e20),
    dict(object='M51', sourceNights='abc'),
    dict(object='M51', sourceNights={'2026-07-01': 1, '': 2, '2026-06-01': 3}),
    dict(object='M51', sourceNights=''),
    dict(),
]


def main():
    # Default: the program's own catalogue, copied read-only through SQLite (its WAL included).
    source = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / 'Data' / 'catalog.sqlite3'
    base = Path(tempfile.mkdtemp(prefix='astro-browse-check-'))
    store = None
    failures = []
    try:
        data = base / 'Data'
        data.mkdir()
        if source.exists():
            with sqlite3.connect(f'file:{quote(source.as_posix())}?mode=ro', uri=True) as original, sqlite3.connect(data / 'catalog.sqlite3') as copy:
                original.backup(copy)
        store = Store(data)
        settings = Settings(store)
        catalog = Catalog(store, settings, Events(settings.core))
        items = []
        for n in range(400):
            meta = dict(VARIANTS[n % len(VARIANTS)], size=n * 7, mtime=1_790_000_000_123_456_789 + n * 1_000_003)
            items.append(dict(relative=f'Обект {n % 5}/Нощ {n % 7}/{"a/b/" if n % 3 == 0 else ""}{n}.fit',
                              id=uuid.uuid4().hex, added=1.0, fingerprint=None, meta=meta))
        store.engine.put('made-up', items)
        with sqlite3.connect(store.path) as db:
            db.execute("UPDATE files SET meta=json_set(meta,'$.tag',json('{\"kind\":\"astro\"}')) WHERE rowid % 11 = 0")
            db.execute("UPDATE files SET deleted=1 WHERE rowid % 13 = 0")
            ids = [r[0] for r in db.execute("SELECT id FROM files WHERE rowid % 17 = 0")]
            columns = [r[1] for r in db.execute('PRAGMA table_info(decisions)')]
            for ident in ids:
                values = {'file': ident, 'decision': 'reject'}
                db.execute(f'INSERT OR REPLACE INTO decisions({",".join(columns)}) VALUES({",".join("?" for _ in columns)})',
                           [values.get(c, 0 if c != 'decision' else 'reject') for c in columns])
        archives_seen = [r[0] for r in sqlite3.connect(store.path).execute('SELECT DISTINCT archive FROM files')]
        for archive in archives_seen:
            rows, groups, children = store.engine.browse(archive)
            expected_rows = catalog.query(dict(archive=archive), slim=True)
            expected_groups, expected_children = catalog.browse.build(expected_rows)
            rows_ok = same(json.loads(json.dumps(expected_rows)), rows)
            # Folders are looked up by name, so only their set counts; inside a folder the order does.
            expected_groups_json = json.loads(json.dumps(expected_groups))
            groups_ok = expected_groups_json.keys() == groups.keys() and all(same(expected_groups_json[k], groups[k]) for k in groups)
            children_ok = expected_children == children
            print(('OK   ' if rows_ok and groups_ok and children_ok else 'FAIL ') +
                  f'{archive}: {len(rows)} записа, {len(groups)} папки', flush=True)
            if not groups_ok:
                for key in sorted(expected_groups.keys() | groups.keys())[:200]:
                    a, b = json.loads(json.dumps(expected_groups.get(key))), groups.get(key)
                    if not same(a, b):
                        diff = {k: (a.get(k), b.get(k)) for k in (a or {}).keys() | (b or {}).keys() if not same((a or {}).get(k), (b or {}).get(k))}
                        print(f'     папка {key!r}: {diff}')
                        break
            if not rows_ok:
                for a, b in zip(json.loads(json.dumps(expected_rows)), rows):
                    if not same(a, b):
                        print(f"     ред {a['relative']}: {[k for k in a if not same(a[k], b.get(k))]}")
                        break
            if not (rows_ok and groups_ok and children_ok):
                failures.append(archive)
    finally:
        if store is not None:
            store.close()
        shutil.rmtree(base, ignore_errors=True)
    print('\n' + ('Всички резултати съвпадат.' if not failures else f'Различни: {len(failures)}'))
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
