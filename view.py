"""The screens as declarative SDK elements: in the rail what can be done, beside it the settings, on the right the nights, the stack and its judging.

Pure functions from the controller's model to elements; no I/O, so they are unit tested. The host shows groups
that hold a table, list, chart, console or picture on the right and everything else on the left."""
from __future__ import annotations
import os
from .engine import MAX_PARALLEL,MIN_CHUNK,MAX_CHUNK,MAX_GROUPS,METHODS,NORMALIZE,FRAMING,TRANSFORMS,SPLITS,PAIRS,RANGES,as_frames,as_stacks,rejection,stacks_key
from .parts import split

NAME_FIELDS=('object','night','telescope','frames','exposure','filter','attempt')
LOOKS=[('whole','Целият'),('centre','Центърът 1:1'),('map','Махнати пиксели')]
CHARTS=[('fwhm','Рязкост · FWHM, px'),('roundness','Кръглост'),('stars','Брой звезди'),('background','Фон на небето'),('rotation','Завъртане на полето, °')]
PAIR_LABELS=dict(p=('Долен дял','Горен дял'),g=('Най-много махнати, дял','Значимост'))
IN_STACK,LEFT_OUT='#70bfff','#f0b35a'
SHORT=dict(METHODS,auto='според броя',g='GESDT',p='процентно',none='без отхвърляне',w='winsorized',l='linear fit',s='sigma',m='медианна sigma')

def field(kind,ident,label='',**extra):return dict(type=kind,id=ident,label=label,**extra)
def button(ident,label,command,disabled=False,tone='normal',**extra):return field('button',ident,label,command=command,disabled=disabled,tone=tone,**extra)
def text(ident,value,tone='normal'):return field('text',ident,'',value=value,tone=tone)
def group(ident,label,items,**extra):return field('group',ident,label,children=[i for i in items if i],**extra)
def act(ident,icon,word,name,command,tone='normal',disabled=False):return button(ident,word,command,disabled,tone,icon=icon,help=name)
def rail(ident,*buttons):return group(ident,'',buttons,presentation='rail')
def choices(pairs):return [dict(value=k,label=v) for k,v in pairs]
def day_name(g):return g['object']+' · '+g['night']
def number(value,digits=2):return '–' if value is None else f'{value:.{digits}f}'.replace('.',',')
def gigabytes(value):return number(value/1e9,1 if value<1e10 else 0)+' GB'
def duration(seconds):
    if seconds is None:return '–'
    minutes=round(seconds/60);return f'{seconds:.0f} с' if seconds<90 else f'{minutes} мин' if minutes<90 else f'{minutes//60} ч {minutes%60} мин'
def plural(count,one,many):return f'{count} {one if count==1 else many}'

# ---------- the left column ----------
def control(o,kind,ident,label,**extra):
    if kind=='number' and ident in RANGES:extra=dict(dict(zip(('min','max'),RANGES[ident])),**extra)
    return field(kind,ident,label,value=o[ident],command='configure',**extra)

def rejection_fields(o,count,stacks=False):
    """The method and the two numbers that belong to it."""
    name=stacks_key if stacks else str;kind=o[name('reject')]
    result=[control(o,'select',name('reject'),'Отхвърляне',options=choices(METHODS),
                    help='Махане на спътници и шум. Отхвърля пиксели, които се отличават от останалите кадри. „Според броя“: до 6 кадъра процентно, до 50 winsorized sigma, над 50 GESDT.')]
    if kind=='auto':
        real=rejection(as_stacks(o) if stacks else o,count)[0]
        if count:result.append(text(name('reject')+'-note',f"За {count} {'стака' if stacks else 'кадъра'}: "+SHORT['none' if real=='n' else real]))
    elif kind!='none':
        keys=PAIRS.get(kind,('sigmaLow','sigmaHigh'));labels=PAIR_LABELS.get(kind,('Долна граница, σ','Горна граница, σ'))
        result+=[control(o,'number',name(k),label,step=.1 if k.startswith('sigma') else .01) for k,label in zip(keys,labels)]
    return result

