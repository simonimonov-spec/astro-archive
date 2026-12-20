"""Операции с групи. Всички промени са само по връзки и в една SQL транзакция."""
import json
import time
import uuid
from Backend.Plans.plans import LIMITS, validate
from Core.native import group_request


def _id(prefix):
    return prefix+'-'+uuid.uuid4().hex


def _json(doc):
    return json.dumps(doc,ensure_ascii=False)


def _plan(db,key):
    row = db.execute('SELECT document FROM plans WHERE id=?',(key,)).fetchone()
    if not row:
        raise ValueError('Групата вече не съществува.')
    return dict(json.loads(row[0]),id=key)


def _new_plan(plans,db,doc):
    names = [r[0] for r in db.execute("SELECT json_extract(document,'$.name') FROM plans")]
    if len(names)>=500:
        raise ValueError('Достигнат е лимитът от 500 групи.')
    doc['name'] = group_request(plans.catalog.settings.core,unique=doc['name'],taken=names,planName=True)
    key,now = _id('plan'),time.time()
    db.execute('INSERT INTO plans VALUES(?,?,?,?)',(key,_json(doc),now,now))
    return key


def _reorder(db,key,before):
    order = [r[0] for r in db.execute("""SELECT p.id FROM plans p LEFT JOIN plan_order o ON p.id=o.plan
        ORDER BY o.position IS NULL DESC,o.position,p.updated DESC,p.id""")]
    if key not in order or (before and before not in order):
        raise ValueError('Обнови списъка на групите.')
    if key!=before:
        order.remove(key)
        order.insert(order.index(before) if before else len(order),key)
        db.executemany('INSERT OR REPLACE INTO plan_order VALUES(?,?)',[(k,i) for i,k in enumerate(order)])


def _copy_links(db,source,group,dest,new):
    db.execute("""INSERT INTO plan_items SELECT 'item-'||lower(hex(randomblob(16))),?,?,kind,ref,added
        FROM plan_items WHERE plan=? AND grp=?""",(dest,new,source,group))
    db.execute("""INSERT INTO plan_exclusions SELECT ?,?,kind,ref FROM plan_exclusions
        WHERE plan=? AND grp=?""",(dest,new,source,group))


def _duplicate(plans,db,source):
    doc = _plan(db,source)
    doc.pop('id')
    doc.pop('locked',None)
    nodes = plans._nodes(db,source)
    keys = {k:_id('group') for k in nodes}
    # Новото копие не стартира наблюдение на папки или повторни напомняния.
    if doc.get('type')=='auto':
        doc.update(type='work',end=dict(kind='never',value=None))
    doc.update(status='active',endedAt=None,materials=keys.get(doc.get('materials'),''))
    for t in doc.get('tasks',[]):
        t['remind'] = ''
    if doc.get('snapshotAt'):
        doc['fixed'] = True
    dest = _new_plan(plans,db,doc)
    _copy_links(db,source,'',dest,'')
    db.execute("""INSERT INTO project_links SELECT ?,source,ref,name,size,sha256
        FROM project_links WHERE plan=?""",(dest,source))
    if doc.get('snapshotAt'):
        db.executemany("""INSERT INTO plan_snapshot SELECT ?,?,kind,ref FROM plan_snapshot
            WHERE plan=? AND grp=?""",[(dest,new,source,old) for old,new in [('', ''),*keys.items()]])
    for pos,(key,node) in enumerate(nodes.items()):
        node['parent'] = keys.get(node.get('parent'),'')
        db.execute('INSERT INTO plan_groups VALUES(?,?,?,?)',(keys[key],dest,_json(node),pos))
        _copy_links(db,source,key,dest,keys[key])
    db.execute("""INSERT INTO plan_journal SELECT lower(hex(randomblob(16))),?,night,document,1,updated
        FROM plan_journal WHERE plan=?""",(dest,source))
    return dest


