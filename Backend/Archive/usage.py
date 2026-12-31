"""What takes space, what was made of each frame, and what can go: the data of the tool „Памет“.

Only reads. The sharpness of a frame is compared with the median of the frames of the same telescope,
object and filter: 4 px is a good night for a Seestar and impossible for a 250 mm Newtonian.
"""
from __future__ import annotations
import json, mmap, re, shutil, statistics
from Backend.Archive.foreign import is_foreign
from dataclasses import dataclass, field
from pathlib import Path

ENOUGH = 3  # frames with a measurement, before a group has a median worth comparing with


@dataclass(slots=True)
class Frame:
    id: str
    archive: str
    relative: str
    size: int
    mtime: int
    added: float
    fingerprint: str | None
    object: str
    telescope: str
    night: str
    kind: str
    filter: str
    exposure: float | None
    observed: str
    decision: str | None
    locked: bool
    fwhm: float | None = None
    stars: int | None = None
    background: float | None = None
    ratio: float | None = None  # FWHM ÷ the median of its group
    stacked: bool = False
    analysed: bool = False

    @property
    def name(self):
        return self.relative.rpartition('/')[2]


@dataclass
class Snapshot:
    frames: list = field(default_factory=list)
    archives: dict = field(default_factory=dict)   # id → name
    others: dict = field(default_factory=dict)     # archive id → (count, bytes) of files that are not images
    program: list = field(default_factory=list)    # (name, bytes)
    trash: tuple = (0, 0)
    disks: list = field(default_factory=list)      # (drive, free, total)
    made_from: dict = field(default_factory=dict)  # id of a stack or a picture → ids it was made of
    used_in: dict = field(default_factory=dict)    # the other way round
    analyses: list = field(default_factory=list)   # dict(name, ident or path, created, size, ids)
    copies: list = field(default_factory=list)     # ids of files whose content is in the archive once more
    updates: list = field(default_factory=list)    # paths of downloaded packages

    def by_id(self):
        return {f.id: f for f in self.frames}


def measures(store, ids=None, known=None):
    """{file: (fwhm, stars, background, arcseconds in a pixel)} from the saved measurements, the newest of each file. ``known``
    ({(file, signature): values}) is filled, and what is in it is not read again: a measurement is long."""
    known = {} if known is None else known
    where, args = (' WHERE file IN (SELECT value FROM json_each(?))', (json.dumps(list(ids)),)) if ids is not None else ('', ())
    result = {}
    with store.db() as db:
        rows = db.execute('SELECT rowid,file,signature FROM measurements' + where + ' ORDER BY rowid', args).fetchall()
        for row in rows:
            key = row['file'], row['signature']
            if key not in known:
                found = db.execute("SELECT json_extract(result,'$.fwhm','$.stars','$.background','$.pixelScale') FROM measurements WHERE rowid=?", (row['rowid'],)).fetchone()
                known[key] = tuple(json.loads(found[0])) if found else (None,) * 4
            result[row['file']] = known[key]
    return result


def compare(frames):
    """The FWHM of each frame against the median of its telescope, object and filter."""
    groups = {}
    for f in frames:
        if f.fwhm and f.kind == 'frame':
            groups.setdefault((f.telescope, f.object, f.filter), []).append(f)
    for group in groups.values():
        if len(group) >= ENOUGH:
            middle = statistics.median(f.fwhm for f in group)
            for f in group:
                f.ratio = f.fwhm / middle


def _size(path):
    """(count, bytes) of a file or of all files in a folder; what disappears meanwhile is skipped."""
    count = total = 0
    paths = path.rglob('*') if path.is_dir() else [path]
    for item in paths:
        try:
            if item.is_file():
                count, total = count + 1, total + item.stat().st_size
        except OSError:
            continue
    return count, total


