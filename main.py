"""AI оценител: looks at the frames of a night side by side and says which have cloud, a satellite, bad tracking, blur or a hidden sky.

The controller joins the program's SDK with the parts: engine (the look), look (the numbers), model (the network), verdict
(finding, events, reasons), learn (the user's corrections), pictures (the film), quality (other plugins) and view (the windows).
A frame leaves the choice only by the user's button or by the option "Изключва сигурните"; files are never moved or deleted."""
from __future__ import annotations
import json,threading,time
from pathlib import Path
from . import view,verdict,pictures
from .engine import Look
from .learn import Lessons,Models,write
from .quality import Service
from .verdict import KINDS,NAME,amount

DEFAULTS=dict(kinds=dict.fromkeys(KINDS,True),strict='normal',own=dict(cloud=60,trail=60,trailing=65,blur=60,blocked=60),near='4',night='3',after='show',undo=True,chart=True,new=False,keep=True)
CHOICES=dict(strict=[a for a,_ in view.STRICT],near=['2','4','8'],night=['0','3','6'],after=[a for a,_ in view.AFTER])
def clean(saved):
    """Only known options with possible values; the rest stays as it was meant."""
    saved=saved if isinstance(saved,dict) else {};o=json.loads(json.dumps(DEFAULTS))
    for k,v in saved.items():
        if k in CHOICES and v in CHOICES[k] or k in('undo','chart','new','keep') and type(v) is bool:o[k]=v
        elif k=='kinds' and isinstance(v,dict):o[k].update({q:w for q,w in v.items() if q in KINDS and type(w) is bool})
        elif k=='own' and isinstance(v,dict):o[k].update({q:w for q,w in v.items() if q in KINDS and type(w) in(int,float) and 30<=w<=99})
    return o

def setup(context):
    if not callable(getattr(context,'inspection',None)):raise RuntimeError('Нужна е по-нова версия на Astro Archive.')
    c=Controller(context);c.register();c.publish();c.watch();return c.close

