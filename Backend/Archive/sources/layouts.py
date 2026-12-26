"""Recognise where observation files come from and what each file is.

Every detector looks at a folder (a telescope's storage, a capture program's
output or a Siril work folder) and returns *groups*: one per observed object,
with each file given a *role*:

``frame``        raw subframes and calibration frames (the data to keep)
``result``       stacks and finished images made by the device or program
``material``     charts, tables, logs, scripts and documents
``copy``         previews, thumbnails and JPG copies of FITS files
``intermediate`` Siril's working files (registered/calibrated sequences)
``other``        anything else that was in the object folder

Only paths and names are used for detection, plus a few FITS headers. Nothing
is moved or written here.
"""
from __future__ import annotations
import datetime as dt, os, re
from pathlib import Path
from Backend.Archive import assets as asset_model
from Backend.Fits.images import FITS

ROLES = ('frame', 'result', 'material', 'copy', 'intermediate', 'other')
PICTURES = {'.jpg', '.jpeg', '.png', '.tif', '.tiff', '.webp', '.gif'}
CALIBRATION = re.compile(r'(^|[_\-\s/])(dark|flat|bias|offset|darkflat|flatdark)s?([_\-\s.]|$)', re.I)
STACK = re.compile(r'(stack|result|integration|master|final|combined|mosaic)', re.I)
DATE = re.compile(r'(20\d\d)[-_]?(\d\d)[-_]?(\d\d)[T_\-]?(\d\d)?')
FILE_LIMIT = 200_000


def walk(root: Path, limit=FILE_LIMIT):
    """Files below root (no hidden folders, links or junctions), bounded."""
    count = 0
    for parent, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not d.startswith('.') and not (Path(parent) / d).is_symlink()
                         and not getattr(Path(parent) / d, 'is_junction', lambda: False)())
        for name in sorted(files):
            path = Path(parent) / name
            if name.startswith('.') or path.is_symlink():
                continue
            count += 1
            if count > limit:
                raise ValueError('Папката има прекалено много файлове за едно внасяне.')
            yield path


def night_of(path: Path) -> str:
    """Observation night from a date in the name, else from the file time (minus 12 h)."""
    match = DATE.search(path.name) or DATE.search(path.parent.name)
    try:
        if match:
            hour = int(match.group(4) or 23)
            stamp = dt.datetime(int(match.group(1)), int(match.group(2)), int(match.group(3)), hour)
        else:
            stamp = dt.datetime.fromtimestamp(path.stat().st_mtime)
        return (stamp - dt.timedelta(hours=12)).date().isoformat()
    except (ValueError, OSError):
        return ''


def header(path: Path, keys=('TELESCOP', 'INSTRUME', 'SWCREATE', 'CREATOR', 'ORIGIN', 'OBJECT')) -> dict:
    """A few primary-header values; empty on any problem."""
    try:
        from Core.archive_native import fits_header
        head = dict(fits_header(path, primary_only=True)[0])  # Archive.dll; astropy's values
        return {k: str(head[k]) for k in keys if head.get(k) not in (None, '')}
    except Exception:
        return {}


def basic_role(path: Path, stems: set[str]) -> str:
    """Default role of a file inside an object folder."""
    category = asset_model.category(path)
    suffix = path.suffix.lower()
    if category is None:
        return 'other'
    if suffix in FITS or category == 'xisf':
        return 'result' if STACK.search(path.stem) else 'frame'
    if suffix in PICTURES:
        stem = re.sub(r'(_thn|_thumb|_thumbnail|_preview|-preview)$', '', path.stem, flags=re.I)
        if stem != path.stem or 'thumb' in str(path.parent).lower() or stem.lower() in stems:
            return 'copy'
        return 'result'
    if category in ('raw', 'video'):
        return 'frame'
    return 'material'


def signature(stat):
    """Distinguish a replacement from the previous exposure at the same path."""
    born = getattr(stat, 'st_birthtime_ns', 0)
    return f'v2:{stat.st_dev}:{stat.st_ino}:{born}:{stat.st_size}:{stat.st_mtime_ns}'


def entry(path: Path, role: str, root: Path) -> dict:
    try:
        stat = path.stat()
        size, stamp = stat.st_size, signature(stat)
    except OSError:
        size, stamp = 0, None
    return dict(path=str(path), relative=path.relative_to(root).as_posix(), role=role,
                category=asset_model.category(path) or 'other', size=size, signature=stamp)


def group(kind, name, roots, files, telescope='', clean_roots=None):
    nights = sorted({night_of(Path(f['path'])) for f in files if f['role'] in ('frame', 'result')} - {''})
    return dict(key=kind + ':' + '|'.join(str(r) for r in roots), object=name, telescope=telescope,
                nights=nights, roots=[str(r) for r in roots], cleanRoots=[str(r) for r in (clean_roots or roots)], files=files)


def classify(root: Path, override=None) -> list[dict]:
    files = list(walk(root))
    stems = {p.stem.lower() for p in files if p.suffix.lower() in FITS}
    result = []
    for path in files:
        role = (override(path, stems) if override else None) or basic_role(path, stems)
        result.append(entry(path, role, root))
    return result


