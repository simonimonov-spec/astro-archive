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
LIMITS = dict(name=80, description=600, notes=4000, targets=20, goals=12, groups=40, items=20000)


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
    return dict(name=name, description=_text(document.get('description'), LIMITS['description'], 'Описание'),
                targets=targets, goals=clean_goals, status=status, notes=_text(document.get('notes'), LIMITS['notes'], 'Бележки'))


class Plans:
    def __init__(self, catalog, workflow=None):
        self.catalog, self.workflow = catalog, workflow
        self.store = catalog.store

    # Plans -----------------------------------------------------------------------------
    def _load(self, ident):
        with self.store.db() as db:
            row = db.execute('SELECT * FROM plans WHERE id=?', (str(ident),)).fetchone()
        if not row:
            raise ValueError('Планът не е намерен.')
        return dict(json.loads(row['document']), id=row['id'], created=row['created'], updated=row['updated'])

    def list(self):
        with self.store.db() as db:
            rows = db.execute('SELECT * FROM plans ORDER BY updated DESC').fetchall()
        result = []
        for row in rows:
            plan = dict(json.loads(row['document']), id=row['id'], created=row['created'], updated=row['updated'])
            found = self.catalog.search.search(self._scope(plan), limit=1)
            frames = self.catalog.search.search(dict(self._scope(plan), category=['frame']), limit=1, group='archive')
            plan['files'] = found['total']
            plan['exposure'] = sum(g['exposure'] for g in frames['groups'] or [])
            result.append(plan)
        return dict(plans=result)

    def save(self, document):
        clean = validate(document)
        ident = str(document.get('id') or '')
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

    def get(self, ident):
        plan = self._load(ident)
        scope = self._scope(plan)
        search = self.catalog.search
        categories = search.search(scope, limit=1, group='category')['groups']
        filters = search.search(dict(scope, category=['frame']), limit=1, group='filter')['groups']
        nights = search.search(dict(scope, category=['frame', 'stack', 'photo', 'calibration']), limit=1, group='night')['groups']
        done = {g['value']: g['exposure'] for g in filters}
        goals = [dict(goal, doneHours=(sum(done.values()) if not goal['filter'] else done.get(goal['filter'], 0)) / 3600) for goal in plan['goals']]
        plan.update(groups=self.groups(ident), overview=dict(
            categories=categories, filters=filters, goals=goals,
            nights=sorted((g for g in nights if g['value']), key=lambda g: g['value'], reverse=True)[:60],
            files=sum(g['count'] for g in categories), bytes=sum(g['bytes'] for g in categories),
            exposure=sum(g['exposure'] for g in filters)))
        return plan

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
        if plan['targets']:
            return dict(objects=plan['targets'], extraIds=extra)
        return dict(ids=extra)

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
