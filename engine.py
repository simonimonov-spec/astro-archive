"""The look over a choice of frames: measured by the program, put next to their neighbours, judged by the model.
Pictures are in memory only while their neighbours are looked at; the frames are never changed."""
from __future__ import annotations
import collections,datetime,math,threading
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from . import look,verdict

SHARE=.55           # of the progress: the program's own measuring
APART=20*60         # seconds; further apart frames are not neighbours
BLOCK=24            # frames laid over one common frame

def moment(meta,number):
    """Seconds of the start of the exposure (UTC in the file), or the order of the frames."""
    text=str(meta.get('observed') or '')[:26].rstrip('Z')
    try:
        t=datetime.datetime.fromisoformat(text);return (t if t.tzinfo else t.replace(tzinfo=datetime.timezone.utc)).timestamp()
    except ValueError:return number*60.
def groups(frames):
    """Frames of one camera, target, filter, exposure, gain and size, in the order they were taken: light can be compared only among them."""
    out=collections.defaultdict(list);same=lambda v:float(f'{v:.3g}') if isinstance(v,(int,float)) else v
    for f in frames:out[f.meta.get('telescope'),f.meta.get('object'),f.meta.get('filter'),same(f.meta.get('exposure')),same(f.meta.get('gain')),f.shape].append(f)
    return [sorted(g,key=lambda f:(f.when,f.name)) for g in out.values()]
