"""What is at a place of a solved picture: the servers, the shape of the field, the measurement, the recognition, the window.

    python Tools/check_pointing.py [servers] [field] [measure] [recognise] [answer] [trail] [window]

No network and no files of the archive: the servers are played here and the frames are made here."""
from __future__ import annotations
import math
import re
from pathlib import Path
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import numpy as np  # noqa: E402
from astropy.io import fits  # noqa: E402
from Backend.Tools import catalogues, identity, pointing, satellites, solver  # noqa: E402

failures = []


def check(name, condition, detail=''):
    print(('OK   ' if condition else 'FAIL ') + name + ('' if condition else f'  ({detail})'), flush=True)
    if not condition:
        failures.append(name)


def answers(table):
    """A network that knows only these hosts: {part of the address: text, or None for a dead server}; and what was asked."""
    asked = []

    def get(url, data=None):
        asked.append(url)
        text = next((v for k, v in table.items() if k in url), None)
        if text is None:
            raise ValueError('dead')
        return text
    return get, asked


# The servers -------------------------------------------------------------------------
FOUND = '# M45\t#Q1\n#=N=NED\n%C *Cl\n%J 56.869089 +24.105313 = 03:47:28.5 +24:06:19.1\n'
PAGE = '<!doctype html><html><title>Page unavailable</title></html>'
TSV = '#comment\nRA_ICRS|DE_ICRS\ndeg|deg\n---|---\n056.5|+24.1\n056.6|-00.2\n\n'


def servers():
    get, asked = answers({'idia': FOUND})
    check('име: първият жив адрес отговаря', solver.sesame('NGC 1499', get) == (56.869089, 24.105313), asked)
    get, asked = answers({'idia': None, 'cfa': None, 'unistra': FOUND})
    check('име: спрял адрес не спира търсенето', solver.sesame('NGC 1499', get) == (56.869089, 24.105313) and len(asked) == 4, asked)
    get, asked = answers({'idia': PAGE, 'cfa': FOUND})
    check('име: страница за грешка не е „няма такъв обект“', solver.sesame('NGC 1499', get) == (56.869089, 24.105313), asked)
    get, asked = answers({'idia': '# xyz\t#Q1\n#!Nothing found\n'})
    check('име: непознато име пита само веднъж', solver.sesame('xyz', get) is None and len(asked) == 2, asked)
    get, asked = answers({})
    try:
        solver.sesame('NGC 1499', get)
        check('име: без връзка се казва', False)
    except ValueError:
        check('име: без връзка се казва', True)
    get, asked = answers({'sim-script': '060.825 +36.422\n'})
    check('име: SIMBAD отговаря пръв', solver.sesame('NGC 1499', get) == (60.825, 36.422) and len(asked) == 1, asked)
    get, asked = answers({'sim-script': '::error:::\n[1] Identifier not found in the database : NGC 1499\n', 'idia': FOUND})
    check('име: което SIMBAD не знае, се пита в Sesame', solver.sesame('NGC 1499', get) == (56.869089, 24.105313), asked)
    get, asked = answers({})
    check('име: обект от Месие без мрежа', all(solver._distance(*solver.sesame(n, get), 56.87, 24.11) < .2 for n in ('M 45', 'M45', 'm45')) and not asked, asked)
    get, asked = answers({'gea.esac': PAGE, 'idia': TSV})
    check('Gaia: огледалото поема, когато ESA не отговаря', solver.gaia(56.5, 24.1, .3, 300, get) == ((56.5, 24.1), (56.6, -.2)), asked)
    get, asked = answers({'gea.esac': PAGE, 'g-vo': 'ra,dec\n56.5,24.1\n', 'idia': TSV})
    check('Gaia: вторият архив отговаря преди огледалата', solver.gaia(56.5, 24.1, .33, 300, get) == ((56.5, 24.1),) and len(asked) == 2, asked)
    row = '66714384142368256,56.871,24.105,2.8,-0.05,8.1,0.4,19.3,-43.7'
    head = 'source_id,ra,dec,phot_g_mean_mag,bp_rp,parallax,parallax_error,pmra,pmdec'
    for host in ('gea.esac', 'g-vo'):
        get, asked = answers({host: f'{head}\n5,1,2,9,,,,,\n{row}\n'})
        rows = catalogues.gaia(56.5, 24.1, .3, 13, get)
        check(f'Gaia: полето от {host}', list(rows['id']) == [66714384142368256, 5] and np.isnan(rows['plx'][1]) and rows['pmdec'][0] == -43.7, rows)
    get, asked = answers({'idia': '#x\n#Name: I/355/gaiadr3\nSource|RA_ICRS|DE_ICRS|Gmag|BP-RP|Plx|e_Plx|pmRA|pmDE\n|deg|deg|mag|mag|mas|mas|m|m\n--|--|--|--|--|--|--|--|--\n'
                                  + row.replace(',', '|') + '\n\n'})
    rows = catalogues.gaia(56.5, 24.1, .3, 13, get)
    check('Gaia: полето от огледалото', list(rows['id']) == [66714384142368256] and rows['g'][0] == 2.8, rows)
    get, asked = answers({'gea.esac': None, 'idia': None, 'cfa': TSV})
    check('Gaia: и второто огледало', solver.gaia(56.5, 24.1, .31, 300, get) == ((56.5, 24.1), (56.6, -.2)), asked)
    get, asked = answers({})
    try:
        solver.gaia(56.5, 24.1, .32, 300, get)
        check('Gaia: без връзка се казва', False)
    except ValueError as error:
        check('Gaia: без връзка се казва', 'Gaia' in str(error), error)


