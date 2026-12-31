"""The window: in the rail what can be done, beside it what is chosen once, at the right the work of the chosen campaign."""
from __future__ import annotations
from datetime import date, datetime
from pathlib import Path
from . import login, report

MONTHS = ('януари', 'февруари', 'март', 'април', 'май', 'юни', 'юли', 'август', 'септември', 'октомври', 'ноември', 'декември')
AFTER = (('pack', 'Компресирай и запази'), ('keep', 'Остави ги както са'), ('delete', 'Изтрий ги, след като питаш'))
AUTOMATIC = (('check', 'Нови комплекти: на 2 часа', ''), ('download', 'Тегли ги в архива', ''), ('notify', 'Известие за работа', 'Известие, когато има работа'),
             ('openNext', 'Следващият след „Готово“', 'Отвори следващия след „Готово“'))
WHOLE = 20  # finished sets shown with their buttons; the older ones stay in a list (a window holds 200 elements)


def text(ident, value, tone='normal'):
    return dict(type='text', id=ident, value=value, tone=tone)


def button(ident, label, command, tone='normal', disabled=False, icon=None, tip=''):
    return dict(type='button', id=ident, label=label, command=command, tone=tone, disabled=disabled, help=tip, **(dict(icon=icon) if icon else {}))


def rail(ident, *buttons):
    return dict(type='group', id=ident, presentation='rail', children=[b for b in buttons if b])


def group(ident, label, *children):
    return dict(type='group', id=ident, label=label, children=[c for c in children if c])


def wide(ident):
    """The program puts a group at the right when it holds a list; an empty hidden one is enough."""
    return dict(type='list', id=ident, label='', items=[], visible=False)


def days(start, end):
    """„4–28 януари 2027“"""
    if not start or not end:
        return ''
    a, b = date.fromisoformat(start), date.fromisoformat(end)
    first = '' if (a.month, a.year) == (b.month, b.year) else f' {MONTHS[a.month - 1]}' + (f' {a.year}' if a.year != b.year else '')
    return f'{a.day}{first}–{b.day} {MONTHS[b.month - 1]} {b.year}' if not first else f'{a.day}{first} – {b.day} {MONTHS[b.month - 1]} {b.year}'


def moment(stamp):
    return f'{datetime.fromisoformat(stamp):%d.%m в %H:%M}'


def frames(row):
    """„4 кадъра · 23.11.2025, 12:07–13:06 UT“"""
    seen = sorted(f['time'] for f in row['frames'] if f['time'])
    count = report.counted(len(row['frames']), 'кадър', 'кадъра')
    if not seen:
        return count if row['frames'] else ''
    a, b = datetime.fromisoformat(seen[0]), datetime.fromisoformat(seen[-1])
    return f'{count} · {a:%d.%m.%Y}, {a:%H:%M}–{b:%H:%M} UT'


def active(c, now):
    return next((r for r in c.state.sets(now['key']) if r['state'] == 'work'), None) if now else None


def rails(c):
    """What can be done now: with the set that is being measured, to sign in, with the campaigns."""
    row, site = None if c.choosing else active(c, c.current()), 'site' in c.busy
    if row and 'open' not in c.busy:
        ready = 'Готово, следващият'
        if not c.am.alive():
            now = (button('again-' + row['id'], 'Отвори', 'open', 'primary', icon='eye', tip='Отвори в Astrometrica'), c.measured and button('done', 'Готово', 'done', icon='tick', tip=ready))
        elif row.get('half'):
            now = (button('again-' + row['id'], 'Отвори', 'open', 'primary', icon='again', tip='Опитай пак'), button('done', 'Готово', 'done', icon='tick', tip=ready))
        else:
            now = (button('done', 'Готово', 'done', 'primary', icon='tick', tip=ready if c.options['openNext'] else ''), button('nothing', 'Без обект', 'nothing', icon='out', tip='Няма движещи се обекти'))
        yield rail('rail-set', *now)
    if not c.signed():
        yield rail('rail-entry', button('login', 'Вход', 'login', 'normal' if row else 'primary', site, 'login', 'Вход в IASC'), button('register', 'Регистр.', 'register', icon='user', tip='Регистрация'))
    yield rail('rail-campaigns', button('join', 'Кампания', 'join', 'normal', site, 'goal', 'Участвай в друга кампания…'),
               len(c.roots()) < 2 and button('create', 'Архиви', 'archives', icon='togroup', tip='Създай двата архива…'))


