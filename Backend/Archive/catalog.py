"""Persistent incremental catalog and archive actions, independent of the UI."""
from __future__ import annotations
from Backend.Foundation.branding import companion as companion_path, marker as archive_marker
import contextlib, datetime as dt, hashlib, itertools, json, os, re, shutil, tempfile, threading, time, uuid, zipfile
from pathlib import Path
from Backend.Foundation.runtime import atomic_json, read_json, within, digest, parallel
from Backend.Fits.images import metadata, IMAGES, FITS, numbered, component, finite, METADATA_VERSION, METADATA_FIELDS
from Backend.Archive.structure import schema,destination,render,preset
from Backend.Archive.browse import BrowseIndex, blank, accumulate
from Backend.Archive.joint import Joint
from Backend.Archive import assets as asset_model
from Backend.Archive.search import Search
from Backend.Archive.archives import archive_for
from Backend.Archive import formats
from Backend.Archive import foreign, locate
from Core.archive_native import put_files,read_rows,walk

def listing(root,images,materials,errors,cancel,workers=4,born=None):
    """Classify directory entries in the native archive index; ``born`` collects creation times."""
    assets={suffix for suffix,category in asset_model.SUFFIXES.items()
            if category in asset_model.ASSET_CATEGORIES}
    # Paths as text: a Path object per file was most of the time of an unchanged archive's check.
    # Every reader of these entries takes str or Path.
    base=str(root).rstrip('\\/')+os.sep
    def receive(packet):
        if 'errorPath' in packet:
            errors.append(dict(path=packet['errorPath'],problem=packet['problem']))
            return
        for relative,size,mtime,is_image,created in packet['files']:
            (images if is_image else materials)[relative]=(base+relative.replace('/',os.sep),size,mtime)
            if born is not None and created is not None:born[relative]=created
    # The task's pace for this drive (fewer threads on a busy HDD), at most the chosen workers.
    if hasattr(cancel,'width'):workers=max(1,cancel.width(workers,root))
    walk(root,IMAGES,assets,cancel,receive,workers)

def free_name(target):
    """The same name, or "name (1).fit", "name (2).fit"… when a different file already uses it."""
    target=Path(target);number=0;candidate=target
    while candidate.exists():
        number+=1;candidate=numbered(target,number)
    return candidate

def in_order(function,items,workers,cancel,path=str):
    """parallel() over items, yielded as (item, result) in the original order.
    ``path`` names the file of an item, so the task can pace reads per drive."""
    done={};position=0
    for index,result in parallel(lambda i:function(items[i]),range(len(items)),workers,cancel,source=lambda i:path(items[i])):
        done[index]=result
        while position in done:yield items[position],done.pop(position);position+=1

class Ahead:
    """The items of a generator, produced on a thread of their own up to `limit` ahead of their
    use: an import reads the headers of the next files while it copies the ones before.
    close() stops it after the item in hand; an error of the generator comes out of the loop."""
    def __init__(self,generator,limit):
        import queue
        self.queue=queue.Queue(limit);self.stop=threading.Event();self.generator=generator
        self.thread=threading.Thread(target=self._run,name='read-ahead',daemon=True);self.thread.start()
    def _put(self,entry):
        import queue
        while not self.stop.is_set():
            try:self.queue.put(entry,timeout=.2);return True
            except queue.Full:continue
        return False
    def _run(self):
        try:
            for item in self.generator:
                if not self._put(('item',item)):break
            self._put(('end',None))
        except BaseException as error:self._put(('error',error))
        finally:self.generator.close()
    def __iter__(self):
        while True:
            kind,value=self.queue.get()
            if kind=='end':return
            if kind=='error':raise value
            yield value
    def close(self):
        self.stop.set();self.thread.join()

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
    def add(self,archive,item,source,target=None,moving=False):
        """item: (path, meta, added, fingerprint, relative) as for put_many."""
        if not self.pending:self.catalog.operation_lock.acquire();self.started=time.monotonic()
        self.pending.append((archive,item,str(source),target,moving))
        self.fingerprints.add((archive,item[3]))
        if item[4] is not None:self.relatives.add((archive,item[4]))
        if len(self.pending)>=self.limit or time.monotonic()-self.started>=2:self.flush()
    def flush(self):
        if not self.pending:return
        batch,self.pending=self.pending,[];self.fingerprints.clear();self.relatives.clear()
        try:
            for archive,group in itertools.groupby(batch,key=lambda entry:entry[0]):
                group=list(group)
                try:ids=self.put(archive,[entry[1] for entry in group])
                except Exception:ids=None  # find the failing file; the others are still written
                for n,(_,item,source,target,moving) in enumerate(group):
                    try:ident=ids[n] if ids else self.put(archive,[item])[0]
                    except Exception as error:
                        self.errors.append(dict(path=source,problem=str(error)))
                        continue
                    self.imported.append(ident);self.touched.add(archive)
                    if moving:self.originals[source]=item[3];self.copies[source]=str(target)
        finally:self.catalog.operation_lock.release()

