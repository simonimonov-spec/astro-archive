"""Plans: projects for one or more observed objects.

A plan names its target objects; everything the archive database knows about
those objects (frames, stacks, images and materials) belongs to the plan
automatically. Files can also be added by hand, sorted into the plan's own
groups, imported straight into the plan and handed over to other programs.
Plans never move or delete archive files.
"""
from __future__ import annotations
import csv, io, json, os, re, shutil, time, uuid
from pathlib import Path
from Backend.Archive import assets as asset_model
from Backend.Fits.images import IMAGES, component
from Backend.Foundation.runtime import digest

STATUSES = ('active', 'paused', 'done')
SOURCES = ('files', 'assets')
LIMITS = dict(name=80, description=600, notes=4000, targets=20, goals=12, groups=40, items=20000, shown=500, tasks=200, charts=12)
# Beta 1.3 UI: project types. "simple" collects and shows; "work" adds goals, tasks and charts;
# "auto" adds automation, automatic or manual intake and an optional end.
TYPES = ('simple', 'work', 'auto')
METRICS = ('exposure', 'frames', 'files')
SPLITS = ('filter', 'night', 'telescope', 'category', 'object')
ENDS = ('never', 'goals', 'date', 'frames', 'hours')


def _text(value, limit, field):
    value = str(value or '').strip()
    if len(value) > limit:
        raise ValueError(f'Полето „{field}“ е твърде дълго.')
    return value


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
    clean_goals = []
    for goal in goals:
        if not isinstance(goal, dict):
            raise ValueError('Невалидна цел.')
        try:
            hours = float(goal.get('hours'))
        except (TypeError, ValueError):
            raise ValueError('Целта трябва да е в часове.') from None
        if not 0 < hours <= 10000:
            raise ValueError('Целта трябва да е между 0 и 10000 часа.')
        clean_goals.append(dict(filter=_text(goal.get('filter'), 24, 'Филтър'), hours=hours))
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
        clean_tasks.append(dict(id=_text(task.get('id') or 'task-' + uuid.uuid4().hex, 60, 'Задача'), text=_text(task['text'], 200, 'Задача'), done=task.get('done') is True))
    charts = document.get('charts') or []
    if not isinstance(charts, list) or len(charts) > LIMITS['charts']:
        raise ValueError('Най-много 12 диаграми.')
    clean_charts = []
    for chart in charts:
        if not isinstance(chart, dict) or chart.get('metric') not in METRICS or chart.get('split') not in SPLITS or chart.get('kind', 'bar') not in ('bar', 'line'):
            raise ValueError('Невалидна диаграма.')
        clean_charts.append(dict(id=_text(chart.get('id') or 'chart-' + uuid.uuid4().hex, 60, 'Диаграма'), metric=chart['metric'], split=chart['split'],
                                 kind=chart.get('kind', 'bar'), title=_text(chart.get('title'), 60, 'Заглавие'), shown=chart.get('shown') is True))
    intake = document.get('intake') or 'auto'
    if intake not in ('auto', 'manual'):
        raise ValueError('Непознат начин на внасяне в проекта.')
    end = document.get('end') or {}
    end_kind = end.get('kind') if isinstance(end, dict) else None
    end_kind = end_kind or 'never'
    if end_kind not in ENDS:
        raise ValueError('Непознат край на проекта.')
    end_value = None
    if end_kind == 'date':
        end_value = _text(end.get('value'), 10, 'Дата')
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', end_value):
            raise ValueError('Датата е във вид ГГГГ-ММ-ДД.')
    elif end_kind in ('frames', 'hours'):
        try:
            end_value = float(end.get('value'))
        except (TypeError, ValueError):
            raise ValueError('Краят трябва да е число.') from None
        if not 0 < end_value <= 1_000_000:
            raise ValueError('Краят трябва да е положително число.')
    ended = document.get('endedAt')
    return dict(name=name, description=_text(document.get('description'), LIMITS['description'], 'Описание'),
                targets=targets, goals=clean_goals, status=status, notes=_text(document.get('notes'), LIMITS['notes'], 'Бележки'),
                type=kind, shown=shown, tasks=clean_tasks, charts=clean_charts, intake=intake,
                end=dict(kind=end_kind, value=end_value), endedAt=float(ended) if isinstance(ended, (int, float)) and end_kind != 'never' else None,
                # Beta 1.3 UI: the manual group that everything imported into the project goes to.
                materials=_text(document.get('materials'), 60, 'Група материали'))


