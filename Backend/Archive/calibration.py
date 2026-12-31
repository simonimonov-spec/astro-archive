"""Dark, flat and bias frames: which of them fit the lights of a folder.

A dark must have the camera, frame size, binning, gain, offset, exposure and set temperature (to the degree) of the
lights; a flat the camera, frame size, binning, telescope and filter; a bias the camera, frame size, binning, gain and
offset of the flats. Of several sessions that fit, the one nearest in time is taken. These are the keys of the master
libraries of Siril (https://siril.readthedocs.io/en/stable/Pathparsing.html, .../preprocessing/calibration.html) and
the choice by date of ASTAP (https://www.hnsky.org/astap.htm, tabs Darks and Flats). A dark with the exposure of the
flats serves them instead of a bias. A value that a header does not have is unknown: the frame is then not said to
fit. Nothing is read from the disk, only the catalogue.

They stand in an archive of their own (the template „Калибрация“): camera / kind / what they were taken with."""
from __future__ import annotations
from collections import Counter
import datetime as dt
import json
import math
import re

from Backend.Archive.foreign import is_foreign
from Backend.Archive.kinds import CALIBRATION, file_kind

UNKNOWN = 'неизвестно'
HIDDEN = 'Неизвест'  # how the index names what a header does not say
SELECT = """SELECT f.id, f.archive, f.relative, f.c_kind AS kind, f.c_night AS night, f.c_observed AS observed, f.c_filter AS filter, f.c_exposure AS exposure, f.c_telescope AS telescope,
 json_extract(f.meta,'$.width') AS width, json_extract(f.meta,'$.height') AS height, json_extract(f.meta,'$.headers.INSTRUME') AS camera, json_extract(f.meta,'$.headers.TELESCOP') AS named,
 json_extract(f.meta,'$.headers.GAIN') AS gain, coalesce(json_extract(f.meta,'$.headers.OFFSET'),json_extract(f.meta,'$.headers.BLKLEVEL')) AS offset,
 json_extract(f.meta,'$.headers.XBINNING') AS binx, json_extract(f.meta,'$.headers.YBINNING') AS biny,
 json_extract(f.meta,'$.headers."SET-TEMP"') AS setpoint, json_extract(f.meta,'$.headers."CCD-TEMP"') AS sensor
 FROM files f LEFT JOIN decisions d ON d.file=f.id WHERE f.deleted=0 AND """
SQL = SELECT + "coalesce(d.decision,'')<>'excluded' AND "


