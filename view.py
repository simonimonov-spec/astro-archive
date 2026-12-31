"""The window and the settings page, as data for the program to draw. No decision is taken here."""
from __future__ import annotations
import math
from . import verdict
from .verdict import KINDS,NAME,clock,amount
from .learn import ENOUGH

COLOUR=dict(cloud='#ffb454',trail='#ff6b6b',trailing='#c792ea',blur='#70bfff',blocked='#d0a070')
WHAT=[('cloud','Облаци и мъгла'),('trail','Спътници и самолети'),('trailing','Издължени звезди · лошо водене'),('blur','Размазани звезди · фокус'),('blocked','Закрито небе · клон, сграда, капак')]
SHORT=dict(trailing='Издължени звезди · водене',blocked='Закрито небе · клон, капак')   # in the narrow column; the whole name is in the hint
STRICT=[('sure','Само сигурните'),('normal','Нормално'),('doubt','И съмнителните'),('own','Свои граници')]
AFTER=[('show','Само показва'),('exclude','Маха сигурните')]
TRUTH=[('clear','Чист кадър'),('cloud','Облак или мъгла'),('trail','Спътник или самолет'),('trailing','Издължени звезди'),('blur','Размазани звезди'),('blocked','Закрито небе')]
NEAR=[('2','2'),('4','4 (препоръчано)'),('8','8')]
NIGHT=[('0','Не'),('3','3 кадъра'),('6','6 кадъра')]
X=[('when','Време'),('n','Номер')]
Y=[('count','Брой звезди'),('quality','Качество'),('sky','Фон'),('noise','Шум'),('round','Кръглост')]
TINT=[('kind','По находка'),('quality','По качество')]

def text(i,value,tone='normal',**k):return dict(type='text',id=i,value=value,tone=tone,**k)
def button(i,label,command,tone='normal',**k):return dict(type='button',id=i,label=label,tone=tone,command=command,**k)
def act(i,icon,word,name,command,tone='normal',**k):return button(i,word,command,tone,icon=icon,help=name,**k)
def rail(i,*children):return dict(type='group',id=i,presentation='rail',children=list(children))
def group(i,label,*children,**k):return dict(type='group',id=i,label=label,children=list(children),**k)
def wide(i,label,*children):return group(i,label,*children,dict(type='list',id=i+'-w',label='',items=[],visible=False))   # stands in the wide part of the window
def select(i,label,value,options,command='options',**k):return dict(type='select',id=i,label=label,value=value,options=[dict(value=a,label=b) for a,b in options],command=command,**k)
def check(i,label,value,**k):return dict(type='checkbox',id=i,label=label,value=bool(value),command='options',**k)

def search(p,o,off):
    """What to look for and how strictly."""
    return [group(p+'what','Какво да търси',*[check(p+k,label,o['kinds'][k],disabled=off) for k,label in WHAT]),select(p+'strict','Колко строг да е',o['strict'],STRICT,disabled=off)]

def rails(c):
    """What can be done now: to look, to see it as a film, to decide about the chosen frame."""
    out=[rail('rail-look',act('stop','close','Спри','Спри огледа','stop','error') if c.busy else act('go','eye','Огледай','Огледай кадрите','start','primary',disabled=len(c.ids)<3))]
    if c.result:out.append(rail('rail-film',dict(type='button',id='quick',label='Филм',action='quick-view',help='Бърз преглед: избраният тук кадър се показва там, и обратно.')))
    if c.result and c.at is not None:
        f=c.result['frames'][c.at];excluded=f['decision']=='excluded';event=c.event();left=[i for i in event['ids'] if c.decision(i)!='excluded'] if event else []
        chosen=[act('exclude','restore','Върни','Върни кадъра','exclude',disabled=c.busy) if excluded else act('exclude','out','Изключи','Изключи кадъра','exclude','error',disabled=c.busy)]
        if c.kinds()[c.at][0] and not excluded:chosen.append(act('leave','good','Остави','Остави го','leave','success',disabled=c.busy))
        if len(left)>1:chosen.append(act('exclude-event','out','Събитие',f'Изключи събитието ({len(left)})','exclude-event',disabled=c.busy))
        out.append(rail('rail-frame',*chosen))
    return out

