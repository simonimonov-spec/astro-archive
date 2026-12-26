"""Plans: projects for one or more observed objects.

A plan names its target objects; everything the archive database knows about
those objects (frames, stacks, images and materials) belongs to the plan
automatically. Files can also be added by hand, sorted into the plan's own
groups, imported straight into the plan and handed over to other programs.
Plans never move or delete archive files.
"""
from __future__ import annotations
import csv, io, json, os, re, shutil, tempfile, time, uuid
from datetime import date, datetime
from math import isfinite
from pathlib import Path
from Backend.Archive import assets as asset_model
from Backend.Archive.search import validate_filters
from Backend.Fits.images import IMAGES, component
from Backend.Foundation.runtime import digest, stream_digest
from Backend.Plans import trash
from Core.native import group_request

STATUSES = ('active', 'paused', 'done')
SOURCES = ('files', 'assets')
LIMITS = dict(name=80, description=600, notes=4000, targets=20, goals=12, groups=40, items=20000, shown=500, tasks=200, charts=12)
# Beta 1.3 UI: project types. "simple" collects and shows; "work" adds goals, tasks and charts;
# "auto" adds automation, automatic or manual intake and an optional end.
TYPES = ('simple', 'work', 'auto')
METRICS = ('exposure', 'frames', 'files')
SPLITS = ('filter', 'night', 'telescope', 'category', 'object', 'archive')
ENDS = ('never', 'goals', 'date', 'frames', 'hours')


def _text(value, limit, field):
    value = str(value or '').strip()
    if len(value) > limit:
        raise ValueError(f'Полето „{field}“ е твърде дълго.')
    return value


def _goal(goal):
    if not isinstance(goal, dict):
        raise ValueError('Невалидна цел.')
    label = _text(goal.get('filter'),24,'Филтър')
    if 'frames' in goal:
        amount = goal['frames']
        if type(amount) is not int or not 1<=amount<=10000000 or 'hours' in goal:
            raise ValueError('Целта трябва да е от 1 до 10 000 000 цели кадъра.')
        return dict(filter=label,frames=amount)
    try:
        hours = float(goal.get('hours'))
    except (TypeError, ValueError):
        raise ValueError('Целта трябва да е в часове.') from None
    if not 0 < hours <= 10000:
        raise ValueError('Целта трябва да е между 0 и 10000 часа.')
    return dict(filter=label, hours=hours)


def _moment(value):
    if not value:
        return ''
    try:
        return datetime.strptime(value,'%Y-%m-%dT%H:%M').isoformat(timespec='minutes')
    except (TypeError,ValueError):
        raise ValueError('Невалидна дата или час на задачата.') from None


def validate(document):
    if not isinstance(document, dict):
        raise ValueError('Невалиден план.')
    name = _text(document.get('name'), LIMITS['name'], 'Име')
    if not name:
        raise ValueError('Дай име на плана.')
    targets = document.get('targets') or []
    if not isinstance(targets, list) or len(targets) > LIMITS['targets']:
        raise ValueError('Най-много 20 обекта в план.')
    targets = list(dict.fromkeys(t for t in (_text(t, 80, 'Обект') for t in targets) if t))
    goals = document.get('goals') or []
    if not isinstance(goals, list) or len(goals) > LIMITS['goals']:
        raise ValueError('Най-много 12 цели в план.')
    clean_goals = [_goal(goal) for goal in goals]
    policy = document.get('framePolicy','usable')
    if policy not in ('usable','approved','review'):
        raise ValueError('Невалиден избор на кадри за целите.')
    status = document.get('status') or 'active'
    if status not in STATUSES:
        raise ValueError('Непознато състояние на плана.')
    kind = document.get('type') or 'work'  # plans made before the types are work plans
    if kind not in TYPES:
        raise ValueError('Непознат вид проект.')
    shown = document.get('shown') or []
    if not isinstance(shown, list) or len(shown) > LIMITS['shown']:
        raise ValueError('Най-много 500 показани файла.')
    shown = [dict(source=s, id=i) for s, i in Plans._refs(shown)]
    tasks = document.get('tasks') or []
    if not isinstance(tasks, list) or len(tasks) > LIMITS['tasks']:
        raise ValueError('Най-много 200 задачи.')
    clean_tasks = []
    for task in tasks:
        if not isinstance(task, dict) or not _text(task.get('text'), 200, 'Задача'):
            raise ValueError('Задачата трябва да има текст.')
        priority = task.get('priority','normal')
        deps = task.get('depends',[])
        if priority not in ('low','normal','high','urgent') or not isinstance(deps,list) or len(deps)>200:
            raise ValueError('Невалиден приоритет или зависимости.')
        due,remind = _moment(task.get('due')),_moment(task.get('remind'))
        if due and remind>due:
            raise ValueError('Напомнянето трябва да е преди или в часа на срока.')
        rule = task.get('rule')
        if rule is not None:
            rule = dict(goals=True) if rule=={'goals':True} else _goal(rule)
        clean_tasks.append(dict(id=_text(task.get('id') or 'task-' + uuid.uuid4().hex,60,'Задача'),
            text=_text(task['text'],200,'Задача'),done=rule is None and task.get('done') is True,
            priority=priority,due=due,remind=remind,rule=rule,parent=_text(task.get('parent'),60,'Родител'),
            depends=list(dict.fromkeys(_text(k,60,'Зависимост') for k in deps))))
    charts = document.get('charts') or []
    if not isinstance(charts, list) or len(charts) > LIMITS['charts']:
        raise ValueError('Най-много 12 диаграми.')
    clean_charts = []
    for chart in charts:
        if not isinstance(chart, dict) or chart.get('metric') not in METRICS or chart.get('split') not in SPLITS or chart.get('kind', 'bar') not in ('bar', 'line'):
            raise ValueError('Невалидна диаграма.')
        limit = chart.get('limit',60)
        color = chart.get('color','#70bfff')
        cumulative = chart.get('cumulative',False)
        if type(limit) is not int or not 1<=limit<=240:
            raise ValueError('Избери от 1 до 240 точки.')
        if not isinstance(color,str) or not re.fullmatch('#[0-9a-fA-F]{6}',color):
            raise ValueError('Невалиден цвят на диаграмата.')
        if type(cumulative) is not bool or (cumulative and chart['split']!='night'):
            raise ValueError('Натрупването е достъпно при разбивка по нощи.')
        chart_id = _text(chart.get('id') or 'chart-'+uuid.uuid4().hex,60,'Диаграма')
        if not chart_id or any(c['id']==chart_id for c in clean_charts):
            raise ValueError('Невалиден или повтарящ се идентификатор на диаграма.')
        clean_charts.append(dict(id=chart_id,metric=chart['metric'],split=chart['split'],
                                 limit=limit,color=color,cumulative=cumulative,
                                 kind=chart.get('kind', 'bar'), title=_text(chart.get('title'), 60, 'Заглавие'), shown=chart.get('shown') is True))
    intake = document.get('intake') or 'auto'
    if intake not in ('auto', 'manual', 'new'):
        raise ValueError('Непознат начин на внасяне в проекта.')
    end = document.get('end') or {}
    end_kind = end.get('kind') if isinstance(end, dict) else None
    end_kind = end_kind or 'never'
    if end_kind not in ENDS:
        raise ValueError('Непознат край на проекта.')
    end_value = None
    if end_kind == 'date':
        end_value = _text(end.get('value'), 10, 'Дата')
        try:
            date.fromisoformat(end_value)
        except ValueError:
            raise ValueError('Невалидна крайна дата.') from None
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', end_value):
            raise ValueError('Датата е във вид ГГГГ-ММ-ДД.')
    elif end_kind in ('frames', 'hours'):
        try:
            end_value = float(end.get('value'))
        except (TypeError, ValueError):
            raise ValueError('Краят трябва да е число.') from None
        if not 0 < end_value <= 1_000_000:
            raise ValueError('Краят трябва да е положително число.')
        if end_kind=='frames' and not end_value.is_integer():
            raise ValueError('Броят кадри трябва да е цяло число.')
    ended = document.get('endedAt')
    return dict(name=name, description=_text(document.get('description'), LIMITS['description'], 'Описание'),
                targets=targets, goals=clean_goals, framePolicy=policy, status=status, notes=_text(document.get('notes'), LIMITS['notes'], 'Бележки'),
                type=kind, shown=shown, tasks=clean_tasks, charts=clean_charts, intake=intake,
                intakeSince=document.get('intakeSince') if intake=='new' else None,
                end=dict(kind=end_kind, value=end_value), endedAt=float(ended) if isinstance(ended, (int, float)) and end_kind != 'never' else None,
                # Beta 1.3 UI: the manual group that everything imported into the project goes to.
                materials=_text(document.get('materials'), 60, 'Група материали'))


