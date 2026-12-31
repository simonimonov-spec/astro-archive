"""Import a detected source plan, then optionally clean its object folders.

The folders in the archive keep their classic layout; the database records
where each file came from (``source_imports``). Cleaning happens only for an
object folder whose every kept file is verified to have an exact copy in the
archive, and the removed files go to the program's trash (recoverable). Of a
frame compressed in the archive the trash keeps the whole original.
"""
from __future__ import annotations
import secrets, threading, time, uuid
from pathlib import Path
from Backend.Archive import assets as asset_model, profiles
from Backend.Archive.foreign import is_foreign
from Backend.Archive.sources import detect, layouts
from Backend.Fits.images import FITS, IMAGES
from Backend.Foundation.runtime import digest

PRESETS = {
    'frames': dict(roles=['frame'], clean=False),
    'materials': dict(roles=['frame', 'result', 'material'], clean=False),
    'all-clean': dict(roles=['frame', 'result', 'material'], clean=True),
}
PLAN_SECONDS = 30 * 60


class Plans:
    """Detected plans kept server-side; the UI refers to them by token."""
    def __init__(self):
        self.lock = threading.Lock()
        self.items = {}

    def add(self, plan):
        token = secrets.token_urlsafe(18)
        with self.lock:
            now = time.time()
            self.items = {k: v for k, v in self.items.items() if now - v['created'] < PLAN_SECONDS}
            self.items[token] = dict(plan=plan, created=now)
        return token

    def get(self, token):
        with self.lock:
            entry = self.items.get(str(token))
        if not entry or time.time() - entry['created'] >= PLAN_SECONDS:
            raise ValueError('Прегледът на източника е изтекъл. Отвори го отново.')
        return entry['plan']

    def drop(self, token):
        with self.lock:
            self.items.pop(str(token), None)


def summary(plan, token=None):
    """What the dialog shows: per group the count and size of every role."""
    groups = []
    for index, item in enumerate(plan['groups']):
        roles = {}
        for f in item['files']:
            bucket = roles.setdefault(f['role'], dict(files=0, bytes=0))
            bucket['files'] += 1
            bucket['bytes'] += f['size']
        groups.append(dict(index=index, object=item['object'], telescope=item['telescope'], nights=item['nights'],
                           roots=item['roots'], roles=roles, examples=[f['relative'] for f in item['files'][:6]]))
    return dict(token=token, kind=plan['kind'], label=plan['label'], root=plan['root'], groups=groups, presets=list(PRESETS))


def options_of(value):
    value = value or {}
    preset = PRESETS.get(value.get('preset')) if isinstance(value, dict) else None
    roles = value.get('roles') if isinstance(value, dict) and value.get('roles') else (preset or PRESETS['frames'])['roles']
    if not isinstance(roles, list) or any(r not in layouts.ROLES for r in roles):
        raise ValueError('Невалиден избор на файлове.')
    clean = bool(value.get('clean', (preset or {}).get('clean', False)))
    groups = value.get('groups')
    if groups is not None and (not isinstance(groups, list) or any(not isinstance(g, int) for g in groups)):
        raise ValueError('Невалиден избор на групи.')
    return dict(roles=set(roles), clean=clean, groups=groups, archive=value.get('archiveId'))


def target_of(entry, archive):
    """The archive a planned file is imported into by run(); None when routed by its kind."""
    suffix = Path(entry['path']).suffix.lower()
    if suffix not in IMAGES:
        return archive or 'frames'
    if entry['role'] == 'result':
        return 'stacks' if suffix in FITS else 'photos'
    return archive