def left(c):
    joined, now, roots = c.state.data['joined'], c.current(), c.roots()
    if c.signed():
        yield text('signed', '✓ Входът в IASC е активен', 'success')
    else:
        yield group('entry', 'Вход', text('unsigned', login.HINT if c.signing else 'Входът е изтекъл.' if c.state.data.get('expired') else 'За комплектите трябва вход.', 'warning'))
    waiting = lambda one: len(c.state.sets(one['key'], 'new', 'loading', 'ready', 'work'))
    if joined:
        yield group('mine', 'Моите кампании', dict(type='select', id='campaign', label='Кампания', value=now['key'], command='campaign', options=[
            dict(value=j['key'], label=f'{j["name"]} · {report.counted(waiting(j), "чака", "чакат")}' if j['id'] else f'{j["name"]} · предстои') for j in joined]))
    yield group('automatic', 'Автоматично', *(dict(type='checkbox', id=k, label=label, value=c.options[k], command='option', help=tip) for k, label, tip in AUTOMATIC))
    yield group('ending', 'След края на кампанията', dict(type='select', id='after', label='Кадрите', value=c.options['after'], command='option',
                                                        options=[dict(value=k, label=label) for k, label in AFTER]), text('forever', 'Отчетите се пазят винаги.'))
    names = dict(frames='IASC · Кадри', reports='IASC · Отчети')
    yield group('archives', 'Архиви', *(text('has-' + k, f'✓ {name}', 'success') if k in roots else text('no-' + k, f'{name} още го няма', 'warning') for k, name in names.items()))
    if Path(c.options['program']).is_file():
        config = [k for k in ('PS1', 'PS2') if c.config(k)]
        yield group('astrometrica', 'Astrometrica', text('config', '✓ ' + ' и '.join(f'{k}.cfg' for k in config), 'success') if config else text('config', 'Липсват PS1.cfg и PS2.cfg', 'error'),
                    text('stars', c.stars.problem, 'error') if c.stars.problem else text('stars', '✓ Звезден каталог: Gaia DR1', 'success'))
    else:
        yield group('astrometrica', 'Astrometrica', text('config', 'Не е намерена на този компютър', 'warning'), button('program', 'Посочи Astrometrica.exe…', 'program', icon='open'))


def choose(c):
    """The list of campaigns to take part in."""
    rows = [dict(id='known-' + k['key'], label=k['name'], description=' · '.join(filter(None, (days(k['start'], k['end']), 'тече сега' if k['id'] else 'предстои'))))
            for k in c.state.data['known']]
    yield group('choice', 'Участвай в кампания', text('how', 'Напиши името на екипа, както е в регистрацията в IASC, и избери кампанията.'),
                dict(type='input', id='team', label='Име на екипа', value=c.options['team'], maxLength=200),
                button('back', 'Назад', 'back', icon='back') if c.state.data['joined'] else None, wide('choice-wide'))
    yield dict(type='list', id='known', label='Активни и обявени кампании' if rows else 'Списъкът се зарежда…' if 'site' in c.busy else 'Няма обявени кампании',
               items=rows, command='joined', actionLabel='Участвай')


def head(c, now):
    rows = c.state.sets(now['key'])
    done, today = [r for r in rows if r['state'] == 'done'], date.today()
    label, value = 'До края', '—'
    if now['start'] and today < date.fromisoformat(now['start']):
        label, value = 'До началото', report.counted((date.fromisoformat(now['start']) - today).days, 'ден', 'дни')
    elif now['end']:
        left_days = (date.fromisoformat(now['end']) - today).days
        value = report.counted(left_days, 'ден', 'дни') if left_days > 0 else 'последен ден' if left_days == 0 else 'приключи'
    note = [text('problem', c.problem, 'error')] if c.problem else []
    if now['note']:
        note.append(text('note', now['note'], 'warning'))
    if c._over(now, 0) and any(not r['sent'] and not r['received'] for r in done):
        note.append(text('unsent', 'Кампанията приключи, а има неизпратени отчети.', 'warning'))
    if now['closed'] == 'pack':
        note.append(text('packed', f'Кадрите са компресирани в ZIP файлове в „IASC · Кадри“, папка „{now["folder"]}“.'))
    if c.options['after'] == 'delete' and not now['closed'] and c._over(now, 1) and (kept := c.kept(now)):
        note += [text('remove-ask', f'Кампанията приключи. Кадрите на {report.counted(len(kept), "комплект", "комплекта")} да отидат ли в Кошчето?', 'warning'),
                 button('remove', 'Изтрий кадрите', 'remove', 'error', 'close' in c.busy, 'trash'), button('keep', 'Остави ги', 'keep', icon='keep')]
    return group('head', ' · '.join(filter(None, (now['name'], days(now['start'], now['end']), f'екип {now["teamName"]}'))),
                 dict(type='metric', id='count', label='Изпълнени', value=f'{len(done)} от {len(rows)}', span=1), dict(type='metric', id='rest', label=label, value=value, span=1),
                 *note, wide('head-wide'))


