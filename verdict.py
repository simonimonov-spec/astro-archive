"""From the numbers of the model to what a person reads: the finding, how sure it is, the events of the night and the reasons."""
from __future__ import annotations
import datetime,math
import numpy as np
from .look import NAMES

KINDS=['cloud','trail','trailing','blur','blocked']
WARNING=dict(cloud='cloud',trail='satellite',trailing='elongation',blur='focus',blocked='obstruction')   # their names in the report of the program
NAME=dict(cloud='Облак',trail='Спътник',trailing='Лошо водене',blur='Размазани',blocked='Закрито небе')
BLOCKED_CUT=.5
ROUND=.9            # none of the 133 taught examples of bad tracking is rounder
STRICT=('sure','normal','doubt','own')
GROUPS=dict(light=['stars_near','stars_night','flux_near','flux_night','flux_spread'],halo=['halo_near','halo_night'],sky=['sky_near','sky_night','noise_near','patches','patches_max','patches_night','patches_max_night'],
            width=['fwhm_near','fwhm_night','hfr_near','fwhm_minor_near'],shape=['round','round_near','round_night','aligned_angles','axis'],
            line=['line','line_length','line_second','line_width','bright_pixels','line_part','program_track'])
SENSE=dict(cloud=('light','halo','sky'),trail=('line',),trailing=('shape','width'),blur=('width','shape','light'))   # what can speak for each finding
AT={k:[NAMES.index(n) for n in v] for k,v in GROUPS.items()};AT['light'].append(len(NAMES)+1);AT['halo'].append(len(NAMES))   # and the two against the series

def number(v,digits=4):return None if v is None or not math.isfinite(float(v)) else round(float(v),digits)
def empty(frame):
    """A frame that could not be judged."""
    return dict(id=frame.id,name=frame.name,when=frame.when,night=str(frame.meta.get('night') or ''),object=str(frame.meta.get('object') or ''),telescope=str(frame.meta.get('telescope') or ''),
                filter=str(frame.meta.get('filter') or ''),count=frame.count,sky=number(frame.sky),noise=number(frame.noise),edge=frame.edge,decision=frame.decision,p=None,x=None,z=None,quality=None,near=[],refs=[],place=None,where='',ref={},error=frame.error or 'Няма с какво да се сравни.')
def judged(frame,x,z,chance,blocked,refs,seen,near):
    share,where=blocked;hidden=share/(share+.08) if share>0 else 0.
    chance=np.array(chance,float)
    if not refs and not math.isfinite(x[NAMES.index('fwhm_near')]):chance[3]=0.   # nothing to compare the width of the stars with
    if x[NAMES.index('round')]>=ROUND:   # a round star is not drawn out; when it is wider than its neighbours, it is blurred
        if x[NAMES.index('fwhm_near')]>.1:chance[3]=max(chance[2:])
        chance[2]=0.
    if refs and frame.count<8:   # a handful of stars has no shape: the stars are hidden, or too blurred to be found
        count,sky,noise=(float(np.median([getattr(o,n) for o,_ in refs])) for n in('count','sky','noise'));bright=frame.sky>sky+.5*noise;lost=float(chance[[0,2,3]].max());flat=frame.count<3 and count>=20 and frame.noise<.6*noise
        chance[[0,2,3]]=[lost,0,0] if bright else [chance[0],0,max(chance[2:])]
        if flat:   # and no light of the sky either: the lid when it is dark, a cloud that lights up the whole frame when it is bright
            chance*=.3
            if bright:chance[0]=.95
            else:hidden,where=.95,'целият кадър'
    get=lambda n:x[NAMES.index(n)];usual=dict(count=int(np.median([o.count for o,_ in refs])),halo=number(np.nanmedian([o.halo for o,_ in refs])) if any(math.isfinite(o.halo) for o,_ in refs) else None) if refs else {}
    p=[*map(float,chance),float(hidden)];quality=None
    if refs:
        light=get('flux_night');light=light if math.isfinite(light) else min(0.,math.log((frame.count+1)/(usual['count']+1)))
        noise=math.log(frame.noise/max(1e-6,float(np.median([o.noise for o,_ in refs]))));width=get('fwhm_night');width=width if math.isfinite(width) else 0.
        quality=round(100*min(1.,math.exp(light-noise-width))*(1-.6*max(0.,(max(p)-.5)/.5)),1)   # the weight of a point source: light over noise over width
    return dict(empty(frame),error='',p=[number(v) for v in p],x=[number(v,5) for v in x]+[number(z[-1],5)],z=[number(v,5) for v in z],quality=quality,near=near,refs=[o.id for o,_ in refs],place=seen['line'][6],where=where,ref=usual)