# A picture whose truth is known ------------------------------------------------------
SIZE, SCALE, FWHM, YEAR = (1500, 1000), 3.0, 3.2, 2026.8795
WCS = dict(scale=SCALE, ra=56.8, dec=24.1, crpix=[750.5, 500.5], cd=[[-SCALE / 3600, 0], [0, -SCALE / 3600]])


def bend(points, strength=2.5):
    """What the optics do: up to ``strength`` pixels towards the corners, a little more on one side."""
    u, v = ((points - np.array(SIZE) / 2) / (SIZE[0] / 2)).T
    r2 = u ** 2 + v ** 2
    return points + strength * np.c_[u * r2 + .3 * v ** 2, v * r2] / 1.5


def scene(folder, count=160, seed=3, wcs=WCS, **more):
    """A frame with stars at known places, and the Gaia rows of the same stars (as in 2016: they move until the frame)."""
    rng = np.random.default_rng(seed)
    places, tries = [], 0
    while len(places) < count and tries < 20000:   # apart from one another
        tries += 1
        p = rng.uniform((25, 25), (SIZE[0] - 25, SIZE[1] - 25))
        if all(np.hypot(*(p - q)) > 30 for q in places):
            places.append(p)
    places = np.array(places)
    rows = np.zeros(count, catalogues.STAR)
    rows['id'], rows['g'], rows['colour'] = np.arange(1, count + 1), rng.uniform(8, 12.5, count), rng.uniform(.2, 2, count)
    rows['pmra'], rows['pmdec'] = rng.normal(0, 20, (2, count))
    rows['pmra'][5], rows['pmdec'][5] = 3000, -2500   # as fast as Barnard's star: 14 pixels since 2016
    plain = bend(places)
    xi, eta = np.array(wcs['cd']) @ (plain - wcs['crpix'] + 1).T
    ra, dec = solver.unproject(xi, eta, wcs['ra'], wcs['dec'])
    rows['ra'] = ra - rows['pmra'] * (YEAR - 2016) / 3.6e6 / np.cos(np.radians(dec))
    rows['dec'] = dec - rows['pmdec'] * (YEAR - 2016) / 3.6e6
    # Light: the instrument sees red stars a little brighter than Gaia does
    light = 10 ** (-.4 * (rows['g'] - .3 * rows['colour'] - 21.5))
    image = rng.normal(1500, 25, SIZE[::-1])
    draw = lambda x, y, total: stamp(image, x, y, total)
    for (x, y), total in zip(places, light):
        draw(x, y, total)
    extra = more.get('extra')
    if extra:
        extra(image, draw)
    path = Path(folder) / f'scene{count}.fit'
    hdu = fits.PrimaryHDU(np.clip(image, 0, 65535).astype(np.uint16))
    hdu.header.update({'DATE-OBS': '2026-11-17T17:00:30.05', 'EXPTIME': 10.0, 'OBJECT': 'M 45', **more.get('header', {})})
    hdu.writeto(path, overwrite=True)
    return path, places, rows


def stamp(image, x, y, total, wide=1, tall=1):
    sx, sy = FWHM / 2.3548 * wide, FWHM / 2.3548 * tall
    top, left = max(0, int(y) - 20), max(0, int(x) - 20)
    part = image[top:int(y) + 21, left:int(x) + 21]
    yy, xx = np.mgrid[top:top + part.shape[0], left:left + part.shape[1]]
    part += total / (2 * math.pi * sx * sy) * np.exp(-.5 * (((xx - x) / sx) ** 2 + ((yy - y) / sy) ** 2))


