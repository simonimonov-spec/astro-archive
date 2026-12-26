"""Compressing frames of an archive in place: "name.fit" becomes "name.fit.fz", the original goes to the trash.

The record keeps its id, so the decision, the groups, the links and the measurements stay with the frame.
Restoring the original from the trash (also Ctrl+Z) puts it back and removes the compressed copy (Catalog.restore).
"""
from __future__ import annotations
import contextlib, json, shutil, threading, time, uuid
from Backend.Fits.packing import pack_file, packable
from Backend.Foundation.branding import companion
from Backend.Foundation.runtime import digest, parallel

WORKERS = 2  # with more, the threads wait for each other: 6 frames of 16 MB took 4,3 s with one, 3,4 s with two, 6,0 s with four


def carry_measurements(db, ident, old, new):
    """The measurements of a file are kept under its size and time; the same pixels keep them. old, new: (size, mtime)."""
    old, new = (f':{size}:{mtime}' for size, mtime in (old, new))
    db.execute('UPDATE OR REPLACE measurements SET signature=substr(signature,1,length(signature)-length(?))||? '
               'WHERE file=? AND substr(signature,-length(?))=?', (old, new, ident, old, old))


@contextlib.contextmanager
def _quiet(catalog, archive, cancel):
    """The archive while nothing else changes it; a check that is running is waited for."""
    for _ in range(120):
        with catalog.operation_lock:
            lock = catalog.scan_locks.setdefault(archive, threading.Lock())
            if lock.acquire(False):
                try:
                    yield
                    return
                finally:
                    lock.release()
        if cancel.is_set():
            raise InterruptedError('Компресирането е спряно.')
        time.sleep(.5)
    raise ValueError('Архивът се обновява. Опитай отново след малко.')


def _replace(catalog, row, copy, source_hash, copy_hash):
    """The verified copy takes the place of the frame, whose file goes to the trash. Returns the trash entry."""
    from Core import storage_native
    catalog.require_unlocked([row['id']])
    archive = row['archive']
    source = catalog.resolve(archive, row['relative'])
    if row.get('fingerprint') and row['fingerprint'] != source_hash or digest(source) != source_hash:
        raise ValueError('Съдържанието на кадъра е променено. Провери архива и опитай отново.')
    target, side = source.with_name(source.name + '.fz'), companion(source)
    target_side = companion(target)
    if target.exists() or target_side.exists():
        raise FileExistsError('Вече има компресирано копие с това име.')
    entry = uuid.uuid4().hex
    manifest = dict(id=entry, file=row, hash=source_hash, originalName=source.name, created=time.time(),
                    sideHash=digest(side) if side.exists() else None, packed=copy_hash)
    try:
        if side.exists():
            shutil.copy2(side, target_side)
        if storage_native.move(copy, target):
            raise OSError('Компресираното копие не може да застане до кадъра.')
        if not catalog._trash_in_place(row, source, side, manifest):
            raise OSError('Оригиналът не може да се премести в кошчето на архива.')
    except BaseException:
        if source.exists():
            target.unlink(missing_ok=True)
            target_side.unlink(missing_ok=True)
        raise
    stat, relative = target.stat(), row['relative'] + '.fz'
    meta = dict(row['meta'], size=stat.st_size, mtime=stat.st_mtime_ns,
                companionMtime=target_side.stat().st_mtime_ns if target_side.exists() else 0)
    with catalog.store.db() as db:
        catalog.free_places(db, archive, [relative])
        db.execute('UPDATE files SET relative=?,size=?,mtime=?,meta=?,fingerprint=?,deleted=0 WHERE id=?',
                   (relative, stat.st_size, stat.st_mtime_ns, json.dumps(meta, ensure_ascii=False), copy_hash, row['id']))
        carry_measurements(db, row['id'], (row['size'], row['mtime']), (stat.st_size, stat.st_mtime_ns))
    catalog.browse.cache.pop(archive, None)
    return entry


def pack(catalog, ids, cancel, progress, result=None):
    """Compress the frames. ``result`` is filled as they are done, so a stopped task can still be undone:
    entries (trash), before and after (bytes), problems [(name, why)]."""
    result = {} if result is None else result
    result.update(entries=[], before=0, after=0, problems=[])
    rows, locked = [], catalog.locked_files(ids)
    for ident in dict.fromkeys(ids):
        row = catalog.record(ident)
        name = row['relative'].rpartition('/')[2]
        if ident.startswith('shared-') or catalog.is_reference(row['archive']):
            result['problems'].append((name, 'Файловете на този архив не се променят.'))
        elif ident in locked:
            result['problems'].append((name, 'Кадърът е заключен.'))
        elif not packable(name):
            result['problems'].append((name, 'Не е FITS кадър или вече е компресиран.'))
        else:
            rows.append(row)
    need = {}
    for row in rows:
        root = catalog.copy_root(row['archive'])
        need[root.anchor] = need.get(root.anchor, 0) + row['size'] * 3 // 4
    for anchor, size in need.items():  # the originals still wait in the trash of the same disk
        if shutil.disk_usage(anchor).free < size + 2 ** 30:
            raise OSError(f'Няма място на диск {anchor} за компресираните копия.')
    made, guard = set(), threading.Lock()

    def work(row):
        try:
            source = catalog.resolve(row['archive'], row['relative'])
            source_hash = digest(source)
            copy = pack_file(source)
            with guard:
                made.add(copy)
            return copy, source_hash, digest(copy)
        except (OSError, ValueError) as error:
            return error
    try:
        found = parallel(lambda i: work(rows[i]), range(len(rows)), WORKERS, cancel,
                         source=lambda i: str(catalog.root(rows[i]['archive'])))
        for done, (index, answer) in enumerate(found, 1):
            row = rows[index]
            try:
                if isinstance(answer, Exception):
                    raise answer
                copy, source_hash, copy_hash = answer
                size = copy.stat().st_size
                with _quiet(catalog, row['archive'], cancel):
                    result['entries'].append(_replace(catalog, catalog.record(row['id']), copy, source_hash, copy_hash))
                result['before'] += row['size']
                result['after'] += size
            except InterruptedError:
                raise
            except (OSError, ValueError) as error:
                result['problems'].append((row['relative'].rpartition('/')[2], str(error)))
            progress(done, len(rows), 'Компресиране и проверка на кадрите')
    finally:
        for copy in made:  # those that did not take a place
            copy.unlink(missing_ok=True)
        if result['entries']:
            catalog.events.emit('archive.changed')
    return result
