# Beta 1.3 UI
"""History of tool work: what was open, on which files and in what state.

Leaving a tool writes an automatic entry; only the newest KEEP of those stay.
"Save" writes a named entry that stays until deleted. The state is the tool's
own small JSON; the files are archive ids, never copies.
"""
from __future__ import annotations
import json, time, uuid

KEEP = 30
LIMITS = dict(name=80, files=20000, state=200_000)


class History:
    def __init__(self, store):
        self.store = store

    def save(self, tool, files, state, name='', saved=False):
        tool, name = str(tool or '').strip(), str(name or '').strip()
        if not tool or len(tool) > 64:
            raise ValueError('Непознат инструмент.')
        if len(name) > LIMITS['name']:
            raise ValueError('Името е твърде дълго.')
        if saved and not name:
            raise ValueError('Дай име на записа.')
        if not isinstance(files, list) or len(files) > LIMITS['files']:
            raise ValueError('Невалиден списък с файлове.')
        state = json.dumps(state if isinstance(state, dict) else {}, ensure_ascii=False)
        if len(state) > LIMITS['state']:
            raise ValueError('Състоянието на инструмента е твърде голямо.')
        ident = uuid.uuid4().hex
        with self.store.db() as db:
            db.execute('INSERT INTO tool_history VALUES(?,?,?,?,?,?,?)',
                       (ident, tool, name, json.dumps([str(f) for f in files]), state, int(bool(saved)), time.time()))
            db.execute('DELETE FROM tool_history WHERE saved=0 AND id NOT IN '
                       '(SELECT id FROM tool_history WHERE saved=0 ORDER BY time DESC LIMIT ?)', (KEEP,))
        return self.get(ident)

    def list(self):
        with self.store.db() as db:
            rows = db.execute('SELECT id,tool,name,files,saved,time FROM tool_history ORDER BY saved DESC, time DESC').fetchall()
        return dict(entries=[dict(id=r['id'], tool=r['tool'], name=r['name'], files=len(json.loads(r['files'])),
                                  saved=bool(r['saved']), time=r['time']) for r in rows])

    def get(self, ident):
        with self.store.db() as db:
            row = db.execute('SELECT * FROM tool_history WHERE id=?', (str(ident),)).fetchone()
        if not row:
            raise ValueError('Записът вече го няма.')
        return dict(id=row['id'], tool=row['tool'], name=row['name'], files=json.loads(row['files']),
                    state=json.loads(row['state']), saved=bool(row['saved']), time=row['time'])

    def delete(self, ident):
        with self.store.db() as db:
            db.execute('DELETE FROM tool_history WHERE id=?', (str(ident),))
        return dict(deleted=True)
