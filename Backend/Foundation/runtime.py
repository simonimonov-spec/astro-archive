"""Shared persistence, cancellation and bounded parallel work. No UI dependencies."""
from __future__ import annotations
import contextlib, hashlib, json, os, sqlite3, threading, time, uuid
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from pathlib import Path

from Backend.Foundation.home import HOME, ROOT
CACHE=HOME/'Data'  # Beta 2: its own data, nothing shared with Beta 1.x
SCHEMA='''
CREATE TABLE IF NOT EXISTS interrupted_tasks(id TEXT PRIMARY KEY, title TEXT NOT NULL, payload BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY, archive TEXT NOT NULL, relative TEXT NOT NULL,
 size INTEGER, mtime INTEGER, added REAL, fingerprint TEXT, meta TEXT NOT NULL, deleted INTEGER DEFAULT 0,
 UNIQUE(archive,relative));
CREATE INDEX IF NOT EXISTS file_archive ON files(archive,deleted,relative);
CREATE INDEX IF NOT EXISTS file_fingerprint ON files(fingerprint);
CREATE INDEX IF NOT EXISTS file_size ON files(archive,deleted,size,fingerprint);
CREATE TABLE IF NOT EXISTS prefixes(file TEXT PRIMARY KEY,size INTEGER,mtime INTEGER,value TEXT);
CREATE INDEX IF NOT EXISTS file_added ON files(archive,added);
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

def _keyed_search_triggers(table,source):
    text=_search_text('new')
    forget=(f"DELETE FROM file_search WHERE rowid=(SELECT rid FROM file_search_key WHERE source='{source}' AND file=old.id);"
            f"DELETE FROM file_search_key WHERE source='{source}' AND file=old.id;")
    remember=(f"INSERT INTO file_search(file,source,text) SELECT new.id,'{source}',{text} WHERE new.deleted=0;"
              f"INSERT OR REPLACE INTO file_search_key SELECT '{source}',new.id,last_insert_rowid() WHERE new.deleted=0;")
    return f'''
CREATE TRIGGER {table}_search_insert AFTER INSERT ON {table} WHEN new.deleted=0 BEGIN {remember} END;
CREATE TRIGGER {table}_search_update AFTER UPDATE OF meta,relative,deleted ON {table} BEGIN {forget} {remember} END;
CREATE TRIGGER {table}_search_delete AFTER DELETE ON {table} BEGIN {forget} END;
'''

# The search index is kept in bulk. A trigger only queues the changed record; DRAIN_SEARCH brings
# the index up to date in one statement per table at the end of every write transaction.
# WHY: under a trigger SQLite opens a savepoint for every written row, and FTS5 flushes its pending
# terms to disk at every savepoint: each record became a segment of its own and the merges grew with
# the catalogue (measured: 100 000 records took 27 minutes; in bulk the same takes seconds).
# Search rows have fixed rowids (files: rowid*2, materials: rowid*2+1), so no lookup is needed.
SEARCH_ROWID={'files':'new.rowid*2','assets':'new.rowid*2+1'}

def _queued_search_triggers(table):
    queue=lambda row:f"INSERT OR IGNORE INTO file_search_pending VALUES('{table}',{row}.id);"
    return f'''
