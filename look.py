"""What the model is told about a frame: the program's numbers against its neighbours and the clearest frames
of the night, and a look at the picture laid over its neighbours, so that only what changed is left.

The change between aligned neighbours follows Zackay, Ofek & Gal-Yam 2016 in its simplest form, a plain
difference in units of the noise. The search for a straight trail sums the light along every line
(the Radon transform; for satellites see Nir, Zackay & Ofek 2018)."""
from __future__ import annotations
import collections,math,threading
import numpy as np
from scipy.ndimage import minimum_filter,uniform_filter

SCHEMA=1            # a change of the numbers below makes old models and old examples useless
SIDE=480            # the long side of the picture that is looked at
NEAR,NIGHT=4,3
MINUTES=90          # the clearest frames are taken from this far around the frame
NAMES=['stars_near','stars_night','flux_near','flux_night','flux_spread','sky_near','sky_night','noise_near','fwhm_near','fwhm_night','hfr_near','round','round_near','round_night',
       'aligned_angles','axis','fwhm_minor_near','patches','patches_max','patches_night','patches_max_night','halo_near','halo_night','line','line_length','line_second','line_width','bright_pixels','line_part','program_track','dark',
       'no_near','no_night']
FLAGS=['program_track','dark','no_near','no_night']
MORE=['aligned_angles','axis','patches','patches_max','patches_night','patches_max_night','halo_near','halo_night','line','line_length','line_second','line_width','bright_pixels','line_part']   # more of these is worse
SHAPES=['fwhm_near','fwhm_night','hfr_near','round','round_near','round_night','aligned_angles','axis','fwhm_minor_near','halo_near','halo_night']
X,Y,A,F,G,T,S,H=range(8)   # the columns of a star list

def middle(values):
    v=np.asarray(values,float);v=v[np.isfinite(v)];return float(np.median(v)) if len(v) else math.nan
def ratio(a,b):return math.log(max(a,1e-6)/max(b,1e-6)) if math.isfinite(a) and math.isfinite(b) else math.nan

class Frame:
    """The numbers of one frame from the program's report. ``image`` is there only while it is looked at."""
    def __init__(self,row,when):
        self.id=row['id'];self.name=row.get('name') or row['id'];self.meta=row.get('meta') or {};self.when=when;self.error=row.get('error') or '';self.decision=row.get('decision')
        self.shape=(int(row.get('height') or 0),int(row.get('width') or 0));self.sky=float(row.get('skyMedian') or 0);self.noise=max(float(row.get('noise') or 0),1e-6)
        self.stars=np.array([[s['x'],s['y'],s['amplitude'],s['fwhm'],s['fwhmY'],s['angle'],float(bool(s.get('saturated'))),s['hfr']] for s in row.get('starList',[])[:256]],np.float32).reshape(-1,8)
        self.count=int(row.get('stars') or 0);self.dark=float(row.get('darkFraction') or 0);self.track=any(w.get('type')=='bright-track' for w in row.get('warnings',[]))
        self.step=max(1,round(max(self.shape)/SIDE));self.edge=min(1536,max(128,math.ceil(max(self.shape)/self.step)));self.form=form(self.stars);self.image=None;self.halo=math.nan;self.grid=None
        self.clear=math.log(self.count+1)+(float(np.median(np.log(np.sort(light(self.stars))[-30:]))) if len(self.stars) else -99.)   # many and bright stars
    def see(self,picture):
        """``picture``: the frame made ``step`` times smaller."""
        self.image=((picture-self.sky)/self.noise).clip(-200,6e4).astype(np.float32);self.halo=halo(self.image,self.stars,self.step);self.grid=patches(self.image)

def form(stars):
    """Width, roundness and the common direction of the stars."""
    good=stars[stars[:,S]==0] if (stars[:,S]==0).sum()>=3 else stars
    if len(good)<3:return dict.fromkeys(('fwhm','minor','round','hfr','together','axis'),math.nan)
    w=good[:80];e=1-w[:,G]/w[:,F];z=abs(np.sum(e*np.exp(2j*w[:,T]))/max(e.sum(),1e-6))
    return dict(fwhm=middle(w[:,F]),minor=middle(w[:,G]),round=middle(w[:,G]/w[:,F]),hfr=middle(w[:,H]),together=float(z),axis=float(z*e.mean()))

