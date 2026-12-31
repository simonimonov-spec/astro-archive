"""What was collected for an object: time, frames and nights by filter, and the text for AstroBin.

AstroBin's import (https://welcome.astrobin.com/importing-acquisitions-from-csv) takes a line for each night and
filter: only "number" and "duration" are required, and "filter" is the number of the filter in its own database.
"""
from __future__ import annotations
import csv, io, json, statistics
from Backend.Archive import calibration as rules
from Backend.Archive.foreign import OWN
from Backend.Archive.usage import measures

HEADERS = ('GAIN', 'XBINNING', 'FOCRATIO', 'APERTURE', 'APTDIA', 'FOCALLEN', 'SET-TEMP', 'IMAGETYP', 'INSTRUME')
COLUMNS = ('date', 'filter', 'number', 'duration', 'binning', 'gain', 'sensorCooling', 'fNumber', 'darks', 'flats', 'flatDarks', 'bias', 'meanFwhm')
CALIBRATION = ('darks', 'flats', 'flatDarks', 'bias')
# What a set must share with the lights, also when neither header says it: the kind in calibration.py and the values.
SAME = dict(darks=('dark', ('gain', 'exposure')), flats=('flat', ('filter',)), flatDarks=('dark', ()), bias=('bias', ('gain',)))


def calibration_kind(imagetyp):
    """'darks', 'flats', 'flatDarks', 'bias' or None, from the IMAGETYP of the header."""
    text = str(imagetyp or '').lower().replace(' ', '').replace('_', '').replace('-', '')
    if 'flat' in text:
        return 'flatDarks' if 'dark' in text else 'flats'
    return 'darks' if 'dark' in text else 'bias' if 'bias' in text or 'offset' in text else None