CREATE TRIGGER {table}_search_insert AFTER INSERT ON {table} BEGIN {queue('new')} END;
CREATE TRIGGER {table}_search_update AFTER UPDATE OF meta,relative,deleted ON {table} BEGIN {queue('new')} END;
CREATE TRIGGER {table}_search_delete AFTER DELETE ON {table} BEGIN {queue('old')} END;
'''

def _search_rows(table,pending):
    """Search rows (and their keys) of the active records of `table`; with `pending` only the queued ones."""
    join=f"FROM file_search_pending p JOIN {table} AS new ON new.id=p.file AND p.source='{table}'" if pending else f'FROM {table} AS new'
    # In rising rowid order: FTS5 starts a new segment whenever a rowid is lower than the one before it.
    return (f"INSERT INTO file_search(rowid,file,source,text) SELECT {SEARCH_ROWID[table]},new.id,'{table}',{_search_text('new')} {join} WHERE new.deleted=0 ORDER BY new.rowid;"
            f"INSERT OR REPLACE INTO file_search_key SELECT '{table}',new.id,{SEARCH_ROWID[table]} {join} WHERE new.deleted=0;")

DRAIN_SEARCH=('DELETE FROM file_search WHERE rowid IN (SELECT k.rid FROM file_search_pending p JOIN file_search_key k ON k.source=p.source AND k.file=p.file);'
              'DELETE FROM file_search_key WHERE (source,file) IN (SELECT source,file FROM file_search_pending);'
              +_search_rows('files',True)+_search_rows('assets',True)+'DELETE FROM file_search_pending;')

def drain_search(db):
    """Bring the search index up to date with the queued records (cheap when nothing is queued)."""
    if db.execute('SELECT 1 FROM file_search_pending LIMIT 1').fetchone():
        for statement in DRAIN_SEARCH.split(';'):
            if statement.strip():db.execute(statement)

# Ordered, append-only schema steps. PRAGMA user_version records the last one.
PLAN_TABLES = ('plans','plan_groups','plan_items','plan_exclusions','plan_snapshot',
               'plan_journal','plan_reminders','plan_order','plan_automation')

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
CREATE INDEX IF NOT EXISTS plan_items_membership ON plan_items(plan,kind,ref);
CREATE TABLE IF NOT EXISTS plan_snapshot(
 plan TEXT NOT NULL, grp TEXT NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL,
 PRIMARY KEY(plan,grp,kind,ref)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS plan_exclusions(
 plan TEXT NOT NULL, grp TEXT NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL,
 PRIMARY KEY(plan,grp,kind,ref)) WITHOUT ROWID;
''',
'''
CREATE TABLE IF NOT EXISTS plan_automation(plan TEXT PRIMARY KEY, document TEXT NOT NULL, state TEXT NOT NULL DEFAULT '{}');
''',
'''
CREATE TABLE IF NOT EXISTS tool_history(id TEXT PRIMARY KEY, tool TEXT NOT NULL, name TEXT NOT NULL, files TEXT NOT NULL,
 state TEXT NOT NULL, saved INTEGER NOT NULL DEFAULT 0, time REAL NOT NULL);
CREATE INDEX IF NOT EXISTS tool_history_time ON tool_history(saved,time);
''',
'''
CREATE TABLE IF NOT EXISTS plan_journal(id TEXT PRIMARY KEY, plan TEXT NOT NULL, night TEXT NOT NULL,
    document TEXT NOT NULL, revision INTEGER NOT NULL, updated REAL NOT NULL);
CREATE INDEX IF NOT EXISTS journal_by_plan ON plan_journal(plan,night DESC,updated DESC);
CREATE TABLE IF NOT EXISTS plan_reminders(plan TEXT NOT NULL, task TEXT NOT NULL, moment TEXT NOT NULL,
    PRIMARY KEY(plan,task), FOREIGN KEY(plan) REFERENCES plans(id) ON DELETE CASCADE);
CREATE INDEX IF NOT EXISTS reminders_due ON plan_reminders(moment);
CREATE TABLE IF NOT EXISTS plan_order(plan TEXT PRIMARY KEY REFERENCES plans(id) ON DELETE CASCADE, position INTEGER NOT NULL);
''',
'''
-- Catalogues that ran step 2 before these two tables were added to it.
CREATE TABLE IF NOT EXISTS plan_snapshot(
 plan TEXT NOT NULL, grp TEXT NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL,
 PRIMARY KEY(plan,grp,kind,ref)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS plan_exclusions(
 plan TEXT NOT NULL, grp TEXT NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL,
 PRIMARY KEY(plan,grp,kind,ref)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS plan_trash(entry TEXT PRIMARY KEY,plan TEXT NOT NULL,grp TEXT NOT NULL,
    title TEXT NOT NULL,created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS file_locks(ref TEXT PRIMARY KEY);
''' + ''.join(f"""
CREATE TABLE IF NOT EXISTS bin_{table} AS SELECT '' AS entry,t.* FROM {table} t WHERE 0;
CREATE INDEX IF NOT EXISTS bin_{table}_entry ON bin_{table}(entry);
""" for table in PLAN_TABLES),
'''
CREATE TABLE project_links(plan TEXT NOT NULL REFERENCES plans(id) ON DELETE CASCADE,
    source TEXT NOT NULL, ref TEXT NOT NULL, name TEXT NOT NULL, size INTEGER NOT NULL,
    sha256 TEXT NOT NULL, PRIMARY KEY(plan,source,ref));
CREATE TABLE bin_project_links AS SELECT '' AS entry,t.* FROM project_links t WHERE 0;
CREATE INDEX bin_project_links_entry ON bin_project_links(entry);
CREATE INDEX IF NOT EXISTS project_file_size ON files(size) WHERE deleted=0;
CREATE INDEX IF NOT EXISTS project_asset_size ON assets(size) WHERE deleted=0;
''',
'''
CREATE TABLE archive_edit_recovery(token TEXT PRIMARY KEY, source TEXT NOT NULL, target TEXT NOT NULL,
    roots TEXT NOT NULL);
''',
'''
CREATE TABLE project_transfers(id TEXT PRIMARY KEY, direction TEXT NOT NULL, path TEXT NOT NULL,
    request TEXT NOT NULL, publication TEXT, UNIQUE(direction,path));
CREATE TABLE project_transfer_parts(transfer TEXT NOT NULL REFERENCES project_transfers(id) ON DELETE CASCADE,
    part INTEGER NOT NULL, document TEXT NOT NULL, PRIMARY KEY(transfer,part));
''',
'''
CREATE INDEX IF NOT EXISTS files_active_object ON files(c_object) WHERE deleted=0;
''',
# The search table cannot index its file column, so every record change read all search rows.
# A small key table finds the search row directly; the search text is rebuilt once.
'''
CREATE TABLE IF NOT EXISTS file_search_key(source TEXT NOT NULL, file TEXT NOT NULL, rid INTEGER NOT NULL,
    PRIMARY KEY(source,file)) WITHOUT ROWID;
DROP TRIGGER IF EXISTS files_search_insert;DROP TRIGGER IF EXISTS files_search_update;DROP TRIGGER IF EXISTS files_search_delete;
DROP TRIGGER IF EXISTS assets_search_insert;DROP TRIGGER IF EXISTS assets_search_update;DROP TRIGGER IF EXISTS assets_search_delete;
DELETE FROM file_search;DELETE FROM file_search_key;
'''+_keyed_search_triggers('files','files')+_keyed_search_triggers('assets','assets')+f'''
INSERT INTO file_search(file,source,text) SELECT new.id,'files',{_search_text('new')} FROM files AS new WHERE new.deleted=0;
INSERT INTO file_search(file,source,text) SELECT new.id,'assets',{_search_text('new')} FROM assets AS new WHERE new.deleted=0;
INSERT OR REPLACE INTO file_search_key SELECT source,file,rowid FROM file_search;
''',
# Object, telescope and night have one index each, on the c_ columns the queries use
# (files_c_object, files_c_telescope, files_c_night); the old JSON-expression copies only slowed writes.
'''
DROP INDEX IF EXISTS file_telescope;DROP INDEX IF EXISTS file_object;DROP INDEX IF EXISTS file_night;
''',
# The c_ columns are stored, not read from the JSON on every query (sorting or grouping a large
# archive by object or night parsed every record); c_name is the file name for sorting by name.
# SQLite cannot change a column to stored, so the table is rebuilt with the same rows and rowids.
# DROP TABLE fires no triggers, so the search text (keyed by id) stays as it is.
f'''
CREATE TABLE files_stored(id TEXT PRIMARY KEY, archive TEXT NOT NULL, relative TEXT NOT NULL,
 size INTEGER, mtime INTEGER, added REAL, fingerprint TEXT, meta TEXT NOT NULL, deleted INTEGER DEFAULT 0,
 c_object TEXT GENERATED ALWAYS AS (json_extract(meta,'$.object')) STORED,
 c_telescope TEXT GENERATED ALWAYS AS (json_extract(meta,'$.telescope')) STORED,
 c_night TEXT GENERATED ALWAYS AS (json_extract(meta,'$.night')) STORED,
 c_kind TEXT GENERATED ALWAYS AS (json_extract(meta,'$.kind')) STORED,
 c_filter TEXT GENERATED ALWAYS AS (json_extract(meta,'$.filter')) STORED,
 c_exposure REAL GENERATED ALWAYS AS (json_extract(meta,'$.exposure')) STORED,
 c_observed TEXT GENERATED ALWAYS AS (json_extract(meta,'$.observed')) STORED,
 c_tag_kind TEXT GENERATED ALWAYS AS (json_extract(meta,'$.tag.kind')) STORED,
 c_tag_type TEXT GENERATED ALWAYS AS (json_extract(meta,'$.tag.type')) STORED,
 c_name TEXT GENERATED ALWAYS AS (replace(relative, rtrim(relative, replace(relative, '/', '')), '')) STORED,
 UNIQUE(archive,relative));
INSERT INTO files_stored(rowid,id,archive,relative,size,mtime,added,fingerprint,meta,deleted)
 SELECT rowid,id,archive,relative,size,mtime,added,fingerprint,meta,deleted FROM files;
DROP TABLE files;
ALTER TABLE files_stored RENAME TO files;
CREATE INDEX file_archive ON files(archive,deleted,relative);
CREATE INDEX file_fingerprint ON files(fingerprint);
CREATE INDEX file_size ON files(archive,deleted,size,fingerprint);
CREATE INDEX file_added ON files(archive,added);
CREATE INDEX files_c_object ON files(archive,deleted,c_object,c_night);
CREATE INDEX files_c_telescope ON files(archive,deleted,c_telescope,c_filter);
CREATE INDEX files_c_night ON files(archive,deleted,c_night);
CREATE INDEX files_c_kind ON files(archive,deleted,c_kind);
CREATE INDEX files_c_tag ON files(archive,deleted,c_tag_kind,c_tag_type);
CREATE INDEX project_file_size ON files(size) WHERE deleted=0;
CREATE INDEX files_active_object ON files(c_object) WHERE deleted=0;
CREATE TRIGGER archive_insert AFTER INSERT ON files BEGIN
 INSERT INTO archive_revision VALUES(new.archive,1) ON CONFLICT(archive) DO UPDATE SET revision=revision+1; END;
CREATE TRIGGER archive_update AFTER UPDATE ON files BEGIN
 INSERT INTO archive_revision VALUES(new.archive,1) ON CONFLICT(archive) DO UPDATE SET revision=revision+1; END;
CREATE TRIGGER archive_delete AFTER DELETE ON files BEGIN
 INSERT INTO archive_revision VALUES(old.archive,1) ON CONFLICT(archive) DO UPDATE SET revision=revision+1; END;
'''+_keyed_search_triggers('files','files'),
# The search index in bulk (see DRAIN_SEARCH): queued triggers, then the index once more with fixed rowids.
'''
CREATE TABLE IF NOT EXISTS file_search_pending(source TEXT NOT NULL, file TEXT NOT NULL, PRIMARY KEY(source,file)) WITHOUT ROWID;
DROP TRIGGER IF EXISTS files_search_insert;DROP TRIGGER IF EXISTS files_search_update;DROP TRIGGER IF EXISTS files_search_delete;
DROP TRIGGER IF EXISTS assets_search_insert;DROP TRIGGER IF EXISTS assets_search_update;DROP TRIGGER IF EXISTS assets_search_delete;
'''+_queued_search_triggers('files')+_queued_search_triggers('assets')+'''
DELETE FROM file_search;DELETE FROM file_search_key;
'''+_search_rows('files',False)+_search_rows('assets',False)+'\n',
)

