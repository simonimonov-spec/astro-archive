"""Archives of other computers.

The records of a foreign archive live in this catalogue, so listing, search, decisions and measurements
work as for an own archive. Its files stay where they are; one is brought into the temporary folder when
something reads it. The folder has a limit: what was used longest ago makes room for the next file.

The connection itself belongs to a plugin (``connect``). Nothing here writes to a foreign archive."""
from __future__ import annotations
import gzip, hashlib, json, os, re, shutil, threading, time
from pathlib import Path
from Backend.Fits.images import METADATA_FIELDS, METADATA_VERSION, finite
from Backend.Foundation.runtime import drain_search

PREFIX = 'remote-'
OWN = "archive NOT GLOB 'remote-*'"  # SQL: only what this computer keeps
ROWS, LINE, TEXT = 2_000_000, 1_000_000, 1000  # limits of a catalogue that came from elsewhere
PART = 2 * 10**9  # so much is brought at a time when files are taken into an own archive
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


class Foreign:
    KEEP_FREE = 5 * 10**9  # the disk of the program is never filled to the end

    def __init__(self, catalog):
        self.catalog, self.limit = catalog, 20 * 10**9
        self.folder = Path(catalog.store.folder) / 'Foreign'
        self.links, self.lock, self.coming = {}, threading.Lock(), {}

    # What the plugin gives ---------------------------------------------------
    def connect(self, owner, link):
        """``link``: fetch(archive, files, cancel, progress), refresh(archive, cancel), send(archive, path, context)."""
        self.links[owner] = link

    def disconnect(self, owner):
        self.links.pop(owner, None)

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
        with self.catalog.operation_lock, self.catalog.store.db() as db:
            known = {r[0]: tuple(r)[1:] for r in db.execute('SELECT id,relative,size,mtime,added,meta FROM files WHERE archive=?', (archive,))}
            old = [i for i, row in known.items() if rows.get(i) != row]
            new = [i for i, row in rows.items() if known.get(i) != row]
            db.executemany('DELETE FROM files WHERE id=?', ((i,) for i in old))
            db.executemany('INSERT INTO files(id,archive,relative,size,mtime,added,meta,deleted) VALUES(?,?,?,?,?,?,?,0)',
                           ((i, archive, *rows[i]) for i in new))
            drain_search(db)
        self.clear(i for i in old if i not in rows or rows[i][:3] != known[i][:3])  # another file now, or none
        self.state(archive, len(rows))
        self.catalog.browse.cache.pop(archive, None)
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
    def place(self, row):
        """Where the file is, or will be once it is brought."""
        return self.folder / row['id'] / Path(row['relative']).name

    def here(self, row):
        try:
            stat = self.place(row).stat()
        except OSError:
            return False
        return stat.st_size == row['size'] and abs(stat.st_mtime_ns - row['mtime']) < 1_000_000

    def path(self, row, cancel=None):
        """The file of one record, brought when it is not here."""
        if not self.here(row):
            self.bring([row], cancel)
        target = self.place(row)
        os.utime(target, ns=(time.time_ns(), row['mtime']))  # when it was last used
        return target

    def bring(self, rows, cancel=None, progress=None, whole=False):
        """Bring the files that are not here yet, many at once. ``whole``: all are needed together, so all must fit;
        otherwise as many as fit, and the rest come one by one when they are read."""
        rows = {row['id']: row for row in rows if not self.here(row)}
        room = min(self.limit, self.used()[0] + shutil.disk_usage(self.catalog.store.folder).free - self.KEEP_FREE)
        need = sum(row['size'] for row in rows.values())
        if need > room and (whole or len(rows) == 1):
            raise OSError(f'Няма място за временните кадри: нужни {need / 1e9:.1f} GB, може {max(0, room) / 1e9:.1f} GB. Избери по-малко или увеличи мястото в плъгина.')
        mine, others, size = {}, [], 0
        with self.lock:
            for ident, row in rows.items():
                if ident in self.coming:
                    others.append(self.coming[ident])  # another tool is already bringing it
                elif self.here(row):
                    continue  # it came while this one was asking
                elif size + row['size'] <= room:
                    size += row['size']
                    mine[ident] = row
                    self.coming[ident] = threading.Event()
        try:
            self._fetch(mine, size, cancel, progress)
        except OSError:
            if whole or len(rows) == 1:
                raise  # otherwise each file tells its own trouble when it is read
        finally:
            with self.lock:
                for ident in mine:
                    self.coming.pop(ident).set()
        for event in others:
            while not event.wait(.2):
                if cancel is not None and cancel.is_set():
                    raise InterruptedError('Свалянето на кадрите е спряно.')
        if others and (left := [row for row in rows.values() if row['id'] not in mine and not self.here(row)]) and (whole or len(rows) == 1):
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
        while rows:
            part, size = [], 0
            while rows and (not part or size + rows[0]['size'] <= min(PART, self.limit // 2)):
                part.append(rows.pop(0)['id'])
                size += self.catalog.record(part[-1])['size']
            self.catalog.bring(part, cancel, lambda now, _, text, base=done: progress(base + now, total, text), whole=True)
            report = self.catalog.import_files([self.catalog.path(i) for i in part], cancel, lambda *_: None, forced_archive=target)
            for name in out:
                out[name] += report[name]
            done += size
        return out

    def _fetch(self, rows, size, cancel, progress):
        if not rows:
            return
        self.make_room(size, rows)
        archives = {}
        for row in rows.values():
            self.place(row).parent.mkdir(parents=True, exist_ok=True)
            archives.setdefault(row['archive'], []).append(row)
        done = 0
        for archive, part in archives.items():
            def told(bytes_, seconds, base=done):
                if progress:
                    speed = f' · {bytes_ / seconds / 1e6:.0f} MB/s' if seconds > 1 else ''
                    progress(base + bytes_, size, f'Кадри от другия компютър · {(base + bytes_) / 1e6:.0f} от {size / 1e6:.0f} MB{speed}')
            self.link(archive, 'fetch')(archive, [[r['meta']['remoteKey'], str(self.place(r)), r['size'], r['mtime']] for r in part], cancel, told)
            done += sum(r['size'] for r in part)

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

    # The temporary folder ----------------------------------------------------
    def kept(self):
        """[(last used, bytes, folder)] of what is here."""
        found = []
        try:
            folders = [e for e in os.scandir(self.folder) if e.is_dir(follow_symlinks=False)]
        except FileNotFoundError:
            return found
        for entry in folders:
            try:
                files = [f.stat() for f in os.scandir(entry.path)]
            except OSError:
                continue
            found.append((max((s.st_atime for s in files), default=0), sum(s.st_size for s in files), entry.path))
        return found

    def used(self):
        kept = self.kept()
        return sum(size for _, size, _ in kept), len(kept)

    def make_room(self, need, keep=()):
        """Remove what was used longest ago until ``need`` fits both in the limit and on the disk."""
        kept = sorted(self.kept())
        used, free = sum(size for _, size, _ in kept), shutil.disk_usage(self.catalog.store.folder).free
        for _, size, folder in kept:
            if used + need <= self.limit and free - need >= self.KEEP_FREE:
                break
            if os.path.basename(folder) in keep or os.path.basename(folder) in self.coming:
                continue
            if self.drop(folder):
                used, free = used - size, free + size

    @staticmethod
    def drop(folder):
        """False when a program still has the file open: it stays for the next time."""
        try:
            for file in list(os.scandir(folder)):
                os.unlink(file.path)
            os.rmdir(folder)
        except OSError:
            return False
        return True

    def forget(self, archive):
        """The copies of an archive that is removed. The other computer keeps its files."""
        with self.catalog.store.db() as db:
            idents = [r[0] for r in db.execute('SELECT id FROM files WHERE archive=?', (archive,))]
        self.clear(idents)

    def clear(self, idents):
        for ident in idents:
            if (self.folder / ident).is_dir():
                self.drop(self.folder / ident)
