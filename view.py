"""The window and the settings page, as data for the program to draw. No decision is taken here."""
from __future__ import annotations
import math
from . import verdict
from .verdict import KINDS,NAME,clock,amount
from .learn import ENOUGH

COLOUR=dict(cloud='#ffb454',trail='#ff6b6b',trailing='#c792ea',blur='#70bfff',blocked='#d0a070')
WHAT=[('cloud','Облаци и мъгла'),('trail','Спътници и самолети'),('trailing','Издължени звезди · лошо водене'),('blur','Размазани звезди · фокус'),('blocked','Закрито небе · клон, сграда, капак')]
STRICT=[('sure','Само сигурните'),('normal','Нормално'),('doubt','И съмнителните'),('own','Свои граници')]
AFTER=[('show','Само показва и предлага'),('exclude','Изключва сигурните')]
TRUTH=[('clear','Чист кадър'),('cloud','Облак или мъгла'),('trail','Спътник или самолет'),('trailing','Издължени звезди'),('blur','Размазани звезди'),('blocked','Закрито небе')]
SHOWN=8

def text(i,value,tone='normal',**k):return dict(type='text',id=i,value=value,tone=tone,**k)
def button(i,label,command,tone='normal',**k):return dict(type='button',id=i,label=label,tone=tone,command=command,**k)
def group(i,label,*children):return dict(type='group',id=i,label=label,children=list(children))
def wide(i,label,*children):return group(i,label,*children,dict(type='list',id=i+'-w',label='',items=[],visible=False))   # stands in the wide part of the window
def select(i,label,value,options,command='options',**k):return dict(type='select',id=i,label=label,value=value,options=[dict(value=a,label=b) for a,b in options],command=command,**k)
def check(i,label,value,**k):return dict(type='checkbox',id=i,label=label,value=bool(value),command='options',**k)

def search(p,o,off):
    """What to look for and how strictly; the same fields in the window and on the settings page."""
    return [group(p+'what','Какво да търси',*[check(p+k,label,o['kinds'][k],disabled=off) for k,label in WHAT]),select(p+'strict','Колко строг да е',o['strict'],STRICT,disabled=off)]
def before(o,off):
    return [group('compare','С какво сравнява',select('near','Съседни кадри',o['near'],[('2','2'),('4','4 (препоръчано)'),('8','8')],disabled=off),select('night','Най-ясните от нощта',o['night'],[('0','Не'),('3','3 кадъра'),('6','6 кадъра')],disabled=off)),
            select('w-after','След огледа',o['after'],AFTER,disabled=off)]

def work(c):
    o,busy=c.options,c.busy;left=[text('source',c.source or 'Избери кадри в архива или отвори анализ в „Качество на кадрите“.'),*search('w-',o,busy),*before(o,busy)]
    if busy:left+=[text('progress',c.progress or 'Започва…','primary'),button('stop','Спри','stop','warning')]
    else:left+=[button('go','Огледай кадрите','start','primary',disabled=len(c.ids)<3)]
    if c.problem:left.append(text('problem',c.problem,'warning'))
    if c.waiting and not busy:left.append(button('new-look',f'Покажи огледа на новите {amount(len(c.waiting["frames"]))}','show-new'))
    if c.excluded and not busy:left.append(button('restore',f'Върни изключените оттук ({len(c.excluded)})','restore'))
    return left+(result(c) if c.result else [])

def result(c):
    frames=c.result['frames'];found=[verdict.choose(f,c.options,c.net.cuts) for f in frames];count={k:sum(q==k for q,_ in found) for k in KINDS};bad=sum(f['p'] is None for f in frames)
    metric=lambda i,label,v,tone:dict(type='metric',id='sum-'+i,label=label,value=v,span=1,tone=tone)
    sums=[metric('good','Добри',len(frames)-bad-sum(count.values()),'success')]+[metric(k,NAME[k],count[k],'warning' if count[k] else 'normal') for k in KINDS if c.options['kinds'][k]]
    if bad:sums.append(metric('none','Без преценка',bad,'normal'))
    out=[wide('sum','',*sums),chart(c,frames,found)];events=c.events();more=len(events)>SHOWN
    items=[dict(id=str(e['first']),label=f'{NAME[e["kind"]]} · {amount(len(e["ids"]))}'+(f' · {e["start"]}'+(f'–{e["end"]}' if e['end']!=e['start'] else '') if e['start'] else ''),description=e['text'],status=f'{100*e["p"]:.0f} % сигурен',tone='error' if e['kind']=='trail' else 'warning' if e['kind']=='cloud' else 'normal') for e in (events if c.more else sorted(sorted(events,key=lambda e:-len(e['ids']))[:SHOWN],key=lambda e:e['first']))]
    out.append(dict(type='list',id='events',label=f'Намерено · {len(events)}' if events else 'Нищо съмнително не е намерено.',items=items,command='event',actionLabel='Виж'))
    if more:out.append(wide('more-box','',button('more','Покажи само най-големите' if c.more else f'Покажи всички {len(events)}','more')))
    return out+(one(c,frames,found) if c.at is not None else [])

