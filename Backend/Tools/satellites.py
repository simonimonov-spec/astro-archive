"""A trail in a picture, and which satellite left it.

The trail: the straight line through a place along which the median of the light stands over both of its sides; stars on
the way do not move a median (the idea of the Radon search of Nir et al. 2018, for one place). It is then followed to its ends.
The satellite: the orbits of the day (TLE) go through SGP4 (Vallado et al. 2006; the library sgp4 of Brandon Rhodes) and ERFA
to places among the stars, as seen by the observer. Such an orbit is good to a kilometre or so across the path and worse
along it (Vallado and Cefola 2012), so a name needs the line, the direction and, when the trail ends in the picture, the time.
The observer's place is read from the header and stays on this computer."""
from __future__ import annotations
import math
import numpy as np
from Backend.Tools import solver

LEAST = 6             # sigmas of the median along the trail: some ten thousand lines are tried
AU, LIGHT = 149597870.7, 299792.458   # km, km/s
ACROSS, ALONG = 4., 40.               # km an orbit of the day may be off, across its path and along it
TURN = .5                             # degrees between the trail and the path; the real ones agreed to a few hundredths
CLOCK = 10.                            # seconds: the header tells when the exposure was ordered, and the shutter was 3 to 6 later


# The trail ---------------------------------------------------------------------------
def trail(picture, x, y, reach):
    """dict(x1, y1, x2, y2, inside: which ends are true ends, angle, width, strength) of the trail at a place, or None."""
    from scipy.ndimage import gaussian_filter, map_coordinates
    f = picture.fwhm
    half = 60 * f                                             # of the line that is searched
    part, _, left, top = picture.window(x, y, half + 7 * f)
    good = np.isfinite(part)
    if good.sum() < 50:
        return None
    smooth = gaussian_filter(np.where(good, part, np.median(part[good])), f / 2.3548)
    spread = 1.4826 * np.median(np.abs(smooth - np.median(smooth)))
    along = np.arange(-half, half + 1, f)
    angles = np.radians(np.arange(0, 180, .45))
    offsets = np.arange(-reach, reach + .1, f / 2)
    c, s = np.cos(angles)[:, None, None], np.sin(angles)[:, None, None]

    def rows(shift):   # the light along every line, moved sideways by ``shift``
        o = offsets[None, :, None] + shift
        return map_coordinates(smooth, [y - top + s * along + c * o, x - left + c * along - s * o], order=1, cval=np.nan)
    middle, one, two = rows(0), rows(-4 * f), rows(4 * f)
    best = None
    count = len(along)
    for start in (0, count // 4, count // 2):                 # the place may be near an end of the trail
        cut = slice(start, start + count // 2 + 1)            # a line that leaves the picture has no median and drops out
        light = [np.median(v[..., cut], -1) for v in (middle, one, two)]
        score = (light[0] - np.maximum(light[1], light[2])) / (1.2533 * spread / math.sqrt(count // 2 + 1))
        score = np.where(np.isfinite(score), score, -np.inf)
        i, j = np.unravel_index(np.argmax(score), score.shape)
        if np.isfinite(score[i, j]) and (best is None or score[i, j] > best[0]):
            best = float(score[i, j]), float(angles[i]), float(offsets[j]), float(along[cut].mean())
    if best is None or best[0] < LEAST:
        return None
    strength, angle, offset, middle_ = best
    u = np.array([math.cos(angle), math.sin(angle)])
    n = np.array([-u[1], u[0]])
    found = follow(picture, np.array([x, y]) + offset * n + middle_ * u, u, strength)
    if found is None:
        return None
    a, b = np.array([found['x1'], found['y1']]), np.array([found['x2'], found['y2']])
    u = (b - a) / found['length']
    t, off = (np.array([x, y]) - a) @ u, abs((np.array([x, y]) - a) @ np.array([-u[1], u[0]]))
    # The place itself must be on the trail: half of a line can also shine beyond its end
    return found if -2 * f < t < found['length'] + 2 * f and off < reach + f else None


def follow(picture, start, u, strength):
    """The trail from a point on it to both of its ends."""
    f = picture.fwhm
    length, side = 10 * f, np.arange(-6 * f, 6 * f + .1, max(f / 6, .5))
    width, height = picture.size

    def block(centre, u):
        """Where across the line the light is, how strong and how wide, in a piece of ten FWHM."""
        n = np.array([-u[1], u[0]])
        steps = np.arange(-length / 2, length / 2, 1.)
        at = centre + steps[:, None, None] * u + side[None, :, None] * n
        ix, iy = np.rint(at[..., 0]).astype(int), np.rint(at[..., 1]).astype(int)
        fits = (ix >= 0) & (iy >= 0) & (ix < width) & (iy < height)
        if fits[:, np.abs(side) < 2 * f].mean() < .5:
            return None
        v = np.where(fits, picture.plane[np.clip(iy, 0, height - 1), np.clip(ix, 0, width - 1)], np.nan)
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', RuntimeWarning)
            profile = np.nanmedian(v, 0)
        profile = np.convolve(np.nan_to_num(profile, nan=float(np.nanmedian(profile))), np.ones(3) / 3, 'same')
        far = np.abs(side) > 3 * f
        one, two = np.median(profile[side < -3 * f]), np.median(profile[side > 3 * f])
        sky = one + (two - one) * np.clip((side / f + 4.5) / 9, 0, 1)         # the glow of a star or a nebula leans to one side
        noise = max(1.4826 * np.median(np.abs(profile - sky)[far]), picture.noise * 1.2533 / math.sqrt(len(steps)), abs(two - one) / 6)
        near = np.abs(side) <= 1.5 * f
        lit = np.clip(profile - sky, 0, None) * near
        peak = float(lit.max() / noise)
        where = float((lit * side).sum() / lit.sum()) if lit.sum() > 0 else 0.
        wide = float((profile - sky > lit.max() / 2).sum() * (side[1] - side[0]))
        return peak, where, wide, float(lit.max())
    points, wides, lights, tried = [], [], [], []
    for way in (1, -1):
        missed, k = 0, 0 if way == 1 else 1
        while missed < 6:
            if len(points) >= 3:                              # the line through what is found so far
                p = np.array(sorted(points))
                line = np.polyfit(p[:, 0], p[:, 1], 1 if len(p) < 12 else 2)
                shift = float(np.polyval(line, way * k * length))
            else:
                shift = 0.
            n = np.array([-u[1], u[0]])
            found = block(start + way * k * length * u + shift * n, u)
            if found is None:                                 # out of the picture
                break
            tried.append(way * k * length)
            if found[0] > 3 and abs(found[1]) < f:
                points.append((way * k * length, shift + found[1]))
                wides.append(found[2])
                lights.append(found[3])
                missed = 0
            else:
                missed += 1
            k += 1
    if len(points) < 6:
        return None
    order = np.argsort([t for t, _ in points])
    p, wides, lights = np.array(points)[order], np.array(wides)[order], np.array(lights)[order]
    n = np.array([-u[1], u[0]])
    ends = _ends(picture, start, u, n, np.polyfit(p[:, 0], p[:, 1], 1 if len(p) < 12 else 2), length)
    if ends is None:
        return None
    (first, open_first), (last, open_last) = ends
    kept = (p[:, 0] > first - length / 2) & (p[:, 0] < last + length / 2)
    p, wides, lights = p[kept], wides[kept], lights[kept]
    if len(p) < 6:
        return None
    line = np.polyfit(p[:, 0], p[:, 1], 1 if len(p) < 12 else 2)
    rest = p[:, 1] - np.polyval(line, p[:, 0])
    uneven = 1.4826 * np.median(np.abs(lights - np.median(lights))) / np.median(lights)
    # A trail is straight, thin, without gaps and evenly bright; a filament of a nebula or the glow of a star is not
    if np.sqrt(np.mean(rest ** 2)) > .6 * f or np.median(wides) > 5 * f or uneven > .5 or len(p) < .7 * sum(first <= t <= last for t in tried):
        return None
    (x1, y1), (x2, y2) = (start + t * u + np.polyval(line, t) * n for t in (first, last))
    return dict(x1=float(x1), y1=float(y1), x2=float(x2), y2=float(y2), inside=(not open_first, not open_last), angle=math.degrees(math.atan2(y2 - y1, x2 - x1)),
                width=float(np.median(wides)), strength=strength, length=float(math.hypot(x2 - x1, y2 - y1)))


def _ends(picture, start, u, n, line, length):
    """Both ends as ((place along the line, whether the trail may go on), ...): where the light along the line drops
    for good. Every pixel over half of the light of the trail speaks for it, every other against; the end is where the sum is
    the greatest."""
    f, (width, height) = picture.fwhm, picture.size
    sides = []
    for way in (-1, 1):
        s = np.arange(0, math.hypot(width, height), 1.) * way
        at = start + s[:, None] * u + np.polyval(line, s)[:, None] * n
        off = (at[:, 0] < 0) | (at[:, 1] < 0) | (at[:, 0] > width - 1) | (at[:, 1] > height - 1)
        at = at[:int(np.argmax(off))] if off.any() else at

        def lane(shift):
            return picture.plane[np.clip(np.rint(at[:, 1] + shift * n[1]).astype(int), 0, height - 1), np.clip(np.rint(at[:, 0] + shift * n[0]).astype(int), 0, width - 1)]
        light = np.mean([lane(d) for d in (-f / 3, 0, f / 3)], 0) - np.median([lane(d) for d in (-4 * f, -3.5 * f, 3.5 * f, 4 * f)], 0)
        sides.append((s[:len(at)], np.nan_to_num(light)))
    level = max((float(np.median(light[:int(1.5 * length)])) for _, light in sides if len(light) > length), default=0.) / 2
    if level <= 0:
        return None
    ends = []
    for s, light in sides:
        if len(light) < 2:
            ends.append((0., True))
            continue
        spread = 1.4826 * float(np.median(np.abs(light - np.median(light))))
        last = int(np.argmax(np.cumsum(np.clip(light, -3 * spread, 2 * level + 3 * spread) - level)))   # stars on the way count no more than the trail
        beyond, near = light[last:last + int(5 * length)], light[:int(5 * length)]
        # An end by the edge, or where the sky is rougher (a nebula), only says that the trail is not seen further
        rough = 1.4826 * float(np.median(np.abs(beyond - np.median(beyond)))) > 1.5 * 1.4826 * float(np.median(np.abs(near - np.median(near))))
        ends.append((float(s[last]), len(light) - last < 5 * length or rough))
    return ends


# The satellite -----------------------------------------------------------------------
def observer(header):
    """(latitude, longitude east, height in metres) from the header, or None."""
    def value(*names):
        for name in names:
            text = str(header.get(name) if header.get(name) is not None else '').strip().replace(':', ' ')
            try:
                parts = [abs(float(p)) / 60 ** i for i, p in enumerate(text.split())]
            except ValueError:
                continue
            if parts:
                return -sum(parts) if text.startswith('-') else sum(parts)
        return None
    lat, lon = value('SITELAT', 'OBSLAT', 'LAT-OBS', 'OBSGEO-B'), value('SITELONG', 'OBSLONG', 'LONG-OBS', 'OBSGEO-L')
    if lat is None or lon is None or not -90 <= lat <= 90 or not -180 <= lon <= 360 or lat == lon == 0:
        return None
    return lat, lon, value('SITEELEV', 'OBSALT', 'ALT-OBS', 'OBSGEO-H') or 0.


class Sky:
    """From the frame of the orbits (TEME) to directions among the stars, at an array of moments (Julian days UTC)."""
    def __init__(self, when, site):
        import erfa
        when = np.atleast_1d(np.asarray(when, float))
        day = np.floor(when - .5) + .5
        part = when - day
        tt = erfa.taitt(*erfa.utctai(day, part))
        turn = erfa.rz(erfa.gmst82(day, part), np.eye(3))                       # to the turning Earth
        back = np.swapaxes(erfa.c2t06a(*tt, day, part, 0, 0), -1, -2)           # to the stars; UT1 is within a second of UTC
        ground = np.array(erfa.gd2gc(1, math.radians(site[1]), math.radians(site[0]), site[2])) / 1000
        self.turn, self.site = back @ turn, back @ ground
        self.speed = np.asarray(erfa.epv00(*tt)[1]['v']) * AU / 86400 / LIGHT

    def seen(self, places):
        """(ra, dec, distance in km) of one place for every moment. The motion of the Earth moves the stars of the catalogue,
        but not a satellite."""
        line = np.einsum('nij,nj->ni', self.turn, places) - self.site
        far = np.linalg.norm(line, axis=1)
        unit = line / far[:, None] - self.speed
        return np.degrees(np.arctan2(unit[:, 1], unit[:, 0])) % 360, np.degrees(np.arctan2(unit[:, 2], np.hypot(unit[:, 0], unit[:, 1]))), far


def crossing(picture, orbits, site):
    """The satellites that crossed the picture during the exposure: [dict(name, number, points, seconds, distance, away)],
    ``points`` is the path in pixels. SGP4 gives a few moments of each; between them a cubic is right to some metres."""
    from sgp4.api import Satrec
    start, span = picture.when - picture.exposure / 172800, picture.exposure
    knots = np.linspace(0, span, max(2, math.ceil(span / 120) + 1))
    day = math.floor(start)
    up = Sky(picture.when, site)
    up = up.turn[0].T @ up.site[0]                                              # the observer in the frame of the orbits
    ground = np.linalg.norm(up)
    names, places, speeds = [], [], []
    for name, one, two in orbits:
        try:
            orbit = Satrec.twoline2rv(one, two)
        except ValueError:
            continue
        error, r, v = orbit.sgp4(day, picture.when - day)
        if error:
            continue
        height = math.sqrt(r[0] * r[0] + r[1] * r[1] + r[2] * r[2])
        apart = math.acos(max(-1., min(1., (r[0] * up[0] + r[1] * up[1] + r[2] * up[2]) / height / ground)))
        rate = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]) / height
        if apart > math.acos(min(1., ground / height)) + rate * span / 2 + .02:   # under the horizon all the time
            continue
        states = [orbit.sgp4(day, start - day + k / 86400) for k in knots]
        if not any(state[0] for state in states):
            names.append((name, orbit.satnum))
            places.append([state[1] for state in states])
            speeds.append([state[2] for state in states])
    if not names:
        return []
    places, speeds = np.array(places), np.array(speeds)

    def at(second, which):
        """Places of satellites at one second, or of one satellite at many."""
        k = np.clip(np.searchsorted(knots, second, 'right') - 1, 0, len(knots) - 2)
        h = knots[1] - knots[0]
        t = np.asarray((second - knots[k]) / h)[..., None]
        return ((1 + 2 * t) * (1 - t) ** 2 * places[which, k] + t * (1 - t) ** 2 * h * speeds[which, k]
                + t * t * (3 - 2 * t) * places[which, k + 1] + t * t * (t - 1) * h * speeds[which, k + 1])
    width, height = picture.size
    centre = picture.to_sky(width / 2, height / 2)
    ra, dec = map(math.radians, centre)
    toward = np.array([math.cos(dec) * math.cos(ra), math.cos(dec) * math.sin(ra), math.sin(dec)])
    radius = max(solver._distance(*centre, *picture.to_sky(*p)) for p in ((0, 0), (width, 0), (0, height), (width, height)))
    seconds, everyone = np.linspace(0, span, max(2, math.ceil(span) + 1)), np.arange(len(names))
    sky, near = Sky(start + seconds / 86400, site), np.zeros((len(seconds), len(names)), bool)
    for n, second in enumerate(seconds):                                       # the fastest pass two degrees in a second
        line = at(second, everyone) @ sky.turn[n].T - sky.site[n]
        near[n] = line @ toward > math.cos(math.radians(radius + 1.5)) * np.linalg.norm(line, axis=1)
    found = []
    for i in np.flatnonzero(near.any(0)):
        when = np.flatnonzero(near[:, i])
        when = np.linspace(seconds[max(when[0] - 1, 0)], seconds[min(when[-1] + 1, len(seconds) - 1)], 81)
        ra, dec, far = Sky(start + when / 86400, site).seen(at(when, i))
        points = picture.to_picture(ra, dec)
        off = np.nan_to_num(np.hypot(*np.maximum(np.maximum(-points, points - (width, height)), 0).T), nan=np.inf)
        found.append(dict(name=names[i][0], number=names[i][1], points=points, seconds=when, distance=float(far[off.argmin()]), away=float(off.min())))
    return found


def match(picture, line, crossings):
    """The satellites whose path agrees with a trail, the closest first: [dict(name, number, distance, certain, across, along,
    turn)]: kilometres across the path, seconds along it, degrees."""
    scale = picture.wcs['scale'] / 206265                     # radians in a pixel
    ends = np.array([[line['x1'], line['y1']], [line['x2'], line['y2']]])
    middle, u = ends.mean(0), (ends[1] - ends[0]) / max(line['length'], 1e-9)
    listed = []
    for item in crossings:
        points = item['points']
        good = np.isfinite(points).all(1)
        if good.sum() < 2:
            continue
        points, seconds = points[good], item['seconds'][good]
        t = (points - middle) @ u                             # along the trail
        o = (points - middle) @ np.array([-u[1], u[0]])       # across it
        if t[-1] < t[0]:
            t, o, seconds = t[::-1], o[::-1], seconds[::-1]
        if not (np.diff(t) > 0).all():
            continue
        km = scale * item['distance']                         # in a pixel
        speed = abs(t[-1] - t[0]) / max(abs(seconds[-1] - seconds[0]), 1e-9)      # pixels a second
        slack = ALONG / km + CLOCK * speed
        low, high = max(t[0] - slack, -line['length'] / 2), min(t[-1] + slack, line['length'] / 2)
        if high <= low:
            continue
        where = np.linspace(low, high, 9)
        fit = np.polyfit(t, o, 1 if len(t) < 5 else 2)
        near = (t > low - speed * 3) & (t < high + speed * 3)
        off = np.interp(where, t, o) if near.any() else np.polyval(fit, where)
        beyond = (where < t[0]) | (where > t[-1])
        off[beyond] = np.polyval(fit, where[beyond])
        across = float(np.abs(np.mean(off))) * km
        turn = math.degrees(math.atan2(off[-1] - off[0], max(where[-1] - where[0], 1e-9)))
        # The ends of the path are the start and the end of the exposure. A satellite may fade, so its trail can be shorter
        # than the path, but not longer; an end that agrees with one of the path is the time as a witness.
        early = [(t[0] + line['length'] / 2) / speed, (line['length'] / 2 - t[-1]) / speed]   # seconds the trail goes beyond the path
        if max(early) > slack / speed:
            continue
        ends_ = [late for late, inside in zip(early, line['inside']) if inside and abs(late) < slack / speed]
        along = min(ends_, key=abs) if ends_ else None
        if across < ACROSS and abs(turn) < TURN:
            listed.append(dict(name=item['name'], number=item['number'], distance=item['distance'], across=across, turn=turn, along=along, speed=speed * picture.wcs['scale'],
                               score=(across / 2) ** 2 + (turn / .2) ** 2 + (0 if along is None else (along / CLOCK) ** 2)))
    listed.sort(key=lambda item: item['score'])
    for item in listed:   # near the Earth a kilometre is many pixels and strangers agree by chance
        item['certain'] = len(listed) == 1 and item['across'] / item['distance'] * 206265 < 60 and abs(item['turn']) < .2 and item['along'] is not None
    return listed
