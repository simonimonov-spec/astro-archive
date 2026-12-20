"""Преносими проекти. Пакетът никога не задава път за запис или команда."""
import hashlib
import json
import os
import shutil
import tempfile
import time
import uuid
import zipfile
from contextlib import nullcontext
from datetime import date
from pathlib import Path

from Backend.Archive import assets
from Backend.Archive.editing import edit_batch_lock
from Backend.Fits.images import IMAGES,component
from Backend.Foundation.runtime import within, stream_digest as _stream
from Backend.Plans.group_ops import _id,_json,_new_plan
from Backend.Plans.plans import LIMITS,validate
from Core.native import group_request

MAX_META = 32*1024*1024
FIELDS = ('name','description','notes','targets','framePolicy','goals','tasks','charts','materials','shown')


def _refs(rows,mapping):
    return [dict(source=r['source'],id=mapping[r['source'],r['id']]) for r in rows
            if (r['source'],r['id']) in mapping]


def _portable(doc):
    clean = {k:doc[k] for k in FIELDS if k in doc}
    clean.update(type='work',intake='manual',status='active')
    for task in clean.get('tasks',[]):
        task['remind'] = ''
    return validate(clean)


class Projects:
    def __init__(self,plans):
        self.plans = plans
        self.catalog = plans.catalog
        self.store = plans.store
        self.core = self.catalog.settings.core

    def _local(self,row):
        archive = row['archive']
        info = self.catalog.settings.archive(archive)
        if info.get('sharedSource') or info.get('ownerPlugin') or (
                self.catalog.shared_sources and self.catalog.shared_sources.get(archive)):
            raise ValueError('Използвай локален архив за преносимия проект.')
        return self.catalog.resolve(archive,row['relative'])

    def _collect(self,ident,refs,group):
        plans = self.plans
        with self.store.db() as db:
            db.execute('BEGIN')
            row = db.execute('SELECT document FROM plans WHERE id=?',(ident,)).fetchone()
            if not row:
                raise ValueError('Липсва група.')
            doc = dict(json.loads(row[0]),id=ident)
            nodes = plans._nodes(db,ident)
            scope = plans._scope(doc,group,nodes)
            if refs is not None:
                chosen = set(plans._refs(refs))
                if not chosen:
                    raise ValueError('Избери кадри.')
                scope['ids'] = [i for _,i in chosen]
            visible = self.catalog.search.group_links(db,scope,LIMITS['items']+1)
            keys = {(s,i) for s,i,_ in visible}
            if refs is not None:
                if not chosen.issubset(keys):
                    raise ValueError('Изборът е променен. Обнови списъка.')
                keys = chosen
            known = {(r['source'],r['ref']):dict(r) for r in db.execute(
                'SELECT * FROM project_links WHERE plan=?',(ident,))}
            table = 'plan_snapshot' if doc.get('snapshotAt') else 'plan_items'
            members = list(db.execute(f'SELECT grp,kind,ref FROM {table} WHERE plan=?',(ident,)))
            if refs is None and not group:
                for _,s,i in members:
                    if (s,i) in known and (s,i) not in keys and not db.execute(
                            f'SELECT 1 FROM {s} WHERE id=? AND deleted=0',(i,)).fetchone():
                        keys.add((s,i))
            if len(keys)>LIMITS['items']:
                raise ValueError('Избери до 20 000 файла. Проектът не е съкратен.')
            tokens = {pair:f'{n:032x}' for n,pair in enumerate(sorted(keys))}
            plan = _portable(doc)
            plan['shown'] = _refs(plan['shown'],tokens)
            groups = []
            for key,node in nodes.items():
                groups.append(dict(node,id=key))
            links = [[g,s,tokens[s,i]] for g,s,i in members if g and (s,i) in keys and nodes[g]['kind']=='manual']
            if len(links)+len(keys)-len({(s,i) for _,s,i in links})>LIMITS['items']:
                raise ValueError('Над 20 000 ръчни връзки. Избери по-малка част от групата.')
            exclusions = [[g,s,tokens[s,i]] for g,s,i in db.execute(
                "SELECT grp,kind,ref FROM plan_exclusions WHERE plan=? AND grp!=''",(ident,)) if (s,i) in keys]
            journal = []
            for night,raw in db.execute('SELECT night,document FROM plan_journal WHERE plan=? ORDER BY updated',(ident,)):
                entry = json.loads(raw)
                entry['attachments'] = _refs(entry['attachments'],tokens)
                journal.append(dict(entry,night=night))
            records = []
            for (s,i),token in tokens.items():
                r = db.execute(f'SELECT archive,relative FROM {s} WHERE id=? AND deleted=0',(i,)).fetchone()
                records.append((s,dict(r) if r else None,known.get((s,i))))
        return dict(version=1,plan=plan,groups=groups,links=links,exclusions=exclusions,journal=journal),records

    @staticmethod
    def _identity(path):
        st = path.stat()
        return [st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns]

    def pending(self):
        with self.store.db() as db:
            return [dict(row) for row in db.execute('SELECT id,direction,path FROM project_transfers ORDER BY rowid')]

    def _begin(self,direction,path,request):
        with self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT id,request FROM project_transfers WHERE direction=? AND path=?',
                             (direction,str(path))).fetchone()
            if row:
                if json.loads(row['request'])['options']!=request['options']:
                    raise ValueError('Има прекъснат пренос с други настройки. Отвори „Прекъснати проекти“.')
                return row['id']
            if direction=='export' and path.exists():
                raise ValueError('Избери нов файл с разширение .aaproj.')
            key = uuid.uuid4().hex
            db.execute('INSERT INTO project_transfers VALUES(?,?,?,?,NULL)',(key,direction,str(path),_json(request)))
            return key

    def _transfer(self,key):
        with self.store.db() as db:
            row = db.execute('SELECT * FROM project_transfers WHERE id=?',(key,)).fetchone()
        if not row:
            raise ValueError('Преносът вече е приключил.')
        return row

    def resume(self,key,cancel,progress):
        row = self._transfer(key)
        path = Path(row['path'])
        app_export = row['direction']=='export'
        root = self.plans.workflow.validate_folder(path.parent,create=False) if app_export else self.store.folder
        work = within(root,'.astroarchive-project-'+key,existing=False)
        work.mkdir(exist_ok=True)
        with edit_batch_lock(work):
            row = self._transfer(key)
            request=json.loads(row['request'])
            if cancel.is_set():
                raise InterruptedError()
            if app_export:
                count = self._export_checkpoint(row,request,path,work,cancel,progress)
                result = dict(count=count,path=str(path))
                with self.store.db() as db:
                    db.execute('DELETE FROM project_transfers WHERE id=?',(key,))
            else:
                result = self._load_checkpoint(key,path,request,work,cancel,progress)
        # Work contains copies. The destination and SQL transaction are committed by this point.
        shutil.rmtree(work,ignore_errors=True)
        return result

    def discard(self,key):
        row=self._transfer(key)
        root=Path(row['path']).parent if row['direction']=='export' else self.store.folder
        work=within(root,'.astroarchive-project-'+key,existing=False)
        if root.is_dir():
            work.mkdir(exist_ok=True)
            guard=edit_batch_lock(work)
        else:
            guard=nullcontext()
        with guard,self.store.db() as db:
            db.execute('DELETE FROM project_transfers WHERE id=?',(key,))
        if work.is_dir():
            shutil.rmtree(work)

    def export(self,ident,path,cancel,progress,include=False,refs=None,group=None):
        path = Path(path).resolve()
        if path.suffix.lower()!='.aaproj':
            raise ValueError('Избери файл с разширение .aaproj.')
        if cancel.is_set():
            raise InterruptedError()
        self.plans.workflow.validate_folder(path.parent)
        options = dict(id=ident,include=include,refs=refs,group=group)
        with self.store.db() as db:
            pending = db.execute("SELECT id,request FROM project_transfers WHERE direction='export' AND path=?",
                                 (str(path),)).fetchone()
        if pending:
            if json.loads(pending['request'])['options']!=options:
                raise ValueError('Има прекъснат износ с други настройки.')
            key=pending['id']
        else:
            if path.exists():
                raise ValueError('Избери нов файл с разширение .aaproj.')
            doc,records = self._collect(ident,refs,group)
            key = self._begin('export',path,dict(options=options,doc=doc,records=records))
        return self.resume(key,cancel,progress)['count']

    def _export_checkpoint(self,row,request,path,work,cancel,progress):
        key = row['id']
        include = request['options']['include']
        records = request['records']
        doc = request['doc']
        partial = work/'project.part'
        publication = json.loads(row['publication']) if row['publication'] else None
        if path.exists():
            if publication and self._identity(path)==publication:
                with zipfile.ZipFile(path) as check:
                    return len(self._read(check)['entries'])
            raise FileExistsError('Целевият файл е зает.')
        with self.store.db() as db:
            entries=[json.loads(r[0]) for r in db.execute(
                'SELECT document FROM project_transfer_parts WHERE transfer=? ORDER BY part',(key,))]
        if entries:
            group_request(self.core,project=dict(version=1,checkpoint=len(records),entries=entries))
        for index,(source,record,known) in enumerate(records):
            saved = work/f'{index}.data'
            if index<len(entries):
                entry=entries[index]
                if not include and entry.get('identity') is not None:
                    original=self._local(record) if record else None
                    if not original or not original.exists() or self._identity(original)!=entry['identity']:
                        raise ValueError('Оригиналът е променен след контролната точка.')
                continue
            if cancel.is_set():
                raise InterruptedError()
            try:
                original=self._local(record) if record else None
                if not original:
                    raise FileNotFoundError()
                identity=self._identity(original)
                with original.open('rb') as stream:
                    if include:
                        with saved.open('wb') as output:
                            sha=_stream(stream,cancel,output)
                            output.flush()
                            os.fsync(output.fileno())
                    else:
                        sha=_stream(stream,cancel)
                    size=stream.tell()
                if size!=identity[2] or self._identity(original)!=identity or (known and sha!=known['sha256']):
                    raise ValueError('Оригиналът е променен. Провери връзките на проекта.')
                name=original.name
            except FileNotFoundError:
                if not known or include:
                    raise ValueError('Липсва оригинал. Свържи проекта с архива преди износ.') from None
                size,sha,name,identity=known['size'],known['sha256'],known['name'],None
            entry=dict(key=index,source=source,size=size,sha256=sha,name=name,identity=identity)
            with self.store.db() as db:
                db.execute('INSERT INTO project_transfer_parts VALUES(?,?,?)',(key,index,_json(entry)))
            entries.append(entry)
            progress(index+1,len(records),'Проверка на оригиналите')
        doc.update(entries=[{k:v for k,v in entry.items() if k!='identity'} for entry in entries],embedded=include)
        group_request(self.core,project=dict(version=1,entries=doc['entries'],checkpoint=len(records)))
        raw=_json(doc).encode()
        if len(raw)>MAX_META:
            raise ValueError('Описанието на проекта е над 32 MiB.')
        with zipfile.ZipFile(partial,'w',allowZip64=True) as out:
            if include:
                for entry in entries:
                    index=entry['key']
                    with (work/f'{index}.data').open('rb') as stream,out.open(f'data/{index}','w',force_zip64=True) as target:
                        if _stream(stream,cancel,target)!=entry['sha256']:
                            raise ValueError('Подготвеното копие е променено.')
                    progress(index+1,len(entries),'Сглобяване на проекта')
            out.writestr('project.json',raw,compress_type=zipfile.ZIP_DEFLATED)
        with zipfile.ZipFile(partial) as check:
            self._read(check)
        with partial.open('r+b') as stream:
            os.fsync(stream.fileno())
        if cancel.is_set():
            raise InterruptedError()
        with self.store.db() as db:
            db.execute('UPDATE project_transfers SET publication=? WHERE id=?',(_json(self._identity(partial)),key))
        if os.name=='nt':
            partial.rename(path)
        else:
            os.link(partial,path)
        return len(entries)

    def _read(self,package):
        meta = package.getinfo('project.json')
        if meta.file_size>MAX_META:
            raise ValueError('Прекалено голямо описание.')
        doc = json.loads(package.read(meta))
        entries = doc['entries']
        if type(doc['embedded']) is not bool or not isinstance(entries,list):
            raise ValueError('Невалиден проект.')
        clean = [{k:e[k] for k in ('key','source','name','size','sha256')} for e in entries]
        group_request(self.core,project=dict(version=doc['version'],entries=clean))
        if [e['key'] for e in clean]!=list(range(len(clean))):
            raise ValueError('Невалидни номера на файловете.')
        if len(package.infolist())!=1+(len(clean) if doc['embedded'] else 0):
            raise ValueError('Неочаквано съдържание на проекта.')
        for e in clean:
            if doc['embedded']:
                member = package.getinfo(f"data/{e['key']}")
                if member.file_size!=e['size'] or member.compress_type!=zipfile.ZIP_STORED:
                    raise ValueError('Невалиден размер или компресия на оригинал.')
        doc['entries'] = clean
        doc['plan'] = _portable(doc['plan'])
        group_request(self.core,progress=dict(goals=[],tasks=doc['plan']['tasks']))
        groups = {}
        for node in doc['groups']:
            key = node['id']
            if not isinstance(key,str) or not key or key in groups or len(key)>80:
                raise ValueError('Невалидна подгрупа.')
            filters = node.get('filters',{})
            if not isinstance(filters,dict) or set(filters)-{'category','filter','night','nightFrom','nightTo','telescope','kind','text','tag','exposureMin','exposureMax'}:
                raise ValueError('Непознато условие.')
            if filters:
                self.plans._validate_conditions(filters)
            groups[key] = dict(name=node['name'],kind=node['kind'],filters=filters,
                               parent=node.get('parent',''),match=node.get('match','all'))
            if groups[key]['match'] not in ('any','all'):
                raise ValueError('Непознат режим на подгрупа.')
        self.plans._tree(groups)
        for key in groups:
            self.plans._tree(groups,edit=key,checkName=True)
        doc['groups'] = groups
        materials = doc['plan']['materials']
        if materials and groups.get(materials,{}).get('kind')!='manual':
            raise ValueError('Невалидна група за материали.')
        valid = {(e['source'],f"{e['key']:032x}") for e in clean}
        for rows in (doc['links'],doc['exclusions']):
            if len({tuple(r) for r in rows})!=len(rows):
                raise ValueError('Повторена връзка в проекта.')
        for g,s,i in doc['links']+doc['exclusions']:
            if g not in groups or (s,i) not in valid:
                raise ValueError('Невалидна връзка към подгрупа.')
        if any(groups[g]['kind']!='manual' for g,_,_ in doc['links']):
            raise ValueError('Невалидна ръчна връзка.')
        root = valid-{(s,i) for _,s,i in doc['links']}
        doc['links'].extend(['',s,i] for s,i in root)
        if len(doc['links'])>LIMITS['items']:
            raise ValueError('Над 20 000 ръчни връзки.')
        for n,entry in enumerate(doc['journal']):
            night = date.fromisoformat(entry['night']).isoformat()
            doc['journal'][n] = dict(group_request(self.core,journal=entry),night=night)
        for item in [doc['plan'],*doc['journal']]:
            if any((r['source'],r['id']) not in valid for r in item.get('attachments',item.get('shown',[]))):
                raise ValueError('Невалидна връзка към материал.')
        return doc

    def inspect(self,path):
        with zipfile.ZipFile(path) as package:
            doc = self._read(package)
        return dict(name=doc['plan']['name'],count=len(doc['entries']),embedded=doc['embedded'],
                    size=sum(e['size'] for e in doc['entries']))

    def _find(self,entries,cancel,progress):
        # Едно четене на кандидат. Имената не участват в избора.
        found,locations = {},{}
        reserved = {(e['source'],e['ref']) for e in entries if 'ref' in e}
        for source in ('files','assets'):
            wanted = {(e['size'],e['sha256']) for e in entries if e['source']==source}
            if not wanted:
                continue
            sizes = list({n for n,_ in wanted})
            with self.store.db() as db:
                rows = db.execute(f"""SELECT id,archive,relative,size,mtime,fingerprint FROM {source}
                    WHERE deleted=0 AND size IN (SELECT value FROM json_each(?))""",(_json(sizes),))
                for row in rows:
                    if cancel.is_set():
                        raise InterruptedError()
                    try:
                        path = self._local(row)
                        stat = path.stat()
                        if stat.st_size!=row['size']:
                            continue
                        if row['fingerprint'] and stat.st_mtime_ns==row['mtime'] and (stat.st_size,row['fingerprint']) not in wanted:
                            continue
                        with path.open('rb') as stream:
                            sha = _stream(stream,cancel)
                    except InterruptedError:
                        raise
                    except (ValueError,OSError,KeyError):
                        continue
                    if (stat.st_size,sha) in wanted:
                        key = source,stat.st_size,sha
                        found.setdefault(key,[]).append(dict(source=source,id=row['id'],size=stat.st_size,sha256=sha))
                        locations[row['id']] = row['archive']+' · '+row['relative']
        request = []
        pairs = 0
        for e in entries:
            matches = found.get((e['source'],e['size'],e['sha256']),[])
            if e.get('ref'):
                current = [m for m in matches if m['id']==e['ref']]
                matches = current or [m for m in matches if (m['source'],m['id']) not in reserved]
            pairs += len(matches)
            if pairs>75000:
                raise ValueError('Твърде много еднакви копия. Раздели проекта на по-малки части.')
            request.append(dict(e,matches=matches))
        states = group_request(self.core,project=dict(version=1,entries=request))
        for state,e in zip(states,entries):
            state.update(e,choices={i:locations[i] for i in state.pop('ids')})
            state['link'] = next(iter(state['choices'])) if state['status']=='linked' else None
        progress(len(entries),len(entries),'Проверени връзки')
        return states

    def _publish_original(self,key,root,source,target,sha,cancel):
        part=int(source.parent.name)
        with self.store.db() as db:
            row=db.execute('SELECT document FROM project_transfer_parts WHERE transfer=? AND part=?',(key,part)).fetchone()
            if row:
                saved=json.loads(row[0])
                if saved['sha256']!=sha:
                    raise ValueError('Архивното копие не съвпада с контролната точка.')
                target=within(root,saved['relative'],existing=False)
            else:
                saved=dict(relative=target.relative_to(root).as_posix(),sha256=sha)
                db.execute('INSERT INTO project_transfer_parts VALUES(?,?,?)',(key,part,_json(saved)))
        if target.exists():
            with target.open('rb') as stream:
                if _stream(stream,cancel)!=sha:
                    raise FileExistsError('На мястото на архивното копие има друг файл.')
            return target
        target.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.astroarchive-project-',dir=target.parent) as temp:
            partial=Path(temp)/'original.part'
            with source.open('rb') as stream,partial.open('xb') as output:
                if _stream(stream,cancel,output)!=sha:
                    raise ValueError('Подготвеният оригинал е променен.')
                output.flush()
                os.fsync(output.fileno())
            if os.name=='nt':
                partial.rename(target)
            else:
                os.link(partial,target)
        return target

    def _unpack(self,key,package,states,archive,work,cancel,progress):
        cfg = self.catalog.settings.archive(archive)
        if cfg.get('sharedSource') or cfg.get('ownerPlugin') or self.catalog.is_reference(archive) or (
                self.catalog.shared_sources and self.catalog.shared_sources.get(archive)):
            raise ValueError('Избери локален архив, който пази копия.')
        pending = [s for s in states if s['status']=='missing']
        images,materials = [],[]
        for n,s in enumerate(pending,1):
            suffix = Path(s['name']).suffix.lower()
            dest = work/str(s['key'])
            dest.mkdir(exist_ok=True)
            filename = component(Path(s['name']).stem)+suffix
            if os.name=='nt' and os.path.isreserved(filename):
                filename = '_'+filename
            target = dest/filename
            if s['source']=='files' and suffix in IMAGES:
                images.append(target)
            elif s['source']=='assets' and assets.is_asset(target):
                materials.append((target,{}))
            else:
                raise ValueError('Неподдържан формат в проекта.')
            if target.exists():
                with target.open('rb') as cached:
                    valid=_stream(cached,cancel)==s['sha256']
                if not valid:
                    raise ValueError('Подготвеното копие е променено.')
            else:
                partial=dest/'original.part'
                with package.open(f"data/{s['key']}") as stream,partial.open('wb') as out:
                    if _stream(stream,cancel,out)!=s['sha256']:
                        raise ValueError('Повреден оригинал в проекта.')
                    out.flush()
                    os.fsync(out.fileno())
                partial.replace(target)
            progress(n,len(pending),'Проверка на копията')
        for batch,method in ((images,self.catalog.import_files),(materials,self.catalog.import_assets)):
            if batch:
                root=self.catalog.copy_root(archive)
                def publish(source,target,sha):
                    return self._publish_original(key,root,source,target,sha,cancel)
                result = method(batch,cancel,progress,forced_archive=archive,mode='copy',checkpoint=publish)
                if result['errors']:
                    raise ValueError('Не всички файлове са внесени. Вече проверените копия остават в архива.')

    def load(self,path,cancel,progress,archive=None):
        path = Path(path).resolve(strict=True)
        if cancel.is_set():
            raise InterruptedError()
        identity=self._identity(path)
        root=str(self.catalog.copy_root(archive)) if archive else None
        with zipfile.ZipFile(path) as package:
            self._read(package)
            signature=hashlib.sha256(package.read('project.json')).hexdigest()
        key=self._begin('import',path,dict(options=dict(archive=archive),identity=identity,
                                          signature=signature,root=root))
        return self.resume(key,cancel,progress)

    def _load_checkpoint(self,key,path,request,work,cancel,progress):
        archive=request['options']['archive']
        if self._identity(path)!=request['identity']:
            raise ValueError('Пакетът е сменен след започване на вноса.')
        if archive and str(self.catalog.copy_root(archive))!=request['root']:
            raise ValueError('Местоположението на целевия архив е променено.')
        with zipfile.ZipFile(path) as package:
            doc = self._read(package)
            if hashlib.sha256(package.read('project.json')).hexdigest()!=request['signature']:
                raise ValueError('Описанието на пакета е променено.')
            states = self._find(doc['entries'],cancel,progress)
            if archive and doc['embedded'] and any(s['status']=='missing' for s in states):
                self._unpack(key,package,states,archive,work,cancel,progress)
                states = self._find(doc['entries'],cancel,progress)
        if self._identity(path)!=request['identity']:
            raise ValueError('Пакетът е сменен по време на вноса.')
        links = {(s['source'],f"{s['key']:032x}"):s['link'] or uuid.uuid4().hex for s in states}
        groups = {'':''}
        groups.update({key:_id('group') for key in doc['groups']})
        plan = doc['plan']
        plan['materials'] = groups[plan['materials']]
        plan['shown'] = _refs(plan['shown'],links)
        with self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            ident = _new_plan(self.plans,db,plan)
            for pos,(key,node) in enumerate(doc['groups'].items()):
                node['parent'] = groups[node['parent']]
                db.execute('INSERT INTO plan_groups VALUES(?,?,?,?)',(groups[key],ident,_json(node),pos))
            now = time.time()
            db.executemany('INSERT INTO plan_items VALUES(?,?,?,?,?,?)',
                [(_id('item'),ident,groups[g],s,links[s,i],now) for g,s,i in doc['links']])
            db.executemany('INSERT INTO plan_exclusions VALUES(?,?,?,?)',
                [(ident,groups[g],s,links[s,i]) for g,s,i in doc['exclusions']])
            for entry in doc['journal']:
                night = entry.pop('night')
                entry['attachments'] = _refs(entry['attachments'],links)
                db.execute('INSERT INTO plan_journal VALUES(?,?,?,?,1,?)',
                           (uuid.uuid4().hex,ident,night,_json(entry),now))
            db.executemany('INSERT INTO project_links VALUES(?,?,?,?,?,?)',
                [(ident,s['source'],links[s['source'],f"{s['key']:032x}"],s['name'],s['size'],s['sha256']) for s in states])
            if cancel.is_set():
                raise InterruptedError()
            db.execute('DELETE FROM project_transfers WHERE id=?',(key,))
        self.catalog.events.emit('plans.changed',id=ident)
        return dict(id=ident,linked=sum(bool(s['link']) for s in states),total=len(states))

    def scan(self,ident,cancel,progress):
        with self.store.db() as db:
            entries = [dict(row,key=n) for n,row in enumerate(db.execute(
                'SELECT source,ref,name,size,sha256 FROM project_links WHERE plan=? ORDER BY name,ref',(ident,)))]
        return self._find(entries,cancel,progress)

    def reconnect(self,ident,choices,cancel,progress):
        # Повторна проверка след избора. Обновяваме всички връзки заедно.
        changes = {}
        with self.catalog.operation_lock,self.store.db() as db:
            for n,(old,new) in enumerate(choices.items(),1):
                source,ref = old
                if source not in ('files','assets'):
                    raise ValueError('Непознат вид файл.')
                row = db.execute(f"""SELECT f.archive,f.relative,l.sha256 FROM project_links l
                    JOIN {source} f ON f.id=? AND f.deleted=0
                    WHERE l.plan=? AND l.source=? AND l.ref=?""",(new,ident,source,ref)).fetchone()
                if not row:
                    raise ValueError('Списъкът е променен. Потърси отново.')
                with self._local(row).open('rb') as stream:
                    if _stream(stream,cancel)!=row['sha256']:
                        raise ValueError('Файлът не съвпада с оригинала.')
                changes[old] = new
                progress(n,len(choices),'Свързване с оригиналите')
            db.execute('BEGIN IMMEDIATE')
            self.plans._editable(db,ident)
            for (s,ref),new in changes.items():
                if db.execute('SELECT 1 FROM project_links WHERE plan=? AND source=? AND ref=?',(ident,s,new)).fetchone():
                    raise ValueError('Файлът вече е свързан с друг запис.')
                if not db.execute('UPDATE project_links SET ref=? WHERE plan=? AND source=? AND ref=?',
                                  (new,ident,s,ref)).rowcount:
                    raise ValueError('Списъкът е променен. Потърси отново.')
                for table in ('plan_items','plan_exclusions'):
                    db.execute(f'UPDATE OR IGNORE {table} SET ref=? WHERE plan=? AND kind=? AND ref=?',(new,ident,s,ref))
                    db.execute(f'DELETE FROM {table} WHERE plan=? AND kind=? AND ref=?',(ident,s,ref))
            for table,field,column in [('plans','shown','id'),('plan_journal','attachments','plan')]:
                for key,raw in db.execute(f'SELECT id,document FROM {table} WHERE {column}=?',(ident,)).fetchall():
                    doc = json.loads(raw)
                    changed = False
                    for ref in doc.get(field,[]):
                        old = ref['source'],ref['id']
                        if old in changes:
                            ref['id'] = changes[old]
                            changed = True
                    if changed:
                        revision = ',revision=revision+1' if table=='plan_journal' else ''
                        db.execute(f'UPDATE {table} SET document=?{revision} WHERE id=?',(_json(doc),key))
            if cancel.is_set():
                raise InterruptedError()
            self.plans._touch(db,ident)
        self.catalog.events.emit('plans.changed',id=ident)
        return len(changes)