def chart(c,frames,found):
    nights={(f['night'],f['object'],f['telescope'],f['filter']) for f in frames};hours=len(nights)==1 and all(f['when']>1e8 for f in frames);top=sorted(f['count'] for f in frames)[int(.9*(len(frames)-1))] or 1;points={}
    def x(i,f):
        if not hours:return i+1
        h=int(clock(f,'%H'));return round(h+(24 if h<12 else 0)+int(clock(f,'%M'))/60+int(clock(f,'%S'))/3600,4)
    for i,(f,(k,_)) in enumerate(zip(frames,found)):points.setdefault('none' if f['p'] is None else k,[]).append(dict(x=x(i,f),y=round(100*f['count']/top,1),label=f'{i+1} · {f["name"]}'[:200]))
    series=[dict(name=name,color=colour,points=points[k][:5000]) for k,name,colour in[('','Добър','#5bd08a'),*((k,NAME[k],COLOUR[k]) for k in KINDS),('none','Без преценка','#808080')] if k in points]
    if c.at is not None:f=frames[c.at];series.append(dict(name='Този',color='#ffffff',points=[dict(x=x(c.at,f),y=round(100*f['count']/top,1),label=f['name'][:200])]))
    return dict(type='chart',id='night-chart',label='Нощта' if hours else 'Кадрите',chartType='scatter',xLabel='час на снимане' if hours else 'пореден номер',yLabel='звезди, % от най-добрите',series=series)

def one(c,frames,found):
    f=frames[c.at];kind,p=found[c.at];out=f['decision']=='excluded';event=next((e for e in c.events() if f['id'] in e['ids']),None);teachable=bool(f['z']) and not c.busy
    head=(f'{NAME[kind]} · {100*p:.0f} % сигурен' if kind else 'Без преценка' if f['p'] is None else 'Добър кадър')+f' · {f["name"]}'+(' · изключен' if out else '');said=c.lessons.known(f);parts=[]
    if c.film:parts.append(dict(type='image',id='film',label=head,value=c.film))
    else:parts.append(wide('head','',text('film-head',head)))
    parts.append(wide('steps','',button('back','Предишен','back',disabled=c.at==0),button('next','Следващ','next',disabled=c.at==len(frames)-1),button('open','Отвори кадъра','open')))
    parts.append(wide('why','Защо мисли така',*[text(f'why-{i}',t,tone) for i,(t,tone) in enumerate(verdict.why(f,kind,c.net))]))
    left=[i for i in event['ids'] if c.decision(i)!='excluded'] if event else []
    buttons=[button('exclude','Върни кадъра' if out else 'Изключи кадъра','exclude','normal' if out else 'primary',disabled=c.busy)]
    if kind and not out:buttons.append(button('leave','Остави го','leave',disabled=c.busy))
    if len(left)>1:buttons.append(button('exclude-event',f'Изключи цялото събитие ({len(left)})','exclude-event',disabled=c.busy))
    parts.append(wide('decide','',*buttons))
    if f['z']:
        truth=said or kind or 'clear';options=[(k,('Вярно е: ' if k==kind else '')+label) for k,label in TRUTH]
        parts.append(wide('teach','Учи се от теб',select('truth','Какво има всъщност',truth,options,command='truth',disabled=not teachable),button('remember','Запомнено · смени' if said else 'Запомни за учене','remember',disabled=not teachable)))
    return parts

def settings(c):
    o,busy=c.options,c.busy;n=c.lessons.counts();ready=c.lessons.ready();taught=c.net.document.get('taught')
    known=f'Запомнени твои оценки: {sum(n.values())}'+(' ('+', '.join(f'{label.lower()} {n[k]}' for k,label in TRUTH if n[k])+')' if n else '')+f'. Нужни са поне {ENOUGH} чисти и {ENOUGH} от един вид дефект.'
    model=f'Модел: твой, доучен от {taught["examples"]} твои оценки върху „{c.net.document.get("name","")}“' if taught else f'Модел: {c.net.document.get("name","")} · учен от истински кадри с добавени дефекти и отворен набор със следи · проверен на нощи, които не е виждал'
    own=[dict(type='number',id='own-'+k,label=NAME[k],value=o['own'][k],min=30,max=99,step=1,command='options',disabled=busy) for k in KINDS]
    page=[*search('o-',o,busy),group('own','Свои граници · най-малко сигурност, %',*own,text('own-note','Важат при „Свои граници“.')),
        group('decisions','Решения',select('o-after','След огледа',o['after'],AFTER,disabled=busy),check('undo','Пази списък с изключените, за да ги върнеш наведнъж',o['undo']),check('chart','Покажи предупрежденията и в „Качество на кадрите“',o['chart']),check('new','Оглеждай новите кадри сами след внасяне',o['new']),
            *([button('o-restore',f'Върни изключените оттук ({len(c.excluded)})','restore',disabled=busy)] if c.excluded else [])),
        group('learning','Учене',check('keep','Запомняй моите поправки за учене',o['keep']),text('known',known),button('learn','Научи се от моите поправки','learn','primary',disabled=busy or not ready),
            *([button('unlearn','Върни предишния модел','unlearn',disabled=busy)] if c.models.previous else []),button('give','Изнеси примерите','give',disabled=not n),button('take','Внеси примери','take',disabled=busy)),
        group('model','Модел',text('model-text',model),text('private','Всичко се смята на твоя компютър. Нищо не се изпраща.'))]
    if c.models.problem:page.append(text('model-problem',c.models.problem,'warning'))
    return page

def panel(c):
    """The few fields beside the chart of "Качество на кадрите"."""
    if c.busy:return [text('panel-state',c.progress or 'Започва…'),button('panel-stop','Спри','stop')]
    out=[button('panel-go','Огледай показаните кадри','look-report','primary')]
    if c.result:
        k=[verdict.choose(f,c.options,c.net.cuts)[0] for f in c.result['frames']];out.append(text('panel-state',f'Последен оглед: {amount(len(k))}, съмнителни {sum(map(bool,k))}.'));out.append(button('panel-open','Покажи огледа','open-window'))
    return out
