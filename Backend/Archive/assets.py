"""File types an astronomer keeps besides the analysable images.

Images readable by the pipeline (``IMAGES``) stay in the ``files`` table exactly
as before. Everything else that belongs to an observation (planetary videos,
camera RAW, spectra, photometry tables, charts, documents and logs) is listed in
the ``assets`` table so it can be searched and planned without ever reaching the
quality analysis or the viewer.
"""
from __future__ import annotations
import csv, datetime as dt, re, struct
from pathlib import Path
from Backend.Fits.images import FITS, IMAGES
from Backend.Foundation.branding import DATA_PREFIX, LEGACY_DATA_PREFIX

# category -> (suffixes, Bulgarian label)
CATEGORIES = {
    'frame': (tuple(sorted(FITS)), 'Кадри'),
    'photo': (('.png', '.jpg', '.jpeg', '.tif', '.tiff'), 'Снимки'),
    'xisf': (('.xisf',), 'XISF изображения'),
    'raw': (('.cr2', '.cr3', '.nef', '.arw', '.dng', '.raf', '.orf', '.rw2'), 'RAW от фотоапарат'),
    'video': (('.ser', '.avi', '.mov', '.mp4', '.mkv'), 'Видео (планети, Луна, Слънце)'),
    'spectrum': (('.spc', '.dat', '.spec'), 'Спектри'),
    'data': (('.csv', '.tsv', '.txt', '.json', '.xml', '.aavso'), 'Данни и фотометрия'),
    'chart': (('.svg', '.webp', '.gif'), 'Графики'),
    'document': (('.pdf', '.md', '.docx', '.odt', '.html'), 'Документи'),
    'log': (('.log', '.ssf', '.seq', '.xpsm'), 'Логове и скриптове'),
    'processed': (('.psd',), 'Обработени файлове'),
    'solve': (('.wcs', '.apm', '.ini'), 'Решения на полето'),
}
SUFFIXES = {suffix: category for category, (suffixes, _) in CATEGORIES.items() for suffix in suffixes}
ASSET_CATEGORIES = tuple(k for k in CATEGORIES if k not in ('frame', 'photo'))
LABELS = {k: v[1] for k, v in CATEGORIES.items()}
# Small text files are read to recognise photometry tables; never more than this.
TEXT_LIMIT = 256 * 1024


def internal(name) -> bool:
    """Files the program or Windows keeps beside the user's own; they are not listed."""
    return name.startswith('.') or name.lower() == 'desktop.ini' or name.lower().endswith(
        ('.coverage.fits', f'.{DATA_PREFIX}.json', f'.{LEGACY_DATA_PREFIX}.json'))


def category(path) -> str | None:
    """Category of a supported file, or None when the archive ignores it."""
    path = Path(path)
    if internal(path.name):
        return None
    suffix = path.suffix.lower()
    if suffix in IMAGES:
        return 'frame' if suffix in FITS else 'photo'
    return SUFFIXES.get(suffix)


def is_asset(path) -> bool:
    """True for supported files that are not pipeline images."""
    value = category(path)
    return value is not None and value not in ('frame', 'photo')


def _ser(path: Path) -> dict:
    """SER video header (planetary capture): frame count, size, camera, date."""
    with path.open('rb') as stream:
        head = stream.read(178)
    if len(head) < 178 or not head.startswith(b'LUCAM-RECORDER'):
        return {}
    width, height, depth, frames = struct.unpack_from('<iiii', head, 26)
    observer, instrument, telescope = (head[o:o + 40].split(b'\0')[0].decode('latin-1').strip() for o in (42, 82, 122))
    stamp = struct.unpack_from('<q', head, 170)[0]
    observed = ''
    if stamp > 0:
        try:
            observed = (dt.datetime(1, 1, 1, tzinfo=dt.timezone.utc) + dt.timedelta(microseconds=stamp // 10)).isoformat()
        except OverflowError:
            observed = ''
    result = dict(width=width, height=height, frames=frames, bitDepth=depth, observed=observed)
    if instrument:
        result['sensor'] = instrument
    if telescope:
        result['telescope'] = telescope
    if observer:
        result['observer'] = observer
    return result


def _table(path: Path) -> dict:
    """Columns of a small CSV/TXT table; recognises AAVSO and photometry exports."""
    if path.stat().st_size > TEXT_LIMIT * 40:
        return {}
    with path.open('r', encoding='utf-8-sig', errors='replace') as stream:
        text = stream.read(TEXT_LIMIT)
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return {}
    result = {}
    upper = text[:4000].upper()
    if '#TYPE=EXTENDED' in upper or '#TYPE=VISUAL' in upper:
        result['format'] = 'AAVSO'
        result['dataType'] = 'photometry'
    header = next((line for line in lines if not line.startswith('#')), '')
    delimiter = ',' if header.count(',') >= header.count('\t') and header.count(',') >= header.count(';') else '\t' if header.count('\t') >= header.count(';') else ';'
    try:
        columns = next(csv.reader([header], delimiter=delimiter))
    except csv.Error:
        columns = []
    columns = [c.strip()[:60] for c in columns if c.strip()][:40]
    if columns:
        result['columns'] = columns
        lowered = {c.lower() for c in columns}
        if lowered & {'jd', 'hjd', 'bjd', 'mag', 'magnitude', 'flux', 'rel_flux', 'airmass'}:
            result['dataType'] = 'photometry'
    star = re.search(r'#STARID=([^\n#]+)', text, re.I) or re.search(r'^#\s*OBJECT\s*[=:]\s*(.+)$', text, re.I | re.M)
    if star:
        result['object'] = star.group(1).strip()[:80]
    result['rows'] = max(0, sum(1 for line in lines if not line.startswith('#')) - (1 if columns else 0))
    return result


def inspect(path, hints=None) -> dict:
    """Metadata of a non-image asset. Hints (object, night, telescope) come from the source layout."""
    path = Path(path)
    stat = path.stat()
    kind = category(path) or 'document'
    meta = dict(kind=kind, category=kind, size=stat.st_size, mtime=stat.st_mtime_ns, name=path.name,
                created=dt.datetime.fromtimestamp(stat.st_mtime, dt.timezone.utc).isoformat())
    try:
        if path.suffix.lower() == '.ser':
            meta.update(_ser(path))
        elif kind in ('data', 'spectrum') and path.suffix.lower() in ('.csv', '.tsv', '.txt', '.dat', '.aavso'):
            meta.update(_table(path))
            if kind == 'data' and meta.get('dataType') == 'photometry':
                meta['tag'] = dict(kind='photometry', type='variable', label=None)
    except (OSError, ValueError, struct.error):
        meta['indexProblem'] = 'Заглавието на файла не може да се прочете.'
    for key, value in (hints or {}).items():
        if value not in (None, '') and not meta.get(key):
            meta[key] = value
    observed = str(meta.get('observed') or '')
    if observed and not meta.get('night'):
        try:
            stamp = dt.datetime.fromisoformat(observed.replace('Z', '+00:00'))
            meta['night'] = (stamp - dt.timedelta(hours=12)).date().isoformat()
        except ValueError:
            pass
    meta.setdefault('object', 'Неизвестен обект')
    meta.setdefault('night', '')
    meta.setdefault('telescope', '')
    return meta
