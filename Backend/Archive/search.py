"""Fast database search over images (``files``) and other materials (``assets``).

The folders keep their classic layout. This module only answers questions about
them with indexed SQL: filters, full-text search, sorting, grouping and paging.
Every column name comes from the fixed ``FIELDS`` table; values are always bound
parameters, never pasted into the SQL text.
"""
from __future__ import annotations
import json, re, uuid
from Backend.Archive import tags as tag_model
from Backend.Archive.foreign import OWN
from Core.archive_native import read as archive_read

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

_CATEGORY = ("CASE WHEN f.c_kind='photo' THEN 'photo' WHEN f.c_kind='stack' THEN 'stack' "
             "WHEN f.c_kind IN ('dark','flat','bias') THEN 'calibration' ELSE 'frame' END")
_NAME = "replace({0}.relative, rtrim({0}.relative, replace({0}.relative, '/', '')), '')"
# The unified row of an image (files f) and of another material (assets a); "rid" is the table rowid.
COLUMNS = ('id', 'source', 'archive', 'relative', 'size', 'mtime', 'added', 'object', 'telescope', 'night', 'kind',
           'category', 'filter', 'exposure', 'observed', 'tag_kind', 'tag_type', 'name')
_FILES = dict(id='f.id', source="'files'", archive='f.archive', relative='f.relative', size='f.size', mtime='f.mtime',
              added='f.added', object='f.c_object', telescope='f.c_telescope', night='f.c_night', kind='f.c_kind',
              category=_CATEGORY, filter='f.c_filter', exposure='f.c_exposure', observed='f.c_observed',
              tag_kind='f.c_tag_kind', tag_type='f.c_tag_type', name='f.c_name', rid='f.rowid')
_ASSETS = dict(id='a.id', source="'assets'", archive='a.archive', relative='a.relative', size='a.size', mtime='a.mtime',
               added='a.added', category='a.category', name=_NAME.format('a'), rid='a.rowid',
               **{c: f"json_extract(a.meta,'$.{k}')" for c, k in (
                   ('object', 'object'), ('telescope', 'telescope'), ('night', 'night'), ('kind', 'kind'), ('filter', 'filter'),
                   ('exposure', 'exposure'), ('observed', 'observed'), ('tag_kind', 'tag.kind'), ('tag_type', 'tag.type'))})

VIEWS = {
    'object-night': dict(name='Обект → нощ', nameEn='Object → night', sort=[['object', 'asc'], ['night', 'desc'], ['name', 'asc']], group='object'),
    'telescope-filter': dict(name='Телескоп → филтър', nameEn='Telescope → filter', sort=[['telescope', 'asc'], ['filter', 'asc'], ['night', 'desc']], group='telescope'),
    'category': dict(name='Вид файл', nameEn='File type', sort=[['category', 'asc'], ['object', 'asc'], ['night', 'desc']], group='category'),
    'recent': dict(name='Последно внесени', nameEn='Recently imported', sort=[['added', 'desc']], group=None),
    'folders': dict(name='По папки', nameEn='By folders', sort=[['relative', 'asc']], group=None),
}


def fts_query(text: str, phrases=False) -> str | None:
    """User text -> safe FTS5 prefix query (each word quoted, AND-ed). With `phrases` the parts of
    "light_2.fit" or "2026-10-01" must stand together; otherwise each part is looked for on its own."""
    words = re.findall(r'[^\W_]+', str(text or ''), re.UNICODE)[:12]
    if phrases:
        words = [w for w in (' '.join(re.findall(r'[^\W_]+', part)) for part in str(text or '').split()[:12]) if w]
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


def _membership(scope, args):
    """Запазените правила и временните филтри се пресичат, без да се презаписват."""
    plan, group = scope['plan'], scope['group']
    if scope.get('snapshot'):
        args.extend((plan,group))
        return ['(source,id) IN (SELECT kind,ref FROM plan_snapshot WHERE plan=? AND grp=?)']
    manual = '(source,id) IN (SELECT kind,ref FROM plan_items WHERE plan=?'
    args.append(plan)
    if scope['manual']:
        manual += ' AND grp=?'
        args.append(group)
    manual += ')'
    objects = scope.get('objects')
    if objects:
        automatic = 'object COLLATE NOCASE IN (SELECT value FROM json_each(?))'
        args.append(json.dumps(objects))
        if 'after' in scope:
            automatic += ' AND added>=?'
            args.append(scope['after'])
        manual = f'({manual} OR ({automatic}))'
    where = [manual]
    tests = []
    for clause in scope['clauses']:
        if 'planScope' in clause:
            raise ValueError('Невалидно вложено условие.')
        parts = _where(clause,args)
        if parts:
            tests.append('('+' AND '.join(parts)+')')
    if tests:
        where.append('('+(' OR ' if scope['any'] else ' AND ').join(tests)+')')
    where.append("(source,id) NOT IN (SELECT kind,ref FROM plan_exclusions WHERE plan=? AND grp IN ('',?))")
    args.extend((plan,group))
    return where


