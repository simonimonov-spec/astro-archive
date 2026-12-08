"""Fast database search over images (``files``) and other materials (``assets``).

The folders keep their classic layout. This module only answers questions about
them with indexed SQL: filters, full-text search, sorting, grouping and paging.
Every column name comes from the fixed ``FIELDS`` table; values are always bound
parameters, never pasted into the SQL text.
"""
from __future__ import annotations
import json, re, uuid
from Backend.Archive import tags as tag_model

# Field -> SQL expression inside the unified ``items`` view (see ``_ITEMS``).
FIELDS = {
    'object': 'object', 'telescope': 'telescope', 'night': 'night', 'kind': 'kind', 'category': 'category',
    'filter': 'filter', 'exposure': 'exposure', 'observed': 'observed', 'added': 'added', 'size': 'size',
    'name': 'name', 'relative': 'relative', 'archive': 'archive',
}
LABELS = dict(object='Обект', telescope='Телескоп', night='Наблюдателна нощ', kind='Тип', category='Вид файл',
              filter='Филтър', exposure='Експозиция', observed='Дата на заснемане', added='Дата на внасяне',
              size='Размер', name='Име', relative='Път', archive='Архив')
GROUPABLE = ('object', 'telescope', 'night', 'kind', 'category', 'filter', 'archive')
PAGE_LIMIT = 1000

_CATEGORY = ("CASE WHEN c_kind='photo' THEN 'photo' WHEN c_kind='stack' THEN 'stack' "
             "WHEN c_kind IN ('dark','flat','bias') THEN 'calibration' ELSE 'frame' END")
_NAME = "replace(relative, rtrim(relative, replace(relative, '/', '')), '')"
_ITEMS = f'''
SELECT f.id, 'files' AS source, f.archive, f.relative, f.size, f.mtime, f.added, f.c_object AS object,
 f.c_telescope AS telescope, f.c_night AS night, f.c_kind AS kind, {_CATEGORY} AS category, f.c_filter AS filter,
 f.c_exposure AS exposure, f.c_observed AS observed, f.c_tag_kind AS tag_kind, f.c_tag_type AS tag_type,
 {_NAME.replace('relative', 'f.relative')} AS name
FROM files f WHERE f.deleted=0 {{files_where}}
UNION ALL
SELECT a.id, 'assets', a.archive, a.relative, a.size, a.mtime, a.added, json_extract(a.meta,'$.object'),
 json_extract(a.meta,'$.telescope'), json_extract(a.meta,'$.night'), json_extract(a.meta,'$.kind'), a.category,
 json_extract(a.meta,'$.filter'), json_extract(a.meta,'$.exposure'), json_extract(a.meta,'$.observed'),
 json_extract(a.meta,'$.tag.kind'), json_extract(a.meta,'$.tag.type'),
 {_NAME.replace('relative', 'a.relative')}
FROM assets a WHERE a.deleted=0 {{assets_where}}
'''

VIEWS = {
    'object-night': dict(name='Обект → нощ', nameEn='Object → night', sort=[['object', 'asc'], ['night', 'desc'], ['name', 'asc']], group='object'),
    'telescope-filter': dict(name='Телескоп → филтър', nameEn='Telescope → filter', sort=[['telescope', 'asc'], ['filter', 'asc'], ['night', 'desc']], group='telescope'),
    'category': dict(name='Вид файл', nameEn='File type', sort=[['category', 'asc'], ['object', 'asc'], ['night', 'desc']], group='category'),
    'recent': dict(name='Последно внесени', nameEn='Recently imported', sort=[['added', 'desc']], group=None),
    'folders': dict(name='По папки', nameEn='By folders', sort=[['relative', 'asc']], group=None),
}


def fts_query(text: str) -> str | None:
    """User text -> safe FTS5 prefix query (each word quoted, AND-ed)."""
    words = re.findall(r'[^\W_]+', str(text or ''), re.UNICODE)[:12]
    return ' '.join('"' + w + '"*' for w in words) or None


def _sort(sort) -> str:
    sort = sort or [['relative', 'asc']]
    if not isinstance(sort, list) or len(sort) > 6:
        raise ValueError('Невалидно сортиране.')
    parts = []
    for item in sort:
        field, direction = (item + ['asc'])[:2] if isinstance(item, list) else (item, 'asc')
        if field not in FIELDS or direction not in ('asc', 'desc'):
            raise ValueError('Непознато поле за сортиране.')
        column = FIELDS[field]
        # Empty values go last in both directions.
        parts.append(f'({column} IS NULL OR {column}=\'\'), {column} COLLATE NOCASE {direction.upper()}'
                     if field not in ('exposure', 'added', 'size') else f'{column} IS NULL, {column} {direction.upper()}')
    return ', '.join(parts + ['relative'])