def group_size(m):
    """(frames in the biggest group, groups) of the largest night shown."""
    rows=[m['day']] if m['day'] else [g for g in m['state']['groups'] if g['kind']=='frame']
    sizes=[split(g['ids'],as_frames(m['options'])) for g in rows if g['kind']=='frame']
    biggest=max(sizes,key=len,default=[]);return max((len(x) for x in biggest),default=0),len(biggest)

def frames_group(m):
    rows=[m['day']] if m['day'] else m['state']['groups'];items=[]
    if rows and not m['day']:
        count=sum(len(g['ids']) for g in rows);first=rows[0];same=lambda k:first.get(k) if len({str(g.get(k)) for g in rows})==1 else None
        what=[plural(count,'кадър','кадъра') if first['kind']=='frame' else plural(count,'стак','стака'),same('object'),first['night'] if len(rows)==1 else plural(len(rows),'група','вечери'),
              f"{first['exposure']:g} с" if same('exposure') else None,same('filter')]
        items.append(text('files',' · '.join(str(w) for w in what if w)))
        excluded=m['state'].get('excluded');alone=m['state'].get('alone')
        if alone:items.append(text('alone','Без '+plural(alone,'вечер','вечери')+' само с един файл.','warning'))
        if m['state'].get('source')=='quality':items+=[text('from-quality-note','От „Качество на кадрите“.'+(f' Изключени там: {excluded}.' if excluded else ''),'success'),button('take-all','Вземи всички от архива','take-all',icon='bring')]
        elif first['kind']=='frame':items.append(text('quality-hint',(f'Изключени при подбора: {excluded}. ' if excluded else '')+'Може първо да ги оцениш в „Качество на кадрите“ и да пратиш одобрените оттам.'))
    elif not rows:items.append(text('files','Избери кадри или стакове в архива.','warning'))
    if m['ai'] and any(g['kind']=='frame' for g in rows):
        items.append(control(m['options'],'checkbox','aiFilter','Махни най-лошите според AI'))
        if m['options']['aiFilter']:items.append(control(m['options'],'number','aiPercent','Колко да махне, %',step=1))
    return group('g-files','Кадри',items) if items else None

