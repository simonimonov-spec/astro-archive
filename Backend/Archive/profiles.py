"""Astronomer profiles: which files matter and how the database view is ordered.

A profile never changes the folders on disk (they keep the classic layout from
``structure.py``). It only chooses what an import takes along, which columns are
shown and the default sorting of the database view. Several can be active.
"""
from __future__ import annotations

PROFILES = {
    'deep-sky': dict(
        nameEn='Deep sky', descriptionEn='Frames, calibrations and stacks from an astronomy camera (NINA, ASIAIR, Siril).',
        name='Дълбок космос',
        description='Кадри, калибрации и стакове от астрономическа камера (NINA, ASIAIR, Siril).',
        categories=['frame', 'photo', 'xisf', 'log', 'chart', 'document'],
        columns=['object', 'night', 'filter', 'exposure', 'telescope'],
        view='object-night'),
    'smart-telescope': dict(
        nameEn='Smart telescope', descriptionEn='Seestar, Dwarf, Vespera, Stellina: frames, finished stacks and images.',
        name='Смарт телескоп',
        description='Seestar, Dwarf, Vespera, Stellina: кадри, готови стакове и снимки.',
        categories=['frame', 'photo', 'chart'],
        columns=['object', 'night', 'telescope', 'exposure'],
        view='object-night'),
    'planetary': dict(
        nameEn='Planets, Moon and Sun', descriptionEn='SER/AVI video, camera RAW and processed images.',
        name='Планети, Луна и Слънце',
        description='SER/AVI видео, RAW от фотоапарат и обработени снимки.',
        categories=['video', 'raw', 'photo', 'frame', 'log'],
        columns=['object', 'night', 'telescope', 'category'],
        view='category'),
    'photometry': dict(
        nameEn='Variable stars and photometry', descriptionEn='Filtered frames, measurement tables (AAVSO, CSV) and light curves.',
        name='Променливи звезди и фотометрия',
        description='Кадри с филтри, таблици с измервания (AAVSO, CSV) и светлинни криви.',
        categories=['frame', 'data', 'chart', 'document'],
        columns=['object', 'night', 'filter', 'exposure', 'category'],
        view='object-night'),
    'spectroscopy': dict(
        nameEn='Spectroscopy', descriptionEn='Spectral frames, 1D spectra and calibrations.',
        name='Спектроскопия',
        description='Спектрални кадри, 1D спектри и калибрации.',
        categories=['frame', 'spectrum', 'data', 'chart', 'log'],
        columns=['object', 'night', 'telescope', 'category'],
        view='object-night'),
}
DEFAULT = ['deep-sky', 'smart-telescope']


def active(settings) -> list[str]:
    chosen = settings.value.get('astronomerProfiles') or DEFAULT
    return [p for p in chosen if p in PROFILES] or list(DEFAULT)


def categories(settings) -> set[str]:
    """Union of the file categories that the active profiles import."""
    return {c for p in active(settings) for c in PROFILES[p]['categories']}


def validate(value) -> list[str]:
    if not isinstance(value, list) or not value or len(value) > len(PROFILES):
        raise ValueError('Избери поне един профил на астронома.')
    if any(p not in PROFILES for p in value):
        raise ValueError('Непознат профил на астронома.')
    return list(dict.fromkeys(value))


def describe(settings) -> dict:
    return dict(active=active(settings), profiles=[dict(id=k, **v) for k, v in PROFILES.items()])