def work(c, row):
    name = ' · '.join(filter(None, (f'Работиш по {row["name"]}', frames(row))))
    if 'open' in c.busy:
        return group('work', name, text('state', f'○ {c.step or "Отваря се"}…', 'warning'), wide('work-wide'))
    if not c.am.alive():
        return group('work', name, text('state', '○ Astrometrica е затворена' + (f' · {report.counted(c.measured, "измерване е запазено", "измервания са запазени")}' if c.measured else ''), 'warning'), wide('work-wide'))
    if row.get('half'):
        return group('work', name, text('state', '○ Отворен е, но не е докрай подготвен. Може и на ръка: Astrometry → Data Reduction.', 'warning'), wide('work-wide'))
    return group('work', name, text('state', f'● Отворен в Astrometrica · {report.counted(c.measured, "измерване", "измервания")} досега', 'warning'), wide('work-wide'))


def finished(c, row, title):
    """One finished set: its state, and under it the report that opens and closes."""
    ident, words, shown = row['id'], c.text(row), c.state.data['shown'] == row['id']
    if row['received']:
        line, tone = f'✓ {row["name"]} · ' + (f'изпратен на {moment(row["sent"])} · ' if row['sent'] else '') + 'IASC го е получил', 'success'
    elif row['sent']:
        line, tone = f'✓ {row["name"]} · изпратен на {moment(row["sent"])}', 'success'
    else:
        line, few = report.summary(words) if words else ('файлът с отчета го няма в архива', True)
        line, tone = f'{row["name"]} · {line} · не е изпратен', 'error' if few else 'warning'
    parts = [text('line-' + ident, line, tone)]
    if words:
        parts.append(button('report-' + ident, 'Отчет', 'report', icon='down' if shown else 'right'))
        if shown:
            parts += [dict(type='console', id='text-' + ident, label='', value=words), group('actions-' + ident, '',
                      None if row['sent'] or row['received'] else button('sent-' + ident, 'Отбележи като изпратен', 'sent', 'primary', icon='tick'),
                      button('copy-' + ident, 'Копирай текста', 'copy', icon='copy'), button('page-' + ident, 'Отвори страницата на екипа', 'page', icon='reveal'))]
    return group('set-' + ident, title, *parts, wide('wide-' + ident))


def right(c, now):
    yield head(c, now)
    rows = c.state.sets(now['key'])
    row = active(c, now)
    if row:
        yield work(c, row)
    elif 'open' in c.busy:
        yield group('work', f'Отваря се {c.opening}', text('state', f'○ {c.step or "Подготовка"}…', 'warning'), wide('work-wide'))
    waiting = [r for r in rows if r['state'] in ('ready', 'new', 'loading')]
    describe = lambda r: ' · '.join(filter(None, (frames(r), r['error'], dict(loading='тегли се…', new='още не е изтеглен').get(r['state'], ''), f'намерен на {moment(r["found"])}')))
    if not rows:
        yield group('none', '', text('empty', 'Още няма комплекти.' if now['id'] else 'Кампанията още не е започнала. Комплектите ще се появят тук сами.'), wide('none-wide'))
    if waiting:
        yield dict(type='list', id='waiting', label='Чакат', command='open', actionLabel='Отвори в Astrometrica',
                   items=[dict(id=r['id'], label=r['name'], description=describe(r), disabled=r['state'] == 'loading' or 'open' in c.busy) for r in waiting])
    done = sorted((r for r in rows if r['state'] == 'done'), key=lambda r: (bool(r['sent'] or r['received']), r['done'] and -datetime.fromisoformat(r['done']).timestamp() or 0))
    title = 'Изпълнени'
    for row in done[:WHOLE]:
        yield finished(c, row, title)
        title = ''
    if done[WHOLE:]:
        yield dict(type='list', id='older', label='По-стари', items=[dict(id=r['id'], label=r['name'], status='получен' if r['received'] else 'изпратен' if r['sent'] else 'не е изпратен') for r in done[WHOLE:]])


def build(c):
    now = c.current()
    return [*rails(c), *left(c), *(choose(c) if c.choosing or now is None else right(c, now))]
