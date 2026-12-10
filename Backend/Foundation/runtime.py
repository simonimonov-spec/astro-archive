"""Shared persistence, cancellation and bounded parallel work. No UI dependencies."""
from __future__ import annotations
import contextlib, hashlib, json, os, sqlite3, threading, time, uuid
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, wait, FIRST_COMPLETED
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
CACHE=ROOT/'Backend'/'Cache'/'data'
SCHEMA='''
CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY, archive TEXT NOT NULL, relative TEXT NOT NULL,
 size INTEGER, mtime INTEGER, added REAL, fingerprint TEXT, meta TEXT NOT NULL, deleted INTEGER DEFAULT 0,
 UNIQUE(archive,relative));
CREATE INDEX IF NOT EXISTS file_archive ON files(archive,deleted,relative);
CREATE INDEX IF NOT EXISTS file_fingerprint ON files(fingerprint);
CREATE INDEX IF NOT EXISTS file_size ON files(archive,deleted,size,fingerprint);
CREATE TABLE IF NOT EXISTS prefixes(file TEXT PRIMARY KEY,size INTEGER,mtime INTEGER,value TEXT);
CREATE INDEX IF NOT EXISTS file_added ON files(archive,added);
CREATE INDEX IF NOT EXISTS file_telescope ON files(archive,json_extract(meta,'$.telescope'));
CREATE INDEX IF NOT EXISTS file_object ON files(archive,json_extract(meta,'$.object'));
CREATE INDEX IF NOT EXISTS file_night ON files(archive,json_extract(meta,'$.night'));
CREATE TABLE IF NOT EXISTS measurements(file TEXT, signature TEXT, result TEXT, PRIMARY KEY(file,signature));
CREATE TABLE IF NOT EXISTS decisions(file TEXT PRIMARY KEY, decision TEXT, updated REAL);
CREATE TABLE IF NOT EXISTS trash(id TEXT PRIMARY KEY, manifest TEXT NOT NULL, state TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS workflows(id TEXT PRIMARY KEY, document TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS artifacts(id TEXT PRIMARY KEY, document TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS history(id TEXT PRIMARY KEY, created REAL, document TEXT);
CREATE TABLE IF NOT EXISTS archive_index(archive TEXT PRIMARY KEY, document TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS archive_revision(archive TEXT PRIMARY KEY, revision INTEGER DEFAULT 0);
CREATE TRIGGER IF NOT EXISTS archive_insert AFTER INSERT ON files BEGIN
 INSERT INTO archive_revision VALUES(new.archive,1) ON CONFLICT(archive) DO UPDATE SET revision=revision+1; END;
CREATE TRIGGER IF NOT EXISTS archive_update AFTER UPDATE ON files BEGIN
 INSERT INTO archive_revision VALUES(new.archive,1) ON CONFLICT(archive) DO UPDATE SET revision=revision+1; END;
CREATE TRIGGER IF NOT EXISTS archive_delete AFTER DELETE ON files BEGIN
 INSERT INTO archive_revision VALUES(old.archive,1) ON CONFLICT(archive) DO UPDATE SET revision=revision+1; END;
'''

# Searchable text of one catalog row; used by the FTS triggers below.
def _search_text(row):
    fields=('object','telescope','filter','night','kind','category','sensor','notes','software')
    parts=[f"ifnull(json_extract({row}.meta,'$.{key}'),'')" for key in fields]
    parts+=[f"ifnull(json_extract({row}.meta,'$.tag.label'),'')",f"replace(replace({row}.relative,'/',' '),'_',' ')"]
    return "||' '||".join(parts)

def _search_triggers(table,source):
    text=_search_text('new')
    return f'''
CREATE TRIGGER IF NOT EXISTS {table}_search_insert AFTER INSERT ON {table} WHEN new.deleted=0 BEGIN
 INSERT INTO file_search(file,source,text) VALUES(new.id,'{source}',{text}); END;
CREATE TRIGGER IF NOT EXISTS {table}_search_update AFTER UPDATE OF meta,relative,deleted ON {table} BEGIN
 DELETE FROM file_search WHERE file=old.id;
 INSERT INTO file_search(file,source,text) SELECT new.id,'{source}',{text} WHERE new.deleted=0; END;
CREATE TRIGGER IF NOT EXISTS {table}_search_delete AFTER DELETE ON {table} BEGIN
 DELETE FROM file_search WHERE file=old.id; END;
'''