# --- ZWO Seestar -----------------------------------------------------------------
def _seestar_root(path: Path):
    if path.name.lower() == 'myworks':
        return path
    candidate = path / 'MyWorks'
    if candidate.is_dir():
        return candidate
    if any(p.is_dir() and p.name.lower().endswith('_sub') for p in _children(path)):
        return path
    return None


def seestar(path: Path):
    works = _seestar_root(path)
    if works is None:
        return None
    folders = {p.name: p for p in _children(works) if p.is_dir()}
    names = sorted({re.sub(r'_(sub|mosaic)$', '', n, flags=re.I) for n in folders})
    groups = []
    for name in names:
        roots = [folders[n] for n in (name, name + '_sub', name + '_mosaic', name + '_mosaic_sub') if n in folders]
        def role(p, stems, sub=None):
            if p.suffix.lower() in PICTURES:
                return 'copy' if p.stem.lower() in stems or p.stem.lower().endswith('_thn') or '_sub' in p.parent.name.lower() else 'result'
            if p.suffix.lower() in FITS:
                return 'frame' if p.parent.name.lower().endswith('_sub') or p.name.lower().startswith('light_') else 'result'
            return None
        files = [f for r in roots for f in classify(r, role)]
        for f in files:
            f['relative'] = Path(f['path']).relative_to(works).as_posix()
        if files:
            groups.append(group('seestar', name, roots, files, 'Seestar'))
    return dict(kind='seestar', label='ZWO Seestar', root=str(works), groups=groups) if groups else None


# --- DWARFLAB Dwarf ----------------------------------------------------------------
DWARF = re.compile(r'^DWARF_(RAW|DARK|FLAT|BIAS)_?(.*?)(_EXP_.*)?$', re.I)


def dwarf(path: Path):
    candidates = [p for p in [path, *_children(path), *_children(path / 'Astronomy')] if p.is_dir() and DWARF.match(p.name)]
    if not candidates:
        return None
    by_object = {}
    for folder in candidates:
        match = DWARF.match(folder.name)
        kind, target = match.group(1).upper(), (match.group(2) or '').strip('_') or 'Неизвестен обект'
        name = target if kind == 'RAW' else 'Калибрация ' + kind.title()
        by_object.setdefault(name, []).append(folder)
    groups = []
    for name, roots in sorted(by_object.items()):
        def role(p, stems):
            low = p.name.lower()
            if p.suffix.lower() in FITS:
                return 'result' if low.startswith('stacked') else 'frame'
            if p.suffix.lower() in PICTURES:
                return 'copy' if p.stem.lower() in stems or 'thumb' in low or 'thumbnail' in str(p.parent).lower() else 'result'
            if low == 'shotsinfo.json':
                return 'material'
            return None
        files = [f for r in roots for f in classify(r, role)]
        if files:
            groups.append(group('dwarf', name, roots, files, 'Dwarf'))
    return dict(kind='dwarf', label='DWARFLAB Dwarf', root=str(path), groups=groups) if groups else None


# --- Vaonis Vespera / Stellina --------------------------------------------------------
def vaonis(path: Path):
    sample = next((p for p in _limited(path, 400) if p.suffix.lower() in FITS), None)
    head = header(sample) if sample else {}
    text = ' '.join(head.values()).lower()
    if not ('vespera' in text or 'stellina' in text or 'vaonis' in text or 'singularity' in text):
        return None
    folders = [p for p in _children(path) if p.is_dir()] or [path]
    groups = []
    for folder in folders:
        files = classify(folder)
        for f in files:
            f['relative'] = Path(f['path']).relative_to(path).as_posix()
        if files:
            groups.append(group('vaonis', folder.name if folder != path else head.get('OBJECT', path.name), [folder], files,
                                head.get('TELESCOP') or head.get('INSTRUME') or 'Vaonis'))
    return dict(kind='vaonis', label='Vaonis Vespera / Stellina', root=str(path), groups=groups) if groups else None


# --- ZWO ASIAIR ------------------------------------------------------------------------
def asiair(path: Path):
    base = next((p for p in (path, path / 'ASIAIR') if (p / 'Autorun').is_dir() or (p / 'Plan').is_dir()), None)
    if base is None and path.name.lower() in ('autorun', 'plan'):
        base = path.parent
    if base is None:
        return None
    groups = {}
    for mode in ('Autorun', 'Plan'):
        for kind_folder in _children(base / mode):
            if not kind_folder.is_dir():
                continue
            kind = kind_folder.name.lower()
            targets = [p for p in _children(kind_folder) if p.is_dir()] or [kind_folder]
            for target in targets:
                name = target.name if kind == 'light' and target != kind_folder else 'Калибрация ' + kind_folder.name
                def role(p, stems, kind=kind):
                    if p.suffix.lower() in FITS:
                        return 'frame' if kind in ('light', 'dark', 'flat', 'bias', 'darkflat') else 'result'
                    return None
                files = classify(target, role)
                for f in files:
                    f['relative'] = Path(f['path']).relative_to(base).as_posix()
                if files:
                    item = groups.setdefault(name, dict(roots=[], files=[]))
                    item['roots'].append(target); item['files'].extend(files)
    for extra, role_name in (('Live', 'result'), ('Preview', 'copy'), ('Log', 'material')):
        folder = base / extra
        if folder.is_dir():
            files = [dict(entry(p, role_name if asset_model.category(p) else 'other', base)) for p in walk(folder)]
            if files:
                item = groups.setdefault(extra, dict(roots=[], files=[]))
                item['roots'].append(folder); item['files'].extend(files)
    result = [group('asiair', name, item['roots'], item['files'], 'ASIAIR') for name, item in sorted(groups.items())]
    return dict(kind='asiair', label='ZWO ASIAIR', root=str(base), groups=result) if result else None