class Usage:
    """Reads the snapshot; keeps what is slow to read (measurements, long reports) for the next time."""
    IDENT = re.compile(rb'"id":\s?"([0-9A-Za-z_-]{8,64})"')

    def __init__(self, app):
        self.app, self.known, self.reports, self.ratios = app, {}, {}, {}

    def read(self):
        app, made = self.app, Snapshot()
        store, value = app.store, app.settings.value
        made.archives = {a['id']: a.get('name') or a['id'] for a in value['archives'] if (a.get('path') or a.get('storage') == 'reference') and not is_foreign(a['id'])}
        with store.db() as db:
            for r in db.execute("""SELECT f.id,f.archive,f.relative,f.size,f.mtime,f.added,f.fingerprint,f.c_object,f.c_telescope,f.c_night,
                    f.c_kind,f.c_filter,f.c_exposure,f.c_observed,d.decision,l.ref FROM files f LEFT JOIN decisions d ON d.file=f.id
                    LEFT JOIN file_locks l ON l.ref=f.id WHERE f.deleted=0 ORDER BY f.archive,f.c_observed,f.relative"""):
                if r[1] in made.archives:
                    made.frames.append(Frame(r[0], r[1], r[2], r[3] or 0, r[4] or 0, r[5] or 0, r[6], r[7] or '', r[8] or '', r[9] or '',
                                             r[10] or 'frame', r[11] or '', r[12], r[13] or '', r[14], bool(r[15])))
            made.others = {r[0]: (r[1], r[2] or 0) for r in db.execute('SELECT archive,count(*),sum(size) FROM assets WHERE deleted=0 GROUP BY archive') if r[0] in made.archives}
            sources = db.execute("""SELECT id,json_extract(meta,'$.sourceFiles'),json_extract(meta,'$.sourceStacks') FROM files
                WHERE deleted=0 AND (c_kind IS NOT 'frame' OR instr(meta,'"sourceFiles"'))""").fetchall()
            trash = db.execute("SELECT count(*),sum(json_extract(manifest,'$.file.size')) FROM trash").fetchone()
        made.trash = trash[0], trash[1] or 0
        ids = made.by_id()
        for ident, files, stacks in sources:
            parts = {i for text in (files, stacks) if text for i in json.loads(text) if isinstance(i, str) and i in ids and i != ident}
            if parts:
                made.made_from[ident] = parts
                for part in parts:
                    made.used_in.setdefault(part, set()).add(ident)
        for ident, values in measures(store, known=self.known).items():
            if ident in ids:
                f = ids[ident]
                f.fwhm, f.stars, f.background = values[0] or None, values[1], values[2]
        compare(made.frames)
        made.analyses = self._analyses(ids)
        analysed = set().union(*(a['ids'] for a in made.analyses)) if made.analyses else set()
        first = {}
        for f in made.frames:
            f.stacked, f.analysed = f.id in made.used_in, f.id in analysed
        for f in sorted(made.frames, key=lambda f: f.added):
            if f.fingerprint and first.setdefault(f.fingerprint, f.id) != f.id:
                made.copies.append(f.id)
        self._program(made, store.folder)
        drives = {}
        for a in value['archives']:
            if a.get('path'):
                try:
                    disk = shutil.disk_usage(a['path'])
                    drives[Path(a['path']).anchor] = disk.free, disk.total
                except OSError:  # not connected now
                    continue
        made.disks = [(name, *numbers) for name, numbers in sorted(drives.items())]
        return made

    def _program(self, made, data):
        parts = {'Обновявания': [data / 'Updates'], 'Каталог': list(data.glob('catalog*')), 'Отчети': [data / 'Reports'],
                 'Копия на каталога': [data / 'Backups'], 'Кошче': [data / 'Trash']}
        sizes = {name: sum(_size(p)[1] for p in paths) for name, paths in parts.items()}
        sizes['Кошче'] = max(sizes['Кошче'], made.trash[1])  # most of it waits inside the archives
        named = {p.name for paths in parts.values() for p in paths}
        sizes['Други данни'] = sum(_size(p)[1] for p in data.iterdir() if p.name not in named) if data.is_dir() else 0
        made.program = [(name, size) for name, size in sizes.items() if size]
        updates = data / 'Updates'
        made.updates = sorted(p for p in updates.glob('*.zip')) if updates.is_dir() else []

    def _frames_of(self, path, ids):
        """The frames a report is about. A report can be 100 MB: only the names are looked for in it."""
        stat = path.stat()
        key = str(path), stat.st_size, stat.st_mtime_ns
        if key not in self.reports:
            with path.open('rb') as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
                self.reports[key] = {m.group(1).decode() for m in self.IDENT.finditer(data)}
        return self.reports[key] & ids.keys()

    def _analyses(self, ids):
        found = []
        folder = self.app.quality.reports
        for e in self.app.quality.history()['entries']:
            found.append(dict(name=e['name'], ident=e['id'], created=float(e.get('created') or 0), file=folder / (e['id'] + '.json')))
        for a in self.app.settings.value['archives']:
            if a.get('template') == 'analyses' and a.get('path'):
                for file in Path(a['path']).glob('Качество/*/Данни/*.json'):
                    found.append(dict(name=file.stem, path=str(file), created=0, file=file))
        result = []
        for entry in found:
            file = entry.pop('file')
            try:
                stat = file.stat()
                result.append(dict(entry, size=stat.st_size, created=entry['created'] or stat.st_mtime, ids=self._frames_of(file, ids)))
            except (OSError, ValueError):  # removed or empty meanwhile
                continue
        return sorted(result, key=lambda a: -a['created'])

    def compressible(self, made):
        """The frames that can be compressed: whole FITS files, not locked, in an archive the program may change."""
        from Backend.Fits.packing import packable
        kept = {a for a in made.archives if self.app.catalog.is_reference(a)}
        return [f for f in made.frames if packable(f.name) and not f.locked and f.archive not in kept and self.ratios.get(self._kind(f)) != 1]

    @staticmethod
    def _kind(f):
        return f.telescope, f.kind

    def estimate(self, frames, cancel=None):
        """How many bytes compression would free. One frame of each telescope is compressed for a try,
        a part of it: cameras differ a lot (0,37 to 0,97 of the size)."""
        from Backend.Fits.packing import ratio
        samples = {}
        for f in frames:
            samples.setdefault(self._kind(f), []).append(f)
        for kind, group in samples.items():
            if kind in self.ratios or cancel is not None and cancel.is_set():
                continue
            try:
                self.ratios[kind] = ratio(self.app.catalog.path(group[len(group) // 2].id))
            except OSError:
                continue
        return sum(int(f.size * (1 - self.ratios.get(self._kind(f), 1))) for f in frames)