def field():
    with tempfile.TemporaryDirectory() as folder:
        path, places, rows = scene(folder)
        picture = pointing.Picture(path, WCS)
        off = np.hypot(*(picture.to_picture(*catalogues.moved(rows, YEAR)) - places).T)
        check('изкривяване: без поправка краищата грешат', off.max() > 1.5, off.max())
        picture.learn(rows)
        off = np.hypot(*(picture.places - places).T)
        check('изкривяване: след поправката всички са на място', off.max() < .3 and picture.shape.order == 3, (off.max(), picture.shape.order))
        check('изкривяване: знае колко греши', .005 < picture.shape.sigma < .15, picture.shape.sigma)
        back = [picture.to_sky(*p) for p in places]
        wrong = max(solver._distance(a, d, *b) * 3600 for a, d, b in zip(*catalogues.moved(rows, YEAR), back))
        check('изкривяване: от пиксел към небе и обратно', wrong < 1, wrong)
        check('час: средата на експозицията', abs(picture.when - 2461362.20873) < 1e-4, picture.when)
        path, places, rows = scene(folder, 24, seed=8)
        picture = pointing.Picture(path, WCS)
        before = np.hypot(*(picture.to_picture(*catalogues.moved(rows, YEAR)) - places).T)
        picture.learn(rows)
        after = np.hypot(*(picture.places - places).T)
        check('изкривяване: с малко звезди не става по-лошо', np.median(after) <= np.median(before) * 1.05 and picture.shape.order < 3, (np.median(before), np.median(after), picture.shape.order))


def measure():
    def extra(image, draw):
        image[300, 700] += 9000                    # a hot pixel
        draw(420.3, 610.6, 3.2e6)                  # brighter than the sensor can tell
        image[700:760, 200:260] = 1500             # nothing at all, not even noise
    with tempfile.TemporaryDirectory() as folder:
        path, places, rows = scene(folder, extra=extra)
        clear = np.array([np.hypot(*(p - q)) > 40 for p in places for q in ((700, 300), (420, 610), (230, 730))]).reshape(-1, 3).all(1)
        picture = pointing.Picture(path, WCS).learn(rows)
        looked = [picture.look(x + 2, y - 2, 6) for x, y in places]
        check('мярка: всяка звезда се намира', all(looked), sum(not f for f in looked))
        good = [(f, p, r) for f, p, r, c in zip(looked, places, rows, clear) if f and c]
        off = np.array([math.hypot(f['x'] - p[0], f['y'] - p[1]) for f, p, _ in good])
        check('мярка: центърът', np.median(off) < .05 and off.max() < .5, (np.median(off), off.max()))
        wide = np.array([math.sqrt(f['fwhm'] * f['fwhmY']) for f, _, _ in good if f.get('fwhm')])
        check('мярка: ширината', len(wide) > .95 * len(good) and abs(np.median(wide) - FWHM) < .05, (len(wide), np.median(wide)))
        off = np.array([(f['g'] - r['g']) / f['gError'] for f, _, r in good if 'g' in f])
        check('мярка: яркостта е в границите, които казва', np.mean(np.abs(off) < 3) > .97 and len(off) > .95 * len(good), (np.mean(np.abs(off) < 3), len(off)))
        spot = picture.look(701, 301, 6)
        check('мярка: горещият пиксел не е звезда', spot and spot['defect'] and 'g' not in spot, spot)
        check('мярка: никоя звезда не е горещ пиксел', not any(f['defect'] for f, _, _ in good))
        full = picture.look(421, 611, 6)
        check('мярка: преекспонираната няма яркост', full and full['full'] and 'g' not in full, full)
        rng = np.random.default_rng(5)
        empty = [p for p in rng.uniform((0, 0), SIZE, (900, 2)) if min(np.hypot(*(p - q)) for q in [*places, (700, 300), (420, 610)]) > 20]
        false = sum(picture.look(*p, 6) is not None for p in empty)
        check('мярка: празното небе остава празно', false <= .01 * len(empty), f'{false} от {len(empty)}')
        check('мярка: извън снимката няма нищо', picture.look(-5, 40, 6) is None and picture.look(*SIZE, 6) is None)
        check('мярка: до ръба не пада', [picture.look(x, y, 6) for x, y in ((0, 0), (SIZE[0] - 1, SIZE[1] - 1), (3, 500))] is not None)
        check('мярка: равно място без шум', picture.look(230, 730, 6) is None)


