"""inspector.quality.v1: the index 0-100 of each frame for other plugins, and the "AI оценка" block of the plan automation.
The same look as in the window, without a picture, without warnings and without a decision. One job at a time, by ticket."""
from __future__ import annotations
import math,threading,uuid
from .engine import Look

MOST=5000
def worst(scores,nights,percent):
    """The worst ``percent`` of each night; frames without an index stay."""
    by_night={}
    for ident,value in scores.items():
        if value is not None:by_night.setdefault(nights.get(ident,''),[]).append((value,ident))
    return [ident for rated in by_night.values() for _,ident in sorted(rated)[:math.floor(len(rated)*percent/100)]]

class Service:
    def __init__(self,controller):self.c=controller;self.jobs={};self.lock=threading.RLock()
    def job(self,p):
        job=self.jobs.get(p.get('ticket'))
        if job is None:raise ValueError('Непозната или изтекла AI задача.')
        return job
    def close(self):
        with self.lock:
            for job in self.jobs.values():job['stop'].set()
    def __call__(self,p):
        op=p.get('operation')
        if op=='available':return dict(ok=True)
        if op and op.startswith('block-'):return self.block(op,p)
        with self.lock:
            if op=='score-start':return self.start(p.get('ids'))
            job=self.job(p) if op in('score-status','score-result','score-cancel') else None
            if op=='score-status':return dict(state=job['state'],fraction=job['fraction'],message=job['message'])
            if op=='score-cancel':job['stop'].set();return dict(stopping=job['state']=='running')
            if op=='score-result':
                if job['state']!='completed':raise ValueError(job['message'] or 'AI индексът още не е готов.')
                job['state']='delivered';return dict(scores=job.pop('scores'))
        raise ValueError('Непозната операция за AI качество.')
    def start(self,ids,**extra):
        if not isinstance(ids,list) or not 1<=len(ids)<=MOST or any(not isinstance(i,str) or not 1<=len(i)<=80 for i in ids):raise ValueError(f'Подай от 1 до {MOST} кадъра.')
        ids=list(dict.fromkeys(ids));ticket=uuid.uuid4().hex;stop=threading.Event();job=dict(state='running',message='AI оценка на кадрите…',fraction=0.,stop=stop,**extra)
        def work(cancel,progress):
            def told(done,total,text):job.update(fraction=min(1.,done/max(1,total)),message=text);progress(done,total,text)
            try:
                found=Look(self.c.ctx,self.c.net).run(ids,None,self.c.stopper(cancel,stop),told);mine=set(ids)
                scores={f['id']:f['quality'] for f in found['frames'] if f['id'] in mine};job.update(state='completed',fraction=1.,scores=scores,message='AI индексът е готов.');return dict(rated=sum(v is not None for v in scores.values()))
            except InterruptedError as error:job.update(state='cancelled',message=str(error) or 'AI оценката е спряна.');raise
            except Exception as error:job.update(state='failed',message=str(error) or 'AI оценката не завърши.');raise
        self.c.begin('AI оценка за друг инструмент…')
        try:task=self.c.submit('AI оценка на кадрите',work,'ambient')
        except Exception:self.c.end();raise
        self.jobs={ticket:job};return dict(ticket=ticket,**task)
    def block(self,op,p):
        """Astro Archive starts the block, asks how far it is and takes the frames that leave the run."""
        if op=='block-start':
            percent=(p.get('settings') or {}).get('dropPercent',10)
            if type(percent) not in(int,float) or not 0<=percent<=60:raise ValueError('„Махни най-лошите“ е от 0 до 60 %.')
            if not percent:return dict(ticket='none',message='Нищо не се отхвърля (0 %).')
            nights=p.get('nights') if isinstance(p.get('nights'),dict) else {}
            with self.lock:return dict(ticket=self.start(p.get('ids'),drop=percent,nights={str(k):str(v) for k,v in nights.items()})['ticket'],message=f'AI оценка на {len(p["ids"])} кадъра…')
        if p.get('ticket')=='none':return {} if op=='block-cancel' else dict(state='done',exclude=[],message='Нищо не се отхвърля (0 %).')
        with self.lock:
            job=self.job(p)
            if op=='block-cancel':job['stop'].set();return dict(stopping=True)
            if op!='block-status':raise ValueError('Непозната операция за AI качество.')
            if job['state']=='running':return dict(state='running',message=f'AI оценка · {100*job["fraction"]:.0f} %')
            if job['state']!='completed':return dict(state='error',message='AI оценката не завърши: '+job['message'])
            out=worst(job['scores'],job['nights'],job['drop']);return dict(state='done',exclude=out,message=f'отхвърлени {len(out)}')
