"""Analyses kept in an archive.

The archive made from the "Анализи" template is laid out kind → object → format:
"Качество/<object>/Данни/<name>.json" (the whole analysis, the only file it can be reopened
from), ".../Таблици/<name>.csv", ".../Диаграми/<name>.png" and ".../Кадри/<name>/" with one
link per frame; "Покритие/<object>/Карти/<name>.fits", ".../Диаграми/<name>.png" and
".../Данни/<name>.json". The links point at the original frames; nothing is copied unless
asked. A real symbolic link is used where the disk allows it, otherwise a Windows shortcut
(.lnk): FAT32 and exFAT disks cannot hold symbolic links.
"""
from __future__ import annotations
import csv, json, os, re, shutil, subprocess, tempfile, time
from pathlib import Path

TEMPLATE = 'analyses'
KIND = 'astro-archive-quality'
LINKS = 'Кадри'
COVERAGE_KIND = 'astro-archive-coverage'
KINDS = {'quality': 'Качество', 'coverage': 'Покритие'}
FOLDERS = {'json': 'Данни', 'csv': 'Таблици', 'png': 'Диаграми', 'fits': 'Карти'}
CSV_KEYS = ['id', 'name', 'decision', 'fwhm', 'fwhmY', 'hfr', 'roundness', 'eccentricity', 'stars', 'background', 'noise',
            'peakSnr', 'shiftX', 'shiftY', 'rotation', 'scale', 'registrationRms', 'recommended', 'statusText']


def archive_of(archives):
    """The first archive made from the "Анализи" template that has a folder."""
    return next((a for a in archives if a.get('template') == TEMPLATE and a.get('path')), None)


def new_archive(archives):
    """An "Анализи" archive record beside the user's other archives (same parent folder)."""
    from Backend.Archive.templates import TEMPLATES
    import copy, uuid
    others = [Path(a['path']) for a in archives if a.get('path')]
    parent = others[0].parent if others else Path.home() / 'Astro Archive'
    t = TEMPLATES[TEMPLATE]
    return dict(id='a-' + uuid.uuid4().hex[:10], name=t['name'], type=t['type'], storage='folder', importDefault='copy',
                accepts=list(t['accepts']), structure=copy.deepcopy(t['structure']), path=str(parent / 'Astro анализи'),
                template=TEMPLATE)


def clean(text, fallback='Анализ'):
    """A folder or file name Windows accepts."""
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', ' ', str(text or '')).strip(' .')
    return re.sub(r'\s+', ' ', text)[:120] or fallback


def default_name(result):
    frames = result.get('frames') or []
    objects = sorted({(f.get('meta') or {}).get('object') for f in frames if (f.get('meta') or {}).get('object')})
    nights = sorted({(f.get('meta') or {}).get('night') for f in frames if (f.get('meta') or {}).get('night')})
    kind = 'стакове' if result.get('kind') == 'stacks' else 'качество'
    return ' · '.join([' · '.join(objects[:2]) or 'Анализ', kind] + ([nights[-1]] if nights else []))


def write_csv(result, target):
    with Path(target).open('w', newline='', encoding='utf-8-sig') as stream:
        writer = csv.DictWriter(stream, fieldnames=CSV_KEYS, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(result['frames'])


def can_symlink(folder):
    """True when this folder's disk holds symbolic links (tested, not guessed)."""
    probe = Path(folder) / f'.link-test-{os.getpid()}'
    try:
        os.symlink(str(Path(folder)), probe, target_is_directory=True)
    except (OSError, NotImplementedError):
        return False
    try:
        probe.unlink()
    except OSError:
        os.rmdir(probe)  # Windows removes a folder link this way
    return True


def make_shortcuts(pairs):
    """Windows shortcuts (.lnk) for [(shortcut path, target path)], all in one PowerShell run."""
    if not pairs:
        return
    with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False, encoding='utf-8') as stream:
        json.dump([[str(a), str(b)] for a, b in pairs], stream, ensure_ascii=False)
        listing = stream.name
    script = ("$s=New-Object -ComObject WScript.Shell;"
              "foreach($p in (Get-Content -LiteralPath $args[0] -Raw -Encoding UTF8|ConvertFrom-Json)){"
              "$l=$s.CreateShortcut($p[0]);$l.TargetPath=$p[1];$l.Save()}")
    try:
        subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', '& {' + script + '}', listing],
                       check=True, capture_output=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=300)
    except subprocess.CalledProcessError as error:
        raise OSError('Преките пътища не се създадоха: ' + (error.stderr or b'').decode('utf-8', 'replace').strip()) from None
    finally:
        os.unlink(listing)