def _where(filters, args):
    """Conditions on the unified rows (outer query)."""
    where = []
    for key in ('object', 'telescope', 'night', 'kind', 'filter'):
        value = filters.get(key)
        if value not in (None, ''):
            where.append(f'{FIELDS[key]}=?'); args.append(str(value))
    objects = filters.get('objects')
    if objects:
        if not isinstance(objects, list) or len(objects) > 50:
            raise ValueError('Невалиден списък с обекти.')
        condition = 'object COLLATE NOCASE IN (' + ','.join('?' for _ in objects) + ')'
        args.extend(map(str, objects))
        extra = filters.get('extraIds') or []
        if extra:
            # Files added to a plan by hand belong to it whatever their object.
            condition = f'({condition} OR id IN (SELECT value FROM json_each(?)))'; args.append(json.dumps([str(i) for i in extra][:20000]))
        where.append(condition)
    ids = filters.get('ids')
    if ids is not None:
        if not isinstance(ids, list) or len(ids) > 20000:
            raise ValueError('Невалиден списък с файлове.')
        where.append("id IN (SELECT value FROM json_each(?))"); args.append(json.dumps([str(i) for i in ids]))
    categories = filters.get('category')
    if categories:
        categories = [categories] if isinstance(categories, str) else list(categories)[:20]
        where.append('category IN (' + ','.join('?' for _ in categories) + ')'); args.extend(map(str, categories))
    if filters.get('nightFrom'):
        where.append('night>=?'); args.append(str(filters['nightFrom']))
    if filters.get('nightTo'):
        where.append('night<=?'); args.append(str(filters['nightTo']))
    for key, op in (('exposureMin', '>='), ('exposureMax', '<=')):
        if filters.get(key) not in (None, ''):
            where.append(f'exposure{op}?'); args.append(float(filters[key]))
    if filters.get('since'):
        where.append('added>=?'); args.append(float(filters['since']))
    if filters.get('before'):
        where.append('added<?'); args.append(float(filters['before']))
    if filters.get('relative'):
        prefix = str(filters['relative']).replace('\\', '/').rstrip('/')
        where.append('(relative=? OR substr(relative,1,?)=?)'); args.extend([prefix, len(prefix) + 1, prefix + '/'])
    wanted = filters.get('tag') or ''
    if wanted:
        if wanted not in tag_model.FILTERS:
            raise ValueError('Невалиден филтър за етикет.')
        if wanted == 'none':
            where.append('tag_kind IS NULL')
        elif wanted in tag_model.KINDS:
            where.append('tag_kind=?'); args.append(wanted)
        else:
            where.append("tag_kind='photometry' AND tag_type=?"); args.append(wanted)
    fields = filters.get('fields') or {}
    if not isinstance(fields, dict) or len(fields) > 10:
        raise ValueError('Невалидни допълнителни полета.')
    for key, value in fields.items():
        where.append('id IN (SELECT file FROM file_fields WHERE key=? AND (value_text=? OR value_num=?))')
        number = None
        try:
            number = float(value)
        except (TypeError, ValueError):
            pass
        args.extend([str(key)[:80], str(value), number])
    raw = str(filters.get('text') or filters.get('search') or '').strip()[:200]
    text = fts_query(raw)
    if text:
        # Word prefixes through FTS, plus a plain substring of the path for partial names.
        where.append('(id IN (SELECT file FROM file_search WHERE file_search MATCH ?) OR instr(lower(relative), ?)>0)')
        args.extend([text, raw.lower()])
    return where


def _sources(filters, shared):
    """Inner per-table conditions (archive and which tables take part)."""
    files_where, assets_where, inner = [], [], []
    archive = filters.get('archive')
    if archive:
        files_where.append('AND f.archive=?'); assets_where.append('AND a.archive=?'); inner += [('files', archive), ('assets', archive)]
    if shared:
        marks = ','.join('?' for _ in shared)
        files_where.append(f'AND f.archive NOT IN ({marks})'); inner += [('files', s) for s in shared]
    include = filters.get('include') or 'all'
    if include == 'images':
        assets_where.append('AND 0')
    elif include == 'assets':
        files_where.append('AND 0')
    sql = _ITEMS.format(files_where=' '.join(files_where), assets_where=' '.join(assets_where))
    files_args = [v for t, v in inner if t == 'files']
    assets_args = [v for t, v in inner if t == 'assets']
    return sql, files_args + assets_args


