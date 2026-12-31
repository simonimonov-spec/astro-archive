"""Restricted host I/O for external processing plugins, with owned workspaces."""
from __future__ import annotations
import json,os,re,shutil,threading,uuid
from pathlib import Path
from Backend.Foundation.runtime import within,atomic_json,read_json,digest
from Backend.Fits.images import FITS,metadata
from Backend.Preparation.provenance import context

class Exchange:
    def __init__(self,service):self.service=service;self.lock=threading.RLock()
    def root(self,owner):
        if not re.fullmatch('[a-z][a-z0-9_-]{0,63}',owner):raise ValueError('Невалиден плъгин.')
        root=self.service.store.folder/'PluginWork'/owner;root.mkdir(parents=True,exist_ok=True);return root
    def session(self,owner,ident):
        if not re.fullmatch('[0-9a-f]{32}',ident):raise ValueError('Невалидна работна сесия.')
        folder=within(self.root(owner),ident);document=read_json(within(folder,'session.json'))
        if not document or document.get('owner')!=owner or document.get('id')!=ident:raise ValueError('Сесията не принадлежи на добавката.')
        return folder,document
    def invoke(self,owner,action,p,cancel=None,progress=None):
        if action=='begin':return self.begin(owner)
        if action=='stage':return self.stage(owner,p['ids'],cancel,progress,p.get('session'))
        if action=='archives':return dict(archives=self.stack_archives())
        if action=='measure':
            from Backend.Analysis.quality import measure_centre
            folder,_=self.session(owner,p['session']);others=p.get('others') or []
            if not isinstance(others,list) or len(others)>100:raise ValueError('Прекалено много файлове за сравнение.')
            files=[within(folder,relative) for relative in [p['relative'],*others]]
            if any(f.suffix.lower() not in FITS for f in files):raise ValueError('Избери FITS резултат.')
            return measure_centre(files[0],p.get('side'),files[1:])
        if action=='describe':
            ids=p.get('ids',[])
            if not isinstance(ids,list) or len(ids)>50000 or any(not isinstance(i,str) or len(i)>80 for i in ids):raise ValueError('Невалиден подбор.')
            ids=list(dict.fromkeys(ids));rows=[]
            # Read only the selected metadata, never serialize the whole archive.
            with self.service.store.db() as db:
                for at in range(0,len(ids),500):
                    batch=ids[at:at+500];marks=','.join('?' for _ in batch)
                    for record in db.execute("SELECT f.*,d.decision,json_extract(f.meta,'$.headers.BAYERPAT') AS bayer,json_remove(f.meta,'$.headers','$.sourceFiles') AS summary FROM files f LEFT JOIN decisions d ON d.file=f.id WHERE f.deleted=0 AND f.id IN ("+marks+")",batch):
                        row=dict(record);bayer=row.pop('bayer');row['meta']=json.loads(row.pop('summary'));rows.append(dict(self.service.row(row),cfa=bool(bayer)))
            return dict(rows=rows)
        if action=='choose':
            kind=p.get('kind');exe=kind=='executable'
            if kind not in ('executable','master'):raise ValueError('Невалиден избор.')
            path=self.service.dialogs.choose('file',title='Siril CLI' if exe else 'Калибрационен master FITS',filetypes=[('Програма' if exe else 'FITS','*.exe' if exe else '*.fit *.fits *.fts *.fz')])
            return dict(path=path or '')
        if action=='graph':return self.service.provenance(p['id'])
        if action=='navigate':
            row=self.service.catalog.record(p['id']);return dict(navigation=dict(archiveId=row['archive'],relativePath=Path(row['relative']).parent.as_posix()))
        if action=='preview':
            folder,_=self.session(owner,p['session']);path=within(folder,p['relative'])
            if path.suffix.lower() not in FITS:raise ValueError('Избери FITS резултат.')
            return self.service.viewer.preview_file(path,min(1000,max(200,int(p.get('edge') or 1000))),levels=p.get('levels'),centre=bool(p.get('centre')))
        if action=='open':
            folder,_=self.session(owner,p['session']);return self.service.viewer.open(within(folder,p['relative']),can_navigate=False)
        if action=='import':return self.import_result(owner,p)
        if action=='discard':return self.discard(owner,p['session'])
        if action=='master':
            folder,_=self.session(owner,p['session']);source=Path(p['path'])
            if source.suffix.lower() not in FITS or not source.is_file() or source.is_symlink():raise ValueError('Невалиден master FITS.')
            name=p['kind']
            if name not in ('dark','flat','bias'):raise ValueError('Невалидна калибрация.')
            target=within(folder,'master-'+name+'.fit',existing=False)
            with target.open('xb') as output,source.open('rb') as input_:shutil.copyfileobj(input_,output,4*1024*1024)
            if digest(target)!=digest(source):raise OSError('Master копието не съвпада.')
            return dict(relative=target.name)
        raise ValueError('Непозната операция за външна обработка.')
    def begin(self,owner):
        """An empty work session, to be filled part by part."""
        session=uuid.uuid4().hex;folder=self.root(owner)/session;(folder/'source').mkdir(parents=True)
        atomic_json(folder/'session.json',dict(owner=owner,id=session,sources=[],state='ready'));return dict(session=session,folder=str(folder))
    def stage(self,owner,ids,cancel=None,progress=None,session=None):
        """Checked work copies of archive frames, in a new session or added to ``session``. A frame staged
        again keeps its number, so the parts of a night can be copied, used and cleaned one by one."""
        ids=list(dict.fromkeys(ids));catalog=self.service.catalog
        if not ids:raise ValueError('Няма избрани кадри.')
        records=[catalog.record(i) for i in ids]
        if any(r.get('decision')=='excluded' for r in records):raise ValueError('Изключен кадър не може да бъде подаден автоматично.')
        root=self.root(owner);size=sum(r['size'] for r in records);free=shutil.disk_usage(root).free
        if size+catalog.RESERVE>free:raise OSError(f'Няма място за работните копия: нужни {size/1e9:.1f} GB, свободни {max(0,free-catalog.RESERVE)/1e9:.1f} GB.')
        with self.lock:
            document=self.session(owner,session)[1] if session else dict(sources=[])
            if len({r['meta']['object'] for r in records}|{s['meta']['object'] for s in document['sources']})!=1:raise ValueError('Една сесия трябва да съдържа един обект.')
            new=not session;session=session or self.begin(owner)['session'];folder,document=self.session(owner,session)
            known={s['id']:s for s in document['sources']};at=document.get('reserved',len(known));numbers={}
            for row in records:
                if row['id'] in known:numbers[row['id']]=known[row['id']]['number']
                else:at+=1;numbers[row['id']]=at
            document['reserved']=at;atomic_json(folder/'session.json',document)
        added=[];source=folder/'source';source.mkdir(exist_ok=True)
        try:
            catalog.bring([r['id'] for r in records],cancel,progress)
            for index,row in enumerate(records,1):
                if cancel and cancel.is_set():raise InterruptedError('Копирането е спряно.')
                path=catalog.path(row['id']);number=numbers[row['id']]
                if path.suffix.lower() not in FITS:raise ValueError('Автоматичното стакване приема FITS кадри.')
                name=f'input_{number:06d}.fit';target=source/name;fingerprint=digest(path)
                added.append(dict(id=row['id'],number=number,name=name,meta=row['meta'],size=row['size'],mtime=row['mtime'],fingerprint=fingerprint))
                with target.open('wb') as output,path.open('rb') as input_:shutil.copyfileobj(input_,output,4*1024*1024)
                if digest(target)!=fingerprint:raise OSError('Работното копие не съвпада.')
                if progress:progress(index,len(records),'Проверени работни копия за външния процес')
            with self.lock:
                _,document=self.session(owner,session);kept={s['id'] for s in added}
                document['sources']=sorted([s for s in document['sources'] if s['id'] not in kept]+added,key=lambda s:s['number']);atomic_json(folder/'session.json',document)
            return dict(session=session,folder=str(folder),sources=added)
        except BaseException:
            for item in added:(source/item['name']).unlink(missing_ok=True)
            if new:
                try:self.discard(owner,session)
                except (OSError,ValueError):pass
            raise
    def discard(self,owner,ident):
        folder,document=self.session(owner,ident)
        root=self.root(owner).resolve()
        if folder.is_symlink() or getattr(folder,'is_junction',lambda:False)() or folder.resolve().parent!=root:
            raise ValueError('Работната папка не е собствена сесия на плъгина.')
        for parent,dirs,names in os.walk(folder,followlinks=False):
            for name in dirs+names:
                path=Path(parent)/name
                if path.is_symlink() or getattr(path,'is_junction',lambda:False)():raise ValueError('Работната папка съдържа връзка и е запазена за проверка.')
        shutil.rmtree(folder)
        return dict(removed=True)
    def import_result(self,owner,p):
        if not p.get('confirmed'):raise ValueError('Оцени и потвърди резултата преди прибиране.')
        with self.lock:
            folder,document=self.session(owner,p['session']);path=within(folder,p['relative']);catalog=self.service.catalog
            if path.suffix.lower() not in FITS or path.is_relative_to(folder/'source'):raise ValueError('Избери готов FITS резултат.')
            used=p.get('usedIds')
            if not isinstance(used,list) or not used or set(used)-{s['id'] for s in document['sources']}:raise ValueError('Неизвестна връзка с използваните кадри.')
            archive=self.stack_archive(p.get('archive'));sources=[catalog.record(i) for i in used];ctx=context(sources,True)
            # A new automation result must explicitly record its accepted contribution.
            if not ctx.get('provenanceOverride'):
                metas=[r['meta'] for r in sources];ctx['provenanceOverride']=dict(frames=sum(m.get('frames',1) for m in metas),totalExposure=sum(m['totalExposure'] for m in metas) if all(m.get('totalExposure') is not None for m in metas) else None)
            ctx['processing']=dict(plugin=owner,settings=p.get('settings',{}),excludedSources=[s['id'] for s in document['sources'] if s['id'] not in used])
            if p.get('report'):
                if len(json.dumps(p['report'],ensure_ascii=False))>20000:raise ValueError('Оценката за стака е прекалено голяма.')
                ctx['processing']['report']=p['report']
            fingerprint=digest(path);named=path.with_name(self.result_name(p.get('name')) or path.name)
            if named!=path:os.replace(path,named)  # the file enters the archive under its own name, not as result.fit
            try:result=catalog.import_files([named],threading.Event(),lambda *a:None,archive,ctx)
            finally:
                if named!=path:os.replace(named,path)
            if result['errors']:raise OSError('Стакът не е прибран: '+'; '.join(str(e.get('problem') if isinstance(e,dict) else e) for e in result['errors'][:3]))
            ids=result['imported']
            if not ids:
                with catalog.store.db() as db:ids=[r[0] for r in db.execute('SELECT id FROM files WHERE fingerprint=? AND archive=? AND deleted=0',(fingerprint,archive))]
            if len(ids)!=1:raise ValueError('Не може еднозначно да се свърже прибраният стак.')
            if not result['imported'] and set(catalog.record(ids[0])['meta'].get('sourceFiles',[]))!=set(used):raise ValueError('Идентичен файл вече съществува с други източници. Запазеният произход не е променен; работният резултат остава за преглед.')
            document.update(state='imported',result=ids[0],usedIds=used);atomic_json(folder/'session.json',document)
            return dict(id=ids[0],archiveId=archive,archiveName=self.service.settings.archive(archive).get('name',''),relativePath=catalog.record(ids[0])['relative'])
    def stack_archives(self):
        """Where a finished stack can go, in the order of the settings: the usable archives for stacks."""
        return [dict(id=a['id'],name=a.get('name') or a['id'],path=str(a.get('path') or '')) for a in self.service.settings.value['archives']
                if a.get('type',a.get('id'))=='stacks' and not a.get('hidden') and not a.get('ownerPlugin')
                and (a.get('sharedSource') or a.get('path') and a.get('storage','folder') in ('folder','program'))]
    def stack_archive(self,wanted=None):
        found=[a['id'] for a in self.stack_archives()]
        if not found:raise ValueError('Няма архив за стакове. Създай го и приеми стака отново; работният резултат е запазен.')
        if not wanted:return found[0]
        if wanted not in found:raise ValueError('Избраният архив за стакове вече не е наличен. Избери друг.')
        return wanted
    @staticmethod
    def result_name(value):
        if not value:return None
        name=re.sub(r'[<>:"/\\|?*\x00-\x1f]','_',str(value)).strip(' .')[:120].rstrip(' .')
        return name+'.fit' if name and set(name)-{'_'} else None