class Catalog:
    def __init__(self,store,settings,events):
        self.store,self.settings,self.events=store,settings,events
        self.scan_locks={};self.scan_states={};self.operation_lock=threading.RLock();self.heal_misses={};self.heal_cooldowns={}
        self.browse=BrowseIndex(self);self.shared_sources=None;self.search=Search(store,settings);self.foreign=foreign.Foreign(self);self.joint=Joint(self)
        from Backend.Archive.journal import Journal
        self.journal=Journal(store.folder);self._verify_guard=threading.Lock();self._verifier=None;self._verify_again=False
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
        self.require_own(ident)
        if self.settings.archive(ident).get('storage')=='reference':raise ValueError('Архивът без преместване няма папка за копиране.')
        root=self.root(ident)
        self._check_archive(ident,root)
        return root

    def _check_archive(self,ident,root):
        identity=self.settings.archive(ident).get('identity') or ''
        marker=archive_marker(root,'archive')
        if marker.is_symlink() or marker.is_junction() or locate._marker_id(root)!=identity:
            raise ValueError('Папката не е потвърдена като избрания архив. Провери диска и маркера.')
    def is_reference(self,archive_id):
        """Whether files of this archive stay where they are and its tree is virtual."""
        return any(a.get('id')==archive_id and a.get('storage')=='reference' for a in self.settings.value['archives'])
    @staticmethod
    def require_own(archive):
        """Before any change: the files and records of a foreign archive belong to another computer."""
        if foreign.is_foreign(archive):raise ValueError('Архивът е на друг компютър и е само за четене.')
    def free_relative(self,table,archive,relative,taken=()):
        """A virtual path no record of the archive uses, trashed ones included,
        so a new import never takes over the row of a file waiting in the trash.
        ``taken`` holds paths of records not written yet."""
        candidate=Path(relative);number=0
        with self.store.db() as db:
            while candidate.as_posix() in taken or db.execute(f'SELECT 1 FROM {table} WHERE archive=? AND relative=?',(archive,candidate.as_posix())).fetchone():
                number+=1;candidate=numbered(relative,number)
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
        if foreign.is_foreign(archive):return self.foreign.path(self.foreign_row(archive,relative))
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
    def foreign_row(self,archive,relative):
        with self.store.db() as db:row=db.execute('SELECT id FROM files WHERE archive=? AND relative=? AND deleted=0',(archive,str(relative).replace(chr(92),'/').strip('/'))).fetchone()
        if not row:raise FileNotFoundError('Файлът не е в архива.')
        return self.record(row[0])
    def bring(self,ids,cancel=None,progress=None,whole=False):
        """Before a tool reads many files: those of other computers come together, not one by one."""
        with self.store.db() as db:
            rows=[dict(r,meta=dict(remoteKey=r['key'])) for start in range(0,len(ids),20000) for r in db.execute(
                "SELECT id,archive,relative,size,mtime,json_extract(meta,'$.remoteKey') AS key FROM files WHERE deleted=0 AND archive GLOB 'remote-*' AND id IN (SELECT value FROM json_each(?))",
                (json.dumps(list(ids[start:start+20000])),))]
        if rows:self.foreign.bring(rows,cancel,progress,whole)
    def place(self,ident):
        """path() that never waits for another computer: where the file will be once it is brought."""
        row=self.record(ident)
        return self.foreign.place(row) if foreign.is_foreign(row['archive']) else self.path(ident)
    def here(self,ident):
        """False for a frame of another computer that would have to be brought first."""
        row=self.record(ident)
        return not foreign.is_foreign(row['archive']) or self.foreign.here(row)
    def glance(self,ident):
        """For a frame of another computer that is not here: a small copy to look at until it comes, or None."""
        row=self.record(ident)
        return self.foreign.glance(row) if foreign.is_foreign(row['archive']) else None
    def look_ahead(self,idents,stop):
        """Bring the small copies of frames that will probably be opened next, until ``stop`` is set."""
        for ident in idents:
            with self.foreign.ahead:  # one at a time: the line is also for what is waited for
                if stop.is_set():return
                try:self.glance(ident)
                except (OSError,ValueError):return  # opening the frame tells the trouble
    def path(self,ident,cancel=None):
        row=self.record(ident)
        if foreign.is_foreign(row['archive']):return self.foreign.path(row,cancel)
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
            self.browse.outdate(archive)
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
        for archive in archives:self.require_own(archive)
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
    def link_sources(self,ident,ids):
        """Record which files a stack or a picture was made from; one added by hand does not know them. Kept in
        the file beside it too, like a tag. No ids: the link is removed. Returns the ids it had before."""
        ids=[i for i in dict.fromkeys(ids) if i!=ident]
        with self.operation_lock:
            self.require_unlocked([ident]);archive=self.record(ident)['archive'];self.require_own(archive)
            if self.settings.archive(archive).get('sharedSource') or ident.startswith('shared-'):raise ValueError('Споделеният архив е само за четене.')
            with self._pause_scan(archive):
                row=self.record(ident);meta=row['meta'];before=list(meta.get('sourceFiles') or [])
                with self.store.db() as db:
                    found=db.execute('SELECT id,c_night FROM files WHERE deleted=0 AND id IN (SELECT value FROM json_each(?))',(json.dumps(ids),)).fetchall()
                if len(found)!=len(ids):raise FileNotFoundError('Част от кадрите вече не са в архива.')
                values=dict(sourceFiles=ids,sourceNights=sorted({r['c_night'] for r in found if r['c_night']})) if ids else {}
                if self.is_reference(archive):kept=dict(meta.get('importContext') or {})
                else:
                    side=companion_path(self.resolve(archive,row['relative']))
                    kept=read_json(side,{}) if side.exists() else {}
                    if not isinstance(kept,dict):raise ValueError(f'Повреден придружаващ файл: {side.name}')
                for target in (kept,meta):
                    for key in ('sourceFiles','sourceNights'):target.pop(key,None)
                    target.update(values)
                if self.is_reference(archive):
                    if kept:meta['importContext']=kept
                    else:meta.pop('importContext',None)
                else:
                    if kept:atomic_json(side,kept)
                    else:side.unlink(missing_ok=True)
                    meta['companionMtime']=side.stat().st_mtime_ns if side.exists() else 0
                with self.store.db() as db:db.execute('UPDATE files SET meta=? WHERE id=?',(json.dumps(meta,ensure_ascii=False),ident))
            self.browse.cache.pop(archive,None)
        self.events.emit('archive.changed');return before
    def tag_ids(self,archive,prefixes):
        ids=[]
        for prefix in prefixes:ids.extend(r['id'] for r in self.query(dict(archive=archive,relative=str(prefix))))
        ids=list(dict.fromkeys(ids))
        if not ids:raise ValueError('Няма файлове в избраното.')
        return ids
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
            known={r['relative']:r for r in db.execute('SELECT relative,size,mtime,deleted,fingerprint FROM assets WHERE archive=?',(archive,))}
        changed={str(path):rel for rel,(path,size,mtime) in found.items()
                 if not ((row:=known.get(rel)) and not row['deleted'] and (row['size'],row['mtime'])==(size,mtime))}
        errors=self.inspect_assets(archive,changed,cancel or threading.Event(),born)
        gone=[rel for rel,row in known.items() if rel not in found and not row['deleted']]
        active=sum(1 for row in known.values() if not row['deleted'])
        # As for frames: many or all materials gone at once is not evidence that they were deleted.
        if complete and gone and not locate.mass_loss(len(gone),active) and len(gone)<active:
            unverified=[]
            for rel in gone:
                if known[rel]['fingerprint']:errors.append(dict(path=rel,problem='Липсва проверен материал. Записът е запазен.'))
                else:unverified.append((archive,rel))
            if unverified:
                with self.store.db() as db:db.executemany('UPDATE assets SET deleted=1 WHERE archive=? AND relative=? AND fingerprint IS NULL',unverified)
        return errors
    def _missing_files(self,absent,rows,errors):
        # Keep imported identities and their baseline through later audits.
        by_id={row['id']:row for row in rows}
        unverified=[]
        for ident in absent:
            row=by_id[ident]
            if row['fingerprint']:errors.append(dict(path=row['relative'],problem='Липсва проверен кадър. Записът е запазен.'))
            else:unverified.append((ident,))
        if not unverified:return 0
        with self.store.db() as db:
            return db.executemany('UPDATE files SET deleted=1 WHERE id=? AND deleted=0 AND fingerprint IS NULL',unverified).rowcount

    def _verify_contents(self,archive,root,cancel,progress,errors,state):
        from Core.storage_native import verify_many
        with self.store.db() as db:
            rows=[r for table in ('files','assets') for r in db.execute(
                f"SELECT relative,fingerprint,json_extract(meta,'$.location') FROM {table} WHERE archive=? AND deleted=0",(archive,))]
        verified=changed=unchecked=0
        for offset in range(0,len(rows),32):
            if cancel.is_set():raise InterruptedError()
            progress(offset,len(rows),'Проверка на съдържанието по SHA-256')
            items=[]
            for rel,sha,location in rows[offset:offset+32]:
                try:
                    if root is None and not location:raise ValueError('Неизвестно местоположение.')
                    path=within(root,rel) if root is not None else Path(location)
                    if not sha:raise ValueError('Няма предишна SHA-256 сума за сравнение.')
                    items.append(dict(path=str(path),sha256=sha))
                except (ValueError,OSError) as exc:
                    errors.append(dict(path=rel,problem=str(exc)));unchecked+=1
            results,stopped=verify_many(items,4,cancel)
            if stopped or cancel.is_set():raise InterruptedError()
            for item,result in zip(items,results,strict=True):
                if result and result.get('same'):verified+=1
                else:
                    if result and 'sha256' in result:changed+=1
                    else:unchecked+=1
                    errors.append(dict(path=item['path'],problem=(result or {}).get('error') or 'Съдържанието е променено (SHA-256).'))
        state.update(verified=verified,changed=changed,unchecked=unchecked)

    def scan(self,archive,cancel,progress,verify=False,wait=False,check_source=None):
        if foreign.is_foreign(archive):return self.foreign.scan(archive,cancel)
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
            # A missing marker can only be replaced on evidence from file contents.
            folder=locate.folder_state(self,archive,root,found)
            if folder=='unavailable':return self.scan_unavailable(archive,state,publish,previous)
            if folder=='unproven':state['unproven']=True  # indexed, but nothing is removed and no marker is written
            if folder=='adopt':
                try:locate.adopt(self,archive,root)
                except OSError as error:errors.append(dict(path=str(root),problem='Белегът на архива не беше записан: '+str(error)))
            healed=dict(restored=0,updated=0,removed=0);absent=[];review=None
            lost={rel for rel,row in known.items() if rel not in found and not row['deleted']}
            if verify and lost:
                # Audit must not rename originals or claim possible matches as new files.
                for rel in list(found):
                    if rel not in known or known[rel]['deleted']:
                        errors.append(dict(path=rel,problem='Ново място при липсващи кадри. Провери преди обновяване.'))
                        del found[rel]
            elif lost and not walk_errors and folder!='unproven':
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
            # Every change of a frame or stack goes through the database, so a refresh only
            # looks for new names. Other images (shown with their size and date) are also
            # compared by size and date. "verify" still reads every header again.
            def stale(rel,p,size,mtime):
                row=known.get(rel)
                if verify or row is None or row['deleted'] or not row['complete']:return True
                # A FITS whose size changed was edited outside the program (ASTAP or Siril
                # add header blocks): read it again. Its date alone is not compared.
                if os.path.splitext(rel)[1].lower() in FITS:return size!=row['size']
                return (size,mtime)!=(row['size'],row['mtime'])
            changed={str(p):rel for rel,(p,size,mtime) in found.items() if stale(rel,p,size,mtime)}
            state.update(totalFiles=len(found),scannedFiles=len(found)-len(changed));publish(True)
            # The listing's relative paths and creation times; Storage.dll reads and records them.
            self.index_changed(archive,[dict(path=path,relative=rel,added=born.get(rel)) for path,rel in changed.items()],
                               cancel,progress,state,publish,errors,len(found),root,
                               'Проверка и допълване на метаданните' if verify else 'Обновяване на записаните метаданни')
            if cancel.is_set():raise InterruptedError()
            if materials or not walk_errors:
                progress(0,1,'Обновяване на материалите в базата')
                # Materials are removed only where frames could be: a proven folder, no mass loss.
                errors.extend(self.index_assets(archive,materials,not verify and not walk_errors and folder!='unproven' and review is None,cancel,born))
            if absent:healed['removed']=self._missing_files(absent,rows,errors)
            with self.store.db() as db:
                missing=db.execute("SELECT relative,json_extract(meta,'$.missingFields') FROM files WHERE archive=? AND deleted=0 AND json_array_length(meta,'$.missingFields')>0",(archive,)).fetchall()
            if verify:self._verify_contents(archive,root,cancel,progress,errors,state)
            state.update(state='completed',complete=not errors,totalFiles=len(found),scannedFiles=len(found),errorCount=len(errors),missingMetadataFiles=len(missing),missingExamples=[dict(path=r[0],fields=json.loads(r[1])) for r in missing[:50]],savedUtc=dt.datetime.now(dt.timezone.utc).isoformat(),errors=errors[:50])
            if review:state.update(state='needsReview',problem='Липсват много файлове наведнъж. Нищо не е премахнато; провери диска или папката на архива.',**review)
            publish(True)
            self.store.history('scan',archive=archive,changed=len(changed),files=len(found),errors=errors,seconds=round(time.monotonic()-started,2))
            return dict(files=len(found),read=len(changed),cached=len(found)-len(changed),errors=errors,missingMetadataFiles=len(missing),missingExamples=state['missingExamples'],cacheFile=str(self.store.path),healed=healed,needsReview=bool(review),verified=state.get('verified',0),unchecked=state.get('unchecked',0),changed=state.get('changed',0))
        except BaseException as error:
            state.update(state='cancelled' if isinstance(error,InterruptedError) else 'failed',complete=False,problem=str(error));publish(True);raise
        finally:
            lock.release();self.heal_misses.clear();self.heal_cooldowns.pop(archive,None)
            self.browse.outdate(archive)
            self.events.emit('archive.changed');self.events.emit('archive.summary.changed',archiveId=archive)
    def index_changed(self,archive,items,cancel,progress,state,publish,errors,total,root,label):
        """Read and record the changed files of a scan in Storage.dll (Rust/Storage/src/work.rs):
        several threads, up to 1000 records or 10 s of work in one transaction, an indexProblem
        for a file that cannot be read or written. Files already read are recorded when the scan
        is cancelled (InterruptedError)."""
        if not items:return
        base=total-len(items);told=[0]
        def receive(packet):
            errors.extend(packet['problems'])
            done=packet['done']
            state.update(scannedFiles=base+done,errors=errors[:50]);publish()
            if done-told[0]>=20 or done==len(items):told[0]=done;progress(done,len(items),label)
        workers=min(self.settings.value['workers'],getattr(cancel,'workers',self.settings.value['workers']))
        # The task's pace for this drive (fewer threads on a busy HDD), as for the listing.
        if root is not None and hasattr(cancel,'width'):workers=max(1,cancel.width(workers,root))
        stacks=self.settings.archive(archive).get('type',archive)=='stacks'
        self.store.engine.index(archive,items,receive,cancel,stacks=stacks,reference=self.is_reference(archive),workers=workers)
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
        if lost and not verify:
            progress(0,1,'Търсене на преместените файлове')
            budget=locate.Budget(self.REFERENCE_HEAL_SECONDS,self.REFERENCE_HEAL_HASHES)
            outcome=locate.heal(self,archive,lost,None,cancel,remove=False,budget=budget);errors.extend(outcome['errors'])
            if outcome['exhausted']:state['healLimited']=True  # the rest are left as they are for the next check
            healed['updated']=outcome['updated'];absent=outcome['absent']
            if locate.mass_loss(len(absent),len(rows)):review=dict(lostCount=len(absent),activeCount=len(rows))
            elif absent:healed['removed']=self._missing_files(absent,lost,errors)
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
        # Each file at its own place; the record keeps where it is (location).
        self.index_changed(archive,[dict(path=str(p),relative=rel,location=str(Path(p).resolve())) for rel,p in changed],
                           cancel,progress,state,publish,errors,len(rows),None,'Обновяване на записаните метаданни')
        if cancel.is_set():raise InterruptedError()
        moved={}
        for row in materials:
            found=located(row)
            if found and (found[1].st_size,found[1].st_mtime_ns)!=(row['size'],row['mtime']):moved[str(found[0])]=row['relative']
        errors.extend(self.inspect_assets(archive,moved,cancel))
        with self.store.db() as db:
            missing=db.execute("SELECT relative,json_extract(meta,'$.missingFields') FROM files WHERE archive=? AND deleted=0 AND json_array_length(meta,'$.missingFields')>0",(archive,)).fetchall()
        if verify:self._verify_contents(archive,None,cancel,progress,errors,state)
        state.update(state='completed',complete=not errors,totalFiles=len(rows),scannedFiles=len(rows),errorCount=len(errors),missingMetadataFiles=len(missing),missingExamples=[dict(path=r[0],fields=json.loads(r[1])) for r in missing[:50]],savedUtc=dt.datetime.now(dt.timezone.utc).isoformat(),errors=errors[:50])
        if review:state.update(state='needsReview',problem='Липсват много файлове наведнъж. Нищо не е премахнато; провери диска или папките.',**review)
        publish(True)
        self.store.history('scan',archive=archive,changed=len(changed),files=len(rows),errors=errors,seconds=round(time.monotonic()-started,2))
        return dict(files=len(rows),read=len(changed),cached=len(rows)-len(changed),errors=errors,missingMetadataFiles=len(missing),missingExamples=state['missingExamples'],cacheFile=str(self.store.path),healed=healed,needsReview=bool(review),verified=state.get('verified',0),unchecked=state.get('unchecked',0),changed=state.get('changed',0))
    def query(self,filters=None,slim=False,*,local_paths=None):
        filters=filters or {};where=['f.deleted=0'];args=[]
        shared=[row['id'] for row in self.settings.value['archives'] if row.get('sharedSource')]
        if shared:
            where.append('f.archive NOT IN ('+','.join('?' for _ in shared)+')');args.extend(shared)
        # Files of other computers are not counted with the own ones: only when they are asked for.
        if not filters.get('archive') and filters.get('ids') is None:where.append('f.'+foreign.OWN)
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
        if local_paths is not None:
            where.append('f.relative IN (SELECT value FROM json_each(?))')
            args.append(json.dumps(list(local_paths)))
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
        if self.shared_sources and local_paths is None and filters.get('ids') is None:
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
    def duplicate(self,archive,source,fingerprint,db=None,table='files'):
        """A database hit is a candidate. Only bytes at a live path prove equality."""
        size=source.stat().st_size
        with contextlib.nullcontext(db) if db else self.store.db() as conn:
            rows=conn.execute(f"""SELECT id,relative,fingerprint FROM {table}
                WHERE archive=? AND deleted=0 AND size=? AND (fingerprint=? OR fingerprint IS NULL)
                ORDER BY fingerprint IS NULL""",(archive,size,fingerprint)).fetchall()
        prefix=None
        for row in rows:
            try:
                path=self.resolve(archive,row['relative'])
                if path.is_symlink() or path.stat().st_size!=size:continue
                if not row['fingerprint']:
                    if prefix is None:
                        with source.open('rb') as f:prefix=f.read(65536)
                    with path.open('rb') as f:
                        if f.read(65536)!=prefix:continue
                if digest(path)==fingerprint:return True
            except (OSError,ValueError):continue
        return False

    def packed_twin(self,source,archives,known,observed=None,db=None):
        """The compressed frame made of ``source``, or None. Its bytes are others, so it is looked for by the time
        of the exposure (without one, by its name) and proved by its pixels and header (Backend/Fits/packing.py).
        ``known`` keeps the list of each archive for the next file."""
        from Backend.Fits.packing import holds,packable
        if not packable(source.name):return None
        if observed is None:observed=metadata(source).get('observed')
        for archive in archives:
            if archive not in known:
                places=known[archive]={}
                with contextlib.nullcontext(db) if db else self.store.db() as conn:
                    for relative,when in conn.execute("SELECT relative,c_observed FROM files WHERE archive=? AND deleted=0 AND relative LIKE '%.fz'",(archive,)):
                        places.setdefault(when or relative.rpartition('/')[2][:-3],[]).append(relative)
            for relative in known[archive].get(observed or source.name,()):
                try:
                    path=self.resolve(archive,relative)
                    if holds(path,source):return path
                except (OSError,ValueError,IndexError):continue
        return None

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
        """An explicitly chosen mode becomes the archive's default (not for reference or shared archives).
        Without a backup the window itself proposes a copy, so nothing is remembered until there is one."""
        protection=getattr(self,'protection',None)
        if mode is None or protection and not protection.copied:return
        changed=False
        for row in self.settings.value['archives']:
            if row.get('id') not in archives or row.get('storage')=='reference' or row.get('sharedSource') or (self.shared_sources and self.shared_sources.get(row['id'])):continue
            if row.get('importDefault')!=mode:row['importDefault']=mode;changed=True
        if changed:self.settings.save()
    def recover_imports(self):
        """Finish the imports a stopped process left (Backend/Archive/journal.py): remove their
        temporary copies and record the copies they had already published. Returns
        dict(recorded, removed, problems)."""
        done=dict(recorded=0,removed=0,problems=[]);touched=set()
        for ident,entry in self.journal.left():
            with self.operation_lock:
                unresolved=[]
                for n,item in enumerate(entry.get('items',[])):
                    try:
                        target=self._journal_target(item)
                        if self._recover_copy(item,target):done['recorded']+=1;touched.add(item['archive'])
                        partial=target.with_name(f".astroarchive-{ident}-{int(item.get('partialIndex',n))}.partial")
                        if partial.exists():
                            if not Path(item['source']).is_file():
                                raise ValueError(f'Частично копие без оригинал: {partial}')
                            partial.unlink();done['removed']+=1
                    except (OSError,ValueError,KeyError) as error:
                        unresolved.append(dict(item,partialIndex=item.get('partialIndex',n)))
                        done['problems'].append(dict(path=item.get('source',''),problem=str(error)))
                self.journal.finish(ident,entry,unresolved)
        for archive in touched:self.browse.cache.pop(archive,None)
        if touched:self.events.emit('archive.changed');self.events.emit('archive.summary.changed')
        return done
    def verify_later(self):
        """Start, or wake, the background check of recorded copies (verify_copies)."""
        with self._verify_guard:
            if self._verifier is not None:self._verify_again=True;return
            self._verifier=threading.Thread(target=self._verify_loop,name='copy-verify',daemon=True)
            self._verifier.start()
    def wait_verified(self,timeout=None):
        """Wait for the background check; True when nothing is left to check."""
        thread=self._verifier
        if thread is not None:thread.join(timeout)
        return not self.journal.unverified()
    def _verify_loop(self):
        while True:
            for ident,entry in self.journal.unverified():
                try:self.verify_copies(ident,entry)
                except Exception as error:  # the journal stays: checked again at the next start
                    self.events.emit('action.problem',id='copy-verify',message=f'Проверката на копията не завърши: {error}')
            with self._verify_guard:
                if not self._verify_again:self._verifier=None;return
                self._verify_again=False
    def _journal_target(self,item):
        root=self.copy_root(item['archive']).resolve(strict=True)
        if root!=Path(item['root']):raise ValueError('Архивът е преместен. Провери дневника на вноса.')
        return within(root,Path(item['target']).relative_to(root),existing=False)

    def verify_copies(self,ident,entry):
        """Finish legacy deferred checks. Never replace a file changed since import."""
        from Core import storage_native
        remaining=[]
        for item in entry['items']:
            with self.operation_lock:
                try:
                    target=self._journal_target(item)
                    sha=item['sha256']
                    stat=target.stat()
                    if (stat.st_size,stat.st_mtime_ns)!=(item['size'],item['mtime']):
                        raise ValueError(f'Копието е променено: {target}')
                    result=storage_native.verify_many([dict(path=target,sha256=sha)],1)[0][0]
                    if result.get('same'):continue
                    if 'error' in result:raise OSError(result['error'])
                    source=Path(item['source'])
                    if source.is_symlink() or digest(source)!=sha:raise ValueError('Оригиналът е променен.')
                    relative=target.relative_to(item['root']).as_posix()
                    with self.store.db() as db:
                        row=db.execute('SELECT id,meta FROM files WHERE archive=? AND relative=? AND fingerprint=? AND deleted=0',
                                       (item['archive'],relative,sha)).fetchone()
                    if not row:raise ValueError('Няма съвпадащ запис за копието.')
                    self.require_unlocked([row['id']])
                    # Keep both versions even if a different file appeared during repair.
                    saved=target.with_name('.recovery-'+uuid.uuid4().hex+'.damaged')
                    target.rename(saved)
                    try:
                        if digest(saved)!=result['sha256']:raise ValueError('Файлът се промени по време на проверката.')
                        copied=storage_native.copy_many([dict(source=source,target=target,root=item['root'],sha256=sha)],1)[0][0]
                        if 'error' in copied:raise OSError(copied['error'])
                        if Path(copied['target'])!=target:raise FileExistsError('Целта е заета.')
                    except BaseException:
                        if not target.exists():saved.rename(target)
                        raise
                    meta=dict(json.loads(row['meta']),size=copied['size'],mtime=copied['mtime'])
                    self.put(item['archive'],target,meta,fingerprint=sha)
                    self.browse.cache.pop(item['archive'],None)
                    self.events.emit('plans.notify',id='copy-verify',kind='notice',text=f'Възстановено копие: {target}. Предишни данни: {saved}')
                    self.events.emit('archive.changed')
                except (OSError,ValueError,KeyError) as error:
                    remaining.append(item)
                    self.events.emit('action.problem',id='copy-verify',message=f'Копието не е проверено: {error}')
        self.journal.finish(ident,entry,remaining)

    @staticmethod
    def _import_side(target,extra,meta):
        side=companion_path(target)
        if side.exists():
            if side.is_symlink() or read_json(side,None)!=extra:raise FileExistsError(f'Различни метаданни: {side}')
        else:
            with side.open('x',encoding='utf8') as stream:
                json.dump(extra,stream,ensure_ascii=False);stream.flush();os.fsync(stream.fileno())
        meta['companionMtime']=side.stat().st_mtime_ns

    def _recover_copy(self,item,target):
        """Only adopt provable bytes. Recovery never removes an apparent duplicate."""
        archive=item['archive'];source=Path(item['source'])
        if not target.exists():
            if not source.is_file():raise ValueError(f'Недостъпни оригинал и копие: {target}')
            return False
        expected=item.get('sha256')
        if not expected and source.is_file() and not source.is_symlink():expected=digest(source)
        if not expected:raise ValueError(f'Липсва еталон за проверка: {target}')
        stat=target.stat()
        if stat.st_size!=item['meta'].get('size') or digest(target)!=expected:
            raise ValueError(f'Непотвърдено копие: {target}')
        relative=target.relative_to(item['root']).as_posix()
        with self.store.db() as db:
            row=db.execute('SELECT fingerprint FROM files WHERE archive=? AND relative=? AND deleted=0',(archive,relative)).fetchone()
            if row and row[0]==expected:return False
            if row and row[0]:raise ValueError(f'Друг запис на мястото на копието: {target}')
            twin=db.execute('SELECT relative FROM files WHERE archive=? AND fingerprint=? AND deleted=0',(archive,expected)).fetchone()
        if twin:raise ValueError(f'Възможен дубликат, копието е запазено за преглед: {target}')
        m=dict(item['meta'],size=stat.st_size,mtime=stat.st_mtime_ns)
        if item.get('extra'):self._import_side(target,item['extra'],m)
        self.put(archive,target,m,fingerprint=expected)
        return True
    RESERVE=256*1024**2  # left free on an archive's disk, for the catalogue and the system
    def check_space(self,group):
        """Room for a group of planned copies on every disk they go to, before the first byte."""
        need={};disks={}  # a group has few roots: each resolved once
        for plan in group:
            root=str(plan['root'])
            if root not in disks:disks[root]=os.path.splitdrive(str(Path(root).resolve()))[0].upper() or root
            need.setdefault(disks[root],[plan['root'],0])[1]+=int(plan['meta'].get('size') or 0)
        for root,size in need.values():
            free=shutil.disk_usage(root).free
            if size+self.RESERVE>free:
                raise OSError(f'Няма достатъчно място на диска на архива ({root}): нужни {size/1e9:.2f} GB, '
                              f'свободни {max(0,free-self.RESERVE)/1e9:.2f} GB. Внесеното дотук остава; останалото не е пипнато.')
    def check_import_space(self,archive,paths):
        """Before an import into one archive: all of it must fit on its disk."""
        if self.is_reference(archive) or (self.shared_sources and self.shared_sources.get(archive)):return
        try:root=self.copy_root(archive)
        except (OSError,ValueError):return  # the import reports the archive itself
        size=0
        for path in paths:
            with contextlib.suppress(OSError):size+=os.stat(path).st_size
        free=shutil.disk_usage(root).free
        if size+self.RESERVE>free:
            raise ValueError(f'Няма достатъчно място на диска на архива ({root}): нужни {size/1e9:.2f} GB, '
                             f'свободни {max(0,free-self.RESERVE)/1e9:.2f} GB. Нищо не е внесено.')
    def move_originals(self,originals,errors,copies=None,progress=None):
        """Send verified, recorded originals (path -> hash of the archive copy) to the trash.
        ``copies`` maps each original to its archive copy, which is hashed again before
        the original is removed. The reference records are
        read again here, once, since the import may have changed them. Problems are per file;
        such originals stay in place."""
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
    def import_files(self,paths,cancel,progress,forced_archive=None,context=None,tags=None,mode=None,placements=None,checkpoint=None,gather=False):
        """``gather``: a dark, flat or bias meant for an ordinary archive goes to the one for calibration, if there is one,
        unless its place was chosen by hand. Without ``forced_archive`` it always does."""
        from Backend.Archive import calibration,tags as tag_model
        from Core import storage_native
        from Backend.Archive.structure import clean_manual
        placements={str(Path(k)):v for k,v in (placements or {}).items()}
        if mode not in (None,'copy','move'):raise ValueError('Непознат начин на внасяне: избери копиране или преместване.')
        originals={};copies={};reached=set();referenced=None;outgoing={}
        imported=[];duplicates=[];errors=[];context=context or {};tags={str(Path(k)):v for k,v in (tags or {}).items()};touched=set();shared_touched=set();verified_sources={}
        sources={row['id']:row.get('sharedSource') for row in self.settings.value['archives']}
        batch=ImportBatch(self,self.put_many,imported,errors,touched,originals,copies,1 if checkpoint else 500)
        library=calibration.home(self.settings.value['archives'])
        ordinary={a['id'] for a in calibration.own(self.settings.value['archives'])} if gather and not checkpoint else set()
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
        # The copies of a group, made by Storage.dll (Rust/Storage/src/copy.rs) on several threads:
        # each source compared with the recorded hash, read back and published without
        # replacing anything; then their records. A planned file not copied yet left nothing behind.
        planned=[];planned_size=0;planned_fingerprints=set();reserved=set();real_roots={};copy_roots={};packed={}
        listings={}  # target folder -> names in it (casefolded), read once per group
        def taken(candidate):
            folder=str(candidate.parent).casefold()
            if folder not in listings:
                try:listings[folder]={entry.name.casefold() for entry in os.scandir(candidate.parent)}
                except OSError:listings[folder]=set()  # not made yet
            return candidate.name.casefold() in listings[folder]
        def reserve(target):
            """free_name, also free of the names planned for this group. A name taken after the
            folder was read is still never replaced: Storage.dll then takes the next free one."""
            candidate,number=target,1
            while str(candidate).casefold() in reserved or taken(candidate) or taken(companion_path(candidate)):
                number+=1;candidate=numbered(target,number)
            reserved.add(str(candidate).casefold());return candidate
        def place(group):
            """The paths of a group in its archives, all at once (Storage.dll, structure.rs; Python
            where Rust leaves a file to it), each free of the names taken and planned."""
            kept=[]
            for archive in dict.fromkeys(p['archive'] for p in group):
                members=[p for p in group if p['archive']==archive]
                layout=schema(self.settings,archive)
                try:found=storage_native.destinations(layout,[(p['meta'],p['source'].name) for p in members])
                except Exception:found=[None]*len(members)
                for plan,path in zip(members,found):
                    try:
                        relative=Path(path) if path is not None else destination(self.settings,archive,plan['meta'],plan['source'].name,layout)
                        if relative.is_absolute() or '..' in relative.parts or ':' in str(relative):raise ValueError('Път извън разрешената папка.')
                        plan['target']=reserve(plan['root']/relative)
                    except Exception as error:  # as the planning loop: the file is reported, the others go on
                        errors.append(dict(path=str(plan['source']),problem=str(error)));continue
                    kept.append(plan)
            order={id(p):n for n,p in enumerate(group)}
            return sorted(kept,key=lambda p:order[id(p)])
        def copy_group():
            nonlocal planned_size
            if not planned:return
            group=place(planned);planned.clear();planned_size=0
            if not group:return
            for ident in {plan['archive'] for plan in group}:
                if self.copy_root(ident)!=copy_roots[ident]:raise ValueError('Архивът е преместен по време на вноса.')
            self.check_space(group)
            workers=self.settings.value['workers']
            if hasattr(cancel,'width'):workers=max(1,cancel.width(workers,group[0]['root']))
            journal=self.journal.open([dict(archive=p['archive'],root=str(p['root']),source=str(p['source']),target=str(p['target']),
                                            sha256=p['sha256'],meta=p['meta'],extra=p['extra']) for p in group])
            results,stopped=storage_native.copy_many(group,workers,cancel,journal=journal)
            reserved.clear();planned_fingerprints.clear();listings.clear()
            before=len(errors)
            record_group(group,results)
            batch.flush()
            if len(errors)==before:self.journal.close(journal)
            if stopped:raise InterruptedError()
        def record_group(group,results):
            nonlocal copied
            for plan,result in zip(group,results):
                if result is None:continue  # not reached before the stop: nothing was written
                source,m=plan['source'],plan['meta']
                if 'error' in result:errors.append(dict(path=str(source),problem=result['error']));continue
                target=Path(result['target']);sha=result['sha256']
                try:
                    m.update(size=result['size'],mtime=result['mtime'])
                    if plan['extra']:
                        self._import_side(target,plan['extra'],m)
                except OSError as error:
                    errors.append(dict(path=str(source),problem=str(error)));continue
                batch.add(plan['archive'],(target,m,None,sha,None),source,target,plan['moving'])
                copied+=result['size']
        if forced_archive and not checkpoint:self.check_import_space(forced_archive,paths)
        # Headers and SHA-256 are read ahead in parallel; copies and records follow in the given order.
        # Every journal needs an independent fingerprint even if the source goes offline.
        def read_ahead(source):
            try:
                if source.suffix.lower() not in IMAGES or source.is_symlink():raise ValueError('Неподдържан файл.')
                meta=metadata(source)
                side=companion_path(source)  # its metadata file, read here on the worker too
                companion=read_json(side,{}) if side.exists() else {}
                return dict(meta=meta,fingerprint=digest(source),companion=companion)
            except Exception as error:return dict(error=str(error))
        with self.store.db() as lookup,contextlib.closing(Ahead(in_order(read_ahead,[Path(p) for p in paths],self.settings.value['workers'],cancel),512)) as ahead:
            try:
                for index,(source,ready) in enumerate(ahead,1):
                    if cancel.is_set():raise InterruptedError()
                    if len(planned)>=256 or planned_size>=2*1024**3:copy_group()
                    try:
                        if 'error' in ready:raise ValueError(ready['error'])
                        m=ready['meta'];fingerprint=ready['fingerprint']
                        found=calibration.kind_of(m,source.name,source.parts[:-1]) if library else None
                        gathered=found and str(source) not in placements and (forced_archive in ordinary or not forced_archive)
                        if forced_archive==library and library and not found:raise ValueError('В този архив влизат само dark, flat и bias.')
                        archive=library if gathered else forced_archive or archive_for(self.settings.value['archives'],m['kind'])
                        told=archive==library and m['kind']!=found  # the header is silent: what the name says is kept beside the file
                        if told:m['kind']=found
                        reached.update(filter(None,(archive,forced_archive)))
                        self.check_format(archive,source)
                        if foreign.is_foreign(archive):outgoing.setdefault(archive,[]).append((source,m));continue
                        if self.shared_sources and (sources.get(archive) or self.shared_sources.get(archive)):
                            remote_ids,duplicate=self.shared_sources.import_file(archive,source,fingerprint,context,sources.get(archive))
                            imported.extend(remote_ids)
                            if remote_ids:
                                shared_touched.add(archive)
                                if not duplicate:copied += m.get('size', 0)
                            verified_sources[str(source)]=fingerprint
                            if duplicate:duplicates.append(str(source))
                            continue
                        reference=self.is_reference(archive)
                        # The folder of an archive is found once per import (root() resolves it on the disk).
                        if not reference and archive not in copy_roots:copy_roots[archive]=self.copy_root(archive)
                        root=None if reference else copy_roots[archive]
                        if reference:self.refuse_reference_source(source)
                        moving=self.import_mode(archive,mode)=='move'
                        if moving:
                            if referenced is None:referenced=self.source_cleanup.referenced()  # read once for the batch, not per file
                            self.source_cleanup.refuse(source,referenced)
                        with self.operation_lock:
                            if (batch.seen(archive,fingerprint) or (archive,fingerprint) in planned_fingerprints or self.duplicate(archive,source,fingerprint,lookup)
                                or self.packed_twin(source,[archive],packed,m.get('observed'),lookup)
                                or gathered and forced_archive and (self.duplicate(forced_archive,source,fingerprint,lookup) or self.packed_twin(source,[forced_archive],packed,m.get('observed'),lookup))):
                                duplicates.append(str(source));continue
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
                            extra=ready['companion']
                            if not isinstance(extra,dict):raise ValueError('Невалидни придружаващи метаданни.')
                            if source.suffix.lower() not in FITS:extra.setdefault('created',m.get('created'))
                            if context:extra.update({k:m[k] for k in ('object','telescope','night','sourceFiles','sourceNights','kind','provenanceOverride','sourceStackCount','telescopes','sourceStacks','combination','processing') if k in m})
                            if told:extra['kind']=found
                            if file_tag:extra['tag']=file_tag
                            if chosen:extra['manual']=chosen;extra['manualSort']=True
                            if not checkpoint:
                                if root not in real_roots:real_roots[root]=root.resolve(strict=True)
                                planned.append(dict(archive=archive,root=real_roots[root],source=source,target=None,sha256=fingerprint,meta=m,extra=extra,moving=moving))
                                planned_size+=m['size'];planned_fingerprints.add((archive,fingerprint))
                                continue
                            target=root/destination(self.settings,archive,m,source.name)
                            target=within(root,target.relative_to(root).as_posix(),existing=False)
                            target.parent.mkdir(parents=True,exist_ok=True)
                            target=reserve(target)
                            target=checkpoint(source,target,fingerprint)
                            m.update(size=target.stat().st_size,mtime=target.stat().st_mtime_ns)
                            if extra:
                                self._import_side(target,extra,m)
                            batch.add(archive,(target,m,None,fingerprint,None),source,target,moving)
                            copied+=m['size']
                    except Exception as error:errors.append(dict(path=str(source),problem=str(error)))
                    finally:
                        if report:
                            processed += ready.get('meta', {}).get('size', 0)
                            report(started=started, copied=copied, processed=processed, done=index, total=total)
                        phase=f'Внасяне с проверка за дубликати · {index}/{total}' if index<total else 'Записване в каталога'
                        progress(first_share*index//total,100,phase)
                copy_group()
            finally:batch.flush()  # copies already made keep their records when the import is cancelled
        for archive,files in outgoing.items():self.foreign.send(archive,files,context,cancel,progress,imported,duplicates,errors)
        for archive in shared_touched:
            try:self.shared_sources.refresh(archive)
            except (OSError,ValueError):pass # The host already acknowledged the import.
        verifying = time.monotonic()
        if originals:
            if report:
                report(started=started, copied=copied, verifying=verifying, done=0, total=len(originals))
            progress(50,100,'Подготовка за преместване на оригиналите')
        if originals:
            for ident in copy_roots:self._check_archive(ident,copy_roots[ident])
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
                            if batch.seen(archive,fingerprint) or self.duplicate(archive,source,fingerprint,lookup,'assets'):duplicates.append(str(source));continue
                            image_meta=dict(meta,kind='frame',headers={})
                            if reference:
                                rel=self.free_relative('assets',archive,(destination(self.settings,archive,image_meta,source.name).parent/'Материали'/component(source.name)).as_posix(),batch.taken(archive))
                                stat=source.stat();meta.update(size=stat.st_size,mtime=stat.st_mtime_ns,sourceName=source.name,location=str(source.resolve()))
                                batch.add(archive,(source,meta,None,fingerprint,rel),source);continue
                            folder=root/destination(self.settings,archive,image_meta,source.name).parent/'Материали'
                            target=folder/component(source.name)
                            target=free_name(target)
                            target=within(root,target.relative_to(root).as_posix(),existing=False)
                            if checkpoint:
                                folder.mkdir(parents=True,exist_ok=True)
                                target=checkpoint(source,target,fingerprint)
                            else:
                                from Core.storage_native import copy_many
                                results,stopped=copy_many([dict(source=source,target=target,root=root,sha256=fingerprint)],1,cancel)
                                if stopped and not results[0]:raise InterruptedError()
                                result=results[0]
                                if 'error' in result:raise OSError(result['error'])
                                target=Path(result['target'])
                            stat=target.stat();meta.update(size=stat.st_size,mtime=stat.st_mtime_ns,sourceName=source.name)
                            batch.add(archive,(target,meta,None,fingerprint,None),source,target,moving)
                    except Exception as error:errors.append(dict(path=str(source),problem=str(error)))
                    finally:progress(index,len(items),'Внасяне на материалите')
            finally:batch.flush()  # copies already made keep their records when the import is cancelled
        if originals:
            for ident in reached:
                if not self.is_reference(ident):self.copy_root(ident)
        moved=self.move_originals(originals,errors,copies)
        self.remember_mode(reached,mode)
        if imported:self.events.emit('archive.changed')
        self.store.history('import.assets',imported=imported,duplicates=duplicates,errors=errors,moved=moved)
        return dict(imported=imported,duplicates=duplicates,errors=errors,moved=moved)
    def archived_path(self,fingerprint,outside=None,owned=False):
        outside=Path(outside).resolve() if outside is not None else None
        with self.store.db() as db:
            for table in ('files','assets'):
                for row in db.execute(f'SELECT archive,relative,size FROM {table} WHERE deleted=0 AND fingerprint=?',(fingerprint,)):
                    try:
                        if owned:
                            if self.is_reference(row['archive']):continue
                            self.copy_root(row['archive'])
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
        if decision not in ('approved','excluded','review',None):raise ValueError('Невалидно решение.')
        ids=list(dict.fromkeys(ids))
        if any(ident.startswith('shared-') for ident in ids):raise ValueError('Споделените кадри се оценяват от хоста.')
        keys=json.dumps(ids)
        with self.operation_lock,self.store.db() as db:
            count=db.execute('SELECT count(*) FROM files WHERE deleted=0 AND id IN (SELECT value FROM json_each(?))',(keys,)).fetchone()[0]
            if count!=len(ids):raise FileNotFoundError('Липсва кадър от избора.')
            if decision is None:
                db.execute('DELETE FROM decisions WHERE file IN (SELECT value FROM json_each(?))',(keys,))
            else:
                db.execute('INSERT OR REPLACE INTO decisions SELECT value,?,? FROM json_each(?)',(decision,time.time(),keys))
        return dict(updated=count)
    @contextlib.contextmanager
    def _pause_scan(self,archive):
        lock=self.scan_locks.setdefault(archive,threading.Lock())
        if not lock.acquire(False):raise ValueError('Този архив се обновява. Изчакай проверката.')
        try:yield
        finally:lock.release()

    def decisions(self,ids):
        with self.store.db() as db:
            return dict(db.execute('SELECT file,decision FROM decisions WHERE file IN (SELECT value FROM json_each(?))',(json.dumps(list(ids)),)).fetchall())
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

    def material(self,archive,relative):
        """The record of a file that is not an image; for a kind the archive does not record, a new one."""
        with self.store.db() as db:row=db.execute('SELECT id,meta,fingerprint FROM assets WHERE archive=? AND relative=? AND deleted=0',(archive,relative)).fetchone()
        return dict(id=row['id'] if row else uuid.uuid4().hex,archive=archive,relative=relative,meta=json.loads(row['meta']) if row else {},material=True,indexed=bool(row),fingerprint=row['fingerprint'] if row else None)

    @staticmethod
    def free_places(db,archive,relatives):
        """Deleted records give their places to new files. The id stays, with the decision and the groups
        tied to it, and restore() puts the record back in its place."""
        for table in ('files','assets'):
            db.execute(f"UPDATE {table} SET relative='.astroarchive-retired/'||id WHERE archive=? AND relative IN (SELECT value FROM json_each(?)) AND deleted=1",(archive,json.dumps(relatives)))

    @staticmethod
    def _set_deleted(db,row,deleted):
        db.execute(f"UPDATE {'assets' if row.get('material') else 'files'} SET deleted=? WHERE id=?",(deleted,row['id']))

    def remove_empty(self,archive,folders):
        """Remove those of the folders (a parent before what is in it) that are empty. Returns the removed ones."""
        root,removed=self.root(archive) if folders else None,[]
        for folder in reversed(folders):
            with contextlib.suppress(OSError):within(root,folder).rmdir();removed.insert(0,folder)
        if removed:self.browse.cache.pop(archive,None);self.events.emit('archive.changed')
        return removed
    def make_folders(self,archive,folders):
        for folder in folders:within(self.root(archive),folder,existing=False).mkdir(parents=True,exist_ok=True)
        if folders:self.browse.cache.pop(archive,None);self.events.emit('archive.changed')

    def trash(self,ids,confirmed=False,cancel=None,progress=None,materials=(),result=None):
        """Images by id, and other files as (archive, relative) in ``materials``. ``result`` gets each record as it is made."""
        from Core.native import group_request
        ids = list(dict.fromkeys(ids))
        group_request(self.settings.core,trash=dict(action='trash',confirmed=confirmed,locked=bool(self.locked_files(ids))))
        if any(ident.startswith('shared-') for ident in ids):
            raise ValueError('Споделените оригинали се преместват в кошчето от хоста.')
        with self.store.db() as db:
            for (archive,) in db.execute('SELECT DISTINCT archive FROM files WHERE id IN (SELECT value FROM json_each(?))',(json.dumps(ids),)).fetchall():self.require_own(archive)
        for archive,_ in materials:self.require_own(archive)
        result=[] if result is None else result;folder=self.store.folder/'Trash';folder.mkdir(exist_ok=True)
        total=len(ids)+len(materials)
        if protection:=getattr(self,'protection',None):
            protection.guard_selection(ids,materials)
        for index,item in enumerate((*ids,*materials),1):
            if cancel is not None and cancel.is_set():
                if result:self.events.emit('archive.changed')
                raise InterruptedError('Преместването в кошчето е спряно.')
            with self.operation_lock,contextlib.ExitStack() as locks:
                if isinstance(item,str):
                    self.require_unlocked([item]);row=self.record(item)
                else:row=self.material(*item)
                locks.enter_context(self._pause_scan(row['archive']))
                if not self.is_reference(row['archive']):self.copy_root(row['archive'])
                source=self.resolve(row['archive'],row['relative']);original_hash=digest(source);entry=uuid.uuid4().hex
                if row.get('material'):row['size']=source.stat().st_size
                if row.get('fingerprint') and row['fingerprint']!=original_hash:
                    raise ValueError('Съдържанието на кадъра е променено. Провери архива преди изтриване.')
                side=companion_path(source)
                manifest=dict(id=entry,file=row,hash=original_hash,originalName=source.name,created=time.time(),
                              sideHash=digest(side) if side.exists() else None,**(dict(kind='material') if row.get('material') else {}))
                if self._trash_in_place(row,source,side,manifest):
                    result.append(entry);self.browse.cache.pop(row['archive'],None)
                    if progress is not None:progress(index,total,'Преместване на изображения в кошчето')
                    continue
                # Р1 (а), the fallback: a ZIP in Data/Trash (another disk, a reference archive).
                target=folder/(entry+'.zip');temporary=target.with_suffix('.partial');manifest['zip']=target.name
                with zipfile.ZipFile(temporary,'x',zipfile.ZIP_DEFLATED,compresslevel=3,allowZip64=True) as archive:
                    archive.write(source,'image'+source.suffix)
                    if side.exists():archive.write(side,'metadata.json')
                with temporary.open('r+b') as stream:os.fsync(stream.fileno())
                zip_hash=digest(temporary)
                with zipfile.ZipFile(temporary) as archive:
                    # Reading each member to EOF verifies its ZIP CRC as well.
                    if archive.namelist()!=['image'+source.suffix]+(['metadata.json'] if manifest['sideHash'] else []):
                        raise OSError('Списъкът с файлове в кошчето се промени.')
                    if manifest['sideHash']:
                        with archive.open('metadata.json') as metadata:
                            if hashlib.file_digest(metadata,'sha256').hexdigest()!=manifest['sideHash']:
                                raise OSError('Метаданните са променени. Оригиналът е запазен.')
                    with archive.open(archive.namelist()[0]) as stream:
                        if hashlib.file_digest(stream, 'sha256').hexdigest() != original_hash:
                            raise OSError('Кошчето не съвпада с оригинала.')
                os.rename(temporary,target)
                with self.store.db() as db:db.execute('INSERT INTO trash VALUES(?,?,?)',(entry,json.dumps(manifest,ensure_ascii=False),'staged'))
                from Core.storage_native import remove_verified
                if (digest(side) if side.exists() else None)!=manifest['sideHash']:
                    raise OSError('Метаданните са променени. Оригиналът е запазен.')
                remove_verified(source,target,original_hash,zip_sha256=zip_hash)
                if manifest['sideHash']:remove_verified(side,target,manifest['sideHash'],zip_sha256=zip_hash)
                with self.store.db() as db:
                    self._set_deleted(db,row,1);db.execute("UPDATE trash SET state='trashed' WHERE id=?",(entry,))
                result.append(entry)
                self.browse.cache.pop(row['archive'],None)
            if progress is not None:progress(index,total,'Преместване на изображения в кошчето')
        self.events.emit('archive.changed');return dict(trashed=result)

    TRASH_FOLDER='.astroarchive-trash'  # hidden, at the archive's root; scans skip dot folders
    def _trash_in_place(self,row,source,side,manifest):
        """Р1 (б): the file is renamed into the archive's own hidden trash folder, on the same disk,
        so nothing is copied. The journal row is written before the first rename. Returns False,
        having changed nothing, where that cannot be done (reference archive, another disk)."""
        from Core import storage_native
        if self.is_reference(row['archive']):return False
        root=self.root(row['archive']);folder=self.TRASH_FOLDER+'/'+manifest['id']
        suffix=source.suffix if re.fullmatch(r'\.[0-9A-Za-z]{1,16}',source.suffix) else ''  # the names _trash_image takes
        image=within(root,folder+'/image'+suffix,existing=False);stored_side=image.with_name('metadata.json')
        manifest.update(storage='folder',archive=row['archive'],folder=folder,image=image.name)
        before=source.stat()
        with self.store.db() as db:db.execute('INSERT INTO trash VALUES(?,?,?)',(manifest['id'],json.dumps(manifest,ensure_ascii=False),'staged'))
        try:
            refused=storage_native.move(source,image,hide_parent=True)
        except BaseException:
            if source.exists() and not image.exists():  # not moved: nothing for the journal to keep
                with self.store.db() as db:db.execute('DELETE FROM trash WHERE id=?',(manifest['id'],))
            raise
        if refused:
            with self.store.db() as db:db.execute('DELETE FROM trash WHERE id=?',(manifest['id'],))
            for key in ('storage','archive','folder','image'):manifest.pop(key,None)  # the ZIP entry must not point here
            return False
        try:
            after=image.stat()
            if (after.st_size,after.st_mtime_ns)!=(before.st_size,before.st_mtime_ns):
                manifest['hash']=digest(image)  # written to between the hash and the rename: keep what is stored
            if manifest['sideHash']:
                if storage_native.move(side,stored_side):raise OSError('Метаданните не могат да се преместят в кошчето.')
                manifest['sideHash']=digest(stored_side)
        except BaseException:
            # Put back both files. Only when both are at their places again the journal row goes:
            # otherwise it keeps what is still in the trash findable and restorable.
            back=True
            for stored,original in ((stored_side,side),(image,source)):
                if stored.exists():
                    try:back=storage_native.move(stored,original) is None and back
                    except OSError:back=False
            if back:
                with self.store.db() as db:db.execute('DELETE FROM trash WHERE id=?',(manifest['id'],))
            else:
                with self.store.db() as db:  # what is in the trash now, so a restore finds and checks it
                    db.execute('UPDATE trash SET manifest=? WHERE id=?',(json.dumps(manifest,ensure_ascii=False),manifest['id']))
            raise
        with self.store.db() as db:
            self._set_deleted(db,row,1)
            db.execute("UPDATE trash SET state='trashed',manifest=? WHERE id=?",(json.dumps(manifest,ensure_ascii=False),manifest['id']))
        return True

    def _trash_folder(self,manifest,purging=False):
        """The folder of an entry kept in its archive (Р1 б): exactly <archive>/.astroarchive-trash/<its
        own id>, never another entry's folder, never anything outside, never through a link.
        ``purging`` gives the name the folder has while it is being deleted."""
        ident=str(manifest.get('id') or '');archive=manifest.get('archive')
        if (not re.fullmatch('[0-9a-f]{32}',ident) or manifest.get('folder')!=self.TRASH_FOLDER+'/'+ident
                or not archive or archive!=(manifest.get('file') or {}).get('archive')):
            raise ValueError('Невалиден запис в кошчето.')
        root=self.copy_root(archive);trash=within(root,self.TRASH_FOLDER,existing=False)
        folder=trash/(('purge-' if purging else '')+ident)
        for path in (trash,folder):
            if path.is_symlink() or path.is_junction():raise ValueError('Невалиден запис в кошчето.')
        return folder

    @staticmethod
    def _trash_image(manifest,folder):
        """The stored image of an entry: a plain name in its own folder, never a path."""
        name=str(manifest.get('image') or '')
        if not re.fullmatch(r'image(\.[0-9A-Za-z]{1,16})?',name):raise ValueError('Невалиден запис в кошчето.')
        return folder/name

    def trash_list(self,entry=None):
        with self.store.db() as db:
            rows = db.execute('SELECT * FROM trash') if entry is None else db.execute('SELECT * FROM trash WHERE id=?',(entry,))
            # The row's key is the entry's id: an id written in the manifest never names another entry.
            return [dict(json.loads(r['manifest']),id=r['id'],state=r['state']) for r in rows]

    def trash_summary(self):
        with self.store.db() as db:
            return [dict(row) for row in db.execute("""SELECT id,state,json_extract(manifest,'$.kind') AS kind,
                json_extract(manifest,'$.originalName') AS name,json_extract(manifest,'$.created') AS created,
                json_extract(manifest,'$.file.relative') AS path,json_extract(manifest,'$.file.size') AS size,
                coalesce(json_array_length(manifest,'$.items'),1) AS itemCount FROM trash""")]
    def restore(self,entry):
        with self.operation_lock,contextlib.ExitStack() as locks:
            if not entry:raise ValueError('Избери запис в кошчето.')
            manifest=next(iter(self.trash_list(entry)),None)
            if not manifest:raise ValueError('Непознат запис в кошчето.')
            if manifest.get('kind')=='source':return self.source_cleanup.restore(manifest)
            row=manifest['file'];reference=self.is_reference(row['archive'])
            locks.enter_context(self._pause_scan(row['archive']))
            if reference:
                location=row['meta'].get('location')
                if not location:raise ValueError('Липсва мястото на оригинала.')
                target=Path(location)
            else:root=self.copy_root(row['archive']);target=within(root,row['relative'],existing=False)
            target.parent.mkdir(parents=True,exist_ok=True)
            in_place=manifest.get('storage')=='folder'
            if manifest['state']=='purging':raise ValueError('Записът се изтрива окончателно. Изпразни кошчето, за да завърши.')
            archive_path=self._trash_folder(manifest) if in_place else within(self.store.folder/'Trash',manifest['zip'])
            state = manifest.pop('state')
            side = companion_path(target)
            # The original of a compressed frame (Backend/Archive/packing.py) comes back in place of the copy.
            with self.store.db() as db:packed=None if row.get('material') else db.execute('SELECT relative,size,mtime,fingerprint,meta FROM files WHERE id=? AND deleted=0',(row['id'],)).fetchone()
            if state=='trashed' and packed and not manifest.get('packed'):raise ValueError('Кадърът вече е в архива.')
            if not manifest.get('packed') or (packed and packed['relative']==row['relative']):packed=None
            if packed:  # the file itself is checked: the record learns of a change only with the next scan
                packed_path=within(root,packed['relative'],existing=False);packed_side=companion_path(packed_path)
                if packed_path.exists() and digest(packed_path)!=manifest['packed']:
                    raise ValueError('Компресираното копие е променено. Премести го в кошчето, за да върнеш оригинала.')
            if state=='trashed' and (target.exists() or side.exists()):
                raise FileExistsError('На старото място вече има файл или метаданни. Няма да ги заменя.')
            if manifest.get('restorePath',str(target))!=str(target):
                raise ValueError('Архивът е преместен след започване на възстановяването.')
            if in_place:self._restore_in_place(entry,manifest,archive_path,target,side)
            else:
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
            meta=dict(json.loads(packed['meta']) if packed else row['meta'],size=target.stat().st_size,mtime=target.stat().st_mtime_ns)
            if packed and packed_side.exists():os.replace(packed_side,side)  # it began as a copy and may be newer
            side=companion_path(target);meta['companionMtime']=side.stat().st_mtime_ns if side.exists() else 0
            relative=row['relative']
            table='assets' if row.get('material') else 'files'
            with self.store.db() as db:
                params=(row['archive'],relative,row['id'])
                taken=db.execute(f'SELECT 1 FROM {table} WHERE archive=? AND relative=? AND id!=? AND deleted=0',params).fetchone()
                if taken:
                    if not reference:raise FileExistsError('Друг запис заема старото място.')
                    relative=self.free_relative(table,row['archive'],relative)
                else:
                    db.execute(f"UPDATE {table} SET relative='.astroarchive-retired/'||id WHERE archive=? AND relative=? AND id!=? AND deleted=1",params)
                restored=db.execute(f'UPDATE {table} SET relative=?, size=?,mtime=?,meta=?,fingerprint=?,deleted=0 WHERE id=? AND archive=? AND (deleted=1 OR (relative=? AND (fingerprint IS NULL OR fingerprint=?)) OR relative=?)',
                    (relative,meta['size'],meta['mtime'],json.dumps(meta,ensure_ascii=False),manifest['hash'],row['id'],row['archive'],relative,manifest['hash'],packed['relative'] if packed else relative+'/'))
                if restored.rowcount!=1 and not (row.get('material') and not row.get('indexed',True)):raise ValueError('Липсва оригиналният запис за възстановяване.')
                if packed:
                    from Backend.Archive.packing import carry_measurements
                    carry_measurements(db,row['id'],(packed['size'],packed['mtime']),(meta['size'],meta['mtime']))
                db.execute('DELETE FROM trash WHERE id=?',(entry,))
            if packed:packed_path.unlink(missing_ok=True)
            if in_place:
                with contextlib.suppress(OSError):archive_path.rmdir()  # empty by now; anything else stays
            else:archive_path.unlink()
            self.browse.cache.pop(row['archive'],None);self.events.emit('archive.changed');return dict(restored=True)
    def empty_trash(self,confirmed=False,entry=None):
        from Core.native import group_request
        if confirmed is not True:raise ValueError('Необходимо е отделно потвърждение за окончателно изтриване.')
        count=0
        with self.operation_lock:
            if isinstance(entry, list):
                selected = set(entry)
                entries = [m for m in self.trash_list() if m['id'] in selected]
                if len(entries) != len(selected):
                    raise ValueError('Кошчето е променено. Избери файловете отново.')
            else:
                entries = self.trash_list(entry)
            if protection:=getattr(self,'protection',None):
                protection.guard_purge(entries)
            for m in entries:
                # A purge already confirmed and begun ('purging') is finished by the next one.
                if m['state'] not in ('trashed','purging') and entry is None:continue
                group_request(self.settings.core,trash=dict(action='purge',state='trashed' if m['state']=='purging' else m['state'],confirmed=confirmed))
                if m.get('kind')=='source':self.source_cleanup.empty(m)
                elif m.get('storage')=='folder':
                    # An unfinished entry may hold the only copy while the record is still active.
                    if m['state'] not in ('trashed','purging'):raise ValueError('Записът в кошчето не е завършен. Първо го възстанови.')
                    try:
                        if not self._purge_folder(m):continue
                    except (OSError,ValueError):
                        if entry is not None:raise
                        continue  # its archive is not connected now, or a file is open: the entry waits
                    count+=1;continue
                else:within(self.store.folder/'Trash',m['zip']).unlink(missing_ok=True)
                with self.store.db() as db:db.execute('DELETE FROM trash WHERE id=?',(m['id'],))
                count+=1
        return dict(deleted=count)

    def _purge_folder(self,m):
        """Deletes one entry kept in its archive. Its folder is first renamed to purge-<id>, all or
        nothing (refused while a file in it is open, and the entry stays restorable). Then the
        journal says 'purging', and the row goes only after that folder is gone. An interrupted
        purge is finished by the next one: the row always finds the folder under one of its two
        names. Only this entry's own folder is touched, read-only files included (archived FITS
        often are)."""
        folder=self._trash_folder(m);purging=self._trash_folder(m,purging=True)
        if folder.exists():
            if purging.exists():raise OSError('Предишното изтриване на записа не е завършило.')
            os.rename(folder,purging)
        if m['state']!='purging':
            if not purging.is_dir():raise FileNotFoundError('Липсва папката на записа в кошчето.')
            with self.store.db() as db:db.execute("UPDATE trash SET state='purging' WHERE id=?",(m['id'],))
        def writable(function,path,error):
            os.chmod(path,0o666)
            function(path)
        if purging.is_dir():shutil.rmtree(purging,onexc=writable)
        with self.store.db() as db:db.execute('DELETE FROM trash WHERE id=?',(m['id'],))
        return True

    def _restore_in_place(self,entry,manifest,folder,target,side):
        """Р1 (б): checks the stored file against its fingerprint, then renames it back. A file
        already back at its place (an earlier, interrupted restore) counts only with the same hash."""
        from Core import storage_native
        image=self._trash_image(manifest,folder);stored_side=folder/'metadata.json'
        for stored,original,sha,label in ((image,target,manifest['hash'],'Кадърът'),(stored_side,side,manifest.get('sideHash'),'Метаданните')):
            if not sha:continue
            if stored.is_symlink() or stored.is_junction():raise ValueError('Невалиден запис в кошчето.')
            if stored.exists():
                if digest(stored)!=sha:raise OSError(f'{label} в кошчето е повреден. Нищо не е възстановено.')
            elif not (original.exists() and not original.is_symlink() and digest(original)==sha):
                raise OSError(f'{label} липсва в кошчето.')
        for path,sha in ((target,manifest['hash']),(side,manifest.get('sideHash'))):
            if path.is_symlink() or path.is_junction() or (path.exists() and (not sha or digest(path)!=sha)):
                raise FileExistsError('На старото място има различен файл или метаданни.')
        manifest['restorePath']=str(target)
        with self.store.db() as db:
            db.execute("UPDATE trash SET state='restoring',manifest=? WHERE id=?",(json.dumps(manifest,ensure_ascii=False),entry))
        for stored,original,sha in ((image,target,manifest['hash']),(stored_side,side,manifest.get('sideHash'))):
            if sha and stored.exists() and not original.exists():
                refused=storage_native.move(stored,original)
                if refused:raise FileExistsError('На старото място вече има файл. Няма да го заменя.')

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
        root=self.copy_root(archive);source=within(root,relative)
        if source==root:raise ValueError('Името на корена се сменя от настройките.')
        # The extension stays: without it the program and Windows no longer know what the file is.
        kinds={source.suffix.lower(),Path(new_name).suffix.lower()}
        if source.is_file() and len(kinds)>1 and not kinds<=FITS:new_name+=source.suffix
        target=within(root,(source.parent/new_name).relative_to(root).as_posix(),existing=False)
        if target.exists() and target!=source:raise FileExistsError('Вече има файл или папка с това име.')  # Windows' paths are equal when only the case differs
        source_side=companion_path(source) if source.is_file() else None
        target_side=companion_path(target)
        if source_side and target_side.exists() and target!=source:raise FileExistsError('Вече има метаданни с това име.')
        old=source.relative_to(root).as_posix();new=target.relative_to(root).as_posix()
        where='archive=? AND deleted=0 AND (relative=? OR (relative>=? AND relative<?))'
        args=(archive,old,old+'/',old+'0')
        with self.operation_lock,self._pause_scan(archive):
            with self.store.db() as db:
                if db.execute('SELECT 1 FROM files WHERE '+where+' AND id IN (SELECT ref FROM file_locks) LIMIT 1',args).fetchone():
                    raise ValueError('Има заключени кадри. Първо ги отключи.')
            moved_side=False
            source.rename(target)
            try:
                if source_side and source_side.exists():source_side.rename(target_side);moved_side=True
                with self.store.db() as db:
                    for table in ('files','assets'):
                        db.execute(f"UPDATE {table} SET relative='.astroarchive-retired/'||id WHERE archive=? AND deleted=1 AND relative IN "
                                   f"(SELECT ?||substr(relative,?) FROM {table} WHERE {where})",(archive,new,len(old)+1,*args))
                        db.execute(f'UPDATE {table} SET relative=?||substr(relative,?) WHERE '+where,(new,len(old)+1,*args))
            except BaseException:
                target.rename(source)
                if moved_side:target_side.rename(source_side)
                raise
        self.browse.cache.pop(archive,None)
        self.store.history('rename',archive=archive,old=old,new=new);self.events.emit('archive.changed');return dict(renamed=True,name=target.name)

    def columns(self,archive,relative,files=False):
        layout=schema(self.settings,archive);depth=len(Path(relative).parts)
        return ['name']+list(layout['fileColumns'] if files or depth>=len(layout['levels']) else layout['levels'][depth]['columns'])
    def entry(self,archive,rel,path=None,layout=None):
        # A listing passes the archive's layout: a preset one is copied anew at every schema() call.
        cache=self.browse.get(archive);row=cache['files'].get(rel);folder=row is None and (path is None or path.is_dir())
        layout=layout or schema(self.settings,archive);depth=rel.count('/')+bool(rel);level=layout['levels'][depth-1] if folder and 0<depth<=len(layout['levels']) else {}
        meta=row['meta'] if row else {};group=cache['groups'].get(rel,blank());kind='day' if level.get('field')=='night' else 'folder'
        if row:kind=meta.get('kind','frame')
        details=self.browse.details(archive,rel,kind,cache);s=None
        if path:
            try:s=path.stat()
            except OSError:s=path.lstat() if path.is_symlink() else None  # a link whose target is gone, or a disk that is not connected
        info=dict(group['info']) if folder else {k:(', '.join(map(str,v)) if isinstance(v,list) else str(v)) for k,v in meta.items() if k not in ('headers','sourceFiles','provenanceOverride','missingFields') and v is not None}
        info['realTelescope']=info.get('telescope','');info['sourceStackCount']=meta.get('sourceStackCount',0) if row else ''
        aliases=self.settings.value.get('preferences',{}).get('customization',{}).get('archive',{}).get('telescopeLabels',{})
        name=rel.rpartition('/')[2];ending=os.path.splitext(name)[1].lower();caption=name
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
                caption=render(formula,full,name,aliases)
        elif level:
            values=dict(info,night=(details.get('lastObservation') or '')[:10]);caption=render(level['formula'],values,name,aliases)
            # A folder the user named otherwise shows its own name, as in Explorer.
            if not group['files'] or component(render(level['formula'],values,name))!=name:caption=name
        return dict(id=row['id'] if row else None,archiveId=archive,relativePath=rel,name=name,displayName=caption,kind='folder' if folder else 'fits' if ending in FITS else 'image' if ending in IMAGES else 'file',bytes=group['bytes'] if folder else row['size'] if row else s.st_size if s else None,
            modified=(dt.datetime(1970,1,1,tzinfo=dt.timezone.utc)+dt.timedelta(seconds=s.st_mtime if s else row['mtime']/1e9 if row else time.time())).isoformat(),details=details,info=info,isLink=False,icon=level.get('icon') if folder else None)
    def virtual_children(self,archive,relative):
        """Folders and images directly below ``relative`` in a reference archive's virtual tree.

        Folders are the path prefixes of the recorded files and materials."""
        relative=relative.replace('\\','/').strip('/');prefix=relative+'/' if relative else ''
        cache=self.browse.get(archive);known=cache['children'].get(relative,())  # the recorded files; the materials are asked for
        with self.store.db() as db:
            rows=[r[0] for r in db.execute('SELECT relative FROM assets WHERE archive=? AND deleted=0 AND substr(relative,1,?)=?',(archive,len(prefix),prefix))]
        if relative and not rows and not known:raise FileNotFoundError('Папката не е в архива.')
        found={rel[len(prefix):]:rel in cache['files'] for rel in known}
        for rel in rows:
            head,_,rest=rel[len(prefix):].partition('/')
            if rest:found[head]=False
            else:found.setdefault(head,True)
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
    def listing(self,archive,relative='',offset=0,search='',limit=100):
        relative=relative.replace('\\','/').strip('/')
        if self.is_reference(archive):return self.virtual_listing(archive,relative,offset,search,limit)
        folder=self.resolve(archive,relative);root=self.root(archive)
        # scandir does not stat every image. Only the visible page is enriched.
        names=[]
        # An archive of saved analyses also lists the links to the frames.
        analyses=self.settings.archive(archive).get('template')=='analyses'
        with os.scandir(folder) as entries:
            for p in entries:
                if p.name.startswith('.') or p.is_symlink() and not analyses:continue
                directory=p.is_dir(follow_symlinks=False)
                if directory and getattr(Path(p.path),'is_junction',lambda:False)():continue
                if directory or analyses or not asset_model.internal(p.name):names.append((not directory,p.name))
        names.sort(key=lambda e:(e[0],e[1].casefold()));filtered=[e for e in names if search.casefold() in e[1].casefold()];offset=max(0,int(offset))
        layout=schema(self.settings,archive)
        entries=[self.entry(archive,(relative+'/' if relative else '')+name,folder/name,layout) for _,name in filtered[offset:offset+limit]]
        if analyses:
            for e in entries:
                path=folder/e['name']
                if e['kind']!='folder' and (path.is_symlink() or path.suffix.lower()=='.lnk'):e['kind']='link'
                elif path.suffix.lower()=='.json':e['kind']='analysis'
        anchor='/'.join(relative.split('/')[:max(0,len(layout['levels'])-1)]) if relative else ''
        menu=self.listing_menu(archive,anchor)
        return dict(archiveId=archive,relativePath=relative,fullPath=str(folder),total=len(filtered),offset=offset,pageSize=limit,directFiles=sum(d for d,_ in names),directFolders=sum(not d for d,_ in names),entries=entries,problem=None,
            columns=self.columns(archive,relative,files=bool(entries) and all(e['kind']!='folder' for e in entries)),structure=layout,navigation=dict(relativePath=anchor,totalFolders=len(menu),offset=0,entries=menu[:100],problem=None))
    def virtual_listing(self,archive,relative,offset,search,limit=100):
        names=sorted(self.virtual_children(archive,relative),key=lambda e:(e[0],e[1].casefold()))
        filtered=[e for e in names if search.casefold() in e[1].casefold()];offset=max(0,int(offset))
        layout=schema(self.settings,archive);files=self.browse.get(archive)['files']
        entries=[]
        for is_file,name in filtered[offset:offset+limit]:
            rel=(relative+'/' if relative else '')+name
            material=is_file and rel not in files
            entries.append(self.entry(archive,rel,self.resolve(archive,rel) if material else None,layout))
        anchor='/'.join(relative.split('/')[:max(0,len(layout['levels'])-1)]) if relative else ''
        menu=self.listing_menu(archive,anchor);label=self.settings.archive(archive).get('name') or archive
        return dict(archiveId=archive,relativePath=relative,fullPath='/'.join(p for p in (label,relative) if p),total=len(filtered),offset=offset,pageSize=limit,directFiles=sum(d for d,_ in names),directFolders=sum(not d for d,_ in names),entries=entries,problem=None,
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
