"""Diagnostics view of the archive database: totals, recent refreshes and one file by name."""
from __future__ import annotations
import json
from pathlib import Path

SHOWN_SCANS = 12


class DatabaseDiagnostics:
    def __init__(self, catalog):
        self.catalog = catalog
        self.store = catalog.store

    def summary(self):
        path = self.store.path
        size = sum(Path(str(path) + suffix).stat().st_size for suffix in ('', '-wal') if Path(str(path) + suffix).exists())
        names = {a['id']: a.get('name', a['id']) for a in self.catalog.settings.value['archives']}
        with self.store.db() as db:
            count = lambda sql: db.execute(sql).fetchone()[0]
            totals = dict(files=count('SELECT count(*) FROM files WHERE deleted=0'), assets=count('SELECT count(*) FROM assets WHERE deleted=0'),
                          search=count('SELECT count(*) FROM file_search'), plans=count('SELECT count(*) FROM plans'),
                          trash=count("SELECT count(*) FROM trash WHERE state='trashed'"), version=count('PRAGMA user_version'))
            archives = [dict(archive=r[0], name=names.get(r[0], r[0]), files=r[1]) for r in db.execute(
                'SELECT archive, count(*) FROM files WHERE deleted=0 GROUP BY archive ORDER BY archive')]
            scans = []
            for row in db.execute("SELECT created, document FROM history WHERE json_extract(document,'$.operation')='scan' ORDER BY created DESC LIMIT ?", (SHOWN_SCANS,)):
                document = json.loads(row[1])
                scans.append(dict(created=row[0], archive=document.get('archive'), name=names.get(document.get('archive'), document.get('archive')),
                                  files=document.get('files'), changed=document.get('changed'), seconds=document.get('seconds'),
                                  errors=len(document.get('errors') or [])))
        last = next((s for s in scans if s.get('seconds') is not None), None)
        return dict(totals, bytes=size, path=str(path), archives=archives, scans=scans, lastSeconds=last and last['seconds'])

    def find(self, name, limit=20):
        """Files whose name or path contains the text, with everything the database keeps about them."""
        name = str(name or '').strip()
        if not name:
            raise ValueError('Напиши част от името на файла.')
        rows = self.catalog.search.search(dict(text=name[:200]), [['name', 'asc']], max(1, min(50, int(limit))))['rows']
        result = []
        with self.store.db() as db:
            for row in rows:
                table = 'files' if row['source'] == 'files' else 'assets'
                record = db.execute(f'SELECT meta, fingerprint, added FROM {table} WHERE id=?', (row['id'],)).fetchone()
                meta = json.loads(record[0]) if record else {}
                decision = db.execute('SELECT decision FROM decisions WHERE file=?', (row['id'],)).fetchone()
                plans = [json.loads(p[0])['name'] for p in db.execute(
                    "SELECT document FROM plans WHERE id IN (SELECT plan FROM plan_items WHERE ref=?) "
                    "OR EXISTS (SELECT 1 FROM json_each(json_extract(document,'$.targets')) WHERE lower(value)=lower(?))",
                    (row['id'], row.get('object') or ''))]
                try:
                    full = str(self.catalog.resolve(row['archive'], row['relative']))
                except (OSError, ValueError):
                    full = row['relative']
                headers = meta.get('headers') or {}
                result.append(dict(row, path=full, fingerprint=record[1] if record else None, tag=meta.get('tag'),
                                   decision=decision[0] if decision else None, plans=plans, sensor=meta.get('sensor'),
                                   frames=meta.get('frames'), headers={k: headers[k] for k in list(headers)[:400]}))
        return dict(rows=result)

    def check(self):
        with self.store.db() as db:
            problems = [r[0] for r in db.execute('PRAGMA quick_check')]
        return dict(ok=problems == ['ok'], problems=[p for p in problems if p != 'ok'][:20])

    def compact(self, cancel, progress):
        progress(0, 1, 'Свиване на базата данни')
        before = self.store.path.stat().st_size
        with self.store.write_lock, self.store.db() as db:
            db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        with self.store.write_lock, self.store.db() as db:
            db.isolation_level = None
            db.execute('VACUUM')
        progress(1, 1, 'Свиване на базата данни')
        return dict(before=before, after=self.store.path.stat().st_size)
