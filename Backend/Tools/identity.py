"""The answer to a press on a solved picture: what was measured there and what the catalogues say it is.

``Field`` keeps one picture with the catalogues of its field, asked once. ``press`` answers at once with what is known so
far; ``complete`` waits for the rest and adds the names. A name is „сигурно“ only when one thing alone agrees in place and
light; otherwise it is „вероятно“ with the reason, or „не е в каталозите“. A server that is silent is said, never guessed."""
from __future__ import annotations
import concurrent.futures as cf, math, re, threading, time, urllib.parse
import numpy as np
from Backend.Tools import catalogues, satellites, solver
from Backend.Tools.pointing import LIGHT_YEARS, Picture

SURE, LIKELY, UNKNOWN, UNSEEN = 'сигурно', 'вероятно', 'не е в каталозите', 'не личи на кадъра'
TYPES = {'*': 'звезда', '**': 'двойна звезда', 'V*': 'променлива звезда', 'SB*': 'спектрално двойна звезда', 'EB*': 'затъмнително двойна звезда', 'EB?': 'затъмнително двойна звезда',
         'El*': 'елипсоидна променлива', 'Ro*': 'въртяща се променлива', 'a2*': 'променлива от вида α² CVn', 'BY*': 'променлива от вида BY Dra', 'RS*': 'променлива от вида RS CVn', 'Pu*': 'пулсираща звезда',
         'RR*': 'променлива от вида RR Lyr', 'Ce*': 'цефеида', 'cC*': 'класическа цефеида', 'WV*': 'цефеида от вида W Vir', 'dS*': 'променлива от вида δ Sct', 'gD*': 'променлива от вида γ Dor',
         'bC*': 'променлива от вида β Cep', 'SX*': 'променлива от вида SX Phe', 'Mi*': 'мирида', 'LP*': 'дългопериодична променлива', 'LP?': 'дългопериодична променлива', 'Ir*': 'неправилна променлива',
         'Er*': 'избухваща звезда', 'Be*': 'Be звезда', 'Ae*': 'звезда на Хербиг Ae/Be', 'Y*O': 'млада звезда', 'Y*?': 'възможна млада звезда', 'TT*': 'звезда от вида T Tau', 'Or*': 'променлива от вида Орион',
         'Em*': 'звезда с емисионни линии', 'Pe*': 'особена звезда', 'HB*': 'звезда от хоризонталния клон', 'RG*': 'червен гигант', 'RB*': 'звезда от клона на червените гиганти', 'AB*': 'звезда от асимптотния клон',
         's*b': 'син свръхгигант', 's*r': 'червен свръхгигант', 's*y': 'жълт свръхгигант', 'sg*': 'свръхгигант', 'C*': 'въглеродна звезда', 'S*': 'S звезда', 'WR*': 'звезда на Волф-Райе',
         'WD*': 'бяло джудже', 'BD*': 'кафяво джудже', 'LM*': 'звезда с малка маса', 'PM*': 'звезда с голямо собствено движение', 'HV*': 'звезда с голяма скорост', 'BS*': 'синя изостанала звезда', 'HS*': 'горещо подджудже',
         'MS*': 'звезда от главната последователност', 'CV*': 'катаклизмична двойна', 'No*': 'нова', 'SN*': 'свръхнова', 'Sy*': 'симбиотична звезда', 'XB*': 'рентгенова двойна', 'HXB': 'рентгенова двойна', 'LXB': 'рентгенова двойна',
         'Psr': 'пулсар', 'PN': 'планетарна мъглявина', 'pA*': 'звезда след асимптотния клон', 'HII': 'област HII', 'SNR': 'остатък от свръхнова', 'RNe': 'отражателна мъглявина', 'HH': 'обект на Хербиг-Аро',
         'OpC': 'разсеян куп', 'GlC': 'кълбовиден куп', 'Cl*': 'звезден куп', 'As*': 'звездна асоциация', 'G': 'галактика', 'GiG': 'галактика', 'GiP': 'галактика', 'GiC': 'галактика', 'BiC': 'галактика', 'IG': 'взаимодействащи галактики',
         'EmG': 'галактика с емисионни линии', 'SBG': 'галактика с бурно звездообразуване', 'AGN': 'активно галактично ядро', 'SyG': 'сейфъртова галактика', 'Sy1': 'сейфъртова галактика', 'Sy2': 'сейфъртова галактика',
         'LIN': 'галактика от вида LINER', 'rG': 'радиогалактика', 'QSO': 'квазар', 'Bla': 'блазар', 'BLL': 'блазар', 'LSB': 'галактика с ниска яркост'}
