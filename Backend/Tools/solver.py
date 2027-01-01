# Beta 1.3 UI
"""Image plate solver: where on the sky a picture is, from its stars.

A picture needs a hint: coordinates in the header, or an object name that SIMBAD or Sesame (CDS)
knows. There is no blind solving. The stars come online from Gaia DR3 (ESA TAP, no
account, GAVO or a VizieR mirror when ESA is down); the requests carry only sky coordinates or the object name. The stars of the
picture are matched by the shape of their triangles, then a TAN projection is fitted.
Constellations, named stars and objects come from Backend/Tools/data/sky.json
(d3-celestial, BSD-3-Clause). The archive file changes only when "write to header" is on.
"""
from __future__ import annotations
import csv, functools, io, json, math, re, threading, time, urllib.parse
from pathlib import Path
from Backend.Foundation.connection import trusted_context

# Gaia DR3 at ESA and, when it is busy (it often is), its copy at GAVO in Heidelberg: address and table
GAIA = (('https://gea.esac.esa.int/tap-server/tap/sync', 'gaiadr3.gaia_source'), ('https://dc.g-vo.org/tap/sync', 'gaia.dr3lite'))
# Strasbourg (CDS) has been down since November 2026, and in December its mirror at CfA answered only with redirects:
# the one in South Africa (IDIA) comes first. Some Windows systems also lack the root certificate of cds.unistra.fr.
VIZIERS = ('https://vizier.idia.ac.za/viz-bin/', 'https://vizier.cfa.harvard.edu/viz-bin/')
SESAMES = tuple(address + 'nph-sesame/-oI/A?' for address in VIZIERS) + ('https://cds.unistra.fr/cgi-bin/nph-sesame/-oI/A?',)
SIMBAD = 'https://simbad.cfa.harvard.edu/simbad/'   # the mirror that answers while Strasbourg is down
SKY = Path(__file__).with_name('data') / 'sky.json'
MINIMUM = 8   # matches needed (the same in Rust/Imaging/src/sky.rs)


def fetch(url, data=None):
    import urllib.request  # with ssl and http: not needed at start
    request = urllib.request.Request(url, urllib.parse.urlencode(data).encode() if data else None,
                                     headers={'User-Agent': 'AstroArchive plate solver'})
    # One try: every service has a mirror, and the next one is asked instead. What is posted is a search over a whole
    # field, which takes them up to half a minute.
    try:
        with urllib.request.urlopen(request, timeout=45 if data else 25, context=trusted_context()) as response:  # noqa: S310 - fixed https services
            return response.read().decode('utf-8', 'replace')
    except OSError as error:
        raise ValueError('Няма връзка с каталога на звездите. Провери интернета. (' + str(error)[:120] + ')') from None


@functools.lru_cache(maxsize=64)
def sesame(name, get=fetch):
    """(ra, dec) in degrees for an object name, or None: from the program's own list, SIMBAD, or Sesame (which also asks NED)."""
    plain = lambda text: re.sub(r'\W', '', text).upper()
    for item in sky_data()['objects']:
        if plain(name) in (plain(item['name']), plain(item.get('alt') or '-')):
            return item['ra'], item['dec']
    try:
        text = get(SIMBAD + 'sim-script?' + urllib.parse.urlencode({'script': f'output console=off script=off\nformat object "%COO(d;A D)"\nquery id {name}'}))
        found = re.search(r'^\s*(\d+\.\d+) ([+-]\d+\.\d+)\s*$', text, re.M)
        if found:
            return float(found[1]), float(found[2])
    except ValueError:
        pass
    for index, address in enumerate(SESAMES):
        try:
            text = get(address + urllib.parse.quote(name))
        except ValueError:
            if index == len(SESAMES) - 1:
                raise
            continue
        if not text.startswith('#'):   # a page about a fault, not an answer
            continue
        for line in text.splitlines():
            if line.startswith('%J '):
                parts = line.split()
                return float(parts[1]), float(parts[2])
        return None
    raise ValueError('Няма връзка с каталога на звездите. Провери интернета.')