def recognise():
    def extra(image, draw):
        draw(1200.4, 500.2, 9e4)                                   # in no catalogue
        draw(300, 200, 1.2e5), draw(301.6, 200.4, 9e4)             # two that melt into one
        draw(900.2, 700.7, 1.5e5)                                  # bright, but the catalogue has only a faint one here
    with tempfile.TemporaryDirectory() as folder:
        path, places, rows = scene(folder, extra=extra)
        alone = np.array([min(np.hypot(*(p - q)) for q in ((1200, 500), (300, 200), (900, 700))) > 30 for p in places])
        plain = bend(np.array([[300, 200], [301.6, 200.4], [900.2, 701.2]]))
        xi, eta = np.array(WCS['cd']) @ (plain - WCS['crpix'] + 1).T
        more = np.zeros(3, catalogues.STAR)
        more['id'], more['g'], more['colour'] = (901, 902, 903), (21.5 - 2.5 * math.log10(1.2e5), 21.5 - 2.5 * math.log10(9e4), 16.5), 1
        more['ra'], more['dec'] = solver.unproject(xi, eta, WCS['ra'], WCS['dec'])
        picture = pointing.Picture(path, WCS).learn(np.concatenate([rows, more]))
        found = [picture.star(picture.look(x + 1, y + 1, 6)) for x, y in places]
        right = [f and f['star']['id'] == r['id'] for f, r in zip(found, rows)]
        check('име: всяка звезда получава своето', all(r for r, a in zip(right, alone) if a), sum(not r for r in right))
        sure = np.mean([bool(f and f['certain']) for f, a in zip(found, alone) if a])
        check('име: почти всички са сигурни', sure > .95, sure)
        check('име: бързата звезда се намира, където е сега', right[5] and found[5]['certain'], found[5])
        check('име: непознатата остава непозната', picture.star(picture.look(1200, 500, 6)) is None)
        two = picture.star(picture.look(300.6, 200, 6))
        check('име: слетите се казват', two and not two['certain'] and two['star']['id'] in (901, 902) and len(two['blended']) == 1, two)
        weak = picture.star(picture.look(900, 700, 6))
        check('име: слаба звезда не дава името си на ярка', weak is None or not weak['certain'], weak)


# The whole answer, with catalogues played here ----------------------------------------
def sky(x, y):
    xi, eta = np.array(WCS['cd']) @ (bend(np.array([[x, y]])) - WCS['crpix'] + 1)[0]
    return tuple(float(v) for v in solver.unproject(xi, eta, WCS['ra'], WCS['dec']))


def rows_of(gaia):
    head = 'source_id,ra,dec,phot_g_mean_mag,bp_rp,parallax,parallax_error,pmra,pmdec\n'
    return head + '\n'.join(','.join(str(v) for v in (r['id'], r['ra'], r['dec'], r['g'], r['colour'], r['plx'], r['e_plx'], r['pmra'], r['pmdec'])) for r in gaia) + '\n'


def body(name, number, kind, v, ra, dec, distance=2.):
    h, d = ra / 15, abs(dec)
    text = lambda a: f'{int(a):02d} {int(a * 60 % 60):02d} {a * 3600 % 60:.4f}'
    return {'Num': number, 'Name': name, 'RA (hms)': text(h), 'DEC (dms)': ('-' if dec < 0 else '+') + text(d), 'Class': kind, 'VMag (mag)': v, 'Err (arcsec)': .1,
            'dRA (arcsec/h)': 30, 'dDEC (arcsec/h)': 10, 'dg (ua)': distance}


