"""Self-healing of archive records whose file is no longer at its recorded place.

A missing file is looked for by size and then by SHA-256. Nothing here overwrites
or deletes a file. A record is only reported absent (and, with ``remove``, soft
deleted with ``deleted=1``) when its archive is reachable, the place was checked
without errors and the file is truly not there. Reference searches cover the old
folder and one folder above it, never a whole drive."""
from __future__ import annotations
import json, os, time, uuid
from pathlib import Path, PurePath
from Backend.Foundation.branding import companion as companion_path, marker as archive_marker
from Backend.Foundation.runtime import digest, within, read_json, atomic_json

REVIEW_SHARE=.5     # more than this share of active records lost at once...
REVIEW_MINIMUM=10   # ...and at least this many: nothing is removed, the owner reviews it

def mass_loss(lost,active):
    """Too many records vanished at once to trust the folder (empty mount point, wrong disk)."""
    return lost>=REVIEW_MINIMUM and lost>active*REVIEW_SHARE

class Budget:
    """Limits one search: seconds of work and number of files hashed."""
    def __init__(self,seconds=None,hashes=None):
        self.deadline=time.monotonic()+seconds if seconds else None;self.hashes=hashes
    def check(self):
        if self.deadline is not None and time.monotonic()>self.deadline:raise BudgetExhausted()
    def spend(self):
        self.check()
        if self.hashes is not None:
            if self.hashes<=0:raise BudgetExhausted()
            self.hashes-=1

class BudgetExhausted(Exception):pass

def _key(path):return os.path.normcase(os.path.abspath(str(path)))

def _location(row):
    meta=row.get('meta')
    if isinstance(meta,str):
        try:meta=json.loads(meta)
        except ValueError:return None
    return (meta or {}).get('location')

def presence(path):
    """'present', 'absent' (proven not there) or the OSError raised while checking."""
    try:os.lstat(path);return 'present'
    except (FileNotFoundError,NotADirectoryError):return 'absent'
    except OSError as error:return error

def _marker_id(root):
    """The id in the archive marker; '' when there is none, None when it cannot be read."""
    try:return read_json(archive_marker(root,'archive'),{}).get('id') or ''
    except (OSError,ValueError,AttributeError):return None

PROOF_HASHES=3      # at most this many present records are also checked by SHA-256