# Gaia DR3 at ESA first; when ESA is down (it answers with an HTML page), the same catalogue from
# the VizieR mirrors. They get only the sky circle.
@functools.lru_cache(maxsize=64)
def gaia(ra, dec, radius, count=300, get=fetch):
    """The brightest Gaia DR3 stars in a circle: [(ra, dec)], brightest first."""
    limit = 16 if radius < .5 else 14.5 if radius < 1 else 13 if radius < 2 else 11 if radius < 3 else 9
    rows = tap('ra,dec', ra, dec, radius, f' AND phot_g_mean_mag<{limit} ORDER BY phot_g_mean_mag', count, get)
    if rows is not None:
        return tuple((float(a), float(b)) for a, b, *_ in rows if a and b)
    for address in VIZIERS:
        try:
            return _vizier(address, ra, dec, radius, limit, count, get)
        except ValueError:
            pass
    raise ValueError('Каталогът Gaia не отговаря сега (нито ESA, нито огледалото му в VizieR). Опитай по-късно.')


def tap(columns, ra, dec, radius, more, count, get):
    """Rows of Gaia DR3 in a circle, from the first archive that answers; None when none does."""
    for address, source in GAIA:
        query = (f"SELECT TOP {int(count)} {columns} FROM {source} WHERE 1=CONTAINS(POINT('ICRS',ra,dec),"
                 f"CIRCLE('ICRS',{ra:.6f},{dec:.6f},{radius:.5f})){more}")
        try:
            rows = list(csv.reader(io.StringIO(get(address, dict(REQUEST='doQuery', LANG='ADQL', FORMAT='csv', QUERY=query)))))
        except (ValueError, csv.Error):
            continue
        if rows and len(rows[0]) > 1 and rows[0][0] == columns.split(',')[0]:   # anything else is a page about a fault
            return rows[1:]
    return None


def _vizier(address, ra, dec, radius, limit, count, get):
    text = get(address + 'asu-tsv?' + urllib.parse.urlencode({'-source': 'I/355/gaiadr3', '-c': f'{ra:.6f} {dec:+.6f}', '-c.rd': f'{radius:.4f}',
                                                '-out': 'RA_ICRS,DE_ICRS', '-sort': 'Gmag', '-out.max': str(int(count)),
                                                'Gmag': f'<{limit}', '-out.form': '|'}), None)
    lines = text.splitlines()
    if 'RA_ICRS|DE_ICRS' not in lines:
        raise ValueError('VizieR')
    stars = []
    for line in lines[lines.index('RA_ICRS|DE_ICRS') + 3:]:
        parts = line.split('|')
        if len(parts) < 2 or not parts[0].strip():
            break
        stars.append((float(parts[0]), float(parts[1])))
    return tuple(stars)


def hints(header, use_header=True):
    """Centre (ra, dec), scale in arcsec/px and object name the header gives."""
    from Backend.Archive.structure import _angle
    from Backend.Analysis.psf import angular_scale
    centre = None
    if use_header:
        if str(header.get('CTYPE1', '')).startswith('RA'):
            centre = _angle(header.get('CRVAL1')), _angle(header.get('CRVAL2'))
        if not centre or None in centre:
            centre = _angle(header.get('RA'), True), _angle(header.get('DEC'))
        if None in centre:
            centre = _angle(header.get('OBJCTRA'), True), _angle(header.get('OBJCTDEC'))
        if None in centre or not -90 <= centre[1] <= 90:
            centre = None
    return dict(centre=centre, scale=angular_scale(header) if use_header else None, name=str(header.get('OBJECT') or '').strip())


# Geometry ----------------------------------------------------------------------------
def project(ra, dec, ra0, dec0):
    """Sky (degrees) -> tangent plane (degrees); xi grows to the east."""
    import numpy as np
    a, d, a0, d0 = map(np.radians, (ra, dec, ra0, dec0))
    cosc = np.sin(d0) * np.sin(d) + np.cos(d0) * np.cos(d) * np.cos(a - a0)
    xi = np.cos(d) * np.sin(a - a0) / cosc
    eta = (np.cos(d0) * np.sin(d) - np.sin(d0) * np.cos(d) * np.cos(a - a0)) / cosc
    return np.degrees(xi), np.degrees(eta), cosc


