"""What is at a place of a solved picture: measured on the picture first, then looked up in the catalogues.

- The field: the plain TAN projection of the solver leaves up to a few arcseconds at the edges; a polynomial of the
  pixel offsets (the idea of SIP, Shupe et al. 2005) takes them away. Its order is the one that foretells best the
  stars it was not fitted on, so a picture with few stars keeps a simple one.
- The place: a filter as wide as the stars of the picture and a threshold of 5 sigma of the sky around (Stetson 1987,
  also his sharpness, which tells a hot pixel); the shape comes from the program's own Gaussian fit; the light from an
  aperture of one FWHM with the error of the CCD equation (Howell 1989), turned into Gaia G with the picture's own stars.
- The name: a star of Gaia DR3, moved to the date of the picture, that agrees both in place and in light."""
from __future__ import annotations
import copy, datetime as dt, math
import numpy as np
from Backend.Tools import catalogues, solver

SIGMA = 2.3548200450309493   # FWHM of a Gaussian in sigmas
LEAST = 5                    # sigmas over the sky: less is nothing
LIGHT_YEARS = 3.261563777
FULL = .8                    # of the largest reading: above it the light is no longer in proportion (measured on four cameras)


def mad(values):
    centre = np.median(values)
    return float(centre), 1.4826 * float(np.median(np.abs(values - centre)))


# The shape of the field --------------------------------------------------------------
class Shape:
    """Pixels of the picture <-> pixels of the plain TAN solution."""
    def __init__(self, size, order=0, matrix=None, sigma=0.):
        self.size, self.order, self.matrix, self.sigma = size, order, matrix, sigma

    def terms(self, points, order=None):
        u, v = ((np.asarray(points, float) - np.array(self.size) / 2) / (max(self.size) / 2)).T
        return np.stack([u ** i * v ** (n - i) for n in range((order or self.order) + 1) for i in range(n + 1)], axis=-1)

    def plain(self, points):
        points = np.asarray(points, float).reshape(-1, 2)
        return points if self.matrix is None else points + self.terms(points) @ self.matrix

    def seen(self, points):
        """The way back; the corrections are small, so a few rounds settle it."""
        plain = found = np.asarray(points, float).reshape(-1, 2)
        for _ in range(0 if self.matrix is None else 5):
            inside = np.clip(found, -.05 * max(self.size), np.array(self.size) + .05 * max(self.size))   # a polynomial runs wild outside
            found = plain - self.terms(inside) @ self.matrix
        return found


def field_shape(seen, plain, size, reach):
    """The Shape that brings the stars seen onto the catalogue's; ``reach`` in pixels is how far a pair may be."""
    from scipy.spatial import cKDTree
    tree, best = cKDTree(plain), Shape(size)
    far, near = tree.query(seen)
    kept = far < reach
    for order in (1, 2, 3):
        least = 4 * (order + 1) * (order + 2) // 2   # four stars for every number that is fitted
        for _ in range(4):
            if kept.sum() < least:
                return best
            trial = Shape(size, order)
            terms, wanted = trial.terms(seen), plain[near] - seen
            trial.matrix = np.linalg.lstsq(terms[kept], wanted[kept], rcond=None)[0]
            far, near = tree.query(trial.plain(seen))
            typical = max(float(np.median(far[kept])), .02)
            kept = far < min(reach, 5 * typical)
        if kept.sum() < least:
            return best
        rows, errors = np.flatnonzero(kept), []
        for part in range(5):   # foretell each fifth from the other four
            test, rest = rows[part::5], np.delete(rows, slice(part, None, 5))
            guess = np.linalg.lstsq(terms[rest], (plain[near] - seen)[rest], rcond=None)[0]
            errors.append(np.hypot(*((plain[near] - seen)[test] - terms[test] @ guess).T))
        errors = np.concatenate(errors)      # in a plane half of the distances are under 1.18 sigma and nine tenths under 2.15:
        trial.sigma = float(max(np.median(errors) / 1.1774, np.quantile(errors, .9) / 2.146))   # the drawn-out stars count too
        # Every order is tried: a lens bends the field evenly around its middle, so the second one alone does not help
        if not best.order or trial.sigma < .95 * best.sigma or kept.sum() > 1.1 * pairs:
            best, pairs = trial, kept.sum()
    return best


# The picture -------------------------------------------------------------------------
def moment(header, exposure):
    """The middle of the exposure as a Julian day (UTC), or None."""
    for key, late in (('DATE-AVG', 0), ('DATE-OBS', exposure / 2)):
        try:
            time = dt.datetime.fromisoformat(str(header.get(key) or '').strip().replace('Z', ''))
        except ValueError:
            continue
        if 'T' in str(header.get(key)):   # a date alone says nothing about the hour
            return (time.replace(tzinfo=None) - dt.datetime(2000, 1, 1, 12)).total_seconds() / 86400 + 2451545 + late / 86400
    return None