def halo(image,stars,step):
    """Light 3-6 star widths away from the brightest stars, as a share of their own light: thin cloud spreads it."""
    out=[];h,w=image.shape
    for s in stars[:6]:
        r=max(3,s[F]/step);x,y=s[X]/step,s[Y]/step;far=int(10*r)+1
        if not(far<x<w-far and far<y<h-far):continue
        cut=image[int(y)-far:int(y)+far+1,int(x)-far:int(x)+far+1];yy,xx=np.mgrid[-far:far+1,-far:far+1];d=np.hypot(yy,xx);core=cut[d<=2*r].sum()
        if core>0:out.append((np.median(cut[(d>3*r)&(d<=6*r)])-np.median(cut[d>8.5*r]))*(math.pi*27*r*r)/core)
    return middle(out)

def pairs(a,b,matrix):
    """Which stars of ``a`` are which of ``b``."""
    if not len(a) or not len(b):return np.zeros(0,int),np.zeros(0,int)
    p=np.c_[a[:,:2],np.ones(len(a))]@np.asarray(matrix,float).T;p=p[:,:2]/p[:,2:]
    d=np.hypot(p[:,None,0]-b[None,:,0],p[:,None,1]-b[None,:,1]);j=d.argmin(1);ok=d[np.arange(len(a)),j]<3;return np.flatnonzero(ok),j[ok]
def light(stars):return stars[:,A]*stars[:,F]*stars[:,G]