def adoption_needed(active):
    """Proven records needed to accept a folder without its marker: half, and at least one."""
    return max(1,-(-active//2))

def _known_present(catalog,archive_id,root,found=None):
    """(proven, named, active): how many active records are proven to be at their
    recorded path in this folder, and how many merely have a file at that path. A record is proven when the file there has the recorded size
    and, for the first few records with a fingerprint, the same SHA-256. A read error
    is never proof. Stops as soon as enough records are proven."""
    with catalog.store.db() as db:
        rows=[dict(r) for r in db.execute('SELECT relative,size,fingerprint FROM files WHERE archive=? AND deleted=0',(archive_id,))]
    needed=adoption_needed(len(rows));proven=0;named=0;hashed=0
    for row in rows:
        try:
            if found is not None:
                if row['relative'] not in found:continue
                path,size=Path(found[row['relative']][0]),found[row['relative']][1]
            else:
                path=within(root,row['relative'],existing=False);stat=os.lstat(path)
                if not os.path.isfile(path):continue
                size=stat.st_size
        except (OSError,ValueError):continue
        named+=1
        if size!=row['size']:continue
        if row['fingerprint'] and hashed<PROOF_HASHES:
            hashed+=1
            try:
                if digest(path)!=row['fingerprint']:continue
            except OSError:continue
        proven+=1
        if proven>=needed:break
    return proven,named,len(rows)

def folder_state(catalog,archive_id,root,found=None):
    """'ok', 'adopt' (the folder is the archive, but its identity or marker must be
    written), 'unproven' (files sit at enough recorded paths but were changed, so
    they are indexed, but no marker is written and nothing is removed) or
    'unavailable' (empty mount point, another disk, another archive).

    A matching marker proves the folder. Without one, the folder is the archive only
    when at least half of the active records (and at least one) are proven to be at
    their recorded paths by size and, for a few, by SHA-256."""
    identity=catalog.settings.archive(archive_id).get('identity');marker=_marker_id(root)
    if identity and marker==identity:return 'ok'
    if marker is None or (identity and marker):return 'unavailable'  # unreadable, or another archive's marker
    proven,named,active=_known_present(catalog,archive_id,root,found)
    if not active:return 'ok'
    if proven>=adoption_needed(active):return 'adopt'
    return 'unproven' if named>=adoption_needed(active) else 'unavailable'

def adopt(catalog,archive_id,root):
    """Give a legacy archive an identity, or rewrite a lost marker, like saving settings does."""
    archive=catalog.settings.archive(archive_id)
    archive['identity']=archive.get('identity') or _marker_id(root) or uuid.uuid4().hex
    atomic_json(archive_marker(root,'archive'),dict(id=archive['identity'],version=1))
    catalog.settings.save()

def available(catalog,archive_id,cheap=False,location=None):
    """Folder archive: its root exists and carries its identity. Reference archive:
    the drive of at least one record exists.

    ``cheap`` (used on access) never sweeps the records: a folder archive needs its
    root and a matching marker, a reference archive the drive of ``location``."""
    if cheap:
        if catalog.is_reference(archive_id):
            anchor=Path(location).anchor if location else ''
            return bool(anchor) and os.path.isdir(anchor)
        try:root=catalog.root(archive_id)
        except (FileNotFoundError,ValueError):return False
        identity=catalog.settings.archive(archive_id).get('identity')
        return bool(identity) and _marker_id(root)==identity
    if catalog.is_reference(archive_id):
        with catalog.store.db() as db:
            locations=[r[0] for table in ('files','assets') for r in db.execute(f"SELECT json_extract(meta,'$.location') FROM {table} WHERE archive=? AND deleted=0 AND json_valid(meta)",(archive_id,))]
        anchors={Path(l).anchor for l in locations if l}
        return not anchors or any(a and os.path.isdir(a) for a in anchors)
    try:root=catalog.root(archive_id)
    except (FileNotFoundError,ValueError):return False
    return folder_state(catalog,archive_id,root) in ('ok','adopt')

def unmarked(catalog,archive_id):
    """A folder archive without an identity whose folder is reachable and has no marker
    (saved before identities existed). Access cannot prove it, but it is not unavailable."""
    try:
        if catalog.is_reference(archive_id) or catalog.settings.archive(archive_id).get('identity'):return False
        root=catalog.root(archive_id)
    except (FileNotFoundError,ValueError):return False
    return _marker_id(root)==''

def _home():
    try:return Path.home()
    except (RuntimeError,KeyError,OSError):return None

def _too_wide(folder):
    """A drive root, the user's home folder or any folder above it."""
    if folder==type(folder)(folder.anchor):return True
    home=_home()
    if home is None:return False
    home=type(folder)(str(home))
    return folder==home or folder in home.parents

def search_area(location):
    """(folder, recursive) to search for a lost referenced file: the old folder and
    one folder above it, but never a drive root, the user's home folder or above it."""
    folder=(location if isinstance(location,PurePath) else Path(location)).parent
    if _too_wide(folder):return folder,False  # the file sat on a drive root or in the home folder: only its own files
    parent=folder.parent
    if _too_wide(parent):return folder,True
    return parent,True

SKIPPED_FOLDERS={'appdata','$recycle.bin','system volume information'}
HIDDEN=0x2;SYSTEM=0x4
OFFLINE=0x1000;RECALL_ON_OPEN=0x40000;RECALL_ON_DATA_ACCESS=0x400000  # cloud placeholders
PLACEHOLDERS='placeholders'  # key in a pool: sizes of cloud placeholders that were not read

def attributes(entry):
    """Windows file attributes of a directory entry; 0 elsewhere or when unknown."""
    try:return getattr(entry.stat(follow_symlinks=False),'st_file_attributes',0) or 0
    except OSError:return 0

def _skipped_folder(entry):
    """Hidden and system folders are never searched; their errors do not count."""
    if entry.name.startswith('.') or entry.name.casefold() in SKIPPED_FOLDERS:return True
    return bool(attributes(entry)&(HIDDEN|SYSTEM))

def _pool(folder,recursive,cancel,budget,errors):
    """Files under a folder grouped by size, and whether every folder could be read.
    Hidden and system entries, links, junctions and cloud placeholders (which
    would be downloaded when read) are skipped. The sizes of skipped placeholders
    are kept under the key PLACEHOLDERS: a lost file of such a size may be one of them."""
    pool={PLACEHOLDERS:set()};pending=[str(folder)];complete=True
    while pending:
        if cancel.is_set():raise InterruptedError()
        if budget:budget.check()
        current=pending.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.name.startswith('.') or entry.is_symlink() or getattr(entry,'is_junction',lambda:False)():continue
                        if entry.is_dir(follow_symlinks=False):
                            if recursive and not _skipped_folder(entry):pending.append(entry.path)
                            continue
                    except OSError:continue  # an entry that cannot even be classified is not searched
                    flags=attributes(entry)
                    if flags&(OFFLINE|RECALL_ON_OPEN|RECALL_ON_DATA_ACCESS):
                        if not flags&(HIDDEN|SYSTEM):
                            try:pool[PLACEHOLDERS].add(entry.stat(follow_symlinks=False).st_size)
                            except OSError:complete=False  # its size is unknown: it may be the lost file
                        continue
                    if flags&(HIDDEN|SYSTEM):continue
                    try:size=entry.stat(follow_symlinks=False).st_size
                    except OSError as error:complete=False;errors.append(dict(path=entry.path,problem=str(error)));continue
                    pool.setdefault(size,[]).append(Path(entry.path))
        except OSError as error:complete=False;errors.append(dict(path=str(current),problem=str(error)))
    return pool,complete

UNREADABLE=object()

def _match(row,pool,hashes,taken,cancel,budget,errors):
    """(path, certain). ``certain`` is False when a candidate of the same size could
    not be hashed, or a cloud placeholder of that size was skipped: the file may be
    that one, so the record is not absent."""
    fingerprint=row.get('fingerprint')
    if not fingerprint:return None,True  # without a recorded SHA-256 nothing can be proven
    certain=row.get('size') not in pool.get(PLACEHOLDERS,())
    for path in pool.get(row.get('size'),[]):
        if cancel.is_set():raise InterruptedError()
        key=_key(path)
        if key in taken:continue
        if key not in hashes:
            if budget:budget.spend()
            try:hashes[key]=digest(path)
            except OSError as error:hashes[key]=UNREADABLE;errors.append(dict(path=str(path),problem=str(error)))
        if hashes[key] is UNREADABLE:certain=False
        elif hashes[key]==fingerprint:return path,True
    return None,certain

def heal(catalog,archive_id,missing_rows,found_new,cancel,*,remove=False,budget=None):
    """Find, move back or re-point records whose file is missing.

    ``missing_rows``: dicts with id, relative, size, fingerprint (and meta for references).
    ``found_new``: folder archives only, relative -> path (or (path,size,mtime)) of files
    no active record owns. Returns counts plus ``absent`` (ids proven gone; soft deleted
    only with ``remove``), ``paths`` (final relative -> file), ``consumed`` (entries of
    ``found_new`` now owned by a healed record), ``errors`` and ``exhausted``."""
    result=dict(restored=0,updated=0,removed=0,absent=[],paths={},consumed=[],errors=[],exhausted=False)
    if not missing_rows:return result
    try:
        if catalog.is_reference(archive_id):_heal_reference(catalog,archive_id,missing_rows,cancel,budget,result)
        else:_heal_folder(catalog,archive_id,missing_rows,found_new or {},cancel,budget,result)
    except BudgetExhausted:result['exhausted']=True
    if remove and result['absent']:
        with catalog.store.db() as db:db.executemany('UPDATE files SET deleted=1 WHERE id=? AND deleted=0',[(i,) for i in result['absent']])
        result['removed']=len(result['absent'])
    return result

def _plugin(catalog,archive):
    """Plugin archives keep their own file layout: a heal only re-points the record."""
    info=next((a for a in catalog.settings.value['archives'] if a.get('id')==archive),{})
    return bool(info.get('ownerPlugin')) or str(archive).startswith('plugin-')

def _heal_folder(catalog,archive,rows,found_new,cancel,budget,result):
    root=catalog.root(archive);pool={};owner={};errors=result['errors'];plugin=_plugin(catalog,archive)
    for rel,value in found_new.items():
        if isinstance(value,tuple):path,size=Path(value[0]),value[1]
        else:
            path=Path(value)
            try:size=path.stat().st_size
            except OSError as error:errors.append(dict(path=str(path),problem=str(error)));continue
        pool.setdefault(size,[]).append(path);owner[_key(path)]=rel
    hashes={};taken=set()
    for row in rows:
        if cancel.is_set():raise InterruptedError()
        found,certain=_match(row,pool,hashes,taken,cancel,budget,errors)
        if found is None:
            if not certain:continue
            try:state=presence(within(root,row['relative'],existing=False))
            except (OSError,ValueError) as error:state=error
            if state=='absent':result['absent'].append(row['id'])
            elif state!='present':errors.append(dict(path=row['relative'],problem=str(state)))
            continue
        taken.add(_key(found));new_rel=owner[_key(found)]
        target=within(root,row['relative'],existing=False)
        side=companion_path(found);side_target=target.with_name(target.name+side.name[len(found.name):])
        has_side=side.exists()
        # Moved back only onto a free place; the companion file always travels with it.
        if not plugin and not os.path.lexists(target) and not (has_side and os.path.lexists(side_target)):
            try:
                target.parent.mkdir(parents=True,exist_ok=True)
                if os.path.lexists(target):raise FileExistsError(str(target))
                os.rename(found,target)  # Windows refuses an occupied target
            except OSError:pass
            else:
                if has_side:
                    try:
                        if os.path.lexists(side_target):raise FileExistsError(str(side_target))
                        os.rename(side,side_target)
                    except OSError as error:errors.append(dict(path=str(side),problem='Придружаващият файл не беше преместен: '+str(error)))
                result['restored']+=1;result['paths'][row['relative']]=target;result['consumed'].append(new_rel)
                continue
        # The place is taken: keep both files and point the record at where its file is now.
        with catalog.store.db() as db:occupant=db.execute('SELECT id,deleted FROM files WHERE archive=? AND relative=?',(archive,new_rel)).fetchone()
        if occupant and not occupant['deleted']:
            errors.append(dict(path=new_rel,problem='Мястото е заето от друг запис.'));continue
        aside=catalog.free_relative('files',archive,new_rel) if occupant else None
        with catalog.store.db() as db:
            # A deleted record holding the slot is kept, under another name; the healed record keeps its id.
            if occupant:db.execute('UPDATE files SET relative=? WHERE id=?',(aside,occupant['id']))
            db.execute('UPDATE files SET relative=? WHERE id=?',(new_rel,row['id']))
        result['updated']+=1;result['paths'][new_rel]=found;result['consumed'].append(new_rel)

def _heal_reference(catalog,archive,rows,cancel,budget,result):
    with catalog.store.db() as db:
        taken={_key(r[0]) for r in db.execute("SELECT json_extract(meta,'$.location') FROM files WHERE archive=? AND deleted=0 AND json_valid(meta)",(archive,)) if r[0]}
    pools={};hashes={};errors=result['errors']
    for row in rows:
        if cancel.is_set():raise InterruptedError()
        location=_location(row)
        if not location:continue
        lost=Path(location)
        if not os.path.isdir(lost.anchor):continue  # the drive is not connected: touch nothing
        folder,recursive=search_area(lost);folder=Path(folder)
        if not folder.is_dir():continue
        area=(_key(folder),recursive)
        if area not in pools:pools[area]=_pool(folder,recursive,cancel,budget,errors)
        pool,complete=pools[area]
        found,certain=_match(row,pool,hashes,taken,cancel,budget,errors)
        if found is None:
            # Only a fully read and hashed area, a still existing old folder and a file
            # proven absent allow removal; any read error leaves the record as it is.
            if not complete or not certain:continue
            state=presence(lost)
            if state=='absent' and presence(lost.parent)=='present':result['absent'].append(row['id'])
            elif state not in ('absent','present'):errors.append(dict(path=str(lost),problem=str(state)))
            continue
        taken.add(_key(found));found=found.resolve()
        try:mtime=found.stat().st_mtime_ns
        except OSError as error:errors.append(dict(path=str(found),problem=str(error)));continue
        with catalog.store.db() as db:
            db.execute("UPDATE files SET meta=json_set(meta,'$.location',?),mtime=? WHERE id=? AND json_valid(meta)",(str(found),mtime,row['id']))
        result['updated']+=1;result['paths'][row['relative']]=found
