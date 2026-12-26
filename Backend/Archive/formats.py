"""Format groups of custom archives and the fields each group can fill in by itself."""
from __future__ import annotations

from pathlib import Path

_FULL = ('object', 'night', 'telescope', 'camera', 'filter', 'imagetype', 'exposure', 'gain', 'binning',
         'year', 'constellation', 'kind')
_BASIC = ('object', 'night', 'telescope', 'year', 'kind')


def _group(label, suffixes, fields):
    return dict(label=label, suffixes=tuple(suffixes), fields=frozenset(fields))


GROUPS: dict[str, dict] = {
    'fits': _group('FITS', ('.fit', '.fits', '.fts', '.fz'), _FULL),
    'xisf': _group('XISF', ('.xisf',), _FULL),
    'raw': _group('RAW от фотоапарат', ('.cr2', '.cr3', '.nef', '.arw', '.dng', '.raf', '.orf', '.rw2'),
                  _BASIC + ('camera', 'exposure', 'gain')),
    'ser': _group('SER видео', ('.ser',), _BASIC + ('camera',)),
    'video': _group('Видео', ('.avi', '.mov', '.mp4', '.mkv'), _BASIC),
    'tiff': _group('TIFF', ('.tif', '.tiff'), _BASIC),
    'psd': _group('Photoshop (PSD)', ('.psd',), _BASIC),
    'jpgpng': _group('JPG, PNG и други снимки', ('.jpg', '.jpeg', '.png', '.webp', '.gif'), _BASIC),
    'spectra': _group('Спектри', ('.spc', '.dat', '.spec'), _BASIC),
    'photometry': _group('Фотометрия', ('.csv', '.tsv', '.aavso'), _BASIC),
    'projects': _group('Проекти и скриптове', ('.seq', '.ssf', '.xpsm', '.json'), _BASIC),
    'logs': _group('Логове', ('.log', '.txt'), _BASIC),
    'wcs': _group('Решения на полето', ('.wcs', '.apm', '.ini'), _BASIC),
    'documents': _group('Документи', ('.pdf', '.docx', '.odt', '.md', '.html', '.svg', '.xml'), ('kind', 'year')),
}
_BY_SUFFIX = {suffix: key for key, group in GROUPS.items() for suffix in group['suffixes']}


def group_of(path) -> str | None:
    """Group id of a file by its extension, or None for an unsupported file."""
    path = Path(str(path))
    if path.name.lower() == 'desktop.ini':
        return None
    return _BY_SUFFIX.get(path.suffix.lower())


def accepts(archive: dict, path) -> bool:
    """True when the archive takes this file; accepts=None means every format."""
    allowed = archive.get('accepts')
    return allowed is None or group_of(path) in allowed


def unsupported(accepts: list[str] | None, fields: list[str]) -> dict[str, list[str]]:
    """For each field, the accepted groups that cannot fill it in by themselves."""
    if accepts is not None and not isinstance(accepts, list):
        raise ValueError('Приеманите формати трябва да са списък.')
    groups = list(GROUPS) if accepts is None else [key for key in accepts if key in GROUPS]
    result = {}
    for field in fields:
        missing = sorted(key for key in groups if field not in GROUPS[key]['fields'])
        if missing:
            result[field] = missing
    return result