def unproject(xi, eta, ra0, dec0):
    import numpy as np
    x, y, a0, d0 = np.radians(xi), np.radians(eta), math.radians(ra0), math.radians(dec0)
    rho = np.hypot(x, y)
    c = np.arctan(rho)
    with np.errstate(invalid='ignore', divide='ignore'):
        dec = np.arcsin(np.cos(c) * math.sin(d0) + np.where(rho > 0, y * np.sin(c) * math.cos(d0) / rho, 0))
    ra = a0 + np.arctan2(x * np.sin(c), rho * math.cos(d0) * np.cos(c) - y * math.sin(d0) * np.sin(c))
    return np.degrees(ra) % 360, np.degrees(dec)


def match(image, sky, expected=None):
    """Affine map image pixels -> tangent plane, and the matched pairs; None when no match.

    ``expected`` is the scale from the header in degrees per pixel; a match must keep it within 15 %.
    The triangle search and the fit run in Imaging.dll (Rust/Imaging/src/sky.rs).
    """
    from Core.imaging_native import sky_match
    return sky_match(image, sky, expected)


def refine(image, sky, matrix):
    """Fit again on every star that lands on a catalogue star; None when the fit is loose."""
    from Core.imaging_native import sky_refine
    return sky_refine(image, sky, matrix)


# Solving -----------------------------------------------------------------------------
def detect(path):
    import numpy as np
    from Backend.Fits.images import pixels
    from Backend.Analysis.psf import analysis_plane, background_statistics, detect_stars, saturation_level
    data, header, shape = pixels(path)
    image, _, measured = analysis_plane(data, header)
    background, noise = background_statistics(measured)
    stars, _ = detect_stars(image, background, noise, dict(maxStars=200), saturation=saturation_level(header))
    return np.array([(s['x'], s['y']) for s in stars], float).reshape(-1, 2), header, (shape[1], shape[0])


def solve_stars(stars, size, centre, scale=None, catalogue=gaia):
    """WCS for detected stars (brightest first) around a centre; raises ValueError when unsolved."""
    import numpy as np
    width, height = size
    # With a known scale the picture covers a circle of half its diagonal around its centre;
    # the hint may be a little off, so the catalogue circle is larger and tried both ways.
    half = scale * math.hypot(width, height) / 2 / 3600 if scale else None
    # Without a scale the search stops at 2°: Gaia answers a wider circle too slowly.
    for radius in [half * 1.6] if half else [.25, .5, 1, 2]:
        sky_points = np.array(catalogue(round(centre[0], 5), round(centre[1], 5), round(max(.03, radius), 4)), float).reshape(-1, 2)
        if len(sky_points) < 6:
            continue

        def attempt(ra0, dec0, limits):
            xi, eta, _ = project(sky_points[:, 0], sky_points[:, 1], ra0, dec0)
            for limit in limits:
                plane = np.c_[xi, eta][np.hypot(xi, eta) <= limit]   # brightest first, as fetched
                found = match(stars, plane, scale / 3600 if scale else None)
                if found:
                    return found, plane, (ra0, dec0)
            return None

        limits = [half * 1.1, half * 1.6] if half else [radius]
        outcome = attempt(*centre, limits)
        if not outcome:
            continue
        for _ in range(2):  # move the tangent point to the picture's centre and fit again
            middle = np.array([(width - 1) / 2, (height - 1) / 2, 1]) @ outcome[0][0]
            moved = [float(v) for v in unproject(middle[0], middle[1], *outcome[2])]
            outcome = attempt(*moved, limits) or outcome
        (matrix, kept, nearest), plane, (ra0, dec0) = outcome
        # Check on the whole field: a real match finds a good part of the catalogue stars
        # that fall on the picture; a chance match of a few stars does not.
        found_half = math.sqrt(abs(np.linalg.det(matrix[:2]))) * math.hypot(width, height) / 2
        if found_half > 1.5 * radius:   # a field far larger than the circle it was found in is a chance match
            continue
        field = np.array(catalogue(round(ra0, 5), round(dec0, 5), round(found_half * 1.1, 4)), float).reshape(-1, 2)
        xi, eta, _ = project(field[:, 0], field[:, 1], ra0, dec0)
        plane = np.c_[xi, eta]
        checked = refine(stars, plane, matrix) if len(plane) >= MINIMUM else None
        if not checked:
            continue
        matrix, kept, nearest = checked
        pixels = (plane - matrix[2]) @ np.linalg.inv(matrix[:2])
        on_picture = int(((pixels[:, 0] >= 0) & (pixels[:, 0] < width) & (pixels[:, 1] >= 0) & (pixels[:, 1] < height)).sum())
        if kept.sum() < .25 * min(len(stars), on_picture):
            continue
        residual = np.hypot(*((np.c_[stars[kept], np.ones(int(kept.sum()))] @ matrix) - plane[nearest[kept]]).T) * 3600
        return dict(wcs=_wcs(matrix, width, height, ra0, dec0), matched=int(kept.sum()), stars=len(stars),
                    rms=float(np.sqrt(np.mean(residual ** 2))), matchedStars=stars[kept].round(1).tolist())
    raise ValueError('Звездите не съвпаднаха с каталога. Провери подсказката (координати, име на обект, мащаб).')