def _observations(filters,args):
    allowed = {'usable':('approved','unrated'), 'approved':('approved',),
               'review':('approved','unrated','review')}[filters['framePolicy']]
    args.extend(allowed)
    return ("coalesce((SELECT decision FROM decisions WHERE file=items.id),'unrated') IN ("+
            ','.join('?' for _ in allowed)+')')


def _where(filters, args):
    """Conditions on the unified rows (outer query)."""
    where = _membership(filters['planScope'],args) if 'planScope' in filters else []
    if 'chartBucket' in filters:
        split,value = filters['chartBucket']
        if split not in GROUPABLE:
            raise ValueError('Непозната разбивка на диаграма.')
        where.append(f"coalesce({FIELDS[split]},'')=?")
        args.append(value)
    if filters.get('framePolicy'):
        where.append(_observations(filters,args))
        where.append("source='files' AND lower(kind) IN ('frame','light')")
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
    text = fts_query(raw, filters.get('phrases'))
    if text:
        # Word prefixes through FTS, plus a plain substring of the path for partial names.
        where.append('(id IN (SELECT file FROM file_search WHERE file_search MATCH ?) OR instr(lower(relative), ?)>0)')
        args.extend([text, raw.lower()])
    return where


def validate_filters(filters):
    """Проверка на условията без четене и преброяване на архивни записи."""
    _where(filters, [])


def _union(filters, shared, columns, where=(), where_args=(), page=False):
    """Images and other materials as one list (UNION ALL) of `columns`. Each table is filtered on its
    own, so SQLite uses its indexes and works out only the columns asked for (the header fields of
    images are read from JSON, which is slow for every row of a large archive). With `page` only
    the rows listed in the query's "page" table (source, rid) are taken, straight by rowid."""
    include = filters.get('include') or 'all'
    archive = filters.get('archive')
    condition = ('WHERE ' + ' AND '.join(where)) if where else ''
    parts, args = [], []
    for table, alias, mapping in (('files', 'f', _FILES), ('assets', 'a', _ASSETS)):
        if include not in ('all', 'images' if table == 'files' else 'assets'):
            continue
        inner = [f'{alias}.deleted=0']
        if page:
            inner.append(f"{alias}.rowid IN (SELECT rid FROM page WHERE source='{table}')")
        elif archive:
            inner.append(f'{alias}.archive=?'); args.append(archive)
        elif table == 'files' and filters.get('ids') is None:  # files of other computers: only when asked for
            inner.append(f'{alias}.{OWN}')
        if shared and table == 'files' and not page:
            inner.append(f"{alias}.archive NOT IN ({','.join('?' for _ in shared)})"); args.extend(shared)
        every = ', '.join(f'{mapping[c]} AS {c}' for c in COLUMNS + ('rid',))
        parts.append(f"SELECT {', '.join(columns)} FROM (SELECT {every} FROM {table} {alias} WHERE {' AND '.join(inner)}) AS items {condition}")
        args.extend(where_args)
    return ' UNION ALL '.join(parts), args


def _sort_columns(sort):
    """Columns an ORDER BY from _sort() needs."""
    fields = [(item if isinstance(item, list) else [item])[0] for item in (sort or [])]
    return list(dict.fromkeys(['source', 'rid', 'relative'] + [FIELDS[f] for f in fields]))