# --- Siril work folder -------------------------------------------------------------------
def siril(path: Path):
    has_process = (path / 'process').is_dir()
    has_seq = any(p.suffix.lower() in ('.seq', '.ssf') for p in _children(path))
    if not (has_process or has_seq):
        return None
    def role(p, stems):
        rel = p.relative_to(path).parts
        low = p.name.lower()
        if rel[0].lower() == 'process' or p.suffix.lower() == '.seq' or re.match(r'^(r_|pp_|bkg_|a_|_)', low):
            if p.suffix.lower() in FITS and STACK.search(p.stem):
                return 'result'
            return 'intermediate'
        if p.suffix.lower() in FITS and (rel[0].lower() in ('lights', 'light', 'darks', 'flats', 'biases', 'offsets', 'darkflats') or CALIBRATION.search(low)):
            return 'frame'
        if p.suffix.lower() in FITS:
            return 'result'
        return None
    files = classify(path, role)
    obj = next((header(Path(f['path'])).get('OBJECT') for f in files if f['role'] == 'result'), None) or path.name
    return dict(kind='siril', label='Siril', root=str(path), groups=[group('siril', obj, [path], files, '')]) if files else None


# --- N.I.N.A. and plain folders -----------------------------------------------------------
def nina(path: Path):
    sample = next((p for p in _limited(path, 200) if p.suffix.lower() in FITS), None)
    if not sample or 'n.i.n.a' not in ' '.join(header(sample).values()).lower():
        return None
    plan = folder(path)
    plan.update(kind='nina', label='N.I.N.A.')
    return plan


def folder(path: Path):
    """Any folder: one group per first-level subfolder (or the folder itself)."""
    children = [p for p in _children(path) if p.is_dir()]
    roots = children if children and not any(p.is_file() and asset_model.category(p) for p in _children(path)) else [path]
    groups = []
    for root in roots:
        files = classify(root)
        for f in files:
            f['relative'] = Path(f['path']).relative_to(path).as_posix()
        if files:
            groups.append(group('folder', root.name, [root], files))
    return dict(kind='folder', label='Папка', root=str(path), groups=groups)


DETECTORS = (('seestar', seestar), ('dwarf', dwarf), ('asiair', asiair), ('siril', siril), ('vaonis', vaonis), ('nina', nina))
KINDS = {k for k, _ in DETECTORS} | {'folder'}


def detect(path, kind=None):
    """Plan for a folder: the requested detector, else the first that recognises it."""
    path = Path(path)
    if not path.is_dir():
        raise FileNotFoundError('Папката не е достъпна: ' + str(path))
    if kind and kind != 'auto':
        if kind not in KINDS:
            raise ValueError('Непознат източник.')
        found = folder(path) if kind == 'folder' else dict(DETECTORS)[kind](path)
        if not found:
            raise ValueError('Папката не изглежда като източник от избрания вид.')
        return found
    for _, detector in DETECTORS:
        found = detector(path)
        if found:
            return found
    return folder(path)


def recognise(path, depth=2):
    """Cheap check used for new drives: kind and folder, or None."""
    path = Path(path)
    queue = [(path, 0)]
    while queue:
        current, level = queue.pop(0)
        for kind, test in (('seestar', lambda p: (p / 'MyWorks').is_dir() or p.name.lower() == 'myworks'),
                           ('dwarf', lambda p: any(DWARF.match(c.name) for c in _children(p) if c.is_dir())),
                           ('asiair', lambda p: (p / 'Autorun').is_dir())):
            try:
                if test(current):
                    return dict(kind=kind, path=str(current))
            except OSError:
                continue
        if level < depth:
            queue.extend((c, level + 1) for c in _children(current) if c.is_dir() and not c.name.startswith(('.', '$', 'System Volume')))
    return None


def _children(path: Path):
    try:
        return sorted((p for p in Path(path).iterdir() if not p.is_symlink()), key=lambda p: p.name.lower())
    except OSError:
        return []


def _limited(path: Path, limit):
    try:
        for index, item in enumerate(walk(path)):
            if index >= limit:
                return
            yield item
    except ValueError:
        return