def place(root, kind, obj, name, formats, links=False):
    """The object folder of this kind and a file name not used yet by any of its formats."""
    base = Path(root) / KINDS[kind] / clean(obj, 'Без обект')
    stem, number = clean(name), 1
    def taken(stem):
        return any((base / FOLDERS[f] / f'{stem}.{f}').exists() for f in formats) or links and (base / LINKS / stem).exists()
    while taken(stem):
        number += 1
        stem = f'{clean(name)} ({number})'
    return base, stem


def _write(base, stem, fmt):
    folder = base / FOLDERS[fmt]
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f'{stem}.{fmt}'


def first_object(frames):
    return next(((f.get('meta') or {}).get('object') for f in frames if (f.get('meta') or {}).get('object')), None)


def save(result, root, name, paths, files=('json', 'csv', 'png'), frames='links', chart=None):
    """Write a quality analysis into the archive at `root` (Качество/<object>/<format>/<name>).

    paths: {frame id: original path}; frames: 'links' | 'list' | 'copy'; chart: PNG bytes.
    Returns the object folder, the written files and which kind of link was used.
    """
    frames_list = result.get('frames') or []
    files = [f for f in files if f != 'png' or chart]
    base, stem = place(root, 'quality', first_object(frames_list), name, files, links=frames != 'list')
    written = []
    kept = dict(result, frames=[dict({k: v for k, v in f.items() if k != 'starList'}, path=str(paths.get(f['id'], '')))
                                for f in frames_list])
    names = set()
    sources = []
    if frames in ('links', 'copy'):
        for frame in kept['frames']:
            if not frame['path']:
                raise ValueError('Липсва път до кадър от анализа.')
            source = Path(frame['path'])
            filename = source.name
            index = 1
            while filename.casefold() in names:
                index += 1
                filename = f'{source.stem} ({index}){source.suffix}'
            names.add(filename.casefold())
            frame['savedName'] = filename
            sources.append((source, filename))
    document = dict(kind=KIND, version=1, name=str(name), saved=time.time(), analysis=kept)
    if 'json' in files:
        target = _write(base, stem, 'json')
        target.write_text(json.dumps(document, ensure_ascii=False, allow_nan=False, default=str), encoding='utf-8')
        written.append(target)
    if 'csv' in files:
        target = _write(base, stem, 'csv')
        write_csv(result, target)
        written.append(target)
    if 'png' in files:
        target = _write(base, stem, 'png')
        target.write_bytes(chart)
        written.append(target)
    link_kind = None
    if frames in ('links', 'copy'):
        place_ = base / LINKS / stem
        place_.mkdir(parents=True)
        if frames == 'copy':
            from Backend.Foundation.runtime import digest, stream_digest
            for source, filename in sources:
                target = place_ / filename
                with source.open('rb') as src, target.open('xb') as dst:
                    sha = stream_digest(src, None, dst)
                if digest(target) != sha:
                    raise OSError('Копието не съвпада с оригинала.')
                shutil.copystat(source, target)
            link_kind = 'copy'
        elif can_symlink(place_):
            for source, filename in sources:
                os.symlink(str(source), place_ / filename)
            link_kind = 'symlink'
        else:
            make_shortcuts([(place_ / (filename + '.lnk'), source) for source, filename in sources])
            link_kind = 'shortcut'
    return dict(folder=str(base), files=[str(p) for p in written], links=link_kind)


