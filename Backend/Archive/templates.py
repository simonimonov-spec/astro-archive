"""Built-in archive templates and the user's own templates."""
import copy, uuid
from Backend.Archive import formats

_TYPES = ('frames', 'stacks', 'photos')
_SIZES = ['frames', 'totalExposure', 'size']
_FRAME_FILES = ['exposure', 'observed', 'filter', 'size', 'sensor', 'resolution']
_STACK_FILES = ['frames', 'totalExposure', 'created', 'filter', 'sensor', 'telescope', 'size', 'resolution']
_PHOTO_FILES = ['created', 'sourceStackCount', 'telescopes', 'size', 'kind', 'resolution']


def _level(field, formula=None, icon='folder', columns=None):
    return dict(field=field, formula=formula or '{' + field + '}', icon=icon, columns=list(columns or _SIZES))


def _telescope():
    return _level('telescope', icon='telescope', columns=_SIZES + ['realTelescope'])


def _object(columns=None):
    return _level('object', icon='object', columns=columns)


def _night():
    return _level('night', 'Наблюдателна нощ {night}', 'day')


def _tree(levels, files):
    return dict(style='tree', levels=levels, fileFormula='{filename}', fileColumns=list(files))


def _template(name, kind, accepts, structure):
    return dict(name=name, type=kind, accepts=list(accepts), structure=structure)


TEMPLATES: dict[str, dict] = {
    'frames': _template('Кадри', 'frames', ('fits', 'xisf', 'raw', 'wcs', 'logs'),
                        _tree([_telescope(), _object(), _night()], _FRAME_FILES)),
    'stacks': _template('Стакове', 'stacks', ('fits', 'xisf', 'tiff', 'projects'),
                        _tree([_telescope(), _object(['stacks', 'frames', 'totalExposure', 'size'])], _STACK_FILES)),
    'photos': _template('Снимки', 'photos', ('tiff', 'psd', 'jpgpng'),
                        _tree([_object(['files', 'created'])], _PHOTO_FILES)),
    'smart': _template('Умен архив', 'frames', ('fits', 'jpgpng', 'video'),
                       _tree([_telescope(), _object(), _night()], _FRAME_FILES)),
    'planetary': _template('Планетарен архив', 'frames', ('ser', 'video', 'raw', 'tiff', 'jpgpng'),
                           _tree([_object(), _night(), _level('kind')], _FRAME_FILES)),
    'photometry': _template('Фотометрия', 'frames', ('fits', 'photometry', 'logs'),
                            _tree([_object(), _night(), _level('filter')], _FRAME_FILES)),
    'spectroscopy': _template('Спектроскопия', 'frames', ('fits', 'spectra', 'logs'),
                              _tree([_object(), _night(), _level('imagetype')], _FRAME_FILES)),
    'mixed': _template('Смесен архив', 'frames', tuple(formats.GROUPS),
                       dict(style='type', levels=[], fileFormula='{filename}', fileColumns=['kind', 'size'])),
    'documents': _template('Документи', 'photos', ('documents', 'jpgpng', 'photometry'),
                           dict(style='flat', levels=[], fileFormula='{filename}', fileColumns=['kind', 'size'])),
    # Dark, flat and bias (Backend/Archive/calibration.py): camera / kind / what they were taken with, and the night of a flat.
    'calibration': _template('Калибрация', 'frames', ('fits', 'xisf', 'raw'),
                             _tree([_level('camera'), _level('imagetype', icon='kind'), _level('conditions', icon='conditions'), dict(_night(), only=['flat'])], _FRAME_FILES)),
    # Saved analyses, kind → object → format: quality (.json, .csv, .png, links to the frames) and coverage (.fits map, .png, .json).
    'analyses': _template('Анализи', 'photos', ('fits', 'projects', 'photometry', 'jpgpng', 'documents'),
                          dict(style='flat', levels=[], fileFormula='{filename}', fileColumns=['kind', 'size'])),
}


def legacy_structure(kind):
    """Structure of a built-in kind exactly as stored before templates existed (no style key)."""
    kind = kind if kind in _TYPES else 'frames'
    result = copy.deepcopy(TEMPLATES[kind]['structure'])
    result.pop('style')
    return dict(version=1, preset=kind, **result)


def _own(settings):
    value = settings.value.get('archiveTemplates', [])
    return [t for t in value if isinstance(t, dict)] if isinstance(value, list) else []


def list_templates(settings) -> list[dict]:
    built_in = [dict(copy.deepcopy(value), id=key, builtIn=True) for key, value in TEMPLATES.items()]
    return built_in + copy.deepcopy(_own(settings))


def save_user_template(settings, name, archive) -> dict:
    name = str(name or '').strip()
    if not name:
        raise ValueError('Напиши име на шаблона.')
    if len(name) > 80:
        raise ValueError('Името на шаблона може да е до 80 знака.')
    taken = {str(t.get('name', '')).strip().casefold() for t in list_templates(settings)}
    if name.casefold() in taken:
        raise ValueError('Вече има шаблон с това име. Избери друго име.')
    archive = archive if isinstance(archive, dict) else {}
    kind = archive.get('type')
    if kind not in _TYPES:
        raise ValueError('Непознат вид архив.')
    accepts = archive.get('accepts')
    if accepts is not None:
        if not isinstance(accepts, list) or any(a not in formats.GROUPS for a in accepts):
            raise ValueError('Непознат формат в шаблона.')
        accepts = list(accepts)
    layout = archive.get('structure')
    if not isinstance(layout, dict):
        raise ValueError('Шаблонът няма подредба.')
    from Backend.Archive import structure
    layout = structure.validate(layout, kind)
    template = dict(id='user-' + uuid.uuid4().hex[:8], name=name, type=kind, accepts=accepts, structure=layout)
    settings.value['archiveTemplates'] = _own(settings) + [template]
    settings.save()
    return copy.deepcopy(template)


def delete_user_template(settings, ident) -> None:
    if not str(ident).startswith('user-'):
        raise ValueError('Вграден шаблон не може да се изтрие.')
    own = _own(settings)
    settings.value['archiveTemplates'] = [t for t in own if t.get('id') != ident]
    settings.save()
