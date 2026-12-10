"""inspector.quality.v1 — the same AI index as the visual check, for other plugins.

Runs the existing pipeline, AI scoring and the whole-series check (as the chart does) on the given
frame IDs, so a frame inside a series event gets the same index here as on the chart. No chart,
no annotations, and the visible inspection result is not replaced. One job at a time, ticket based."""
import math,threading,time,uuid

MAX_IDS=5000

def worst(scores,nights,percent):
    """IDs of the worst ``percent`` per night; frames without a score are kept."""
    by_night={}
    for ident,value in scores.items():
        if value is not None:by_night.setdefault(nights.get(ident,''),[]).append((value,ident))
    removed=[]
    for rated in by_night.values():
        rated.sort();removed+=[ident for _,ident in rated[:math.floor(len(rated)*percent/100)]]
    return removed

def block(inspector,p,jobs):
    """The "AI оценка" block of the plan automation (Astro Archive Beta 1.3): the worst share per night leaves the run."""
    op=p.get('operation')
    if op=='block-start':
        settings=p.get('settings') if isinstance(p.get('settings'),dict) else {}
        percent=settings.get('dropPercent',10)
        if type(percent) not in (int,float) or not 0<=percent<=60:raise ValueError('„Махни най-лошите“ е от 0 до 60 %.')
        if not percent:return dict(ticket='none',message='Нищо не се отхвърля (0 %).')
        nights=p.get('nights') if isinstance(p.get('nights'),dict) else {}
        started=invoke(inspector,dict(operation='score-start',ids=p.get('ids')))
        with inspector.training_lock:jobs[started['ticket']].update(drop=percent,nights={str(k):str(v) for k,v in nights.items()})
        return dict(ticket=started['ticket'],message=f'AI оценка на {len(p.get("ids") or [])} кадъра…')
    ticket=p.get('ticket')
    if op=='block-cancel':
        return invoke(inspector,dict(operation='score-cancel',ticket=ticket)) if ticket!='none' else {}
    if ticket=='none':return dict(state='done',exclude=[],message='Нищо не се отхвърля (0 %).')
    status=invoke(inspector,dict(operation='score-status',ticket=ticket))
    if status['state']=='running':return dict(state='running',message=f"AI оценка · {round(100*status['fraction'])} %")
    if status['state']!='completed':return dict(state='error',message='AI оценката не завърши: '+str(status.get('message','')))
    with inspector.training_lock:job=jobs[ticket];drop,nights=job.get('drop',0),job.get('nights',{})
    scores=invoke(inspector,dict(operation='score-result',ticket=ticket))['scores']
    excluded=worst(scores,nights,drop)
    return dict(state='done',exclude=excluded,message=f'отхвърлени {len(excluded)}')

def invoke(inspector,p):
    op=p.get('operation')
    jobs=inspector.__dict__.setdefault('quality_jobs',{})
    if op=='available':return dict(ok=True)
    if op in ('block-start','block-status','block-cancel'):return block(inspector,p,jobs)
    if op in ('score-status','score-result','score-cancel'):
        with inspector.training_lock:
            job=jobs.get(p.get('ticket'))
            if job is None:raise ValueError('Непозната или изтекла AI задача.')
            if op=='score-cancel':job['cancel'].set();return dict(stopping=job['state']=='running')
            if op=='score-result':
                if job['state']!='completed':raise ValueError(job.get('message') or 'AI индексът още не е готов.')
                result=job.pop('result');job['state']='delivered';return result
            return dict(state=job['state'],fraction=job['fraction'],message=job['message'])
    if op!='score-start':raise ValueError('Непозната операция за AI качество.')
    ids=p.get('ids')
    if not isinstance(ids,list) or not 1<=len(ids)<=MAX_IDS or any(not isinstance(i,str) or not i or len(i)>80 for i in ids):raise ValueError(f'Подай от 1 до {MAX_IDS} ID на кадри.')
    ids=list(dict.fromkeys(ids))
    with inspector.training_lock:
        if inspector.busy:raise ValueError('AI оценителят е зает с друга проверка.')
        inspector.busy=True
        ticket=uuid.uuid4().hex;event=threading.Event()
        job=dict(state='running',message='AI оценка на кадрите…',fraction=0.,updated=time.time(),cancel=event)
        jobs.clear();jobs[ticket]=job
    inspector.publish()
    def work(cancel,progress):
        class Stop:
            def is_set(_):return event.is_set() or cancel.is_set() or inspector.closed
        def update(done,total,message):
            if Stop().is_set():raise InterruptedError('AI оценката е спряна.')
            with inspector.training_lock:job.update(message=str(message),fraction=max(0.,min(1.,done/max(1,total))),updated=time.time())
            progress(done,total,message)
        try:
            options=dict(inspector.options,force=False,model=inspector.starter,qualityModel=None)
            result=inspector.pipeline.run(ids,None,options,Stop(),lambda d,t,m:update(.75*d/max(1,t),1,m))
            inspector.ai.attach(result,cancel=Stop(),progress=lambda d,t:update(.75+.25*d/max(1,t),1,f'AI индекс · {d}/{t}'))
            from .ai_host import merge_series
            merge_series(result,options)
            wanted=set(ids)
            scores={r['id']:(float(r['aiQuality']) if r.get('aiQuality') is not None else None) for r in result['rows'] if r['id'] in wanted}
            with inspector.training_lock:job.update(state='completed',fraction=1.,result=dict(scores=scores),message='AI индексът е готов.',updated=time.time())
            return dict(scoredFrames=sum(v is not None for v in scores.values()))
        except Exception as error:
            with inspector.training_lock:job.update(state='cancelled' if Stop().is_set() else 'failed',message=str(error) or 'AI оценката е прекъсната.',updated=time.time())
            raise
        finally:
            inspector.busy=False;inspector.publish()
    try:
        task=inspector.ctx.task('AI качество · за автоматизацията',work,section='tools',tier='ambient')
        return dict(ticket=ticket,**task)
    except Exception:
        with inspector.training_lock:jobs.pop(ticket,None);inspector.busy=False
        inspector.publish();raise
