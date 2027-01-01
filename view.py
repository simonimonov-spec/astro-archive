"""The panel as data for the program to draw. No decision is taken here."""
from __future__ import annotations
import time
from . import net


def text(i, value, tone='normal', **k):
    return dict(type='text', id=i, value=value, tone=tone, **k)


def button(i, label, command, tone='normal', **k):
    return dict(type='button', id=i, label=label, tone=tone, command=command, **k)


def check(i, label, value, **k):
    return dict(type='checkbox', id=i, label=label, value=bool(value), command='change', **k)


def select(i, label, value, options, **k):
    return dict(type='select', id=i, label=label, value=value, options=[dict(value=v, label=l) for v, l in options], command='change', **k)


def group(i, label, *children):
    return dict(type='group', id=i, label=label, children=list(children))


def row(i, *children):
    return dict(type='group', id=i, presentation='row', children=list(children))


def size(count):
    return f'{count / 1e9:.1f} GB' if count >= 1e9 else f'{count / 1e6:.0f} MB'


def ago(seconds):
    if seconds is None:
        return 'не е свързан'
    if seconds < 90:
        return 'сега'
    return f'преди {seconds // 60} мин' if seconds < 5400 else f'преди {round(seconds / 3600)} ч'


def panel(c):
    o, out = c.options, []
    if c.note:
        out.append(text('note', c.note, 'primary'))
    if c.problem:
        out.append(text('problem', c.problem, 'warning'))
        if 'ключ' in c.problem.lower():
            out.append(button('renew', 'Направи нов ключ', 'renew', 'warning'))
    return out + [gives(c, o), takes(c, o)]


def gives(c, o):
    """The computer whose disks hold the files."""
    networks = [(f'{k} {ip}', net.NAMES[k] + ('' if k == 'here' else f' · {ip}')) for k, ip in net.networks()]
    if o['via'] and o['via'] not in dict(networks):
        networks.append((o['via'], net.NAMES[o['via'].split(' ')[0]] + ' · изключена'))
    rows = [check('on', 'Споделяй архиви от този компютър', o['on'])]
    if not o['on']:
        return group('give', 'Този компютър дава', *rows)
    rows += [select('via', 'През коя мрежа', o['via'], networks),
             dict(type='input', id='name', label='Как се казва този компютър', value=o['name'], maxLength=60, command='change')]
    listed = c.ctx.archives('share-list')['archives']
    rows.append(group('archives', 'Кои архиви', *[check(f'archive-{n}', a['name'], a['id'] in o['archives']) for n, a in enumerate(listed)]))
    rows.append(check('writable', 'Свързаните могат да добавят файлове в тези архиви', o['writable']))
    rows.append(button('invite', 'Копирай код за свързване', 'invite', 'primary', disabled=not c.ready() or not o['archives']))
    live = {p['id']: p for p in c.status.get('peers', [])}
    items = []
    for ident, name in c.peers.items():
        p = live.get(ident, {})
        items.append(dict(id=ident, label=name, tone='success' if p.get('connected') else 'normal', status='свързан' if p.get('connected') else ago(p.get('seen')),
                          description=f'Взел е {size(p["sent"])} от пускането' if p.get('sent') else ''))
    rows.append(dict(type='list', id='allowed', label='Имат достъп' if items else 'Още никой няма достъп.', items=items, command='allowed', actionLabel='Премахни'))
    return group('give', 'Този компютър дава', *rows)


def takes(c, o):
    """The computer that uses archives without having their disks."""
    items = []
    for ident, source in c.sources.items():
        state, archives = c.states.get(ident, {}), source['archives'].values()
        about = [f'{a["name"]}: {a.get("files", 0)} файла, {size(a.get("bytes", 0))}' + ('' if a.get('offered', True) else ' (вече не се споделя)') for a in archives if a.get('name')]
        if state.get('speed'):
            about.append(f'последно {state["speed"] / 1e6:.0f} MB/s')
        status = 'няма връзка' if state.get('problem') else 'обновява се' if state.get('busy') else f'{state["ms"]} ms' if 'ms' in state else ''
        items.append(dict(id=ident, label=source['name'], description=(' · '.join(about) or 'Не споделя архиви.')[:900], status=status, tone='warning' if state.get('problem') else 'success' if 'ms' in state else 'normal'))
    rows = [dict(type='input', id='code', label='Код от другия компютър', value='', placeholder='AA3-…', maxLength=200), button('connect', 'Свържи', 'connect', 'primary')]
    if items:
        rows += [dict(type='list', id='sources', label='Архивите им са в списъка с архиви', items=items, command='source', actionLabel='Премахни'),
                 check('together', 'Показвай архивите им заедно с моите', o['together'], help='Всеки ред казва къде е: локален или на другия компютър. Файловете не се местят.')]
    return group('take', 'Този компютър ползва', *rows, *(disks(c, o) if items else ()))


def disks(c, o):
    """Where the copies of their frames are kept: the first disk is filled first, up to its limit."""
    now = c.ctx.archives('share-disks')
    rows, last = [row('disks', text('h-disk', 'Диск'), text('h-free', 'Свободни'), text('h-used', 'Кадри тук'), text('h-room', 'Ползвай до'))], len(now['disks']) - 1
    for n, (disk, (_, room)) in enumerate(zip(now['disks'], o['disks'])):
        free, left = disk['free'], disk['limit'] - disk['used']
        rows.append(row(f'row-{n}', text(f'name-{n}', f'{n + 1}. {disk["name"]}' + ('' if disk['drive'] else ' · с програмата')),
                        text(f'free-{n}', 'не е свързан' if free is None else size(free), 'warning' if free is None or free < left else 'normal'),
                        text(f'used-{n}', f'{disk["files"]} · {size(disk["used"])}'),
                        select(f'disk-{n}', '', str(room), [(str(r), f'{r} GB' if r < 1000 else f'{r // 1000} TB') for r in c.ROOMS]),
                        *([button(f'up-{n}', '↑', 'disk', disabled=not n, help='По-напред: пълни се по-рано'), button(f'down-{n}', '↓', 'disk', disabled=n == last, help='По-назад: пълни се по-късно'),
                           button(f'off-{n}', '✕', 'disk', help='Не ползвай този диск')] if last else [])))
    out = [text('disks-title', 'Къде се пазят кадрите от другите компютри'), *rows]
    if now['others']:
        out.append(select('add', '', '', [('', 'Добави диск…'), *((d['drive'], f'{d["drive"]} · свободни {size(d["free"])}') for d in now['others'])]))
    return [*out, text('used', 'Пълни се първият, после следващият. Когато всички са пълни, най-старите се махат сами.' if last else 'Най-старите се махат сами.' if now['others'] else
                       'Най-старите се махат сами. Друг диск на този компютър няма.')]