def _branch(plans,db,source,group,dest,parent,move):
    plans._editable(db,dest)
    original = plans._nodes(db,source)
    ids = plans._tree(original,branch=group,target=parent if source==dest else '')
    nodes = original if source==dest else plans._nodes(db,dest)
    if parent and parent not in nodes:
        raise ValueError('Целевата подгрупа не е намерена.')
    if move:
        plans._editable(db,source)
        if source==dest and original[group].get('parent','')==parent:
            return group
        if source!=dest:
            if _plan(db,source).get('materials') in ids or db.execute("""
                SELECT 1 FROM plan_automation a,json_each(a.document,'$.flow.blocks') b
                WHERE a.plan=? AND json_extract(b.value,'$.settings.group') IN (SELECT value FROM json_each(?))""",
                (source,_json(ids))).fetchone():
                raise ValueError('Клонът приема материали или участва в автоматизация. Използвай копиране.')
    if source!=dest and _plan(db,source).get('snapshotAt'):
        raise ValueError('Преди пренасяне освободи фиксираното съдържание.')
    if source!=dest and db.execute("""SELECT 1 FROM plan_items i JOIN plan_exclusions e
            ON e.plan=i.plan AND e.kind=i.kind AND e.ref=i.ref AND e.grp=''
            WHERE i.plan=? AND i.grp IN (SELECT value FROM json_each(?)) LIMIT 1""",(source,_json(ids))).fetchone():
        raise ValueError('Връзки в клона са изключени от целия проект. Прегледай изключенията преди пренасяне.')
    keys = {k:k if move else _id('group') for k in ids}
    for key in ids:
        node = dict(original[key])
        if key==group:
            node['parent'] = parent
            taken = [g['name'] for k,g in nodes.items() if g.get('parent','')==parent and k!=keys[key]]
            node['name'] = group_request(plans.catalog.settings.core,unique=node['name'],taken=taken)
        else:
            node['parent'] = keys[node['parent']]
        nodes[keys[key]] = node
    order = plans._tree(nodes)
    if move and source!=dest:
        # Запазваме членството в изходния проект за дневника и галерията му.
        db.execute("""INSERT OR IGNORE INTO plan_items
            SELECT 'item-'||lower(hex(randomblob(16))),plan,'',kind,ref,added FROM plan_items
            WHERE plan=? AND grp IN (SELECT value FROM json_each(?))""",(source,_json(ids)))
    for k in ids:
        if move:
            db.execute('UPDATE plan_groups SET plan=?,document=? WHERE plan=? AND id=?',
                       (dest,_json(nodes[k]),source,k))
            if source!=dest:
                for table in ('plan_items','plan_exclusions'):
                    db.execute(f'UPDATE {table} SET plan=? WHERE plan=? AND grp=?',(dest,source,k))
        else:
            db.execute('INSERT INTO plan_groups VALUES(?,?,?,?)',(keys[k],dest,_json(nodes[keys[k]]),0))
            _copy_links(db,source,k,dest,keys[k])
        if source!=dest and nodes[keys[k]]['kind']=='query':
            db.execute("""INSERT OR IGNORE INTO plan_exclusions SELECT ?,?,kind,ref
                FROM plan_exclusions WHERE plan=? AND grp=''""",(dest,keys[k],source))
    db.executemany('UPDATE plan_groups SET position=? WHERE plan=? AND id=?',
                   [(i,dest,g['id']) for i,g in enumerate(order,1)])
    if db.execute('SELECT count(*) FROM plan_items WHERE plan=?',(dest,)).fetchone()[0]>LIMITS['items']:
        raise ValueError('Надвишава се лимитът от 20 000 ръчни връзки.')
    if move and source!=dest:
        plans._touch(db,source)
    plans._touch(db,dest)
    return keys[group]


def _combine(plans,db,sources,name,split,refs):
    if not name.strip():
        raise ValueError('Въведи име на резултата.')
    links = {}
    for key,group in sources:
        plan = _plan(db,key)
        scope = plans._scope(plan,group,plans._nodes(db,key))
        for source,item,band in plans.catalog.search.group_links(db,scope,LIMITS['items']+1):
            links[source,item] = band
            if len(links)>LIMITS['items']:
                raise ValueError('Над 20 000 ръчни връзки. Избери по-малки групи.')
    if not links:
        raise ValueError('В избора няма достъпни файлове.')
    batches = {}
    chosen = set(plans._refs(refs)) if refs is not None else None
    if chosen is not None and not chosen.issubset(links):
        raise ValueError('Изборът се е променил. Обнови списъка.')
    for pair,band in links.items():
        suffix = ''
        if split:
            suffix = ('Избрани' if pair in chosen else 'Останали') if chosen is not None else (band or 'Без филтър')
        batches.setdefault(suffix,[]).append(pair)
    if split and not 2<=len(batches)<=40:
        raise ValueError('За разделяне са нужни от 2 до 40 непразни части.')
    created = []
    for suffix,pairs in batches.items():
        title = name.strip()+(' · '+suffix if split else '')
        doc = validate(dict(name=title,type='work',intake='manual'))
        dest = _new_plan(plans,db,doc)
        now = time.time()
        db.executemany('INSERT INTO plan_items VALUES(?,?,?,?,?,?)',
                       [(_id('item'),dest,'',s,i,now) for s,i in pairs])
        created.append(dest)
    return created


def organize(plans,action,sources,target,name,refs):
    sources = list(dict.fromkeys((p,g or '') for p,g in sources))
    if not sources or (action=='merge' and len(sources)<2) or (action!='merge' and len(sources)!=1):
        raise ValueError('Провери броя избрани групи.')
    source,group = sources[0]
    dest,parent = target or (None,'')
    with plans.store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        if action in ('merge','split'):
            created = _combine(plans,db,sources,name,action=='split',refs)
            result = dict(plan=created[0],created=created)
        elif action in ('move','copy') and group:
            branch = _branch(plans,db,source,group,dest,parent or '',action=='move')
            result = dict(plan=dest,group=branch)
        elif action=='copy':
            result = dict(plan=_duplicate(plans,db,source))
        elif action=='move' and not parent:
            _reorder(db,source,dest)
            result = dict(plan=source)
        else:
            raise ValueError('Основна група не може да стане подгрупа.')
    for key in dict.fromkeys([source,result['plan']]):
        plans.catalog.events.emit('plans.changed',id=key)
    return result
