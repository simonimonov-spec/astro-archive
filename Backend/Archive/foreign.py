"""Archives of other computers.

The records of a foreign archive live in this catalogue, so listing, search, decisions and measurements
work as for an own archive. Its files stay where they are; one is copied here when something reads it. The copies
are kept on one disk or on several, each with its limit: the first is filled first, and when all are full, what was
used longest ago makes room for the next file.

The connection itself belongs to a plugin (``connect``). Nothing here writes to a foreign archive."""
from __future__ import annotations
import bisect, gzip, hashlib, json, os, re, shutil, threading, time
from pathlib import Path
from Backend.Fits.images import METADATA_FIELDS, METADATA_VERSION, finite
from Backend.Foundation.runtime import drain_search

PREFIX = 'remote-'
TEMP = 'AstroArchive-Temp'  # the folder of the copies on a disk other than the program's
OWN = "archive NOT GLOB 'remote-*'"  # SQL: only what this computer keeps
ROWS, LINE, TEXT = 2_000_000, 1_000_000, 1000  # limits of a catalogue that came from elsewhere
PART = 2 * 10**9  # so much is brought at a time when files are taken into an own archive
PICTURES = ('.fit', '.fits', '.fts')  # of these the other computer can make a small copy
SMALL = 200  # so many small copies are kept, about 100 MB
RESERVED = re.compile(r'(CON|PRN|AUX|NUL|COM\d|LPT\d)(\..*)?', re.I)
KINDS = dict(frames='frame', stacks='stack', photos='photo')
WORDS = ('object', 'telescope', 'night', 'observed', 'filter', 'sensor', 'resolution', 'created', 'notes', 'software')
NUMBERS = ('exposure', 'totalExposure', 'frames', 'width', 'height', 'sourceStackCount')
PRIVATE = ('location', 'importContext', 'companionMtime')  # say something only on the computer that has the files


def is_foreign(archive):
    return str(archive or '').startswith(PREFIX)


def archive_id(source):
    """The same foreign archive gets the same id each time it is added, so decisions about it stay."""
    return PREFIX + hashlib.sha256(source.encode()).hexdigest()[:32]


def file_id(archive, key):
    return hashlib.sha256(f'{archive}/{key}'.encode()).hexdigest()[:32]


def safe(relative):
    """A path that can be a file name here, whoever sent it."""
    parts = relative.split('/') if isinstance(relative, str) else ['']
    return len(relative) <= 1000 and all(
        part and len(part) <= 240 and part == part.strip(' .') and not RESERVED.fullmatch(part)
        and not re.search(r'[<>:"/\\|?*\x00-\x1f]', part) for part in parts)


def number(value):
    return value if type(value) is int else finite(value)


def clean(meta, archive, kind):
    """The metadata of another program, with every field the tools count on and nothing of the wrong type."""
    meta = {k: v for k, v in meta.items() if k not in PRIVATE and isinstance(k, str)}
    for key in WORDS:
        if key in meta:
            meta[key] = str(meta[key])[:TEXT] if isinstance(meta[key], (str, int, float)) else ''
    for key in NUMBERS:
        if key in meta:
            meta[key] = number(meta[key])
    for key in ('sourceNights', 'telescopes'):
        if key in meta:
            meta[key] = [str(v)[:TEXT] for v in meta[key][:10_000]] if isinstance(meta[key], list) else []
    for key in ('sourceFiles', 'sourceStacks'):  # which files a stack was made from: the same files here
        if key in meta:
            meta[key] = [file_id(archive, v) for v in meta[key] if isinstance(v, str)] if isinstance(meta[key], list) else []
    for key in ('headers', 'tag', 'provenanceOverride'):
        if not isinstance(meta.get(key), dict):
            meta.pop(key, None)
    for key, value in dict(object='', telescope='', night='', observed='', filter='', exposure=None, totalExposure=None,
                           frames=1, framesKnown=False, frameCountRecorded=False, width=None, height=None,
                           headers={}, missingFields=[]).items():
        meta.setdefault(key, value)
    if not isinstance(meta.get('kind'), str):
        meta['kind'] = kind
    if not isinstance(meta['missingFields'], list):
        meta['missingFields'] = []
    meta['metadataVersion'] = METADATA_VERSION
    assert all(key in meta for key in METADATA_FIELDS)
    return meta


def drives():
    """The disks of this computer that can keep files: {letter: free bytes}."""
    from Backend.Archive.sources import detect
    found = {}
    for root, kind in detect.drives().items():
        if kind in ('fixed', 'removable'):
            try:
                found[root[:2]] = shutil.disk_usage(root).free
            except OSError:
                pass  # a card reader without a card
    return found