class Controller:
    def __init__(self,ctx):
        self.ctx=ctx;self.folder=Path(ctx.storage());self.lock=threading.RLock();self.publish_lock=threading.RLock();self.options=clean(ctx.settings())
        self.lessons=Lessons(self.folder);self.models=Models(self.folder,Path(__file__).parent/'model.json');self.quality=Service(self)
        self.busy=False;self.closed=threading.Event();self.stopping=threading.Event();self.progress='';self.problem='';self.published=0.
        self.ids=[];self.source='';self.result=None;self.waiting=None;self.at=None;self.film='';self.more=False;self.truth='';self.found=None;self.samples={}
        self.excluded=self.read('excluded.json',{})
        last=self.read('last.json',None)
        if last and last.get('schema')==self.net.document['schema']:self.result=last['result'];self.source=last['source'];self.ids=[f['id'] for f in self.result['frames']]
    @property
    def net(self):return self.models.net
    def read(self,name,other):
        try:value=json.loads((self.folder/name).read_text(encoding='utf-8'));return value if isinstance(value,dict) else other
        except (OSError,ValueError):return other
    def close(self):self.closed.set();self.stopping.set();self.quality.close()

    # ---------- the windows ----------
    def register(self):
        for name,action in dict(prepare=self.prepare,options=self.change,start=self.start,stop=self.stop,event=self.event,more=self.show_more,back=lambda p:self.step(-1),next=lambda p:self.step(1),open=self.open,
                exclude=self.exclude,leave=self.leave,restore=self.restore,truth=self.set_truth,remember=self.remember,learn=self.learn,unlearn=self.unlearn,give=self.give,take=self.take,quality_api=self.quality).items():self.ctx.command(name,action)
        for name,action in {'exclude-event':self.exclude_event,'show-new':self.show_new,'look-report':self.look_report,'open-window':lambda p:self.window()}.items():self.ctx.command(name,action)
    @staticmethod
    def window():return dict(uiActions=[dict(type='open-contribution',contributionId='inspect')])
    def publish(self,throttle=False):
        with self.publish_lock:
            if self.closed.is_set() or throttle and time.monotonic()-self.published<1:return
            self.published=time.monotonic();self.found=None
            for place,draw in(('inspect',view.work),('options',view.settings),('chart',view.panel)):self.ctx.publish(place,draw(self))
    def events(self):
        if self.found is None:self.found=verdict.events(self.result['frames'],self.options,self.net.cuts)
        return self.found
    def frame(self):
        if self.result is None or self.at is None:raise ValueError('Първо огледай кадрите.')
        return self.result['frames'][self.at]
    def decision(self,ident):return next((f['decision'] for f in self.result['frames'] if f['id']==ident),None)

    # ---------- the choice of frames ----------
    def prepare(self,p):
        """The window was opened or other files were chosen in the archive."""
        ids=(p.get('context') or {}).get('ids') or [];known={f['id']:i for i,f in enumerate(self.result['frames'])} if self.result else {}
        if not self.busy:
            if len(ids)<3 and ids and ids[0] in known:self.show(known[ids[0]])   # one frame of the look: it is shown
            elif not ids and not self.ids:ids=self.ctx.inspection('selection',dict(scope='report')).get('ids') or []
            if len(ids)>=3 or ids and not known:self.choose(ids)
            if self.result and self.at is None:self.show(self.first())
        self.publish();return dict(accepted=True)
    def choose(self,ids):
        rows=[r for start in range(0,len(ids),2000) for r in self.ctx.host('python.archive.query',dict(filters=dict(ids=ids[start:start+2000])))['rows']];rows=[r for r in rows if r.get('kind')=='frame'];self.problem=''
        self.ids=[r['id'] for r in rows][:5000];names=lambda key,many:(lambda v:v[0] if len(v)==1 else f'{len(v)} {many}' if v else '')(sorted({str(r.get(key) or '') for r in rows}-{''}))
        self.source=' · '.join(t for t in(names('object','обекта'),names('night','вечери'),amount(len(self.ids))) if t)
        if len(rows)>5000:self.problem='Наведнъж се оглеждат до 5000 кадъра; останалите са за втори път.'
        elif len(self.ids)<3:self.problem='Избери поне 3 кадъра от една вечер: оценителят ги сравнява един с друг.'
    def change(self,p):
        """A field of the window or of the settings page was changed."""
        if self.busy:raise ValueError('Огледът върви. Изчакай го или го спри.')
        values=p.get('values') or {};changed=p.get('element','');o=json.loads(json.dumps(self.options));v=values.get(changed);name=changed.split('-',1)[-1]
        if changed.startswith(('w-','o-')) and name in KINDS:o['kinds'][name]=v
        elif changed.startswith('own-'):o['own'][name]=v
        else:o[name]=v
        self.options=clean(o);self.ctx.save_settings(self.options);self.publish();return dict(saved=True)

    # ---------- the look ----------
    def stopper(self,cancel,*more):
        """One answer to "stop?" from the task, the button and the closing of the plugin."""
        events=(cancel,self.stopping,self.closed,*more)
        class Stop:is_set=staticmethod(lambda:any(e.is_set() for e in events))
        return Stop()
    def begin(self,text):
        with self.lock:
            if self.busy:raise ValueError('AI оценителят е зает с друга проверка.')
            self.busy=True;self.stopping.clear();self.progress=text;self.problem=''
        self.publish()
    def end(self):self.busy=False;self.progress='';self.publish()
    def submit(self,title,work,tier='important'):
        def guarded(cancel,progress):
            def told(done,total,text):self.progress=f'{text} · {100*done//max(1,total)} %' if ' · ' not in text else text;progress(done,total,text);self.publish(True)
            try:return work(cancel,told)
            finally:self.end()
        return self.ctx.task(title,guarded,'tools',tier)
    def start(self,p):return self.look(list(self.ids),self.source)
    def look_report(self,p):
        ids=(p.get('context') or {}).get('ids') or []
        if self.busy:raise ValueError('AI оценителят е зает с друга проверка.')
        self.choose(ids);return self.look(list(self.ids),self.source)
    def look(self,ids,source,new=False):
        if len(ids)<3:raise ValueError('Избери поне 3 кадъра от една вечер.')
        self.begin('Започва…')
        def work(cancel,progress):
            stop=self.stopper(cancel);current=self.ctx.inspection('selection',dict(scope='report'));report=current.get('reportId') if set(ids)<=set(current.get('ids') or []) else None
            try:result=Look(self.ctx,self.net,int(self.options['near']),int(self.options['night'])).run(ids,report,stop,progress)
            except InterruptedError:self.problem='Огледът е спрян.';raise
            except Exception as error:self.problem=str(error) or 'Огледът не завърши.';raise
            cuts=self.net.cuts;doubtful=[f for f in result['frames'] if verdict.choose(f,self.options,cuts)[0]];notes=[]
            if self.options['chart']:
                try:self.warn(result,ids)
                except (ValueError,OSError) as error:notes.append(f'Предупрежденията не са показани в „Качество на кадрите“: {error}')
            gone=[f for f in doubtful if self.options['after']=='exclude' and f['decision']!='excluded' and verdict.surely(f,self.options,cuts)]
            if gone:
                try:self.decide(result,{f['id']:'excluded' for f in gone});notes.append(f'Изключени са сигурните: {len(gone)}.')
                except (ValueError,OSError,PermissionError) as error:notes.append(str(error))
            text=f'Огледани са {amount(len(result["frames"]))}, съмнителни {len(doubtful)}.'
            if new:self.waiting=dict(result=result,source=source,frames=result['frames']);self.ctx.notify('Новите кадри: '+text,'normal')
            else:self.take_result(result,source)
            self.problem=' '.join(notes);return dict(message=text,frames=len(result['frames']),doubtful=len(doubtful))
        try:return self.submit('AI оценител · оглед на кадрите',work,'ambient' if new else 'important')
        except Exception:self.end();raise
    def take_result(self,result,source):
        self.result,self.source,self.ids,self.more=result,source,[f['id'] for f in result['frames']],False;self.found=None;self.samples={};self.save();self.at=None;self.show(self.first())
    def show_new(self,p):
        if self.waiting:w,self.waiting=self.waiting,None;self.take_result(w['result'],w['source']);self.publish()
        return dict(accepted=True)
    def save(self):write(self.folder/'last.json',dict(schema=self.net.document['schema'],source=self.source,result=self.result))
    def stop(self,p):self.stopping.set();return dict(message='Огледът спира…')
    def warn(self,result,ids):
        """The findings as warnings in the report of the program; its own warnings and the user's choice stay."""
        rows=[];mine=set(ids)
        for f in result['frames']:
            if f['id'] not in mine:continue
            kind,p=verdict.choose(f,self.options,self.net.cuts);rows.append(dict(id=f['id'],quality=f['quality'],warnings=[dict(type=verdict.WARNING[kind],score=p,severity='high' if verdict.surely(f,self.options,self.net.cuts) else 'medium',origin='ai',message=f'{NAME[kind]} · {verdict.summary(kind,[f])}')] if kind else []))
        self.ctx.inspection('annotate',dict(reportId=result['reportId'],annotations=rows))

    # ---------- going through the frames ----------
    def first(self):
        """The surest finding, or the first frame."""
        frames=self.result['frames'];return max(range(len(frames)),key=lambda i:(lambda k,p:(bool(k),p if k else 0,-i))(*verdict.choose(frames[i],self.options,self.net.cuts)))
    def show(self,at):
        self.at=max(0,min(len(self.result['frames'])-1,at));self.truth='';self.film=self.make_film()
    def make_film(self):
        frames=self.result['frames'];me=frames[self.at]
        if me['sky'] is None or me['noise'] is None or me['error'] and not me['count']:return ''
        row=[i for i,f in enumerate(frames) if (f['object'],f['telescope'],f['filter'])==(me['object'],me['telescope'],me['filter']) and not (f['error'] and not f['count'])];k=row.index(self.at);first=max(0,min(k-2,len(row)-5));cells=[(i,'this' if i==self.at else '') for i in row[first:first+5]]
        best=next((i for r in me['refs'] for i,f in enumerate(frames) if f['id']==r),None)
        if best is not None:cells.append((best,'best'))
        out=[]
        for i,mark in cells:
            f=frames[i]
            try:image=self.sample(f)
            except (OSError,ValueError):
                if i==self.at:return ''
                continue
            if not out or image.shape==out[0]['sample'].shape:out.append(dict(sample=image,sky=f['sky'],noise=f['noise'],time=verdict.clock(f,'%H:%M:%S'),count=f['count'],mark=mark,place=me['place'] if i==self.at and self.kind(me)=='trail' else None))
        return pictures.film(out)
    def sample(self,f):
        """A small picture of the frame, of the size that was looked at; the last few stay, for the next step."""
        ident=f['id']
        if ident not in self.samples:
            image=self.ctx.inspection('sample',dict(id=ident,edge=f['edge']))['image'].astype('float32')
            while len(self.samples)>=24:self.samples.pop(next(iter(self.samples)))
            self.samples[ident]=image
        return self.samples[ident]
    def go(self,at):self.show(at);self.publish();return dict(accepted=True)
    def step(self,by):self.frame();return self.go(self.at+by)
    def event(self,p):
        event=next((e for e in self.events() if str(e['first'])==str((p.get('selected') or {}).get('id'))),None)
        if event is None:raise ValueError('Събитието вече не е в списъка.')
        frames=self.result['frames'];ids=set(event['ids']);return self.go(max((i for i,f in enumerate(frames) if f['id'] in ids),key=lambda i:verdict.choose(frames[i],self.options,self.net.cuts)[1]))
    def show_more(self,p):self.more=not self.more;self.publish();return dict(accepted=True)
    def open(self,p):self.ctx.inspection('show',dict(id=self.frame()['id']));return dict(accepted=True)

    # ---------- decisions and corrections ----------
    def decide(self,result,wanted):
        """Changes the choice and keeps what stood before."""
        before=self.ctx.inspection('decide',dict(decisions=wanted))['before']
        for ident,value in wanted.items():
            if value=='excluded' and self.options['undo']:self.excluded.setdefault(ident,before.get(ident))
            elif value!='excluded':self.excluded.pop(ident,None)
        write(self.folder/'excluded.json',self.excluded)
        for f in result['frames']:
            if f['id'] in wanted:f['decision']=wanted[f['id']]
    def kind(self,f):return verdict.choose(f,self.options,self.net.cuts)[0]
    def exclude(self,p):
        f=self.frame();back=f['decision']=='excluded';kind=self.kind(f);self.decide(self.result,{f['id']:self.excluded.get(f['id'],'approved') if back else 'excluded'})
        if self.options['keep'] and kind and f['z'] and not back and not self.lessons.known(f):self.lessons.remember(f,kind)
        self.save();self.publish();return dict(message='Кадърът е върнат в подбора.' if back else 'Кадърът е изключен от подбора. Файлът остава на мястото си.')
    def leave(self,p):
        """The finding is wrong: the frame stays and teaches that it is clear."""
        f=self.frame();learns=self.options['keep'] and f['z']
        if learns:self.lessons.remember(f,'clear')
        self.publish();return dict(message='Остава в подбора'+('; запомнен е като чист кадър.' if learns else '.'))
    def exclude_event(self,p):
        f=self.frame();event=next((e for e in self.events() if f['id'] in e['ids']),None)
        if event is None:raise ValueError('Този кадър не е част от събитие.')
        wanted={i:'excluded' for i in event['ids'] if self.decision(i)!='excluded'};self.decide(self.result,wanted)
        self.save();self.publish();return dict(message=f'Изключени са {amount(len(wanted))}. Файловете остават на местата си.')
    def restore(self,p):
        if self.busy:raise ValueError('Огледът върви. Изчакай го или го спри.')
        wanted=dict(self.excluded);n=len(wanted)
        if not n:return dict(message='Няма изключени оттук кадри.')
        lost=0
        try:self.ctx.inspection('decide',dict(decisions=wanted))
        except (OSError,ValueError):   # some are gone from the archive: the rest one by one
            for ident,value in wanted.items():
                try:self.ctx.inspection('decide',dict(decisions={ident:value}))
                except (OSError,ValueError):lost+=1
        self.excluded={};write(self.folder/'excluded.json',self.excluded)
        for f in (self.result or {}).get('frames',[]):
            if f['id'] in wanted:f['decision']=wanted[f['id']]
        if self.result:self.save()
        self.publish();return dict(message=f'Върнати са {amount(n-lost)}.'+(f' {lost} вече не са в архива.' if lost else ''))
    def set_truth(self,p):self.truth=(p.get('values') or {}).get('truth','');return dict(accepted=True)
    def remember(self,p):
        f=self.frame();truth=(p.get('values') or {}).get('truth') or self.truth;self.lessons.remember(f,truth);self.publish();return dict(message=f'Запомнено: {dict(view.TRUTH)[truth].lower()}. Общо {len(self.lessons.rows)}.')
    def learn(self,p):
        if not self.lessons.ready():raise ValueError('Още няма достатъчно запомнени оценки.')
        self.begin('Учи се от твоите поправки…')
        def work(cancel,progress):
            new,text=self.lessons.learn(self.net,self.stopper(cancel),progress)
            if new:self.models.use(new)
            if new and self.result:self.judge_again()
            self.problem=text;self.ctx.notify(text,'success' if new else 'normal');return dict(message=text,learned=bool(new))
        try:return self.submit('AI оценител · учене',work)
        except Exception:self.end();raise
    def judge_again(self):
        """The same numbers through the new model; the pictures are not needed."""
        import numpy as np
        for f in self.result['frames']:
            if f['z']:f['p'][:4]=[round(float(v),4) for v in self.net(np.array([np.nan if v is None else v for v in f['z']],float))[0]]
        self.save()
    def unlearn(self,p):
        if self.busy:raise ValueError('Огледът върви. Изчакай го или го спри.')
        self.models.back()
        if self.result:self.judge_again()
        self.publish();return dict(message='Върнат е предишният модел.')
    def exchange(self):folder=self.folder/'Примери';folder.mkdir(exist_ok=True);return folder
    def give(self,p):
        path=self.exchange()/time.strftime('primeri-%Y-%m-%d-%H%M.json');n=self.lessons.give(path);return dict(message=f'Изнесени са {n} примера в {path}',copyText=str(path))
    def take(self,p):
        folder=self.exchange();files=sorted(folder.glob('*.json'));new=0
        if not files:return dict(message=f'Сложи файла с примери в {folder} и натисни пак.',copyText=str(folder))
        for file in files:new+=self.lessons.take(file)
        self.publish();return dict(message=f'Добавени са {new} нови примера от {len(files)} файла.')

    # ---------- new frames ----------
    def watch(self):
        """Looks at frames that came into the archive, when the option is on: once no more come for a minute."""
        def run():
            since=time.time();seen=0
            while not self.closed.wait(60):
                if not self.options['new']:since=time.time();seen=0;continue
                try:
                    rows=[r for r in self.ctx.host('python.archive.query',dict(filters=dict(since=since)))['rows'] if r.get('kind')=='frame'];n=len(rows)
                    if n>=3 and n==seen and not self.busy:since=time.time();seen=0;self.look([r['id'] for r in rows][:5000],f'Нови · {amount(n)}',True)
                    else:seen=n
                except Exception:continue   # the archive is busy: again in a minute
        threading.Thread(target=run,daemon=True,name='ai-new-frames').start()