class Plans:
    def __init__(self, catalog, workflow=None):
        self.catalog, self.workflow = catalog, workflow
        self.store = catalog.store
        from Backend.Plans.projects import Projects
        self.projects = Projects(self)

    # Plans -----------------------------------------------------------------------------
    def list(self):
        with self.store.db() as db:
            rows = db.execute("""SELECT p.* FROM plans p LEFT JOIN plan_order o ON p.id=o.plan
                ORDER BY o.position IS NULL DESC,o.position,p.updated DESC,p.id""").fetchall()
        result = []
        for row in rows:
            plan = dict(json.loads(row['document']), id=row['id'], created=row['created'], updated=row['updated'])
            plan.setdefault('type', 'work')
            scope = self._scope(plan)
            found = self.catalog.search.search(scope, limit=1)
            with self.store.db() as db:
                stats = self._progress(db,plan,scope)
            plan['files'] = found['total']
            plan['exposure'] = stats['exposure']
            plan['progress'] = stats['progress']
            result.append(plan)
        return dict(plans=result)

    @staticmethod
    def _editable(db,plan):
        row = db.execute("SELECT json_extract(document,'$.snapshotAt'),json_extract(document,'$.status'),json_extract(document,'$.locked') FROM plans WHERE id=?",(plan,)).fetchone()
        if not row:
            raise ValueError('Групата не е намерена.')
        if row[2]:
            raise ValueError('Групата е заключена.')
        if row[0] or row[1] in ('done','paused'):
            raise ValueError('Съдържанието е фиксирано. Активирай групата и освободи съдържанието преди промяна.')

    def automation_group(self,plan):
        with self.store.db() as db:
            row=db.execute("""SELECT json_extract(document,'$.status'),json_extract(document,'$.locked'),
                json_extract(document,'$.snapshotAt') FROM plans WHERE id=?""",(plan,)).fetchone()
        return dict(status=row[0],locked=bool(row[1]),snapshotAt=row[2]) if row else dict(status='missing')

    def accepting(self,plan):
        return group_request(self.catalog.settings.core,accepts=self.automation_group(plan))

    def _transition(self, db, ident, old, clean, now, overview=None):
        state = dict(previous=old.get('status','active'), status=clean['status'],
                     fixed=clean.get('fixed',False), type=clean['type'])
        if overview is not None:
            state.update(end=clean['end'],frames=overview['frameCount'],seconds=overview['exposure'],
                         goals=overview['goals'],today=date.today().isoformat())
        result = group_request(self.catalog.settings.core,lifecycle=state)
        if overview is not None and not result['automatic']:
            return False
        if result['reopened'] and clean['end']==old.get('end'):
            clean['end'] = dict(kind='never',value=None)
        clean['status'] = result['status']
        clean['endedAt'] = (old.get('endedAt') or now) if clean['status']=='done' else None
        clean['snapshotAt'] = old.get('snapshotAt')
        if result['snapshot'] and not clean['snapshotAt']:
            if db.execute("""SELECT 1 FROM plan_automation WHERE plan=?
                AND (json_extract(state,'$.run') IS NOT NULL OR
                     json_extract(state,'$.status') IN ('running','working','review','program','confirm','suspended'))""",(ident,)).fetchone():
                if overview is not None:
                    return False
                raise ValueError('Първо приключи или спри текущата автоматизация.')
            source = dict(clean,id=ident,endedAt=old.get('endedAt'))
            nodes = self._nodes(db,ident)
            for group in ['',*nodes]:
                self.catalog.search.snapshot(db,ident,group,self._scope(source,group,nodes))
            clean['snapshotAt'] = now
        elif not result['snapshot'] and clean['snapshotAt']:
            db.execute('DELETE FROM plan_snapshot WHERE plan=?',(ident,))
            clean['snapshotAt'] = None
        return True

    def save(self, document):
        ident = str(document.get('id') or '') if isinstance(document,dict) else ''
        with self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            old = {}
            if ident:
                row = db.execute('SELECT document FROM plans WHERE id=?',(ident,)).fetchone()
                if not row:
                    raise ValueError('Планът не е намерен.')
                old = json.loads(row[0])
                if old.get('locked'):
                    raise ValueError('Групата е заключена.')
                if 'expectedTasks' in document and document['expectedTasks']!=old.get('tasks',[]):
                    raise ValueError('Задачите са променени в друг прозорец. Отвори групата отново.')
                document = dict(old,**document)
            clean = validate(document)
            if clean['tasks']:
                states = group_request(self.catalog.settings.core,progress=dict(goals=[],tasks=clean['tasks']))['taskStates']
                for task in clean['tasks']:
                    if states[task['id']]['parent']:
                        task['done'] = False
            now = time.time()
            clean['fixed'] = document.get('fixed',False)
            if type(clean['fixed']) is not bool:
                raise ValueError('Невалидно фиксиране на групата.')
            if clean['intake']=='new':
                clean['intakeSince'] = (old.get('intakeSince') if old.get('intake')=='new' else None) or now
            clean.update(group_request(self.catalog.settings.core,
                         plan={k:clean[k] for k in ('name','type','status')}))
            if clean['materials'] and not db.execute(
                    "SELECT 1 FROM plan_groups WHERE plan=? AND id=? AND json_extract(document,'$.kind')='manual'",
                    (ident,clean['materials'])).fetchone():
                raise ValueError('Избери съществуваща ръчна подгрупа за материалите.')
            creating = not ident
            if creating:
                if db.execute('SELECT count(*) FROM plans').fetchone()[0] >= 500:
                    raise ValueError('Твърде много планове.')
                ident = 'plan-' + uuid.uuid4().hex
            self._transition(db,ident,old,clean,now)
            raw = json.dumps(clean,ensure_ascii=False)
            if creating:
                db.execute('INSERT INTO plans VALUES(?,?,?,?)',(ident,raw,now,now))
            else:
                db.execute('UPDATE plans SET document=?,updated=? WHERE id=?',(raw,now,ident))
            before = {t['id']:t['remind'] for t in old.get('tasks',[]) if t.get('remind')}
            after = {t['id']:t['remind'] for t in clean['tasks'] if t['remind']}
            for key in before.keys()-after.keys():
                db.execute('DELETE FROM plan_reminders WHERE plan=? AND task=?',(ident,key))
            for key,moment in after.items():
                if before.get(key)!=moment:
                    db.execute('INSERT OR REPLACE INTO plan_reminders VALUES(?,?,?)',(ident,key,moment))
        self.catalog.events.emit('plans.changed',id=ident)
        return self.get(ident)

    def delete(self,ident,confirmed=False):
        return trash.recycle(self,ident,confirmed)

    def set_lock(self,ident,locked,confirmed=False):
        return trash.set_lock(self,ident,locked,confirmed)

    def trash_list(self):
        return trash.entries(self)

    def restore(self,entry):
        return trash.finish(self,entry)

    def purge(self,entry,confirmed=False):
        return trash.finish(self,entry,purge=True,confirmed=confirmed)

    def _load(self, ident):
        with self.store.db() as db:
            row = db.execute('SELECT * FROM plans WHERE id=?', (str(ident),)).fetchone()
        if not row:
            raise ValueError('Планът не е намерен.')
        document = json.loads(row['document'])
        if 'type' not in document:  # older plans: fill the new fields with their defaults
            document = validate(dict(document, type='work'))
        return dict(document, id=row['id'], created=row['created'], updated=row['updated'])

    def get(self, ident):
        self.check_end(ident)
        return self._overview(ident)

    def _progress(self,db,plan,scope,details=False):
        policy = plan.get('framePolicy','usable')
        totals = self.catalog.search.observation_stats(db,scope,policy)
        seconds = sum(r['exposure'] for r in totals)
        count = sum(r['count'] for r in totals)
        goals = plan.get('goals',[])
        tasks = plan.get('tasks',[])
        needed = {g['filter'] for g in goals if g['filter']}
        needed.update(t['rule']['filter'] for t in tasks if (t.get('rule') or {}).get('filter'))
        filters = {r['value']:dict(seconds=r['exposure'],frames=r['count'])
                   for r in totals if r['value'] in needed}
        result = group_request(self.catalog.settings.core,progress=dict(
            goals=goals,filters=filters,total=dict(seconds=seconds,frames=count),
            tasks=tasks))
        if plan['type']=='simple' and not goals:
            result['progress']=None
        result.update(frameCount=count,exposure=seconds)
        if details:
            nights = self.catalog.search.observation_stats(db,scope,policy,'night',limit=60)
            result.update(filters=totals[:500],filterCount=len(totals),
                          missingExposure=sum(r['missing'] for r in totals),
                          nights=nights,nightCount=nights[0]['total'] if nights else 0)
        return result

    def _overview(self, ident):
        plan = self._load(ident)
        scope = self._scope(plan)
        search = self.catalog.search
        categories = search.search(scope, limit=1, group='category')['groups']
        with self.store.db() as db:
            db.execute('BEGIN')
            stats = self._progress(db,plan,scope,details=True)
        gallery = self.materials(plan,plan['shown'])
        plan.update(groups=self.groups(ident), overview=dict(
            stats,categories=categories,
            files=sum(g['count'] for g in categories), bytes=sum(g['bytes'] for g in categories),
            charts=[self._chart(scope,chart,plan.get('framePolicy','usable')) for chart in plan['charts']],
            gallery=gallery))
        return plan

    def materials(self,plan,refs):
        """Resolve links within this group only. Preserve order and missing references."""
        keys = self._refs(refs)
        if not keys:
            return []
        scope = dict(self._scope(plan),ids=[i for _,i in keys])
        rows = self.catalog.search.search(scope,limit=2*len(keys))['rows']
        found = {(r['source'],r['id']):r for r in rows}
        return [found.get((s,i),dict(source=s,id=i,name='Недостъпен материал',missing=True)) for s,i in keys]

    def journal(self,ident,query='',offset=0):
        args = [ident]
        where = 'plan=?'
        if query.strip():
            where += " AND instr(lower_bg(night||' '||json_extract(document,'$.title')||' '||json_extract(document,'$.body')),?)>0"
            args.append(query.strip().casefold())
        with self.store.db() as db:
            if len(args)>1:
                db.create_function('lower_bg',1,str.casefold)
            rows = db.execute(f"""SELECT id,night,revision,json_extract(document,'$.title') AS title,
                json_array_length(document,'$.attachments') AS count FROM plan_journal WHERE {where}
                ORDER BY night DESC,updated DESC,id LIMIT 51 OFFSET ?""",[*args,max(0,int(offset))]).fetchall()
        return dict(rows=[dict(r) for r in rows[:50]],more=len(rows)>50)

    def journal_entry(self,ident,key):
        with self.store.db() as db:
            row = db.execute('SELECT * FROM plan_journal WHERE plan=? AND id=?',(ident,key)).fetchone()
        if not row:
            raise ValueError('Записът не е намерен.')
        return dict(json.loads(row['document']),id=key,night=row['night'],revision=row['revision'])

    def save_entry(self,ident,entry):
        night = date.fromisoformat(entry['night']).isoformat()
        clean = group_request(self.catalog.settings.core,journal=dict(title=entry.get('title'),
            body=entry.get('body',''),attachments=entry.get('attachments',[])))
        key = entry.get('id')
        previous = self.journal_entry(ident,key) if key else {}
        added = [r for r in clean['attachments'] if r not in previous.get('attachments',[])]
        if added:
            self.selection(ident,added)
        raw = json.dumps(clean,ensure_ascii=False)
        with self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            self._editable(db,ident)
            if key:
                if not db.execute("""UPDATE plan_journal SET night=?,document=?,revision=revision+1,updated=?
                        WHERE plan=? AND id=? AND revision=?""",
                        (night,raw,time.time(),ident,key,entry.get('revision'))).rowcount:
                    raise ValueError('Записът е променен. Отвори го отново.')
            else:
                key = uuid.uuid4().hex
                db.execute('INSERT INTO plan_journal VALUES(?,?,?,?,1,?)',(key,ident,night,raw,time.time()))
            self._touch(db,ident)
        self.catalog.events.emit('plans.changed',id=ident)
        return key

    def delete_entry(self,ident,key,revision):
        with self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            self._editable(db,ident)
            if not db.execute('DELETE FROM plan_journal WHERE plan=? AND id=? AND revision=?',
                              (ident,key,revision)).rowcount:
                raise ValueError('Записът е променен или премахнат.')
            self._touch(db,ident)
        self.catalog.events.emit('plans.changed',id=ident)

    def statistics(self,ident,split='filter',offset=0,group=None):
        plan = self._load(ident)
        scope = self._scope(plan,group)
        offset = max(0,int(offset))
        with self.store.db() as db:
            rows = self.catalog.search.observation_stats(db,scope,plan.get('framePolicy','usable'),
                                                         split,limit=100,offset=offset)
        return dict(rows=rows,offset=offset,total=rows[0]['total'] if rows else 0)

    def _chart(self, scope, chart, policy):
        """Values of one chart: hours or frames of the frames, or all files, split by a field."""
        with self.store.db() as db:
            groups = self.catalog.search.observation_stats(db,scope,policy,chart['split'],chart['metric'],chart.get('limit',60))
        points = group_request(self.catalog.settings.core,chart=dict(rows=groups,metric=chart['metric'],
                               split=chart['split'],cumulative=chart.get('cumulative',False)))
        return dict(chart,points=points,total=groups[0]['total'] if groups else 0)

    def chart_files(self,ident,chart_id,key,offset=0):
        plan = self._load(ident)
        chart = next((c for c in plan['charts'] if c['id']==chart_id),None)
        if not chart:
            raise ValueError('Диаграмата е премахната.')
        scope = self._scope(plan)
        scope['chartBucket'] = (chart['split'],key)
        if chart['metric']!='files':
            scope['framePolicy'] = plan.get('framePolicy','usable')
        return self.catalog.search.search(scope,[['night','desc'],['name','asc']],100,offset)

    def export_statistics(self,ident,path,split='filter',group=None):
        """Извежда цялата разбивка от една заявка, без ограничението на таблицата."""
        plan = self._load(ident)
        scope = self._scope(plan,group)
        policy = plan.get('framePolicy','usable')
        path = Path(path)
        fmt = path.suffix.lower()
        if fmt not in ('.csv','.json'):
            raise ValueError('Избери CSV или JSON.')
        count = 0
        temp = None
        try:
            with tempfile.NamedTemporaryFile(mode='w',dir=path.parent,delete=False,newline='',
                    encoding='utf-8-sig' if fmt=='.csv' else 'utf-8') as out:
                temp = Path(out.name)
                if fmt=='.csv':
                    writer = csv.writer(out,delimiter=';')
                    writer.writerow([split,'frames','nights','exposure_seconds','mean_seconds','missing_exposure','bytes'])
                else:
                    meta = dict(plan=plan['name'],groupId=group,split=split,framePolicy=policy)
                    out.write(json.dumps(meta,ensure_ascii=False)[:-1]+', "rows": [')
                with self.store.db() as db:
                    for row in self.catalog.search.observation_rows(db,scope,policy,split):
                        valid = row['count']-row['missing']
                        mean = row['exposure']/valid if valid else None
                        if fmt=='.csv':
                            label = str(row['value'])
                            if label.lstrip().startswith(('=','+','-','@')):
                                label = "'"+label
                            writer.writerow([label,row['count'],row['nights'],row['exposure'],mean,row['missing'],row['bytes']])
                        else:
                            if count:
                                out.write(',')
                            row.pop('total')
                            row['meanSeconds'] = mean
                            json.dump(row,out,ensure_ascii=False,allow_nan=False)
                        count += 1
                if fmt=='.json':
                    out.write(']}')
                out.flush()
                os.fsync(out.fileno())
            os.replace(temp,path)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)
        return count

    def remind_tasks(self):
        now = datetime.now().isoformat(timespec='minutes')
        with self.store.db() as db:
            ids = [r[0] for r in db.execute("""SELECT DISTINCT r.plan FROM plan_reminders r
                JOIN plans p ON p.id=r.plan WHERE r.moment<=?
                AND json_extract(p.document,'$.status')='active'
                AND json_extract(p.document,'$.snapshotAt') IS NULL""",(now,))]
        for ident in ids:
            try:
                plan = self._load(ident)
            except ValueError:
                continue
            with self.store.db() as db:
                states = self._progress(db,plan,self._scope(plan))['taskStates']
                messages = []
                for task in plan['tasks']:
                    if not task.get('remind') or task['remind']>now:
                        continue
                    claimed = db.execute("""DELETE FROM plan_reminders WHERE plan=? AND task=? AND moment=?
                        AND EXISTS(SELECT 1 FROM plans WHERE id=? AND updated=?)""",
                        (ident,task['id'],task['remind'],ident,plan['updated'])).rowcount
                    if claimed and not states[task['id']]['done']:
                        messages.append(task)
            for task in messages:
                due = ' · срок '+task['due'].replace('T',' ') if task.get('due') else ''
                self.catalog.events.emit('plans.notify',id=ident,task=task['id'],
                    text=f"{plan['name']} · {task['text']}{due}",
                    kind='warning' if task['priority'] in ('high','urgent') else 'notice')

    def check_end(self, ident):
        """Whether a finite project has ended (it gets ``endedAt``: later frames no longer join it)."""
        plan = self._load(ident)
        if plan['status']=='done':
            return True
        if plan.get('locked') or plan['type']!='auto' or plan['status']!='active' or plan.get('fixed') or plan['end']['kind']=='never':
            return False
        with self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT document FROM plans WHERE id=? AND updated=?',(ident,plan['updated'])).fetchone()
            if not row:
                return False
            old = json.loads(row[0])
            clean = dict(old)
            overview = (dict(frameCount=0,exposure=0,goals=[]) if plan['end']['kind']=='date'
                        else self._progress(db,plan,self._scope(plan)))
            now = time.time()
            if not self._transition(db,ident,old,clean,now,overview):
                return False
            db.execute('UPDATE plans SET document=?,updated=? WHERE id=?',(json.dumps(clean,ensure_ascii=False),now,ident))
        self.catalog.events.emit('plans.changed',id=ident)
        self.catalog.events.emit('plans.notify',id=ident,kind='notice',text=f'Групата „{plan["name"]}“ приключи автоматично.')
        return True

    # Groups and items -------------------------------------------------------------------
    @staticmethod
    def _nodes(db, plan):
        rows = db.execute('SELECT id, document FROM plan_groups WHERE plan=? ORDER BY position,rowid',(plan,))
        return {ident:json.loads(doc) for ident,doc in rows}

    def _tree(self, nodes, **edit):
        groups = [dict(id=i,name=g['name'],kind=g['kind'],parent=g.get('parent','')) for i,g in nodes.items()]
        return group_request(self.catalog.settings.core,groups=groups,**edit)

    def groups(self, plan):
        with self.store.db() as db:
            db.execute('BEGIN')
            nodes = self._nodes(db,plan)
            counts = dict(db.execute("""SELECT i.grp,count(*) FROM plan_items i
                WHERE i.plan=? AND NOT EXISTS (SELECT 1 FROM plan_exclusions e
                 WHERE e.plan=i.plan AND e.grp IN ('',i.grp) AND e.kind=i.kind AND e.ref=i.ref)
                GROUP BY i.grp""",(plan,)))
            if db.execute("SELECT 1 FROM plans WHERE id=? AND json_extract(document,'$.snapshotAt') IS NOT NULL",(plan,)).fetchone():
                counts = dict(db.execute('SELECT grp,count(*) FROM plan_snapshot WHERE plan=? GROUP BY grp',(plan,)))
        result = []
        for info in self._tree(nodes):
            group = dict(nodes[info['id']],**info)
            group.setdefault('parent','')
            if group['kind']=='manual':
                group['count'] = counts.get(group['id'],0)
            result.append(group)
        return result

    def organize(self,action,sources,target=None,name='',refs=None):
        from Backend.Plans.group_ops import organize
        return organize(self,action,sources,target,name,refs)

    def results_group(self, plan, name='Резултати'):
        """The project's manual group for results (made when missing); its id, or None."""
        found = next((g for g in self.groups(plan) if not g['parent'] and g['kind'] == 'manual' and g['name'] == name), None)
        try:
            return (found or self.save_group(plan, dict(name=name, kind='manual')))['id']
        except ValueError:
            return None

    def save_group(self, plan, group):
        if not isinstance(group,dict):
            raise ValueError('Невалидна подгрупа.')
        ident = str(group.get('id') or '')
        shift = group.get('shift',0)
        if type(shift) is not int or shift not in (-1,0,1):
            raise ValueError('Невалидно преместване.')
        with self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            self._editable(db,plan)
            nodes = self._nodes(db,plan)
            if ident and ident not in nodes:
                raise ValueError('Подгрупата не е намерена.')
            old = nodes.get(ident,{})
            parent = group.get('parent',old.get('parent',''))
            name = _text(group.get('name',old.get('name')),60,'Име на подгрупата')
            kind = group.get('kind',old.get('kind','manual'))
            if old and old['kind'] != kind:
                raise ValueError('Създай нова подгрупа за другия вид.')
            filters = group.get('filters',old.get('filters',{}))
            if not isinstance(filters,dict):
                raise ValueError('Невалиден филтър на групата.')
            allowed = {'category','filter','night','nightFrom','nightTo','telescope','kind','text','tag','exposureMin','exposureMax'}
            if set(filters)-allowed:
                raise ValueError('Непознато условие на подгрупата.')
            filters = {k:v for k,v in filters.items() if v not in (None,'',[])} if kind=='query' else {}
            if filters != old.get('filters',{}) and filters:
                self._validate_conditions(filters)
            ident = ident or 'group-'+uuid.uuid4().hex
            mode = group.get('match',old.get('match','all'))
            if mode not in ('all','any'):
                raise ValueError('Избери всички условия или поне едно.')
            doc = dict(old,name=name,kind=kind,filters=filters,parent=parent,match=mode)
            nodes[ident] = doc
            changed = name!=old.get('name') or parent!=old.get('parent','')
            order = self._tree(nodes,edit=ident,shift=shift,checkName=changed)
            raw = json.dumps(doc,ensure_ascii=False)
            if old:
                db.execute('UPDATE plan_groups SET document=? WHERE id=? AND plan=?',(raw,ident,plan))
            else:
                db.execute('INSERT INTO plan_groups VALUES(?,?,?,?)',(ident,plan,raw,0))
            db.executemany('UPDATE plan_groups SET position=? WHERE plan=? AND id=? AND position!=?',
                           [(n,plan,item['id'],n) for n,item in enumerate(order,1)])
            self._touch(db,plan)
        self.catalog.events.emit('plans.changed',id=plan,groupId=ident)
        return dict(doc,**next(item for item in order if item['id']==ident))

    @staticmethod
    def _validate_conditions(filters):
        for field in ('night','nightFrom','nightTo'):
            if field in filters:
                try:
                    if date.fromisoformat(filters[field]).isoformat()!=filters[field]:
                        raise ValueError()
                except (TypeError,ValueError):
                    raise ValueError('Въведи валидна нощ във формат ГГГГ-ММ-ДД.') from None
        if filters.get('nightFrom','') > filters.get('nightTo','9999-12-31'):
            raise ValueError('Началната нощ е след крайната.')
        try:
            low = float(filters.get('exposureMin',0))
            high = float(filters.get('exposureMax',low))
            if not (isfinite(low) and isfinite(high) and 0<=low<=high):
                raise ValueError()
        except (ValueError,TypeError,OverflowError):
            raise ValueError('Невалидни граници за експозицията.') from None
        if 'category' in filters:
            values = filters['category']
            if isinstance(values,str):
                values = [values]
            if not isinstance(values,list) or len(values)>20 or not all(isinstance(v,str) for v in values):
                raise ValueError('Невалидни видове файлове.')
            filters['category'] = values
        validate_filters(filters)

    def delete_group(self,plan,group):
        if not group:
            raise ValueError('Избери подгрупа.')
        return trash.recycle(self,plan,True,group)

    @staticmethod
    def _membership(db, plan, group, refs, present):
        # Подбираме само променените връзки под същата транзакция като записа.
        db.execute('BEGIN IMMEDIATE')
        Plans._editable(db,plan)
        rows = db.execute('''SELECT p.kind,p.ref FROM json_each(?) r
            JOIN plan_items p ON p.plan=? AND p.grp=?
            AND p.kind=json_extract(r.value,'$[0]') AND p.ref=json_extract(r.value,'$[1]')''',
            (json.dumps(refs),plan,group))
        existing = {tuple(row) for row in rows}
        return [ref for ref in refs if (ref in existing)==present]

    def add_items(self, plan, refs, group='', *, changes=None):
        self._load(plan)
        group = str(group or '')
        refs = self._refs(refs)
        with self.store.db() as db:
            refs = self._membership(db,plan,group,refs,False)
            if group and not db.execute("SELECT 1 FROM plan_groups WHERE id=? AND plan=? AND json_extract(document,'$.kind')='manual'", (group, plan)).fetchone():
                raise ValueError('Файлове се добавят само в ръчна група.')
            if not refs:
                return dict(added=0)
            if db.execute('SELECT count(*) FROM plan_items WHERE plan=?', (plan,)).fetchone()[0] + len(refs) > LIMITS['items']:
                raise ValueError('Твърде много файлове в плана.')
            for source, ident in refs:
                if not db.execute(f'SELECT 1 FROM {source} WHERE id=? AND deleted=0', (ident,)).fetchone():
                    raise ValueError('Файлът вече не е в архива.')
            now = time.time()
            db.executemany('INSERT OR IGNORE INTO plan_items VALUES(?,?,?,?,?,?)',
                           [('item-' + uuid.uuid4().hex, plan, group, source, ident, now) for source, ident in refs])
            self._touch(db, plan)
        if changes is not None:
            changes.extend(dict(source=s,id=i) for s,i in refs)
        return dict(added=len(refs))

    def remove_items(self, plan, refs, group='', *, changes=None):
        refs = self._refs(refs)
        with self.store.db() as db:
            group = str(group or '')
            refs = self._membership(db,plan,group,refs,True)
            if not refs:
                return dict(removed=0)
            db.executemany('DELETE FROM plan_items WHERE plan=? AND grp=? AND kind=? AND ref=?', [(plan, group, s, i) for s, i in refs])
            self._touch(db, plan)
        if changes is not None:
            changes.extend(dict(source=s,id=i) for s,i in refs)
        return dict(removed=len(refs))

    @staticmethod
    def _refs(refs):
        if not isinstance(refs, list) or len(refs) > LIMITS['items']:
            raise ValueError('Невалиден избор на файлове.')
        result = []
        for ref in refs:
            if not isinstance(ref, dict) or ref.get('source') not in SOURCES or not re.fullmatch(r'[0-9a-f]{32}', str(ref.get('id', ''))):
                raise ValueError('Невалиден файл.')
            result.append((ref['source'], ref['id']))
        return list(dict.fromkeys(result))

    def _touch(self, db, plan):
        db.execute('UPDATE plans SET updated=? WHERE id=?', (time.time(), plan))

    def exclusions(self, plan, group=''):
        with self.store.db() as db:
            return [dict(row) for row in db.execute("""
                SELECT e.kind AS source,e.ref AS id,coalesce(f.relative,a.relative,e.ref) AS relative
                FROM plan_exclusions e
                LEFT JOIN files f ON e.kind='files' AND f.id=e.ref
                LEFT JOIN assets a ON e.kind='assets' AND a.id=e.ref
                WHERE e.plan=? AND e.grp=? ORDER BY relative,e.ref""",(plan,group or ''))]

    def set_excluded(self,plan,refs,group='',excluded=True):
        refs = self._refs(refs)
        group = group or ''
        if type(excluded) is not bool:
            raise ValueError('Невалидна промяна на изключенията.')
        with self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            self._editable(db,plan)
            if group and not db.execute('SELECT 1 FROM plan_groups WHERE plan=? AND id=?',(plan,group)).fetchone():
                raise ValueError('Подгрупата не е намерена.')
            if excluded:
                for source in SOURCES:
                    ids = [i for s,i in refs if s==source]
                    if ids and db.execute(f'SELECT count(*) FROM {source} WHERE deleted=0 AND id IN (SELECT value FROM json_each(?))',
                                          (json.dumps(ids),)).fetchone()[0]!=len(ids):
                        raise ValueError('Файлът вече не е наличен.')
            sql = ('INSERT OR IGNORE INTO plan_exclusions VALUES(?,?,?,?)' if excluded else
                   'DELETE FROM plan_exclusions WHERE plan=? AND grp=? AND kind=? AND ref=?')
            changed = db.executemany(sql,[(plan,group,s,i) for s,i in refs]).rowcount
            if changed:
                self._touch(db,plan)
        if changed:
            self.catalog.events.emit('plans.changed',id=plan,groupId=group)
        return dict(changed=changed)

    def _scope(self, plan, group=None, nodes=None):
        """Search filters for the whole plan or for one of its groups."""
        found = None
        if group:
            found = (dict(nodes[group],id=group) if nodes is not None else
                     next((g for g in self.groups(plan['id']) if g['id']==group),None))
            if not found:
                raise ValueError('Групата не е намерена.')
        if plan.get('snapshotAt'):
            return dict(planScope=dict(plan=plan['id'],group=group or '',snapshot=True))
        request = {key:plan.get(key) for key in ('id','targets','intake','intakeSince')}
        policy = group_request(self.catalog.settings.core,scope=dict(request,group=found))
        scope = dict(planScope=policy)
        if plan.get('endedAt'):
            scope['before'] = plan['endedAt']
        return scope

    def files(self, plan, group=None, filters=None, sort=None, limit=200, offset=0):
        plan = self._load(plan)
        scope = self._scope(plan, group)
        allowed = {'category', 'filter', 'night', 'text', 'tag', 'telescope'}
        scope.update({k: v for k, v in (filters or {}).items() if k in allowed and v not in (None, '', [])})
        return self.catalog.search.search(scope, sort or [['night', 'desc'], ['name', 'asc']], limit, offset, group=None)

    def selection(self, plan, refs=None, group=None):
        """(source, id) pairs to hand over: chosen rows or the whole plan/group."""
        plan = self._load(plan)
        scope = self._scope(plan,group)
        if refs is not None:
            chosen = self._refs(refs)
            if not chosen:
                return []
            scope['ids'] = [i for _,i in chosen]
        with self.store.db() as db:
            rows = [(source,ident) for source,ident,_ in self.catalog.search.group_links(
                db,scope,LIMITS['items']+1,ordered=refs is None)]
        if refs is not None:
            if not set(chosen).issubset(rows):
                raise ValueError('Изборът съдържа изключен или недостъпен файл. Обнови списъка.')
            return chosen
        if len(rows)>LIMITS['items']:
            raise ValueError('Избери до 20 000 файла.')
        return rows

    # Import into a plan -----------------------------------------------------------------
    def import_files(self, plan, paths, target, cancel, progress, group=''):
        with self.store.db() as db:
            self._editable(db,plan)
        plan = self._load(plan)
        if group:
            dest = next((g for g in self.groups(plan['id']) if g['id']==group),None)
            if not dest:
                raise ValueError('Подгрупата вече не съществува.')
            if dest['kind']=='query':
                group = ''  # Внасяне към плана. Филтърът решава кои ще се виждат тук.
        target = str(target or (plan['targets'][0] if plan['targets'] else '')).strip()
        images = [p for p in paths if Path(p).suffix.lower() in IMAGES]
        materials = [p for p in paths if asset_model.is_asset(p)]
        report = dict(imported=0, duplicates=0, errors=[], skipped=[p for p in paths if p not in images and p not in materials])
        refs = []
        context = dict(object=target) if target else None
        if images:
            outcome = self.catalog.import_files(images, cancel, progress, context=context)
            refs += [dict(source='files', id=i) for i in outcome['imported']]
            report['imported'] += len(outcome['imported']); report['duplicates'] += len(outcome['duplicates']); report['errors'] += outcome['errors']
        if materials:
            outcome = self.catalog.import_assets([(p, dict(object=target) if target else {}) for p in materials], cancel, progress)
            refs += [dict(source='assets', id=i) for i in outcome['imported']]
            report['imported'] += len(outcome['imported']); report['duplicates'] += len(outcome['duplicates']); report['errors'] += outcome['errors']
        if refs and (group or not target or plan.get('intake') in ('manual','new')):
            self.add_items(plan['id'], refs, group)
        return report

    # Beta 1.3 UI: paste into a project. A project only points to archive files; nothing is copied.
    def _all_rows(self, filters, sort=None):
        rows = []
        while True:
            page = self.catalog.search.search(filters, sort, 1000, len(rows))
            rows.extend(page['rows'])
            if page['total'] > LIMITS['items']:
                raise ValueError('Изборът надхвърля лимита на проекта.')
            if len(rows) == page['total']:
                break
            if not page['rows'] or len(rows) > page['total']:
                raise ValueError('Променен списък на файловете. Опитай отново.')
        if len({(r['source'], r['id']) for r in rows}) != len(rows):
            raise ValueError('Повтарящи се записи. Обнови списъка и опитай отново.')
        return rows

    def paste(self, plan, group, archive, relatives):
        """Archive files or whole folders (copied in the Archive) join the project group as references."""
        if not isinstance(relatives, list) or not relatives or len(relatives) > 1000:
            raise ValueError('Няма нищо за поставяне.')
        refs = []
        for relative in relatives:
            rows = self._all_rows(dict(archive=str(archive or ''), relative=str(relative)))
            refs.extend(dict(source=r['source'], id=r['id']) for r in rows)
            if len(refs) > LIMITS['items']:
                raise ValueError('Изборът надхвърля лимита на проекта.')
        if not refs:
            raise ValueError('Тези файлове ги няма в базата на архива.')
        return dict(self.add_items(plan, refs, group), pasted=len(refs))

    def archived(self, paths):
        """Split Windows paths into files already inside an archive folder ((archive, relative) pairs) and the rest."""
        roots = [(a['id'], Path(a['path']).resolve()) for a in self.catalog.settings.value.get('archives', []) if a.get('path')]
        inside, outside = [], []
        for path in paths:
            full = Path(path).resolve()
            found = next(((ident, full.relative_to(root).as_posix()) for ident, root in roots if full.is_relative_to(root)), None)
            (inside.append(found) if found else outside.append(str(path)))
        return inside, outside

    # Hand-over to other programs -----------------------------------------------------------
    def export(self, plan, folder, cancel, progress, refs=None, group=None, format='original'):
        """Copy the chosen files into folder; images via the Preparation export, materials verified."""
        plan_document = self._load(plan)
        chosen = self.selection(plan, refs, group)
        if not chosen:
            raise ValueError('Няма файлове за пренасяне.')
        folder = self.workflow.validate_folder(folder)
        images = [i for s, i in chosen if s == 'files']
        materials = [i for s, i in chosen if s == 'assets']
        copied = []
        if images:
            copied += self.workflow.export(images, folder, cancel, progress, format)['files']
        if materials:
            target = folder / 'Материали'
            target.mkdir(exist_ok=True)
            for index, ident in enumerate(materials, 1):
                if cancel.is_set():
                    raise InterruptedError()
                with self.store.db() as db:
                    row = db.execute('SELECT archive, relative, fingerprint FROM assets WHERE id=? AND deleted=0', (ident,)).fetchone()
                if not row:
                    continue
                source = self.catalog.resolve(row['archive'], row['relative'])
                output = target / component(source.name)
                if output.exists():
                    output = output.with_name(output.stem + '-' + ident[:8] + output.suffix)
                with source.open('rb') as src, output.open('xb') as out:  # never replaces an existing file
                    try:
                        copied_sha = stream_digest(src, cancel, out)  # one read of the source
                    except BaseException:
                        out.close()
                        output.unlink(missing_ok=True)
                        raise
                shutil.copystat(source, output)
                if digest(output) != copied_sha or (row['fingerprint'] and row['fingerprint'] != copied_sha):
                    output.unlink(missing_ok=True)
                    raise OSError('Копието не съвпада: ' + source.name)
                copied.append(str(output))
                progress(index, len(materials), 'Пренасяне на материалите')
        from Backend.Archive.catalog import free_name
        manifest = free_name(folder / (component(plan_document['name']) + ' - файлове.csv'))
        self._manifest(manifest, chosen)
        self.store.history('plan.export', plan=plan, folder=str(folder), files=len(copied))
        return dict(files=copied, folder=str(folder), manifest=str(manifest))

    def _manifest(self, path, chosen):
        """CSV list of the handed-over files with their observation data."""
        rows = self._all_rows(dict(ids=[i for _, i in chosen]), [['night', 'asc'], ['name', 'asc']])
        if {(r['source'], r['id']) for r in rows} != set(chosen):
            raise ValueError('Файл от избора липсва. Списъкът не е записан.')
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(['name', 'object', 'night', 'telescope', 'filter', 'exposure', 'category', 'archive', 'relative'])
        for r in rows:
            writer.writerow([r['name'], r['object'], r['night'], r['telescope'], r['filter'], r['exposure'], r['category'], r['archive'], r['relative']])
        with open(path, 'x', encoding='utf-8-sig', newline='') as stream:
            stream.write(buffer.getvalue())

    def program_folder(self, plan, program):
        """Working folder for a saved program: <program folder>/<plan name>."""
        document = self._load(plan)
        base = program.get('workingFolder') or ''
        if not base:
            raise ValueError('Програмата няма работна папка в настройките.')
        return os.path.join(base, component(document['name']))
