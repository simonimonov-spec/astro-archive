# Beta 1.3 UI
"""The automation of a project as a scheme of blocks joined by arrows.

``flow = {blocks: [{id, type, name, x, y, settings}], links: [{from, port, to}]}``.
A run starts at the input block and follows the arrows; "if" and "confirm"
have the ports ``yes`` and ``no``, every other block has ``out``. A block with
no arrow leaving it ends the run.
"""
from __future__ import annotations
import re, uuid

# type: (group, ports, default settings)
BLOCKS = {
    'import': ('input', ('out',), dict(source='folder', folder='', watchKind='folder', ask=False,
                                        telescope=dict(brand='', model='', device='', fitsOnly=True, deleteAfter=False),
                                        cloud=dict(provider='folder', folder=''))),
    'use': ('input', ('out',), dict(group='', category='frame')),
    'wait': ('process', ('out',), dict(quietMinutes=45)),
    'quality': ('process', ('out',), dict(threshold=50)),
    'plugin': ('process', ('out',), dict(block='', values={})),  # Beta 1.3 UI: a block a plugin offers
    'tool': ('process', ('out',), dict(tool='program', program='')),  # Beta 1.3 UI: was "program"
    'if': ('logic', ('yes', 'no'), dict(kind='count', value=20)),
    'confirm': ('logic', ('yes', 'no'), dict(text='')),
    'filter': ('logic', ('out',), dict(field='filter', value='')),
    'log': ('logic', ('out',), dict()),
    'notify': ('notify', ('out',), dict(items=[])),
    'output': ('output', ('out',), dict(target='archive', folder='', provider='folder', to='', subject='', body='')),
}
SOURCES = ('folder', 'telescope', 'cloud')
PROVIDERS = ('folder', 'onedrive', 'gdrive', 'dropbox')  # only the synced folder works for now
TARGETS = ('archive', 'cloud', 'folder', 'email')
CONDITIONS = ('count', 'excluded')
FILTER_FIELDS = ('filter', 'telescope', 'object', 'exposureMin', 'exposureMax')
NOTIFY_WHEN = ('reached', 'done', 'error')
CATEGORIES = ('frame', 'stack', 'calibration', 'photo', 'video', 'raw', 'xisf', 'spectrum', 'data', 'chart', 'document', 'log', '')
TOOLS = ('program',)  # tools that can run without a window; more come later
# Schemes saved before plugins offered their blocks: the old block types become plugin
# blocks found by their role, so the core names no plugin.
OLD_PLUGIN_BLOCKS = {'ai': 'rate', 'siril': 'stack'}
LIMITS = dict(blocks=40, text=400)


def _text(value, limit=LIMITS['text']):
    value = str(value or '').strip()
    if len(value) > limit:
        raise ValueError('Текстът в блока е твърде дълъг.')
    return value


def _number(value, low, high, what):
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise ValueError(f'„{what}“ трябва да е число.') from None
    if not low <= value <= high:
        raise ValueError(f'„{what}“ е между {low:g} и {high:g}.')
    return value


def _choice(value, allowed, default):
    return value if value in allowed else default