ANGLES=np.arange(0,180,1.5);COS,SIN=np.cos(np.radians(ANGLES)),np.sin(np.radians(ANGLES))
BLOCKS=4
_places=[None,None];_guard=threading.Lock()
def places(shape):
    """For every direction: which block of the picture and which line of it each pixel lies on. Kept for one picture size."""
    with _guard:
        if _places[0]!=shape:
            h,w=shape;gy,gx=np.mgrid[:h,:w].astype(np.float32);reach=int(math.hypot(h,w))+2;size=2*reach+1
            block=(np.minimum(np.arange(h)*BLOCKS//h,BLOCKS-1)[:,None]*BLOCKS+np.minimum(np.arange(w)*BLOCKS//w,BLOCKS-1)[None])*size+reach
            _places[1]=np.stack([(np.rint(gx*np.float32(c)+gy*np.float32(s)).astype(np.intp)+block).ravel() for c,s in zip(COS,SIN)]),reach;_places[0]=shape
        return _places[1]
def forget():
    """Frees the table of places (about 120 MB) when the look is over."""
    with _guard:_places[:]=[None,None]
def glow(z,mask):
    """Takes out of ``mask`` the rows and columns near the ends of the picture that shine as a whole: the sensor, not a trail."""
    for a,m in((z,mask),(z.T,mask.T)):
        n=np.maximum(m.sum(1),1);k=max(8,len(a)*2//25);lit=np.abs((a*m).sum(1))/np.sqrt(n)>4;lit[k:-k]=False;m[lit]=False
COUNT=1e6   # one sum carries the light (always below half of this) and, in units of this, the number of pixels
def line(change,stars,step,use=None):
    """The brightest straight line in what changed, by the light summed along it (Radon transform, as Nir et al. 2018):
    strength in units of the noise, length, strength in another direction, width, share of bright pixels, strength in the
    best part of the picture (a short trail drowns in a long line), and where it lies (direction, distance from the corner)."""
    h,w=change.shape;mask=np.ones(change.shape,bool) if use is None else use.copy();mask[:4]=mask[-4:]=mask[:,:4]=mask[:,-4:]=False
    for s in stars[:200]:
        r=int(max(2,1.8*s[F]/step+min(12,math.log10(max(s[A],1))*1.2)));x,y=int(s[X]/step),int(s[Y]/step);mask[max(0,y-r):y+r+1,max(0,x-r):x+r+1]=False
    v=change[mask]
    if len(v)<1000:return 0,0,0,0,0,0,None
    centre=np.median(v);scale=1.4826*np.median(np.abs(v-centre))+1e-6;z=np.clip((change-centre)/scale,-3,3);glow(z,mask);share=float(((change-centre)/scale>2.2)[mask].mean());z=np.where(mask,z-z[mask].mean(),0);spread=float(z[mask].std())+1e-6
    index,reach=places((h,w));size=2*reach+1;weight=(z+mask*COUNT).ravel().astype(np.float64);light_=np.empty((len(ANGLES),BLOCKS,BLOCKS,size),np.float32);count=np.empty_like(light_)
    for a in range(len(ANGLES)):
        t=np.bincount(index[a],weights=weight,minlength=BLOCKS*BLOCKS*size).reshape(BLOCKS,BLOCKS,size);n=np.rint(t/COUNT);count[a]=n;light_[a]=t-n*COUNT
    def score(t,n,least):
        t,n=t[...,:-1]+t[...,1:],n[...,:-1]+n[...,1:];np.maximum(n,1,out=n);t/=np.sqrt(n);t[n<=least]=0;t/=spread;return t   # two lines wide
    def halves(v):v=v[:,:-1]+v[:,1:];return v[:,:,:-1]+v[:,:,1:]   # nine overlapping parts, half as high and half as wide
    whole=score(light_.sum((1,2)),count.sum((1,2)),min(h,w)*.3);parts=score(halves(light_),halves(count),min(h,w)*.15)
    a,b=np.unravel_index(whole.argmax(),whole.shape);top=float(whole[a,b]);i,_,_,j=np.unravel_index(parts.argmax(),parts.shape);part=float(parts.max())
    y,x=np.nonzero((np.abs((index[a]%size).reshape(h,w)-b-.5)<1)&mask);along=-x*SIN[a]+y*COS[a];long=0.
    if len(along)>48:
        cell=((along-along.min())/(np.ptp(along)+1e-6)*24).astype(int).clip(0,23);mean=np.bincount(cell,weights=z[y,x],minlength=24)/np.maximum(np.bincount(cell,minlength=24),1);long=float((mean>max(.3*top*spread/math.sqrt(len(along)),0)).mean())
    other=whole.max(1);other[[(a+k)%len(ANGLES) for k in range(-5,6)]]=0
    if part>top:a,b=i,j
    return top,long,float(other.max()),float((whole[a]>whole[a].max()*.5).sum()),share,part,(float(ANGLES[a]),float(b+.5-reach))

def patches(image):
    """The sky in an 8 x 6 grid, in units of the noise."""
    h,w=image.shape;m,n=(8,6) if h>=w else (6,8);a,b=h//m,w//n;return np.median(image[:a*m,:b*n].reshape(m,a,n,b),(1,3))

def median_of(pictures):
    """The median of each pixel over the pictures that show it; numpy's own is four times slower on so few."""
    v=np.sort(np.stack(pictures),0);n=np.isfinite(v).sum(0);take=lambda k:np.take_along_axis(v,k[None],0)[0]
    return np.where(n>0,(take(np.maximum(n-1,0)//2)+take(np.minimum(n//2,len(v)-1)))/2,np.nan)

def inside(area,edge):
    """The pixels of ``area`` further than ``edge`` from its end; the end of the picture does not count."""
    return minimum_filter(area,2*edge+1,mode='nearest')

def change(frame,others):
    """What the picture shows that its neighbours do not. ``others``: (frame, matrix from this frame onto it, warp)."""
    step,image=frame.step,frame.image;scale=np.diag([1/step,1/step,1.]);back=[];raw=[]
    for o,matrix,warp in others:
        if o.image is None or o.shape!=frame.shape:continue
        laid=warp(o.image,np.linalg.inv(scale@np.asarray(matrix,float)@np.linalg.inv(scale)),image.shape)
        if np.isfinite(laid).mean()>.5:back.append(laid);raw.append(o.image)
    base=None
    if len(back)>=2:base=median_of(back)
    if len(back)==2:   # the middle of two would leave half of a trail that only one of them has: the darker one, and what noise takes from it (0.56 of a sigma)
        d=back[0]-back[1];both=np.isfinite(d);base=np.fmin(*back)+both*.564*1.4826/math.sqrt(2)*float(np.median(np.abs(d[both]))) if both.any() else base
    if base is None:left=image-np.median(image);seen=None;use=None
    else:
        seen=np.isfinite(base);left=np.where(seen,image-np.where(seen,base,0),0);use=seen.copy()
        for b in back:shown=np.isfinite(b);use&=inside(shown,max(image.shape)//32)|inside(~shown,5)   # where a neighbour ends there is a step and its edge glows
        # pixels, columns and rows that stay in one place of the sensor while the sky moves are its own faults
        still=np.median(np.stack(raw),0);still=still-uniform_filter(np.clip(still,-4,4),21);still[np.abs(still)<4*np.median(np.abs(still))]=0
        for q in frame.stars[:200]:
            e=int(3+2*q[F]/step);x,y=int(q[X]/step),int(q[Y]/step);still[max(0,y-e):y+e+1,max(0,x-e):x+e+1]=0
        use&=still==0;column=(still!=0).mean(0)>.25;row=(still!=0).mean(1)>.25;column|=np.roll(column,1)|np.roll(column,-1);row|=np.roll(row,1)|np.roll(row,-1);use[:,column]=False;use[row]=False
    grid=patches(image if base is None else np.where(seen,left,np.median(left[seen])));grid=grid-np.median(grid)
    return dict(line=line(left-uniform_filter(np.clip(left,-4,4),21),frame.stars,step,use),patches=grid,alone=base is None)

def still(matrix,shape):
    """Whether two frames look at the same place: no corner moves by more than a tenth of the frame. In a mosaic a nebula that
    enters the frame is not a cloud."""
    if matrix is None:return False
    h,w=shape;p=np.array([[0,0,1],[w,0,1],[0,h,1],[w,h,1]],float)@np.asarray(matrix,float).T;return bool(np.hypot(p[:,0]/p[:,2]-[0,w,0,w],p[:,1]/p[:,2]-[0,0,h,h]).max()<=.1*max(shape))
def features(frame,near,night,seen):
    """The numbers in the order of NAMES. ``near`` and ``night``: (frame, matrix or None); ``seen``: from change()."""
    f=dict.fromkeys(NAMES,math.nan);me=frame.form
    def against(others):
        out=collections.defaultdict(list)
        for o,matrix in others:
            q=o.form
            for key,name in(('fwhm','fwhm'),('minor','minor'),('hfr','hfr')):out[key].append(ratio(me[name],q[name]))
            out['round'].append(me['round']-q['round']);out['halo'].append(o.halo);out['sky'].append((frame.sky-o.sky)/o.noise);out['noise'].append(ratio(frame.noise,o.noise))
            if matrix is None:continue
            i,j=pairs(frame.stars,o.stars,matrix);out['stars'].append(ratio(len(frame.stars)+1,len(o.stars)+1))
            if len(i)>=4:v=np.log(light(frame.stars)[i]/light(o.stars)[j]);out['flux'].append(middle(v));out['spread'].append(1.4826*middle(abs(v-np.median(v))))
        return {k:middle(v) for k,v in out.items()}
    for end,found in(('near',against(near)),('night',against(night))):
        get=lambda k:found.get(k,math.nan)
        for k in('stars','flux','fwhm','round'):f[f'{k}_{end}']=get(k)
        f['halo_'+end]=frame.halo-get('halo');sky=get('sky');f['sky_'+end]=math.copysign(math.log1p(abs(sky)),sky) if math.isfinite(sky) else sky
        if end=='near':f['flux_spread'],f['noise_near'],f['hfr_near'],f['fwhm_minor_near']=get('spread'),get('noise'),get('hfr'),get('minor')
    f['round'],f['aligned_angles'],f['axis']=me['round'],me['together'],me['axis']
    grid=seen['patches']
    if not seen['alone']:f['patches'],f['patches_max']=math.log1p(20*float(np.std(grid))),math.log1p(20*float(np.abs(grid).max()))   # alone the patches would be the nebula
    others=[o.grid*o.noise/frame.noise for o,matrix in night if o.grid is not None and o.shape==frame.shape and still(matrix,frame.shape)]
    if others and frame.grid is not None:   # a clear frame beside a cloud differs from its neighbours, not from the clearest frames
        grid=frame.grid-np.median(others,0);grid-=np.median(grid);f['patches_night'],f['patches_max_night']=math.log1p(20*float(np.std(grid))),math.log1p(20*float(np.abs(grid).max()))
    l=seen['line'];f['line'],f['line_length'],f['line_second'],f['line_width'],f['bright_pixels'],f['line_part']=math.log1p(max(0,l[0])),l[1],math.log1p(max(0,l[2])),math.log1p(l[3]),l[4]*100,math.log1p(max(0,l[5]))
    f['program_track'],f['dark'],f['no_near'],f['no_night']=float(frame.track),frame.dark,float(seen['alone']),float(not math.isfinite(f['flux_night']))
    if frame.count<8:f.update(dict.fromkeys(SHAPES,math.nan))   # a shape from a handful of stars says nothing
    return [f[n] for n in NAMES]+[frame.halo if frame.count>=8 else math.nan]

def series(rows,counts,usual):
    """What is usual for the whole series: every camera and telescope has its own numbers. A short series leans on ``usual``,
    but only for the worse: a telescope with rounder stars than the usual one has no fault."""
    m=np.array(rows,float);w=min(1.,len(m)/12)
    import warnings
    with warnings.catch_warnings():warnings.simplefilter('ignore',RuntimeWarning);mid=np.nanmedian(m,0)
    usual=np.asarray(usual,float);sign=np.array([-1. if n=='round' else 1. if n in MORE else 0. for n in NAMES]+[1.]);own=np.isfinite(mid)&(sign*(usual-mid)>0);mid=np.where(own,mid,np.where(np.isfinite(mid),w*mid+(1-w)*usual,usual))
    for n in('stars_night','flux_night'):k=NAMES.index(n);mid[k]=max(mid[k],usual[k])   # on a night that is mostly cloudy cloud is not what is usual
    mid[[NAMES.index(n) for n in FLAGS]]=0;return mid,float(np.median(counts))
def ready(row,count,usual):
    """The numbers against the series, as the model takes them."""
    mid,stars=usual;return fair(np.r_[np.asarray(row,float)-mid,math.log((count+2)/(stars+2))])
def fair(z):
    """A frame with brighter stars than its neighbours is not blamed for how it differs from them: the cloud is theirs."""
    if z[NAMES.index('flux_near')]>.1:z[[NAMES.index(n) for n in('stars_near','flux_near','sky_near','noise_near','patches','patches_max','halo_near')]]=0
    return z

def blocked(frame,night):
    """The share of the frame where the stars of the clearest frames are gone altogether while the rest shine as before:
    a branch, a roof, the lid. Cloud dims stars; it does not put out only those behind one edge."""
    h,w=frame.shape;m,n=(8,6) if h>=w else (6,8);best=0.;where=''
    for o,matrix in night:
        if matrix is None or len(o.stars)<24:continue
        back=np.linalg.inv(np.asarray(matrix,float));s=o.stars[:120];p=np.c_[s[:,:2],np.ones(len(s))]@back.T;p=p[:,:2]/p[:,2:]
        inside=(p[:,0]>12)&(p[:,0]<w-12)&(p[:,1]>12)&(p[:,1]<h-12);p,s=p[inside],s[inside]
        if len(p)<24:continue
        near=np.hypot(p[:,None,0]-frame.stars[None,:,0],p[:,None,1]-frame.stars[None,:,1]);j=near.argmin(1);found=near[np.arange(len(p)),j]<4
        if found.sum()<6:continue
        less=middle(np.log(light(frame.stars)[j[found]]/light(s)[found]))
        if less<-.5:continue   # everything is weaker: cloud
        sure=light(s)*math.exp(less)>2*np.percentile(light(frame.stars),10);p,found=p[sure],found[sure]   # only stars that this frame would have shown
        if len(p)<16:continue
        cell=np.minimum((p[:,1]*m/h).astype(int),m-1)*n+np.minimum((p[:,0]*n/w).astype(int),n-1)
        have=np.bincount(cell,minlength=m*n).reshape(m,n);left=np.bincount(cell[found],minlength=m*n).reshape(m,n)
        from scipy.ndimage import label
        gone,k=label((have>=1)&(left==0));known=max(1,(have>=1).sum())
        for i in range(1,k+1):
            stars=int(have[gone==i].sum());share=float((gone==i).sum()/known)
            if stars>=6 and share>best:
                yy,xx=np.nonzero(gone==i);best=share;v=yy.mean()/(m-1)-.5;u=xx.mean()/(n-1)-.5
                where=('горе' if v<0 else 'долу') if abs(v)>=abs(u) else ('вляво' if u<0 else 'вдясно')
    return best,where