def save_coverage(result, root, name, obj, chart=None):
    """Write a coverage into the archive at `root` (Покритие/<object>/<format>/<name>): the map
    (.fits, a copy of the one the program made), a picture (.png) and its data (.json)."""
    files = ['fits', 'json'] + (['png'] if chart else [])
    base, stem = place(root, 'coverage', obj, name, files)
    written = [_write(base, stem, 'fits')]
    shutil.copy2(result['path'], written[0])
    if chart:
        written.append(_write(base, stem, 'png'))
        written[-1].write_bytes(chart)
    info = {k: v for k, v in result.items() if k not in ('counts', 'seconds', 'path')}
    document = dict(kind=COVERAGE_KIND, version=1, name=str(name), saved=time.time(), coverage=info, map=written[0].name)
    written.append(_write(base, stem, 'json'))
    written[-1].write_text(json.dumps(document, ensure_ascii=False, default=str), encoding='utf-8')
    return dict(folder=str(base), files=[str(p) for p in written])


def coverage_map(path):
    """The map (.fits) beside a saved coverage's data, or None when the file is not a saved coverage."""
    try:
        value = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(value, dict) or value.get('kind') != COVERAGE_KIND:
        return None
    return Path(path).parent.parent / FOLDERS['fits'] / str(value.get('map') or Path(path).stem + '.fits')


def example_paths():
    """How the "Анализи" archive is laid out, for the preview when an archive is made."""
    name, obj = 'M31 · качество · 12.12', 'M31'
    q, c = f'Качество/{obj}', f'Покритие/{obj}'
    return [f'{q}/Данни/{name}.json', f'{q}/Таблици/{name}.csv', f'{q}/Диаграми/{name}.png',
            f'{q}/Кадри/{name}/M31_001.fits', f'{q}/Кадри/{name}/M31_002.fits',
            f'{c}/Карти/M31 · покритие.fits', f'{c}/Диаграми/M31 · покритие.png', f'{c}/Данни/M31 · покритие.json']


def read(path):
    """A saved analysis: {'name', 'saved', 'analysis'}; refuses any other JSON."""
    try:
        value = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise ValueError(f'Анализът не се прочете: {error}') from None
    if not isinstance(value, dict) or value.get('kind') != KIND or not isinstance((value.get('analysis') or {}).get('frames'), list):
        raise ValueError('Файлът не е запазен анализ на качеството.')
    return value


def analysis_for_link(path):
    """The saved analysis (.json) a link belongs to: Данни/<name>.json beside its Кадри/<name>/ folder
    (or, for analyses saved before the format folders, the .json beside the Кадри folder)."""
    path = Path(path)
    candidates = [path.parent.parent.parent / FOLDERS['json'] / (path.parent.name + '.json')] + sorted(path.parent.parent.glob('*.json'))
    return next((c for c in candidates if c.is_file()), None)


def for_link(path):
    """The original file a link stands for, and its row in the analysis beside it (or None)."""
    path = Path(path)
    name = path.name[:-4] if path.suffix.lower() == '.lnk' else path.name
    analysis, row = None, None
    candidates = [path.parent.parent.parent / FOLDERS['json'] / (path.parent.name + '.json')]
    candidates += sorted(path.parent.parent.glob('*.json'))  # analyses saved before the archive had format folders
    for candidate in candidates:
        if not candidate.is_file():
            continue
        try:
            analysis = read(candidate)
        except ValueError:
            continue
        row = next((f for f in analysis['analysis']['frames'] if (f.get('savedName') or Path(f.get('path') or f.get('name') or '').name) == name), None)
        if row:
            break
    if path.is_symlink():
        target = Path(os.path.realpath(path))
    elif row and row.get('path'):
        target = Path(row['path'])
    else:
        target = None
    return target, row, analysis