class Picture:
    """The pixels and the stars of a solved picture. ``learn`` gives it the Gaia stars of its field."""
    def __init__(self, path, wcs):
        from Backend.Analysis.psf import analysis_plane, background_statistics, detect_stars, saturation_level
        from Backend.Fits.images import finite, pixels
        data, header, shape = pixels(path)
        self.wcs, self.size, self.header = wcs, (shape[1], shape[0]), header
        self.plane, name, measured = analysis_plane(data, header)
        self.background, self.noise = background_statistics(measured)
        self.saturation = saturation_level(header, measured, float(np.nanmax(measured)))
        self.top = self.saturation or float(np.nanmax(measured))   # a stacked picture does not tell where its sensor was full
        # Half of the pixels of the green plane are means of their neighbours: a sum over it holds half as many readings
        self.uneven = math.sqrt(2) if name == 'CFA Green' else 1.
        self.stars, _ = detect_stars(self.plane, self.background, self.noise, dict(maxStars=2000), saturation=self.saturation)
        clean = [s for s in self.stars if not s['saturated']] or self.stars
        if not clean:
            raise ValueError('В снимката няма измерими звезди.')
        self.fwhm = float(np.median([math.sqrt(s['fwhm'] * s['fwhmY']) for s in clean]))
        self.exposure = finite(header.get('EXPTIME', header.get('EXPOSURE')), 0.) or 0.
        self.frames = max(1, int(finite(header.get('STACKCNT', header.get('NCOMBINE')), 1) or 1))
        self.span = finite(header.get('LIVETIME'), 0.) or self.exposure * self.frames   # seconds from the first to the last light, at least
        self.when = moment(header, self.span)
        self.gain = finite(header.get('EGAIN'), 0.) or 0.   # electrons in a unit of the picture
        self.shape, self.gaia, self.places, self.zero, self.faint = Shape(self.size), None, None, None, None

    @property
    def year(self):
        return 2000 + (self.when - 2451545) / 365.25 if self.when else 2016.

    def to_sky(self, x, y):
        (px, py), = self.shape.plain([[x, y]])
        xi, eta = np.array(self.wcs['cd']) @ (np.array([px, py]) - self.wcs['crpix'] + 1)
        return tuple(float(v) for v in solver.unproject(xi, eta, self.wcs['ra'], self.wcs['dec']))

    def to_picture(self, ra, dec):
        x, y, ahead = solver.to_pixels(self.wcs, ra, dec)
        found = self.shape.seen(np.c_[x, y])
        found[~ahead] = np.nan
        return found

    # Light ---------------------------------------------------------------------------
    def window(self, x, y, reach):
        """The pixels around a place and how far each is from it."""
        width, height = self.size
        left, top = max(0, int(x - reach)), max(0, int(y - reach))
        part = self.plane[top:min(height, int(y + reach) + 2), left:min(width, int(x + reach) + 2)].astype(float)
        yy, xx = np.mgrid[top:top + part.shape[0], left:left + part.shape[1]]
        return part, np.hypot(xx - x, yy - y), left, top

    def light(self, x, y):
        """(light in one FWHM around a place, its error), over the sky between 3 and 5 FWHM."""
        part, far, _, _ = self.window(x, y, 5 * self.fwhm)
        ring = part[(far > 3 * self.fwhm) & (far <= 5 * self.fwhm) & np.isfinite(part)]
        weight = np.clip(self.fwhm + .5 - far, 0, 1)   # pixels on the edge of the circle count in part
        if len(ring) < 20 or not np.isfinite(part[weight > 0]).all() or weight.sum() < .97 * math.pi * self.fwhm ** 2:
            return math.nan, math.nan
        total = float((weight * (part - np.median(ring))).sum())
        count = weight.sum()
        variance = count * (1 + count / len(ring)) * (self.noise * self.uneven) ** 2
        return total, math.sqrt(variance + (max(total, 0) / self.gain if self.gain else 0))

    # The field -----------------------------------------------------------------------
    def learn(self, rows):
        """Gaia stars of the field (catalogues.gaia): the shape of the field and what a unit of light is in magnitudes."""
        learned = copy.copy(self)             # a place may be pressed meanwhile: it sees all of it or nothing
        learned._learn(rows)
        vars(self).update(vars(learned))
        return self

    def _learn(self, rows):
        from scipy.spatial import cKDTree
        self.gaia, seen = rows, np.array([(s['x'], s['y']) for s in self.stars])
        x, y, ahead = solver.to_pixels(self.wcs, *catalogues.moved(rows, self.year))
        plain = np.where(ahead[:, None], np.c_[x, y], -1e6)
        self.shape = field_shape(seen, plain, self.size, 3 * self.fwhm)
        self.places = self.shape.seen(plain)
        self.tree = cKDTree(self.places)
        far, near = self.tree.query(seen)
        pairs, same = [], far < max(.5 * self.fwhm, 3 * self.shape.sigma)
        self.faint = float(np.quantile(rows['g'][near[same]], .98)) if same.any() else None   # how faint a star the picture shows
        for star, d, j in zip(self.stars, far, near):
            if d < max(.5 * self.fwhm, 3 * self.shape.sigma) and not star['saturated'] and len(pairs) < 400:
                light, error = self.light(star['x'], star['y'])
                if light > 5 * error:
                    pairs.append((self.expected(j) + 2.5 * math.log10(light), rows['colour'][j]))
        pairs = np.array([p for p in pairs if np.isfinite(p).all()]).reshape(-1, 2)
        self.zero = None
        if len(pairs) >= 8:
            kept = np.ones(len(pairs), bool)
            for _ in range(5):
                slope, start = np.polyfit(pairs[kept, 1], pairs[kept, 0], 1) if kept.sum() >= 20 else (0., float(np.median(pairs[kept, 0])))
                rest = pairs[:, 0] - start - slope * pairs[:, 1]
                centre, spread = mad(rest[kept])
                kept = np.abs(rest - centre) < max(3 * spread, .05)
            plainly = mad(pairs[:, 0])
            if spread < .5:   # a stretched or processed picture keeps no measure of light
                self.zero = dict(start=start, slope=slope, spread=max(spread, .02), middle=plainly[0], wide=max(plainly[1], .02), stars=int(kept.sum()))

    def expected(self, j):
        """G of a catalogue star together with those that fall into the same aperture."""
        inside = self.tree.query_ball_point(self.places[j], self.fwhm) if np.isfinite(self.places[j]).all() else [j]
        return -2.5 * math.log10(sum(10 ** (-.4 * self.gaia['g'][k]) for k in inside if np.isfinite(self.gaia['g'][k])) or 1e-12)

    # A place -------------------------------------------------------------------------
    def look(self, x, y, reach):
        """The light nearest to a pressed place, at most ``reach`` pixels from it, measured; None when there is only sky."""
        from scipy.ndimage import gaussian_filter, maximum_filter
        width = self.fwhm / SIGMA
        ring = 6 * self.fwhm
        part, far, left, top = self.window(x, y, reach + ring + 4 * width)
        good = np.isfinite(part)
        if good.sum() < 50 or not (0 <= x < self.size[0] and 0 <= y < self.size[1]):
            return None
        smooth = gaussian_filter(np.where(good, part, np.median(part[good])), width)
        best = None
        yy, xx = np.ogrid[:part.shape[0], :part.shape[1]]
        for iy, ix in np.argwhere((smooth == maximum_filter(smooth, 3)) & (far <= reach + .5) & good):
            away = np.hypot(xx - ix, yy - iy)
            around = smooth[(away > 3 * self.fwhm) & (away <= ring) & good]
            if len(around) < 20:
                continue
            sky, spread = mad(around)
            strength = (smooth[iy, ix] - sky) / max(spread, 1e-9)
            order = (far[iy, ix] <= max(reach / 2, 1.5), strength)   # what is under the pointer before what is beside it
            if strength > LEAST and (best is None or order > best[0]):
                best = order, strength, iy, ix, sky
        if best is None:
            return None
        _, strength, iy, ix, sky = best
        raw = part[iy, ix] - sky
        # A star as wide as the filter keeps half of its height in it; a single hot pixel keeps far less, and its fit is
        # about 1.4 pixels wide in every picture
        excess = raw - 2 * (smooth[iy, ix] - sky)
        found = dict(x=float(left + ix), y=float(top + iy), strength=float(strength), saturated=False, round=None)
        if 0 < iy < part.shape[0] - 1 and 0 < ix < part.shape[1] - 1:   # the top of the parabola through the peak
            for axis, low, high in (('y', smooth[iy - 1, ix], smooth[iy + 1, ix]), ('x', smooth[iy, ix - 1], smooth[iy, ix + 1])):
                bend = low - 2 * smooth[iy, ix] + high
                found[axis] += float(np.clip(.5 * (low - high) / bend, -.5, .5)) if bend < 0 else 0.
        star = self.fit(found['x'], found['y'])
        defect = found['defect'] = bool(raw > 3.2 * (smooth[iy, ix] - sky) and excess > 4 * self.noise
                                        and (star is None or math.sqrt(star['fwhm'] * star['fwhmY']) < max(.6 * self.fwhm, 1.6)))
        if star and not defect:
            found.update(x=star['x'], y=star['y'], saturated=star['saturated'], round=star['roundness'], fwhm=star['fwhm'], fwhmY=star['fwhmY'],
                         sigma=math.sqrt(star['fwhm'] * star['fwhmY']) / SIGMA, hfr=star['hfr'], angle=star['angle'], peak=star['amplitude'], sky=star['background'])
        light, error = self.light(found['x'], found['y'])
        core = part[(np.hypot(xx - ix, yy - iy) <= self.fwhm) & good]
        found['full'] = bool(found['saturated'] or core.max() > FULL * self.top)   # then the light is only a lower limit
        if light > 0:
            found.update(light=light, snr=light / error)
            if self.zero and not defect:
                found['least'] = self.zero['middle'] - 2.5 * math.log10(light)   # it is at least as bright as this
            if self.zero and not defect and not found['full']:   # without its colour the star may be off by the whole spread
                found.update(g=self.zero['middle'] - 2.5 * math.log10(light), gError=math.hypot(self.zero['wide'], 1.0857 * error / light))
        found['ra'], found['dec'] = self.to_sky(found['x'], found['y'])
        return found

    def fit(self, x, y):
        """The program's Gaussian fit of the star at a place, the same one „Качество на кадрите“ shows."""
        from Backend.Analysis.psf import detect_stars
        same = min(self.stars, key=lambda s: math.hypot(s['x'] - x, s['y'] - y))
        if math.hypot(same['x'] - x, same['y'] - y) < .5 * self.fwhm:
            return same
        half = int(max(48, 10 * self.fwhm))
        left, top = max(0, int(x) - half), max(0, int(y) - half)
        part = np.ascontiguousarray(self.plane[top:top + 2 * half, left:left + 2 * half])
        try:
            found, _ = detect_stars(part, float(np.nanmedian(part)), self.noise, dict(maxStars=200, sigma=.3, roundness=0.), saturation=self.saturation)
        except ValueError:
            return None
        for star in found:
            star.update(x=star['x'] + left, y=star['y'] + top)
        star = min(found, key=lambda s: math.hypot(s['x'] - x, s['y'] - y), default=None)
        return star if star and math.hypot(star['x'] - x, star['y'] - y) < .7 * self.fwhm else None

    # The name ------------------------------------------------------------------------
    def candidates(self, found, rows=None):
        """Gaia stars that may be what was measured, the likeliest first: [(chi square, row, pixels away, magnitudes away)].
        ``rows``: a deeper question about this place alone, in place of the stars of the field."""
        stars = self.gaia if rows is None else rows
        if stars is None or not len(stars):
            return []
        places = self.places if rows is None else self.to_picture(*catalogues.moved(rows, self.year))
        # How well a centre is known: the field, and the noise of the star itself (King 1983)
        sigma = math.hypot(max(self.shape.sigma, .05), .6 * self.fwhm / found['strength'], .15 * self.fwhm if found['full'] or found['round'] is None else 0)
        away = np.hypot(*(places - (found['x'], found['y'])).T)
        listed = []
        for j in np.flatnonzero(away < max(4 * sigma, .5 * self.fwhm)):
            total = -2.5 * math.log10(sum(10 ** (-.4 * g) for g in stars['g'][np.hypot(*(places - places[j]).T) < self.fwhm] if g == g) or 1e-12)
            colour, light = stars['colour'][j], None
            if self.zero and 'light' in found:
                known = colour == colour
                g = (self.zero['start'] + self.zero['slope'] * colour if known else self.zero['middle']) - 2.5 * math.log10(found['light'])
                spread = math.hypot(self.zero['spread'] if known else self.zero['wide'], 1.0857 / max(found['snr'], .1), .1)
                light = (g - total) / spread
                if found['full']:
                    light = min(light, 0.)
            share = max(10 ** (-.4 * (stars['g'][j] - total)), 1e-9) if stars['g'][j] == stars['g'][j] else 1e-9   # of the light seen here
            score = (away[j] / sigma) ** 2 + (min(light ** 2, 25) if light is not None else 0) - 2 * math.log(share)
            listed.append((score, stars[j], float(away[j] / sigma), light))
        return sorted(listed, key=lambda item: item[0])

    def star(self, found, rows=None):
        """dict(star, certain, blended, reason) for the best candidate, or None. Certain: one star alone, right in place and light."""
        listed = self.candidates(found, rows)
        if not listed:
            return None
        _, star, away, light = listed[0]
        inside = [other for _, other, _, _ in listed[1:] if other['g'] < star['g'] + 2.5]   # gives a tenth of the light or more
        reason = 'слети звезди' if inside else 'мястото се разминава' if away > 3 else \
            'яркостта се разминава' if light is not None and abs(light) > 4 else 'яркостта не може да се сравни' if light is None else ''
        return dict(star=star, certain=not reason, blended=inside, reason=reason)