def answer():
    import json
    glow = dict(x=1100., y=300., major=120., minor=24., angle=30.)          # a galaxy in pixels: whole axes, from north to east

    def extra(image, draw):
        draw(500.3, 480.2, 1.1e5), draw(620.4, 900.6, 8e4), draw(150.5, 870.5, 9e4), draw(1000.4, 860.4, 9e4), draw(150.5, 60.5, 4e6)
        yy, xx = np.mgrid[:SIZE[1], :SIZE[0]]
        a = math.radians(glow['angle'])                                      # north is up and east is left in this scene
        u, v = -(xx - glow['x']) * math.sin(a) - (yy - glow['y']) * math.cos(a), -(xx - glow['x']) * math.cos(a) + (yy - glow['y']) * math.sin(a)
        image += 400 * np.exp(-((u / glow['major'] * 2) ** 2 + (v / glow['minor'] * 2) ** 2))
    with tempfile.TemporaryDirectory() as folder:
        path, places, rows = scene(folder, extra=extra)
        rows['plx'], rows['e_plx'] = 8., .04
        g = lambda light: 21.5 - 2.5 * math.log10(light)
        ra, dec = sky(1100, 300)
        leda = f'#x\n#Name: VII/237/pgc\nPGC|OType|logD25|logR25|PA|_RAJ2000|_DEJ2000|ANames\n | | | | | | | \n--|--|--|--|--|--|--|--\n7|G|{math.log10(glow["major"] * SCALE / 60 * 10)}|{math.log10(5)}|30|{ra}|{dec}|NGC7777 UGC1\n\n'
        ast, comet, faint = sky(500.3, 480.2), sky(620.4, 900.6), sky(1000.4, 860.4)
        bodies = json.dumps([body('Vesta', 4, 'MB>Middle', g(1.1e5) + .25, *ast), body('C/2025 A6', None, 'Comet', 9., *comet, .8), body('Pallas', 2, 'MB>Middle', 19., *faint), body('Juno', 3, 'MB>Middle', 21., *sky(150.5, 60.5))])
        simbad = '::data::::\n\n* eta Tau|Be*|Be*|B7III|2.87|8|~|HD 23630,NAME Alcyone,HIP 17702,V* X Tau,ABC 5\n'
        network = {'gea.esac': rows_of(rows), 'pgc': leda, 'ngc2000': '#nothing\n', 'skybot': bodies, 'sim-script': simbad, 'IV%2F27A': '#nothing\n'}

        def ask(table, *press):
            get, asked = answers(table)
            place = identity.Field(path, WCS, get)
            found = [place.complete(x, y, 6) for x, y in press]
            return found, asked, place
        star = places[np.argmin(np.hypot(*(places - (750, 500)).T))]
        (one, empty, arm, off, core, vesta, lemmon, pallas, alone), asked, place = ask(network, star, (150, 700), (1100 - 14, 300 - 24), (1100 + 14, 300 - 24), (1100, 300), (500, 480), (620, 901), (1000, 860), (150, 870))
        (burnt,), _, _ = ask(network, (150, 61))
        check('отговор: и на преекспонирана', burnt['kind'] == 'unknown' and burnt['measured']['full'], burnt)
        check('отговор: звездата', one['kind'] == 'star' and one['certainty'] == identity.SURE and one['name'] == 'Alcyone', one)
        check('отговор: имената са подредени', one['names'][:4] == ['η Tau', 'X Tau', 'HD 23630', 'HIP 17702'] and 'ABC 5' not in one['names'], one['names'])
        check('отговор: блясък, който Gaia опровергава, не се показва', one['v'] != one['v'] and one['g'] > 7, one['v'])
        near = identity.visual(*(float(rows[np.argmin(np.hypot(*(places - star).T))][k]) for k in ('g', 'colour')))
        (right,), _, _ = ask({**network, 'sim-script': simbad.replace('|2.87|', f'|{near:.2f}|')}, star)
        check('отговор: верният блясък остава', abs(right['v'] - near) < .01, (right['v'], near))
        check('отговор: разстоянието', abs(one['distance'][0] - 407.7) < .1 and 1 < one['distance'][1] < 4, one['distance'])
        check('отговор: празното място няма информация', empty['kind'] is None, empty)
        check('отговор: ръкавът на галактиката по наклона', arm['kind'] == 'extended' and arm['name'] == 'NGC 7777' and arm['certainty'] == identity.SURE and math.hypot(arm['x'] - 1100, arm['y'] - 300) < 1, arm)
        check('отговор: от другата страна няма нищо', off['kind'] is None, off)
        check('отговор: сърцето на галактиката', core['kind'] == 'extended', core)
        check('отговор: астероидът', vesta['kind'] == 'moving' and vesta['name'] == '(4) Vesta' and vesta['type'] == 'астероид' and vesta['certainty'] == identity.SURE, vesta)
        check('отговор: кометата', lemmon['kind'] == 'moving' and lemmon['type'] == 'комета' and lemmon['certainty'] == identity.SURE, lemmon)
        check('отговор: слаб астероид не дава името си на ярка точка', pallas['kind'] == 'unknown', pallas)
        check('отговор: непознатото', alone['kind'] == 'unknown' and alone['certainty'] == identity.UNKNOWN, alone)
        check('отговор: полето се пита веднъж', sum('gea.esac' in a for a in asked) == 1 + 2 and sum('skybot' in a for a in asked) == 1, asked)
        (one, none), _, _ = ask({}, star, (150, 700))
        check('отговор: без връзка мярката остава, без име', one['kind'] == 'unknown' and one['certainty'] is None and 'Gaia' in one['silent'] and one['measured']['fwhm'] > 2, one)
        check('отговор: без връзка празното е празно', none['kind'] is None, none)
        (one,), _, _ = ask({**network, 'sim-script': None, 'IV%2F27A': None}, star)
        check('отговор: без SIMBAD остава номерът от Gaia', one['name'].startswith('Gaia DR3 ') and one['certainty'] == identity.SURE and 'SIMBAD' in one['silent'], one)


