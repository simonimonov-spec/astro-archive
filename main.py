"""Siril Auto: настройки → стакване → оценка на всяка вечер. Talks to the host via its SDK only.

The controller only wires the SDK to the tested modules: engine (Siril commands and process),
parts (the work folder of a night), scheduler (shared queue of group/merge jobs), ai_filter (optional
AI evaluator), slots (Siril workers and visual Siril), history (what was kept with each accepted
stack) and view (screens).

A night can be stacked several times: every attempt stays, with its settings and measurements, until one
is accepted. An attempt repeats only what its settings change: all of it, the stacking of the aligned
frames alone, or only putting the stacks of the groups together."""
from __future__ import annotations
import copy,json,math,os,re,shutil,threading,time,uuid
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor,wait,FIRST_COMPLETED
from .engine import (Engine,NotEnoughMemory,DEFAULTS,allocation,settings,migrate,as_stacks,as_frames,align_plan,stack_plan,align_key,stack_key,heading,
                     included,registration,rejection,space)
from . import ai_filter,parts as partlib,slots as slotlib,view
from .history import History
from .scheduler import Queue,active

FORMAT=3
# Kept for the whole program; every other setting belongs to the attempt of a night.
GLOBAL_KEYS=('executable','parallel','cpu','memory','combine','keep','archive','pattern')
DAY_KEYS=tuple(k for k in DEFAULTS if k not in GLOBAL_KEYS)
RESET_KEYS=('session','folder','parts','merge','mergeUsed','mergeInfo','results','shown','variants','aiRemovedIds','aiKey','masters','progress','problem','accepted')
RESERVE=1_000_000_000  # left free on the disk
PROFILES={'Стандартен':{},'Мозайка от няколко полета':dict(framing='max',overlap=True,feather=50)}
LIMIT=1_600_000  # characters of a picture: the program takes up to 2 MB for all the fields

def setup(context):
    controller=Controller(context);controller.register();controller.publish();return controller.stop