def _wcs(matrix, width, height, ra0, dec0):
    """FITS TAN WCS: CD maps (pixel - CRPIX) to the tangent plane; pixel 1 is the first column/row."""
    import numpy as np
    cd = [[float(matrix[0, 0]), float(matrix[1, 0])], [float(matrix[0, 1]), float(matrix[1, 1])]]
    centre = -np.linalg.solve(np.array(cd), matrix[2])   # the pixel at the tangent point (ra0, dec0)
    determinant = cd[0][0] * cd[1][1] - cd[0][1] * cd[1][0]
    # North in pixels, and its angle from "up" (row 0 at the top), counter-clockwise on screen.
    north = (-cd[0][1] / determinant, cd[0][0] / determinant)
    rotation = (math.degrees(math.atan2(-north[0], -north[1])) + 360) % 360
    scale = math.sqrt(abs(determinant)) * 3600
    middle = np.array([(width - 1) / 2, (height - 1) / 2, 1]) @ matrix
    centre_ra, centre_dec = (float(v) for v in unproject(middle[0], middle[1], ra0, dec0))
    return dict(centreRa=centre_ra, centreDec=centre_dec, ra=ra0, dec=dec0, crpix=[float(centre[0]) + 1, float(centre[1]) + 1], cd=cd, scale=scale, rotation=rotation,
                flipped=determinant < 0, width=width * scale / 3600, height=height * scale / 3600)  # row 0 is the top row on screen: the plain sky has a positive determinant


def to_pixels(wcs, ra, dec):
    import numpy as np
    xi, eta, cosc = project(np.asarray(ra, float), np.asarray(dec, float), wcs['ra'], wcs['dec'])
    inverse = np.linalg.inv(np.array(wcs['cd']))
    x, y = inverse @ np.vstack([np.atleast_1d(xi), np.atleast_1d(eta)])
    return x + wcs['crpix'][0] - 1, y + wcs['crpix'][1] - 1, np.atleast_1d(cosc) > .2


@functools.lru_cache(maxsize=1)
def sky_data():
    return json.loads(SKY.read_text(encoding='utf-8'))


def overlay(wcs, width, height):
    """Grid, constellation lines and labels, named stars and objects, in picture pixels."""
    import numpy as np
    sky, margin = sky_data(), .15 * max(width, height)
    inside = lambda x, y, ok: ok & (x > -margin) & (x < width + margin) & (y > -margin) & (y < height + margin)
    radius = math.hypot(wcs['width'], wcs['height'])

    def points(ra, dec):
        x, y, ok = to_pixels(wcs, ra, dec)
        return [[round(float(a), 1), round(float(b), 1)] if good else None for a, b, good in zip(x, y, ok)]

    def near(ra, dec, limit):
        return _distance(wcs['ra'], wcs['dec'], ra, dec) < limit

    lines = [p for parts in sky['lines'].values() for part in parts
             if any(near(a, d, radius * 1.5 + 2) for a, d in part)
             for p in [points([a for a, _ in part], [d for _, d in part])]]
    labels = []
    for kind, items in (('constellation', sky['constellations']), ('star', sky['stars']), ('object', sky['objects'])):
        for item in items:
            if not near(item['ra'], item['dec'], radius):
                continue
            x, y, ok = to_pixels(wcs, item['ra'], item['dec'])
            if inside(x, y, ok)[0] and 0 <= x[0] <= width and 0 <= y[0] <= height:
                labels.append(dict(kind=kind, name=item['name'], alt=item.get('alt', ''), x=round(float(x[0]), 1), y=round(float(y[0]), 1)))
    return dict(grid=_grid(wcs, width, height, points), lines=lines, labels=labels)