# Ordered, append-only schema steps. PRAGMA user_version records the last one.
MIGRATIONS=(
'''
ALTER TABLE files ADD COLUMN c_object TEXT GENERATED ALWAYS AS (json_extract(meta,'$.object')) VIRTUAL;
ALTER TABLE files ADD COLUMN c_telescope TEXT GENERATED ALWAYS AS (json_extract(meta,'$.telescope')) VIRTUAL;
ALTER TABLE files ADD COLUMN c_night TEXT GENERATED ALWAYS AS (json_extract(meta,'$.night')) VIRTUAL;
ALTER TABLE files ADD COLUMN c_kind TEXT GENERATED ALWAYS AS (json_extract(meta,'$.kind')) VIRTUAL;
ALTER TABLE files ADD COLUMN c_filter TEXT GENERATED ALWAYS AS (json_extract(meta,'$.filter')) VIRTUAL;
ALTER TABLE files ADD COLUMN c_exposure REAL GENERATED ALWAYS AS (json_extract(meta,'$.exposure')) VIRTUAL;
ALTER TABLE files ADD COLUMN c_observed TEXT GENERATED ALWAYS AS (json_extract(meta,'$.observed')) VIRTUAL;
ALTER TABLE files ADD COLUMN c_tag_kind TEXT GENERATED ALWAYS AS (json_extract(meta,'$.tag.kind')) VIRTUAL;
ALTER TABLE files ADD COLUMN c_tag_type TEXT GENERATED ALWAYS AS (json_extract(meta,'$.tag.type')) VIRTUAL;
CREATE INDEX IF NOT EXISTS files_c_object ON files(archive,deleted,c_object,c_night);
CREATE INDEX IF NOT EXISTS files_c_telescope ON files(archive,deleted,c_telescope,c_filter);
CREATE INDEX IF NOT EXISTS files_c_night ON files(archive,deleted,c_night);
CREATE INDEX IF NOT EXISTS files_c_kind ON files(archive,deleted,c_kind);
CREATE INDEX IF NOT EXISTS files_c_tag ON files(archive,deleted,c_tag_kind,c_tag_type);
CREATE TABLE IF NOT EXISTS assets(id TEXT PRIMARY KEY, archive TEXT NOT NULL, relative TEXT NOT NULL, category TEXT NOT NULL,
 size INTEGER, mtime INTEGER, added REAL, fingerprint TEXT, meta TEXT NOT NULL, deleted INTEGER DEFAULT 0, UNIQUE(archive,relative));
CREATE INDEX IF NOT EXISTS assets_category ON assets(archive,deleted,category);
CREATE INDEX IF NOT EXISTS assets_object ON assets(deleted,json_extract(meta,'$.object'));
CREATE INDEX IF NOT EXISTS assets_fingerprint ON assets(fingerprint);
CREATE TABLE IF NOT EXISTS file_fields(file TEXT NOT NULL, key TEXT NOT NULL, value_text TEXT, value_num REAL, PRIMARY KEY(file,key));
CREATE INDEX IF NOT EXISTS file_fields_text ON file_fields(key,value_text);
CREATE INDEX IF NOT EXISTS file_fields_num ON file_fields(key,value_num);
CREATE VIRTUAL TABLE IF NOT EXISTS file_search USING fts5(file UNINDEXED, source UNINDEXED, text, tokenize='unicode61 remove_diacritics 2');
CREATE TABLE IF NOT EXISTS sources(id TEXT PRIMARY KEY, kind TEXT NOT NULL, path TEXT NOT NULL, label TEXT, options TEXT NOT NULL DEFAULT '{}', last_seen REAL);
CREATE TABLE IF NOT EXISTS source_imports(id TEXT PRIMARY KEY, source TEXT, file TEXT, original_path TEXT NOT NULL, signature TEXT NOT NULL, imported REAL, cleaned REAL);
CREATE INDEX IF NOT EXISTS source_imports_path ON source_imports(original_path);
CREATE TABLE IF NOT EXISTS views(id TEXT PRIMARY KEY, document TEXT NOT NULL);
'''+_search_triggers('files','files')+_search_triggers('assets','assets')+f'''
INSERT INTO file_search(file,source,text) SELECT new.id,'files',{_search_text('new')} FROM files AS new WHERE new.deleted=0;
''',
'''
CREATE TABLE IF NOT EXISTS plans(id TEXT PRIMARY KEY, document TEXT NOT NULL, created REAL, updated REAL);
CREATE TABLE IF NOT EXISTS plan_groups(id TEXT PRIMARY KEY, plan TEXT NOT NULL, document TEXT NOT NULL, position INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS plan_groups_plan ON plan_groups(plan,position);
CREATE TABLE IF NOT EXISTS plan_items(id TEXT PRIMARY KEY, plan TEXT NOT NULL, grp TEXT, kind TEXT NOT NULL, ref TEXT NOT NULL, added REAL, UNIQUE(plan,grp,kind,ref));
CREATE INDEX IF NOT EXISTS plan_items_plan ON plan_items(plan,grp);
CREATE INDEX IF NOT EXISTS plan_items_ref ON plan_items(ref);
''',
'''
CREATE TABLE IF NOT EXISTS plan_automation(plan TEXT PRIMARY KEY, document TEXT NOT NULL, state TEXT NOT NULL DEFAULT '{}');
''',
'''
CREATE TABLE IF NOT EXISTS tool_history(id TEXT PRIMARY KEY, tool TEXT NOT NULL, name TEXT NOT NULL, files TEXT NOT NULL,
 state TEXT NOT NULL, saved INTEGER NOT NULL DEFAULT 0, time REAL NOT NULL);
CREATE INDEX IF NOT EXISTS tool_history_time ON tool_history(saved,time);
''',
)

