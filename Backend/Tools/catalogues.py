"""What the catalogues say about a place of the sky, for Backend/Tools/pointing.py.

Stars: Gaia DR3 (ESA, GAVO, or a VizieR mirror). Names: SIMBAD by the exact Gaia number, never "the nearest
object"; beside it the HD index (IV/27A), Tycho-2 (I/259) and the variable stars of AAVSO (B/vsx). Galaxies:
HyperLeda (VII/237). Nebulae and clusters: NGC 2000.0 (VII/118). Comets, asteroids and planets: SkyBoT (IMCCE).
Orbits of satellites: SatChecker (IAU CPS).
The requests carry a place on the sky, the time of the picture and catalogue names; never the observer's place."""
from __future__ import annotations
import functools, json, math, re, urllib.parse
import numpy as np
from Backend.Tools import solver

STAR = np.dtype([('id', 'i8')] + [(name, 'f8') for name in ('ra', 'dec', 'g', 'colour', 'plx', 'e_plx', 'pmra', 'pmdec')])
SKYBOT = 'https://ssp.imcce.fr/webservices/skybot/api/conesearch.php?'
ORBITS = 'https://satchecker.cps.iau.org/tools/tles-at-epoch/?'


def number(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return math.nan


def table(text):
    """The rows of every catalogue in a VizieR answer: [(catalogue, {column: text})]."""
    name, found, lines = '', [], text.splitlines()
    for i, line in enumerate(lines):
        if line.startswith('#Name:'):
            name = line.split(':', 1)[1].strip()
        elif i > 1 and line.startswith('--') and set(line) <= {'-', '|'}:   # the ruler under the names and the units
            columns = lines[i - 2].split('|')
            for row in lines[i + 1:]:
                if not row.strip() or row.startswith('#'):
                    break
                found.append((name, dict(zip(columns, (v.strip() for v in row.split('|'))))))
    return found


def vizier(sources, ra, dec, radius, out=(), count=50, get=solver.fetch, **limits):
    """Rows of VizieR catalogues in a circle (degrees), from the first mirror that answers."""
    query = [('-source', ','.join(sources)), ('-c', f'{ra:.6f} {dec:+.6f}'), ('-c.rd', f'{radius:.5f}'), ('-out.max', str(count)),
             ('-out.form', '|'), *(('-out', name) for name in out), *limits.items()]
    problem = None
    for address in solver.VIZIERS:
        try:
            text = get(address + 'asu-tsv?' + urllib.parse.urlencode(query))
            if text.startswith('#'):   # anything else is a page about a fault
                return table(text)
        except ValueError as error:
            problem = error
    raise problem or ValueError('VizieR')


@functools.lru_cache(maxsize=16)
def gaia(ra, dec, radius, limit=None, get=solver.fetch):
    """Gaia DR3 stars in a circle (degrees), brighter than ``limit``, brightest first."""
    faint = f' AND phot_g_mean_mag<{limit}' if limit else ''
    columns = 'source_id,ra,dec,phot_g_mean_mag,phot_bp_mean_mag-phot_rp_mean_mag AS bp_rp,parallax,parallax_error,pmra,pmdec'
    rows = solver.tap(columns, ra, dec, radius, faint, 40000, get)
    if rows is None:
        out = ('Source', 'RA_ICRS', 'DE_ICRS', 'Gmag', 'BP-RP', 'Plx', 'e_Plx', 'pmRA', 'pmDE')
        rows = [[row[name] for name in out] for _, row in vizier(['I/355/gaiadr3'], ra, dec, radius, out, 40000, get, **({'Gmag': f'<{limit}'} if limit else {}))]
    stars = np.array([(int(row[0]), *map(number, row[1:])) for row in rows], STAR)
    return stars[np.argsort(stars['g'])]


def moved(stars, year):
    """Right ascension and declination of Gaia stars (epoch 2016.0) in a given year."""
    years = (year - 2016) / 3.6e6
    dec = stars['dec'] + np.nan_to_num(stars['pmdec']) * years
    return stars['ra'] + np.nan_to_num(stars['pmra']) * years / np.cos(np.radians(stars['dec'])), dec


FORMAT = '%IDLIST(1)|%OTYPE(S)|%OTYPE(V)|%SP(S)|%FLUXLIST(V;F)|%PLX(V)|%DIM(X;Y;A)|%IDLIST[%*,]'


@functools.lru_cache(maxsize=512)
def simbad(name, get=solver.fetch):
    """What SIMBAD keeps under exactly this name: dict(name, type, kind, spectrum, v, names), or None."""
    script = f'output console=off script=off\nformat object "{FORMAT}"\nquery id {name}'
    text = get(solver.SIMBAD + 'sim-script?' + urllib.parse.urlencode({'script': script}))
    if '::error' in text and '::data' not in text:
        if 'not found' in text.lower() or 'incorrect' in text.lower():
            return None
        raise ValueError('SIMBAD')
    row = next((line for line in text.splitlines() if line.count('|') >= 7), None)
    if row is None:
        raise ValueError('SIMBAD')
    main, kind, word, spectrum, v, plx, size, names = (part.strip().strip('~').strip() for part in row.split('|', 7))
    return dict(name=' '.join(main.split()), type=kind, kind=word, spectrum=spectrum, v=number(v),
                names=[' '.join(n.split()) for n in names.split(',') if n.strip()])


def names(ra, dec, radius=8 / 3600, get=solver.fetch):
    """Names, V magnitude, spectrum and variability of the stars at a place, from the HD index, Tycho-2 and VSX:
    [dict(names, v, spectrum, variable, period, distance)], distance in arcseconds."""
    found = []
    for source, row in vizier(['IV/27A/catalog', 'B/vsx/vsx', 'I/259/tyc2'], ra, dec, radius, ('_r', '*'), 5, get, **{'-out.all': ''}):
        entry = dict(names=[], v=math.nan, spectrum='', variable='', period=math.nan, distance=number(row.get('_r')) * 3600)
        if source.startswith('IV/27A'):
            if row.get('Bayer') or row.get('Fl'):
                entry['names'].append(' '.join((row.get('Bayer') or row['Fl'], row.get('Cst', ''))))
            entry['names'] += [f'{key} {row[key]}' for key in ('HR', 'HD', 'HIP') if row.get(key)]
            entry['v'] = number(row.get('Vmag'))
        elif source.startswith('B/vsx'):
            entry.update(names=[' '.join(row.get('Name', '').split())], variable=row.get('Type', ''), period=number(row.get('Period')), spectrum=row.get('Sp', ''))
        else:
            entry.update(names=['TYC ' + '-'.join(row.get(key, '') for key in ('TYC1', 'TYC2', 'TYC3'))], v=number(row.get('VTmag')))
        found.append(entry)
    return found


NGC = {'Gx': 'галактика', 'OC': 'разсеян куп', 'Gb': 'кълбовиден куп', 'Nb': 'мъглявина', 'Pl': 'планетарна мъглявина', 'C+N': 'куп с мъглявина'}


@functools.lru_cache(maxsize=16)
def extended(ra, dec, radius, get=solver.fetch):
    """Galaxies, nebulae and clusters in a circle: dict(name, names, kind, ra, dec, major, minor, angle), sizes in
    arcminutes (whole axes), the angle from north to east."""
    messier = [item for item in solver.sky_data()['objects'] if re.fullmatch(r'M ?\d+', item['name'])]
    found, taken = [], set()

    def add(label, kind, a, d, major, minor, angle):
        taken.add(label.replace(' ', ''))
        same = next((item for item in messier if solver._distance(a, d, item['ra'], item['dec']) < .05), None)   # none are closer to one another
        names = [label] if same is None else ['M ' + same['name'][1:].strip(), *([same['alt']] if same.get('alt') and 'NGC' not in same['alt'] else []), label]
        found.append(dict(name=names[0], names=names[1:], kind=kind, ra=a, dec=d, major=major, minor=minor, angle=angle))

    for _, row in vizier(['VII/237/pgc'], ra, dec, radius, ('PGC', 'OType', 'logD25', 'logR25', 'PA', '_RAJ2000', '_DEJ2000', 'ANames'), 400, get,
                         **{'logD25': '>0.5', '-sort': '-logD25'}):
        major = 10 ** number(row['logD25']) / 10   # given in the logarithm of 0.1 arcminute
        label = next((n for n in row['ANames'].split() if n.startswith(('NGC', 'IC', 'UGC'))), 'PGC ' + row['PGC'])
        if row['OType'] == 'G' and math.isfinite(major):
            ratio, angle = number(row['logR25']), number(row['PA'])
            add(label if ' ' in label else label.replace('NGC', 'NGC ').replace('UGC', 'UGC ').replace('IC', 'IC '), 'галактика', number(row['_RAJ2000']), number(row['_DEJ2000']),
                major, major / 10 ** (ratio if math.isfinite(ratio) else 0), angle if math.isfinite(angle) else 0)
    for _, row in vizier(['VII/118/ngc2000'], ra, dec, radius, ('Name', 'Type', 'size', '_RAJ2000', '_DEJ2000'), 400, get):
        label = ('IC ' + row['Name'][1:].strip()) if row['Name'].startswith('I') else 'NGC ' + row['Name']
        size = number(row['size'])
        if row['Type'] in NGC and label.replace(' ', '') not in taken:   # not the lost, the doubtful and the single stars
            size = size if math.isfinite(size) else 0
            add(label, NGC[row['Type']], number(row['_RAJ2000']), number(row['_DEJ2000']), size, size, 0)
    return found


@functools.lru_cache(maxsize=16)
def moving(ra, dec, radius, when, get=solver.fetch):
    """Planets, comets and asteroids in a circle at a time (Julian day UTC), seen from the centre of the Earth:
    dict(name, kind, v, ra, dec, error, dra, ddec, distance): arcseconds, arcseconds per hour, astronomical units."""
    address = SKYBOT + urllib.parse.urlencode({'-ep': f'{when:.6f}', '-ra': f'{ra:.5f}', '-dec': f'{dec:.5f}', '-rd': f'{min(radius, 10):.4f}',
                                                '-mime': 'json', '-output': 'all', '-observer': '500'})
    for attempt in (1, 2):   # a fault inside the service comes as an answer too: a message in place of the list
        text = get(address)
        try:
            rows = json.loads(text) if text.strip() else []   # an empty answer: nothing in the field
        except ValueError:
            rows = None
        if isinstance(rows, list):
            break
        if attempt == 2:
            raise ValueError('SkyBoT')

    def angle(value):
        a, b, c = value.split()
        return (-1 if a.startswith('-') else 1) * (abs(float(a)) + float(b) / 60 + float(c) / 3600)
    return [dict(name=str(row['Name']), number=row.get('Num'), kind=row['Class'], v=number(row['VMag (mag)']), ra=angle(row['RA (hms)']) * 15, dec=angle(row['DEC (dms)']),
                 error=number(row['Err (arcsec)']), dra=number(row['dRA (arcsec/h)']), ddec=number(row['dDEC (arcsec/h)']), distance=number(row['dg (ua)']))
            for row in rows]


@functools.lru_cache(maxsize=2)
def orbits(day, get=solver.fetch):
    """The orbits nearest to a day (Julian, one decimal) of every satellite: [(name, line 1, line 2)]."""
    lines = get(ORBITS + urllib.parse.urlencode(dict(epoch=f'{day:.1f}', format='txt'))).splitlines()
    found = [(lines[i - 1].strip(), lines[i], lines[i + 1]) for i in range(1, len(lines) - 1) if lines[i].startswith('1 ') and lines[i + 1].startswith('2 ')]
    if not found:
        raise ValueError('SatChecker')
    return found
