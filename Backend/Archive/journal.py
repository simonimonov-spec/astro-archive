"""Journal of the copies an import makes (Phase 3, docs/PLAN-Rust-storage.md).

Before a group of files is copied into an archive, the group is written here: for each file its
source, planned target, archive and record. Storage.dll names each temporary copy after the
journal (.astroarchive-<journal>-<n>.partial). Once the records of the group are written the
journal is removed, or, when the copies were recorded before they were read back from the disk
(an import that copies, rule 11 of the plan: the check must not slow the import), it is kept in
the state "verify" with the list of those copies until Catalog.verify_copies has read each back
without the cache; a copy that differs is copied again from its original.
A journal of state "copy" still here when the program starts was left by a process that stopped
(killed, crashed, power lost): Catalog.recover_imports removes its temporary copies and records
the copies it had already published, so nothing is copied twice and no copy is left without its
record. The originals are untouched by all this: they are removed only after an import has
recorded and verified their copies."""
from __future__ import annotations
import json, os, time, uuid
from pathlib import Path

SESSION = uuid.uuid4().hex  # this process: its own journals are never "left"


class Journal:
    def __init__(self, folder):
        self.folder = Path(folder) / 'Journal'

    def _path(self, ident):
        return self.folder / f'import-{ident}.json'

    def _write(self, ident, entry):
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self._path(ident)
        temporary = path.with_name(f'{path.name}.{SESSION}.tmp')  # whose it is, for _entries
        with temporary.open('w', encoding='utf-8') as stream:
            json.dump(entry, stream, ensure_ascii=False, default=str)
            stream.flush()
            os.fsync(stream.fileno())
        for attempt in range(50):  # a reader holding the old journal open blocks the replace briefly
            try:
                os.replace(temporary, path)
                return
            except PermissionError:
                if attempt == 49:
                    raise
                time.sleep(0.02)

    def open(self, items):
        """Write a journal for a group of planned copies, on the disk, before the first copy."""
        ident = uuid.uuid4().hex
        self._write(ident, dict(id=ident, session=SESSION, state='copy', started=time.time(), items=items))
        return ident

    def verify(self, ident, items):
        """The copies of the group are recorded; these still wait for their check from the disk:
        dict(archive, root, target, source, sha256, size, mtime) each."""
        self._write(ident, dict(id=ident, session=SESSION, state='verify', started=time.time(), items=items))

    def close(self, ident):
        self._path(ident).unlink(missing_ok=True)

    def left(self):
        """Copy journals of other processes, oldest first, as (ident, entry)."""
        return [(i, e) for i, e in self._entries() if e.get('state', 'copy') == 'copy' and e.get('session') != SESSION]

    def unverified(self):
        """Journals of copies waiting for their check, of any process, oldest first."""
        return [(i, e) for i, e in self._entries() if e.get('state') == 'verify']

    def _entries(self):
        """All journals, oldest first."""
        if not self.folder.is_dir():
            return []
        out = []
        for path in self.folder.glob('import-*.json*'):
            if path.name.endswith('.tmp'):
                # Not finished being written by a process that stopped: the journal it would
                # have replaced is still here, or nothing was copied for it yet.
                if not path.name.endswith(f'.{SESSION}.tmp'):
                    path.unlink(missing_ok=True)
                continue
            try:
                entry = json.loads(path.read_text(encoding='utf-8'))
            except OSError:
                continue  # being replaced or gone: read again next time
            except ValueError:
                path.unlink(missing_ok=True)  # cannot be: journals are replaced whole
                continue
            out.append((entry.get('id') or path.stem[len('import-'):], entry))
        return sorted(out, key=lambda pair: pair[1].get('started', 0))