def number(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def degree(value):
    """A set temperature to the whole degree, or None."""
    value = number(value)
    return None if value is None else math.floor(value + .5)


def kind_of(meta, name, folders=()):
    """dark, flat or bias, or None. The header says it; when it is silent, the name of the file or of its folder."""
    headers = meta.get('headers') or {}
    if 'light' in f"{headers.get('IMAGETYP') or ''} {headers.get('FRAME') or ''}".lower():
        return None
    kind = file_kind(name, meta.get('kind') or '', folders)
    return kind if kind in CALIBRATION else None


def conditions(kind, meta):
    """What a frame was taken with, in one line: the name of its folder."""
    headers = meta.get('headers') or {}
    seconds, gain, offset, held = number(meta.get('exposure')), number(headers.get('GAIN')), number(headers.get('OFFSET', headers.get('BLKLEVEL'))), degree(headers.get('SET-TEMP'))
    camera = [gain is not None and f'G{gain:g}', offset is not None and f'O{offset:g}']
    parts = {'dark': [seconds is not None and f'{seconds:g} s', *camera, held is not None and f'{held} °C'], 'bias': camera, 'flat': [meta.get('telescope'), meta.get('filter')]}[kind]
    binning = [int(number(headers.get(key)) or 1) for key in ('XBINNING', 'YBINNING')]
    return ' · '.join(str(part) for part in [*parts, binning != [1, 1] and 'bin {}x{}'.format(*binning)] if part)


def read(name):
    """What the name of such a folder says: dict(gain, offset, held, rest); `rest` are the other parts of it."""
    found = dict(gain='', offset='', held='', rest=[])
    for part in name.split(' · '):
        key = next((key for key, rule in (('gain', r'G[\d.]+'), ('offset', r'O[\d.]+'), ('held', r'-?\d+ °C')) if re.fullmatch(rule, part)), None)
        if key:
            found[key] = part[1:] if key != 'held' else degrees(int(part[:-3]))
        else:
            found['rest'].append(part)
    return found


def degrees(value):
    return f'{value:g} °C'.replace('-', '−')


def waiting(catalog, archive):
    """The dark, flat and bias frames of an ordinary archive that stand under „Неизвестен обект“ and were not placed by hand."""
    return [row for kind in CALIBRATION for row in catalog.query(dict(archive=archive, kind=kind))
            if str(row['meta'].get('object') or HIDDEN).startswith(HIDDEN) and not row['meta'].get('manual')]


def own(archives):
    """The ordinary archives of frames: with files of their own, and nobody else's."""
    return [a for a in archives if a.get('type') == 'frames' and a.get('path') and a.get('storage', 'folder') in ('folder', 'program')
            and not (a.get('hidden') or a.get('ownerPlugin') or a.get('sharedSource') or is_foreign(a['id']))]


def home(archives):
    """The archive of the calibration frames, or None."""
    return next((a['id'] for a in own(archives) if a.get('template') == 'calibration'), None)


def _frame(row):
    """What decides whether two frames go together."""
    folders = row['relative'].split('/')
    text = lambda key: str(row[key] or '').strip()
    telescope = text('telescope')  # without a name in the header the index puts the camera there
    if telescope.startswith(HIDDEN) or not text('named') and telescope == text('camera'):
        telescope = ''
    return dict(id=row['id'], archive=row['archive'], relative=row['relative'], kind=file_kind(folders[-1], row['kind'] or '', folders[:-1]), night=text('night'), taken=text('observed')[:10] or text('night'),
                camera=text('camera'), telescope=telescope, filter=text('filter'), exposure=number(row['exposure']),
                gain=number(row['gain']), offset=number(row['offset']), size=(row['width'], row['height']), binning=(int(number(row['binx']) or 1), int(number(row['biny']) or 1)),
                setpoint=degree(row['setpoint']), sensor=number(row['sensor']))


def frames(store, ids):
    """{id: the frame as choose() takes it}, the ones turned down too."""
    with store.db() as db:
        return {r['id']: _frame(r) for r in db.execute(SELECT + 'f.id IN (SELECT value FROM json_each(?))', (json.dumps(list(ids)),))}


def _sessions(frames, *keys):
    """Frames that are the same in all of `keys`, as one: [(their first frame, all of them)]."""
    found = {}
    for frame in frames:
        found.setdefault(tuple(frame[key] for key in keys), []).append(frame)
    return [(group[0], group) for group in found.values()]


def _days(a, b):
    try:
        return (dt.date.fromisoformat(a[:10]) - dt.date.fromisoformat(b[:10])).days
    except ValueError:
        return None


def _row(label, wanted, found, text):
    """(label, what is shown, yes | no | unknown)."""
    if wanted in (None, '') or found in (None, ''):
        return label, UNKNOWN if found in (None, '') else text(found), 'unknown'
    return (label, text(found), 'yes') if wanted == found else (label, f'{text(found)}, а трябва {text(wanted)}', 'no')


def compare(kind, light, other):
    """Every condition: [(label, what is shown, yes | no | unknown | info)]. `light`: the frame that is to be calibrated."""
    seconds = lambda v: f'{v:g} s'
    size, binning, pair = (lambda v: f'{v[0]} × {v[1]}'), (lambda v: f'{v[0]}×{v[1]}'), (lambda v: ' · '.join(UNKNOWN if x is None else f'{x:g}' for x in v))
    rows = [_row('Камера', light['camera'], other['camera'], str)]
    if light['size'] != other['size']:
        rows.append(_row('Размер', light['size'], other['size'], size))
    if kind == 'flat':
        rows.append(_row('Телескоп', light['telescope'], other['telescope'], str))
        both = not light['filter'] and not other['filter']  # a camera without a wheel writes no filter
        rows.append(('Филтър', 'няма', 'yes') if both else _row('Филтър', light['filter'], other['filter'], str))
    else:
        if kind == 'dark':
            rows.append(_row('Експозиция', light['exposure'], other['exposure'], seconds))
        wanted, found = (light['gain'], light['offset']), (other['gain'], other['offset'])
        differ = any(a is not None and b is not None and a != b for a, b in zip(wanted, found))
        rows.append(('Gain · offset', pair(found), 'unknown') if None in wanted + found and not differ else _row('Gain · offset', wanted, found, pair))
        if kind == 'dark' and light['setpoint'] is None and other['setpoint'] is None:  # no cooling: nothing to hold it to
            if other['sensor'] is not None:
                rows.append(('Температура', degrees(round(other['sensor'])), 'info'))
        elif kind == 'dark':
            rows.append(_row('Температура', light['setpoint'], other['setpoint'], degrees))
    rows.append(_row('Binning', light['binning'], other['binning'], binning))
    return rows


def choose(kind, light, frames):
    """The session that fits `light`, else the nearest to that: state fits | unsure | none, count, rows, its night,
    how many days before the light it is, the nights of the others that fit, and where the frames are."""
    keys = ('camera', 'size', 'binning', 'night') + (('telescope', 'filter') if kind == 'flat' else ('gain', 'offset', 'setpoint') + (('exposure',) if kind == 'dark' else ()))
    ranked = []
    for first, group in _sessions([f for f in frames if f['kind'] == kind and f['camera'] == light['camera']], *keys):
        rows, days = compare(kind, light, first), 0 if first['night'] == light['night'] else _days(light['night'], first['night' if kind == 'flat' else 'taken'])
        states = Counter(row[2] for row in rows)
        apart = abs(math.log((first['exposure'] or 1e-6) / (light['exposure'] or 1e-6))) if kind == 'dark' else 0  # 120 s is nearer to 60 s than 2 s
        ranked.append(((states['no'], states['unknown'], apart, 10 ** 6 if days is None else abs(days), first['night']), rows, days, first, group))
    if not ranked:
        return dict(state='none', count=0, rows=[], night='', taken='', days=None, others=[], files=[])
    ranked.sort(key=lambda found: found[0])
    (no, unknown, *_), rows, days, first, group = ranked[0]
    state = 'none' if no else 'unsure' if unknown else 'fits'
    others = sorted({f[3]['night' if kind == 'flat' else 'taken'] for f in ranked[1:] if f[0][:2] == (0, 0)} - {first['night' if kind == 'flat' else 'taken']}) if state == 'fits' else []
    return dict(state=state, count=len(group), rows=rows, night=first['night'], taken=first['taken'], days=days, others=others, files=[(f['archive'], f['relative']) for f in group])


def needs(catalog, archive, relative):
    """What the lights standing in a folder need, and what the archives have for them; [] when there are no lights in
    it, or not one calibration frame from their camera. Each: kind (dark, flat, bias, darkflat), light (the first of the
    frames it is for), lights (how many they are) and what choose() says."""
    with catalog.store.db() as db:  # '0' comes after '/': these are the paths in the folder, those of its folders left out
        inside = [_frame(r) for r in db.execute(SQL + "f.archive=? AND f.relative>=? AND f.relative<? AND instr(substr(f.relative,?),'/')=0",
                                                (archive, relative + '/', relative + '0', len(relative) + 2))]
        lights = [f for f in inside if f['kind'] == 'light' and f['camera']]
        if not lights:
            return []
        ids = [a['id'] for a in own(catalog.settings.value['archives'])]
        frames = [_frame(r) for r in db.execute(SQL + f"f.archive IN ({','.join('?' * len(ids))}) AND (f.c_kind IN ('dark','flat','bias') OR f.archive=?)",
                                                [*ids, home(catalog.settings.value['archives'])])]
    frames = [f for f in frames if f['kind'] in CALIBRATION]
    cameras = {f['camera'] for f in frames}
    lights = [f for f in lights if f['camera'] in cameras]
    found, chosen = [], []
    def need(kind, light, group):
        found.append(dict(kind=kind, light=light, lights=len(group)) | choose(kind, light, frames))
        return found[-1]
    for light, group in sorted(_sessions(lights, 'camera', 'size', 'binning', 'gain', 'offset', 'exposure', 'setpoint'), key=lambda s: -(s[0]['exposure'] or 0)):
        need('dark', light, group)
    for light, group in sorted(_sessions(lights, 'camera', 'size', 'binning', 'telescope', 'filter'), key=lambda s: s[0]['filter']):
        flat = need('flat', light, group)
        if flat['state'] == 'fits':
            chosen.append(flat)
    at = {(f['archive'], f['relative']): f for f in frames}
    flats = [at[file] for flat in chosen for file in flat['files']]
    for flat, group in _sessions(flats, 'camera', 'size', 'binning', 'gain', 'offset', 'setpoint', 'exposure'):  # each kind of flat once
        dark = choose('dark', flat, frames)
        if dark['state'] == 'fits':
            found.append(dict(kind='darkflat', light=flat, lights=len(group)) | dark)
    if not any(n['kind'] == 'darkflat' for n in found):
        for one, group in _sessions(flats or lights, 'camera', 'size', 'binning', 'gain', 'offset'):
            bias = choose('bias', one, frames)
            if flats or bias['state'] == 'fits':  # without flats there is nothing that waits for a bias
                found.append(dict(kind='bias', light=one, lights=len(group)) | bias)
    return found