def amount(size):
    return f'{size / 1e9:.1f} GB' if size >= 1e9 else f'{size / 1e6:.1f} MB'


class Foreign:
    KEEP_FREE = 10**9  # the disk of the program is never filled to the end

    def __init__(self, catalog):
        self.catalog, self.home = catalog, Path(catalog.store.folder) / 'Foreign'
        self.disks = [('', 20 * 10**9)]  # [(drive, bytes)], the first is filled first; '' is the disk of the program
        self.links, self.lock, self.coming = {}, threading.Lock(), {}  # coming: {id: (set when it is here, its place, its size)}
        self.known = {}  # {folder of a disk: {id: (last used, bytes)}}, see kept()
        self.small = {}  # {name of a small copy: held while it is brought}
        self.ahead = threading.Lock()  # held while one is brought that nobody waits for

    # What the plugin gives ---------------------------------------------------
    def connect(self, owner, link):
        """``link``: fetch(archive, files, cancel, progress), refresh(archive, cancel), send(archive, path, context), and
        glance(archive, file): False when there is no small copy or no need of one. ``files``: [key, place, size, mtime], and
        with some [key, place, mtime] of a frame that is here and may be used to send less (_in_turn)."""
        self.links[owner] = link

    def disconnect(self, owner):
        return self.links.pop(owner, None) is not None

    def link(self, archive, action):
        owner = self.catalog.settings.archive(archive).get('ownerPlugin')
        if owner not in self.links:
            raise OSError('Плъгинът за споделяне е изключен. Включи го от Настройки → Плъгини.')
        return self.links[owner][action]

    # The catalogue -----------------------------------------------------------
    def export(self, archive, target):
        """The catalogue of an own archive in one file, and which file each key means."""
        if is_foreign(archive):
            raise ValueError('Чужд архив не се споделя нататък.')
        reference = self.catalog.is_reference(archive)
        root = None if reference else self.catalog.root(archive)
        files = []
        with self.catalog.store.db() as db, open(target, 'wb') as raw, \
                gzip.GzipFile('', 'wb', 6, raw, mtime=0) as out:  # no time inside: the same archive gives the same bytes
            for key, relative, size, mtime, added, text in db.execute(
                    'SELECT id,relative,size,mtime,added,meta FROM files WHERE archive=? AND deleted=0 ORDER BY relative', (archive,)):
                meta = json.loads(text)
                place = meta.get('location') if reference else relative
                if not place or not re.fullmatch('[0-9a-f]{32}', key):
                    continue
                meta = {k: v for k, v in meta.items() if k not in PRIVATE}
                files.append([key, place if reference else str(root / place), size, mtime])
                out.write(json.dumps([key, relative, size, mtime, added, meta], ensure_ascii=False, separators=(',', ':')).encode() + b'\n')
        return dict(root=str(root) if root else None, files=files)

    def read(self, archive, source):
        """The records in a catalogue file: {id: (relative, size, mtime, added, meta as text)}."""
        kind = KINDS[self.catalog.settings.archive(archive).get('type', 'frames')]
        rows, places = {}, set()
        with gzip.open(source, 'rb') as lines:
            while line := lines.readline(LINE + 1):
                if len(line) > LINE or len(rows) >= ROWS:
                    raise ValueError('Каталогът на другия компютър е твърде голям.')
                try:
                    key, relative, size, mtime, added, meta = json.loads(line)
                    good = (re.fullmatch('[0-9a-f]{32}', key) and safe(relative) and type(size) is int and 0 <= size < 2**50
                            and type(mtime) is int and abs(mtime) < 2**62 and isinstance(meta, dict))
                except (ValueError, TypeError) as error:
                    raise ValueError('Каталогът на другия компютър е повреден.') from error
                if not good or relative.casefold() in places:
                    continue  # a name this system cannot keep
                places.add(relative.casefold())
                meta = dict(clean(meta, archive, kind), size=size, mtime=mtime, remoteKey=key)
                rows[file_id(archive, key)] = relative, size, mtime, finite(added, 0.), json.dumps(meta, ensure_ascii=False, sort_keys=True)
        return rows

    def sync(self, archive, source):
        """Bring the records here in step with a catalogue file. Only what differs is written."""
        rows = self.read(archive, source)
        with self.catalog.browse.renewed(archive), self.catalog.operation_lock, self.catalog.store.db() as db:
            known = {r[0]: tuple(r)[1:] for r in db.execute('SELECT id,relative,size,mtime,added,meta FROM files WHERE archive=?', (archive,))}
            old = [i for i, row in known.items() if rows.get(i) != row]
            new = [i for i, row in rows.items() if known.get(i) != row]
            db.executemany('DELETE FROM files WHERE id=?', ((i,) for i in old))
            db.executemany('INSERT INTO files(id,archive,relative,size,mtime,added,meta,deleted) VALUES(?,?,?,?,?,?,?,0)',
                           ((i, archive, *rows[i]) for i in new))
            drain_search(db)
        self.clear(i for i in old if i not in rows or rows[i][:3] != known[i][:3])  # another file now, or none
        self.state(archive, len(rows))
        if old or new:
            self.catalog.events.emit('archive.changed')
        self.catalog.events.emit('archive.summary.changed', archiveId=archive)
        return dict(files=len(rows), changed=len(new), removed=len(set(old) - set(new)))

    def state(self, archive, files, problem=None):
        self.catalog.save_index_status(archive, dict(state='unavailable' if problem else 'completed', complete=not problem, metadataVersion=METADATA_VERSION,
                                                     totalFiles=files, scannedFiles=files, errors=[], errorCount=0, problem=problem))

    def scan(self, archive, cancel):
        """"Обнови" for a foreign archive: the plugin asks the other computer for what is new."""
        files = self.catalog.index_status(archive).get('totalFiles', 0)
        try:
            self.link(archive, 'refresh')(archive, cancel)
            problem = None
        except OSError as error:
            problem = str(error)
            self.state(archive, files, problem)
        count = self.catalog.index_status(archive).get('totalFiles', 0)
        return dict(files=count, read=0, cached=count, errors=[], unavailable=bool(problem), problem=problem, missingMetadataFiles=0, missingExamples=[],
                    cacheFile=str(self.catalog.store.path), healed=dict(restored=0, updated=0, removed=0))

    # The files ---------------------------------------------------------------
    def found(self, row):
        """The copy of this file, on whichever disk it is."""
        for drive, _ in self.disks:
            file = self.folder_of(drive) / row['id'] / Path(row['relative']).name
            try:
                stat = file.stat()
            except OSError:
                continue
            if stat.st_size == row['size'] and abs(stat.st_mtime_ns - row['mtime']) < 1_000_000:
                return file
        return None

    def here(self, row):
        return self.found(row) is not None

    def place(self, row):
        """Where the file is, or will be once it is brought."""
        coming = self.coming.get(row['id'])
        return self.found(row) or (coming[1] if coming else self.folder_of(self.disks[0][0]) / row['id'] / Path(row['relative']).name)

    def path(self, row, cancel=None):
        """The file of one record, brought when it is not here."""
        if not self.here(row):
            self.bring([row], cancel)
        target = self.place(row)
        os.utime(target, ns=(time.time_ns(), row['mtime']))  # when it was last used
        self.note(target.parent)
        return target

    def glance(self, row):
        """A small copy of a frame that is not here, to look at while the file is on its way. None when there is none, or when
        the file itself will be here as soon. It is kept for the next time."""
        ask = self.links.get(self.catalog.settings.archive(row['archive']).get('ownerPlugin'), {}).get('glance')
        if ask is None or Path(row['relative']).suffix.lower() not in PICTURES or self.here(row):
            return None
        target = self.home / 'Glance' / f"{row['id']}-{row['mtime']}.fit"
        part = target.with_suffix('.part')
        with self.small.setdefault(target.name, threading.Lock()):  # asked for twice, by a choice and by opening: brought once
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists():
                    os.utime(target)
                    return target
                if not ask(row['archive'], [row['meta']['remoteKey'], str(part), row['size'], row['mtime']]):
                    return None
                os.replace(part, target)
                for old in sorted(os.scandir(target.parent), key=lambda e: e.stat().st_mtime, reverse=True)[SMALL:]:
                    os.unlink(old.path)
            except OSError:
                return target if target.exists() else None  # None: the file is asked for next, and tells the trouble
            finally:
                part.unlink(missing_ok=True)
        return target

    def bring(self, rows, cancel=None, progress=None, whole=False):
        """Bring the files that are not here yet, many at once. ``whole``: all are needed together, so all must fit;
        otherwise as many as fit, and the rest come one by one when they are read."""
        wanted = {row['id'] for row in rows}
        rows = {row['id']: row for row in rows if not self.here(row)}
        whole = whole or len(rows) == 1
        mine, others = {}, []
        with self.lock:
            for ident, row in rows.items():
                if ident in self.coming:
                    others.append(self.coming[ident][0])  # another tool is already bringing it
                elif not self.here(row):  # it may have come while this one was asking
                    mine[ident] = row
            places = self.allot(mine, wanted, whole) if mine else {}
            for ident, place in places.items():
                self.coming[ident] = threading.Event(), place, mine[ident]['size']
        try:
            self._fetch({ident: mine[ident] for ident in places}, places, cancel, progress)
        except OSError:
            if whole:
                raise  # otherwise each file tells its own trouble when it is read
        finally:
            with self.lock:
                for ident, place in places.items():
                    self.note(place.parent)
                    self.coming.pop(ident)[0].set()
        for event in others:
            while not event.wait(.2):
                if cancel is not None and cancel.is_set():
                    raise InterruptedError('Свалянето на кадрите е спряно.')
        if others and whole and (left := [row for row in rows.values() if row['id'] not in mine and not self.here(row)]):
            self.bring(left, cancel, progress, whole)  # the other tool was stopped before it had them

    def take(self, archive, relatives, target, cancel, progress):
        """Files and folders of a foreign archive into an own one, which sorts them by its own structure."""
        if is_foreign(target):
            raise ValueError('Избери архив на този компютър.')
        inside = tuple(r + '/' for r in relatives)
        with self.catalog.store.db() as db:
            rows = [r for r in db.execute('SELECT id,relative,size FROM files WHERE archive=? AND deleted=0 ORDER BY relative', (archive,))
                    if r['relative'] in relatives or r['relative'].startswith(inside)]
        total, done, out = sum(r['size'] for r in rows), 0, dict(imported=[], duplicates=[], errors=[])
        for name in relatives:  # chosen from a list that is older than the archive
            if not any(r['relative'] == name or r['relative'].startswith(name + '/') for r in rows):
                out['errors'].append(dict(path=name, problem=f'Вече го няма на другия компютър: {name.rpartition("/")[2]}'))
        with self.lock:
            most = min(PART, sum(self.most(disk) for disk in self.look()) // 2)
        while rows:
            part, size = [], 0
            while rows and (not part or size + rows[0]['size'] <= most):
                part.append(rows.pop(0)['id'])
                size += self.catalog.record(part[-1])['size']
            self.catalog.bring(part, cancel, lambda now, _, text, base=done: progress(base + now, total, text), whole=True)
            report = self.catalog.import_files([self.catalog.path(i) for i in part], cancel, lambda *_: None, forced_archive=target)
            for name in out:
                out[name] += report[name]
            done += size
        return out

    def _fetch(self, rows, places, cancel, progress):
        archives = {}
        for row in rows.values():
            places[row['id']].parent.mkdir(parents=True, exist_ok=True)
            archives.setdefault(row['archive'], []).append(row)
        done, size = 0, sum(row['size'] for row in rows.values())
        for archive, part in archives.items():
            def told(bytes_, seconds, base):
                if progress:
                    speed = f' · {bytes_ / seconds / 1e6:.0f} MB/s' if seconds > 1 else ''
                    progress(base + bytes_, size, f'Кадри от другия компютър · {(base + bytes_) / 1e6:.0f} от {size / 1e6:.0f} MB{speed}')
            for files in self._in_turn(archive, part, places):
                self.link(archive, 'fetch')(archive, files, cancel, lambda bytes_, seconds, base=done: told(bytes_, seconds, base))
                done += sum(file[2] for file in files)

    def _in_turn(self, archive, rows, places):
        """The files to ask for, as connect() says, in one or two turns. A Seestar S50 gives the frames of one session something
        in common (rice.rs), so with each goes the one nearest in time that is here. When there is none, one is brought first."""
        here = {os.path.basename(folder): folder for drive, _ in self.disks for *_, folder in self.kept(self.folder_of(drive))}
        for row in rows:
            here.pop(row['id'], None)
        known, first, rest = {}, [], []
        with self.catalog.store.db() as db:
            for row in rows:
                file = [row['meta']['remoteKey'], str(places[row['id']]), row['size'], row['mtime']]
                *session, observed = db.execute("SELECT c_object,c_night,c_telescope,coalesce(json_extract(meta,'$.observed'),'') FROM files WHERE id=?", (row['id'],)).fetchone()
                if not all(session) or Path(row['relative']).suffix.lower() not in PICTURES:
                    rest.append(file)
                    continue
                session = *session, row['size']
                if session not in known:
                    known[session] = sorted((r[0], [r[1], os.path.join(here[r[2]], Path(r[3]).name), r[4]]) for r in db.execute(
                        "SELECT coalesce(json_extract(meta,'$.observed'),''),json_extract(meta,'$.remoteKey'),id,relative,mtime FROM files "
                        "WHERE archive=? AND deleted=0 AND c_object=? AND c_night=? AND c_telescope=? AND size=?", (archive, *session)) if r[2] in here)
                if same := known[session]:
                    rest.append([*file, same[min(bisect.bisect(same, (observed,)), len(same) - 1)][1]])
                else:
                    same.append((observed, [file[0], file[1], file[3]]))
                    first.append(file)
        return [turn for turn in (first, rest) if turn]

    def send(self, archive, files, context, cancel, progress, imported, duplicates, errors):
        """Files for an archive of another computer that takes them. It sorts them into its folders itself."""
        total = sum(meta['size'] for _, meta in files)
        def told(bytes_, seconds):
            progress(bytes_ * 99 // max(1, total), 100, f'Изпращане към другия компютър · {bytes_ / 1e6:.0f} от {total / 1e6:.0f} MB')
        answers = self.link(archive, 'send')(archive, [[str(source), meta['size'], meta['mtime']] for source, meta in files], context, cancel, told)
        try:
            self.link(archive, 'refresh')(archive, cancel)  # its new catalogue has them
        except OSError:
            pass  # they are there; the records come with the next refresh
        for (source, _), answer in zip(files, answers):
            if answer.get('error'):
                errors.append(dict(path=str(source), problem=answer['error']))
                continue
            for relative in answer.get('paths', []):
                try:
                    imported.append(self.catalog.foreign_row(archive, relative)['id'])
                except FileNotFoundError:
                    pass
            if answer.get('duplicate'):
                duplicates.append(str(source))

    # The disks of the copies -------------------------------------------------
    def folder_of(self, drive):
        return Path(drive + '\\', TEMP) if drive else self.home

    def keep_on(self, disks):
        """Which disks keep the copies, the first to be filled first, and how much each: [(drive, bytes)]. One that is
        taken out now stays in the list; from one that is no longer in it the copies are removed."""
        names = [drive for drive, _ in disks]
        if not names or len(set(names)) != len(names) or any(
                drive and (not re.fullmatch('[A-Z]:', drive) or drive == self.home.drive.upper()) for drive in names):
            raise ValueError('Избери поне един диск, всеки само по веднъж.')
        with self.lock:
            gone = {drive for drive, _ in self.disks} - set(names)
            self.disks = [(drive, int(limit)) for drive, limit in disks]
            for drive in gone:
                for *_, folder in self.kept(self.folder_of(drive)):
                    self.drop(folder)
                try:
                    self.folder_of(drive).rmdir()
                except OSError:
                    pass  # it is away, or holds something else
                self.known.pop(self.folder_of(drive), None)
            for disk in self.look():
                for _, size, folder in sorted(disk['old']):
                    if disk['left'] >= 0:
                        break
                    if self.drop(folder):
                        disk['left'] += size

    def state_of_disks(self):
        """Each disk as it is now; ``free`` is None when it is taken out."""
        out = []
        for drive, limit in self.disks:
            folder = self.folder_of(drive)
            try:
                free = shutil.disk_usage(folder.parent).free
            except OSError:
                free = None
            kept = self.kept(folder)
            out.append(dict(drive=drive, name=folder.drive, limit=limit, free=free, files=len(kept), used=sum(size for _, size, _ in kept)))
        return out

    def others(self):
        """The disks that could be added: [{drive, free}]."""
        taken = {drive for drive, _ in self.disks} | {self.home.drive.upper()}
        return [dict(drive=drive, free=free) for drive, free in sorted(drives().items()) if drive not in taken]

    def kept(self, place):
        """[(last used, bytes, folder)] of the copies on a disk. Only folders with the name of a record: the rest is not ours.
        The disk is read once, for thousands of copies take half a second; then each change is noted."""
        known = self.known.get(place) if place.is_dir() else None
        if known is None:
            self.known.pop(place, None)
            try:
                names = [e.name for e in os.scandir(place) if re.fullmatch('[0-9a-f]{32}', e.name) and e.is_dir(follow_symlinks=False)]
            except OSError:
                return []  # it is away
            known = self.known[place] = {name: held for name in names if (held := self.held(place / name))}
        return [(used, size, str(place / name)) for name, (used, size) in list(known.items())]

    @staticmethod
    def held(folder):
        """(last used, bytes) of the copy in this folder; None when it is gone."""
        try:
            files = [f.stat() for f in os.scandir(folder)]
        except OSError:
            return None
        return max((s.st_atime for s in files), default=0), sum(s.st_size for s in files)

    def note(self, folder):
        """The copy in this folder came, was used or is gone."""
        known = self.known.get(folder.parent)
        if known is None:
            return  # read with the others, when they are needed
        if held := self.held(folder):
            known[folder.name] = held
        else:
            known.pop(folder.name, None)

    def used(self):
        disks = self.state_of_disks()
        return sum(disk['used'] for disk in disks), sum(disk['files'] for disk in disks)

    def look(self, keep=()):
        """The connected disks in their order: what is left on each (below 0: too much is there), and the copies that may leave."""
        out = []
        for drive, limit in self.disks:
            folder = self.folder_of(drive)
            try:
                folder.mkdir(exist_ok=True)
                free = shutil.disk_usage(folder).free - self.KEEP_FREE
            except OSError:
                continue  # taken out, or it cannot be written on
            kept = [k for k in self.kept(folder) if os.path.basename(k[2]) not in self.coming]
            limit -= sum(size for _, size, _ in kept)
            coming = sum(size for _, place, size in self.coming.values() if place.parent.parent == folder)
            old = [k for k in kept if os.path.basename(k[2]) not in keep]
            out.append(dict(folder=folder, left=min(limit, free) - coming, full=free < limit, old=old, held=sum(k[1] for k in kept) - sum(k[1] for k in old)))
        return out

    @staticmethod
    def most(disk):
        return max(0, disk['left'] + sum(size for _, size, _ in disk['old']))

    def allot(self, rows, keep, whole):
        """{id: place} for these files: each on the first disk with room for it. When none has, what was used longest ago
        leaves, wherever it is, except ``keep``. What does not fit is left out; with ``whole`` that is an error."""
        disks = self.look(keep)
        rooms, need = [self.most(disk) for disk in disks], sum(row['size'] for row in rows.values())
        biggest, held = max(rooms, default=0), sum(disk['held'] for disk in disks)
        def full():
            if not disks:
                return OSError('Нито един от дисковете за временните кадри не е свързан.')
            if all(disk['full'] for disk in disks):
                return OSError(f'Диск {", ".join(disk["folder"].drive for disk in disks)} е почти пълен: за временните кадри трябват {amount(need + held)}, а има място за {amount(sum(rooms) + held)}. Освободи място на диска.')
            return OSError(f'Няма място за временните кадри: нужни {amount(need + held)}, може {amount(sum(rooms) + held)}. Избери по-малко или увеличи мястото в плъгина.')
        if whole and (need > sum(rooms) or any(row['size'] > biggest for row in rows.values())):
            raise full()
        old = sorted(((*copy, disk) for disk in disks for copy in disk['old']), key=lambda copy: copy[0], reverse=True)
        places = {}
        for ident, row in rows.items():
            if row['size'] > biggest:
                continue
            while not (disk := next((disk for disk in disks if disk['left'] >= row['size']), None)) and old:
                _, size, folder, place = old.pop()
                if self.drop(folder):
                    place['left'] += size
            if disk:
                disk['left'] -= row['size']
                places[ident] = disk['folder'] / ident / Path(row['relative']).name
            elif whole:
                raise full()
        return places

    def drop(self, folder):
        """False when a program still has the file open: it stays for the next time."""
        try:
            for file in list(os.scandir(folder)):
                os.unlink(file.path)
            os.rmdir(folder)
        except FileNotFoundError:
            pass  # someone else removed it
        except OSError:
            return False
        finally:
            self.note(Path(folder))
        return True

    def forget(self, archive):
        """The copies of an archive that is removed. The other computer keeps its files."""
        with self.catalog.store.db() as db:
            idents = [r[0] for r in db.execute('SELECT id FROM files WHERE archive=?', (archive,))]
        self.clear(idents)

    def clear(self, idents):
        idents = set(idents)
        for small in (self.home / 'Glance').glob('*') if idents else ():
            if small.name.partition('-')[0] in idents:
                small.unlink(missing_ok=True)
        for drive, _ in self.disks if idents else ():
            for *_, folder in self.kept(self.folder_of(drive)):
                if os.path.basename(folder) in idents:
                    self.drop(folder)