class Plans:
    def __init__(self, catalog, workflow=None):
        self.catalog, self.workflow = catalog, workflow
        self.store = catalog.store

    # Plans -----------------------------------------------------------------------------
    def list(self):
        with self.store.db() as db:
            rows = db.execute('SELECT * FROM plans ORDER BY updated DESC').fetchall()
        result = []
        for row in rows:
            plan = dict(json.loads(row['document']), id=row['id'], created=row['created'], updated=row['updated'])
            plan.setdefault('type', 'work')
            found = self.catalog.search.search(self._scope(plan), limit=1)
            frames = self.catalog.search.search(dict(self._scope(plan), category=['frame']), limit=1, group='archive')
            plan['files'] = found['total']
            plan['exposure'] = sum(g['exposure'] for g in frames['groups'] or [])
            result.append(plan)
        return dict(plans=result)

    def save(self, document):
        ident = str(document.get('id') or '') if isinstance(document, dict) else ''
        if ident:  # fields the editor does not send (shown files, tasks, charts...) are kept
            old = {k: v for k, v in self._load(ident).items() if k not in ('id', 'created', 'updated')}
            document = dict(old, **document)
        clean = validate(document)
        now = time.time()
        with self.store.db() as db:
            if ident:
                if not db.execute('SELECT 1 FROM plans WHERE id=?', (ident,)).fetchone():
                    raise ValueError('Планът не е намерен.')
                db.execute('UPDATE plans SET document=?, updated=? WHERE id=?', (json.dumps(clean, ensure_ascii=False), now, ident))
            else:
                if db.execute('SELECT count(*) FROM plans').fetchone()[0] >= 500:
                    raise ValueError('Твърде много планове.')
                ident = 'plan-' + uuid.uuid4().hex
                db.execute('INSERT INTO plans VALUES(?,?,?,?)', (ident, json.dumps(clean, ensure_ascii=False), now, now))
        self.catalog.events.emit('plans.changed', id=ident)
        return self.get(ident)

    def delete(self, ident, confirmed=False):
        if confirmed is not True:
            raise ValueError('Изтриването на план изисква потвърждение.')
        self._load(ident)
        with self.store.db() as db:
            for table, column in (('plan_items', 'plan'), ('plan_groups', 'plan'), ('plans', 'id')):
                db.execute(f'DELETE FROM {table} WHERE {column}=?', (ident,))
        self.catalog.events.emit('plans.changed', id=ident)
        return dict(deleted=True)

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
        # A finite automated project ends as soon as it is looked at past its end,
        # with or without its automation switched on.
        plan = self._overview(ident)
        return self._overview(ident) if self._end_now(plan) else plan

    def _overview(self, ident):
        plan = self._load(ident)
        scope = self._scope(plan)
        search = self.catalog.search
        categories = search.search(scope, limit=1, group='category')['groups']
        filters = search.search(dict(scope, category=['frame']), limit=1, group='filter')['groups']
        nights = search.search(dict(scope, category=['frame', 'stack', 'photo', 'calibration']), limit=1, group='night')['groups']
        done = {g['value']: g['exposure'] for g in filters}
        goals = [dict(goal, doneHours=(sum(done.values()) if not goal['filter'] else done.get(goal['filter'], 0)) / 3600) for goal in plan['goals']]
        parts = [min(1, g['doneHours'] / g['hours']) for g in goals] + [1 if t['done'] else 0 for t in plan['tasks']]
        shown = [r['id'] for r in plan['shown']]
        gallery = search.search(dict(ids=shown), [['night', 'asc'], ['name', 'asc']], LIMITS['shown'])['rows'] if shown else []
        plan.update(groups=self.groups(ident), overview=dict(
            categories=categories, filters=filters, goals=goals,
            nights=sorted((g for g in nights if g['value']), key=lambda g: g['value'], reverse=True)[:60],
            files=sum(g['count'] for g in categories), bytes=sum(g['bytes'] for g in categories),
            exposure=sum(g['exposure'] for g in filters),
            progress=round(100 * sum(parts) / len(parts)) if parts and plan['type'] != 'simple' else None,
            tasksLeft=sum(not t['done'] for t in plan['tasks']),
            charts=[dict(chart, points=self.chart_points(scope, chart)) for chart in plan['charts']],
            gallery=gallery))
        return plan

    def chart_points(self, scope, chart):
        """Values of one chart: hours or frames of the frames, or all files, split by a field."""
        filters = dict(scope, category=['frame']) if chart['metric'] != 'files' else scope
        groups = self.catalog.search.search(filters, limit=1, group=chart['split'])['groups'] or []
        points = [dict(label=g['value'] or '—', value=round(g['exposure'] / 3600, 2) if chart['metric'] == 'exposure' else g['count']) for g in groups]
        return sorted(points, key=lambda p: p['label'])[:60] if chart['split'] == 'night' else sorted(points, key=lambda p: -p['value'])[:60]

    def check_end(self, ident):
        """Whether a finite project has ended (it gets ``endedAt``: later frames no longer join it)."""
        return bool(self.get(ident)['endedAt'])

    def _end_now(self, plan):
        end = plan['end']
        if plan['type'] != 'auto' or plan['endedAt'] or end['kind'] == 'never':
            return False
        overview = plan['overview']
        frames = sum(g['count'] for g in overview['filters'])
        reached = (end['kind'] == 'goals' and overview['goals'] and all(g['doneHours'] >= g['hours'] for g in overview['goals'])
                   or end['kind'] == 'date' and time.strftime('%Y-%m-%d') > end['value']
                   or end['kind'] == 'frames' and frames >= end['value']
                   or end['kind'] == 'hours' and overview['exposure'] / 3600 >= end['value'])
        if reached:
            document = {k: v for k, v in plan.items() if k not in ('id', 'created', 'updated', 'groups', 'overview')}
            with self.store.db() as db:
                db.execute('UPDATE plans SET document=? WHERE id=?', (json.dumps(dict(document, endedAt=time.time(), status='done'), ensure_ascii=False), plan['id']))
            self.catalog.events.emit('plans.changed', id=plan['id'])
        return bool(reached)

    # Groups and items -------------------------------------------------------------------
    def groups(self, plan):
        with self.store.db() as db:
            rows = db.execute('SELECT id, document FROM plan_groups WHERE plan=? ORDER BY position, rowid', (plan,)).fetchall()
            counts = {r[0]: r[1] for r in db.execute('SELECT grp, count(*) FROM plan_items WHERE plan=? GROUP BY grp', (plan,))}
        result = []
        for row in rows:
            group = dict(json.loads(row['document']), id=row['id'])
            if group['kind'] == 'manual':
                group['count'] = counts.get(row['id'], 0)
            result.append(group)
        return result

    def results_group(self, plan, name='Резултати'):
        """The project's manual group for results (made when missing); its id, or None."""
        found = next((g for g in self.groups(plan) if g['kind'] == 'manual' and g['name'] == name), None)
        try:
            return (found or self.save_group(plan, dict(name=name, kind='manual')))['id']
        except ValueError:
            return None

    def save_group(self, plan, group):
        self._load(plan)
        if not isinstance(group, dict):
            raise ValueError('Невалидна група.')
        name = _text(group.get('name'), 60, 'Име на групата')
        if not name:
            raise ValueError('Дай име на групата.')
        kind = group.get('kind') or 'manual'
        if kind not in ('manual', 'query'):
            raise ValueError('Непознат вид група.')
        filters = group.get('filters') or {}
        if not isinstance(filters, dict):
            raise ValueError('Невалиден филтър на групата.')
        allowed = {'category', 'filter', 'night', 'nightFrom', 'nightTo', 'telescope', 'kind', 'text', 'tag', 'exposureMin', 'exposureMax'}
        filters = {k: v for k, v in filters.items() if k in allowed and v not in (None, '', [])}
        self.catalog.search.search(filters, limit=1)  # validates every value
        document = dict(name=name, kind=kind, filters=filters if kind == 'query' else {})
        ident = str(group.get('id') or '')
        with self.store.db() as db:
            if ident:
                if not db.execute('SELECT 1 FROM plan_groups WHERE id=? AND plan=?', (ident, plan)).fetchone():
                    raise ValueError('Групата не е намерена.')
                db.execute('UPDATE plan_groups SET document=? WHERE id=?', (json.dumps(document, ensure_ascii=False), ident))
            else:
                if db.execute('SELECT count(*) FROM plan_groups WHERE plan=?', (plan,)).fetchone()[0] >= LIMITS['groups']:
                    raise ValueError('Най-много 40 групи в план.')
                ident = 'group-' + uuid.uuid4().hex
                position = db.execute('SELECT coalesce(max(position),0)+1 FROM plan_groups WHERE plan=?', (plan,)).fetchone()[0]
                db.execute('INSERT INTO plan_groups VALUES(?,?,?,?)', (ident, plan, json.dumps(document, ensure_ascii=False), position))
            self._touch(db, plan)
        return dict(document, id=ident)

    def delete_group(self, plan, group):
        with self.store.db() as db:
            db.execute('DELETE FROM plan_items WHERE plan=? AND grp=?', (plan, group))
            db.execute('DELETE FROM plan_groups WHERE plan=? AND id=?', (plan, group))
            self._touch(db, plan)
        return dict(deleted=True)

    def add_items(self, plan, refs, group=''):
        self._load(plan)
        group = str(group or '')
        refs = self._refs(refs)
        with self.store.db() as db:
            if group and not db.execute("SELECT 1 FROM plan_groups WHERE id=? AND plan=? AND json_extract(document,'$.kind')='manual'", (group, plan)).fetchone():
                raise ValueError('Файлове се добавят само в ръчна група.')
            if db.execute('SELECT count(*) FROM plan_items WHERE plan=?', (plan,)).fetchone()[0] + len(refs) > LIMITS['items']:
                raise ValueError('Твърде много файлове в плана.')
            for source, ident in refs:
                if not db.execute(f'SELECT 1 FROM {source} WHERE id=? AND deleted=0', (ident,)).fetchone():
                    raise ValueError('Файлът вече не е в архива.')
            now = time.time()
            db.executemany('INSERT OR IGNORE INTO plan_items VALUES(?,?,?,?,?,?)',
                           [('item-' + uuid.uuid4().hex, plan, group, source, ident, now) for source, ident in refs])
            self._touch(db, plan)
        return dict(added=len(refs))

    def remove_items(self, plan, refs, group=''):
        refs = self._refs(refs)
        with self.store.db() as db:
            db.executemany('DELETE FROM plan_items WHERE plan=? AND grp=? AND kind=? AND ref=?', [(plan, str(group or ''), s, i) for s, i in refs])
            self._touch(db, plan)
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

    def _manual(self, plan, group=None):
        with self.store.db() as db:
            if group is None:
                return [r[0] for r in db.execute('SELECT DISTINCT ref FROM plan_items WHERE plan=?', (plan,))]
            return [r[0] for r in db.execute('SELECT ref FROM plan_items WHERE plan=? AND grp=?', (plan, group))]

    def _scope(self, plan, group=None):
        """Search filters for the whole plan or for one of its groups."""
        if group:
            found = next((g for g in self.groups(plan['id']) if g['id'] == group), None)
            if not found:
                raise ValueError('Групата не е намерена.')
            if found['kind'] == 'manual':
                return dict(ids=self._manual(plan['id'], group))
            return dict(self._scope(plan), **found['filters'])
        extra = self._manual(plan['id'])
        until = dict(before=plan['endedAt']) if plan.get('endedAt') else {}
        # An automated project with manual intake holds only the files given to it.
        if plan['targets'] and not (plan.get('type') == 'auto' and plan.get('intake') == 'manual'):
            return dict(objects=plan['targets'], extraIds=extra, **until)
        return dict(ids=extra, **until)

    def files(self, plan, group=None, filters=None, sort=None, limit=200, offset=0):
        plan = self._load(plan)
        scope = self._scope(plan, group)
        allowed = {'category', 'filter', 'night', 'text', 'tag', 'telescope'}
        scope.update({k: v for k, v in (filters or {}).items() if k in allowed and v not in (None, '', [])})
        return self.catalog.search.search(scope, sort or [['night', 'desc'], ['name', 'asc']], limit, offset, group=None)

    def selection(self, plan, refs=None, group=None):
        """(source, id) pairs to hand over: chosen rows or the whole plan/group."""
        if refs:
            return self._refs(refs)
        plan = self._load(plan)
        rows, offset = [], 0
        while True:
            page = self.catalog.search.search(self._scope(plan, group), [['relative', 'asc']], 1000, offset)
            rows.extend((r['source'], r['id']) for r in page['rows'])
            offset += 1000
            if offset >= page['total'] or offset >= LIMITS['items']:
                return rows

    # Import into a plan -----------------------------------------------------------------
    def import_files(self, plan, paths, target, cancel, progress, group=''):
        plan = self._load(plan)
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
        if refs and (group or not target):
            self.add_items(plan['id'], refs, group)
        return report

    # Beta 1.3 UI: paste into a project. A project only points to archive files; nothing is copied.
    def paste(self, plan, group, archive, relatives):
        """Archive files or whole folders (copied in the Archive) join the project group as references."""
        if not isinstance(relatives, list) or not relatives or len(relatives) > 1000:
            raise ValueError('Няма нищо за поставяне.')
        refs = []
        for relative in relatives:
            rows = self.catalog.search.search(dict(archive=str(archive or ''), relative=str(relative)), limit=LIMITS['items'])['rows']
            refs += [dict(source=r['source'], id=r['id']) for r in rows]
        if not refs:
            raise ValueError('Тези файлове ги няма в базата на архива.')
        return dict(self.add_items(plan, refs[:LIMITS['items']], group), pasted=len(refs))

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
                shutil.copy2(source, output)
                if digest(output) != digest(source):
                    output.unlink(missing_ok=True)
                    raise OSError('Копието не съвпада: ' + source.name)
                copied.append(str(output))
                progress(index, len(materials), 'Пренасяне на материалите')
        manifest = folder / (component(plan_document['name']) + ' - файлове.csv')
        self._manifest(manifest, chosen)
        self.store.history('plan.export', plan=plan, folder=str(folder), files=len(copied))
        return dict(files=copied, folder=str(folder), manifest=str(manifest))

    def _manifest(self, path, chosen):
        """CSV list of the handed-over files with their observation data."""
        rows = self.catalog.search.search(dict(ids=[i for _, i in chosen]), [['night', 'asc'], ['name', 'asc']], 1000)['rows']
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(['name', 'object', 'night', 'telescope', 'filter', 'exposure', 'category', 'archive', 'relative'])
        for r in rows:
            writer.writerow([r['name'], r['object'], r['night'], r['telescope'], r['filter'], r['exposure'], r['category'], r['archive'], r['relative']])
        with open(path, 'w', encoding='utf-8-sig', newline='') as stream:
            stream.write(buffer.getvalue())

    def program_folder(self, plan, program):
        """Working folder for a saved program: <program folder>/<plan name>."""
        document = self._load(plan)
        base = program.get('workingFolder') or ''
        if not base:
            raise ValueError('Програмата няма работна папка в настройките.')
        return os.path.join(base, component(document['name']))