class Search:
    def __init__(self, store, settings=None):
        self.store, self.settings = store, settings

    def _shared(self):
        if not self.settings:
            return []
        return [row['id'] for row in self.settings.value.get('archives', []) if row.get('sharedSource')]

    def search(self, filters=None, sort=None, limit=200, offset=0, group=None):
        filters = dict(filters or {})
        limit = max(1, min(PAGE_LIMIT, int(limit)))
        offset = max(0, int(offset))
        items, args = _sources(filters, self._shared())
        where_args = []
        where = _where(filters, where_args)
        condition = ('WHERE ' + ' AND '.join(where)) if where else ''
        order = _sort(sort)
        base = f'WITH items AS ({items}) '
        with self.store.db() as db:
            total = db.execute(base + f'SELECT count(*) FROM items {condition}', args + where_args).fetchone()[0]
            rows = [dict(r) for r in db.execute(
                base + f'SELECT * FROM items {condition} ORDER BY {order} LIMIT ? OFFSET ?', args + where_args + [limit, offset])]
            groups = None
            if group:
                if group not in GROUPABLE:
                    raise ValueError('Непознато поле за групиране.')
                column = FIELDS[group]
                groups = [dict(value=r[0] or '', count=r[1], bytes=r[2] or 0, exposure=r[3] or 0, nights=r[4]) for r in db.execute(
                    base + f'SELECT {column}, count(*), sum(size), sum(exposure), count(DISTINCT night) FROM items {condition} GROUP BY {column} '
                           f'ORDER BY ({column} IS NULL OR {column}=\'\'), {column} COLLATE NOCASE LIMIT 500', args + where_args)]
        return dict(rows=rows, total=total, offset=offset, limit=limit, groups=groups)

    def relatives(self, filters, sort=None):
        """All matching image paths of one archive in the requested order (for the folder view)."""
        filters = dict(filters, include='images')
        items, args = _sources(filters, self._shared())
        where_args = []
        where = _where(filters, where_args)
        condition = ('WHERE ' + ' AND '.join(where)) if where else ''
        with self.store.db() as db:
            return [r[0] for r in db.execute(f'WITH items AS ({items}) SELECT relative FROM items {condition} ORDER BY {_sort(sort)}',
                                             args + where_args)]

    def facets(self, archive=None):
        """Distinct values for the filter menus, straight from the indexes."""
        result = {}
        with self.store.db() as db:
            for key, column in (('object', 'c_object'), ('telescope', 'c_telescope'), ('night', 'c_night'), ('filter', 'c_filter')):
                sql = f'SELECT DISTINCT {column} FROM files WHERE deleted=0 AND {column} IS NOT NULL AND {column}!=\'\''
                args = []
                if archive:
                    sql += ' AND archive=?'; args.append(archive)
                result[key] = sorted({r[0] for r in db.execute(sql, args)}, key=str.casefold)
            result['category'] = sorted({r[0] for r in db.execute('SELECT DISTINCT category FROM assets WHERE deleted=0')} | {'frame', 'stack', 'photo', 'calibration'})
        return result

    # Saved views ------------------------------------------------------------
    def views(self):
        with self.store.db() as db:
            saved = [json.loads(r[0]) for r in db.execute('SELECT document FROM views')]
        built = [dict(id=k, builtin=True, **v) for k, v in VIEWS.items()]
        return dict(views=built + sorted(saved, key=lambda v: v.get('name', '').casefold()), fields=LABELS, groupable=list(GROUPABLE))

    def save_view(self, view):
        if not isinstance(view, dict):
            raise ValueError('Невалиден изглед.')
        name = str(view.get('name') or '').strip()[:80]
        if not name:
            raise ValueError('Дай име на изгледа.')
        _sort(view.get('sort'))
        group = view.get('group') or None
        if group is not None and group not in GROUPABLE:
            raise ValueError('Непознато поле за групиране.')
        filters = view.get('filters') or {}
        if not isinstance(filters, dict):
            raise ValueError('Невалидни филтри на изгледа.')
        _where(filters, [])
        ident = str(view.get('id') or '')
        if ident in VIEWS:
            raise ValueError('Вградените изгледи не се променят.')
        if not re.fullmatch(r'view-[0-9a-f]{32}', ident):
            ident = 'view-' + uuid.uuid4().hex
        document = dict(id=ident, name=name, sort=view.get('sort'), group=group, filters=filters)
        with self.store.db() as db:
            db.execute('INSERT OR REPLACE INTO views VALUES(?,?)', (ident, json.dumps(document, ensure_ascii=False)))
        return document

    def delete_view(self, ident):
        with self.store.db() as db:
            db.execute('DELETE FROM views WHERE id=?', (str(ident),))
        return dict(deleted=True)