def clean_settings(kind, given):
    """Known settings of a block type with their limits; unknown keys are dropped."""
    given = given if isinstance(given, dict) else {}
    if kind == 'import':
        scope = given.get('telescope') if isinstance(given.get('telescope'), dict) else {}
        cloud = given.get('cloud') if isinstance(given.get('cloud'), dict) else {}
        return dict(source=_choice(given.get('source'), SOURCES, 'folder'), folder=_text(given.get('folder')),
                    watchKind=_choice(given.get('watchKind'), ('nina', 'asiair', 'siril', 'folder'), 'folder'), ask=given.get('ask') is True,
                    telescope=dict(brand=_text(scope.get('brand'), 60), model=_text(scope.get('model'), 60), device=_text(scope.get('device'), 200),
                                   fitsOnly=scope.get('fitsOnly', True) is not False, deleteAfter=scope.get('deleteAfter') is True),
                    cloud=dict(provider=_choice(cloud.get('provider'), PROVIDERS, 'folder'), folder=_text(cloud.get('folder'))))
    if kind == 'use':
        return dict(group=_text(given.get('group'), 60), category=_choice(given.get('category', 'frame'), CATEGORIES, 'frame'))
    if kind == 'wait':
        return dict(quietMinutes=int(_number(given.get('quietMinutes', 45), 0, 1440, 'Минути')))
    if kind == 'quality':
        return dict(threshold=_number(given.get('threshold', 50), 0, 100, 'Праг'))
    if kind == 'plugin':
        key = str(given.get('block') or '')
        if not re.fullmatch(r'(role:[a-z][a-z0-9-]{0,31}|[a-z][a-z0-9_.-]{0,119})', key):
            raise ValueError('Блокът на плъгина няма избрана функция.')
        values = given.get('values') if isinstance(given.get('values'), dict) else {}
        clean = {}
        for name, value in list(values.items())[:10]:  # the plugin checks its own limits
            if isinstance(name, str) and len(name) <= 32 and (type(value) in (bool, int, float) or (isinstance(value, str) and len(value) <= 200)):
                clean[name] = value
        return dict(block=key, values=clean)
    if kind == 'tool':
        return dict(tool=_choice(given.get('tool'), TOOLS, 'program'), program=_text(given.get('program'), 80))
    if kind == 'if':
        condition = _choice(given.get('kind'), CONDITIONS, 'count')
        return dict(kind=condition, value=_number(given.get('value', 20), 0, 1_000_000 if condition == 'count' else 100, 'Стойност'))
    if kind == 'confirm':
        return dict(text=_text(given.get('text')))
    if kind == 'filter':
        field, value = _choice(given.get('field'), FILTER_FIELDS, 'filter'), _text(given.get('value'), 80)
        if field.startswith('exposure') and value:
            value = f"{_number(value.replace(',', '.'), 0, 100_000, 'Експозиция'):g}"  # checked at Save, not during a run
        return dict(field=field, value=value)
    if kind == 'notify':
        items = given.get('items') if isinstance(given.get('items'), list) else []
        return dict(items=[dict(when=_choice(i.get('when'), NOTIFY_WHEN, 'reached'), text=_text(i.get('text'), 200))
                           for i in items[:10] if isinstance(i, dict) and _text(i.get('text'), 200)])
    if kind == 'log':
        return {}
    # output
    return dict(target=_choice(given.get('target'), TARGETS, 'archive'), folder=_text(given.get('folder')),
                    provider=_choice(given.get('provider'), PROVIDERS, 'folder'), to=_text(given.get('to'), 200),
                    subject=_text(given.get('subject'), 200), body=_text(given.get('body'), 2000))


def validate(flow):
    if not isinstance(flow, dict):
        raise ValueError('Невалидна схема.')
    blocks, seen = [], set()
    for block in (flow.get('blocks') or [])[:LIMITS['blocks'] + 1]:
        if isinstance(block, dict) and block.get('type') == 'program':  # older schemes: "To a program" is now the "Tool" block
            block = dict(block, type='tool', settings=dict(tool='program', program=(block.get('settings') or {}).get('program', '')))
        if isinstance(block, dict) and block.get('type') in OLD_PLUGIN_BLOCKS:
            block = dict(block, type='plugin', settings=dict(block='role:' + OLD_PLUGIN_BLOCKS[block['type']], values=block.get('settings') or {}))
        if not isinstance(block, dict) or block.get('type') not in BLOCKS:
            raise ValueError('Непознат блок в схемата.')
        ident = _text(block.get('id') or 'b-' + uuid.uuid4().hex[:10], 40)
        if ident in seen:
            raise ValueError('Два блока с едно име.')
        seen.add(ident)
        blocks.append(dict(id=ident, type=block['type'], name=_text(block.get('name'), 60),
                           x=int(_number(block.get('x', 0), 0, 5000, 'x')), y=int(_number(block.get('y', 0), 0, 5000, 'y')),
                           settings=clean_settings(block['type'], block.get('settings'))))
    if len(blocks) > LIMITS['blocks']:
        raise ValueError('Най-много 40 блока в схема.')
    if sum(BLOCKS[b['type']][0] == 'input' for b in blocks) > 1:
        raise ValueError('Схемата има само един вход.')
    kinds = {b['id']: b['type'] for b in blocks}
    links, used = [], set()
    for link in flow.get('links') or []:
        if not isinstance(link, dict):
            raise ValueError('Невалидна стрелка.')
        start, port, end = link.get('from'), link.get('port') or 'out', link.get('to')
        if start not in kinds or end not in kinds or start == end or port not in BLOCKS[kinds[start]][1]:
            raise ValueError('Стрелката не свързва два блока.')
        if (start, port) in used:
            raise ValueError('От един изход тръгва само една стрелка.')
        used.add((start, port))
        links.append({'from': start, 'port': port, 'to': end})
    return dict(blocks=blocks, links=links)