def run(catalog, plan, options, cancel, progress):
    options = options_of(options)
    chosen = [g for i, g in enumerate(plan['groups']) if options['groups'] is None or i in options['groups']]
    source_id = register(catalog, plan)
    report = dict(imported=0, duplicates=0, errors=[], materials=0, cleaned=[], kept=[], trash=[])
    allowed = profiles.categories(catalog.settings)  # material types the astronomer profiles keep
    for number, item in enumerate(chosen, 1):
        if cancel.is_set():
            raise InterruptedError()
        wanted = [f for f in item['files'] if f['role'] in options['roles']]
        # Files whose archive does not take their format are not offered for import;
        # they still block cleaning of their folder, like a failed file.
        skipped = {f['path'] for f in wanted if not detect.accepted(catalog, target_of(f, options['archive']), f['path'])}
        offered = [f for f in wanted if f['path'] not in skipped]
        hints = dict(object=item['object'], telescope=item['telescope'])
        frames = [f['path'] for f in offered if Path(f['path']).suffix.lower() in IMAGES and f['role'] == 'frame']
        results = [f['path'] for f in offered if Path(f['path']).suffix.lower() in IMAGES and f['role'] == 'result']
        materials = [(f['path'], dict(hints, night=layouts.night_of(Path(f['path'])))) for f in offered
                     if Path(f['path']).suffix.lower() not in IMAGES and asset_model.is_asset(Path(f['path']))
                     and asset_model.category(Path(f['path'])) in allowed]
        def step(done, total, text, number=number):
            progress(done, max(1, total), f'{item["object"]} ({number}/{len(chosen)}): {text}')
        outcomes = []
        if frames:
            outcomes.append(catalog.import_files(frames, cancel, step, forced_archive=options['archive'], gather=True))
        fits_results = [p for p in results if Path(p).suffix.lower() in FITS]
        pictures = [p for p in results if Path(p).suffix.lower() not in FITS]
        if fits_results:
            outcomes.append(catalog.import_files(fits_results, cancel, step, forced_archive='stacks'))
        if pictures:
            outcomes.append(catalog.import_files(pictures, cancel, step, forced_archive='photos'))
        if materials:
            outcome = catalog.import_assets(materials, cancel, step, forced_archive=options['archive'] or 'frames')
            report['materials'] += len(outcome['imported'])
            outcomes.append(outcome)
        failed = set(skipped)
        report['errors'].extend(dict(path=path, problem='Архивът не приема този формат.') for path in sorted(skipped)[:50])
        for outcome in outcomes:
            report['imported'] += len(outcome['imported'])
            report['duplicates'] += len(outcome['duplicates'])
            report['errors'].extend(outcome['errors'][:50])
            failed.update(e['path'] for e in outcome['errors'])
        record(catalog, source_id, [f for f in wanted if f['path'] not in failed])
        if options['clean']:
            clean_group(catalog, item, wanted, failed, report, cancel, step)
    catalog.store.history('import.source', kind=plan['kind'], root=plan['root'],
                          **{k: v for k, v in report.items() if k != 'errors'}, errors=report['errors'][:50])
    return report


def clean_group(catalog, item, wanted, failed, report, cancel, step):
    """Clean an object's folders only when every kept file is safely archived."""
    own = [a['id'] for a in catalog.settings.value['archives'] if a.get('path') and not a.get('sharedSource')
           and not is_foreign(a['id']) and not catalog.is_reference(a['id'])]
    packed = {}
    for root in item['cleanRoots']:
        inside = [f for f in wanted if Path(f['path']).is_relative_to(root)]
        problem = None
        checked = {}
        if any(f['path'] in failed for f in inside):
            problem = 'някои файлове не бяха внесени'
        else:
            for index, f in enumerate(inside, 1):
                step(index, len(inside), 'Проверка на копията преди почистване')
                try:
                    path = Path(f['path'])
                    value = digest(path)
                    copy = catalog.source_cleanup.verified_copy(path, value, outside=root)
                    if not copy and not catalog.packed_twin(path, own, packed):
                        problem = 'няма проверено копие на ' + f['relative']
                        break
                    checked[path] = (value, copy)
                except (OSError, ValueError) as error:
                    problem = str(error)
                    break
        if problem:
            report['kept'].append(dict(path=root, reason=problem))
            continue
        try:
            planned = {Path(f['path']): f.get('signature') for f in item['files'] if Path(f['path']).is_relative_to(root)}
            outcome = catalog.source_cleanup.clean(root, item['object'], cancel, step, planned=planned, checked=checked)
            report['cleaned'].append(root)
            if outcome['entry']:
                report['trash'].append(outcome['entry'])
        except (OSError, ValueError) as error:
            report['kept'].append(dict(path=root, reason=str(error)))


def register(catalog, plan):
    with catalog.store.db() as db:
        row = db.execute('SELECT id FROM sources WHERE kind=? AND path=?', (plan['kind'], plan['root'])).fetchone()
        ident = row[0] if row else uuid.uuid4().hex
        db.execute('INSERT OR REPLACE INTO sources VALUES(?,?,?,?,COALESCE((SELECT options FROM sources WHERE id=?),\'{}\'),?)',
                   (ident, plan['kind'], plan['root'], plan['label'], ident, time.time()))
    return ident


def record(catalog, source_id, files):
    now = time.time()
    with catalog.store.db() as db:
        db.executemany('INSERT INTO source_imports VALUES(?,?,?,?,?,?,NULL)',
                       [(uuid.uuid4().hex, source_id, None, f['path'], f['signature'], now) for f in files if f.get('signature')])
