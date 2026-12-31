"""The plugin without the program's window: a sky made here, with known faults, and a context that answers as the program does."""
import importlib,math,pathlib,sys,tempfile,threading,types
import numpy as np
PLUGIN=pathlib.Path(__file__).resolve().parents[1];NAME='frame_inspector_test'
if NAME not in sys.modules:package=types.ModuleType(NAME);package.__path__=[str(PLUGIN)];sys.modules[NAME]=package
def load(module):return importlib.import_module(NAME+'.'+module)
SIDE=(960,640);STEP=2

class Sky:
    """Frames of one star field that drifts a little. ``faults``: {number: name}."""
    def __init__(self,count=20,faults=None,seed=3):
        r=np.random.default_rng(seed);h,w=SIDE;self.stars=np.c_[r.uniform(-60,w+60,150),r.uniform(-60,h+60,150),np.exp(r.uniform(math.log(300),math.log(20000),150))];self.faults=faults or {};self.frames={f'f{i:03d}':self.make(i,np.random.default_rng([seed,i])) for i in range(count)}
    def make(self,i,r):
        h,w=SIDE;fault=self.faults.get(i,'');dx,dy=.7*i,-.5*i;wide,narrow,angle=3.2,3.1,.3;sky,noise,dim=1000.,12.,1.
        if fault=='cloud':dim,sky=.35,1120.
        if fault=='blur':wide,narrow=6.2,6.1
        if fault=='short':dim,sky,noise=.4,400.,7.6   # nothing wrong with it, only 120 s among frames of 300 s
        if fault=='trailing':wide=7.5
        stars=[];Y,X=np.mgrid[:h//STEP,:w//STEP]*STEP+.5;picture=np.zeros((h//STEP,w//STEP))
        for a,b,light in self.stars:
            a,b=a+dx,b+dy
            if not(4<a<w-4 and 4<b<h-4) or fault in('lid','thick') or fault=='branch' and b<h*.42:continue
            peak=light*dim*3.2*3.1/(wide*narrow)
            if peak<8*noise:continue
            near=tuple(slice(max(0,int(q-40)//STEP),int(q+40)//STEP+1) for q in(b,a));x,y=X[near]-a,Y[near]-b;u,v=x*math.cos(angle)+y*math.sin(angle),y*math.cos(angle)-x*math.sin(angle)
            glow=(fault=='cloud')*.004*light*(1-dim)*np.exp(-(u*u+v*v)/(2*14**2));picture[near]+=peak*np.exp(-4*math.log(2)*((u/wide)**2+(v/narrow)**2))+glow
            stars.append(dict(x=a+r.normal(0,.03),y=b+r.normal(0,.03),amplitude=peak*r.normal(1,.02),fwhm=wide*r.normal(1,.02),fwhmY=min(narrow*r.normal(1,.02),wide),angle=angle+r.normal(0,.05),hfr=wide*.55,saturated=False,background=sky))
        if fault=='trail':picture+=3*noise*np.exp(-.5*(((X-200)*math.sin(.7)-(Y-300)*math.cos(.7))/2.5)**2)
        if fault=='lid':sky,noise=300.,5.
        if fault=='thick':sky,noise=4000.,6.;picture+=300*np.sin(X/160+Y/230)
        stars.sort(key=lambda s:-s['amplitude']);return dict(picture=(picture+sky+r.normal(0,noise/STEP,picture.shape)).astype(np.float32),stars=stars,sky=sky,noise=noise,exposure=120. if fault=='short' else 300.,when=f'2026-11-17T{18+i//60:02d}:{i%60:02d}:00')

class Context:
    """What the program offers a plugin, as far as this one uses it."""
    def __init__(self,sky=None,folder=None):
        self.sky=sky or Sky();self.folder=pathlib.Path(folder or tempfile.mkdtemp(prefix='ai-test-'));self.commands={};self.documents={};self.saved={};self.decisions={};self.said=[];self.tasks=[];self.annotated=None;self.reads=0;self.report={};self.frames=True
    def storage(self):return self.folder
    def settings(self):return self.saved
    def save_settings(self,values):self.saved=values
    def command(self,name,action):self.commands[name]=action
    def publish(self,place,elements):
        from Core.plugins.contracts import ui_document
        self.documents[place]=ui_document(elements)
    def notify(self,text,tone='normal'):self.said.append(text)
    def rows(self):return [dict(id=i,kind='frame',object='M 45',night='2026-11-17',telescope='T',filter='L') for i in self.sky.frames]
    def host(self,command,p):return dict(rows=[r for r in self.rows() if r['id'] in p['filters'].get('ids',self.sky.frames)])
    def task(self,title,work,section='analysis',tier='important'):
        def run():
            try:work(threading.Event(),lambda *a:None)
            except Exception as error:self.said.append(repr(error))
        t=threading.Thread(target=run);self.tasks.append(t);t.start();return dict(taskId=str(len(self.tasks)))
    def wait(self):
        for t in self.tasks:t.join(60);assert not t.is_alive()
    def inspection(self,action,p=None,cancel=None,progress=None):
        from Backend.Analysis import alignment
        p=p or {}
        if action=='capabilities':return dict(frames=self.frames,rail=self.frames)
        if action=='decisions':return dict(decisions={i:self.decisions.get(i) for i in p['ids']})
        if action=='limits':return dict(memoryMb=2000,workers=2)
        if action=='selection':return dict(ids=[],reportId=None,kind='frames')
        if action=='prepare':
            frames=[]
            for i in p['ids']:
                f=self.sky.frames[i];frames.append(dict(id=i,name=i+'.fit',width=SIDE[1],height=SIDE[0],skyMedian=f['sky'],noise=f['noise'],starList=f['stars'],stars=len(f['stars']),darkFraction=0.,warnings=[],decision=self.decisions.get(i),meta=dict(observed=f['when'],exposure=f['exposure'],night='2026-11-17',object='M 45',telescope='T',filter='L')))
            self.report={f['id']:f for f in frames};progress(1,1,'Измерване');return dict(id='a'*32,frames=frames)
        if action=='sample':
            self.reads+=1;assert p['edge']==SIDE[0]//STEP;return dict(image=self.sky.frames[p['id']]['picture'],step=STEP)
        if action=='register':
            found=alignment.register(self.report[p['sourceId']],self.report[p['targetId']]);return dict(matrix=found[0].tolist() if found else None)
        if action=='warp':return alignment.warp(p['image'],p['matrix'],p['shape'],order=p.get('order',1),cval=p.get('cval',0))
        if action=='decide':
            before={i:self.decisions.get(i) for i in p['decisions']};self.decisions.update(p['decisions']);return dict(changed=len(before),before=before)
        if action=='annotate':self.annotated=p['annotations'];return dict(annotated=len(self.annotated))
        raise AssertionError(action)