def neighbours(group,i,count):
    """``count`` frames around the i-th, as many before as after where there are."""
    me=group[i];first=max(0,min(i-count//2,len(group)-1-count))
    return [j for j in range(first,min(len(group),first+count+1)) if j!=i and abs(group[j].when-me.when)<=APART]

class Laid:
    """How the frames of a group lie on each other. Each is laid by its stars over the clearest of its two dozen, and the rest
    follows from that; two frames are laid directly only where that does not hold."""
    def __init__(self,group,register):
        self.group,self.register,self.lock,self.known=group,register,threading.Lock(),{};self.middle=[max(range(k,min(k+BLOCK,len(group))),key=lambda i:group[i].clear) for k in range(0,len(group),BLOCK)]
    def direct(self,i,j):
        with self.lock:slot=self.known.setdefault((i,j),[threading.Lock()])
        with slot[0]:
            if len(slot)==1:slot.append(np.eye(3) if i==j else self.register(self.group[i],self.group[j]))
            return slot[1]
    def __call__(self,i,j):
        """The matrix from the i-th frame onto the j-th, or None."""
        a,b=self.middle[i//BLOCK],self.middle[j//BLOCK];parts=self.direct(i,a),self.direct(a,b),self.direct(j,b)
        if all(m is not None for m in parts):
            m=np.linalg.inv(parts[2])@parts[1]@parts[0];m/=m[2,2];one,two=self.group[i].stars,self.group[j].stars
            if len(look.pairs(one,two,m)[0])>=max(6,.3*min(len(one),len(two))):return m
        return self.direct(i,j)
class Look:
    def __init__(self,ctx,model,near=look.NEAR,night=look.NIGHT):self.ctx,self.model,self.near,self.night=ctx,model,near,night
    def run(self,ids,report_id,cancel,progress):
        def told(part,text):
            if cancel.is_set():raise InterruptedError('Огледът е спрян.')
            progress(int(1000*part),1000,text)
        report=self.ctx.inspection('prepare',dict(ids=list(ids),reportId=report_id),cancel,lambda done,total,text:told(SHARE*done/max(1,total),text))
        frames=[look.Frame(row,moment(row.get('meta') or {},n)) for n,row in enumerate(report['frames'])];limits=self.ctx.inspection('limits')
        out={f.id:verdict.empty(f) for f in frames};good=[f for f in frames if not f.error and min(f.shape)>=64];done=0
        with ThreadPoolExecutor(max(1,min(4,int(limits.get('workers') or 1))),thread_name_prefix='look') as pool:
            try:
                for group in groups(good):
                    result=self.group(group,report['id'],pool,cancel,lambda n:told(SHARE+(1-SHARE)*(done+n)/len(good),f'Оглед на кадрите · {done+n}/{len(good)}'))
                    out.update(result);done+=len(group)
            finally:
                pool.shutdown(wait=True,cancel_futures=True);look.forget()
        return dict(reportId=report['id'],frames=[out[f.id] for f in sorted(frames,key=lambda f:(str(f.meta.get('object')),str(f.meta.get('telescope')),str(f.meta.get('filter')),f.when,f.name))])
    def see(self,frame):
        """The picture of a frame, made small; None when it cannot be read any more."""
        try:frame.see(self.ctx.inspection('sample',dict(id=frame.id,edge=frame.edge))['image'])
        except (OSError,ValueError) as error:frame.error=str(error) or 'Кадърът не се чете.'
        return frame
    def warp(self,picture,matrix,shape):return self.ctx.inspection('warp',dict(image=picture,matrix=matrix,shape=tuple(int(v) for v in shape),cval=math.nan))
    def register(self,report,a,b):
        """The matrix from the pixels of ``a`` onto those of ``b``, by their stars."""
        try:m=self.ctx.inspection('register',dict(reportId=report,sourceId=a.id,targetId=b.id))['matrix'];return None if m is None else np.array(m,float)
        except (OSError,ValueError,KeyError):return None
    def group(self,group,report,pool,cancel,told):
        laid=Laid(group,lambda a,b:self.register(report,a,b));near=[neighbours(group,i,self.near) for i in range(len(group))];ties=[None]*len(group);seen=[None]*len(group);step=16;ready=0
        def one(i):
            if cancel.is_set() or group[i].image is None:return
            ties[i]=[(group[j],laid(i,j)) for j in near[i]]
            seen[i]=look.change(group[i],[(o,m,self.warp) for o,m in ties[i] if m is not None])
        for start in range(0,len(group),step):
            stop=min(len(group),start+step);reach=max(max(near[i],default=i) for i in range(start,stop));reach=max(reach,stop-1)
            list(pool.map(self.see,group[ready:reach+1]));ready=max(ready,reach+1);list(pool.map(one,range(start,stop)));told(stop)
            later=min((min(near[i],default=i) for i in range(stop,len(group))),default=len(group))
            for f in group[:min(stop,later)]:f.image=None
        def numbers(i):
            if seen[i] is None:return None
            me=group[i];pool_=sorted((j for j in range(len(group)) if j!=i and j not in near[i] and seen[j] is not None and abs(group[j].when-me.when)<look.MINUTES*60),key=lambda j:(-round(group[j].clear,2),abs(j-i)))[:4*self.night];night=[]
            for j in pool_:
                if len(night)==self.night:break
                m=laid(i,j)
                if m is not None:night.append((group[j],m))
            ref=night or [(group[j],None) for j in pool_[:self.night]]
            return look.features(me,ties[i],night,seen[i]),look.blocked(me,night),ref
        got=list(pool.map(numbers,range(len(group))));nights=collections.defaultdict(list);out={}
        for i,g in enumerate(got):
            if g is not None:nights[group[i].meta.get('night') or ''].append(i)
        if any(len(v)<12 for v in nights.values()):nights={'':[i for v in nights.values() for i in v]}   # too few to know what is usual on that night
        for members in nights.values():
            if not members:continue
            usual=look.series([got[i][0] for i in members],[group[i].count for i in members],self.model.usual);z=np.array([look.ready(got[i][0],group[i].count,usual) for i in members]);p=self.model(z)
            for i,row,chance in zip(members,z,p):out[group[i].id]=verdict.judged(group[i],got[i][0],row,chance,got[i][1],got[i][2],seen[i],[group[j].id for j in near[i]])
        for f in group:
            if f.id not in out:out[f.id]=verdict.empty(f)
        return out