def _number(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if value == value and abs(value) != float('inf') else None


def f_number(headers, telescope=''):
    """The focal ratio. APERTURE is not a standard key: Seestar writes the ratio there, other programs a size."""
    ratio, diameter, focal = (_number(headers.get(k)) for k in ('FOCRATIO', 'APTDIA', 'FOCALLEN'))
    if not ratio and diameter and focal:
        ratio = focal / diameter
    if not ratio and (str(headers.get('INSTRUME') or '').startswith('Seestar') or telescope.startswith(('S30', 'S50', 'Seestar'))):
        ratio = _number(headers.get('APERTURE'))
    return round(ratio, 2) if ratio and .5 < ratio < 100 else None


def objects(store):
    """The objects with frames or stacks: [(name, frames, stacks)]."""
    with store.db() as db:
        rows = db.execute("""SELECT c_object,sum(c_kind='frame'),sum(c_kind='stack') FROM files
            WHERE deleted=0 AND """ + OWN + """ AND c_object IS NOT NULL AND c_object!='' GROUP BY c_object ORDER BY c_object COLLATE NOCASE""").fetchall()
    return [(r[0], r[1] or 0, r[2] or 0) for r in rows if r[1] or r[2]]


def _read(store, where, args):
    fields = ','.join(f"'$.headers.\"{k}\"'" for k in HEADERS)
    with store.db() as db:
        rows = db.execute(f"""SELECT f.id,c_telescope,c_night,c_kind,c_filter,c_exposure,d.decision,json_extract(meta,'$.frames'),
            json_extract(meta,{fields}) FROM files f LEFT JOIN decisions d ON d.file=f.id WHERE f.deleted=0 AND f.{OWN} AND {where}""", args).fetchall()
    return [dict(id=r[0], telescope=r[1] or '', night=r[2] or '', kind=r[3], filter=r[4] or '', exposure=_number(r[5]), decision=r[6],
                 count=int(_number(r[7]) or 1), headers=dict(zip(HEADERS, json.loads(r[8])))) for r in rows]


def _sets(store, lights, skip_excluded):
    """The calibration frames of the cameras and telescopes of these lights: {kind: {the values of SAME: [(record, frame)]}}."""
    telescopes, cameras = {r['telescope'] for r in lights}, {r['headers']['INSTRUME'] for r in lights} - {None, ''}
    marks = lambda values: ','.join('?' * len(values)) or "''"
    records = _read(store, f"""(c_telescope IN ({marks(telescopes)}) OR json_extract(meta,'$.headers.INSTRUME') IN ({marks(cameras)}))
        AND (c_kind IN ('dark','flat','bias') OR lower(coalesce(json_extract(meta,'$.headers.IMAGETYP'),'')) GLOB '*[dfbo][ali][raf]*')""", [*telescopes, *cameras])
    frames, found = rules.frames(store, [r['id'] for r in records]), {kind: {} for kind in CALIBRATION}
    for r in records:
        kind = calibration_kind(r['headers']['IMAGETYP']) or dict(dark='darks', flat='flats', bias='bias').get(r['kind'])
        if kind and not (skip_excluded and r['decision'] == 'excluded'):
            found[kind].setdefault(tuple(frames[r['id']][key] for key in SAME[kind][1]), []).append((r, frames[r['id']]))
    return found


def _with(kind, telescope, light, sets, stacked):
    """The set that goes with `light`: the one the row above a night takes (calibration.py), but a value that a header
    does not have is no obstacle. The camera decides, and the telescope only when one of the two names no camera."""
    name, keys = SAME[kind]
    near = [(r, dict(f, kind=name, camera=light['camera'], size=light['size'] if stacked else f['size'])) for r, f in sets[kind].get(tuple(light[key] for key in keys), [])
            if (f['camera'] == light['camera'] if f['camera'] and light['camera'] else r['telescope'] == telescope)]
    if kind == 'flatDarks':
        return near
    found = rules.choose(name, light, [f for _, f in near])
    files = set(found['files']) if found['state'] != 'none' else ()
    return [(r, f) for r, f in near if (f['archive'], f['relative']) in files]


def report(store, name, night=None, skip_excluded=True):
    """Rows by night, telescope, filter, exposure, gain and binning. An object that has only stacks is told from
    them: their headers hold how many frames went in. Both together would count the same light twice."""
    found = _read(store, 'c_object=?', (name,))
    lights = [r for r in found if r['kind'] == 'frame' and not calibration_kind(r['headers']['IMAGETYP'])]
    from_stacks = not lights
    if from_stacks:
        lights = [r for r in found if r['kind'] == 'stack']
    nights = sorted({r['night'] for r in lights if r['night']})
    if night:
        lights = [r for r in lights if r['night'] == night]
    left_out = sum(r['decision'] == 'excluded' for r in lights) if skip_excluded else 0
    if skip_excluded:
        lights = [r for r in lights if r['decision'] != 'excluded']
    sharp = {} if from_stacks else measures(store, [r['id'] for r in lights])
    groups = {}
    for r in lights:
        h = r['headers']
        key = r['night'], r['telescope'], r['filter'], r['exposure'] or 0, _number(h['GAIN']), int(_number(h['XBINNING']) or 1)
        groups.setdefault(key, []).append(r)
    telescopes = sorted({r['telescope'] for r in lights})
    sets, first = _sets(store, lights, skip_excluded), rules.frames(store, [group[0]['id'] for group in groups.values()])
    rows, every = [], []
    for key, group in sorted(groups.items(), key=lambda g: tuple(str(k) for k in g[0])):
        date, telescope, filter_, exposure, gain, binning = key
        widths = []
        for r in group:
            value = sharp.get(r['id'])
            if value and value[0]:
                widths.append((value[0], value[3]))
        scaled = [w * s for w, s in widths if s]
        every += [(w, w * s if s else None) for w, s in widths]
        cooling = [t for t in (_number(r['headers']['SET-TEMP']) for r in group) if t is not None]
        number = sum(r['count'] for r in group)
        row = dict(night=date, telescope=telescope, filter=filter_, exposure=exposure, gain=gain, binning=binning, number=number, seconds=number * exposure,
                   fwhm=statistics.fmean(scaled) if scaled else None, fNumber=f_number(group[0]['headers'], telescope),
                   sensorCooling=round(statistics.median(cooling)) if cooling else None)
        light = first[group[0]['id']]
        flats = _with('flats', telescope, light, sets, from_stacks)
        for kind in CALIBRATION:  # a bias is for the flats, when there are any
            taken = flats if kind == 'flats' else _with(kind, telescope, flats[0][1] if flats and kind == 'bias' else light, sets, from_stacks)
            row[kind] = sum(r['count'] for r, _ in taken)
        rows.append(row)
    seconds = [s for _, s in every if s]
    return dict(object=name, nights=nights, rows=rows, stacks=from_stacks, leftOut=left_out, telescopes=telescopes,
                number=sum(r['number'] for r in rows), seconds=sum(r['seconds'] for r in rows), shown=len({r['night'] for r in rows if r['night']}),
                fwhm=statistics.median(seconds) if seconds else None, fwhmPixels=statistics.median(w for w, _ in every) if every else None,
                calibration={kind: max((r[kind] for r in rows), default=0) for kind in CALIBRATION})


def _text(value):
    return '' if value is None or value == '' else f'{value:.10g}' if isinstance(value, float) else str(value)


def astrobin(made, filters):
    """The text to paste into AstroBin. ``filters``: {filter_key: number in AstroBin's database}. A column that
    would be empty in every line is left out."""
    lines = []
    for r in made['rows']:
        if r['number'] and r['exposure']:
            lines.append(dict(date=r['night'], filter=filters.get(filter_key(r)) or '', number=r['number'], duration=r['exposure'], binning=r['binning'],
                              gain=r['gain'], sensorCooling=r['sensorCooling'], fNumber=r['fNumber'], meanFwhm=round(r['fwhm'], 2) if r['fwhm'] else None,
                              **{k: r[k] or None for k in CALIBRATION}))
    columns = [c for c in COLUMNS if c in ('number', 'duration') or any(_text(line[c]) for line in lines)]
    return '\n'.join([','.join(columns)] + [','.join(_text(line[c]) for c in columns) for line in lines])


def filter_key(row):
    """The same name can be another filter in another telescope, so both are remembered."""
    return f"{row['telescope']}|{row['filter']}"


def table(made):
    """The report as CSV text for a spreadsheet."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator='\r\n')
    writer.writerow(['Обект', 'Нощ', 'Телескоп', 'Филтър', 'Кадри', 'Експозиция [s]', 'Общо [s]', 'Gain', 'Binning', 'FWHM ["]', 'Dark', 'Flat', 'Bias'])
    for r in made['rows']:
        writer.writerow([made['object'], r['night'], r['telescope'], r['filter'], r['number'], _text(r['exposure']), _text(r['seconds']), _text(r['gain']), r['binning'],
                         f"{r['fwhm']:.2f}" if r['fwhm'] else '', r['darks'], r['flats'], r['bias']])
    return out.getvalue()
