"""Persistent incremental catalog and archive actions, independent of the UI."""
from __future__ import annotations
from Backend.Foundation.branding import companion as companion_path, marker as archive_marker
import contextlib, datetime as dt, hashlib, itertools, json, os, shutil, tempfile, threading, time, uuid, zipfile
from pathlib import Path
from Backend.Foundation.runtime import atomic_json, read_json, within, digest, parallel
from Backend.Fits.images import metadata, IMAGES, FITS, component, finite, METADATA_VERSION, METADATA_FIELDS
from Backend.Archive.structure import schema,destination,render,FIELDS,preset
from Backend.Archive.browse import BrowseIndex, blank, accumulate
from Backend.Archive import assets as asset_model
from Backend.Archive.search import Search
from Backend.Archive.archives import archive_for
from Backend.Archive import formats
from Backend.Archive import locate
from Core.archive_native import put_files,read_rows,walk

def listing(root,images,materials,errors,cancel,workers=4,born=None):
    """Classify directory entries in the native archive index; ``born`` collects creation times."""
    assets={suffix for suffix,category in asset_model.SUFFIXES.items()
            if category in asset_model.ASSET_CATEGORIES}
    def receive(packet):
        if 'errorPath' in packet:
            errors.append(dict(path=packet['errorPath'],problem=packet['problem']))
            return
        for relative,size,mtime,is_image,created in packet['files']:
            (images if is_image else materials)[relative]=(root/relative,size,mtime)
            if born is not None and created is not None:born[relative]=created
    # The task's pace for this drive (fewer threads on a busy HDD), at most the chosen workers.
    if hasattr(cancel,'width'):workers=max(1,cancel.width(workers,root))
    walk(root,IMAGES,assets,cancel,receive,workers)

def free_name(target):
    """The same name, or "name (1).fit", "name (2).fit"… when a different file already uses it."""
    target=Path(target);number=0;candidate=target
    while candidate.exists():
        number+=1;candidate=target.with_name(f'{target.stem} ({number}){target.suffix}')
    return candidate

def inspect_file(path):
    try:return dict(meta=metadata(path))
    except Exception as error:return dict(error=str(error))

def in_order(function,items,workers,cancel,path=str):
    """parallel() over items, yielded as (item, result) in the original order.
    ``path`` names the file of an item, so the task can pace reads per drive."""
    done={};position=0
    for index,result in parallel(lambda i:function(items[i]),range(len(items)),workers,cancel,source=lambda i:path(items[i])):
        done[index]=result
        while position in done:yield items[position],done.pop(position);position+=1

def read_frame(source):
    """Header and SHA-256 of a frame to import, read ahead on a worker thread."""
    try:
        if source.suffix.lower() not in IMAGES or source.is_symlink():raise ValueError('Неподдържан файл.')
        return dict(meta=metadata(source),fingerprint=digest(source))
    except Exception as error:return dict(error=str(error))

class ImportBatch:
    """Records of an import written together: up to 500 files or 2 s of work in one transaction.
    The operation lock is held while records are pending, so no other archive operation sees
    a copied file without its record. A copy whose record cannot be written is removed again.
    A resumable import (checkpoint) uses limit=1: each published file is recorded before the next."""
    def __init__(self,catalog,put,imported,errors,touched,originals,copies,limit=500):
        self.catalog,self.put,self.limit=catalog,put,limit
        self.imported,self.errors,self.touched,self.originals,self.copies=imported,errors,touched,originals,copies
        self.pending=[];self.started=0;self.fingerprints=set();self.relatives=set()
    def seen(self,archive,fingerprint):return (archive,fingerprint) in self.fingerprints
    def taken(self,archive):return {rel for a,rel in self.relatives if a==archive}
    def add(self,archive,item,source,target=None,owned=False,moving=False):
        """item: (path, meta, added, fingerprint, relative) as for put_many."""
        if not self.pending:self.catalog.operation_lock.acquire();self.started=time.monotonic()
        self.pending.append((archive,item,str(source),target,owned,moving))
        self.fingerprints.add((archive,item[3]))
        if item[4] is not None:self.relatives.add((archive,item[4]))
        if len(self.pending)>=self.limit or time.monotonic()-self.started>=2:self.flush()
    def flush(self):
        if not self.pending:return
        batch=self.pending[:];self.pending.clear();self.fingerprints.clear();self.relatives.clear()
        try:
            for archive,group in itertools.groupby(batch,key=lambda entry:entry[0]):
                group=list(group)
                try:ids=self.put(archive,[entry[1] for entry in group])
                except Exception:ids=None  # find the failing file; the others are still written
                for n,(_,item,source,target,owned,moving) in enumerate(group):
                    try:ident=ids[n] if ids else self.put(archive,[item])[0]
                    except Exception as error:
                        self.errors.append(dict(path=source,problem=str(error)))
                        if owned:target.unlink(missing_ok=True);companion_path(target).unlink(missing_ok=True)
                        continue
                    self.imported.append(ident);self.touched.add(archive)
                    if moving:self.originals[source]=item[3];self.copies[source]=str(target)
        finally:self.catalog.operation_lock.release()

class FrameWriter:
    """Checkpoints of a scan: up to 1000 frames or 10 s of work in one transaction.
    A failing batch is written file by file, so one bad file does not stop the others."""
    def __init__(self,catalog,archive,errors):
        self.catalog,self.archive,self.errors=catalog,archive,errors;self.pending=[];self.written=time.monotonic()
    def add(self,item):
        self.pending.append(item)
        if len(self.pending)>=1000 or time.monotonic()-self.written>=10:self.flush()
    def problem(self,rel,path,error):
        self.errors.append(dict(path=str(path),problem=str(error)))
        with self.catalog.store.db() as db:db.execute("UPDATE files SET meta=json_set(meta,'$.indexProblem',?) WHERE archive=? AND relative=? AND json_valid(meta)",(str(error),self.archive,rel))
    def flush(self):
        batch=self.pending[:];self.pending.clear();self.written=time.monotonic()
        try:
            if batch:self.catalog.put_many(self.archive,batch)
        except (OSError,ValueError):
            for item in batch:
                try:self.catalog.put_many(self.archive,[item])
                except (OSError,ValueError) as error:self.problem(item[4],item[0],error)