class Search:
    def __init__(self, store, settings=None):
        self.store, self.settings = store, settings

    def _shared(self):
        if not self.settings:
            return []
        return [row['id'] for row in self.settings.value.get('archives', []) if row.get('sharedSource')]

    def observation_stats(self,db,scope,policy,split='filter',metric='exposure',limit=None,offset=0):
        return list(self.observation_rows(db,scope,policy,split,metric,limit,offset))

    def observation_rows(self,db,scope,policy,split='filter',metric='exposure',limit=None,offset=0):
        if split not in GROUPABLE or metric not in ('frames','files','exposure'):
            raise ValueError('Непозната разбивка на статистиката.')
        where_args = []
        where = _where(dict(scope,framePolicy=policy) if metric!='files' else scope,where_args)
        column = FIELDS[split]
        order = 'value DESC' if split=='night' else ('exposure DESC,value' if metric=='exposure' else 'count DESC,value')
        if split=='night':
            where.append("night!=''")
        items,args = _union(scope,self._shared(),dict.fromkeys((column,'exposure','size','night')),where,where_args)
        suffix = ''
        if limit is not None:
            suffix = 'LIMIT ? OFFSET ?'
            args.extend((limit,offset))
        return (dict(row) for row in db.execute(f"""
            SELECT coalesce({column},'') AS value,count(*) AS count,
                sum(CASE WHEN exposure>0 THEN exposure ELSE 0 END) AS exposure,
                count(*)-count(CASE WHEN exposure>0 THEN 1 END) AS missing,
                coalesce(sum(size),0) AS bytes,count(DISTINCT nullif(night,'')) AS nights,
                count(*) OVER () AS total
            FROM ({items}) GROUP BY coalesce({column},'')
            ORDER BY {order} {suffix}""",args))

    def group_links(self,db,scope,limit,ordered=False):
        where_args = []
        where = _where(scope,where_args)
        items,args = _union(scope,self._shared(),('source','id','filter','relative'),where,where_args)
        order = 'ORDER BY '+_sort([['relative','asc']])+',source,id' if ordered else ''
        return db.execute(f"SELECT source,id,coalesce(filter,'') FROM ({items}) {order} LIMIT ?",[*args,limit])

    def snapshot(self, db, plan, group, scope):
        where_args = []
        where = _where(scope,where_args)
        items,args = _union(scope,self._shared(),('source','id'),where,where_args)
        db.execute(f"INSERT INTO plan_snapshot(plan,grp,kind,ref) SELECT ?,?,source,id FROM ({items})",[plan,group,*args])

    def search(self, filters=None, sort=None, limit=200, offset=0, group=None):
        filters = dict(filters or {})
        limit = max(1, min(PAGE_LIMIT, int(limit)))
        offset = max(0, int(offset))
        where_args = []
        where = _where(filters, where_args)
        shared = self._shared()
        # Equal rows keep one fixed order (table, then row), so the pages never overlap.
        order = _sort(sort) + ', source, rid'
        keys, key_args = _union(filters, shared, _sort_columns(sort), where, where_args)
        # Only the rows of this page get all their columns (rid of each table, looked up directly).
        rows, row_args = _union(filters, shared, COLUMNS + ('rid',), page=True)
        counted, count_args = _union(filters, shared, ('1',), where, where_args)
        queries=[
            (f'WITH page AS MATERIALIZED (SELECT source, rid FROM ({keys}) ORDER BY {order} LIMIT ? OFFSET ?) '
             f"SELECT {', '.join(COLUMNS)} FROM ({rows}) ORDER BY {order}", key_args+[limit,offset]+row_args),
            (f'SELECT count(*) FROM ({counted})', count_args),
        ]
        if group:
            if group not in GROUPABLE:
                raise ValueError('Непознато поле за групиране.')
            column=FIELDS[group]
            grouped, group_args = _union(filters, shared, dict.fromkeys((column, 'size', 'exposure', 'night')), where, where_args)
            queries.append((f'SELECT {column}, count(*), sum(size), sum(exposure), count(DISTINCT night) '
                            f'FROM ({grouped}) GROUP BY {column} ORDER BY '
                            f"({column} IS NULL OR {column}=''), {column} COLLATE NOCASE LIMIT 500",group_args))
        results=archive_read(self.store.path,*queries,count_from_page=(limit,offset))
        total=results[1][1][0][0]
        columns,values=results[0]
        rows=[dict(zip(columns,row)) for row in values]
        groups=None if not group else [
            dict(value=r[0] or '',count=r[1],bytes=r[2] or 0,exposure=r[3] or 0,nights=r[4]) for r in results[2][1]]
        return dict(rows=rows, total=total, offset=offset, limit=limit, groups=groups)

    def relatives(self, filters, sort=None):
        """All matching image paths of one archive in the requested order (for the folder view)."""
        filters = dict(filters, include='images')
        where_args = []
        where = _where(filters, where_args)
        items, args = _union(filters, self._shared(), _sort_columns(sort), where, where_args)
        (_,rows),=archive_read(self.store.path,(f'SELECT relative FROM ({items}) ORDER BY {_sort(sort)}',args))
        return [r[0] for r in rows]

    def facets(self, archive=None):
        """Distinct values for the filter menus, straight from the indexes."""
        result = {}
        with self.store.db() as db:
            for key, column in (('object', 'c_object'), ('telescope', 'c_telescope'), ('night', 'c_night'), ('filter', 'c_filter')):
                sql = f'SELECT DISTINCT {column} FROM files WHERE deleted=0 AND {column} IS NOT NULL AND {column}!=\'\''
                args = []
                if archive:
                    sql += ' AND archive=?'; args.append(archive)
                else:
                    sql += ' AND ' + OWN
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