def migrate(db):
    """Apply pending schema steps once; each step commits with its version."""
    version=db.execute('PRAGMA user_version').fetchone()[0]
    for number,step in enumerate(MIGRATIONS,1):
        if number<=version:continue
        db.executescript('BEGIN;'+step+f'PRAGMA user_version={number};COMMIT;')
    return len(MIGRATIONS)

def atomic_json(path:Path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        with temp.open('x',encoding='utf-8') as stream:
            json.dump(value,stream,ensure_ascii=False,indent=2,allow_nan=False);stream.flush();os.fsync(stream.fileno())
        os.replace(temp,path)
    finally:temp.unlink(missing_ok=True)

def read_json(path:Path,default=None):
    if not path.exists():return default
    with path.open(encoding='utf-8-sig') as stream:return json.load(stream)

def digest(path:Path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()

def within(root:Path,relative:str,existing=True):
    root=Path(root).resolve(strict=existing)
    rel=Path(relative)
    if rel.is_absolute() or '..' in rel.parts or ':' in str(rel):raise ValueError('Път извън разрешената папка.')
    path=root/rel
    for part in [path,*path.parents]:
        if part==root:break
        if part.is_symlink() or getattr(part,'is_junction',lambda:False)():raise ValueError('Връзки към други папки не се следват.')
    if not path.resolve().is_relative_to(root):raise ValueError('Път извън разрешената папка.')
    if existing and not path.exists():raise FileNotFoundError(str(path))
    return path

class Store:
    def __init__(self,folder=None):
        from Backend.Foundation import datalocation
        # Read-only lookup: constructing a Store never moves data (the host applies a pending move once at start).
        # current_folder raises instead of returning a missing non-default folder, so mkdir only creates the default.
        self.folder=Path(folder) if folder else datalocation.current_folder();self.folder.mkdir(parents=True,exist_ok=True)
        self.path=self.folder/'catalog.sqlite3';self.local=threading.local();self.write_lock=threading.RLock()
        with self.db() as db:db.executescript(SCHEMA)
        with self.write_lock,self.db() as db:migrate(db)
    @contextlib.contextmanager
    def db(self):
        db=sqlite3.connect(self.path,timeout=30);db.row_factory=sqlite3.Row
        db.execute('PRAGMA journal_mode=WAL');db.execute('PRAGMA foreign_keys=ON');db.execute('PRAGMA busy_timeout=30000')
        try:yield db;db.commit()
        except BaseException:db.rollback();raise
        finally:db.close()
    def history(self,operation,**fields):
        with self.db() as db:db.execute('INSERT INTO history VALUES(?,?,?)',(uuid.uuid4().hex,time.time(),json.dumps(dict(operation=operation,**fields),ensure_ascii=False)))

class Settings:
    def __init__(self,store):
        self.path=store.folder/'profile.json';self.lock=threading.RLock()
        defaults=dict(version=1,archives=[dict(id=i,name=n,path='',identity=None) for i,n in
             [('frames','Архив на кадри'),('stacks','Архив на стакове'),('photos','Архив на снимки')]],
             programs=[],aliases={},preferences=dict(themeId='builtin.night',languageId='en',backgroundMode='theme',backgroundColor='#0c111a',animations=True),
             workers=max(1,min(8,(os.cpu_count() or 2)-1)),memoryMb=1024,cloudPolicy='review',approvedPluginPermissions={})
        self.value=read_json(self.path,defaults)
        # A profile the launcher wrote before the first start holds only the language: fill in the rest.
        for key,value in defaults.items():self.value.setdefault(key,value)
        self.value['preferences'].setdefault('languageId', 'en')
        from Backend.Archive import archives
        self.value['archives']=[archives.normalize(a) for a in self.value['archives']]
    def save(self):
        with self.lock:atomic_json(self.path,self.value)
    def archive(self,ident):
        result=next((a for a in self.value['archives'] if a['id']==ident),None)
        if not result:raise ValueError('Непознат архив.')
        if not result['path'] and result.get('storage')!='reference':raise ValueError('Избери папка за този архив от Настройки.')
        return result

class Events:
    def __init__(self):self.lock=threading.Lock();self.sequence=0;self.items=[]
    def emit(self,name,**payload):
        with self.lock:
            self.sequence+=1;self.items.append(dict(sequence=self.sequence,type='event',name=name,**payload));self.items=self.items[-1200:]
    def since(self,sequence):
        with self.lock:return [e for e in self.items if e['sequence']>sequence]

class Jobs:
    def __init__(self,events):
        self.events=events;self.pool=ThreadPoolExecutor(max_workers=4,thread_name_prefix='AstroArchive-task');self.tasks={};self.lock=threading.RLock();self.notification=None;self.restarting=False;self.inflight=0
        self.idle = threading.Condition(self.lock)
        self.update_cleanups = {}
    def submit(self,section,title,work,tier='normal',*,on_update_cancel=None):
        ident=uuid.uuid4().hex;cancel=threading.Event()
        if tier not in ('important','normal','ambient'):tier='normal'
        task=dict(id=ident,section=section,title=title,tier=tier,state='running',progress=0,stepProgress=0,phase='Подготовка',step=1,steps=1,started=time.time(),cancel=cancel,canStop=True)
        def progress(done,total,step):
            if cancel.is_set():raise InterruptedError('Задачата е отменена.')
            with self.lock:task.update(progress=done/max(1,total),stepProgress=done/max(1,total),phase=step,done=done,total=total)
            self.publish()
        def execute():
            try:
                value=work(cancel,progress)
                with self.lock:
                    task.update(state='completed',progress=1,result=value,finished=time.time(),canStop=False)
                    # A successful retry clears earlier failures in the same section.
                    for other in self.tasks.values():
                        if other is not task and other['section']==section and other['state']=='blocked':
                            other.update(state='cancelled',finished=time.time(),canStop=False,cleared=True)
                    if tier=='important':
                        self.notification=dict(id=int(time.time()*1000),kind='completed',section=section,title=title,summary='Задачата приключи.',details=[task['phase']],tier=tier)
                self.events.emit('python.task.finished',id=ident,section=section)
            except InterruptedError:
                with self.lock:task.update(state='cancelled',finished=time.time(),canStop=False)
            except Exception as error:
                with self.lock:task.update(state='blocked',problem=str(error),finished=time.time(),canStop=True)
                self.events.emit('action.problem',section=section,message=str(error))
            finally:
                with self.idle:
                    task.pop('updateCleanup', None)
                    self.idle.notify_all()
            self.publish()
        with self.lock:
            if self.restarting:
                raise RuntimeError('Програмата се рестартира. Нова задача не може да бъде започната.')
            if on_update_cancel is not None:
                task['updateCleanup'] = on_update_cancel
            self.tasks[ident] = task
            try:
                self.pool.submit(execute)
            except RuntimeError:
                del self.tasks[ident]
                raise
        self.publish();return dict(taskId=ident)
    def publish(self):self.events.emit('activity.changed',snapshot=self.snapshot())
    def enter_call(self):
        with self.lock:
            if self.restarting:raise RuntimeError('Програмата се рестартира.')
            self.inflight+=1
    def leave_call(self):
        with self.idle:
            self.inflight -= 1
            self.idle.notify_all()
    def has_running_work(self):
        return self.inflight or any(t['state']=='running' for t in self.tasks.values())
    def begin_restart(self, *, cancel_work=False):
        with self.lock:
            if self.restarting:raise RuntimeError('Вече се изпълнява рестартиране.')
            if not cancel_work and (self.has_running_work() or self.update_cleanups):
                raise ValueError('Има активни задачи или операции. Изчакай приключването им.')
            self.restarting=True
    def cancel_for_update(self, timeout=60):
        with self.idle:
            running = [task for task in self.tasks.values() if task['state'] == 'running']
            for task in running:
                cleanup = task.get('updateCleanup')
                if cleanup is not None:
                    self.update_cleanups[task['id']] = cleanup
                task['cancel'].set()
            if not self.idle.wait_for(lambda: not self.has_running_work(), timeout):
                raise TimeoutError('Задачите още приключват. Опитай обновяването отново.')
        for ident, cleanup in list(self.update_cleanups.items()):
            if self.tasks[ident]['state'] != 'completed':
                cleanup()
            del self.update_cleanups[ident]
        if any(task['state'] == 'blocked' for task in running):
            raise OSError('Поне една задача завърши с грешка при спирането. Провери списъка със задачи.')
    def abort_restart(self):
        with self.lock:self.restarting=False
    def snapshot(self):
        with self.lock:
            tasks=[dict({k:v for k,v in t.items() if k not in ('cancel','result','updateCleanup')},percent=round(t['progress']*100),overallPercent=round(t['progress']*100),elapsedSeconds=int(time.time()-t['started']),detail=f"{t.get('done',0)} / {t.get('total',0)}") for t in self.tasks.values()]
        return dict(tasks=tasks[-80:],notification=self.notification,state='running' if any(t['state']=='running' for t in tasks) else 'idle')
    def cancel(self,ident=None):
        with self.lock:
            for key,t in self.tasks.items():
                if not ident or key==ident:
                    if t['state']=='running':t['cancel'].set()
                    elif t['state']=='blocked':t.update(state='cancelled',canStop=False)
        self.publish()
        return dict(requested=True)
    def dismiss(self):
        with self.lock:self.notification=None
        self.publish();return dict(dismissed=True)

def parallel(function,arguments,workers,cancel,processes=False):
    """Bound submitted work, rather than queuing an entire archive into RAM."""
    if hasattr(arguments,'__len__'):
        if not len(arguments):return
        workers=max(1,min(workers,len(arguments)))
    executor=ProcessPoolExecutor(max_workers=workers) if processes else ThreadPoolExecutor(max_workers=workers)
    pending={};iterator=iter(arguments)
    try:
        while pending or iterator is not None:
            if cancel.is_set():raise InterruptedError('Задачата е отменена.')
            while iterator is not None and len(pending)<workers*2:
                try:argument=next(iterator)
                except StopIteration:iterator=None;break
                pending[executor.submit(function,argument)]=argument
            if not pending:break
            done,_=wait(pending,timeout=.2,return_when=FIRST_COMPLETED)
            for future in done:
                argument=pending.pop(future)
                yield argument,future.result()
    finally:executor.shutdown(wait=True,cancel_futures=True)