def limits(options,cuts,frame=None):
    """The least chance for each kind, by how strict the user wants it. The model's own limits give 5 % false on clear frames.
    With nothing of the night to compare with the limit is higher, and highest for a frame that stands alone."""
    base=[*map(float,cuts),BLOCKED_CUT];way=options.get('strict','normal');less=[0.]*len(base)
    if frame is not None and not frame.get('refs'):less=[.5 if frame.get('near') else .8]*len(base)
    if frame is not None and frame.get('x') and frame['x'][NAMES.index('no_near')]:less[KINDS.index('trail')]=.8   # fewer than two neighbours to take away from the picture: a line of the nebula is not told from a trail
    base=[c+n*(1-c) for c,n in zip(base,less)]
    if way=='own':return [min(.99,max(.3,options['own'][k]/100)) for k in KINDS]
    return [c+.5*(1-c) if way=='sure' else .65*c if way=='doubt' else c for c in base]
def choose(frame,options,cuts):
    """(kind, chance) of what is wrong with the frame; ('' , chance) when nothing is over its limit."""
    if not frame.get('p'):return '',0.
    best=max(((p/c,k,p) for p,c,k in zip(frame['p'],limits(options,cuts,frame),KINDS) if options['kinds'].get(k,True)),default=(0,'',0.));return (best[1],best[2]) if best[0]>=1 else ('',best[2])
def surely(frame,options,cuts):
    kind,p=choose(frame,options,cuts);return bool(kind) and p>=limits(dict(strict='sure'),cuts,frame)[KINDS.index(kind)]

def clock(frame,form='%H:%M'):return datetime.datetime.fromtimestamp(frame['when']).strftime(form) if frame['when']>1e8 else ''
def amount(n):return f'{n} кадър' if n==1 else f'{n} кадъра'
def events(frames,options,cuts,kinds=None):
    """Neighbouring frames with the same finding are one event; one frame between them does not break it."""
    kinds=kinds or [choose(f,options,cuts) for f in frames];same=lambda a,b:(a['night'],a['object'],a['telescope'],a['filter'])==(b['night'],b['object'],b['telescope'],b['filter']);out=[];used=set()
    for i in range(len(frames)):
        kind=kinds[i][0]
        if not kind or i in used:continue
        j=i;inside=[i]
        while True:
            after=next((k for k in(j+1,j+2) if k<len(frames) and kinds[k][0]==kind and same(frames[k],frames[i])),None)
            if after is None:break
            inside.append(after);j=after
        used.update(inside);members=[frames[k] for k in inside];out.append(dict(kind=kind,ids=[f['id'] for f in members],first=inside[0],p=float(np.median([kinds[k][1] for k in inside])),text=summary(kind,members),night=members[0]['night'],start=clock(members[0]),end=clock(members[-1])))
    return out
def value(frame,name):
    v=frame['x'][NAMES.index(name)] if frame.get('x') else None;return math.nan if v is None else v