def work(c):
    o,busy=c.options,c.busy;first=[text('source',c.source or 'Избери кадри в архива или отвори анализ в „Качество на кадрите“.')]
    if busy:first.append(text('progress',c.progress or 'Започва…','primary'))
    if c.problem:first.append(text('problem',c.problem,'warning'))
    if c.waiting and not busy:first.append(button('new-look',f'Покажи огледа на новите {amount(len(c.waiting["frames"]))}','show-new',icon='eye'))
    out=[*rails(c),group('source-box','Кадри',*first)]
    beside=lambda i,label,value,options,**k:select(i,label,value,options,presentation='beside',**k)
    out+=[group('what','Какво да търси',*[check('w-'+k,SHORT.get(k,label),o['kinds'][k],disabled=busy,help=label) for k,label in WHAT]),
        group('setup','Настройки',beside('w-strict','Строгост',o['strict'],STRICT,disabled=busy),beside('near','Съседни кадри',o['near'],NEAR,disabled=busy),beside('night','Ясни от нощта',o['night'],NIGHT,disabled=busy),beside('w-after','След огледа',o['after'],AFTER,disabled=busy),
            *([button('restore',f'Върни изключените оттук ({len(c.excluded)})','restore',icon='restore')] if c.excluded and not busy else []))]
    if not c.result:return out
    out.append(group('axes','Диаграма',beside('w-x','Ос X',o['x'],X),beside('w-y','Ос Y',o['y'],Y),beside('w-tint','Цвят',o['tint'],TINT,help='Оцветяване')))
    return out+[frames(c)]+([one(c)] if c.at is not None else [])

def shade(v):
    """Red at 0, yellow at 50, green at 100, as the scores in "Качество на кадрите"."""
    if v is None:return '#808080'
    v=max(0.,min(100.,v))/50;a,b,t=((239,98,98),(240,198,68),v) if v<1 else ((240,198,68),(85,219,117),v-1);return '#'+''.join(f'{round(p+(q-p)*t):02x}' for p,q in zip(a,b))
def rows(c):
    """Each frame of the look, for the table and the chart. The choice is the program's and is drawn by it."""
    out=[];y=c.options['y']
    for i,(f,(kind,p)) in enumerate(zip(c.result['frames'],c.kinds())):
        r=dict(id=f['id'],name=f['name'],group='none' if f['p'] is None else kind or 'good',n=i+1,when=f['when'] if f['when']>1e8 else None,
            found=NAME[kind] if kind else 'Без преценка' if f['p'] is None else 'Добър',sure=f'{100*p:.0f} %' if kind else '—',count=f['count'])
        if y=='round':v=verdict.value(f,'round');r[y]=v if math.isfinite(v) else None
        else:r[y]=f[y]
        if c.options['tint']=='quality':r['color']=shade(f['quality'])
        out.append(r)
    return out
def frames(c):
    o,table=c.options,c.rows();timed=o['x']=='when' and any(r['when'] for r in table)
    return dict(type='frames',id='frames',command='choose',columns=[dict(key='when',label='Час',format='time'),dict(key='found',label='Находка',tint=True),dict(key='sure',label='Сигурен',tint=True),dict(key='count',label='Звезди')],rows=table,
        groups=[dict(id='good',label='Добри',color='#5bd08a',plain=True),*(dict(id=k,label=NAME[k],color=COLOUR[k]) for k in COLOUR),dict(id='none',label='Без преценка',color='#808080',plain=True)],
        x=dict(key='when',label='Време',format='time') if timed else dict(key='n',label='Номер'),y=dict(key=o['y'],label=dict(Y)[o['y']]),**({} if c.at is None else dict(value=c.result['frames'][c.at]['id'])))

def one(c):
    """The chosen frame: what was found and why; the user can say what it is in fact."""
    f=c.result['frames'][c.at];kind,p=c.kinds()[c.at];out=f['decision']=='excluded';event=c.event();moment=clock(f,'%H:%M:%S')
    head=(f'{NAME[kind]} · {100*p:.0f} % сигурен' if kind else 'Без преценка' if f['p'] is None else 'Добър кадър')+f' · № {c.at+1}'+(f' · {moment}' if moment else '')+(' · изключен' if out else '')
    why=verdict.summary(kind,[f]) if kind else f.get('error') or 'Нищо съмнително не е намерено.';why=why[0].upper()+why[1:]
    if event and event['start']!=event['end']:why+=f' · част от събитие {event["start"]}–{event["end"]}'
    parts=[text('head',head,'normal' if f['p'] is None else 'error' if kind=='trail' else 'warning' if kind else 'success'),
        text('why',why,help='\n'.join(t for t,_ in verdict.why(f,kind,c.net)))]
    if f['z']:
        said=c.lessons.known(f);off=c.busy
        parts.append(group('teach','',select('truth','Учи го: какво е всъщност',c.truth or said or kind or 'clear',[(k,('Вярно е: ' if k==kind else '')+label) for k,label in TRUTH],command='truth',disabled=off,presentation='beside'),
            button('remember','Запомнено · смени' if said else 'Запомни','remember',disabled=off,icon='keep'),presentation='row'))
    return wide('one','',*parts)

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
        k=[kind for kind,_ in c.kinds()];out.append(text('panel-state',f'Последен оглед: {amount(len(k))}, съмнителни {sum(map(bool,k))}.'));out.append(button('panel-open','Покажи огледа','open-window'))
    return out