MOVING = {'Comet': 'комета', 'Planet': 'планета', 'Dwarf': 'планета джудже'}


AGAIN = 60   # seconds after which a server that was silent is asked again
GREEK = dict(zip('alf bet gam del eps zet eta tet iot kap lam mu nu ksi omi pi rho sig tau ups phi chi psi ome'.split(), 'αβγδεζηθικλμνξοπρστυφχψω'))


def tidy(name):
    """A name of SIMBAD as people write it: '* tet01 Ori C' is θ¹ Ori C, 'NAME Alcyone' is Alcyone."""
    for mark in ('NAME ', 'V* ', '** ', '* '):
        name = name.removeprefix(mark)
    found = re.match(r'([a-z]{2,3})\.?0?(\d)?(?= )', name)
    return GREEK[found[1]] + ' ¹²³⁴⁵⁶⁷⁸⁹'[int(found[2] or 0)].strip() + name[found.end():] if found and found[1] in GREEK else name


def known(names):
    """The names worth telling out of the many in SIMBAD: its own, Bayer's, the variable one, then the great catalogues."""
    order = ('NAME ', '* ', 'V* ', 'M ', 'NGC ', 'IC ', 'HR ', 'HD ', 'HIP ', 'TYC ', 'BD', 'UGC ', '2MASS ')
    found = [tidy(name) for mark in order for name in names if name.startswith(mark)]
    return list(dict.fromkeys(found))[:7]


def visual(g, colour):
    """V of a star from Gaia (Riello et al. 2021, for -0.5 < BP-RP < 5), good to some hundredths."""
    return g + .02704 - .01424 * colour + .2156 * colour ** 2 - .01426 * colour ** 3 if colour == colour and -.5 < colour < 5 else g


def distance(star):
    """(light years, their error) from the parallax, or None when it is too uncertain to be turned over (Bailer-Jones 2015)."""
    plx, error = star['plx'], math.hypot(star['e_plx'], .03)   # .03: the uneven zero point of the parallaxes (Lindegren 2021)
    if not plx > 0 or not error / plx < .1:
        return None
    years = 1000 / plx * LIGHT_YEARS
    return years, years * error / plx


class Left(Exception):
    """Somebody pressed elsewhere meanwhile: this answer is not wanted any more."""


def begin(work, *args):
    """A job on a thread of its own, which the program does not wait for when it closes: a server may be silent for long."""
    job = cf.Future()

    def run():
        try:
            job.set_result(work(*args))
        except BaseException as error:  # noqa: B036 - given to whoever asks for the result
            job.set_exception(error)
    threading.Thread(target=run, name='place', daemon=True).start()
    return job