def summary(kind,members):
    if kind=='cloud':
        if np.median([f['count'] for f in members])<3:return 'звездите почти не се виждат'
        lost=[value(f,'flux_night') for f in members];lost=[v for v in lost if math.isfinite(v)];lost=100*(1-math.exp(float(np.median(lost)))) if lost else 0
        return f'звездите са с {lost:.0f} % по-слаби' if lost>=15 else 'фонът и ореолите се менят'
    return dict(trail='права следа, която я няма в съседните кадри',trailing='звездите са издължени в една посока',blur='звездите са по-широки от обичайното',blocked='звездите в част от кадъра липсват')[kind]

def why(frame,kind,model):
    """The reasons, strongest first: how much the chance falls when a group of numbers is put to what is usual for the
    series (occlusion, Zeiler & Fergus 2014). Then what speaks against. Each is (text, tone)."""
    if not frame.get('z'):return [(frame.get('error') or 'Няма с какво да се сравни.','warning')]
    percent=lambda v:f'{100*(math.exp(v)-1):+.0f} %' if math.isfinite(v) else 'неизвестно';get=lambda n:value(frame,n);finite=lambda *v:next((q for q in v if math.isfinite(q)),math.nan)
    light=finite(get('flux_night'),get('flux_near'));wide=finite(get('fwhm_night'),get('fwhm_near'));many=frame['ref'].get('count');halo=frame['x'][len(NAMES)];lines=math.expm1(max(get('line'),get('line_part')));sky=finite(get('sky_near'),get('sky_night'));uneven=math.expm1(finite(get('patches_max_night'),get('patches_max')))/20
    say=dict(light=(f'Звездите светят {percent(light)} спрямо най-ясните кадри' if math.isfinite(light) else 'Звездите не се напасват с най-ясните кадри')+(f' и са {frame["count"]} вместо {many}' if many else ''),
        halo=f'Светлината около ярките звезди е {halo:.2f}, а в ясните кадри {frame["ref"]["halo"]:.2f}' if halo is not None and frame['ref'].get('halo') is not None else '',
        sky=f'Фонът е неравен: в част от кадъра се отличава от ясните с {uneven:.1f} пъти шума' if uneven>=.2 else f'Фонът се е променил с {math.copysign(math.expm1(abs(sky)),sky):+.1f} пъти шума спрямо съседните кадри' if math.isfinite(sky) else '',
        width=f'Звездите са по-широки: FWHM {percent(wide)}' if wide>.03 else f'Звездите не са размазани: FWHM {percent(wide)}' if math.isfinite(wide) else '',
        shape=f'Кръглостта е {get("round"):.2f} (1 е идеален кръг)'+(f', а {100*get("aligned_angles"):.0f} % от издължаването е в една посока' if get('round')<.85 and math.isfinite(get('aligned_angles')) else '') if math.isfinite(get('round')) else '',
        line=f'Права линия {lines:.0f} пъти над шума, която я няма в съседните кадри' if lines>8 else f'Няма ясна права следа (най-силната е {lines:.0f} пъти над шума)')
    if kind=='blocked':
        place=frame.get('where') or '';return [((f'Няма звезди {place}, а останалите светят както обикновено' if place!='целият кадър' else 'Няма звезди и почти няма светлина, а в съседните кадри има'),'warning'),(say['light'],'normal')]
    z=np.array([math.nan if v is None else v for v in frame['z']],float);out=[]
    if kind:
        i=KINDS.index(kind);full=float(model(z)[0][i]);drop={}
        for name,at in AT.items():part=z.copy();part[at]=0;drop[name]=full-float(model(part)[0][i])
        strong=[g for g in sorted(SENSE[kind],key=drop.get,reverse=True) if drop[g]>.03 and say[g]][:2];out=[(say[g],'warning') for g in strong] or [(say['line' if kind=='trail' else 'light'],'warning')]
        against=[g for g in dict(cloud=('width','line'),trail=('light','width'),trailing=('light','line'),blur=('light','line'),)[kind] if g not in strong and say[g]];out+=[(say[g],'normal') for g in against[:1]]
    else:out=[(say[g],'normal') for g in('light','width','line') if say[g]]
    return out