def settings_groups(m,everything=False):
    """The settings; the rare ones only when asked for. ``everything``: for the program's settings window."""
    o=m['options'];rows=[m['day']] if m['day'] else m['state']['groups'];kinds={g['kind'] for g in rows} or {'frame'}
    frames='frame' in kinds or everything;count,groups=group_size(m);several=o['split']!='none' and frames;stacks=several or 'stack' in kinds or o['combine'] or everything
    result=[]
    if frames:
        result.append(group('g-stack','Стакване на кадрите',[*rejection_fields(o,count),
            control(o,'select','framing','Поле',options=choices(FRAMING),help='Поле на стака')]))
        result.append(group('g-split','Групи за няколко Siril',[
            control(o,'select','split','Групи',options=choices(SPLITS),help='Делене на вечерта'),
            control(o,'number','groups','Брой групи',min=2,max=MAX_GROUPS,step=1) if o['split']=='count' else control(o,'number','chunkSize','Кадри в група',min=MIN_CHUNK,max=MAX_CHUNK,step=10) if o['split']=='size' else None,
            control(o,'number','parallel','Siril наведнъж',min=1,max=MAX_PARALLEL,step=1) if not m['day'] or everything or several else None,
            text('split-note',f'{groups} групи до {count} кадъра. После стаковете им се събират в един.') if several and groups>1 else None]))
    if stacks:
        result.append(group('g-stacks','Стакване на стаковете',[
            text('stacks-note','Отделни настройки за събирането на готови стакове. Спътниците вече са махнати в групите, затова тук обикновено не се отхвърля нищо.'),
            *rejection_fields(o,groups if several else 0,True),control(o,'select','sNormalize','Нормализация',options=choices(NORMALIZE)),
            control(o,'checkbox','overlap','Изравни фона по общото поле',help='Нормализация само по припокриващата се част. По-бавно; за мозайки и много завъртени групи.') if o['framing']=='max' else None,
            control(o,'number','feather','Преливане на ръбовете, px',min=0,max=2000,step=10)]))
    result.append(return_group(m))
    if not everything:result[0]['children'][:0]=profile_fields(m)
    if everything or m['more']:
        if frames:
            result.append(group('g-prepare','Подготовка на кадрите',[control(o,'select','normalize','Нормализация на кадрите',options=choices(NORMALIZE)),
                control(o,'checkbox','debayer','Debayer при CFA кадри'),control(o,'checkbox','registration','Подравняване'),
                control(o,'select','transform','Вид подравняване',options=choices(TRANSFORMS)) if o['registration'] else None,
                control(o,'checkbox','background','Махни градиент от всеки кадър'),control(o,'checkbox','rejmap','Карта на махнатите пиксели'),
                control(o,'checkbox','drizzle','Drizzle'),control(o,'number','scale','Мащаб',step=.1),control(o,'number','pixfrac','Дял на пиксела',step=.05) if o['drizzle'] else None]))
            calibration=[]
            for key,label in (('dark','Master Dark'),('flat','Master Flat'),('bias','Master Bias')):calibration+=[control(o,'input',key,label,maxLength=1024),button('choose-'+key,'Избери…','choose-'+key,icon='open')]
            result.append(group('g-calibration','Калибрация (по желание)',calibration))
        cpu='/'.join(str(v) for v in sorted({a['cpu'] for a in m['limits']}))
        result.append(group('g-machine','Компютър',[control(o,'number','cpu','CPU нишки общо',min=1,max=os.cpu_count() or 1,step=1),control(o,'number','memory','Дял от свободната RAM',step=.05),
            text('budget',f"Всеки Siril получава {cpu} нишки и {number(m['limits'][0]['memory']*100,0)} % от свободната RAM.") if len(m['limits'])>1 else None,
            control(o,'checkbox','keep','Пази подравнените до приемане',help='Следващ опит с друго отхвърляне или нормализация повтаря само стакването. Заема място, докато не приемеш стака; при малко място се изключва само.'),
            control(o,'checkbox','combine','Предложи общ стак от вечерите'),control(o,'input','executable','siril-cli.exe',maxLength=1024),button('choose-executable','Избери…','choose-executable',icon='open')]))
    return result

def profile_fields(m):
    """The first rows of the first section; the rail opens the name of a new profile."""
    names=[('','Свои настройки')] if not m['profile'] else []
    return [field('select','profile','Профил',value=m['profile'],command='profile',options=choices(names+[(n,n) for n in m['profiles']])),
        *([field('input','profileName','',value='',placeholder='Име на профила',maxLength=60),button('profile-save','Запази','profile-save',tone='primary'),button('naming-off','Откажи','naming')] if m['naming'] else
          [button('profile-delete','Изтрий профила','profile-delete',icon='trash')] if m['profile'] in m['own'] else [])]

def return_group(m):
    archives=m['check'].get('archives') or [];o=m['options'];items=[]
    if archives:
        known={a['id'] for a in archives}
        items.append(field('select','archive','Архив',command='configure',value=o['archive'] if o['archive'] in known else '',options=choices([('','Първият: '+archives[0]['name'])]+[(a['id'],a['name']) for a in archives])))
    else:items+=[text('no-archive','Няма архив за стакове.','warning'),button('create-archive','Създай „Стакове“…','create-archive',tone='primary')]
    items.append(control(o,'input','pattern','Име на файла',maxLength=200,help='Полета: '+', '.join('{'+f+'}' for f in NAME_FIELDS)))
    if m['name']:items.append(text('name-sample',m['name']+'.fit'))
    return group('g-return','Връщане на стака',items)