class Field:
    def __init__(self, path, wcs, get=solver.fetch):
        self.picture, self.get = Picture(path, wcs), get
        width, height = self.picture.size
        self.centre = tuple(round(v, 4) for v in self.picture.to_sky(width / 2, height / 2))
        self.radius = max(solver._distance(*self.centre, *self.picture.to_sky(*p)) for p in ((0, 0), (width, 0), (0, height), (width, height)))
        # As deep as gives some thousands of stars; a fainter one is asked for alone when it is pressed
        r = self.radius
        self.limit = 17 if r < .3 else 16 if r < .6 else 15 if r < 1 else 14 if r < 1.6 else 13 if r < 3 else 11 if r < 6 else 9
        self.guard = threading.Lock()
        self.work = dict(stars=self._stars, extended=lambda: catalogues.extended(*self.centre, round(min(r, 5), 3), get), orbits=self._orbits)
        if self.picture.when:
            self.work['moving'] = self._moving
        self.jobs, self.asked = {}, {}
        for name in self.work:
            if name != 'orbits':                                 # five megabytes: only when a trail is pressed
                self._job(name)

    # The catalogues of the field --------------------------------------------------------
    def _stars(self):
        rows = catalogues.gaia(*self.centre, round(self.radius * 1.02, 3), self.limit, self.get)
        self.picture.learn(rows)
        return rows

    def _moving(self):
        """The bodies of the Solar System, shifted from the centre of the Earth to the observer when the header tells the place."""
        found = catalogues.moving(*self.centre, round(self.radius, 3), round(self.picture.when, 5), self.get)
        site = satellites.observer(self.picture.header)
        shift = satellites.Sky(self.picture.when, site).site[0] / satellites.AU if site else np.zeros(3)
        listed = []
        for body in found:
            ra, dec = math.radians(body['ra']), math.radians(body['dec'])
            line = np.array([math.cos(dec) * math.cos(ra), math.cos(dec) * math.sin(ra), math.sin(dec)]) * body['distance'] - shift
            listed.append(dict(body, ra=math.degrees(math.atan2(line[1], line[0])) % 360, dec=math.degrees(math.asin(line[2] / np.linalg.norm(line))),
                               error=math.hypot(body['error'] if body['error'] == body['error'] else 0, 1., 0 if site else 8.8 / body['distance'])))
        return listed

    def _orbits(self):
        rows = catalogues.orbits(round(self.picture.when, 1), self.get)
        return satellites.crossing(self.picture, rows, satellites.observer(self.picture.header))

    def _job(self, name):
        with self.guard:
            job = self.jobs.get(name)
            if job is None or job.done() and job.exception() and time.monotonic() - self.asked[name] > AGAIN:
                self.jobs[name], self.asked[name] = begin(self.work[name]), time.monotonic()
            return self.jobs[name]

    def _have(self, name, wait):
        """(what a catalogue said, or None; why not). It is waited for as long as ``wait()`` says so."""
        job = self.jobs.get(name) if not wait or name not in self.work else self._job(name)
        if job is None or not wait and not job.done():
            return None, None
        while not cf.wait([job], .2 if wait else 0).done:
            if not wait():
                raise Left
        try:
            return job.result(), None
        except (ValueError, OSError, KeyError) as error:
            return None, str(error) or type(error).__name__

    # The answer --------------------------------------------------------------------------
    def press(self, x, y, reach):
        """What is known at once: the measurement, and the name if the stars of the field are here."""
        found = self.picture.look(x, y, reach)
        return self._answer(x, y, reach, found, False)

    def complete(self, x, y, reach, wanted=lambda: True):
        """Waits for the catalogues and asks for the names; raises Left when it is no longer ``wanted``."""
        answer = self._answer(x, y, reach, self.picture.look(x, y, reach), wanted)
        return dict(answer, silent=list(dict.fromkeys(answer['silent'])))

    def _answer(self, x, y, reach, found, wait):
        silent = []

        def have(name, title):
            rows, problem = self._have(name, wait)
            if problem:
                silent.append(title)
            return rows
        answer = dict(kind=None, x=x, y=y, waiting=not wait, silent=silent)
        have('stars', 'Gaia')                                   # first: it also puts the field right
        if found and wait:
            found = self.picture.look(x, y, reach) or found     # and gives the light its magnitude
        if found:
            answer.update(x=found['x'], y=found['y'], measured=found)
        star = self.picture.star(found) if found else None
        if found and found['defect'] and not (star and star['certain']):   # a very sharp star stands where the catalogue has it
            return dict(answer, kind='defect', waiting=False)
        if wait and not star and self.picture.frames == 1:
            line = satellites.trail(self.picture, x, y, reach)
            if line:
                return self._trail(answer, line, silent, wait)
        sure = star and star['certain']                          # nobody waits for what is not needed
        galaxy = self._extended(x, y, reach, found, (self._have('extended', False)[0] if sure else have('extended', 'VizieR')) or [])
        if galaxy and galaxy['core']:                            # Gaia also lists the bright cores of galaxies
            return dict(answer, kind='extended', certainty=SURE, waiting=False, **galaxy)
        if not sure:
            body = self._body(found, have('moving', 'SkyBoT') or [], star)
            if body:
                return dict(answer, kind='moving', waiting=False, **body)
            if wait and found and 'stars' in self.jobs:          # fainter than the stars of the field, or mixed with such
                deeper = self._deeper(found, silent)
                star = self.picture.star(found, deeper) if deeper is not None and len(deeper) else star
        if star:
            return self._star(answer, star, wait)
        if galaxy:
            return dict(answer, kind='extended', certainty=SURE if galaxy.pop('lit') else UNSEEN, waiting=False, **galaxy)
        if found:
            return dict(answer, kind='unknown', certainty=UNKNOWN if wait and not silent else None)
        return answer

    def _deeper(self, found, silent):
        """The Gaia stars around one place, without a limit."""
        reach = max(6 * self.picture.shape.sigma, 2.5 * self.picture.fwhm) * self.picture.wcs['scale'] / 3600
        try:
            return catalogues.gaia(round(found['ra'], 5), round(found['dec'], 5), round(reach, 5), None, self.get)
        except ValueError:
            silent.append('Gaia') if 'Gaia' not in silent else None
            return None

    def _star(self, answer, star, wait):
        row = star['star']
        ident = f"Gaia DR3 {int(row['id'])}"
        out = dict(answer, kind='star', certainty=SURE if star['certain'] else LIKELY, reason=star['reason'], ident=ident, name=ident, names=[],
                   type='звезда', spectrum='', g=float(row['g']), colour=float(row['colour']), distance=distance(row),
                   motion=float(math.hypot(row['pmra'], row['pmdec'])), blended=[f"Gaia DR3 {int(o['id'])}" for o in star['blended']], variable='', period=math.nan, v=math.nan)
        if wait:
            self._names(out, row)
        return out

    def _names(self, out, row):
        """SIMBAD by the number of the star, and the lists of VizieR by its place in the year 2000; whichever answers."""
        ra, dec = catalogues.moved(np.array([row]), 2000)
        jobs = {begin(catalogues.simbad, out['ident'], self.get): 'SIMBAD',
                begin(catalogues.names, round(float(ra[0]), 6), round(float(dec[0]), 6), 6 / 3600, self.get): 'VizieR'}
        said, expected = {}, visual(row['g'], row['colour'])
        for job in self._first(jobs):
            try:
                said[jobs[job]] = job.result()
            except (ValueError, OSError, KeyError):
                out['silent'].append(jobs[job])
        for job, title in jobs.items():
            if not job.done():
                out['silent'].append(title)
        entry = said.get('SIMBAD')
        if entry:
            names = known(['* ' + entry['name'][2:] if entry['name'].startswith('* ') else entry['name'], *entry['names']])
            out.update(name=names[0] if names else tidy(entry['name']), names=names, type=TYPES.get(entry['type'], out['type']), spectrum=entry['spectrum'], simbad=True)
            if abs(entry['v'] - expected) < .6:                  # some magnitudes in SIMBAD belong to another star or are mistyped
                out['v'] = entry['v']
        for other in said.get('VizieR') or []:
            same = other['distance'] < 2.5 and (other['v'] != other['v'] or abs(other['v'] - expected) < .6)
            if not same:
                continue
            names = [tidy(name) for name in other['names']]
            if out['name'] == out['ident'] and names:
                out['name'] = names[0]
            out['names'] += [name for name in names if name not in out['names']]
            out['v'] = other['v'] if out['v'] != out['v'] else out['v']
            out['spectrum'] = out['spectrum'] or other['spectrum']
            if other['variable']:
                out.update(variable=other['variable'], period=other['period'])
                out['type'] = 'променлива звезда' if out['type'] == 'звезда' else out['type']
        out['names'] = [n for n in out['names'] if n not in (out['name'], out['ident'])]

    @staticmethod
    def _first(jobs):
        """Those that are ready soon after the first one that said something; a silent server holds nobody."""
        done, rest = cf.wait(jobs, return_when=cf.FIRST_COMPLETED)
        useful = any(not job.exception() and job.result() for job in done)
        more, _ = cf.wait(rest, timeout=5 if useful else 30)
        return [*done, *more]

    def _extended(self, x, y, reach, found, rows):
        """The galaxy, nebula or cluster at a place, the smallest one: dict(name, names, type, size, core), or None."""
        best = None
        scale = self.picture.wcs['scale'] / 60                   # arcminutes in a pixel
        for row in rows:
            (px, py), = self.picture.to_picture(np.array([row['ra']]), np.array([row['dec']]))
            (nx, ny), = self.picture.to_picture(np.array([row['ra']]), np.array([row['dec'] + 1 / 60]))
            if not math.isfinite(px + nx):
                continue
            place = (found['x'], found['y']) if found else (x, y)
            dx, dy = place[0] - px, place[1] - py
            north = np.array([nx - px, ny - py]) / max(math.hypot(nx - px, ny - py), 1e-9)
            east = np.array([north[1], -north[0]]) if np.linalg.det(self.picture.wcs['cd']) > 0 else np.array([-north[1], north[0]])
            turn = math.radians(row['angle'])
            axis = north * math.cos(turn) + east * math.sin(turn)
            a, b = max(row['major'] / 2 / scale, 1.), max(row['minor'] / 2 / scale, 1.)
            along, across = dx * axis[0] + dy * axis[1], dx * axis[1] - dy * axis[0]
            inside = math.hypot(along / a, across / b)
            core = row['kind'] == 'галактика' and found is not None and math.hypot(dx, dy) < max(1.5 * self.picture.fwhm, min(.15 * b, 5 * self.picture.fwhm))
            core, centred = bool(core), math.hypot(x - px, y - py) <= max(reach, 2 * self.picture.fwhm)
            if (inside < 1 or core or centred) and (best is None or (not core, not centred, a) < best[0]):
                best = (not core, not centred, a), row, core, centred, (float(px), float(py))
        if best is None:
            return None
        _, row, core, centred, middle = best
        lit = core or self._lit(x, y)
        # Between the stars of a cluster there is nothing; the middle of a thing, where its mark stands, is always told
        if not centred and (not lit or 'куп' in row['kind'] and row['kind'] != 'кълбовиден куп'):
            return None
        return dict(x=middle[0], y=middle[1], name=row['name'], names=row['names'], type=row['kind'], size=(row['major'], row['minor']), core=core, lit=lit or 'куп' in row['kind'], ident=(row['names'] or [row['name']])[-1])

    def _lit(self, x, y):
        """Whether the place itself is brighter than the sky of the picture."""
        part, far, _, _ = self.picture.window(x, y, 1.5 * self.picture.fwhm)
        light = part[(far <= 1.5 * self.picture.fwhm) & np.isfinite(part)]
        return len(light) > 5 and np.median(light) - self.picture.background > 3 * 1.2533 * self.picture.noise * self.picture.uneven / math.sqrt(len(light))

    def _body(self, found, rows, star):
        """The planet, comet or asteroid at a place: dict(...), or None."""
        if not found or not rows:
            return None
        listed = []
        places = self.picture.to_picture(np.array([r['ra'] for r in rows]), np.array([r['dec'] for r in rows]))
        scale = self.picture.wcs['scale']
        for row, (px, py) in zip(rows, places):
            off = math.hypot(found['x'] - px, found['y'] - py) * scale
            moved = math.hypot(row['dra'], row['ddec']) * self.picture.span / 3600 / 2
            sigma = math.hypot(row['error'], .3 * self.picture.fwhm * scale)
            comet = row['kind'].startswith('Comet')
            light = None if comet or 'g' not in found else found['g'] - row['v']      # V - G is .2 to .3 for an asteroid
            # What is far too faint for this light, or for this picture at all, only happens to stand there
            if not comet and row['v'] > min(found.get('least', math.inf), self.picture.faint or 15) + 1.8:
                continue
            if off < 3 * sigma + moved and (light is None or -1.8 < light < 1.3):
                listed.append((off, row, light, off < 2 * sigma + moved))
        if not listed:
            return None
        listed.sort(key=lambda item: item[0])
        _, row, light, close = listed[0]
        comet = row['kind'].startswith('Comet')
        alone = len(listed) == 1 and close and star is None and (light is not None or comet)
        kind = next((word for key, word in MOVING.items() if row['kind'].startswith(key)), 'астероид')
        number = str(row['number'] or '').strip()
        name = row['name'] if comet or not number.isdigit() or kind == 'планета' else f"({number}) {row['name']}"
        return dict(name=name, names=[], ident=name, type=kind, certainty=SURE if alone else LIKELY,
                    reason='' if alone else 'на същото място има и звезда' if star else 'мястото се разминава' if not close else 'яркостта не може да се сравни' if len(listed) == 1 else 'има и друго тяло наблизо',
                    v=row['v'], away=row['distance'], speed=math.hypot(row['dra'], row['ddec']) / 60)

    def _trail(self, answer, line, silent, wait):
        out = dict(answer, kind='trail', line=line, certainty=UNKNOWN, waiting=False, name='', names=[], type='следа')
        out.pop('measured', None)                                # a piece of a trail is no star: its light means nothing
        site = satellites.observer(self.picture.header)
        if not self.picture.when or not site:
            return dict(out, certainty=None, reason='в хедъра няма час на снимката' if not self.picture.when else 'в хедъра няма място на наблюдение')
        crossings, problem = self._have('orbits', wait)
        if problem:
            silent.append('SatChecker')
            return dict(out, certainty=None)
        listed = satellites.match(self.picture, line, crossings)
        if not listed:
            return out
        best = listed[0]
        return dict(out, certainty=SURE if best['certain'] else LIKELY, name=best['name'], names=[f"NORAD {best['number']}"], ident=str(best['number']), type='сателит',
                    reason='' if best['certain'] else 'пасват няколко' if len(listed) > 1 else 'краищата на следата не се виждат' if best['along'] is None else 'пътят се разминава малко',
                    others=[item['name'] for item in listed[1:4]], range=best['distance'], speed=float(best['speed']))


def link(answer):
    """The page of the thing at SIMBAD, or None."""
    if answer.get('kind') not in ('star', 'extended'):
        return None
    return solver.SIMBAD + 'sim-id?' + urllib.parse.urlencode({'Ident': answer['ident']})