def _distance(ra0, dec0, ra, dec):
    a0, d0, a, d = map(math.radians, (ra0, dec0, ra, dec))
    return math.degrees(math.acos(max(-1, min(1, math.sin(d0) * math.sin(d) + math.cos(d0) * math.cos(d) * math.cos(a - a0)))))


def _grid(wcs, width, height, points):
    import numpy as np
    span = max(wcs['width'], wcs['height'])
    step = next(s for s in (1 / 60, 2 / 60, 5 / 60, 10 / 60, .25, .5, 1, 2, 5, 10, 15, 30) if span / s <= 6)
    corners = [unproject(*(np.array([x, y]) - np.array(wcs['crpix']) + 1) @ np.array(wcs['cd']).T, wcs['ra'], wcs['dec'])
               for x in (0, width / 2, width) for y in (0, height / 2, height)]
    decs = [float(d) for _, d in corners]
    low, high = max(-90, min(decs) - step), min(90, max(decs) + step)
    near_pole = high > 89 or low < -89
    ras = [(float(r) - wcs['ra'] + 180) % 360 - 180 for r, _ in corners]
    ra_step = step if near_pole else next(s for s in (step, 2 * step, 5 * step, 15, 30, 60) if (max(ras) - min(ras)) / s <= 7)
    west, east = (-180, 180) if near_pole else (min(ras) - ra_step, max(ras) + ra_step)
    lines = []
    for dec in np.arange(math.floor(low / step) * step, high + 1e-9, step):
        ra = wcs['ra'] + np.linspace(west, east, 60)
        lines.append(dict(kind='dec', value=float(dec), points=points(ra, np.full(60, dec))))
    for offset in np.arange(math.floor((wcs['ra'] + west) / ra_step) * ra_step - wcs['ra'], east + 1e-9, ra_step):
        dec = np.linspace(low, high, 60)
        lines.append(dict(kind='ra', value=float((wcs['ra'] + offset) % 360), points=points(np.full(60, wcs['ra'] + offset), dec)))
    return lines


def constellation(ra, dec):
    from Backend.Archive.structure import _constellation
    try:
        return _constellation(round(ra % 360, 2), round(dec, 2))
    except Exception:
        return ''


def _write_wcs_stage(stage, wcs):
    """Replace the image WCS only on an isolated editor stage."""
    from Backend.Fits.images import edit_header, metadata
    cards = dict(CTYPE1='RA---TAN', CTYPE2='DEC--TAN', CUNIT1='deg', CUNIT2='deg', RADESYS='ICRS',
                 CRVAL1=wcs['ra'], CRVAL2=wcs['dec'], CRPIX1=wcs['crpix'][0], CRPIX2=wcs['crpix'][1],
                 CD1_1=wcs['cd'][0][0], CD1_2=wcs['cd'][0][1], CD2_1=wcs['cd'][1][0], CD2_2=wcs['cd'][1][1])
    old = re.compile(r'(?:CDELT[12]|CROTA[12]|PC[12]_[12]|EQUINOX|LONPOLE|LATPOLE|PV[12]_[0-9]+|(?:A|B|AP|BP)_(?:ORDER|DMAX|[0-9]+_[0-9]+))')
    keys = metadata(stage)['headers']
    # The FITS writer regenerates checksums for HDUs carrying this card.
    cards['CHECKSUM'] = '0' * 16
    edit_header(stage, [dict(op='remove', hdu='image', key=k) for k in keys if old.fullmatch(k)]
                + [dict(op='set', hdu='image', key=k, value=v) for k, v in cards.items()]
                + [dict(op='history', hdu='image', text='WCS from Astro Archive plate solver (Gaia DR3)'), dict(op='checksums')])