def check_group(m):
    c=m['check'];items=[]
    if c.get('problem'):items.append(text('check-problem',c['problem'],'error'))
    if 'need' in c:
        kept=c['keep'];need=c['kept'] if kept else c['need']
        items.append(text('check-space',('✓' if c['fits'] else '✕')+f" Място: до {gigabytes(need)}, свободни {gigabytes(c['free'])}",'success' if c['fits'] else 'error'))
        if not c['fits']:items.append(text('check-split','Раздели вечерта на групи: всяка се копира и чисти поотделно.','error'))
        elif m['options']['keep'] and not kept:items.append(text('check-keep','Мястото не стига и за подравнените кадри. Всеки нов опит ще е отначало.','warning'))
        if c.get('seconds'):items.append(text('check-time','≈ '+duration(c['seconds'])+' според предишните ти стакове'))
    if c.get('archive'):items.append(text('check-archive','✓ Стакът отива в „'+c['archive']['name']+'“','success'))
    elif 'need' in c:items.append(text('check-archive','! Няма къде да се върне стакът. Създай архив преди приемането.','warning'))
    if c.get('lost'):items.append(text('check-lost','Избраният преди архив вече го няма.','warning'))
    return group('g-check','Преди старта',items) if items else None

def rails(m):
    """What can be done now, by its kind: to go on, to judge, to try again, to look at, to give up."""
    groups=m['state']['groups'];row,day,busy=m['row'],m['day'],m['busy'];work=m['state']['phase']=='work';state=day['state'] if day else None
    review=[g for g in groups if g['state']=='review'];resume=act('start','play','Продължи','Продължи работата','start','primary');go,judge,again,place=[],[],[],[]
    if not work:go=[act('start','play','Старт','Стартирай','start','primary',busy or not groups or not m['check'].get('fits',True))]
    elif not busy and day:
        if state=='error':go=[act('retry','again','Повтори','Повтори неуспешното','retry','primary')]
        elif state!='review':go=[resume]
        else:again=[act('attempt','again','Нов опит','Нов опит. Повтаря само това, което промяната засяга. Старият опит остава.','attempt'),
                act('compare','compare','Сравни','Сравни методите на отхвърляне. Прави по един опит с всеки друг подходящ метод върху същите подравнени кадри.','compare') if m['quick'] and comparable(m['options'],day) else None,
                act('attempt-all','grid','За всички',f'Нов опит за всички {len(review)} вечери','attempt-all') if len(review)>1 else None]
    elif not busy:
        if any(g['state'] in ('pending','paused','error') for g in groups):go.append(resume)
        if m['options']['combine'] and all(g['state'] in ('approved','skipped') for g in groups) and sum(not g.get('combined') for g in groups)>1:go.append(act('merge','link','Обедини','Обедини приетите вечери','merge','primary'))
        if accepted(row):place=[act('open-accepted','reveal','В архива','Покажи в архива','open-accepted'),act('graph','tree','Кадрите','От кои кадри е направен','graph')]
    if work and m['old'] is None and m['result'] and row['state']!='approved':
        judge=[act('accept','tick','Приеми',f"Приеми опит {m['result']['number']}",'accept','normal' if go else 'primary',busy),act('preview','eye','Отвори','Отвори в работното поле','preview')]
    kept=[act('naming','save','Профил','Запази настройките като профил','naming') if not work or day and not busy else None,
        act('history','history','Стари','Скрий старите стакове' if m['old'] is not None else f"Направени стакове ({len(m['history'])})",'history') if m['history'] else None]
    end=[act('abandon','out','Потвърди' if m['confirm'] else 'Откажи','Потвърди: откажи цялата работа' if m['confirm'] else 'Откажи работата','abandon','error')] if work and (busy or day or any(g['state']!='approved' for g in groups)) else []
    return [rail('rail-'+name,*(b for b in buttons if b)) for name,buttons in (('go',go),('judge',judge),('again',again),('place',place),('kept',kept),('end',end)) if any(buttons)]

def accepted(row):return row and row['state']=='approved' and row.get('place')

def more_button(m):return button('more','По-малко настройки' if m['more'] else 'Още настройки','more',icon='down' if m['more'] else 'right')

