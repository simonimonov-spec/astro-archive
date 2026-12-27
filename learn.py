"""What the user teaches: a frame, what it really is and the numbers the model saw. Nothing of the picture is kept.

A new model is taken only if it is right more often on nights it was not taught with, and not by luck: found faults
and clear frames count equally (balanced accuracy), and the gain is over 3 of its errors on the same frames: the user can ask again and again, and each time is a new chance."""
from __future__ import annotations
import collections,hashlib,json,math,threading,time
from pathlib import Path
import numpy as np
from .look import SCHEMA
from .model import KINDS,INPUTS,FORMAT,Net,entropy

TRUTHS=['clear',*KINDS,'blocked']   # a frame behind a branch teaches that it is not a cloud
ENOUGH=30                           # of a kind and of clear frames, before the answers for that kind are touched
MOST=20000
def write(path,document):
    """Whole or not at all: a stopped program must not leave half a file."""
    part=path.with_name(path.name+'.part');part.write_text(json.dumps(document,ensure_ascii=False,separators=(',',':'),allow_nan=False),encoding='utf-8');part.replace(path)

class Lessons:
    def __init__(self,folder):
        self.folder=Path(folder);self.file=self.folder/'examples.json';self.lock=threading.RLock();self.rows={}
        try:self.rows=self.checked(json.loads(self.file.read_text(encoding='utf-8')))
        except (OSError,ValueError,KeyError,TypeError):
            if self.file.is_file():self.file.replace(self.file.with_name(f'examples-повреден-{int(time.time())}.json'))   # kept, not written over
    @staticmethod
    def checked(document):
        """The good rows of a file; a file from elsewhere is only data."""
        if document.get('format')!='frame-inspector-examples' or not isinstance(document.get('examples'),list):raise ValueError('Това не е файл с примери за оценителя.')
        out={}
        for r in document['examples'][:MOST]:
            z=r.get('z') if isinstance(r,dict) else None
            if document.get('schema')!=SCHEMA or not isinstance(z,list) or len(z)!=INPUTS or any(v is not None and (type(v) not in(int,float) or not abs(v)<1e6) for v in z) or r.get('truth') not in TRUTHS:continue
            out[str(r['key'])[:64]]=dict(truth=r['truth'],z=z,night=str(r.get('night',''))[:40],camera=str(r.get('camera',''))[:16],at=float(r.get('at') or 0))
        return out
    def document(self):return dict(format='frame-inspector-examples',schema=SCHEMA,examples=[dict(key=k,**v) for k,v in self.rows.items()])
    @staticmethod
    def key(frame):return hashlib.sha256(f"{frame['name']}|{frame['when']}".encode()).hexdigest()[:32]
    def remember(self,frame,truth):
        if truth not in TRUTHS or not frame.get('z'):raise ValueError('За този кадър няма измервания, от които да се учи.')
        with self.lock:
            if len(self.rows)>=MOST:raise ValueError(f'Има {MOST} примера. Изнеси ги и научи модела, преди да добавиш още.')
            camera=hashlib.sha256(frame['telescope'].encode()).hexdigest()[:16];self.rows[self.key(frame)]=dict(truth=truth,z=frame['z'],night=frame['night'],camera=camera,at=time.time());write(self.file,self.document())
    def known(self,frame):return (self.rows.get(self.key(frame)) or {}).get('truth')
    def counts(self):return collections.Counter(r['truth'] for r in self.rows.values())
    def ready(self):
        """The kinds with enough examples."""
        n=self.counts();return [k for k in KINDS if n[k]>=ENOUGH and n['clear']>=ENOUGH]
    def give(self,path):write(path,self.document());return len(self.rows)
    def take(self,path):
        if path.stat().st_size>200_000_000:raise ValueError('Файлът е прекалено голям.')
        new=self.checked(json.loads(path.read_text(encoding='utf-8')))
        with self.lock:
            fresh={k:v for k,v in new.items() if k not in self.rows};self.rows.update(dict(list(fresh.items())[:MOST-len(self.rows)]));write(self.file,self.document());return len(fresh)
    def learn(self,net,cancel,progress):
        """(new model or None, what to tell). Judged on whole nights left out, or on every fifth frame when there is one night."""
        with self.lock:rows=list(self.rows.values())
        kinds=self.ready()
        if not kinds:raise ValueError(f'Нужни са поне {ENOUGH} чисти кадъра и поне {ENOUGH} от един вид дефект.')
        x=np.array([[np.nan if v is None else v for v in r['z']] for r in rows],float);y=np.array([[r['truth']==k for k in KINDS] for r in rows],float);weight=np.tile([float(k in kinds) for k in KINDS],(len(rows),1))
        nights=sorted({(r['night'],r['camera']) for r in rows});fold=np.array([nights.index((r['night'],r['camera'])) for r in rows]) if len(nights)>1 else np.arange(len(rows))%5
        if fold.max()>9:fold=fold%10
        before=net(x);after=before.copy()
        for i,k in enumerate(np.unique(fold)):
            if cancel.is_set():raise InterruptedError('Ученето е спряно.')
            progress(i,len(np.unique(fold))+1,'Проверка на нощи, които не е учил');out=fold==k
            if (y[~out].sum(0)[[KINDS.index(q) for q in kinds]]>=5).all():after[out]=Net(net.learned(x[~out],y[~out],weight[~out]))(x[out])
        if cancel.is_set():raise InterruptedError('Ученето е спряно.')
        old,new=(((p>net.cuts)==(y>0)).astype(float) for p in(before,after));sides=[(side,i) for i,k in enumerate(KINDS) if k in kinds for side in(y[:,i]>0,y[:,i]<=0)]
        share=lambda v:float(np.mean([v[side,i].mean() for side,i in sides]));d=new-old;doubt=math.sqrt(sum(d[side,i].var()/side.sum() for side,i in sides))/len(sides)
        text=f'на нощи, които не е учил: преди {100*share(old):.0f} % верни, след {100*share(new):.0f} %'
        if share(d)<=3*doubt or entropy(after,y,weight)>entropy(before,y,weight):return None,'Новият модел не е по-добър ('+text+'). Остава сегашният; нужни са повече и по-разнообразни примери.'
        progress(1,1,'Учене от всички примери');new=net.learned(x,y,weight);new['taught']=dict(examples=len(rows),kinds=kinds,at=time.time(),nights=len(nights));return new,'Научен: '+text+'.'

class Models:
    """The taught model of the plugin, the user's own one and the one before it."""
    def __init__(self,folder,base):
        self.folder=Path(folder);self.base=json.loads(Path(base).read_text(encoding='utf-8'));self.problem='';self.net=Net(self.base)
        try:self.net=Net(json.loads((self.folder/'model.json').read_text(encoding='utf-8')))
        except FileNotFoundError:pass
        except (OSError,ValueError,KeyError,TypeError):self.problem='Твоят модел не е за тази версия; работи основният.'
    @property
    def own(self):return bool(self.net.document.get('taught'))
    @property
    def previous(self):return (self.folder/'model-before.json').is_file()
    def use(self,document):
        net=Net(document);write(self.folder/'model-before.json',self.net.document);write(self.folder/'model.json',document);self.net=net;self.problem=''
    def back(self):
        file=self.folder/'model-before.json';net=Net(json.loads(file.read_text(encoding='utf-8')));write(self.folder/'model.json',net.document);self.net=net;file.unlink()
