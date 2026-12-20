"""Кошче за групи. Архивните файлове остават в каталога."""
import json
import time
import uuid
from Backend.Foundation.runtime import PLAN_TABLES as BASE_TABLES
from Core.native import group_request

PLAN_TABLES = (*BASE_TABLES,'project_links')
SUBGROUP_TABLES = ('plan_groups','plan_items','plan_exclusions')


def _check(plans,db,ident,action,confirmed):
    row = db.execute("""SELECT json_extract(document,'$.name'),json_extract(document,'$.locked')
                        FROM plans WHERE id=?""",(ident,)).fetchone()
    if not row:
        raise ValueError('Групата не е намерена.')
    busy = db.execute("""SELECT 1 FROM plan_automation WHERE plan=? AND
        (json_extract(state,'$.run') IS NOT NULL OR
         json_extract(state,'$.status') IN ('running','working','review','program','confirm','suspended'))""",(ident,)).fetchone()
    group_request(plans.catalog.settings.core,trash=dict(action=action,locked=bool(row[1]),
                  busy=bool(busy),confirmed=confirmed))
    return row[0]


def set_lock(plans,ident,locked,confirmed=False):
    if type(locked) is not bool:
        raise ValueError('Невалидно заключване.')
    with plans.store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        _check(plans,db,ident,'lock' if locked else 'unlock',confirmed)
        db.execute("UPDATE plans SET document=json_set(document,'$.locked',json(?)),updated=? WHERE id=?",
                   (json.dumps(locked),time.time(),ident))
    plans.catalog.events.emit('plans.changed',id=ident)


def recycle(plans,ident,confirmed,group=''):
    entry = uuid.uuid4().hex
    with plans.store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        title = _check(plans,db,ident,'trash',confirmed)
        if group:
            plans._editable(db,ident)
            nodes = plans._nodes(db,ident)
            if group not in nodes:
                raise ValueError('Подгрупата не е намерена.')
            if any(g.get('parent')==group for g in nodes.values()):
                raise ValueError('Първо премести или премахни вложените подгрупи.')
            if db.execute("""SELECT 1 FROM plan_automation a,json_each(a.document,'$.flow.blocks') b
                    WHERE a.plan=? AND json_extract(b.value,'$.settings.group')=?""",(ident,group)).fetchone():
                raise ValueError('Автоматизация използва подгрупата. Първо промени избора в нея.')
            if db.execute("SELECT 1 FROM plans WHERE id=? AND json_extract(document,'$.materials')=?",
                          (ident,group)).fetchone():
                raise ValueError('Първо смени подгрупата за материали.')
            title += ' › '+nodes[group]['name']
        db.execute('INSERT INTO plan_trash VALUES(?,?,?,?,?)',(entry,ident,group,title,time.time()))
        # Децата се прибират преди родителя заради ON DELETE CASCADE.
        for table in reversed(SUBGROUP_TABLES if group else PLAN_TABLES):
            where = 'id=?' if table=='plans' else 'plan=?'
            args = [ident]
            if group:
                where += ' AND id=?' if table=='plan_groups' else ' AND grp=?'
                args.append(group)
            db.execute(f'INSERT INTO bin_{table} SELECT ?,t.* FROM {table} t WHERE {where}',[entry,*args])
            db.execute(f'DELETE FROM {table} WHERE {where}',args)
        if group:
            plans._touch(db,ident)
    plans.catalog.events.emit('plans.changed',id=ident)
    return dict(deleted=True,entry=entry)


def entries(plans):
    with plans.store.db() as db:
        return [dict(row) for row in db.execute('SELECT * FROM plan_trash ORDER BY created DESC')]


def finish(plans,entry,purge=False,confirmed=False):
    with plans.store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT plan,grp FROM plan_trash WHERE entry=?',(entry,)).fetchone()
        if not row:
            raise ValueError('Записът не е намерен в кошчето.')
        ident,group = row
        core = plans.catalog.settings.core
        conflict = db.execute('SELECT 1 FROM plan_groups WHERE id=?' if group else 'SELECT 1 FROM plans WHERE id=?',
                              (group or ident,)).fetchone()
        group_request(core,trash=dict(action='purge' if purge else 'restore',state='trashed',
                      confirmed=confirmed,conflict=bool(conflict)))
        if purge and not group and db.execute("SELECT 1 FROM plan_trash WHERE plan=? AND grp!=''",(ident,)).fetchone():
            raise ValueError('В кошчето има отделни подгрупи. Възстанови групата или първо прегледай и изтрий подгрупите.')
        if not purge:
            if group:
                plans._editable(db,ident)
                if db.execute("""SELECT 1 FROM plan_automation WHERE plan=? AND
                    (json_extract(state,'$.run') IS NOT NULL OR
                     json_extract(state,'$.status') IN ('running','working','review','program','confirm','suspended'))""",(ident,)).fetchone():
                    raise ValueError('Първо приключи или спри текущата автоматизация.')
            elif db.execute('SELECT count(*) FROM plans').fetchone()[0]>=500:
                raise ValueError('Достигнат е лимитът от 500 групи.')
            for table in SUBGROUP_TABLES if group else PLAN_TABLES:
                columns = ','.join(r[1] for r in db.execute(f'PRAGMA table_info(bin_{table})') if r[1]!='entry')
                db.execute(f'INSERT INTO {table}({columns}) SELECT {columns} FROM bin_{table} WHERE entry=?',(entry,))
            if group:
                nodes = plans._nodes(db,ident)
                plans._tree(nodes,edit=group,checkName=True)
                if db.execute('SELECT count(*) FROM plan_items WHERE plan=?',(ident,)).fetchone()[0]>20000:
                    raise ValueError('Надвишава се лимитът от 20 000 ръчни връзки.')
            else:
                # Възстановяването не трябва да стартира автоматично външни програми.
                db.execute("""UPDATE plan_automation SET document=json_set(document,'$.enabled',json('false')),
                    state=json_set(state,'$.status','off','$.runNow',json('false')) WHERE plan=?""",(ident,))
            plans._touch(db,ident)
        for table in SUBGROUP_TABLES if group else PLAN_TABLES:
            db.execute(f'DELETE FROM bin_{table} WHERE entry=?',(entry,))
        db.execute('DELETE FROM plan_trash WHERE entry=?',(entry,))
    plans.catalog.events.emit('plans.changed',id=ident)
    return dict(id=ident,restored=not purge)