def left(m):
    groups=m['state']['groups'];selected=m['row']
    if m['state']['phase']!='work':return [i for i in (frames_group(m),check_group(m) if groups else None,*settings_groups(m),more_button(m)) if i]
    approved=sum(g['state']=='approved' for g in groups);review=sum(g['state']=='review' for g in groups)
    items=[text('summary',(plural(len(groups),'вечер','вечери')+f' · прибрани {approved} · за оценка {review}') if len(groups)>1 else day_name(groups[0])+' · '+day_status(groups[0]) if groups else '')]
    if m['confirm']:items.append(text('abandon-note','Натисни отново, за да спреш и изчистиш неприетите вечери. Прибраните стакове остават.','error'))
    if m['busy']:items.append(text('busy-note','Siril работи. Настройките ще се върнат, когато приключи.'))
    elif m['day']:items+=settings_groups(m)+[more_button(m),check_group(m)]
    else:
        if accepted(selected):items.append(text('place','В „'+selected['place'].get('archiveName','')+'“: '+selected['place']['relativePath'],'success'))
        if approved==len(groups):items.append(text('next','Избери други кадри в архива за нов стак.'))
    return [i for i in items if i]

# ---------- the right part ----------
def day_status(g):
    state=g.get('state');parts=[p for p in g.get('parts') or [] if not p.get('off')];count=len(parts)
    if state=='approved':
        final=g.get('final') or {};value=f"Прибран · {final.get('used',0)}/{len(g['ids'])} кадъра"
        if final.get('groups',1)>1:value+=f" · {final['groups']} групи"
        if g.get('aiRemovedIds'):value+=f" · AI махна {len(g['aiRemovedIds'])}"
        return value
    if state=='running':
        done=sum(p.get('state')=='done' for p in parts)
        return f"Стакова се · групи {done}/{count} · {g.get('progress',0)} %" if count>1 else f"Стакова се · {g.get('progress',0)} %"
    if state=='merging':return f"Събира групите · {g.get('progress',0)} %"
    if state=='review':return 'Готов за оценка'
    if state=='error':return 'Грешка: '+str(g.get('problem',''))[:300]
    if state=='paused':return 'Спрян'+(' · '+str(g.get('problem'))[:120] if g.get('problem') else '')
    if state=='skipped':return 'Пропуснат'
    return 'Чака'

TONES=dict(approved='success',review='warning',error='error',running='primary',merging='primary')
def day_item(g):
    description=plural(len(g['ids']),'кадър','кадъра') if g.get('kind','frame')=='frame' else plural(len(g['ids']),'стак','стака')
    if len(g.get('results') or [])>1:description+=f" · {len(g['results'])} опита"
    if g.get('problem') and g.get('state') in ('review','approved','running','merging'):description+=' · '+str(g['problem'])[:160]
    return dict(id=g['id'],label=day_name(g),description=description,status=day_status(g),tone=TONES.get(g.get('state'),'normal'))

SLOT_TONE=dict(green='success',yellow='warning',red='normal')
SLOT_WORD=dict(green='работи',yellow='проблем',red='свободен')
def slot_item(s):
    detail=s.get('task') or 'Няма задача'
    if s.get('pid'):detail+=f" · PID {s['pid']} · {s['cpu']} нишки · RAM {number((s.get('memory') or 0)*100,0)} %"
    return dict(id=str(s['number']),label='Siril '+str(s['number']),description=detail,status='● '+('подготвя' if s.get('task') and s['status']=='red' else SLOT_WORD[s['status']]),tone=SLOT_TONE[s['status']])

def sirils(m):
    slots=m['state']['slots']
    if not slots or not (m['busy'] or m['console']):return None
    current=next((s for s in slots if s['number']==m['state'].get('selectedSlot')),slots[0])
    return group('sirils','Siril',[field('list','slots','',items=[slot_item(s) for s in slots],command='slot',actionLabel='Дневник'),
        field('console','console','Siril '+str(current['number']),value='\n'.join(current.get('log',[]))[-20000:]) if m['console'] or len(slots)==1 else None,
        button('visual','Отвори визуално Siril '+str(current['number']),'visual',icon='eye'),button('console-hide','Скрий дневника','console',icon='close') if m['console'] and not m['busy'] else None])