class Solver:
    def __init__(self, catalog, viewer):
        self.catalog, self.viewer = catalog, viewer
        self.guard, self.place, self.turn = threading.Lock(), (None, None), None

    # A press on a solved picture ---------------------------------------------------------
    def press(self, ident, wcs, x, y, reach):
        """What stands at a place. The list given back fills by itself: first with what is measured, then with the whole
        answer (``waiting`` is False in the last one), or with dict(error=...). A new press ends the waiting of the old one."""
        from Backend.Tools.identity import Left, begin, link
        answers, turn = [], object()
        self.turn = turn
        wanted = lambda: self.turn is turn

        def work():
            try:
                field = self._field(ident, wcs)
                for ask in (field.press, lambda *place: field.complete(*place, wanted)):
                    if wanted() and (not answers or answers[-1]['waiting']):
                        answer = ask(x, y, reach)
                        answers.append(dict(answer, link=link(answer)))
            except Left:
                pass
            except Exception as error:  # shown to the user, never swallowed
                answers.append(dict(kind=None, waiting=False, error=str(error)))
        begin(work)
        return answers

    def _field(self, ident, wcs):
        """The measured picture with the catalogues of its field; only the last one is kept."""
        from Backend.Tools.identity import Field
        key = ident, wcs['ra'], wcs['dec'], wcs['scale']
        with self.guard:
            if self.place[0] == key:
                return self.place[1]
            self.place = None, None
            field = Field(self.catalog.path(ident), wcs)
            if self.turn:   # the window is still open
                self.place = key, field
            return field

    @staticmethod
    def _ready():
        """What only a press needs is loaded while the solving waits for the catalogue: it takes some seconds the first time."""
        from Backend.Tools.identity import begin

        def load():
            import scipy.ndimage, scipy.spatial  # noqa: E401, F401
        begin(load)

    def leave(self):
        """The window is closed: nothing is waited for and the picture leaves the memory."""
        self.turn, self.place = None, (None, None)

    def solve(self, ident, use_header=True, write=False, cancel=None, progress=None):
        try:
            return self._solve(ident, use_header, write, cancel, progress)
        except ValueError as error:   # no hint, no match, no connection: an answer shown with ✗
            return dict(error=str(error))

    def _solve(self, ident, use_header, write, cancel, progress):
        started = time.monotonic()
        path = self.catalog.path(ident)
        if write:
            from Backend.Fits.images import FITS
            from Backend.Archive.editing import ArchiveEditor
            row = self.catalog.record(ident)
            archive = row['archive']
            if ident.startswith('shared-') or self.catalog.is_reference(archive) or path.suffix.lower() not in FITS:
                raise ValueError('Координатите се записват само в локални архивирани FITS кадри.')
            self.catalog.require_unlocked([ident])
            root = self.catalog.root(archive)
        step = lambda n, text: progress and progress(n, 4, text)
        step(0, 'Звездите в снимката')
        stars, header, size = detect(path)
        given = hints(header, use_header)
        centre = given['centre']
        if not centre and given['name']:
            step(1, 'Търсене на „' + given['name'] + '“')
            centre = sesame(given['name'])
        if not centre:
            raise ValueError('Няма координати или име на обект в хедъра. Без подсказка снимката не се решава.')
        step(2, 'Каталог Gaia и сравняване')
        self._ready()
        result = solve_stars(stars, size, centre, given['scale'])
        wcs = result['wcs']
        step(3, 'Рисуване')
        preview = self.viewer.preview_file(path, 1400)
        result.update(overlay=overlay(wcs, *size), size=list(size), seconds=round(time.monotonic() - started, 1),
                      constellation=constellation(wcs['ra'], wcs['dec']), image=preview['image'], levels=preview.get('levels'),
                      written=False)
        if write:
            editor = ArchiveEditor(self.catalog)
            item = dict(row=row, target=row['relative'], meta=row['meta'], wcs=wcs)
            preview = editor.register_plan(archive, archive, root, root, [item], {}, set())
            edit = editor.commit(preview['token'], cancel or threading.Event(), lambda *args: None, confirmed=True)
            result.update(backup=edit['backup'], undoToken=edit['token'])
            result['written'] = True
        step(4, 'Готово')
        return result