def migrate(db,backup=None):
    """Apply pending schema steps once; each step commits with its version. An existing catalogue is
    first copied to `backup` (a path), so a failed or unwanted change can be undone by hand."""
    version=db.execute('PRAGMA user_version').fetchone()[0]
    if backup and 0<version<len(MIGRATIONS):
        target=sqlite3.connect(backup)
        try:db.backup(target)
        finally:target.close()
    for number,step in enumerate(MIGRATIONS,1):
        if number<=version:continue
        db.executescript('BEGIN;'+step+f'PRAGMA user_version={number};COMMIT;')
    # A rebuilt table leaves its old pages empty in the file; give them back once.
    free,pages=db.execute('PRAGMA freelist_count').fetchone()[0],db.execute('PRAGMA page_count').fetchone()[0]
    if free>max(1000,pages//4):db.execute('VACUUM')
    return len(MIGRATIONS)

def atomic_json(path:Path,value,rows=None):
    """`value` in a file that is replaced only when all of it is on the disk. `rows` names a long list in
    it: each of its items is written whole on its own line, many times faster than indented."""
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        with temp.open('x',encoding='utf-8') as stream:
            if rows is None:json.dump(value,stream,ensure_ascii=False,indent=2,allow_nan=False)
            else:
                line=lambda item:json.dumps(item,ensure_ascii=False,allow_nan=False)
                stream.write(line({k:v for k,v in value.items() if k!=rows})[:-1]+f',"{rows}":[')
                for n,item in enumerate(value[rows]):stream.write((',\n' if n else '\n')+line(item))
                stream.write(']}')
            stream.flush();os.fsync(stream.fileno())
        os.replace(temp,path)
    finally:temp.unlink(missing_ok=True)

def read_json(path:Path,default=None):
    if not path.exists():return default
    with path.open(encoding='utf-8-sig') as stream:return json.load(stream)

def digest(path:Path):
    """SHA-256 of a file, read by Storage.dll in 4 MB parts (Rust/Storage/src/work.rs)."""
    from Core.storage_native import sha256
    return sha256(path)

def stream_digest(source,cancel,out=None):
    """SHA-256 of a stream, optionally written to ``out`` in the same pass."""
    sha = hashlib.sha256()
    while chunk := source.read(4*1024*1024):
        if cancel is not None and cancel.is_set():
            raise InterruptedError('Преносът е спрян.')
        sha.update(chunk)
        if out is not None:
            out.write(chunk)
    return sha.hexdigest()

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
        # Storage.dll keeps the catalogue open for the session and owns its schema: it creates the
        # tables and applies the steps of MIGRATIONS (the same SQL, see Tools/export_schema.py).
        from Core.storage_native import Engine
        self.engine=Engine(self.folder)
        try:
            with self.write_lock:self.engine.migrate(self.folder/'catalog.before-update.sqlite3')
        except BaseException:
            self.close();raise
    def close(self):
        engine=getattr(self,'engine',None)
        if engine is not None:engine.close()
    @contextlib.contextmanager
    def db(self):
        db=sqlite3.connect(self.path,timeout=30);db.row_factory=sqlite3.Row
        db.execute('PRAGMA journal_mode=WAL');db.execute('PRAGMA foreign_keys=ON');db.execute('PRAGMA busy_timeout=30000')
        # Statement journals of the catalogue's triggers in memory, not a temporary file per write (3x faster).
        db.execute('PRAGMA temp_store=MEMORY')
        try:
            yield db
            drain_search(db)  # the search index of this transaction's records, in bulk
            db.commit()
        except BaseException:db.rollback();raise
        finally:db.close()
    def history(self,operation,**fields):
        with self.db() as db:db.execute('INSERT INTO history VALUES(?,?,?)',(uuid.uuid4().hex,time.time(),json.dumps(dict(operation=operation,**fields),ensure_ascii=False)))

class Settings:
    def __init__(self,store,confirm_restore=None):
        from Core.native import InvalidProfile, load_core, profile_file
        self.path=store.folder/'profile.json';self.lock=threading.RLock()
        self.backup = store.folder / 'profile.backup.json'
        self.core = load_core()
        self.restored = False
        try:
            self.value = json.loads(profile_file(self.core, store.folder, 'load'))
        except InvalidProfile as error:
            if confirm_restore is None:
                raise
            restored = profile_file(self.core, store.folder, 'preview')
            if not confirm_restore(str(error)):
                raise
            self.value = json.loads(restored)
            profile_file(self.core, store.folder, 'restore', restored)
            self.restored = True
        from Backend.Archive import archives
        self.value['archives']=[archives.normalize(a) for a in self.value['archives']]
    def save(self):
        from Core.native import profile_file
        with self.lock:
            raw = json.dumps(self.value, ensure_ascii=False, allow_nan=False).encode('utf-8')
            profile_file(self.core, self.path.parent, 'save', raw)
    def archive(self,ident):
        result=next((a for a in self.value['archives'] if a['id']==ident),None)
        if not result:raise ValueError('Непознат архив.')
        if not result['path'] and result.get('storage')!='reference':raise ValueError('Избери папка за този архив от Настройки.')
        return result

class Events:
    _fields = {
        'action.problem': ('message',), 'viewer.problem': ('error',),
        'python.task.finished': ('title','tier'), 'plans.notify': ('text','kind'),
        'source.detected': (), 'source.watch.ready': (),
        'source.imported': ('imported','duplicates','errors'),
    }

    def __init__(self,core=None):
        from collections import deque
        from weakref import finalize
        from Core.native import load_core
        self.core = core or load_core()
        self._stream = self.core.astro_core_events_new()
        finalize(self,self.core.astro_core_events_free,self._stream)
        self.lock = threading.Lock()
        self.sequence = self.revision = 0
        self.items = deque(maxlen=1200)

    def emit(self,name,**payload):
        raw = b''
        if name in self._fields:
            source = payload.get('id') or payload.get('path') or payload.get('section') or ''
            key = hashlib.sha256(str(source).encode('utf-8','replace')).hexdigest()
            data = dict(name=name,key=key)
            for field in self._fields[name]:
                value = payload.get(field)
                data[field] = value if type(value) is int else str(value or '')[:512]
            raw = json.dumps(data,ensure_ascii=False).encode('utf-8','replace')
        with self.lock:
            self.sequence = self.core.astro_core_emit(self._stream,raw,len(raw),time.time_ns()//1000000)
            if raw:
                self.revision += 1
            if name=='activity.changed' and self.items and self.items[-1]['name']==name:
                self.items.pop()
            if name=='plugin.ui.changed':  # only the last fields of a place are drawn; the older ones would hold megabytes
                same=lambda i:i['name']==name and all(i.get(k)==payload.get(k) for k in ('plugin','contribution'))
                old=next((i for i in reversed(self.items) if same(i)),None)
                if old is not None:self.items.remove(old)
            self.items.append(dict(sequence=self.sequence,type='event',name=name,**payload))

    def since(self,sequence):
        with self.lock:
            result = []
            for event in reversed(self.items):
                if event['sequence'] <= sequence:
                    break
                result.append(event)
            result.reverse()
            return result

    def notices(self):
        from ctypes import create_string_buffer
        with self.lock:
            read = self.core.astro_core_notices
            size = read(self._stream,None,0)
            if size < 0:
                raise RuntimeError('Грешка при четене на известията.')
            buffer = create_string_buffer(size)
            if read(self._stream,buffer,size) != size:
                raise RuntimeError('Непълен списък с известия.')
            return json.loads(buffer.raw)

    def acknowledge(self,through,clear=False):
        with self.lock:
            self.core.astro_core_acknowledge(self._stream,min(self.sequence,max(0,through)),clear)
            self.revision += 1

class TaskControl(threading.Event):
    """Същият сигнал за отмяна, с пауза между завършени операции."""
    def __init__(self, jobs, ident):
        super().__init__()
        self.jobs, self.ident = jobs, ident
        self.samples = {}
        self.pending_workers = 0

    def report_transfer(self, **counters):
        # Replace the snapshot so readers can keep it after releasing the task lock.
        with self.jobs.lock:
            self.jobs.tasks[self.ident]['transfer'] = counters

    def before_report_write(self):
        # След тази граница автоматичният отчет може вече да е заменен.
        with self.jobs.lock:
            if self.is_set():
                raise InterruptedError()
            if self.ident in self.jobs.recoverable:
                self.jobs._record(self.ident,self.jobs.tasks[self.ident]['title'],None)

    def checkpoint(self):
        jobs = self.jobs
        with jobs.idle:
            task = jobs.tasks[self.ident]
            if task['pauseRequested'] and not self.pending_workers and not self.is_set():
                task['paused'] = True
                jobs.publish()
                jobs.idle.notify_all()
                jobs.idle.wait_for(lambda: not task['pauseRequested'] or self.is_set())
            if self.is_set():
                raise InterruptedError('Задачата е отменена.')

    def width(self, limit, path=None):
        self.checkpoint()
        now = time.monotonic()
        jobs = self.jobs
        if path is None:
            sample = (0xffffffff << 32) | 4
        else:
            drive = os.path.splitdrive(str(path))[0].upper()
            expires, sample = self.samples.get(drive, (0, 0))
            if now >= expires:
                letter = ord(drive[0]) if len(drive) == 2 and drive[1] == ':' and drive.isascii() else 0
                sample = jobs.core.astro_core_disk_sample(letter)
                self.samples[drive] = now + 1, sample
        with jobs.lock:
            resources = jobs._resources(now)
            task = jobs.tasks[self.ident]
            if self.pending_workers and task['pauseRequested']:
                return 0
            maximum = min(self.workers, limit, resources.workers)
            width = jobs.core.astro_core_parallelism(maximum, jobs.others, resources.available_mb, sample)
            task['parallelism'] = width
            if path is not None:
                task['disk'] = ('Неизвестен', 'HDD', 'SSD', 'NVMe')[sample & 0xffffffff]
                depth = sample >> 32
                task['diskQueue'] = None if depth == 0xffffffff else depth
            return width


class Jobs:
    MAX_ACTIVE = 4

    def __init__(self,events,settings=None,store=None):
        from Core.native import load_core
        from Backend.Foundation.resources import Sampler
        self.settings = settings
        self.core = settings.core if settings is not None else load_core()
        self.sampler = Sampler()
        self.next_sample = 0
        self.queues = {}
        self.held = {}
        self.running = {}
        self.events = events
        self.pool = ThreadPoolExecutor(max_workers=self.MAX_ACTIVE, thread_name_prefix='AstroArchive-task')
        self.tasks = {}
        self.lock = threading.RLock()
        self.notification = None
        self.restarting = False
        self.inflight = 0
        self.idle = threading.Condition(self.lock)
        self.update_cleanups = {}
        self.store = store
        self.pending = {}
        self.retrying = {}
        self.recoverable = set()
        self.suspended = set()
        if store:
            with store.db() as db:
                for ident, title, raw in db.execute('SELECT * FROM interrupted_tasks ORDER BY rowid'):
                    kind = self.core.astro_core_recovery_kind(raw,len(raw)) if isinstance(raw,bytes) else 0
                    try:
                        data = json.loads(raw) if kind else {}
                    except (ValueError,RecursionError):
                        kind, data = 0, {}
                    self.pending[ident] = (str(title),kind,data)

    def _record(self, ident, title, recovery):
        if not self.store:
            return
        raw = json.dumps(recovery, separators=(',',':')).encode()
        allowed = self.core.astro_core_recovery_kind(raw,len(raw))
        with self.store.db() as db:
            db.execute('INSERT OR REPLACE INTO interrupted_tasks VALUES(?,?,?)',
                       (ident, title, raw if allowed else b'{}'))
        if allowed:
            self.recoverable.add(ident)
        else:
            self.recoverable.discard(ident)

    def forget(self, ident):
        with self.lock:
            if self.store:
                with self.store.db() as db:
                    db.execute('DELETE FROM interrupted_tasks WHERE id=?',(ident,))
            self.pending.pop(ident,None)
            self.recoverable.discard(ident)

    def _finish_record(self, task):
        ident = task['id']
        previous = self.retrying.pop(ident,None)
        try:
            if previous and task['state']=='blocked':
                self.pending[ident] = previous if ident in self.recoverable else (task['title'],0,{})
            elif ident not in self.suspended or task['state'] != 'cancelled':
                self.forget(ident)
        except sqlite3.Error as error:
            task.update(state='blocked', problem=str(error), canStop=True)
        self.suspended.discard(ident)
        self.recoverable.discard(ident)

    def _resources(self, now):
        from Core.native import Resources
        if now >= self.next_sample:
            try:
                sample = self.sampler.read()
                self.cpu = int(sample['totalCpuPercent'] or 0)
                self.others = max(0, self.cpu - int(sample['cpuPercent'] or 0))  # a task must not slow down for its own load
                self.available = max(0, sample['totalRamBytes'] - sample['usedRamBytes']) // 1048576
                if not sample['totalRamBytes']:
                    self.available = 0xffffffff
            except OSError:
                self.cpu, self.others, self.available = 0, 0, 0xffffffff
            self.next_sample = now + .5
        config = self.settings.value if self.settings is not None else {}
        active = self.running.values()
        return Resources(config.get('workers', 4), config.get('memoryMb', 1024),
                         sum(g.workers for g in active), sum(g.memory_mb for g in active),
                         any(self.tasks[i]['section'] == 'archive' for i in self.running),
                         self.cpu, self.available)

    def _take(self, key, ident):
        queue = self.queues[key]
        item = queue.pop(ident)
        if not queue:
            del self.queues[key]
        return item

    def dispatch(self):
        """Rust избира от челото на всяка опашка без изчакване в Qt."""
        from Core.native import Request, schedule
        with self.lock:
            while self.queues and len(self.running) < self.MAX_ACTIVE and not self.restarting:
                if any(self.tasks[i]['section'] == 'analysis' for i in self.running):
                    return
                now = time.monotonic()
                heads = sorted((next(iter(q.values()))[0], key) for key, q in self.queues.items())
                requests = [Request(priority, kind, min(0xffffffff, int((now - stamp) * 1000)))
                            for stamp, (priority, kind) in heads]
                try:
                    grant = schedule(self.core, self._resources(now), requests)
                except Exception as error:
                    # Нито една неприета задача не трябва да блокира изхода.
                    for queue in list(self.queues.values()):
                        for ident in list(queue):
                            task = self.tasks[ident]
                            self._cancel(task, failure=str(error))
                    return
                if grant is None:
                    return
                key = heads[grant.index][1]
                ident = next(iter(self.queues[key]))
                _, execute, skip = self._take(key, ident)
                task = self.tasks[ident]
                cancel = task['cancel']
                cancel.workers, cancel.memory_mb = grant.workers, grant.memory_mb
                task.update(queued=False, phase='Подготовка', workers=grant.workers, memoryMb=grant.memory_mb)
                self.running[ident] = grant
                try:
                    self.pool.submit(execute)
                except RuntimeError as error:
                    self.running.pop(ident)
                    task.update(state='blocked', problem=str(error), finished=time.time(), canStop=True)
                    task.pop('updateCleanup', None)
                    self._skipped(task, skip)
                    self.idle.notify_all()

    def _skipped(self, task, skip):
        self._finish_record(task)
        if skip:
            try:
                skip()
            except Exception as error:
                task.update(state='blocked', problem=str(error), canStop=True)

    def _cancel(self, task, failure=None):
        cancel = task['cancel']
        cancel.set()
        task.update(paused=False, pauseRequested=False)
        self.idle.notify_all()
        if not task.get('queued'):
            return
        ident = task['id']
        _, _, skip = self.held.pop(ident) if ident in self.held else self._take(cancel.queue_key, ident)
        task.pop('updateCleanup', None)
        task.update(state='cancelled', queued=False, canStop=False, finished=time.time(), phase='Отменена')
        if failure is not None:
            task.update(state='blocked', problem=failure, phase='Грешка при планиране', canStop=True)
        self._skipped(task, skip)
        self.idle.notify_all()

    def pause(self, ident, paused=True):
        with self.idle:
            task = self.tasks.get(ident)
            if not task or task['state'] != 'running' or self.restarting or task['cancel'].is_set():
                return dict(requested=False)
            if task['pauseRequested'] == paused:
                return dict(requested=True)
            task['pauseRequested'] = paused
            if task['queued']:
                key = task['cancel'].queue_key
                if paused:
                    self.held[ident] = self._take(key, ident)
                else:
                    _, execute, skip = self.held.pop(ident)
                    self.queues.setdefault(key, {})[ident] = (time.monotonic(), execute, skip)
                task['paused'] = paused
                self.dispatch()
            elif not paused:
                task['paused'] = False
            self.idle.notify_all()
        self.publish()
        return dict(requested=True)

    def stop_accepting(self):
        """При принудителен изход не изпълняваме неизпочнатите операции."""
        with self.idle:
            self.restarting = True
            for task in self.tasks.values():
                if task['state'] == 'running':
                    if task['id'] in self.recoverable and not task['cancel'].is_set():
                        self.suspended.add(task['id'])
                    self._cancel(task)

    def submit(self,section,title,work,tier='normal',*,on_update_cancel=None,on_skip=None,recovery=None,retry=None):
        ident=retry or uuid.uuid4().hex;cancel=TaskControl(self,ident)
        if tier not in ('important','normal','ambient'):tier='normal'
        task=dict(id=ident,section=section,title=title,tier=tier,state='running',progress=0,stepProgress=0,phase='Подготовка',step=1,steps=1,started=time.time(),cancel=cancel,canStop=True)
        def progress(done,total,step):
            cancel.checkpoint()
            share=min(.99,done/max(1,total))  # 100 % is only for a finished task
            with self.lock:task.update(progress=share,stepProgress=share,phase=step,done=done,total=total)
            self.publish()
        def execute():
            try:
                try:
                    cancel.checkpoint()
                except InterruptedError:
                    if on_skip:
                        on_skip()
                    raise
                value=work(cancel,progress)
                with self.lock:
                    task.update(state='completed',progress=1,result=value,finished=time.time(),canStop=False)
                    # A successful retry clears earlier failures in the same section.
                    for other in self.tasks.values():
                        if other is not task and other['section']==section and other['state']=='blocked':
                            other.update(state='cancelled',finished=time.time(),canStop=False,cleared=True)
                    if tier=='important':
                        self.notification=dict(id=int(time.time()*1000),kind='completed',section=section,title=title,summary='Задачата приключи.',details=[task['phase']],tier=tier)
                self.events.emit('python.task.finished',id=ident,section=section,title=title,tier=tier)
            except InterruptedError:
                with self.lock:task.update(state='cancelled',finished=time.time(),canStop=False)
            except Exception as error:
                with self.lock:task.update(state='blocked',problem=str(error),finished=time.time(),canStop=True)
                self.events.emit('action.problem',id=ident,section=section,message=str(error))
            finally:
                with self.idle:
                    if task['state'] == 'running':
                        task.update(state='blocked', problem='Задачата е прекъсната.', finished=time.time(), canStop=True)
                    task.pop('updateCleanup', None)
                    task.update(paused=False, pauseRequested=False)
                    self._finish_record(task)
                    self.running.pop(ident)
                    self.idle.notify_all()
                    self.dispatch()
            self.publish()
        with self.lock:
            if self.restarting:
                raise RuntimeError('Програмата се рестартира. Нова задача не може да бъде започната.')
            if on_update_cancel is not None:
                task['updateCleanup'] = on_update_cancel
            if retry is not None and (retry not in self.pending or not self.pending[retry][1]):
                raise ValueError('Задачата вече е обработена или изисква ръчна проверка.')
            self._record(ident,title,recovery)
            if retry is not None:
                self.retrying[ident] = self.pending.pop(ident)
            self.tasks[ident] = task
            task.update(queued=True, paused=False, pauseRequested=False, phase='Изчакване на ресурси')
            cancel.queue_key = (('ambient','normal','important').index(tier),
                                {'archive':1, 'analysis':2, 'tools':3}.get(section,0))
            self.queues.setdefault(cancel.queue_key, {})[ident] = (time.monotonic(), execute, on_skip)
            self.dispatch()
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
        return bool(self.inflight or self.running or self.queues or self.held)
    def can_suspend(self):
        with self.lock:
            active = {i for i,t in self.tasks.items() if t['state']=='running'}
            return bool(active and active <= self.recoverable and not self.inflight and not self.update_cleanups)

    def begin_restart(self, *, cancel_work=False, suspend=False):
        with self.lock:
            if self.restarting:raise RuntimeError('Вече се изпълнява рестартиране.')
            if not cancel_work and not (suspend and self.can_suspend()) and (self.has_running_work() or self.update_cleanups):
                raise ValueError('Има активни задачи или операции. Изчакай приключването им.')
            self.restarting=True
    def cancel_for_update(self, timeout=60):
        with self.idle:
            running = [task for task in self.tasks.values() if task['state'] == 'running']
            for task in running:
                cleanup = task.get('updateCleanup')
                if cleanup is not None:
                    self.update_cleanups[task['id']] = cleanup
                self._cancel(task)
            if not self.idle.wait_for(lambda: not self.has_running_work(), timeout):
                raise TimeoutError('Задачите още приключват. Опитай обновяването отново.')
        for ident, cleanup in list(self.update_cleanups.items()):
            if self.tasks[ident]['state'] != 'completed':
                cleanup()
            del self.update_cleanups[ident]
        if any(task['state'] == 'blocked' for task in running):
            raise OSError('Поне една задача завърши с грешка при спирането. Провери списъка със задачи.')
    def abort_restart(self):
        with self.lock:
            self.restarting=False
            self.dispatch()
    def snapshot(self):
        from itertools import islice
        with self.lock:
            latest = list(islice(reversed(self.tasks.values()), 80))
            tasks=[dict({k:v for k,v in t.items() if k not in ('cancel','result','updateCleanup')},percent=round(t['progress']*100),overallPercent=round(t['progress']*100),elapsedSeconds=int(time.time()-t['started']),detail=f"{t.get('done',0)} / {t.get('total',0)}") for t in reversed(latest)]
            waiting = sum(len(q) for q in self.queues.values())
            stopped = sum(self.tasks[i]['paused'] for i in self.running)
            active = len(self.running) - stopped
            paused = len(self.held) + stopped
            return dict(tasks=tasks, notification=self.notification, active=active, waiting=waiting, paused=paused,
                        workers=sum(g.workers for g in self.running.values()),
                        memoryMb=sum(g.memory_mb for g in self.running.values()),
                        state='running' if active or waiting or paused else 'idle')
    def cancel(self,ident=None):
        with self.lock:
            for key,t in self.tasks.items():
                if not ident or key==ident:
                    if t['state']=='running':
                        if key in self.recoverable and not t['queued']:
                            self.forget(key)
                            self.retrying.pop(key,None)
                        self._cancel(t)
                    elif t['state']=='blocked':t.update(state='cancelled',canStop=False)
            self.dispatch()
        self.publish()
        return dict(requested=True)
    def dismiss(self):
        with self.lock:self.notification=None
        self.publish();return dict(dismissed=True)

def parallel(function,arguments,workers,cancel,source=None):
    """Bound submitted work, rather than queuing an entire archive into RAM."""
    workers = min(workers, getattr(cancel, 'workers', workers))
    if hasattr(arguments,'__len__'):
        if not len(arguments):return
        workers=max(1,min(workers,len(arguments)))
    executor=ThreadPoolExecutor(max_workers=workers)
    pending={};iterator=iter(arguments)
    empty = object()
    next_item = empty
    try:
        while pending or iterator is not None:
            if cancel.is_set():raise InterruptedError('Задачата е отменена.')
            while iterator is not None and len(pending)<workers:
                if next_item is empty:
                    try:next_item=next(iterator)
                    except StopIteration:iterator=None;break
                argument = next_item
                if isinstance(cancel, TaskControl):
                    path = source(argument) if source else argument if isinstance(argument, (str, Path)) else None
                    if len(pending) >= cancel.width(workers, path):
                        break
                pending[executor.submit(function,argument)]=argument
                if isinstance(cancel, TaskControl):
                    cancel.pending_workers = len(pending)
                next_item = empty
            if not pending:break
            done,_=wait(pending,timeout=.2,return_when=FIRST_COMPLETED)
            for future in done:
                argument=pending.pop(future)
                if isinstance(cancel, TaskControl):
                    cancel.pending_workers = len(pending)
                yield argument,future.result()
    finally:
        executor.shutdown(wait=True,cancel_futures=True)
        if isinstance(cancel, TaskControl):
            cancel.pending_workers = 0