def sharpness(metrics):
    value=metrics.get('fwhm')
    if value is None:return '–'
    return number(value)+' px'+(f" · {number(value*metrics['pixelScale'],1)}″" if metrics.get('pixelScale') else '')

def settings_words(settings,count,groups,stacks=False):
    """An attempt in a few words: what tells it from the others."""
    s=settings;name=stacks_key if stacks else str;kind=s[name('reject')]
    if kind=='auto':kind=rejection(as_stacks(s) if stacks else s,-(-count//groups))[0].replace('n','none')
    words=[SHORT[kind]]
    if kind!='none':
        keys=PAIRS.get(kind,('sigmaLow','sigmaHigh'));words[0]+=' '+'/'.join(f'{s[name(k)]:g}'.replace('.',',') for k in keys)
    seams=([dict(NORMALIZE)[s['sNormalize']].lower()] if groups>1 and s['sNormalize']!='addscale' else [])+(['изравнен фон'] if s['overlap'] else [])+([f"преливане {s['feather']} px"] if s['feather'] else [])
    if groups>1:
        seams=([SHORT[s['sReject']]] if s['sReject']!='none' else [])+seams;words.append(f'{groups} групи'+(' ('+', '.join(seams)+')' if seams else ''))
    elif stacks:words+=seams
    if s['framing']!='max':words.append(dict(FRAMING)[s['framing']].lower())
    if s[name('normalize')]!='addscale':words.append(dict(NORMALIZE)[s[name('normalize')]])
    if s['background'] and not stacks:words.append('без градиент')
    if s['drizzle']:words.append(f"drizzle ×{s['scale']:g}")
    return ' · '.join(words)

def result_group(m):
    """The picture of the attempt shown beside its measurements, and what can be done with it."""
    row,r=m['row'],m['result'];metrics=r['metrics'];used=len(r['usedIds']);every=used+len(r['rejectedIds']);frames=row['kind']=='frame';total=sum(row.get('inside',{}).get(i,1) for i in r['usedIds'])*row['exposure'] if row.get('exposure') else None
    metric=lambda ident,label,value,help='':field('metric',ident,label,value=value,span=1,help=help)
    side=metrics.get('side');where=f'Измерено в средните {side} × {side} px, които всички кадри покриват. ' if side else ''
    values=[metric('m-fwhm','Рязкост (FWHM)',sharpness(metrics),where+'По-малко е по-рязко.'),
            metric('m-round','Кръглост',number(metrics.get('roundness')),where+'1 = кръгли звезди.'),
            metric('m-snr','Сигнал / шум',number(metrics.get('snr'),0),where+'Яркост на звездите спрямо шума на фона. Опитите се сравняват по едни и същи звезди.'),
            metric('m-frames','Кадри в стака' if frames else 'Стакове',f'{used} от {every}'),
            metric('m-exposure','Експозиция',duration(total) if total<90 or total>5400 else number(total/60,1)+' мин') if total else metric('m-groups','Групи',r['groups']),
            metric('m-rejected','Махнати пиксели',number(r.get('rejected'))+' %' if r.get('rejected') is not None else '–','Дял от всички пиксели на кадрите (зеления канал), отхвърлени като спътници, космически лъчи и шум.')]
    picture=field('image','picture','',value=m['picture'],span=1) if m['picture'] else text('picture-note',('При групи няма обща карта: всяка група има своя.' if r['groups']>1 else 'Няма карта: при този опит нищо не е отхвърляно.') if m['state']['look']=='map' and not r.get('map') else 'Снимката се зарежда…')|dict(span=1)
    problem=metrics.get('problem')
    return group('g-result',day_name(row)+f" · опит {r['number']}",[picture,group('metrics','',values,span=1),
        text('metrics-problem','Стакът не може да се измери: '+problem,'warning') if problem else None,
        text('ai-note',row['problem'],'warning') if row.get('problem') else None,
        text('target','Отива в „'+m['check']['archive']['name']+'“ като '+m['name']+'.fit') if m['check'].get('archive') and m['name'] else None,
        # A list, table, chart, console or picture sends the group to the right; while the picture loads this keeps it there.
        None if m['picture'] else field('table','keep-right','',columns=[dict(key='a',label=' ')],rows=[],visible=False)])

def attempts_group(m):
    row=m['row'];results=row['results'];shown=m['result'];stacks=row['kind']!='frame';first=results[0]['metrics'].get('snr');rows=[]
    for r in results:
        metrics=r['metrics'];snr=metrics.get('snr');gain=f' ({round((snr/first-1)*100):+d} %)'.replace('-','−').replace('+0','0') if snr and first and r is not results[0] and r['settings']['scale']==results[0]['settings']['scale'] else ''
        rows.append(dict(number=r['number'],mark=('● ' if r['number']==shown['number'] else '')+str(r['number']),what=settings_words(r['settings'],len(r['usedIds'])+len(r['rejectedIds']),r['groups'],stacks),frames=f"{len(r['usedIds'])}/{len(r['usedIds'])+len(r['rejectedIds'])}",
                         fwhm=number(metrics.get('fwhm')),snr=number(snr,0)+gain,rejected='–' if r.get('rejected') is None else number(r['rejected'])+' %',time=duration(r['seconds'])))
    columns=[('mark','Опит'),('what','Настройки'),('frames','Кадри'),('fwhm','FWHM px'),('snr','Сигнал / шум'),('rejected','Махнато'),('time','Време')]
    return group('g-attempts','Опити · натисни ред, за да го видиш на същото място',[
        field('select','look','',value=m['state']['look'],command='look',presentation='segments',options=choices(LOOKS)),
        field('table','attempts','',columns=[dict(key=k,label=v) for k,v in columns],rows=rows,command='show')])

def groups_group(m):
    parts=m['row'].get('parts') or []
    if len(parts)<2:return None
    items=[]
    for n,p in enumerate(parts,1):
        info=p.get('info') or {};metrics=info.get('metrics') or {};working=dict(pending='чака',running='стакова се',error='грешка').get(p['state'])
        about=[f"{len(p.get('used',p['ids']))} от {len(p['ids'])} кадъра"]+([f"FWHM {number(metrics.get('fwhm'))} px",f"сигнал/шум {number(metrics.get('snr'),0)}",duration(info.get('seconds'))] if info else [])
        items.append(dict(id=p['name'],label=f'Група {n}',description=' · '.join(about),status='извън стака' if p.get('off') else working or 'в стака',tone='warning' if p.get('off') else 'error' if p['state']=='error' else 'normal' if working else 'success',disabled=m['busy']))
    return group('g-groups','',[field('list','group-list','Групи · всяка е отделен стак',items=items,command='group',actionLabel='Извади / върни')])

def frames_chart(table,metric):
    """One measurement of every frame in the order they were taken; the ones left out in another colour."""
    series={True:[],False:[]};label=dict(CHARTS)[metric]
    for n,f in enumerate(table,1):
        if f.get(metric) is None:continue
        series[bool(f['used'])].append(dict(x=n,y=round(f[metric],4),label=f"{n}. {f['name']}\n{f['time'][11:19]} · {label.split(' · ')[0].split(',')[0]}: {number(f[metric])}"+('' if f['used'] else '\nне е в стака')))
    if not series[True] and not series[False]:return None
    thin=max(1,-(-max(len(v) for v in series.values())//2000))
    return field('chart','frames-chart','',chartType='scatter',xLabel='кадър по ред на снимане',
                 series=[dict(name=name,color=colour,points=series[used][::thin]) for used,name,colour in ((True,'в стака',IN_STACK),(False,'извън стака',LEFT_OUT)) if series[used]])

def chart_group(m):
    chart=frames_chart(m['table'],m['state']['metric'])
    if not chart:return None
    return group('g-chart','Кадрите според Siril',[field('select','metric','',value=m['state']['metric'],command='metric',options=choices(CHARTS)),chart])

def history_groups(m):
    rows=[dict(id=r['id'],accepted=('● ' if r['id']==m['old'] else '')+r['night'],object=r['object'],frames=f"{r['frames']}/{r['all']}",fwhm=number(r['metrics'].get('fwhm')),snr=number(r['metrics'].get('snr'),0),file=r['relativePath'].rpartition('/')[2]) for r in m['history'][:500]]
    result=[group('g-history','Направени стакове',[field('table','history-table','',command='history-select',rows=rows,columns=[dict(key=k,label=v) for k,v in (('accepted','Вечер'),('object','Обект'),('frames','Кадри'),('fwhm','FWHM px'),('snr','Сигнал / шум'),('file','Файл'))])])]
    return result+detail_groups(m)

def detail_groups(m):
    d=m['detail'];result=[]
    if d:
        words=[settings_words({**m['options'],**d['settings']},d['all'],d['groups']),f"Siril {d['siril']}" if d.get('siril') else '',duration(d['seconds'])]
        values=[('Рязкост (FWHM)',sharpness(d['metrics'])),('Кръглост',number(d['metrics'].get('roundness'))),('Сигнал / шум',number(d['metrics'].get('snr'),0)),('Кадри в стака',f"{d['frames']} от {d['all']}")]
        result.append(group('g-old',d['object']+' · '+d['night'],[text('old-words',' · '.join(w for w in words if w)),group('old-metrics','',[field('metric',f'old-{n}',label,value=value,span=1) for n,(label,value) in enumerate(values)]),button('history-use','Ползвай тези настройки','history-use',tone='primary',icon='tick'),button('history-open','Покажи в архива','history-open',icon='reveal'),
            frames_chart(d['table'],m['state']['metric']),field('console','old-commands','Команди към Siril',value=d['commands'][:20000])]))
    return result

def right(m):
    state=m['state'];groups=state['groups'];row=m['row']
    if m['old'] is not None:return history_groups(m)
    if state['phase']!='work':return []
    result=[]
    if len(groups)>1 or not m['result']:result.append(group('g-days','',[field('list','days','Вечери' if len(groups)>1 else '',items=[day_item(g) for g in groups],command='select',actionLabel='Покажи')]))
    if m['result'] and row['state']!='approved':result+=[result_group(m),attempts_group(m)]
    if row and row['state']!='approved':result.append(groups_group(m))
    elif row and not m['busy']:result+=detail_groups(m)
    result.append(sirils(m))
    if m['result'] and row['state']!='approved':result.append(chart_group(m))
    if state.get('graph'):result.append(group('g-graph','',[field('table','sources','Изходни стакове и кадри · натисни за папката',command='navigate',columns=[dict(key='name',label='Източник'),dict(key='archive',label='Архив'),dict(key='location',label='Местоположение')],rows=state['graph'][:500])]))
    return [r for r in result if r]

def screen(m):return rails(m)+left(m)+right(m)

def comparable(o,row):
    """The rejection methods worth trying for this many images that no attempt has used yet."""
    frames=row['kind']=='frame';key='reject' if frames else 'sReject';o=as_frames(o) if frames else as_stacks(o)
    count=max((len(p['ids']) for p in row.get('parts') or []),default=len(row['ids']))
    suitable=('p','w','none') if count<=6 else ('w','l','none') if count<=50 else ('g','w','l','none');letter=lambda kind:rejection(dict(o,reject=kind),count)[0]
    tried={letter(r['settings'][key]) for r in row.get('results') or []};return [k for k in suitable if letter(k) not in tried]

def options(m):
    """The general settings in the program's own settings window."""
    general=dict(m,day=None,row=None,name='',profile=m['profile'],naming=False);general['state']=dict(m['state'],groups=[])
    return [g for g in settings_groups(general,everything=True) if g['id']!='g-profile']

QUALITY=[button('from-quality','Стакни одобрените в Siril','from-quality',tone='primary',help='Избраните точки, а без избор всички измерени кадри. Изключените не участват.')]