class Controller:
    def __init__(self,context,engine_factory=Engine):
        self.ctx=context;self.engine_factory=engine_factory;self.folder=Path(context.storage())
        self.lock=threading.RLock();self.publish_lock=threading.RLock();self.ai_lock=threading.Lock();self.copy_lock=threading.Lock()
        self.busy=False;self.closed=False;self.local_cancel=threading.Event();self.engines={};self.batch_allocations=[]
        self.last_publish=0.;self.confirm_until=0.;self.ai_available=False
        self.offered=False;self.images={};self.levels={};self.tables={};self.more=False;self.naming=False;self.console=False;self.history=History(self.folder/'History');self.old=None
        saved=dict(context.settings());self.profiles={k:v for k,v in (saved.get('profiles') or {}).items() if isinstance(v,dict)}
        initial=migrate(saved)
        try:self.options=settings(initial)
        except ValueError:self.options=settings(dict(executable=initial['executable']) if isinstance(initial.get('executable'),str) else {})
        if not self.options['executable']:
            candidate=Path(os.environ.get('ProgramFiles',r'C:\Program Files'))/'Siril/bin/siril-cli.exe'
            if candidate.is_file():self.options['executable']=str(candidate)
        self.state=dict(format=FORMAT,groups=[],asked=[],source='',selected='',phase='settings',slots=[],selectedSlot=1,graph=[],look='whole',metric='fwhm')
        saved=self.folder/'session.json'
        if saved.is_file():
            try:self.adopt(json.loads(saved.read_text(encoding='utf-8')))
            except (ValueError,OSError,KeyError,TypeError):pass

    def adopt(self,document):
        """The work saved before the program was closed. Of an older version only the work folders are taken over, to be cleaned."""
        if document.get('format')!=FORMAT:
            document=dict(orphanSessions=[*document.get('orphanSessions',[]),*(g['session'] for g in document.get('groups',[]) if g.get('session') and g['state'] not in ('approved','skipped'))])
        self.state.update(document)
        for row in self.state['groups']:
            for r in row.get('results',[]):r['settings']={k:r['settings'].get(k,DEFAULTS[k]) for k in DAY_KEYS}  # made by a version with other options
            if row['state'] in ('running','merging'):row.update(state='paused',problem='Работата е прекъсната. Готовите групи са запазени.')
        Queue([g for g in self.state['groups'] if g.get('parts')]).resume()
        for slot in self.state['slots']:slot.update(status='red',pid=None,task='')
        if not self.state['groups']:self.state['phase']='settings'

    # ---------- persistence and helpers ----------
    def save(self,force=False):
        with self.lock:
            if self.closed and not force:return
            target=self.folder/'session.json';temp=target.with_suffix('.tmp')
            temp.write_text(json.dumps(self.state,ensure_ascii=False,indent=1),encoding='utf-8');os.replace(temp,target)
    def save_settings(self):self.ctx.save_settings(dict(self.options,profiles=self.profiles))
    def selected(self):return next((g for g in self.state['groups'] if g['id']==self.state['selected']),None)
    def day(self,ident):
        row=next((g for g in self.state['groups'] if g['id']==ident),None)
        if row is None:raise ValueError('Непозната вечер.')
        return row
    def confirming(self):return time.monotonic()<self.confirm_until
    def register(self):
        commands=dict(prepare=self.prepare,abandon=self.abandon,configure=self.configure,start=self.start,select=self.select,
                      accept=self.accept,attempt=self.attempt,compare=self.compare,show=self.show,look=self.look,metric=self.metric,group=self.group,retry=self.retry,
                      merge=self.merge,slot=self.slot,visual=self.visual,preview=self.preview,graph=self.graph,navigate=self.navigate,status=self.snapshot_status,
                      automation=self.automation,profile=self.profile,more=self.toggle('more'),console=self.toggle('console'),naming=self.toggle('naming'))
        commands.update({'attempt-all':self.attempt_all,'from-quality':self.from_quality,'take-all':self.take_all,'create-archive':self.create_archive,
                         'profile-save':self.profile_save,'profile-delete':self.profile_delete,'open-accepted':self.open_accepted,
                         'history':self.show_history,'history-select':self.history_select,'history-use':self.history_use,'history-open':self.history_open})
        commands.update({'choose-'+key:lambda p,key=key:self.choose(key) for key in ('executable','dark','flat','bias')})
        for name,action in commands.items():self.ctx.command(name,action)
    def toggle(self,name):
        def change(p):
            setattr(self,name,not getattr(self,name));self.publish();return dict(accepted=True)
        return change

    # ---------- choosing the frames ----------
    def prepare(self,p):
        """The tool was opened or other files were chosen in the archive."""
        ids=p.get('context',{}).get('ids',[]);self.ai_available=ai_filter.available(self.ctx)
        asked=set(self.state['asked'])
        # The frames sent from "Качество на кадрите" are not replaced by the wider choice they came from.
        if self.busy or not ids or set(ids)==asked or self.unfinished() or self.state['groups'] and self.state['source']=='quality' and asked<=set(ids):
            self.publish()
            if self.result(self.selected()):threading.Thread(target=self.show_picture,daemon=True).start()
            return dict(accepted=True)
        return self.load(ids)
    def unfinished(self):return any(g['state'] not in ('approved','skipped') and g.get('session') for g in self.state['groups'])
    def from_quality(self,p):
        """The button in "Качество на кадрите": its approved frames come here."""
        ids=p.get('context',{}).get('ids',[])
        if self.busy:raise ValueError('Siril работи. Изчакай да приключи.')
        if not ids:raise ValueError('Първо измери кадри.')
        return dict(self.load(ids,'quality'),uiActions=[dict(type='open-contribution',contributionId='automatic-stacking')])
    def take_all(self,p):return self.load(p.get('context',{}).get('ids') or self.state['asked'])
    def load(self,ids,source=''):
        if self.unfinished():
            self.publish();return dict(message='Има незавършена Siril работа. Довърши я или я откажи, преди да започнеш нова.')
        self.retry_orphans()
        rows={r['id']:r for r in self.ctx.processing('describe',dict(ids=ids))['rows']}
        if set(ids)-set(rows):raise ValueError('Подборът е променен. Обнови архива и избери кадрите отново.')
        groups={};excluded=0
        for ident in ids:
            r=rows[ident]
            if r.get('decision')=='excluded':excluded+=1;continue
            if r['kind'] not in ('frame','stack'):raise ValueError('Избери FITS кадри или стакове.')
            frame=r['kind']=='frame'  # stacks differ in size by their framing; Siril puts them together all the same
            groups.setdefault((r['telescope'],r['object'],r['night'] if frame else '',r.get('filter',''),*((r.get('width'),r.get('height')) if frame else ()),r['kind']),[]).append(r)
        if not groups:raise ValueError('Няма одобрени кадри.')
        alone=sum(len(v)<2 for v in groups.values());groups={k:v for k,v in groups.items() if len(v)>1}
        if not groups:raise ValueError('За стак трябват поне два файла от един обект, телескоп и филтър; кадрите и от една вечер.')
        self.state.update(groups=[self.new_day(k,v) for k,v in sorted(groups.items(),key=lambda kv:str(kv[0]))],
                          asked=list(ids),source=source,excluded=excluded,alone=alone,selected='',phase='settings',graph=[],look='whole')
        self.old=None;self.save();self.publish()
        return dict(message='Настрой и натисни „Стартирай“.')
    @staticmethod
    def new_day(key,rows,**extra):
        rows=sorted(rows,key=lambda r:(str(r.get('observed') or ''),str(r.get('name') or '')));exposures={r.get('exposure') for r in rows}
        nights=sorted({n for r in rows for n in (r.get('sourceNights') or [r.get('night')]) if n})
        return dict(id=uuid.uuid4().hex,ids=[r['id'] for r in rows],telescope=key[0],object=key[1],night=key[2] or '–'.join(dict.fromkeys(nights[:1]+nights[-1:])),filter=key[3],kind=key[-1],
                    width=max(r.get('width') or 0 for r in rows),height=max(r.get('height') or 0 for r in rows),narrow=min(min(r.get('width') or 0,r.get('height') or 0) for r in rows),cfa=any(r.get('cfa') for r in rows),bytes=sum(r.get('size') or 0 for r in rows),
                    exposure=exposures.pop() if len(exposures)==1 else None,total=sum(r.get('totalExposure') or r.get('exposure') or 0 for r in rows),
                    inside={r['id']:r.get('frames') or 1 for r in rows} if key[-1]=='stack' else {},  # how many frames each stack holds
                    state='pending',settings={},attempt=0,**extra)

    # ---------- settings ----------
    def form_day(self):
        """The night whose settings the left column shows: one waiting to be judged. Otherwise they are the general ones."""
        row=self.selected()
        return row if row and self.state['phase']=='work' and row['state'] in ('review','error','paused') else None
    def day_options(self,row,base=None):return settings({**(base or self.options),**row.get('settings',{})})
    def form_options(self):
        row=self.form_day();return self.day_options(row) if row else self.options
    def configure(self,p):
        values={k:v for k,v in p.get('values',{}).items() if k in DEFAULTS};row=self.form_day()
        if 'pattern' in values and set(re.findall(r'\{(.*?)\}',values['pattern']))-set(view.NAME_FIELDS):raise ValueError('Името приема: '+', '.join('{'+f+'}' for f in view.NAME_FIELDS))
        merged=settings(dict(self.form_options(),**values))
        with self.lock:
            for key in values:
                if row is None or key in GLOBAL_KEYS:self.options[key]=merged[key]
                else:row['settings'][key]=merged[key]
        self.save_settings();self.save();self.publish();return dict(saved=True)
    def choose(self,key):
        result=self.ctx.processing('choose',dict(kind='executable' if key=='executable' else 'master'))
        if result['path']:return self.configure(dict(values={key:result['path']}))
        return dict(saved=True)
    def archives(self):
        try:return self.ctx.processing('archives')['archives']
        except (OSError,PermissionError,KeyError):return []
    def create_archive(self,p):return dict(accepted=True,uiActions=[dict(type='create-archive',template='stacks')])

    def all_profiles(self):return {**PROFILES,**self.profiles}
    def current_profile(self):
        """The name of the profile the fields now match, if any."""
        o=self.form_options()
        return next((name for name,values in self.all_profiles().items() if all(o[k]==values.get(k,DEFAULTS[k]) for k in DAY_KEYS)),'')
    def profile(self,p):
        values=self.all_profiles().get(p.get('values',{}).get('profile'))
        if values is None:return dict(accepted=True)
        return self.configure(dict(values={k:values.get(k,DEFAULTS[k]) for k in DAY_KEYS}))
    def profile_save(self,p):
        name=str(p.get('values',{}).get('profileName') or '').strip()[:60]
        if not name or name in PROFILES:raise ValueError('Дай друго име на профила.')
        o=self.form_options();self.profiles[name]={k:o[k] for k in DAY_KEYS if o[k]!=DEFAULTS[k]};self.naming=False
        self.save_settings();self.publish();return dict(message=f'Профилът „{name}“ е запазен.')
    def profile_delete(self,p):
        name=self.current_profile()
        if self.profiles.pop(name,None) is None:raise ValueError('Избери свой профил.')
        self.save_settings();self.publish();return dict(message=f'Профилът „{name}“ е изтрит. Настройките остават.')

    # ---------- checks before the start ----------
    def check(self,rows):
        """What the work needs and what there is: disk space, kept frames, the archive, the time by earlier runs."""
        need=kept=0;frames=0
        for row in rows:
            o=self.day_options(row);o=as_frames(o) if row['kind']=='frame' else as_stacks(o)
            ids=[i for i in row['ids'] if i not in set(row.get('aiRemovedIds') or [])];counts=[len(g) for g in partlib.split(ids,o)];frames+=len(ids)
            with_kept,without=space(row['width'],row['height'],row['cfa'] or row['kind']!='frame',row['bytes']/max(1,len(row['ids'])),counts,o)
            need=max(need,without);kept+=with_kept
        have=self.owned(rows);free=max(0,shutil.disk_usage(self.folder).free-RESERVE)+have
        archives=self.archives();chosen=next((a for a in archives if a['id']==self.options['archive']),None)
        rate=self.state.get('rate')
        return dict(need=need,kept=kept,free=free,fits=need<=free,keep=self.options['keep'] and kept<=free,archives=archives,archive=chosen or (archives[0] if archives else None),
                    lost=bool(self.options['archive']) and chosen is None and bool(archives),seconds=frames*rate/self.options['cpu'] if rate else None)
    def owned(self,rows):
        """Bytes the work folders of these nights hold now; a new attempt uses that space again."""
        total=0
        for row in rows:
            for part in row.get('parts') or []:
                folder=Path(row.get('folder',''))/part['name']
                if row.get('folder') and folder.is_dir():total+=sum(p.stat().st_size for p in folder.iterdir() if p.is_file() and not p.is_symlink())
        return total
    def require_space(self,rows):
        found=self.check(rows)
        if not found['fits']:
            raise ValueError(f"Няма място на диска: нужни са до {found['need']/1e9:.0f} GB, свободни {found['free']/1e9:.0f} GB. Раздели кадрите на повече групи или намали паралелните Siril.")
        return found

    # ---------- starting and stopping ----------
    def start(self,p):
        """All waiting nights, or the rest of an interrupted work."""
        if p.get('values'):self.configure(p)
        if self.busy:raise ValueError('Siril още работи. Изчакай да приключи.')
        rows=[g for g in self.state['groups'] if g['state'] in ('pending','paused','error')]
        if not rows:raise ValueError('Избери кадри в архива.')
        self.require_space(rows)
        for row in rows:
            if row['state']=='error':self.requeue(row)
        self.state['phase']='work';return self.launch(rows)
    def attempt(self,p):
        """A new attempt for the night shown, with the settings in the left column."""
        if p.get('values'):self.configure(p)
        return self.again([self.reviewed()])
    def attempt_all(self,p):
        if p.get('values'):self.configure(p)
        wanted=self.reviewed()['settings'];rows=[g for g in self.state['groups'] if g['state']=='review']
        for row in rows:row['settings']=copy.deepcopy(wanted)
        return self.again(rows)
    def reviewed(self):
        row=self.selected()
        if not row or row['state'] not in ('review','error'):raise ValueError('Избери вечер, готова за оценка.')
        return row
    def again(self,rows):
        if self.busy:raise ValueError('Siril още работи. Изчакай да приключи.')
        self.require_space(rows)
        for row in rows:self.arrange(row)
        return self.launch(rows)
    def compare(self,p):
        """The other suitable rejection methods on the same aligned frames, one after another."""
        row=self.reviewed();o=self.day_options(row)
        if not self.quick(row):raise ValueError('Подравнените кадри не са запазени; сравнението би повторило всичко.')
        codes=view.comparable(o,row)
        if not codes:raise ValueError('Другите методи вече са опитани.')
        key='reject' if row['kind']=='frame' else 'sReject'
        row['settings'][key]=codes[0];row['variants']=[{key:c} for c in codes[1:]];return self.again([row])
    def quick(self,row):
        return bool(row.get('parts')) and all(part.get('kept') for part in active(row))
    def arrange(self,row):
        """Mark what a new attempt has to repeat; refuse one that was already made."""
        o=self.day_options(row);parts=row.get('parts')
        if parts and row.get('aiKey')==self.ai_key(row,o) and [x['ids'] for x in parts]==partlib.split([i for x in parts for i in x['ids']],as_frames(o) if row['kind']=='frame' else as_stacks(o)):
            if not active(row):raise ValueError('Остави поне една група.')
            made=next((r for r in row.get('results',[]) if r['made']==self.signature(row,o)),None)
            if made:raise ValueError(f"Опит {made['number']} е със същите настройки. Промени нещо за нов опит.")
            work=self.work_options(row,o)
            for part in parts:
                if part['state']!='done' or part.get('made')!=self.made(work,part):part['state']='pending'
            row['merge']='pending' if len(active(row))>1 else None
        else:row.pop('parts',None);row['merge']=None
    @staticmethod
    def work_options(row,o):return as_frames(o) if row['kind']=='frame' else as_stacks(o)
    def ai_key(self,row,o):return f"{o['aiPercent']:g}" if o['aiFilter'] and row['kind']=='frame' and self.ai_available else ''
    def made(self,o,part):return align_key(o)+stack_key(o,len(part['ids']))
    def signature(self,row,o):
        work=self.work_options(row,o);on=active(row)
        return repr([[x['name'],self.made(work,x)] for x in on])+(stack_key(as_stacks(o),len(on))+as_stacks(o)['framing'] if len(on)>1 else '')
    def retry(self,p):
        row=self.selected()
        if not row or row['state']!='error':raise ValueError('Избери вечер с грешка.')
        if self.busy:raise ValueError('Siril още работи. Изчакай да приключи.')
        self.requeue(row);return self.launch([row])
    def requeue(self,row):
        """Re-queue failed jobs; if every job had finished (the check after Siril failed), rerun the last step."""
        if not row.get('parts'):return
        Queue([row]).reset_failed(row['id'])
        if all(x['state']=='done' for x in active(row)) and row.get('merge') in (None,'done'):
            if row.get('merge'):row['merge']='pending'
            else:active(row)[0]['state']='pending'

    def session_folder(self,session):
        """The workspace folder of one of our sessions, or None when it cannot be identified."""
        for row in self.state['groups']:
            if row.get('session')==session and row.get('folder'):return Path(row['folder'])
        root=Path(self.state.get('workRoot') or self.folder.parent.parent/'PluginWork'/self.folder.name)
        folder=root/session
        return folder if len(session)==32 and folder.is_dir() and (folder/'session.json').is_file() else None
    def discard(self,session)->str:
        """Delete a host workspace; on failure keep its reference for a later retry."""
        self.images={k:v for k,v in self.images.items() if k[0]!=session}
        try:
            folder=self.session_folder(session)
            if folder is not None:partlib.remove_links(folder)
            self.ctx.processing('discard',dict(session=session));return ''
        except Exception as error:
            with self.lock:
                orphans=self.state.setdefault('orphanSessions',[])
                if session not in orphans:orphans.append(session)
            return str(error)
    def retry_orphans(self)->list[str]:
        problems=[]
        for session in list(self.state.get('orphanSessions',[])):
            problem=self.discard(session)
            if problem and 'не принадлежи' not in problem and 'Невалидна' not in problem:problems.append(problem);continue
            with self.lock:self.state['orphanSessions'].remove(session)
        return problems
    def abandon(self,p):
        if not self.confirming():
            self.confirm_until=time.monotonic()+10;self.publish()
            return dict(message='Натисни отново до 10 секунди, за да откажеш работата.')
        self.confirm_until=0.
        if self.busy:self.local_cancel.set();self.request_stop()  # now: the task below may wait for the memory that Siril holds
        def work(cancel,progress):
            if self.busy:  # the cleanup runs once the batch has really ended
                deadline=time.monotonic()+120
                while self.busy and time.monotonic()<deadline:time.sleep(.2)
                if self.busy:raise RuntimeError('Siril не спря навреме. Опитай отново.')
            progress(0,1,'Почистване на работните папки');self.cleanup_all();progress(1,1,'Работата е отказана')
            return dict(abandoned=True)
        task=self.ctx.task('Siril · отказ на работата',work,'tools')
        # On success the host returns to the file selection of the Tools panel.
        return dict(task,returnToPreparation=True,message='Работата се отказва. Прибраните стакове остават в архива.')
    def cleanup_all(self):
        problems=[]
        for row in self.state['groups']:
            if row.get('session'):
                problem=self.discard(row['session'])
                if problem:problems.append(problem)
        problems+=[p for p in self.retry_orphans() if p not in problems]
        with self.lock:self.state.update(groups=[],asked=[],source='',selected='',phase='settings',graph=[]);self.images={};self.levels={};self.tables={}
        self.save();self.publish()
        if problems:raise OSError('Някои работни папки останаха за ръчна проверка: '+problems[0])
    def request_stop(self):
        with self.lock:engines=list(self.engines.values())
        for engine in engines:threading.Thread(target=engine.stop,daemon=True).start()
    def stop(self):
        with self.lock:
            self.closed=True;self.local_cancel.set()
            for row in self.state['groups']:
                if row['state'] in ('running','merging'):row.update(state='paused',problem='Плъгинът е спрян. Готовите групи са запазени.')
            Queue([g for g in self.state['groups'] if g.get('parts')]).resume()
            self.save(force=True)
        self.request_stop()

    # ---------- batch execution ----------
    def estimate_jobs(self,rows):
        total=0
        for row in rows:
            if row.get('parts'):total+=sum(x['state']!='done' for x in active(row));continue
            try:total+=len(partlib.split(row['ids'],self.work_options(row,self.day_options(row))))
            except ValueError:total+=1  # reported for that night when it runs
        return max(1,total)
    def launch(self,rows):
        with self.lock:
            if self.busy:raise ValueError('Siril вече работи.')
            self.local_cancel.clear();self.busy=True;self.batch_options=copy.deepcopy(self.options)
            try:self.batch_options['keep']=self.check(rows)['keep']
            except (OSError,ValueError):self.batch_options['keep']=False
            self.batch_allocations=allocation(self.batch_options,self.estimate_jobs(rows))
            old={s['number']:s for s in self.state['slots']}
            self.state['slots']=[old.get(n) or slotlib.new_slots(n)[-1] for n in range(1,len(self.batch_allocations)+1)]
            for row in rows:
                row['state']='pending' if not row.get('parts') else 'running';row['problem']='';row['attempt']=row.get('attempt',0)+1;row['progress']=0;row['began']=None
        self.save();self.publish()
        title='Siril · автоматично стакване'
        def work(cancel,progress):return self.work(rows,cancel,progress)
        try:
            with_cleanup=getattr(self.ctx,'task_with_update_cleanup',None)
            if with_cleanup is None:return self.ctx.task(title,work,'tools')
            attempts=[(row,row['attempt']) for row in rows]
            return with_cleanup(title,work,lambda:self.cleanup_update_batch(attempts),'tools')
        except BaseException:
            with self.lock:self.busy=False
            self.publish();raise
    def cleanup_update_batch(self,attempts):
        problems=[]
        for row,attempt in attempts:
            if row.get('attempt')!=attempt or row['state']=='approved':continue
            if row.get('session'):
                problem=self.discard(row['session'])
                if problem:problems.append(problem);continue
                if row['session'] in self.state.get('orphanSessions',[]):self.state['orphanSessions'].remove(row['session'])
            for key in RESET_KEYS:row.pop(key,None)
            row.update(state='pending',problem='')
        self.save();self.publish()
        if problems:raise OSError(problems[0])
    def stopped(self,cancel):return cancel.is_set() or self.local_cancel.is_set() or self.closed
    def work(self,rows,cancel,progress):
        queue=Queue(rows);preps=[r for r in rows if not r.get('parts')];fractions={}
        free=list(range(len(self.batch_allocations)));running={};failures=[];workers=len(free)
        def report():
            with self.lock:
                for row in rows:
                    parts=active(row);total=len(parts or [1])+(1 if row.get('merge') else 0)
                    done=sum(p['state']=='done' for p in parts)+(row.get('merge')=='done')
                    row['progress']=round(100*min(1,(done+sum(v for (d,_),v in fractions.items() if d==row['id']))/total))
                progress(sum(r['progress'] for r in rows)/100,len(rows),'Siril · '+str(sum(r['state'] in ('review','approved') for r in rows))+'/'+str(len(rows))+' вечери готови')
            self.publish(throttle=True)
        def take():
            with self.lock:
                job=queue.next_job() or (dict(day=preps.pop(0)['id'],kind='prepare',name='prepare') if preps else None)
                if job:  # the processors and the memory are shared only with what can run beside it
                    beside=min(workers,len(running)+1+queue.waiting()+len(preps));job.update(shared=beside>1,**allocation(self.batch_options,beside)[0])
                return job
        try:
            for row in rows:  # one finished group left of several: nothing to run
                if row.get('parts') and queue.day_state(row['id'])=='review':self.update_day(row,queue)
            with ThreadPoolExecutor(max_workers=len(self.batch_allocations),thread_name_prefix='Siril') as pool:
                while True:
                    if self.stopped(cancel):self.request_stop()
                    while free and len(running)<workers and not self.stopped(cancel):
                        job=take()
                        if not job:break
                        slot=free.pop(0);running[pool.submit(self.execute,job,slot,cancel,fractions,report)]=(slot,job)
                    if not running:break
                    done,_=wait(running,timeout=.2,return_when=FIRST_COMPLETED)
                    for future in done:
                        slot,job=running.pop(future);free.append(slot);free.sort();outcome=future.result();row=self.day(job['day'])
                        with self.lock:
                            fractions.pop((job['day'],job['name']),None)
                            if outcome=='memory':workers=1;queue.again(job);continue  # too little for several: the rest go one by one
                            if job['kind']!='prepare' and outcome!='stopped':queue.finish(job,outcome=='ok')
                            if outcome not in ('ok','stopped'):failures.append(row['night']+': '+outcome)
                            if job['kind']=='prepare' and outcome=='ok':row['state']='running'
                            elif outcome!='stopped' and row.get('parts'):self.update_day(row,queue)
                            elif job['kind']=='prepare' and outcome not in ('ok','stopped'):row.update(state='error',problem=outcome)
                        self.save();report()
            if self.stopped(cancel):
                with self.lock:
                    queue.resume()
                    for row in rows:
                        if row['state'] not in ('review','approved','error'):row.update(state='paused',problem='Спрян. Готовите групи са запазени.')
                raise InterruptedError('Siril работата е спряна.')
            if failures:raise RuntimeError(str(len(failures))+' вечери с грешка. Останалите са готови за оценка. '+failures[0])
            return dict(review=sum(r['state']=='review' for r in rows),parallel=len(self.batch_allocations))
        except (InterruptedError,RuntimeError):raise
        except Exception as error:
            # Unexpected failure: keep finished parts, nothing stays "running".
            with self.lock:
                queue.resume()
                for row in rows:
                    if row['state'] not in ('review','approved','error'):row.update(state='paused',problem='Неочаквана грешка: '+str(error))
            raise
        finally:
            with self.lock:
                self.busy=False
                for slot in self.state['slots']:slot.update(status='red',pid=None,task='')
            self.save();self.publish()
    def update_day(self,row,queue):
        state=queue.day_state(row['id'])
        if state=='review':
            try:self.finalize(row)
            except Exception as error:row.update(state='error',problem=str(error));return
            row['state']='review'
            if not self.selected() or self.selected()['state'] not in ('review','approved'):self.state['selected']=row['id']
            if self.state['selected']==row['id']:threading.Thread(target=self.show_picture,daemon=True).start()
            while row.get('variants'):  # the next method of a comparison
                row['settings'].update(row['variants'].pop(0))
                try:self.arrange(row)
                except ValueError:continue  # already made
                row.update(state='running',began=None);break
        elif state=='error':row.update(state='error',variants=[],problem=row.get('problem') or 'Група завърши с грешка.')
        else:row['state']=state
    def finalize(self,row):
        """The attempt just made: its stack, measurements and frames, kept beside the earlier ones."""
        parts=active(row);o=self.day_options(row,self.batch_options);merged=len(parts)>1;folder=Path(row['folder'])
        kept=[parts[n-1] for n in row['mergeUsed']] if merged else parts
        used=[i for x in kept for i in x.get('used',[])]
        if not used:raise ValueError('Нито един кадър не е включен в резултата.')
        about={r['id']:r for r in self.ctx.processing('describe',dict(ids=row['ids']))['rows']};measured=align_plan(self.work_options(row,o),row['cfa'])[2];table=[];inside=set(used)
        for index,part in enumerate(row['parts'],1):
            values=registration(folder/part['name'],measured)
            for source in part.get('sources',[]):
                r=about.get(source['id'],{})
                table.append(dict(id=source['id'],name=r.get('name',''),time=str(r.get('observed') or ''),group=index,used=source['id'] in inside,**values.get(source['number'],{})))
        results=row.setdefault('results',[]);number=max((r['number'] for r in results),default=0)+1;info=row['mergeInfo'] if merged else parts[0]['info']
        files=partlib.keep_attempt(folder,number,[x['name'] for x in parts]+(['merge'] if merged else []),table,needed=not merged and len(row['parts'])>1)
        results.append(dict(number=number,**files,made=self.signature(row,o),settings={k:o[k] for k in DAY_KEYS},usedIds=used,rejectedIds=[r['id'] for r in table if not r['used']],
                            groups=len(parts),metrics=info['metrics'],rejected=info['rejected'],siril=info.get('siril',''),seconds=round(time.time()-(row.get('began') or time.time()),1)))
        row.update(shown=number,settings={k:o[k] for k in DAY_KEYS},progress=100)

    def execute(self,job,slot_index,cancel,fractions,report):
        """Runs in a pool thread. Returns 'ok', 'stopped' or an error text."""
        row=self.day(job['day']);slot=self.state['slots'][slot_index];controller=self;row['began']=row.get('began') or time.time()
        class Signal:
            def is_set(_):return controller.stopped(cancel)
        signal=Signal();label=row['object']+' · '+row['night'];told={}
        def log(line):
            line=str(line);match=re.search(r'Pixel rejection in channel #(\d+): ([\d.]+)% - ([\d.]+)%',line)
            if match and match[1] in '01':told['rejected']=float(match[2])+float(match[3])  # channel 1 is green, 0 the only one of a mono stack
            match=re.search(r'siril v?(\d+\.\d+[\w.-]*)',line,re.I)
            if match:told.setdefault('siril',match[1])
            with self.lock:slotlib.append_log(slot,line)
            self.publish(throttle=True)
        def set_task(text,status=None):
            with self.lock:
                slot['task']=label+' · '+text
                if status:slot['status']=status
            self.publish(throttle=True)
        def fraction(value):
            with self.lock:fractions[(job['day'],job['name'])]=max(0.,min(.99,value))
            report()
        try:
            o=dict(self.day_options(row,self.batch_options),cpu=job['cpu'],memory=job['memory'])
            if job['kind']=='prepare':
                set_task('подготвя групите');self.prepare_day(row,o,signal,log,fraction);return 'ok'
            folder=Path(row['folder']);parts=active(row);started=time.monotonic();target=folder/job['name'];first=0.
            if job['kind']=='merge':
                set_task(f'събира {len(parts)} групи');o=as_stacks(o);partlib.prepare_merge(folder,[x['name'] for x in parts])
                lines,sequence,_=align_plan(o);commands=heading(o)+lines+[stack_plan(o,sequence,len(parts),groups=True)];count=len(parts)
            else:
                part=next(x for x in parts if x['name']==job['name']);o=self.work_options(row,o);index=row['parts'].index(part)+1;count=len(part['ids'])
                name=f"група {index} от {len(row['parts'])}" if len(row['parts'])>1 else f'{count} кадъра' if row['kind']=='frame' else f'{count} стака'
                quick=part.get('kept')==align_key(o)
                if not quick:
                    set_task(name+' · копира');first=.15
                    with self.lock:part.pop('kept',None)
                    self.copy_part(row,part,o,signal,lambda d,t,m:fraction(first*d/max(1,t)))
                else:
                    for old in [*target.glob('result*'),*target.glob('siril.log')]:old.unlink()  # each attempt has its own log
                set_task(name+(' · само стакване' if quick else ''));lines,sequence,_=align_plan(o,row['cfa'])
                commands=heading(o)+([] if quick else lines)+[stack_plan(o,sequence,count,groups=bool(row.get('combined')))]
            with self.lock:slot.update(folder=str(target),cpu=o['cpu'],memory=o['memory'])
            engine=self.engine_factory()
            with self.lock:self.engines[(job['day'],job['name'])]=engine
            def status(color,message):
                with self.lock:
                    slot['status']=color;process=getattr(engine,'process',None);slot['pid']=getattr(process,'pid',None)
                self.publish(throttle=True)
            try:engine.run(o['executable'],str(target),commands,signal,log,status,lambda d,t,p:fraction(first+(1-first)*d/max(1,t)))
            finally:
                with self.lock:self.engines.pop((job['day'],job['name']),None)
            if signal.is_set():return 'stopped'
            if not (target/'result.fit').is_file():raise ValueError('Siril не създаде стак.')
            numbers=included(target,sequence,count);seconds=time.monotonic()-started
            rejected=told.get('rejected');metrics=self.measure(row,job['name'],o,parts)
            if job['kind']=='merge':  # the frames' rejected pixels are those of the groups
                rejected=(rejected or 0)+sum(x['info']['rejected'] or 0 for x in parts)/len(parts)
            info=dict(metrics=metrics,rejected=rejected,siril=told.get('siril',''),seconds=round(seconds,1))
            with self.lock:
                if job['kind']=='merge':row.update(mergeUsed=numbers,mergeInfo=info)
                else:
                    inside=set(numbers);part.update(used=[s['id'] for s in part['sources'] if s['number'] in inside],info=info,made=self.made(o,part))
                    if self.batch_options['keep']:part['kept']=align_key(o)
                    if not quick:self.state['rate']=seconds*o['cpu']/count if not self.state.get('rate') else .5*self.state['rate']+.5*seconds*o['cpu']/count
            if job['kind']=='part':partlib.clean(target,sequence if self.batch_options['keep'] else '')
            log('Готово.');return 'ok'
        except InterruptedError:return 'stopped'
        except Exception as error:
            if signal.is_set():return 'stopped'
            if isinstance(error,NotEnoughMemory) and job['shared']:log('Паметта не стига за няколко Siril. Групата ще опита отново сама.');return 'memory'
            with self.lock:row['problem']=str(error)
            log('Грешка: '+str(error));return str(error)
        finally:
            with self.lock:slot.update(task='',pid=None,status='red')
            self.publish(throttle=True)
    def measure(self,row,name,o,parts):
        """FWHM, roundness and signal to noise by the program's own star measurement. Without them the stack is still good.

        An attempt is compared with the first one, and the groups with the stack of all of them, on the same stars."""
        side=round(row['narrow']*o['scale']/math.sqrt(2)) or None  # the square every turned frame covers
        first=next(iter(row.get('results') or []),None);final=name=='merge' or len(parts)==1;groups=parts if name=='merge' else []
        others=[x['name']+'/result.fit' for x in groups]+([first['relative']] if final and first else [])
        try:
            found=self.ctx.processing('measure',dict(session=row['session'],relative=name+'/result.fit',side=side,others=others));against=found.pop('against',[])
            if final and first and against[-1] and first['metrics'].get('snr'):found['snr']=first['metrics']['snr']/against[-1]
            for part,ratio in zip(groups,against):part['info']['metrics']['snr']=found['snr']*ratio if ratio and found.get('snr') else None
            return dict(found,snr=found['snr'] if final else None)
        except Exception as error:return dict(problem=str(error))
    def prepare_day(self,row,o,signal,log,fraction):
        """The frames that take part, in groups. They are copied later, each group when its turn comes."""
        ids=list(row['ids']);removed=[];key=self.ai_key(row,o)
        if key and o['aiPercent']>0:
            log('AI оценка на '+str(len(ids))+' кадъра…')
            try:
                with self.ai_lock:scores=ai_filter.scores(self.ctx,ids,signal.is_set,lambda f,m:fraction(f))
                removed=ai_filter.removed(scores,o['aiPercent']);log(f"AI маха {len(removed)} от {len(ids)} кадъра ({o['aiPercent']:g} %).")
            except InterruptedError:raise
            except Exception as error:
                with self.lock:row['problem']='AI филтърът не е приложен: '+str(error)
                log(row['problem'])
        ids=[i for i in ids if i not in set(removed)]
        if not ids:raise ValueError('AI филтърът не остави кадри.')
        if not row.get('session'):
            made=self.ctx.processing('begin')
            with self.lock:row.update(session=made['session'],folder=made['folder']);self.state['workRoot']=str(Path(made['folder']).parent)
            self.save()
        for old in Path(row['folder']).glob('part_*'):partlib.remove_links(old);shutil.rmtree(old)
        groups=partlib.split(ids,self.work_options(row,o))
        with self.lock:
            row.update(aiRemovedIds=removed,aiKey=key,parts=[dict(name=partlib.part_name(n),ids=g,state='pending') for n,g in enumerate(groups,1)],merge='pending' if len(groups)>1 else None)
        log(f'{len(ids)} кадъра в {len(groups)} групи.')
    def copy_part(self,row,part,o,signal,progress):
        """The checked work copies of one group and the calibration masters."""
        folder=Path(row['folder']);partlib.reset(folder/part['name'])
        stage=self.ctx.processing('stage',dict(session=row['session'],ids=part['ids']),signal,progress)
        cfa={bool(s['meta'].get('headers',{}).get('BAYERPAT')) for s in stage['sources']}
        if len(cfa)>1:raise ValueError('Вечерта съдържа едновременно CFA и моно/RGB кадри. Раздели подбора.')
        with self.lock:row['cfa']=cfa.pop();part['sources']=partlib.place(folder,part['name'],stage['sources'])
        self.save();wanted={key:o[key] for key in ('dark','flat','bias') if o[key]}
        with self.copy_lock:
            if row.get('masters',{})!=wanted:
                for old in folder.glob('master-*.fit'):old.unlink()
                for key,path in wanted.items():self.ctx.processing('master',dict(session=row['session'],kind=key,path=path))
                row['masters']=wanted
        partlib.copy_masters(folder,folder/part['name'])

    # ---------- judging ----------
    def result(self,row):return next((r for r in row.get('results',[]) if r['number']==row.get('shown')),None) if row else None
    def picture(self,row,look):
        """One picture of the attempt shown. Attempts with the same normalization are drawn with the levels of the first
        one, so that what differs in them is the stack and not the drawing."""
        result=self.result(row)
        if not result or not row.get('session'):return None
        relative=result['map'] if look=='map' else result['relative']
        if not relative:return None
        key=(row['session'],relative,look)
        if key not in self.images:
            levels=(row['id'],look,result['settings']['normalize'],result['settings']['scale']);wanted=dict(session=row['session'],relative=relative,centre=look=='centre',edge=640 if look=='centre' else 800)
            shared=self.levels.get(levels) if look!='map' else None
            for _ in range(3):
                found=self.ctx.processing('preview',dict(wanted,levels=shared))
                if len(found['image'])<=LIMIT:break
                wanted['edge']=int(wanted['edge']*.7)
            else:return None
            if look!='map':self.levels.setdefault(levels,found.get('levels'))
            while len(self.images)>=12:self.images.pop(next(iter(self.images)))
            self.images[key]=found['image']
        return self.images[key]
    def show_picture(self):
        """Load the picture of what is selected, then show it (it takes a second for a big stack)."""
        row=copy.deepcopy(self.selected())
        try:self.picture(row,self.state['look'])
        except (OSError,ValueError):pass
        self.publish()
    def table(self,row):
        """The frames of the attempt shown, with Siril's measurements."""
        result=self.result(row)
        if not result or not row.get('folder'):return []
        key=(row['session'],result['number'])
        if key not in self.tables:
            try:self.tables[key]=json.loads((Path(row['folder'])/partlib.attempt_name(result['number'])/'frames.json').read_text(encoding='utf-8'))
            except (OSError,ValueError):return []
        return self.tables[key]
    def select(self,p):
        ident=(p.get('selected') or {}).get('id');self.day(ident)
        with self.lock:self.state.update(selected=ident,graph=[])
        self.save();self.show_picture();return dict(selected=True)
    def show(self,p):
        """Another attempt, together with the settings it was made with."""
        row=self.selected();number=(p.get('selected') or {}).get('number');found=next((r for r in (row or {}).get('results',[]) if r['number']==number),None)
        if found is None:raise ValueError('Опитът вече не е наличен.')
        with self.lock:row.update(shown=number,settings=copy.deepcopy(found['settings']))
        self.save();self.show_picture();return dict(selected=True)
    def look(self,p):
        if p.get('values',{}).get('look') in dict(view.LOOKS):self.state['look']=p['values']['look']
        self.save();self.show_picture();return dict(selected=True)
    def metric(self,p):
        if p.get('values',{}).get('metric') in dict(view.CHARTS):self.state['metric']=p['values']['metric']
        self.save();self.publish();return dict(selected=True)
    def group(self,p):
        """A group is left out of the next attempt, or taken back."""
        row=self.reviewed();part=next((x for x in row['parts'] if x['name']==(p.get('selected') or {}).get('id')),None)
        if part is None:raise ValueError('Непозната група.')
        if not part.get('off') and len(active(row))<2:raise ValueError('Остави поне една група.')
        with self.lock:part['off']=not part.get('off')
        self.save();self.publish();return dict(message='Натисни „Нов опит“: ще се повтори само събирането на групите.')
    def file_name(self,row,result,pattern=None):
        """The stack's name by the pattern; what a night does not have leaves no empty places."""
        exposure=row.get('exposure');ids=result['usedIds'] if result else row['ids'];values=dict(object=row['object'],night=row['night'],telescope=row['telescope'],filter=row.get('filter') or '',
            frames=sum(row.get('inside',{}).get(i,1) for i in ids),exposure=f'{exposure:g}s' if exposure else '',attempt=result['number'] if result else 1)
        name=re.sub(r'\{(\w+)\}',lambda m:str(values.get(m[1],'')),pattern or self.options['pattern'])
        return re.sub(r'[\s_]*_[\s_]*','_',re.sub(r'(\d)x(?=_|$)',r'\1',name)).strip('_ ') or 'stack'
    def accept(self,p):
        row=self.selected()
        if self.busy or not self.result(row) or row['state']=='approved':raise ValueError('Първо избери вечер, готова за оценка.')
        if p.get('values'):self.configure(p)
        if not self.archives():return dict(message='Няма архив за стакове. Създай го и натисни „Приеми“ отново.',uiActions=[dict(type='create-archive',template='stacks')])
        taken,cleanup=self.take(row)
        return dict(message=f"Стакът е прибран в „{taken.get('archiveName','')}“ като {Path(taken.get('relativePath','')).name}."+(' Работната папка не можа да се изтрие и ще бъде опитана отново: '+cleanup if cleanup else ''))
    def take(self,row):
        """Put the attempt shown into the archive with everything that explains it, then drop the work folder."""
        result=self.result(row);archives=self.archives();archive=self.options['archive'] if any(a['id']==self.options['archive'] for a in archives) else ''
        info={k:v for k,v in result['settings'].items() if v!=DEFAULTS[k] or k in ('reject','normalize','framing','split')}
        folder=Path(row['folder'])/partlib.attempt_name(result['number'])
        try:commands=(folder/'commands.txt').read_text(encoding='utf-8')
        except OSError:commands=''
        report=dict(metrics=result['metrics'],rejectedPixels=result['rejected'],frames=len(result['usedIds']),left=len(result['rejectedIds']),groups=result['groups'],attempt=result['number'],attempts=len(row['results']),siril=result['siril'],commands=commands[:12000])
        taken=self.ctx.processing('import',dict(session=row['session'],relative=result['relative'],usedIds=result['usedIds'],settings=dict(info,parts=result['groups'],aiRemovedIds=row.get('aiRemovedIds',[])),
                                                report=report,name=self.file_name(row,result),archive=archive,confirmed=True))
        self.history.add(taken,row,result,commands,self.table(row),folder/'siril.log')
        with self.lock:
            row.update(state='approved',accepted=taken['id'],place=dict(archiveId=taken.get('archiveId',''),archiveName=taken.get('archiveName',''),relativePath=taken.get('relativePath','')),problem='',
                       final=dict(used=len(result['usedIds']),groups=result['groups'],metrics=result['metrics'],rejected=result['rejected']))
        self.save();problem=self.discard(row['session'])
        for key in ('session','folder','parts','results','merge','variants'):row.pop(key,None)
        if row.get('combined'):
            for source in self.state['groups']:
                if source.get('accepted') in row['ids']:source['combinedInto']=taken['id']
        following=next((g for g in self.state['groups'] if g['state']=='review'),None)
        if following:self.state['selected']=following['id'];threading.Thread(target=self.show_picture,daemon=True).start()
        self.save();self.publish();return taken,problem
    def open_accepted(self,p):
        place=(self.selected() or {}).get('place')
        if not place:raise ValueError('Първо приеми стака.')
        return self.go(place)
    @staticmethod
    def go(place):return dict(uiActions=[dict(type='open-archive',archiveId=place['archiveId'],relativePath=Path(place['relativePath']).parent.as_posix())])
    def preview(self,p):
        row=self.selected();result=self.result(row)
        if not result or not row.get('session'):raise ValueError('Няма готов резултат.')
        relative=result['map'] if self.state['look']=='map' and result['map'] else result['relative']
        return dict(uiActions=[dict(type='open-work',session=row['session'],relative=relative,title=f"{row['object']} · {row['night']} · опит {result['number']}")])

    # ---------- the accepted stacks ----------
    def show_history(self,p):
        self.old='' if self.old is None else None;self.publish();return dict(accepted=True)
    def history_select(self,p):self.old=str((p.get('selected') or {}).get('id') or '');self.publish();return dict(selected=True)
    def history_use(self,p):
        found=self.detail(self.selected());values={k:v for k,v in migrate(found['settings']).items() if k in DAY_KEYS}
        self.old=None;self.configure(dict(values={**{k:DEFAULTS[k] for k in DAY_KEYS},**values}));return dict(message='Настройките на стака са избрани.')
    def history_open(self,p):return self.go(self.detail(self.selected()))

    # ---------- other commands ----------
    def merge(self,p):
        """The accepted nights of an object together, as stacks."""
        if any(g['state'] not in ('approved','skipped') for g in self.state['groups'] if not g.get('combined')):raise ValueError('Оцени всички вечери първо.')
        groups={}
        for row in self.state['groups']:
            if not row.get('combined') and row.get('accepted') and row['state']=='approved':groups.setdefault((row['telescope'],row['object'],row['filter']),[]).append(row)
        created=[]
        for key,rows in groups.items():
            ids=[r['accepted'] for r in rows]
            if len(rows)<2 or any(g.get('combined') and g['ids']==ids and g['state']!='skipped' for g in self.state['groups']):continue
            about=self.ctx.processing('describe',dict(ids=ids))['rows']
            row=dict(self.new_day((key[0],key[1],'Обединение на '+str(len(rows))+' вечери',key[2],'stack'),about),ids=ids,combined=True)
            self.state['groups'].append(row);created.append(row)
        if not created:raise ValueError('Нужни са поне две приети вечери от един обект, телескоп и филтър.')
        self.save();return self.launch(created)
    def slot(self,p):
        number=int((p.get('selected') or {}).get('id',1))
        if not any(s['number']==number for s in self.state['slots']):raise ValueError('Непознат Siril.')
        self.state['selectedSlot']=number;self.console=True;self.publish();return dict(selected=True)
    def visual(self,p):
        slot=next((s for s in self.state['slots'] if s['number']==self.state.get('selectedSlot')),None)
        pid=slotlib.open_visual(self.options['executable'],(slot or {}).get('folder',''),self.folder)
        return dict(message=f'Siril е отворен визуално (PID {pid}). Работи в същата папка; фоновият процес не се прекъсва.')
    def graph(self,p):
        row=self.selected()
        if not row or not row.get('accepted'):raise ValueError('Първо приеми стака.')
        document=self.ctx.processing('graph',dict(id=row['accepted']));rows=[]
        def visit(node,depth=0):
            rows.append(dict(id=node['id'],name='  '*depth+node.get('name',node['id']),archive=node.get('archiveId',''),location=node.get('relativePath','Недостъпен източник')))
            for child in node.get('sources',[]):visit(child,depth+1)
        visit(document);self.state['graph']=rows;self.publish();return dict(accepted=True)
    def navigate(self,p):return self.go(self.ctx.processing('navigate',dict(id=p['selected']['id']))['navigation'])
    def snapshot_status(self,p):
        with self.lock:
            working=sum(s['status']!='red' for s in self.state['slots'])
            return dict(busy=self.busy,status='green' if working else 'red',message=f'Siril процеси: {working}/{len(self.state["slots"])}',parallel=self.options['parallel'],running=working)

    # ---------- automation capability (processing.siril.auto.v1) ----------
    def automation(self,p):
        """Start, follow and accept a stacking batch for the host's automatic workflow.

        The batch is the same as one started by hand from the Siril tool: the same settings,
        groups, parallel Siril processes and review step. Results are accepted only when the
        caller asks with operation "accept"."""
        op=p.get('operation')
        if op in ('block-start','block-status','block-cancel'):return self.automation_block(op,p)
        if op=='available':
            executable=self.options.get('executable') or ''
            return dict(ok=bool(executable) and Path(executable).is_file(),busy=self.busy)
        batch=set((self.state.get('automation') or {}).get('ids',[]))
        if op=='start':
            ids=p.get('ids')
            if not isinstance(ids,list) or not 1<=len(ids)<=20000 or any(not isinstance(i,str) or not i or len(i)>80 for i in ids):raise ValueError('Подай от 1 до 20000 ID на кадри.')
            if self.busy:raise ValueError('Siril вече работи.')
            if any(g['state'] not in ('approved','skipped') for g in self.state['groups']):raise ValueError('Има незавършена Siril работа. Продължи я или я откажи от Инструменти → Siril стакване.')
            result=self.load(list(dict.fromkeys(ids)))
            if not any(g['state']=='pending' for g in self.state['groups']):raise ValueError(result.get('message') or 'Няма нови кадри за стакване.')
            with self.lock:self.state['automation']=dict(ids=[g['id'] for g in self.state['groups']],started=time.time())
            self.save();task=self.start({})
            return dict(started=True,days=len(self.state['groups']),**(task if isinstance(task,dict) else {}))
        if op=='status':
            with self.lock:
                days=[dict(id=g['id'],object=g['object'],night=g['night'],filter=g.get('filter',''),state=g['state'],problem=g.get('problem',''),accepted=g.get('accepted')) for g in self.state['groups'] if g['id'] in batch]
            states={d['state'] for d in days}
            overall=('idle' if not days else 'running' if self.busy or states&{'pending','running','merging'} else
                     'error' if states&{'error','paused'} else 'review' if 'review' in states else 'done')
            return dict(state=overall,busy=self.busy,days=days)
        if op=='accept':
            accepted=[];problems=[]
            for row in list(self.state['groups']):
                if row['id'] in batch and row['state']=='review':
                    try:self.take(row);accepted.append(row['accepted'])
                    except (OSError,ValueError) as error:problems.append(str(error))
            return dict(accepted=accepted,problems=problems)
        raise ValueError('Непозната операция за автоматично стакване.')

    def automation_block(self,op,p):
        """The "Siril стакване" block of the plan automation (Astro Archive Beta 1.3).

        The host asks block-start, then block-status until "done". Without "accept by
        itself" the stacks wait for review in the Siril tool; block-cancel leaves a started
        batch to finish there."""
        if op=='block-start':
            settings=p.get('settings') if isinstance(p.get('settings'),dict) else {}
            started=self.automation(dict(operation='start',ids=p.get('ids')))
            with self.lock:self.state['automation']['autoAccept']=settings.get('autoAccept') is True
            self.save()
            return dict(ticket='siril',message=f"Siril стакова {started.get('days',0)} нощи…")
        if op=='block-cancel':return dict(stopping=False)
        status=self.automation(dict(operation='status'))
        days=status['days']
        if status['state']=='running':
            done=sum(d['state'] in ('review','approved') for d in days)
            return dict(state='running',message=f'Siril стакова · {done}/{len(days)} нощи готови')
        if status['state']=='error':
            problem=next((d['problem'] for d in days if d['problem']),'')
            return dict(state='error',message='Siril не завърши всички нощи. '+problem+' Виж Инструменти → Siril стакване.')
        if status['state']=='review' and (self.state.get('automation') or {}).get('autoAccept'):
            accepted=self.automation(dict(operation='accept'))
            if accepted['problems']:return dict(state='error',message=accepted['problems'][0])
            status=self.automation(dict(operation='status'));days=status['days']
        if status['state']=='review':
            return dict(state='review',message=f'{len(days)} стака чакат преглед в Инструменти → Siril стакване.')
        stacks=[d['accepted'] for d in days if d.get('accepted')]
        return dict(state='done',stacks=stacks,message=f'стакове {len(stacks)}')

    # ---------- publishing ----------
    def publish(self,throttle=False):
        if self.closed:return
        with self.publish_lock:
            if not self.closed:self._publish(throttle)
    def model(self):
        """Everything the screens show, as plain data."""
        row=self.selected();waiting=[g for g in self.state['groups'] if g['state'] in ('pending','paused','error')]
        editing=self.form_day();o=self.form_options()
        rows=[editing] if editing else waiting
        try:check=self.check(rows) if rows and not self.busy else dict(archives=self.archives())
        except (OSError,ValueError) as error:check=dict(archives=self.archives(),problem=str(error))
        try:picture=self.images.get((row['session'],self.result(row)['map' if self.state['look']=='map' else 'relative'],self.state['look'])) if self.result(row) and row.get('session') else None
        except (KeyError,TypeError):picture=None
        limits=allocation(self.options,max(1,self.options['parallel']))
        return dict(options=o,day=editing,row=copy.deepcopy(row),result=copy.deepcopy(self.result(row)),state=copy.deepcopy({k:v for k,v in self.state.items() if k!='asked'}),
                    busy=self.busy,confirm=self.confirming(),ai=self.ai_available,more=self.more,naming=self.naming,console=self.console,check=check,limits=limits,
                    profiles=list(self.all_profiles()),own=list(self.profiles),profile=self.current_profile(),picture=picture,table=self.table(row) if row and not self.busy else [],quick=bool(row) and self.quick(row),
                    name=self.file_name(row or (waiting or [None])[0],self.result(row)) if row or waiting else '',history=self.history.rows(),old=self.old,detail=self.detail(row))
    def detail(self,row):
        """What was kept with the stack chosen in the list, or with the accepted stack of the night shown."""
        try:return self.history.read(self.old or (row or {}).get('accepted') or '')
        except (OSError,ValueError):return None
    def _publish(self,throttle):
        now=time.monotonic()
        with self.lock:
            if throttle and now-self.last_publish<.5:return
            self.last_publish=now;m=self.model();screen=view.screen(m);options=view.options(m)
        try:
            self.ctx.publish('automatic-stacking',screen);self.ctx.publish('options',options)
            if not self.offered:self.ctx.publish('quality',view.QUALITY);self.offered=True
        except PermissionError:pass