# The window --------------------------------------------------------------------------
def window():
    """The tool used with the mouse, off screen: a press, the wheel, dragging, and what is on the card."""
    import os
    import time
    from types import SimpleNamespace
    from unittest.mock import patch
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from Backend.Imaging.viewer import Viewer
    from Interface import sky_card
    from Interface.solver_tool import SolverTool
    from Interface.worker import busy
    qt = QApplication.instance() or QApplication([])

    def until(what, limit=15):
        end = time.time() + limit
        while not what() and time.time() < end:
            qt.processEvents()
            time.sleep(.005)
        return bool(what())
    with tempfile.TemporaryDirectory() as folder:
        path, places, rows = scene(folder, extra=lambda image, draw: draw(150.5, 870.5, 9e4))
        rows['plx'], rows['e_plx'] = 8., .04
        slow = threading.Event()
        network, asked = answers({'gea.esac': rows_of(rows), 'pgc': '#nothing\n', 'ngc2000': '#nothing\n', 'skybot': '[]', 'IV%2F27A': '#nothing\n',
                                  'sim-script': '::data::::\n\n* eta Tau|Be*|Be*|B7III|~|8|~|HD 23630,NAME Alcyone\n'})
        real = identity.Field
        viewer, catalog = Viewer.__new__(Viewer), SimpleNamespace(path=lambda ident: path, place=lambda ident: str(path))
        app = SimpleNamespace(catalog=catalog, viewer=viewer, tool_solver=solver.Solver(catalog, viewer))
        preview = viewer.preview_file(path, 500)
        wcs = dict(WCS, centreRa=WCS['ra'], centreDec=WCS['dec'], rotation=0., width=1.25, height=.83)
        result = dict(wcs=wcs, size=list(SIZE), image=preview['image'], levels=preview['levels'],
                      overlay=solver.overlay(wcs, *SIZE), stars=160, matched=150, rms=.3, seconds=1.)
        waiting = lambda url, data=None: (slow.wait(20), network(url, data))[1]
        with patch.object(identity, 'Field', lambda path, wcs: real(path, wcs, waiting)):
            tool = SolverTool(app)
            tool.set_files(['a'])
            tool.results['a'] = result
            tool.resize(1100, 700)
            tool.show()
            tool.refresh()
            sky = tool.sky
            qt.processEvents()
            spot = lambda x, y: sky._at(x, y).toPoint()
            press = lambda x, y: QTest.mouseClick(sky, Qt.LeftButton, Qt.NoModifier, spot(x, y))
            star = places[np.argmin(np.hypot(*(places - (750, 500)).T))]
            press(*star)
            check('прозорец: мярката излиза, без да чака каталозите', until(lambda: sky.card) and sky.answer['waiting'] and sky.answer['measured']['fwhm'] > 2 and sky.card.name.text() == 'Търся го…', sky.answer)
            check('прозорец: чакането не пречи на затварянето', not busy())
            first = app.tool_solver.press('a', result['wcs'], 150., 700., 6.)
            press(*star)
            slow.set()
            check('прозорец: после идва името', until(lambda: sky.answer and not sky.answer['waiting']) and sky.card.name.text() == 'Alcyone', sky.answer)
            check('прозорец: старото натискане спира', until(lambda: first and True) and first[-1]['waiting'], first)
            check('прозорец: прозорчето е цялото в снимката', sky.geometry().contains(sky.card.geometry()) and sky.card.isVisible(), (sky.geometry(), sky.card.geometry()))
            values = dict(sky.card.rows)
            check('прозорец: редовете', values['Разстояние'] == '408 ± 3 св. г.' and values['FWHM'].startswith('3,2') and {'Сигма (σ)', 'HFR', 'RA', 'Dec', 'Яркост'} <= set(values), values)
            sky.card.copy.click()
            words = qt.clipboard().text()
            check('прозорец: „Копирай“', words.startswith('Alcyone (сигурно)\n') and 'FWHM: 3,2' in words, words)
            same = sky.card
            tool.refresh()
            check('прозорец: друга решена снимка не го затваря', sky.card is same)
            press(150, 700)
            check('прозорец: празното място няма прозорче', until(lambda: sky.answer and not sky.answer['waiting']) and sky.card is None and until(lambda: sky.place is None, 3), sky.answer)
            press(150, 870)
            check('прозорец: непознатото', until(lambda: sky.answer and not sky.answer['waiting']) and sky.card.name.text() == 'Непознат обект', sky.answer)

            def wheel(point, turn):
                at = QPointF(point)
                qt.sendEvent(sky, QWheelEvent(at, sky.mapToGlobal(at), QPoint(), QPoint(0, turn), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False))
            whole, at = sky._box()[1], spot(*star)
            for _ in range(4):
                wheel(at, 120)
            at = spot(*star)   # the picture fills the window now: until then it keeps to the middle
            for _ in range(4):
                wheel(at, 120)
            moved = sky._at(*star) - QPointF(at)
            check('прозорец: колелцето приближава към мишката', sky._box()[1] > 5 * whole and moved.manhattanLength() < 2 * sky._box()[1], (sky._box()[1] / whole, moved))
            check('прозорец: идва пълната снимка', until(lambda: sky.full is not None) and (sky.full.width(), sky.full.height()) == SIZE)
            check('прозорец: приближената е същата като прегледа', sky.full.pixelColor(300, 600).value() == sky.image.pixelColor(100, 200).value())
            press(*star)
            check('прозорец: и приближена намира същата звезда', until(lambda: sky.answer and not sky.answer['waiting']) and math.hypot(sky.answer['x'] - star[0], sky.answer['y'] - star[1]) < 1, sky.answer)
            before, start = QPointF(sky.middle), QPoint(sky.width() // 2, 40)
            QTest.mousePress(sky, Qt.LeftButton, Qt.NoModifier, start)
            QTest.mouseMove(sky, start + QPoint(60, 30))
            QTest.mouseRelease(sky, Qt.LeftButton, Qt.NoModifier, start + QPoint(60, 30))
            check('прозорец: влаченето мести и не пита', abs((before - sky.middle).x() * sky._box()[1] - 60) < 1 and sky.answer is not None, (before, sky.middle))
            sky.grab()
            for _ in range(12):
                wheel(at, -120)
            check('прозорец: по-малка от цялата не става', sky.zoom is None and abs(sky._box()[1] - whole) < 1e-9)
            check('прозорец: полето се пита веднъж', sum('gea.esac' in a for a in asked) <= 2 and sum('skybot' in a for a in asked) == 1, asked)
            tool.hide()
            check('прозорец: затворен не държи снимката', app.tool_solver.place == (None, None) and sky.full is None and sky.card is None)
    from Interface import translate
    kinds = {*identity.TYPES.values(), *identity.MOVING.values(), *catalogues.NGC.values()}
    whys = re.findall(r"'((?:[а-я]+ )+[а-я]+)'", (ROOT / 'Backend/Tools/identity.py').read_text(encoding='utf-8').split('class Field')[1] + (ROOT / 'Backend/Tools/pointing.py').read_text(encoding='utf-8'))
    card = (ROOT / 'Interface/sky_card.py').read_text(encoding='utf-8')
    shown = {t for t in re.findall(r"'([^'\n]*[А-Яа-я][^'\n]*)'", card) if '{' not in t}
    translate.LANGUAGE = 'en'
    translate.load()
    shown -= {'звезда', 'звезди', ' дни', '″ в минута', '″ в секунда'}   # pieces, told with a number
    left = [t for t in [*map(sky_card.capital, kinds | set(whys)), *shown, '400 ± 30 св. г.', '2 звезди', '1 звезда', '15,0″ в секунда', '0,58″ в минута', '1,234 дни', 'Be звезда · B7III', 'Не отговаря: SIMBAD', 'цялата снимка']
            if translate.CYRILLIC.search(translate.tr(t))]
    translate.LANGUAGE = 'bg'
    check('думи: всичко е и на английски', not left and len(whys) > 6, left)
    check('думи: ъгли и часове', (sky_card.hours(359.9999999, True), sky_card.hours(56.8712, True), sky_card.arc(-.5)) == ('00h 00m 00,0s', '03h 47m 29,1s', '−00° 30′ 00″'))
    check('думи: разстоянието е толкова точно, колкото грешката', sky_card.years((402.3, 24.1)) == '400 ± 30 св. г.' and sky_card.years((1548., 31.)) == '1\u202f550 ± 40 св. г.', (sky_card.years((402.3, 24.1)), sky_card.years((1548., 31.))))


# Trails and satellites ---------------------------------------------------------------
MTG = ('MTG-I2', '1 A0530U          26352.86615278  .00000048  00000-0  00000+0 0  9990', '2 A0530   0.8910 308.2568 0002117 316.5642 137.8376  1.00268066  1182')
ISS = ('ISS (ZARYA)', '1 25544U          26351.83655880  .00003743  00000-0  73765-4 0  9999', '2 25544  51.6313 111.1537 0006976 139.6865 220.4642 15.49910440600223')
SITE = (40., 20., 100.)   # nobody's


def trail():
    from astropy import units as u
    from astropy.coordinates import GCRS, ITRS, TEME, CartesianRepresentation, EarthLocation
    from astropy.time import Time
    from astropy.utils import iers
    from sgp4.api import Satrec
    iers.conf.auto_download, iers.conf.auto_max_age = False, None
    # The library against the published verification of SGP4 (Vallado et al. 2006), the turning of the frames against astropy
    first = Satrec.twoline2rv('1 00005U 58002B   00179.78495062  .00000023  00000-0  28098-4 0  4753', '2 00005  34.2682 348.7242 1859667 331.7664  19.3264 10.82419157413667')
    _, r, _ = first.sgp4(first.jdsatepoch, first.jdsatepochF + .25)
    check('сателит: SGP4 дава публикуваните стойности', np.allclose(r, (-7154.03120202, -3783.17682504, -3536.19412294), atol=1e-5), r)
    when = 2461392.49217
    orbit = Satrec.twoline2rv(*MTG[1:])
    place = np.array(orbit.sgp4(math.floor(when), when - math.floor(when))[1])
    view = satellites.Sky(when, SITE)
    view.speed = view.speed * 0                                              # astropy is asked without the aberration
    ra, dec, far = view.seen(place[None])
    t = Time(when, format='jd', scale='utc')
    there = TEME(CartesianRepresentation(*place * u.km), obstime=t).transform_to(ITRS(obstime=t)).cartesian - EarthLocation.from_geodetic(SITE[1], SITE[0], SITE[2] * u.m).get_itrs(t).cartesian
    x, y, z = ITRS(there, obstime=t).transform_to(GCRS(obstime=t)).cartesian.xyz.to_value(u.km)
    off = solver._distance(ra[0], dec[0], math.degrees(math.atan2(y, x)) % 360, math.degrees(math.atan2(z, math.hypot(x, y)))) * 3600
    check('сателит: мястото съвпада с astropy', off < 2 and abs(far[0] - math.sqrt(x * x + y * y + z * z)) < 1, (off, far))
    ra, dec, _ = satellites.Sky(when, SITE).seen(place[None])
    wcs = dict(WCS, ra=float(ra[0]), dec=float(dec[0]))
    header = {'DATE-OBS': '2026-12-17T23:47:43.488', 'EXPTIME': 120., 'SITELAT': SITE[0], 'SITELONG': SITE[1], 'SITEELEV': SITE[2]}
    begin, late = when - 60 / 86400, 4                                       # the shutter opens four seconds after the time in the header
    seconds = np.arange(late, 120 + late, .02)
    sky_ = satellites.Sky(begin + seconds / 86400, SITE)
    ra, dec, _ = sky_.seen(np.array([orbit.sgp4(math.floor(begin), begin - math.floor(begin) + s / 86400)[1] for s in seconds]))
    x, y, _ = solver.to_pixels(wcs, ra, dec)
    path_ = plain = np.c_[x, y]
    for _ in range(5):
        path_ = plain - (bend(path_) - path_)
    other = np.c_[np.linspace(200, 700, 4000), np.linspace(900, 620, 4000)]

    def extra(image, draw):
        for line, light in ((path_, 2.2e5), (other, 2.2e5)):                 # 1.4 of the noise in a pixel
            for px, py in line[::10]:
                draw(px, py, light / len(line) * 10)
        yy, xx = np.mgrid[:SIZE[1], :SIZE[0]]
        image += 900 * np.exp(-((xx - 1200) ** 2 + (yy - 250) ** 2) / 2 / 60 ** 2) + 300 * np.exp(-(((xx - 1200) * .6 + (yy - 800) * .8) / 14) ** 2) * (np.hypot(xx - 1200, yy - 800) < 150)
    with tempfile.TemporaryDirectory() as folder:
        path, places, rows = scene(folder, wcs=wcs, header=header, extra=extra)
        picture = pointing.Picture(path, wcs).learn(rows)
        middle, side = path_[len(path_) // 2], other[len(other) // 2]
        line = satellites.trail(picture, *middle + (2, -2), 6)
        check('следа: намира се', line is not None and line['inside'] == (True, True), line)
        ends = np.array([[line['x1'], line['y1']], [line['x2'], line['y2']]])
        off = min(max(np.hypot(*(ends - path_[[0, -1]]).T)), max(np.hypot(*(ends - path_[[-1, 0]]).T)))
        check('следа: краищата', off < 12, off)
        check('следа: и близо до края', satellites.trail(picture, *path_[150], 6) is not None)
        rng = np.random.default_rng(2)
        far = lambda p: min(np.hypot(*(path_ - p).T).min(), np.hypot(*(other - p).T).min()) > 15
        false = [(p.round(), line) for p in rng.uniform((5, 5), np.array(SIZE) - 5, (60, 2)) if far(p) and (line := satellites.trail(picture, *p, 6))]
        glow = [p for p in rng.uniform((1080, 130), (1320, 370), (15, 2)).tolist() + rng.uniform((1060, 700), (1340, 900), (25, 2)).tolist() if far(p) and satellites.trail(picture, *p, 6)]
        check('следа: никъде другаде, и в мъглявина', not false and not glow, (false, glow))
        text = '\n'.join('\n'.join(orbit) for orbit in (ISS, MTG)) + '\n'
        network = {'gea.esac': rows_of(rows), 'pgc': '#nothing\n', 'ngc2000': '#nothing\n', 'skybot': '[]', 'satchecker': text}
        get, asked = answers(network)
        place = identity.Field(path, wcs, get)
        found = place.complete(*middle, 6)
        check('следа: сателитът се познава', found['kind'] == 'trail' and found['name'] == 'MTG-I2' and found['certainty'] == identity.SURE, found)
        found = place.complete(*side, 6)
        check('следа: чуждата остава без име', found['kind'] == 'trail' and found['certainty'] == identity.UNKNOWN and not found['name'] and 'measured' not in found, found)
        check('следа: мястото на наблюдателя не излиза', not any('40.0' in a or '20.0' in a or 'SITE' in a.upper() for a in asked if 'satchecker' in a or 'skybot' in a), asked)
        get, asked = answers({**network, 'satchecker': None})
        place = identity.Field(path, wcs, get)
        found = place.complete(*middle, 6)
        check('следа: без орбити се казва кой мълчи', found['kind'] == 'trail' and 'SatChecker' in found['silent'] and found['certainty'] is None, found)


PARTS = dict(servers=servers, field=field, measure=measure, recognise=recognise, answer=answer, trail=trail, window=window)

if __name__ == '__main__':
    for name in sys.argv[1:] or PARTS:
        PARTS[name]()
    print(f'\n{len(failures)} грешки' if failures else '\nВсичко е наред')
    sys.exit(bool(failures))