class Catalog:
    def __init__(self,store,settings,events):
        self.store,self.settings,self.events=store,settings,events
        self.scan_locks={};self.scan_states={};self.operation_lock=threading.RLock();self.heal_misses={};self.heal_cooldowns={}
        self.browse=BrowseIndex(self);self.shared_sources=None;self.search=Search(store,settings)
    def index_status(self,archive):
        state=self.scan_states.get(archive)
        if state is None:
            with self.store.db() as db:row=db.execute('SELECT document FROM archive_index WHERE archive=?',(archive,)).fetchone()
            state=json.loads(row[0]) if row else {}
            self.scan_states[archive]=dict(state)
        state=dict(state);lock=self.scan_locks.get(archive)
        state['building']=bool(lock and lock.locked())
        state['stale']=not state.get('complete',False) or state.get('metadataVersion')!=METADATA_VERSION
        return state
    def save_index_status(self,archive,state):
        self.scan_states[archive]=dict(state)
        with self.store.db() as db:db.execute('INSERT OR REPLACE INTO archive_index VALUES(?,?)',(archive,json.dumps(state,ensure_ascii=False)))
    def copy_root(self,ident):
        if self.settings.archive(ident).get('storage')=='reference':raise ValueError('Архивът без преместване няма папка за копиране.')
        return self.root(ident)
    def is_reference(self,archive_id):
        """Whether files of this archive stay where they are and its tree is virtual."""
        return any(a.get('id')==archive_id and a.get('storage')=='reference' for a in self.settings.value['archives'])
    def free_relative(self,table,archive,relative,taken=()):
        """A virtual path no record of the archive uses, trashed ones included,
        so a new import never takes over the row of a file waiting in the trash.
        ``taken`` holds paths of records not written yet."""
        candidate=Path(relative);number=0
        with self.store.db() as db:
            while candidate.as_posix() in taken or db.execute(f'SELECT 1 FROM {table} WHERE archive=? AND relative=?',(archive,candidate.as_posix())).fetchone():
                number+=1;candidate=Path(relative).with_name(f'{Path(relative).stem} ({number}){Path(relative).suffix}')
        return candidate.as_posix()
    def root(self,ident):
        a=self.settings.archive(ident)
        if not a.get('path'):raise ValueError('Архивът няма папка.')
        root=Path(a['path'])
        if not root.is_dir():
            # First try the same path on changed drive letters, using identity.
            identity=a.get('identity')
            if identity:
                suffix=root.parts[1:]
                for letter in 'DEFGHIJKLMNOPQRSTUVWXYZ':
                    candidate=Path(letter+':\\').joinpath(*suffix)
                    if read_json(archive_marker(candidate,'archive'),{}).get('id')==identity:
                        a['path']=str(candidate);self.settings.save();root=candidate;break
        if not root.is_dir():raise FileNotFoundError('Архивът не е достъпен. Посочи новото му местоположение от Настройки.')
        return root.resolve()
    def resolve(self,archive,relative):
        if self.shared_sources and self.shared_sources.get(archive):
            return self.shared_sources.materialize(archive,relative)
        if self.is_reference(archive):
            relative=str(relative).replace('\\','/').strip('/')
            with self.store.db() as db:
                rows=[r for table in ('files','assets') for r in db.execute(f'SELECT meta,deleted FROM {table} WHERE archive=? AND relative=?',(archive,relative))]
            # An active record wins; a deleted one is only a fallback.
            for row in sorted(rows,key=lambda r:r['deleted']):
                location=json.loads(row['meta']).get('location')
                if location:return Path(location)
            raise FileNotFoundError('Файлът не е в архива.')
        return within(self.root(archive),relative)
    def record(self,ident):
        if self.shared_sources and ident.startswith('shared-'):
            return self.shared_sources.record(ident)
        rows=read_rows(self.store.path,'SELECT f.id,f.archive,f.relative,f.size,f.mtime,f.added,f.fingerprint,f.meta,f.deleted,d.decision FROM files f LEFT JOIN decisions d ON d.file=f.id WHERE f.id=? AND f.deleted=0',(ident,))
        row=rows[0] if rows else None
        if not row or (self.shared_sources and self.shared_sources.get(row['archive'])):
            raise FileNotFoundError('Кадърът вече не е в активния архив.')
        row=dict(row);row['meta']=json.loads(row['meta']);return row
    def path(self,ident):
        row=self.record(ident)
        try:
            path=self.resolve(row['archive'],row['relative'])
            if path.exists():return path
        except FileNotFoundError:pass
        return self.heal_path(row)
    HEAL_SECONDS=2.0;HEAL_HASHES=20;HEAL_MISS_SECONDS=300;HEAL_MISS_LIMIT=1000;HEAL_COOLDOWN_SECONDS=60
    REFERENCE_HEAL_SECONDS=30;REFERENCE_HEAL_HASHES=200  # per scan of a reference archive
    def heal_path(self,row):
        """Look for a record's missing file on access, within a small budget.
        Never overwrites or deletes a file and never removes a record; that is left to scan().
        A record without a fingerprint cannot be recognised, so nothing is walked for it,
        and after a failed search the archive rests for a while, so a batch of missing
        files costs one walk at most."""
        archive=row['archive'];ident=row['id']
        if not row.get('fingerprint'):raise FileNotFoundError('Файлът липсва в архива.')
        missed=self.heal_misses.get(ident);now=time.monotonic()
        if missed is not None and now-missed<self.HEAL_MISS_SECONDS:raise FileNotFoundError('Файлът липсва в архива.')
        rested=self.heal_cooldowns.get(archive)
        if rested is not None and now-rested<self.HEAL_COOLDOWN_SECONDS:raise FileNotFoundError('Файлът липсва в архива.')
        budget=locate.Budget(self.HEAL_SECONDS,self.HEAL_HASHES)
        location=row.get('meta',{}).get('location') if isinstance(row.get('meta'),dict) else None
        if not locate.available(self,archive,cheap=True,location=location):
            raise FileNotFoundError('Файлът липсва.' if locate.unmarked(self,archive) else 'Архивът не е достъпен.')
        lock=self.scan_locks.setdefault(archive,threading.Lock())
        if not lock.acquire(blocking=False):raise FileNotFoundError('Файлът липсва, а архивът се проверява в момента. Опитай отново след малко.')
        remaining=max(0.0,budget.deadline-time.monotonic())
        cancel=threading.Event();timer=threading.Timer(remaining,cancel.set);timer.daemon=True;timer.start()
        try:
            with self.store.db() as db:full=db.execute('SELECT id,relative,size,fingerprint,meta FROM files WHERE id=? AND deleted=0',(ident,)).fetchone()
            if not full:raise FileNotFoundError('Кадърът вече не е в активния архив.')
            found_new=None
            try:
                if cancel.is_set():raise InterruptedError()
                if not self.is_reference(archive):
                    root=self.root(archive);images={};errors=[]
                    listing(root,images,{},errors,cancel,self.settings.value['workers'])
                    with self.store.db() as db:owned={r[0] for r in db.execute('SELECT relative FROM files WHERE archive=? AND deleted=0',(archive,))}
                    found_new={rel:value for rel,value in images.items() if rel not in owned}
                outcome=locate.heal(self,archive,[dict(full)],found_new,cancel,remove=False,budget=budget)
            except InterruptedError:outcome=dict(restored=0,updated=0,paths={})  # out of time
        finally:timer.cancel();lock.release()
        if not outcome['paths']:
            self.heal_cooldowns[archive]=time.monotonic()
            self.heal_misses.pop(ident,None)
            while len(self.heal_misses)>=self.HEAL_MISS_LIMIT:self.heal_misses.pop(next(iter(self.heal_misses)),None)  # drop the oldest
            self.heal_misses[ident]=time.monotonic()
        if outcome['restored'] or outcome['updated']:
            with self.browse.lock:
                if archive in self.browse.cache:self.browse.cache[archive]['validated']=0
            self.events.emit('archive.changed')
        for path in outcome['paths'].values():return Path(path)
        raise FileNotFoundError('Файлът липсва в архива.')
    def set_tag(self,ids,tag,progress=None,cancel=None):
        """Beta 1.3 UI: write the data tag next to each file and mirror it in the catalog.
        Holds each archive's scan lock so a running scan cannot overwrite the result,
        and always stores what was already written on disk, even if a later file fails."""
        from Backend.Archive import tags as tag_model
        ids=list(dict.fromkeys(str(i) for i in ids))
        def select(fields):
            found=[]
            with self.store.db() as db:
                for start in range(0,len(ids),500):
                    part=ids[start:start+500]
                    found.extend(dict(r) for r in db.execute('SELECT '+fields+' FROM files WHERE deleted=0 AND id IN ('+','.join('?'*len(part))+')',part))
            return found
        archives=sorted({r['archive'] for r in select('id,archive')})
        infos={archive:self.settings.archive(archive) for archive in archives}
        if any(info.get('sharedSource') for info in infos.values()):raise ValueError('Споделеният архив е само за четене.')
        updates=[];touched=set();held=[]
        with self.operation_lock:
            self.require_unlocked(ids)
            try:
                for archive in archives:
                    lock=self.scan_locks.setdefault(archive,threading.Lock())
                    if not lock.acquire(timeout=2):raise ValueError('Архивът се обновява. Опитай отново след малко.')
                    held.append(lock)
                rows=select('id,archive,relative,meta')
                if len(rows)!=len(ids):raise FileNotFoundError('Кадърът вече не е в активния архив.')
                for index,row in enumerate(rows,1):
                    if cancel is not None and cancel.is_set():raise InterruptedError('Етикетът е спрян.')
                    archive=row['archive'];info=infos[archive];meta=json.loads(row['meta'])
                    value=tag_model.normalize(tag,stack=meta.get('kind')=='stack' or info.get('type',archive)=='stacks')
                    if info.get('storage')=='reference':
                        # Nothing is written into the user's folders; the tag lives in the database.
                        context=dict(meta.get('importContext') or {});context.pop('tag',None);meta.pop('tag',None)
                        if value is not None:context['tag']=meta['tag']=value
                        if context:meta['importContext']=context
                        else:meta.pop('importContext',None)
                        updates.append((json.dumps(meta,ensure_ascii=False),row['id']));touched.add(archive)
                        continue
                    side=companion_path(self.resolve(archive,row['relative']))
                    try:extra=read_json(side,{}) if side.exists() else {}
                    except ValueError as error:raise ValueError(f'Повреден придружаващ файл: {side.name}') from error
                    if not isinstance(extra,dict):raise ValueError(f'Повреден придружаващ файл: {side.name}')
                    if value is None:extra.pop('tag',None)
                    else:extra['tag']=value
                    if extra:atomic_json(side,extra)
                    else:side.unlink(missing_ok=True)
                    meta.pop('tag',None)
                    if value is not None:meta['tag']=value
                    meta['companionMtime']=side.stat().st_mtime_ns if side.exists() else 0
                    updates.append((json.dumps(meta,ensure_ascii=False),row['id']));touched.add(archive)
                    if progress and index%50==0:progress(index,len(rows),'Записване на етикета')
            finally:
                if updates:
                    with self.store.db() as db:db.executemany('UPDATE files SET meta=? WHERE id=?',updates)
                for lock in held:lock.release()
                for archive in touched:self.browse.cache.pop(archive,None)
                if touched:self.events.emit('archive.changed')
        return dict(updated=len(updates))
    def tag_ids(self,archive,prefixes):
        ids=[]
        for prefix in prefixes:ids.extend(r['id'] for r in self.query(dict(archive=archive,relative=str(prefix))))
        ids=list(dict.fromkeys(ids))
        if not ids:raise ValueError('Няма файлове в избраното.')
        return ids
    def tag_paths(self,archive,prefixes,tag):return self.set_tag(self.tag_ids(archive,prefixes),tag)
    def put(self,archive,path,meta,added=None,fingerprint=None,*,relative=None):
        return self.put_many(archive,[(path,meta,added,fingerprint,relative)])[0]
    def write_requests(self,archive,items,adjust=None):
        """Write requests for Archive.dll from (path, meta, added, fingerprint, relative).
        A given relative path is trusted (scan listing, reference record); otherwise it is
        the resolved path under the archive folder. Reference records keep their location."""
        reference=self.is_reference(archive);root=None;batch=[]
        for path,meta,added,fingerprint,relative in items:
            meta=dict(meta)
            if adjust:adjust(meta)
            if relative is None:root=root or self.root(archive);relative=Path(path).resolve().relative_to(root)
            if reference:meta.setdefault('location',str(Path(path).resolve()))
            batch.append(dict(relative=Path(relative).as_posix(),meta=meta,added=added or time.time(),fingerprint=fingerprint,
                              reference=reference,id=uuid.uuid4().hex))
        return batch
    def put_many(self,archive,items):
        """Record frames in one transaction in Archive.dll, which keeps the previous id,
        date added and provenance of an unchanged file."""
        def adjust(meta):
            if meta.get('kind')=='frame':
                meta.update(kind='stack',framesKnown=bool(meta.get('frameCountRecorded')))
                if not meta['framesKnown'] and not any(finite(meta.get('headers',{}).get(k)) is not None for k in ('TOTEXP','TOTALEXP','EXPTOT','TEXPTIME')):meta['totalExposure']=None
        stacks=self.settings.archive(archive).get('type',archive)=='stacks'
        return put_files(self.store.path,archive,self.write_requests(archive,items,adjust if stacks else None))
    def put_asset(self,archive,path,meta,added=None,fingerprint=None,*,relative=None):
        """Record a non-image material (video, table, document...) of an archive."""
        return self.put_assets(archive,[(path,meta,added,fingerprint,relative)])[0]
    def put_assets(self,archive,items):
        """Record materials in one transaction in Archive.dll; a known file keeps its id and date added."""
        return put_files(self.store.path,archive,self.write_requests(archive,items),'putAssets')
    def asset_hints(self,archive,relative):
        """Object, night and telescope of the nearest image folder above a material."""
        parts=Path(relative).parts[:-1]
        with self.store.db() as db:
            for depth in range(len(parts),0,-1):
                prefix='/'.join(parts[:depth])+'/'
                # Everything under "a/b/" sorts in ["a/b/", "a/b0"), so the (archive, relative) index is used.
                row=db.execute('SELECT c_object,c_night,c_telescope FROM files WHERE archive=? AND relative>=? AND relative<? AND deleted=0 LIMIT 1',(archive,prefix,prefix[:-1]+'0')).fetchone()
                if row:return dict(object=row[0],night=row[1],telescope=row[2])
        return {}
    def inspect_assets(self,archive,changed,cancel,born=None):
        """Read changed materials {path: relative} in parallel and write them in batches.
        The hints (object, night, telescope) are looked up once per folder."""
        errors=[];hints={};pending=[];born=born or {}
        for rel in changed.values():
            folder=Path(rel).parent.as_posix()
            if folder not in hints:hints[folder]=self.asset_hints(archive,rel)
        def read(path):
            try:return dict(meta=asset_model.inspect(path,hints[Path(changed[path]).parent.as_posix()]))
            except (OSError,ValueError) as error:return dict(error=str(error))
        def flush():
            batch=pending[:];pending.clear()
            try:
                if batch:self.put_assets(archive,batch)
            except (OSError,ValueError):
                for item in batch:  # find the failing file; the others are still written
                    try:self.put_assets(archive,[item])
                    except (OSError,ValueError) as error:errors.append(dict(path=str(item[0]),problem=str(error)))
        try:
            for path,result in parallel(read,list(changed),self.settings.value['workers'],cancel):
                if 'error' in result:errors.append(dict(path=path,problem=result['error']));continue
                rel=changed[path]
                try:added=born.get(rel) or getattr(Path(path).stat(),'st_birthtime',time.time())
                except OSError as error:errors.append(dict(path=path,problem=str(error)));continue
                pending.append((Path(path),result['meta'],added,None,rel))
                if len(pending)>=1000:flush()
        finally:flush()
        return errors
    def index_assets(self,archive,found,complete,cancel=None,born=None):
        """Incremental listing of materials; unchanged files are only compared by size and time."""
        with self.store.db() as db:
            known={r['relative']:r for r in db.execute('SELECT relative,size,mtime,deleted FROM assets WHERE archive=?',(archive,))}
        changed={str(path):rel for rel,(path,size,mtime) in found.items()
                 if not ((row:=known.get(rel)) and not row['deleted'] and (row['size'],row['mtime'])==(size,mtime))}
        errors=self.inspect_assets(archive,changed,cancel or threading.Event(),born)
        if complete:
            with self.store.db() as db:db.executemany('UPDATE assets SET deleted=1 WHERE archive=? AND relative=?',[(archive,rel) for rel,row in known.items() if rel not in found and not row['deleted']])
        return errors
    def scan(self,archive,cancel,progress,verify=False,wait=False,check_source=None):
        lock=self.scan_locks.setdefault(archive,threading.Lock())
        if not lock.acquire(blocking=False):
            if not wait:raise ValueError('Този архив вече се обновява.')
            progress(0,1,'Изчакване на текущата проверка на архива')
            while not lock.acquire(timeout=.2):
                if cancel.is_set():raise InterruptedError('Проверката е отменена.')
        try:
            with self.store.db() as db:
                if db.execute('SELECT 1 FROM archive_edit_recovery WHERE source=? OR target=?',(archive,archive)).fetchone():
                    raise ValueError('Първо възстанови прекъснатата операция от менюто на архива.')
            if check_source:
                check_source()
            previous=self.index_status(archive)
        except BaseException:lock.release();raise
        state=dict(state='running',complete=False,metadataVersion=METADATA_VERSION,totalFiles=0,scannedFiles=0,errors=[],verify=bool(verify));last_notice=0;started=time.monotonic()
        def publish(force=False):
            nonlocal last_notice
            if force or time.monotonic()-last_notice>=1:
                self.save_index_status(archive,state);self.events.emit('archive.summary.changed',archiveId=archive);last_notice=time.monotonic()
        try:
            if self.is_reference(archive):
                if not locate.available(self,archive):return self.scan_unavailable(archive,state,publish,previous)
                return self.scan_reference(archive,cancel,progress,verify,state,publish,started)
            # A disconnected drive, an empty mount point or another disk at the same
            # path is not evidence that the files were deleted.
            try:root=self.root(archive)
            except FileNotFoundError:return self.scan_unavailable(archive,state,publish,previous)
            found={};materials={};born={};errors=[];walk_errors=[];state['root']=str(root);publish(True)
            progress(0,1,'Откриване на кадрите в архива')
            listing(root,found,materials,walk_errors,cancel,self.settings.value['workers'],born)
            errors.extend(walk_errors)
            fields=' AND '.join("json_type(meta,'$."+key+"') IS NOT NULL" for key in METADATA_FIELDS)
            known_sql="SELECT relative,size,mtime,deleted,COALESCE(json_extract(meta,'$.companionMtime'),0) AS companion,CASE WHEN json_valid(meta) THEN (json_extract(meta,'$.metadataVersion')=? AND "+fields+" AND json_type(meta,'$.indexProblem') IS NULL) ELSE 0 END AS complete FROM files WHERE archive=?"
            with self.store.db() as db:known={r['relative']:r for r in db.execute(known_sql,(METADATA_VERSION,archive))}
            active=sum(1 for row in known.values() if not row['deleted'])
            # Is this folder the archive? A matching marker proves it; otherwise at least one
            # known record must be at its recorded path, and then the identity is (re)written.
            folder=locate.folder_state(self,archive,root,found)
            if folder=='unavailable':return self.scan_unavailable(archive,state,publish,previous)
            if folder=='unproven':state['unproven']=True  # indexed, but nothing is removed and no marker is written
            if folder=='adopt':
                try:locate.adopt(self,archive,root)
                except OSError as error:errors.append(dict(path=str(root),problem='Белегът на архива не беше записан: '+str(error)))
            healed=dict(restored=0,updated=0,removed=0);absent=[];review=None
            lost={rel for rel,row in known.items() if rel not in found and not row['deleted']}
            if lost and not walk_errors:
                progress(0,1,'Търсене на преместените файлове')
                with self.store.db() as db:rows=[dict(r) for r in db.execute('SELECT id,relative,size,fingerprint FROM files WHERE archive=? AND deleted=0',(archive,)) if r['relative'] in lost]
                fresh={rel:value for rel,value in found.items() if rel not in known or known[rel]['deleted']}
                outcome=locate.heal(self,archive,rows,fresh,cancel,remove=False)
                healed=dict(restored=outcome['restored'],updated=outcome['updated'],removed=0);absent=outcome['absent'];errors.extend(outcome['errors'])
                for rel in outcome['consumed']:found.pop(rel,None)
                for rel,path in outcome['paths'].items():
                    try:stat=Path(path).stat()
                    except OSError as error:errors.append(dict(path=str(path),problem=str(error)));continue
                    found[rel]=(Path(path),stat.st_size,stat.st_mtime_ns)
                with self.store.db() as db:known={r['relative']:r for r in db.execute(known_sql,(METADATA_VERSION,archive))}
                # Many records, or every record, gone at once: keep them and let the owner look.
                if locate.mass_loss(len(absent),active) or (absent and len(absent)>=active):review=dict(lostCount=len(absent),activeCount=active);absent=[]
                if folder=='unproven':absent=[]  # the folder is not proven to be the archive
            # Every change of a frame or stack goes through the database, so a refresh only
            # looks for new names. Other images (shown with their size and date) are also
            # compared by size and date. "verify" still reads every header again.
            def stale(rel,p,size,mtime):
                row=known.get(rel)
                if verify or row is None or row['deleted'] or not row['complete']:return True
                # A FITS whose size changed was edited outside the program (ASTAP or Siril
                # add header blocks): read it again. Its date alone is not compared.
                if p.suffix.lower() in FITS:return size!=row['size']
                return (size,mtime)!=(row['size'],row['mtime'])
            changed={str(p):rel for rel,(p,size,mtime) in found.items() if stale(rel,p,size,mtime)}
            state.update(totalFiles=len(found),scannedFiles=len(found)-len(changed));publish(True)
            count=0;writer=FrameWriter(self,archive,errors)
            try:
                for path,result in parallel(inspect_file,list(changed),self.settings.value['workers'],cancel):
                    count+=1;rel=changed[path]  # from the listing: already relative to the archive folder
                    try:
                        if 'error' in result:raise ValueError(result['error'])
                        writer.add((Path(path),result['meta'],born.get(rel) or getattr(Path(path).stat(),'st_birthtime',time.time()),None,rel))
                    except (OSError,ValueError) as error:writer.problem(rel,path,error)
                    state.update(scannedFiles=len(found)-len(changed)+count,errors=errors[:50]);publish()
                    if count%20==0 or count==len(changed):progress(count,len(changed),'Проверка и допълване на метаданните' if verify else 'Обновяване на записаните метаданни')
            finally:writer.flush()  # files already read are kept when the scan is cancelled
            if cancel.is_set():raise InterruptedError()
            if materials or not walk_errors:
                progress(0,1,'Обновяване на материалите в базата')
                errors.extend(self.index_assets(archive,materials,not walk_errors,cancel,born))
            with self.store.db() as db:
                # Only records whose file was proven absent are soft deleted; an inaccessible
                # subtree, a read error or a mass loss is not evidence of deletion.
                if absent and not walk_errors:
                    db.executemany('UPDATE files SET deleted=1 WHERE id=? AND deleted=0',[(i,) for i in absent]);healed['removed']=len(absent)
                missing=db.execute("SELECT relative,json_extract(meta,'$.missingFields') FROM files WHERE archive=? AND deleted=0 AND json_array_length(meta,'$.missingFields')>0",(archive,)).fetchall()
            state.update(state='completed',complete=not errors,totalFiles=len(found),scannedFiles=len(found),errorCount=len(errors),missingMetadataFiles=len(missing),missingExamples=[dict(path=r[0],fields=json.loads(r[1])) for r in missing[:50]],savedUtc=dt.datetime.now(dt.timezone.utc).isoformat(),errors=errors[:50])
            if review:state.update(state='needsReview',problem='Липсват много файлове наведнъж. Нищо не е премахнато; провери диска или папката на архива.',**review)
            publish(True)
            self.store.history('scan',archive=archive,changed=len(changed),files=len(found),errors=errors,seconds=round(time.monotonic()-started,2))
            return dict(files=len(found),read=len(changed),cached=len(found)-len(changed),errors=errors,missingMetadataFiles=len(missing),missingExamples=state['missingExamples'],cacheFile=str(self.store.path),healed=healed,needsReview=bool(review))
        except BaseException as error:
            state.update(state='cancelled' if isinstance(error,InterruptedError) else 'failed',complete=False,problem=str(error));publish(True);raise
        finally:
            lock.release();self.heal_misses.clear();self.heal_cooldowns.pop(archive,None)
            with self.browse.lock:
                if archive in self.browse.cache:self.browse.cache[archive]['validated']=0
            self.events.emit('archive.changed');self.events.emit('archive.summary.changed',archiveId=archive)
    def scan_unavailable(self,archive,state,publish,previous):
        """The archive folder or drive cannot be reached: nothing is marked or deleted.
        The counts of the last check stay as they were."""
        for key in ('totalFiles','scannedFiles','errorCount','missingMetadataFiles','missingExamples','savedUtc'):
            if key in previous:state[key]=previous[key]
        state.update(state='unavailable',complete=False,problem='Архивът не е достъпен.',checkedUtc=dt.datetime.now(dt.timezone.utc).isoformat());publish(True)
        return dict(files=0,read=0,cached=0,errors=[],unavailable=True,missingMetadataFiles=0,missingExamples=[],cacheFile=str(self.store.path),healed=dict(restored=0,updated=0,removed=0))
    def scan_reference(self,archive,cancel,progress,verify,state,publish,started):
        """Check every record at its own location; folders are never walked.

        A file that cannot be reached is looked for near its old place (see locate)."""
        state['root']=None;publish(True);errors=[]
        fields=' AND '.join("json_type(meta,'$."+key+"') IS NOT NULL" for key in METADATA_FIELDS)
        def records():
            with self.store.db() as db:
                return [dict(r) for r in db.execute("SELECT id,relative,size,mtime,fingerprint,meta,CASE WHEN json_valid(meta) THEN (json_extract(meta,'$.metadataVersion')=? AND "+fields+" AND json_type(meta,'$.indexProblem') IS NULL) ELSE 0 END AS complete FROM files WHERE archive=? AND deleted=0",(METADATA_VERSION,archive))]
        rows=records()
        with self.store.db() as db:
            materials=[dict(r) for r in db.execute('SELECT relative,size,mtime,meta FROM assets WHERE archive=? AND deleted=0',(archive,))]
        missing_ids=set()
        def located(row):
            """(path, stat), or None. Only a file proven absent is a candidate for healing;
            any other error (no permission, timeout) is a scan error."""
            try:location=json.loads(row['meta']).get('location')
            except ValueError:return None
            if not location:return None
            try:stat=Path(location).stat();return Path(location),stat
            except (FileNotFoundError,NotADirectoryError):missing_ids.add(row.get('id'))
            except OSError as error:errors.append(dict(path=location,problem=str(error)))
            return None
        places={}
        for row in rows:
            if cancel.is_set():raise InterruptedError()
            places[row['id']]=located(row)
        healed=dict(restored=0,updated=0,removed=0);review=None
        lost=[row for row in rows if row['id'] in missing_ids]
        if lost:
            progress(0,1,'Търсене на преместените файлове')
            budget=locate.Budget(self.REFERENCE_HEAL_SECONDS,self.REFERENCE_HEAL_HASHES)
            outcome=locate.heal(self,archive,lost,None,cancel,remove=False,budget=budget);errors.extend(outcome['errors'])
            if outcome['exhausted']:state['healLimited']=True  # the rest are left as they are for the next check
            healed['updated']=outcome['updated'];absent=outcome['absent']
            if locate.mass_loss(len(absent),len(rows)):review=dict(lostCount=len(absent),activeCount=len(rows))
            elif absent:
                with self.store.db() as db:db.executemany('UPDATE files SET deleted=1 WHERE id=? AND deleted=0',[(i,) for i in absent])
                healed['removed']=len(absent)
            if outcome['updated'] or healed['removed']:
                rows=records()
                for row in rows:
                    if row['id'] in missing_ids:missing_ids.discard(row['id']);places[row['id']]=located(row)
        changed=[]
        for row in rows:
            found=places[row['id']]
            if found and (verify or not row['complete'] or (found[1].st_size,found[1].st_mtime_ns)!=(row['size'],row['mtime'])):changed.append((row['relative'],found[0]))
        state.update(totalFiles=len(rows),scannedFiles=len(rows)-len(changed));publish(True)
        progress(0,1,'Проверка на файловете на местата им')
        count=0;paths={str(p):rel for rel,p in changed}
        writer=FrameWriter(self,archive,errors)
        try:
            for path,result in parallel(inspect_file,list(paths),self.settings.value['workers'],cancel):
                count+=1;rel=paths[path]
                try:
                    if 'error' in result:raise ValueError(result['error'])
                    writer.add((Path(path),dict(result['meta'],location=str(Path(path).resolve())),getattr(Path(path).stat(),'st_birthtime',time.time()),None,rel))
                except (OSError,ValueError) as error:writer.problem(rel,path,error)
                state.update(scannedFiles=len(rows)-len(changed)+count,errors=errors[:50]);publish()
                if count%20==0 or count==len(changed):progress(count,len(changed),'Обновяване на записаните метаданни')
        finally:writer.flush()  # files already read are kept when the check is cancelled
        if cancel.is_set():raise InterruptedError()
        moved={}
        for row in materials:
            found=located(row)
            if found and (found[1].st_size,found[1].st_mtime_ns)!=(row['size'],row['mtime']):moved[str(found[0])]=row['relative']
        errors.extend(self.inspect_assets(archive,moved,cancel))
        with self.store.db() as db:
            missing=db.execute("SELECT relative,json_extract(meta,'$.missingFields') FROM files WHERE archive=? AND deleted=0 AND json_array_length(meta,'$.missingFields')>0",(archive,)).fetchall()
        state.update(state='completed',complete=not errors,totalFiles=len(rows),scannedFiles=len(rows),errorCount=len(errors),missingMetadataFiles=len(missing),missingExamples=[dict(path=r[0],fields=json.loads(r[1])) for r in missing[:50]],savedUtc=dt.datetime.now(dt.timezone.utc).isoformat(),errors=errors[:50])
        if review:state.update(state='needsReview',problem='Липсват много файлове наведнъж. Нищо не е премахнато; провери диска или папките.',**review)
        publish(True)
        self.store.history('scan',archive=archive,changed=len(changed),files=len(rows),errors=errors,seconds=round(time.monotonic()-started,2))
        return dict(files=len(rows),read=len(changed),cached=len(rows)-len(changed),errors=errors,missingMetadataFiles=len(missing),missingExamples=state['missingExamples'],cacheFile=str(self.store.path),healed=healed,needsReview=bool(review))
    def query(self,filters=None,slim=False):
        filters=filters or {};where=['f.deleted=0'];args=[]
        shared=[row['id'] for row in self.settings.value['archives'] if row.get('sharedSource')]
        if shared:
            where.append('f.archive NOT IN ('+','.join('?' for _ in shared)+')');args.extend(shared)
        for key in ['archive','telescope','object','night','kind']:
            value=filters.get(key)
            if value not in (None,''):
                where.append('f.archive=?' if key=='archive' else f'f.c_{key}=?');args.append(value)
        if filters.get('since'):where.append('f.added>=?');args.append(float(filters['since']))
        wanted=filters.get('tag') or ''
        if wanted:
            from Backend.Archive import tags as tag_model
            if wanted not in tag_model.FILTERS:raise ValueError('Невалиден филтър за етикет.')
            if wanted=='none':where.append('f.c_tag_kind IS NULL')
            elif wanted in tag_model.KINDS:where.append('f.c_tag_kind=?');args.append(wanted)
            else:where.append("f.c_tag_kind='photometry' AND f.c_tag_type=?");args.append(wanted)
        if filters.get('relative'):
            prefix=filters['relative'].replace('\\','/').rstrip('/')
            where.append('(f.relative=? OR (f.relative>=? AND f.relative<?))')
            args.extend([prefix,prefix+'/',prefix+'0'])
        if filters.get('ids') is not None:  # Beta 1.3 UI: the Tools panel passes a project's chosen files
            ids=filters['ids']
            if not isinstance(ids,list) or len(ids)>20000:raise ValueError('Невалиден списък с файлове.')
            where.append('f.id IN (SELECT value FROM json_each(?))');args.append(json.dumps([str(i) for i in ids]))
        fields="f.id,f.archive,f.relative,f.size,f.mtime,f.added,f.fingerprint,json_remove(f.meta,'$.headers','$.sourceFiles') AS meta,f.deleted" if slim else 'f.id,f.archive,f.relative,f.size,f.mtime,f.added,f.fingerprint,f.meta,f.deleted'
        rows=read_rows(self.store.path,'SELECT '+fields+',d.decision FROM files f LEFT JOIN decisions d ON d.file=f.id WHERE '+' AND '.join(where)+' ORDER BY f.relative',args)
        result=[]
        from Backend.Archive import tags as tag_model
        wanted=filters.get('tag') or ''
        for row in rows:
            row['meta']=json.loads(row['meta'])
            result.append(row)
        if self.shared_sources and filters.get('ids') is None:
            for archive in shared:
                if not filters.get('archive') or filters['archive']==archive:
                    result.extend(r for r in self.shared_sources.records(archive,filters) if tag_model.matches(r.get('meta',{}).get('tag'),wanted))
        return result
    @staticmethod
    def totals(rows):
        values=[r['meta'] for r in rows]
        return dict(files=len(rows),frames=sum(max(1,int(finite(m.get('frames'),1))) for m in values),
            exposure=sum(max(0,finite(m.get('totalExposure'),0)) for m in values),bytes=sum(r['size'] for r in rows),
            exposureUnknown=sum(finite(m.get('totalExposure')) is None or finite(m.get('totalExposure'),0)<0 for m in values),
            framesUnknown=sum(m.get('framesKnown') is False or finite(m.get('frames')) is None for m in values),
            metadataIncomplete=sum(bool(m.get('missingFields')) or bool(m.get('indexProblem')) for m in values))
    def details(self,rows,kind='folder',index=None):
        t=self.totals(rows);observed=sorted(r['meta']['observed'] for r in rows if r['meta'].get('observed'))
        nights=sorted({n for r in rows for n in (r['meta'].get('sourceNights') or [r['meta'].get('night','')]) if n})
        return dict(kind=kind,frames=t['frames'] if kind!='frame' else None,
            exposure=rows[0]['meta'].get('exposure') if len(rows)==1 else None,totalExposure=t['exposure'] if not rows or t['exposureUnknown']<len(rows) else None,
            dateKind='observation' if kind in ('frame','stack','night','day') else 'modified',
            firstObservation=nights[0]+'T00:00:00' if nights else observed[0] if observed else None,lastObservation=nights[-1]+'T00:00:00' if nights else observed[-1] if observed else None,
            minimumExposure=bool(t['exposureUnknown']),minimumFrames=bool(t['framesUnknown']),unknownExposure=t['exposureUnknown'],building=bool(index and index.get('building')),stale=bool(index and index.get('stale')),metadataIncomplete=t['metadataIncomplete'])
    def duplicate(self,archive,source,fingerprint,db=None):
        """Size -> cached 64 KiB prefix -> full hash; an exact match is mandatory.
        ``db`` is an open connection to reuse for the reads."""
        def valid(row):
            try:
                path=self.resolve(archive,row['relative']);stat=path.stat()
                if (stat.st_size,stat.st_mtime_ns)!=(row['size'],row['mtime']):self.put(archive,path,metadata(path),relative=row['relative'] if self.is_reference(archive) else None);return None
                return path
            except (OSError,ValueError):return None
        with contextlib.nullcontext(db) if db else self.store.db() as db:
            known=db.execute('SELECT * FROM files WHERE archive=? AND deleted=0 AND fingerprint=?',(archive,fingerprint)).fetchall()
            if any(valid(row) for row in known):return True
            candidates=db.execute('''SELECT f.id,f.relative,f.size,f.mtime,p.size AS ps,p.mtime AS pm,p.value AS prefix FROM files f LEFT JOIN prefixes p ON p.file=f.id
                WHERE f.archive=? AND f.deleted=0 AND f.size=? AND f.fingerprint IS NULL''',(archive,source.stat().st_size)).fetchall()
        if not candidates:return False
        def first(path):
            with path.open('rb') as stream:return hashlib.sha256(stream.read(65536)).hexdigest()
        expected=first(source);prefixes=[];hashes=[];duplicate=False
        for row in candidates:
            path=valid(row)
            if path is None:continue
            short=row['prefix'] if (row['ps'],row['pm'])==(row['size'],row['mtime']) else first(path)
            if (row['ps'],row['pm'],row['prefix'])!=(row['size'],row['mtime'],short):prefixes.append((row['id'],row['size'],row['mtime'],short))
            if short!=expected:continue
            full=digest(path);hashes.append((full,row['id']))
            if full==fingerprint:duplicate=True;break
        with self.store.db() as db:
            db.executemany('INSERT OR REPLACE INTO prefixes VALUES(?,?,?,?)',prefixes)
            db.executemany('UPDATE files SET fingerprint=? WHERE id=?',hashes)
        return duplicate
    @staticmethod
    def accepts_file(archive,path):
        """Shared and plugin archives keep their own rules; the others take only their chosen formats."""
        ident=str(archive.get('id') or '')
        if archive.get('sharedSource') or archive.get('ownerPlugin') or ident.startswith(('shared-','plugin-')):return True
        return formats.accepts(archive,path)
    def check_format(self,archive,path):
        if self.shared_sources and self.shared_sources.get(archive):return
        row=next((r for r in self.settings.value['archives'] if r.get('id')==archive),None) or {'id':archive}
        if not self.accepts_file(row,path):raise ValueError('Архивът не приема този формат.')
    def import_mode(self,archive,mode):
        """'move' only when asked explicitly and only for archives that keep their own copies.
        Without mode an import is always a copy: importDefault is only the UI's preselected choice."""
        row=next((r for r in self.settings.value['archives'] if r.get('id')==archive),None) or {}
        if row.get('storage')=='reference' or row.get('sharedSource') or (self.shared_sources and self.shared_sources.get(archive)):return 'copy'
        return mode or 'copy'
    def remember_mode(self,archives,mode):
        """An explicitly chosen mode becomes the archive's default (not for reference or shared archives)."""
        if mode is None:return
        changed=False
        for row in self.settings.value['archives']:
            if row.get('id') not in archives or row.get('storage')=='reference' or row.get('sharedSource') or (self.shared_sources and self.shared_sources.get(row['id'])):continue
            if row.get('importDefault')!=mode:row['importDefault']=mode;changed=True
        if changed:self.settings.save()
    def move_originals(self,originals,errors,copies=None,progress=None):
        """Send verified, recorded originals (path -> hash of the archive copy) to the trash.
        ``copies`` maps each original to its archive copy, which is hashed again before
        the original is removed. The reference records are read again here, once, since the
        import may have changed them. Problems are per file; such originals stay in place."""
        if not originals:return 0
        try:
            outcome=self.source_cleanup.discard(list(originals),'Преместени при внасяне',expected=originals,copies=copies,progress=progress)
            errors.extend(outcome['errors']);return outcome['removed']
        except InterruptedError:
            raise
        except Exception as error:
            errors.append(dict(path=str(Path(next(iter(originals))).parent),problem='Оригиналите не бяха преместени в кошчето: '+str(error)));return 0
    def refuse_reference_source(self,source):
        """A reference archive never points into an archive folder or the program's data folder."""
        if self.source_cleanup.protected(Path(source).resolve()):raise ValueError('Файлът вече е в архив или в папката на програмата.')
    def import_files(self,paths,cancel,progress,forced_archive=None,context=None,tags=None,mode=None,placements=None,checkpoint=None):
        from Backend.Archive import tags as tag_model
        from Backend.Archive.structure import clean_manual
        placements={str(Path(k)):v for k,v in (placements or {}).items()}
        if mode not in (None,'copy','move'):raise ValueError('Непознат начин на внасяне: избери копиране или преместване.')
        originals={};copies={};reached=set();referenced=None
        imported=[];duplicates=[];errors=[];context=context or {};tags={str(Path(k)):v for k,v in (tags or {}).items()};touched=set();shared_touched=set();verified_sources={}
        sources={row['id']:row.get('sharedSource') for row in self.settings.value['archives']}
        batch=ImportBatch(self,self.put_many,imported,errors,touched,originals,copies,1 if checkpoint else 500)
        # One pass over incoming frames, plus a verification pass for move mode.
        # Jobs marks the task 100% only after the catalog and history are committed.
        total=len(paths)
        first_share=50 if mode=='move' else 99
        report = getattr(cancel, 'report_transfer', None)
        started = time.monotonic()
        copied = processed = 0
        if report:
            report(started=started, copied=0, processed=0, done=0, total=total)
        def move_progress(index,count):
            if report:
                report(started=started, copied=copied, verifying=verifying, done=index-1, total=count)
            progress(50+49*(index-1)//count,100,f'Проверка и преместване на оригиналите · {index}/{count}')
        # Headers and SHA-256 are read ahead in parallel; copies and records follow in the given order.
        with self.store.db() as lookup,contextlib.closing(in_order(read_frame,[Path(p) for p in paths],self.settings.value['workers'],cancel)) as ahead:
            try:
                for index,(source,ready) in enumerate(ahead,1):
                    if cancel.is_set():raise InterruptedError()
                    try:
                        if 'error' in ready:raise ValueError(ready['error'])
                        m=ready['meta'];fingerprint=ready['fingerprint']
                        archive=forced_archive or archive_for(self.settings.value['archives'],m['kind'])
                        reached.add(archive)
                        self.check_format(archive,source)
                        if self.shared_sources and (sources.get(archive) or self.shared_sources.get(archive)):
                            remote_ids,duplicate=self.shared_sources.import_file(archive,source,fingerprint,context,sources.get(archive))
                            imported.extend(remote_ids)
                            if remote_ids:
                                shared_touched.add(archive)
                                if not duplicate:copied += m.get('size', 0)
                            verified_sources[str(source)]=fingerprint
                            if duplicate:duplicates.append(str(source))
                            continue
                        reference=self.is_reference(archive);root=None if reference else self.copy_root(archive)
                        if reference:self.refuse_reference_source(source)
                        moving=self.import_mode(archive,mode)=='move'
                        if moving:
                            if referenced is None:referenced=self.source_cleanup.referenced()  # read once for the batch, not per file
                            self.source_cleanup.refuse(source,referenced)
                        with self.operation_lock:
                            if batch.seen(archive,fingerprint) or self.duplicate(archive,source,fingerprint,lookup):duplicates.append(str(source));continue
                            for key in ('object','telescope','night'):
                                if context.get(key):m[key]=context[key]
                            for key in ('sourceNights','sourceFiles','kind','provenanceOverride','sourceStackCount','telescopes','sourceStacks','combination','processing'):
                                if context.get(key) is not None:m[key]=context[key]
                            m.update(m.get('provenanceOverride',{}))
                            file_tag=tag_model.normalize(tags[str(source)],stack=m.get('kind')=='stack' or self.settings.archive(archive).get('type',archive)=='stacks') if tags.get(str(source)) else None
                            if file_tag:m['tag']=file_tag
                            # "Къде да отиде?": values chosen by hand for fields the file does not have.
                            chosen=clean_manual(placements[str(source)]) if str(source) in placements else None
                            if chosen:m.update(manual=chosen,manualSort=True)
                            if reference:
                                # The file stays where it is; only its virtual place in the tree is recorded.
                                rel=self.free_relative('files',archive,destination(self.settings,archive,m,source.name).as_posix(),batch.taken(archive))
                                stat=source.stat();m.update(size=stat.st_size,mtime=stat.st_mtime_ns,location=str(source.resolve()))
                                side=companion_path(source)
                                if side.exists():m['companionMtime']=side.stat().st_mtime_ns
                                kept={k:m[k] for k in ('object','telescope','night','sourceFiles','sourceNights','kind','provenanceOverride','sourceStackCount','telescopes','sourceStacks','combination','processing') if context.get(k) is not None and k in m}
                                if file_tag:kept['tag']=file_tag
                                if chosen:kept.update(manual=chosen,manualSort=True)
                                if kept:m['importContext']=kept
                                batch.add(archive,(source,m,None,fingerprint,rel),source)
                                continue
                            target=root/destination(self.settings,archive,m,source.name)
                            target.parent.mkdir(parents=True,exist_ok=True)
                            target=free_name(target)
                            target=within(root,target.relative_to(root).as_posix(),existing=False)
                            temporary=target.with_name('.astroarchive-'+uuid.uuid4().hex+'.partial')
                            owned=False
                            try:
                                if checkpoint:
                                    target=checkpoint(source,target,fingerprint)
                                else:
                                    shutil.copy2(source,temporary)
                                    if digest(temporary)!=fingerprint:raise OSError('Неуспешна проверка на копието.')
                                    # Link the verified same-volume copy atomically where supported.
                                    # Existing names are never replaced; other filesystems use an exclusive copy.
                                    try:os.link(temporary,target);owned=True
                                    except FileExistsError:raise
                                    except OSError:
                                        with target.open('xb') as output:
                                            owned=True
                                            with temporary.open('rb') as input_:shutil.copyfileobj(input_,output,4*1024*1024)
                                m.update(size=target.stat().st_size,mtime=target.stat().st_mtime_ns)
                                source_side=companion_path(source)
                                extra=read_json(source_side,{}) if source_side.exists() else {}
                                if source.suffix.lower() not in FITS:extra.setdefault('created',m.get('created'))
                                if context:extra.update({k:m[k] for k in ('object','telescope','night','sourceFiles','sourceNights','kind','provenanceOverride','sourceStackCount','telescopes','sourceStacks','combination','processing') if k in m})
                                if file_tag:extra['tag']=file_tag
                                if chosen:extra.update(manual=chosen,manualSort=True)
                                if extra:
                                    side=companion_path(target);atomic_json(side,extra);m['companionMtime']=side.stat().st_mtime_ns
                                batch.add(archive,(target,m,None,fingerprint,None),source,target,owned,moving)
                                copied += m['size']
                            except BaseException:
                                if owned:target.unlink(missing_ok=True);companion_path(target).unlink(missing_ok=True)
                                # Keep a complete temporary copy for disk-full recovery.
                                if temporary.exists() and temporary.stat().st_size==source.stat().st_size:
                                    recovery=self.store.folder/'Recovery';recovery.mkdir(exist_ok=True)
                                    saved=recovery/(uuid.uuid4().hex+'-'+source.name);shutil.copy2(temporary,saved)
                                    atomic_json(saved.with_suffix(saved.suffix+'.json'),dict(source=str(source),destination=str(target)))
                                raise
                            finally:temporary.unlink(missing_ok=True)
                    except Exception as error:errors.append(dict(path=str(source),problem=str(error)))
                    finally:
                        if report:
                            processed += ready.get('meta', {}).get('size', 0)
                            report(started=started, copied=copied, processed=processed, done=index, total=total)
                        phase=f'Внасяне с проверка за дубликати · {index}/{total}' if index<total else 'Записване в каталога'
                        progress(first_share*index//total,100,phase)
            finally:batch.flush()  # copies already made keep their records when the import is cancelled
        for archive in shared_touched:
            try:self.shared_sources.refresh(archive)
            except (OSError,ValueError):pass # The host already acknowledged the import.
        verifying = time.monotonic()
        if originals:
            if report:
                report(started=started, copied=copied, verifying=verifying, done=0, total=len(originals))
            progress(50,100,'Подготовка за преместване на оригиналите')
        moved=self.move_originals(originals,errors,copies,progress=move_progress)
        self.remember_mode(reached,mode)
        for archive in touched:self.browse.cache.pop(archive,None)
        self.events.emit('archive.changed');self.events.emit('archive.summary.changed')
        self.store.history('import',imported=imported,duplicates=duplicates,errors=errors,moved=moved)
        result=dict(imported=imported,duplicates=duplicates,errors=errors,moved=moved)
        if verified_sources:result['verifiedSourceHashes']=verified_sources
        return result
    def level_values(self,archive,level):
        """Names of the existing folders at one tree level (0 = top) of an archive, for "Къде да отиде?"."""
        if type(level) is not int or not 0<=level<8:raise ValueError('Невалидно ниво на архива.')
        names=set()
        with self.store.db() as db:
            for (relative,) in db.execute('SELECT relative FROM files WHERE archive=? AND deleted=0',(str(archive),)):
                parts=Path(relative).parts
                if len(parts)>level+1:names.add(parts[level])
        # Empty folders made with "Нова папка" are places too.
        if not self.is_reference(str(archive)):
            with contextlib.suppress(OSError,ValueError):
                folders=[self.root(str(archive))]
                for _ in range(level+1):
                    folders=[p for f in folders for p in f.iterdir() if p.is_dir() and not p.name.startswith('.') and not p.is_symlink()][:5000]
                names.update(p.name for p in folders)
        return sorted(names,key=str.casefold)[:500]
    def import_assets(self,items,cancel,progress,forced_archive=None,mode=None,checkpoint=None):
        """Copy materials next to their observation: <image folder>/Материали/<file>.

        ``items`` holds (path, hints) pairs; hints give object/night/telescope from the
        source layout. Copies are verified by SHA-256 and never replace existing files.
        """
        if mode not in (None,'copy','move'):raise ValueError('Непознат начин на внасяне: избери копиране или преместване.')
        imported=[];duplicates=[];errors=[];originals={};copies={};reached=set();referenced=None
        batch=ImportBatch(self,self.put_assets,imported,errors,set(),originals,copies,1 if checkpoint else 500)
        def read(entry):
            source=Path(entry[0])
            try:
                if not asset_model.is_asset(source) or source.is_symlink():raise ValueError('Неподдържан файл.')
                return dict(meta=asset_model.inspect(source,entry[1]),fingerprint=digest(source))
            except Exception as error:return dict(error=str(error))
        # Headers and SHA-256 are read ahead in parallel; copies and records follow in the given order.
        with self.store.db() as lookup,contextlib.closing(in_order(read,list(items),self.settings.value['workers'],cancel,lambda entry:str(entry[0]))) as ahead:
            try:
                for index,((source,hints),ready) in enumerate(ahead,1):
                    if cancel.is_set():raise InterruptedError()
                    source=Path(source)
                    try:
                        if 'error' in ready:raise ValueError(ready['error'])
                        archive=forced_archive or archive_for(self.settings.value['archives'],'frame');reached.add(archive);self.check_format(archive,source);reference=self.is_reference(archive);root=None if reference else self.copy_root(archive)
                        if reference:self.refuse_reference_source(source)
                        meta=ready['meta'];fingerprint=ready['fingerprint']
                        moving=self.import_mode(archive,mode)=='move'
                        if moving:
                            if referenced is None:referenced=self.source_cleanup.referenced()  # read once for the batch, not per file
                            self.source_cleanup.refuse(source,referenced)
                        with self.operation_lock:
                            if batch.seen(archive,fingerprint) or lookup.execute('SELECT 1 FROM assets WHERE archive=? AND deleted=0 AND fingerprint=?',(archive,fingerprint)).fetchone():duplicates.append(str(source));continue
                            image_meta=dict(meta,kind='frame',headers={})
                            if reference:
                                rel=self.free_relative('assets',archive,(destination(self.settings,archive,image_meta,source.name).parent/'Материали'/component(source.name)).as_posix(),batch.taken(archive))
                                stat=source.stat();meta.update(size=stat.st_size,mtime=stat.st_mtime_ns,sourceName=source.name,location=str(source.resolve()))
                                batch.add(archive,(source,meta,None,fingerprint,rel),source);continue
                            folder=root/destination(self.settings,archive,image_meta,source.name).parent/'Материали'
                            target=folder/component(source.name)
                            target=free_name(target)
                            folder.mkdir(parents=True,exist_ok=True)
                            target=within(root,target.relative_to(root).as_posix(),existing=False)
                            temporary=target.with_name('.astroarchive-'+uuid.uuid4().hex+'.partial')
                            owned=False
                            if checkpoint:
                                target=checkpoint(source,target,fingerprint)
                            else:
                                try:
                                    shutil.copy2(source,temporary)
                                    if digest(temporary)!=fingerprint:raise OSError('Неуспешна проверка на копието.')
                                    try:os.link(temporary,target);owned=True
                                    except FileExistsError:raise
                                    except OSError:
                                        with target.open('xb') as output,temporary.open('rb') as input_:owned=True;shutil.copyfileobj(input_,output,4*1024*1024)
                                finally:temporary.unlink(missing_ok=True)
                            stat=target.stat();meta.update(size=stat.st_size,mtime=stat.st_mtime_ns,sourceName=source.name)
                            batch.add(archive,(target,meta,None,fingerprint,None),source,target,owned,moving)
                    except Exception as error:errors.append(dict(path=str(source),problem=str(error)))
                    finally:progress(index,len(items),'Внасяне на материалите')
            finally:batch.flush()  # copies already made keep their records when the import is cancelled
        moved=self.move_originals(originals,errors,copies)
        self.remember_mode(reached,mode)
        if imported:self.events.emit('archive.changed')
        self.store.history('import.assets',imported=imported,duplicates=duplicates,errors=errors,moved=moved)
        return dict(imported=imported,duplicates=duplicates,errors=errors,moved=moved)
    def archived(self,fingerprint,outside=None,owned=False):
        """Whether an exact copy (same SHA-256) is listed in any local archive.

        ``outside`` ignores copies inside that folder: a reference archive points at
        the original itself, which is no separate copy of it. ``owned`` counts only
        copies the program keeps itself, so reference archives are skipped."""
        return self.archived_path(fingerprint,outside,owned) is not None
    def archived_path(self,fingerprint,outside=None,owned=False):
        outside=Path(outside).resolve() if outside is not None else None
        with self.store.db() as db:
            for table in ('files','assets'):
                for row in db.execute(f'SELECT archive,relative,size FROM {table} WHERE deleted=0 AND fingerprint=?',(fingerprint,)):
                    try:
                        if owned and self.is_reference(row['archive']):continue
                        path=self.resolve(row['archive'],row['relative'])
                        if outside is not None and path.resolve().is_relative_to(outside):continue
                        if path.stat().st_size==row['size']:return path
                    except (OSError,ValueError):continue
        return None
    @property
    def source_cleanup(self):
        from Backend.Archive.sources.cleanup import SourceCleanup
        return self.__dict__.setdefault('_source_cleanup',SourceCleanup(self))
    def decide(self,ids,decision):
        if decision not in ('approved','excluded','review'):raise ValueError('Невалидно решение.')
        with self.store.db() as db:
            for ident in ids:
                self.record(ident);db.execute('INSERT OR REPLACE INTO decisions VALUES(?,?,?)',(ident,decision,time.time()))
        return dict(updated=len(ids))
    def locked_files(self,ids):
        with self.store.db() as db:
            return {r[0] for r in db.execute('SELECT ref FROM file_locks WHERE ref IN (SELECT value FROM json_each(?))',
                                             (json.dumps(list(ids)),))}

    def require_unlocked(self,ids):
        if self.locked_files(ids):
            raise ValueError('Има заключени кадри. Първо ги отключи.')

    def set_file_lock(self,ids,locked,confirmed=False):
        from Core.native import group_request
        ids = list(dict.fromkeys(ids))
        if not ids or type(locked) is not bool:
            raise ValueError('Избери архивни кадри.')
        group_request(self.settings.core,trash=dict(action='lock' if locked else 'unlock',confirmed=confirmed))
        with self.operation_lock,self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            count = db.execute('SELECT count(*) FROM files WHERE deleted=0 AND id IN (SELECT value FROM json_each(?))',
                               (json.dumps(ids),)).fetchone()[0]
            if count!=len(ids):
                raise ValueError('Избери само налични локални кадри.')
            sql = 'INSERT OR IGNORE INTO file_locks VALUES(?)' if locked else 'DELETE FROM file_locks WHERE ref=?'
            changed = db.executemany(sql,[(i,) for i in ids]).rowcount
        self.events.emit('archive.changed')
        return changed

    def trash(self,ids,confirmed=False,cancel=None,progress=None):
        from Core.native import group_request
        ids = list(dict.fromkeys(ids))
        group_request(self.settings.core,trash=dict(action='trash',confirmed=confirmed,locked=bool(self.locked_files(ids))))
        if any(ident.startswith('shared-') for ident in ids):
            raise ValueError('Споделените оригинали се преместват в кошчето от хоста.')
        result=[];folder=self.store.folder/'Trash';folder.mkdir(exist_ok=True)
        for index,ident in enumerate(ids,1):
            if cancel is not None and cancel.is_set():
                if result:self.events.emit('archive.changed')
                raise InterruptedError('Преместването в кошчето е спряно.')
            with self.operation_lock:
                self.require_unlocked([ident])
                row=self.record(ident);source=self.path(ident);original_hash=digest(source);entry=uuid.uuid4().hex
                target=folder/(entry+'.zip');temporary=target.with_suffix('.partial')
                manifest=dict(id=entry,file=row,hash=original_hash,originalName=source.name,created=time.time(),zip=target.name)
                side=companion_path(source)
                manifest['sideHash']=digest(side) if side.exists() else None
                with zipfile.ZipFile(temporary,'x',zipfile.ZIP_DEFLATED,compresslevel=3,allowZip64=True) as archive:
                    archive.write(source,'image'+source.suffix)
                    if side.exists():archive.write(side,'metadata.json')
                with zipfile.ZipFile(temporary) as archive:
                    if archive.testzip() is not None:raise OSError('Повредено копие в кошчето.')
                    if manifest['sideHash']:
                        with archive.open('metadata.json') as metadata:
                            if hashlib.file_digest(metadata,'sha256').hexdigest()!=manifest['sideHash']:
                                raise OSError('Метаданните са променени. Оригиналът е запазен.')
                    with archive.open(archive.namelist()[0]) as stream:
                        if hashlib.file_digest(stream, 'sha256').hexdigest() != original_hash:
                            raise OSError('Кошчето не съвпада с оригинала.')
                with temporary.open('r+b') as stream:os.fsync(stream.fileno())
                os.replace(temporary,target)
                with self.store.db() as db:db.execute('INSERT INTO trash VALUES(?,?,?)',(entry,json.dumps(manifest,ensure_ascii=False),'staged'))
                if digest(source)!=original_hash or (digest(side) if side.exists() else None)!=manifest['sideHash']:
                    raise OSError('Кадърът или метаданните са променени. Оригиналът е запазен.')
                source.unlink()
                if manifest['sideHash']:side.unlink(missing_ok=True)
                with self.store.db() as db:
                    db.execute('UPDATE files SET deleted=1 WHERE id=?',(ident,));db.execute("UPDATE trash SET state='trashed' WHERE id=?",(entry,))
                result.append(entry)
                self.browse.cache.pop(row['archive'],None)
            if progress is not None:progress(index,len(ids),'Преместване на изображения в кошчето')
        self.events.emit('archive.changed');return dict(trashed=result)
    def trash_list(self,entry=None):
        with self.store.db() as db:
            rows = db.execute('SELECT * FROM trash') if entry is None else db.execute('SELECT * FROM trash WHERE id=?',(entry,))
            return [dict(**json.loads(r['manifest']),state=r['state']) for r in rows]

    def trash_summary(self):
        with self.store.db() as db:
            return [dict(row) for row in db.execute("""SELECT id,state,json_extract(manifest,'$.kind') AS kind,
                json_extract(manifest,'$.originalName') AS name,json_extract(manifest,'$.created') AS created,
                json_extract(manifest,'$.file.relative') AS path FROM trash""")]
    def restore(self,entry):
        with self.operation_lock:
            if not entry:raise ValueError('Избери запис в кошчето.')
            manifest=next(iter(self.trash_list(entry)),None)
            if not manifest:raise ValueError('Непознат запис в кошчето.')
            if manifest.get('kind')=='source':return self.source_cleanup.restore(manifest)
            row=manifest['file'];reference=self.is_reference(row['archive'])
            if reference:
                location=row['meta'].get('location')
                if not location:raise ValueError('Липсва мястото на оригинала.')
                target=Path(location)
            else:root=self.root(row['archive']);target=within(root,row['relative'],existing=False)
            target.parent.mkdir(parents=True,exist_ok=True)
            archive_path=within(self.store.folder/'Trash',manifest['zip'])
            state = manifest.pop('state')
            side = companion_path(target)
            if state=='trashed' and (target.exists() or side.exists()):
                raise FileExistsError('На старото място вече има файл или метаданни. Няма да ги заменя.')
            if manifest.get('restorePath',str(target))!=str(target):
                raise ValueError('Архивът е преместен след започване на възстановяването.')
            with zipfile.ZipFile(archive_path) as archive:
                image = archive.namelist()[0]
                has_side = 'metadata.json' in archive.namelist()
                side_hash = manifest.get('sideHash')
                if has_side:
                    with archive.open('metadata.json') as stream:
                        actual = hashlib.file_digest(stream,'sha256').hexdigest()
                    if side_hash and actual!=side_hash:
                        raise OSError('Метаданните в кошчето са повредени.')
                    side_hash = actual
                elif side_hash:
                    raise OSError('Липсват метаданни в кошчето.')
                for path,sha in ((target,manifest['hash']),(side,side_hash)):
                    if path.is_symlink() or path.is_junction() or (path.exists() and (not sha or digest(path)!=sha)):
                        raise FileExistsError('На старото място има различен файл или метаданни.')
                manifest['restorePath'] = str(target)
                with self.store.db() as db:
                    db.execute("UPDATE trash SET state='restoring',manifest=? WHERE id=?",
                               (json.dumps(manifest,ensure_ascii=False),entry))
                for path,member,sha in ((target,image,manifest['hash']),(side,'metadata.json',side_hash)):
                    if sha and not path.exists():
                        self._restore_member(archive,member,path,sha)
            meta=dict(row['meta'],size=target.stat().st_size,mtime=target.stat().st_mtime_ns)
            side=companion_path(target);meta['companionMtime']=side.stat().st_mtime_ns if side.exists() else 0
            relative=None
            if reference:
                relative=row['relative']
                with self.store.db() as db:taken=db.execute('SELECT 1 FROM files WHERE archive=? AND relative=? AND id!=? AND deleted=0',(row['archive'],relative,row['id'])).fetchone()
                if taken:relative=self.free_relative('files',row['archive'],relative)  # never overwrite another active file
            self.put(row['archive'],target,meta,fingerprint=manifest['hash'],relative=relative)
            with self.store.db() as db:db.execute('DELETE FROM trash WHERE id=?',(entry,))
            archive_path.unlink();self.browse.cache.pop(row['archive'],None);self.events.emit('archive.changed');return dict(restored=True)
    def empty_trash(self,confirmed=False,entry=None):
        from Core.native import group_request
        if confirmed is not True:raise ValueError('Необходимо е отделно потвърждение за окончателно изтриване.')
        count=0
        with self.operation_lock:
            for m in self.trash_list(entry):
                if m['state']!='trashed' and entry is None:continue
                group_request(self.settings.core,trash=dict(action='purge',state=m['state'],confirmed=confirmed))
                if m.get('kind')=='source':self.source_cleanup.empty(m)
                else:within(self.store.folder/'Trash',m['zip']).unlink(missing_ok=True)
                with self.store.db() as db:db.execute('DELETE FROM trash WHERE id=?',(m['id'],))
                count+=1
        return dict(deleted=count)

    @staticmethod
    def _restore_member(archive,member,path,sha):
        # Publish only a complete file and let an existing destination win.
        with tempfile.TemporaryDirectory(prefix='.astroarchive-restore-',dir=path.parent) as temp:
            partial = Path(temp)/'copy'
            with archive.open(member) as source,partial.open('xb') as output:
                shutil.copyfileobj(source,output,4*1024*1024)
                output.flush()
                os.fsync(output.fileno())
            if digest(partial)!=sha:
                raise OSError('Копието в кошчето не съвпада.')
            if os.name=='nt':
                partial.rename(path)
            else:
                os.link(partial,path)
    def rename(self,archive,relative,new_name):
        if component(new_name)!=new_name or not new_name:raise ValueError('Невалидно име.')
        root=self.root(archive);source=within(root,relative)
        if source==root:raise ValueError('Името на корена се сменя от настройките.')
        target=within(root,(source.parent/new_name).relative_to(root).as_posix(),existing=False)
        if target.exists():raise FileExistsError('Вече има файл или папка с това име.')
        source_side=companion_path(source) if source.is_file() else None
        target_side=companion_path(target)
        if source_side and source_side.exists() and target_side.exists():raise FileExistsError('Вече има метаданни с това име.')
        old=source.relative_to(root).as_posix();new=target.relative_to(root).as_posix();rows=self.query(dict(archive=archive,relative=old))
        with self.operation_lock:
            self.require_unlocked(row['id'] for row in rows)
            source.rename(target)
            try:
                if source_side and source_side.exists():source_side.rename(target_side)
                with self.store.db() as db:
                    for row in rows:db.execute('UPDATE files SET relative=? WHERE id=?',(new+row['relative'][len(old):],row['id']))
            except BaseException:
                target.rename(source)
                if source_side and target_side.exists():target_side.rename(source_side)
                raise
        self.browse.cache.pop(archive,None)
        self.store.history('rename',archive=archive,old=old,new=new);self.events.emit('archive.changed');return dict(renamed=True)

    def columns(self,archive,relative,files=False):
        layout=schema(self.settings,archive);depth=len(Path(relative).parts)
        return ['name']+list(layout['fileColumns'] if files or depth>=len(layout['levels']) else layout['levels'][depth]['columns'])
    def entry(self,archive,rel,path=None):
        cache=self.browse.get(archive);row=cache['files'].get(rel);folder=row is None and (path is None or path.is_dir())
        layout=schema(self.settings,archive);depth=len(Path(rel).parts);level=layout['levels'][depth-1] if folder and 0<depth<=len(layout['levels']) else {}
        meta=row['meta'] if row else {};group=cache['groups'].get(rel,blank());kind='day' if level.get('field')=='night' else 'folder'
        if row:kind=meta.get('kind','frame')
        details=self.browse.details(archive,rel,kind);s=(path.stat() if path.exists() else path.lstat()) if path else None
        info=dict(group['info']) if folder else {k:(', '.join(map(str,v)) if isinstance(v,list) else str(v)) for k,v in meta.items() if k not in ('headers','sourceFiles','provenanceOverride','missingFields') and v is not None}
        info['realTelescope']=info.get('telescope','');info['sourceStackCount']=meta.get('sourceStackCount',0) if row else ''
        aliases=self.settings.value.get('preferences',{}).get('customization',{}).get('archive',{}).get('telescopeLabels',{})
        name=Path(rel).name;caption=name
        if row:
            formula=layout.get('fileFormula','{filename}')
            if formula=='{filename}':
                from Backend.Archive.formulas import effective
                profile=self.settings.value.get('preferences',{}).get('customization',{}).get('archive',{})
                formula=effective(profile,dict(archive=archive,kind=meta.get('kind'),name=name,telescope=meta.get('telescope'),level='day')).get('formula','{filename}')
            if formula!='{filename}':
                # Custom header formulas use the saved index, never reread FITS.
                full=cache.setdefault('headerDetails',{}).get(row['id'])
                if full is None:full=self.record(row['id'])['meta'];cache['headerDetails'][row['id']]=full
                meta=full
            caption=render(formula,meta,name,aliases)
        elif level:
            values=dict(info,night=(details.get('lastObservation') or '')[:10]);caption=render(level['formula'],values,name,aliases)
            if not group['files'] or '—' in caption or 'Неизвестно' in caption:caption=name
        return dict(id=row['id'] if row else None,archiveId=archive,relativePath=rel,name=name,displayName=caption,kind='folder' if folder else 'fits' if Path(rel).suffix.lower() in FITS else 'image',bytes=group['bytes'] if folder else row['size'] if row else s.st_size if s else None,
            modified=dt.datetime.fromtimestamp(s.st_mtime if s else row['mtime']/1e9 if row else time.time(),dt.timezone.utc).isoformat(),details=details,info=info,isLink=False,icon=level.get('icon') if folder else None)
    def virtual_children(self,archive,relative):
        """Folders and images directly below ``relative`` in a reference archive's virtual tree.

        Folders are the path prefixes of the recorded files and materials; files are the image rows."""
        relative=relative.replace('\\','/').strip('/');prefix=relative+'/' if relative else ''
        with self.store.db() as db:
            rows=[(r[0],table) for table in ('files','assets') for r in db.execute(f'SELECT relative FROM {table} WHERE archive=? AND deleted=0 AND substr(relative,1,?)=?',(archive,len(prefix),prefix))]
        if relative and not rows:raise FileNotFoundError('Папката не е в архива.')
        found={}
        for rel,table in rows:
            head,_,rest=rel[len(prefix):].partition('/')
            if rest:found[head]=False
            elif table=='files' and Path(head).suffix.lower() in IMAGES:found.setdefault(head,True)
        return [(is_file,name) for name,is_file in found.items()]
    def ids_under(self,archive,relative):
        """Ids of every file in a folder of the archive and its subfolders (a night, an object…)."""
        prefix=relative.replace(chr(92),'/').strip('/')
        with self.store.db() as db:
            if not prefix:return [r[0] for r in db.execute('SELECT id FROM files WHERE archive=? AND deleted=0 ORDER BY relative',(archive,))]
            low=prefix+'/';high=prefix+'0'  # '0' follows '/', so this is every path that starts with "prefix/"
            return [r[0] for r in db.execute('SELECT id FROM files WHERE archive=? AND deleted=0 AND relative>=? AND relative<? ORDER BY relative',(archive,low,high))]
    def objects_of(self,ids):
        """The objects the files show, in one query."""
        found=set()
        with self.store.db() as db:
            for start in range(0,len(ids),500):
                chunk=ids[start:start+500]
                found.update(r[0] or '' for r in db.execute(f"SELECT json_extract(meta,'$.object') FROM files WHERE id IN ({','.join('?'*len(chunk))})",chunk))
        return sorted(found)
    def listing(self,archive,relative='',offset=0,search=''):
        relative=relative.replace('\\','/').strip('/')
        if self.is_reference(archive):return self.virtual_listing(archive,relative,offset,search)
        folder=self.resolve(archive,relative);root=self.root(archive)
        # scandir does not stat every image. Only the visible page is enriched.
        names=[]
        # An archive of saved analyses also lists its .json/.csv files and the links to the frames.
        analyses=self.settings.archive(archive).get('template')=='analyses'
        with os.scandir(folder) as entries:
            for p in entries:
                if p.name.startswith('.') or p.is_symlink() and not analyses:continue
                directory=p.is_dir(follow_symlinks=False)
                if directory and getattr(Path(p.path),'is_junction',lambda:False)():continue
                if directory or analyses or Path(p.name).suffix.lower() in IMAGES and not p.name.endswith('.coverage.fits'):names.append((not directory,p.name))
        names.sort(key=lambda e:(e[0],e[1].casefold()));filtered=[e for e in names if search.casefold() in e[1].casefold()];offset=max(0,int(offset))
        entries=[self.entry(archive,(relative+'/' if relative else '')+name,folder/name) for _,name in filtered[offset:offset+100]]
        if analyses:
            for e in entries:
                path=folder/e['name']
                if e['kind']!='folder' and (path.is_symlink() or path.suffix.lower()=='.lnk'):e['kind']='link'
                elif path.suffix.lower()=='.json':e['kind']='analysis'
                elif e['kind']=='image' and path.suffix.lower() not in IMAGES:e['kind']='file'
        layout=schema(self.settings,archive);anchor='/'.join(relative.split('/')[:max(0,len(layout['levels'])-1)]) if relative else ''
        menu=self.listing_menu(archive,anchor)
        return dict(archiveId=archive,relativePath=relative,fullPath=str(folder),total=len(filtered),offset=offset,pageSize=100,directFiles=sum(d for d,_ in names),directFolders=sum(not d for d,_ in names),entries=entries,problem=None,
            columns=self.columns(archive,relative,files=bool(entries) and all(e['kind']!='folder' for e in entries)),structure=layout,navigation=dict(relativePath=anchor,totalFolders=len(menu),offset=0,entries=menu[:100],problem=None))
    def virtual_listing(self,archive,relative,offset,search):
        names=sorted(self.virtual_children(archive,relative),key=lambda e:(e[0],e[1].casefold()))
        filtered=[e for e in names if search.casefold() in e[1].casefold()];offset=max(0,int(offset))
        entries=[self.entry(archive,(relative+'/' if relative else '')+name) for _,name in filtered[offset:offset+100]]
        layout=schema(self.settings,archive);anchor='/'.join(relative.split('/')[:max(0,len(layout['levels'])-1)]) if relative else ''
        menu=self.listing_menu(archive,anchor);label=self.settings.archive(archive).get('name') or archive
        return dict(archiveId=archive,relativePath=relative,fullPath='/'.join(p for p in (label,relative) if p),total=len(filtered),offset=offset,pageSize=100,directFiles=sum(d for d,_ in names),directFolders=sum(not d for d,_ in names),entries=entries,problem=None,
            columns=self.columns(archive,relative,files=bool(entries) and all(e['kind']!='folder' for e in entries)),structure=layout,navigation=dict(relativePath=anchor,totalFolders=len(menu),offset=0,entries=menu[:100],problem=None))
    def listing_menu(self,archive,relative):
        if self.is_reference(archive):
            relative=relative.replace('\\','/').strip('/');levels=schema(self.settings,archive)['levels'];result=[]
            for is_file,name in self.virtual_children(archive,relative):
                if is_file:continue
                rel=(relative+'/' if relative else '')+name;depth=len(Path(rel).parts);level=levels[depth-1] if depth<=len(levels) else {}
                result.append(dict(relativePath=rel,name=name,kind='folder',isLink=False,icon=level.get('icon','folder')))
            return sorted(result,key=lambda e:e['name'].casefold())
        folder=self.resolve(archive,relative);root=self.root(archive);result=[]
        with os.scandir(folder) as entries:
            for p in entries:
                if not p.name.startswith('.') and not p.is_symlink() and p.is_dir(follow_symlinks=False) and not getattr(Path(p.path),'is_junction',lambda:False)():
                    rel=Path(p.path).relative_to(root).as_posix();depth=len(Path(rel).parts);levels=schema(self.settings,archive)['levels'];level=levels[depth-1] if depth<=len(levels) else {}
                    result.append(dict(relativePath=rel,name=p.name,kind='folder',isLink=False,icon=level.get('icon','folder')))
        return sorted(result,key=lambda e:e['name'].casefold())
    def summary(self,archive,relative=''):
        t=self.browse.group(archive,relative);state=self.index_status(archive)
        return dict(archiveId=archive,relativePath=relative,frames=t['frames'],files=t['files'],bytes=t['bytes'],totalExposure=t['exposure'] if not t['files'] or t['exposureUnknown']<t['files'] else None,
            exposureSeconds=t['exposure'] if not t['files'] or t['exposureUnknown']<t['files'] else None,unknownExposure=t['exposureUnknown'],minimumFrames=bool(t['framesUnknown']),minimumExposure=bool(t['exposureUnknown']),knownExposureFrames=t['knownExposureFrames'],partial=state['building'] or not state.get('complete',False),building=state['building'],stale=state['stale'],kind=self.settings.archive(archive).get('type',archive),created=t['created'],fromIndex=True,savedUtc=state.get('savedUtc'),problem=state.get('problem'),totalFiles=state.get('totalFiles',t['files']),scannedFiles=state.get('scannedFiles',0),metadataIncomplete=t['metadataIncomplete'],cacheFile=str(self.store.path))
    def filtered(self,filters,offset=0,search='',sort=None):
        # Matching and ordering run as indexed SQL; RAM rows only feed the statistics.
        archive=filters.get('archive') or archive_for(self.settings.value['archives'],'frame');by_rel={r['relative']:r for r in self.browse.get(archive)['rows']};matches=[];total=blank();sort=sort or filters.get('sort')
        wanted={k:filters[k] for k in ('telescope','object','night','kind','since','tag','filter','category','nightFrom','nightTo','exposureMin','exposureMax','fields') if filters.get(k) not in (None,'')}
        if search:wanted['text']=search
        for relative in self.search.relatives(dict(wanted,archive=archive),sort):
            row=by_rel.get(relative)
            if row:matches.append(row);accumulate(total,row)
        offset=max(0,int(offset));entries=[self.entry(archive,r['relative']) for r in matches[offset:offset+100]]
        return dict(archiveId=archive,relativePath='',fullPath='Филтриран архив',filtered=True,total=len(matches),offset=offset,pageSize=100,directFiles=len(matches),directFolders=0,entries=entries,columns=self.columns(archive,'',files=True),statistics={k:v for k,v in total.items() if k!='info'},structure=schema(self.settings,archive))