def start(flow):
    return next((b for b in flow['blocks'] if BLOCKS[b['type']][0] == 'input'), None)


def find(flow, kind):
    return next((b for b in flow['blocks'] if b['type'] == kind), None)


def following(flow, block, port='out'):
    target = next((l['to'] for l in flow['links'] if l['from'] == block and l['port'] == port), None)
    return next((b for b in flow['blocks'] if b['id'] == target), None)


def chain(*steps):
    """A straight scheme: blocks one under the other, each joined to the next."""
    blocks, links = [], []
    for index, (kind, settings, *rest) in enumerate(steps):
        blocks.append(dict(id=f'b{index + 1}', type=kind, name=rest[0] if rest else '', x=40, y=30 + index * 90, settings=settings))
        if index:
            links.append({'from': f'b{index}', 'port': 'out', 'to': f'b{index + 1}'})
    return dict(blocks=blocks, links=links)


def from_legacy(old):
    """Settings of the fixed four steps become the same scheme."""
    steps = [('import', dict(source='telescope' if old.get('telescope') and not old.get('watchFolder') else 'folder', folder=old.get('watchFolder', ''),
                             watchKind=old.get('watchKind', 'nina'), ask=old.get('watchAsk', False))),
             ('wait', dict(quietMinutes=old.get('quietMinutes', 45)))]
    if (old.get('rate') or {}).get('enabled', True):
        steps.append(('plugin', dict(block='role:rate', values=dict(dropPercent=(old.get('rate') or {}).get('dropPercent', 10)))))
    if (old.get('stack') or {}).get('enabled', True):
        steps.append(('plugin', dict(block='role:stack', values=dict(autoAccept=(old.get('stack') or {}).get('autoAccept', False)))))
    steps.append(('output', dict(target='archive')))
    return validate(chain(*steps))


def _fork(flow, at, port, kind, settings, name=''):
    """A side block on the "no" port of ``at`` (to the right of it)."""
    block = next(b for b in flow['blocks'] if b['id'] == at)
    ident = f'b{len(flow["blocks"]) + 1}'
    flow['blocks'].append(dict(id=ident, type=kind, name=name, x=block['x'] + 260, y=block['y'], settings=settings))
    flow['links'].append({'from': at, 'port': port, 'to': ident})
    return flow


def _iasc():
    flow = chain(('import', dict(source='folder'), 'Данни от IASC'), ('tool', dict(tool='program'), 'Пусни програма'),
                 ('confirm', dict(text='Готови ли са резултатите от програмата?'), 'Ако е готово'), ('output', dict(target='archive'), 'Запиши и отчет'))
    flow['links'] = [dict(l, port='yes') if l['from'] == 'b3' else l for l in flow['links']]
    return validate(_fork(flow, 'b3', 'no', 'notify', dict(items=[dict(when='reached', text='Резултатите още не са готови.')]), 'Уведоми ме'))


def _stacking():
    flow = chain(('import', dict(source='telescope', telescope=dict(fitsOnly=True))), ('wait', dict(quietMinutes=45)), ('quality', dict(threshold=50)),
                 ('plugin', dict(block='role:rate', values=dict(dropPercent=10))), ('filter', dict(field='filter', value=''), 'Махни лошите'), ('if', dict(kind='count', value=20), 'Ако останат ≥ 20'),
                 ('plugin', dict(block='role:stack', values=dict(autoAccept=False))), ('confirm', dict(text='Одобряваш ли стака?')), ('output', dict(target='archive')), ('log', dict()))
    flow['links'] = [dict(l, port='yes') if l['from'] in ('b6', 'b8') else l for l in flow['links']]
    return validate(_fork(flow, 'b6', 'no', 'notify', dict(items=[dict(when='reached', text='Останаха твърде малко добри кадри.')]), 'Уведоми ме'))


TEMPLATES = {'iasc': _iasc, 'stacking': _stacking}


def template(name):
    if name not in TEMPLATES:
        raise ValueError('Непознат шаблон.')
    return TEMPLATES[name]()
