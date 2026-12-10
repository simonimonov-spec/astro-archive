# Beta 1.3 UI
"""Plate solver: matching, the WCS it writes and the online answers it reads. Offline, temp folders only."""
import math, tempfile, unittest
from pathlib import Path
from unittest import mock

import numpy as np

from Backend.Tools import solver

CENTRE, HINT, SIZE = (10.9, 41.1), (10.68, 41.27), (1200, 800)
SCALE, ROTATION = 2.5, 37.0


def sky(count=400, seed=5):
    """A fake catalogue around the hint, brightest first."""
    rng = np.random.default_rng(seed)
    radius, angle = 1.2 * np.sqrt(rng.uniform(0, 1, count)), rng.uniform(0, 2 * np.pi, count)
    ra, dec = solver.unproject(radius * np.cos(angle), radius * np.sin(angle), *HINT)
    return [(float(a), float(d)) for a, d in zip(ra, dec)]


def truth(mirrored=False):
    s, r = SCALE / 3600, math.radians(ROTATION)
    # North up and east left on screen (row 0 at the top), turned by ROTATION.
    cd = [[-s * math.cos(r), s * math.sin(r)], [-s * math.sin(r), -s * math.cos(r)]]
    if mirrored:
        cd = [[-cd[0][0], cd[0][1]], [-cd[1][0], cd[1][1]]]
    return dict(ra=CENTRE[0], dec=CENTRE[1], cd=cd, crpix=[SIZE[0] / 2 + .5, SIZE[1] / 2 + .5])


def catalogue(stars):
    return lambda ra, dec, radius: tuple(c for c in stars if solver._distance(ra, dec, *c) < radius)[:300]


def picture_stars(stars, wcs, seed=1):
    """Pixel positions the picture would show: most catalogue stars, a few extra, a little noise."""
    rng = np.random.default_rng(seed)
    x, y, _ = solver.to_pixels(wcs, [s[0] for s in stars], [s[1] for s in stars])
    seen = [(a, b) for a, b in zip(x, y) if 0 < a < SIZE[0] and 0 < b < SIZE[1] and rng.uniform() > .15]
    extra = [(rng.uniform(0, SIZE[0]), rng.uniform(0, SIZE[1])) for _ in range(6)]
    points = seen[:8] + extra[:3] + seen[8:] + extra[3:]
    return np.array(points) + rng.normal(0, .3, (len(points), 2))


class PlateSolverTests(unittest.TestCase):
    def check(self, result, mirrored=False):
        wcs = result['wcs']
        self.assertLess(solver._distance(wcs['centreRa'], wcs['centreDec'], *CENTRE) * 3600, 3)
        self.assertAlmostEqual(wcs['scale'], SCALE, delta=.01)
        self.assertEqual(wcs['flipped'], mirrored)
        if not mirrored:
            self.assertAlmostEqual(wcs['rotation'], ROTATION, delta=.1)
        self.assertGreaterEqual(result['matched'], solver.MINIMUM)

    def test_finds_the_field_with_and_without_the_scale(self):
        stars = sky()
        found = picture_stars(stars, truth())
        self.check(solver.solve_stars(found, SIZE, HINT, SCALE, catalogue(stars)))
        self.check(solver.solve_stars(found, SIZE, HINT, None, catalogue(stars)))

    def test_mirrored_picture_is_reported(self):
        stars = sky()
        result = solver.solve_stars(picture_stars(stars, truth(True)), SIZE, HINT, SCALE, catalogue(stars))
        self.check(result, mirrored=True)

    def test_random_stars_are_not_solved(self):
        stars = sky()
        noise = np.random.default_rng(4).uniform(0, 256, (50, 2))
        for scale in (None, 8.0):
            with self.assertRaises(ValueError):
                solver.solve_stars(noise, (256, 256), HINT, scale, catalogue(stars))

    def test_wrong_place_is_not_solved(self):
        stars = sky()
        found = picture_stars(stars, truth())
        with self.assertRaises(ValueError):
            solver.solve_stars(found, SIZE, (200.0, -20.0), SCALE, catalogue(sky(seed=9)))

    def test_written_header_matches_astropy(self):
        from astropy.io import fits
        from astropy.wcs import WCS
        stars = sky()
        result = solver.solve_stars(picture_stars(stars, truth()), SIZE, HINT, SCALE, catalogue(stars))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'light.fits'
            fits.writeto(path, np.zeros(SIZE[::-1], np.float32))
            solver.write_header(path, result['wcs'])
            header = fits.getheader(path)
            self.assertFalse((Path(folder) / 'light.fits.wcs-tmp').exists())
        x, y = WCS(header).all_world2pix([stars[0][0]], [stars[0][1]], 0)
        mine_x, mine_y, _ = solver.to_pixels(result['wcs'], [stars[0][0]], [stars[0][1]])
        self.assertAlmostEqual(float(x[0]), float(mine_x[0]), delta=.01)
        self.assertAlmostEqual(float(y[0]), float(mine_y[0]), delta=.01)
        with self.assertRaises(ValueError):
            solver.write_header(Path('photo.jpg'), result['wcs'])

    def test_overlay_names_what_is_in_the_field(self):
        wcs = dict(truth(), ra=10.6847, dec=41.2688)  # centred on M31
        wcs.update(width=SIZE[0] * SCALE / 3600, height=SIZE[1] * SCALE / 3600)
        drawn = solver.overlay(wcs, *SIZE)
        self.assertIn('M31', [label['name'] for label in drawn['labels']])
        self.assertTrue(drawn['grid'])
        belt = dict(wcs, ra=84.05, dec=-1.2, cd=[[-.003, 0], [0, -.003]], width=3.6, height=2.4)   # Orion's belt, 3.6° wide
        drawn = solver.overlay(belt, *SIZE)
        self.assertTrue(drawn['lines'])
        self.assertIn('Alnilam', [label['name'] for label in drawn['labels'] if label['kind'] == 'star'])

    def test_online_answers_are_read(self):
        answer = '#=N=NED: 1\n%J 10.68470833 +41.26875000 = 00 42 44.330  +41 16 07.50\n'
        self.assertEqual(solver.sesame('M31 test', get=lambda url: answer), (10.68470833, 41.26875))
        self.assertIsNone(solver.sesame('nothing test', get=lambda url: '#! nothing found\n'))
        rows = solver.gaia(1.0, 2.0, .3, get=lambda url, data: 'ra,dec\n1.5,2.5\n1.6,2.6\n')
        self.assertEqual(rows, ((1.5, 2.5), (1.6, 2.6)))
        with self.assertRaises(ValueError):
            solver.gaia(1.0, 2.0, .4, get=lambda url, data: '<html>error</html>')

    def test_picture_without_a_hint_is_refused(self):
        from astropy.io import fits
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'light.fits'
            image = np.random.default_rng(0).normal(100, 2, (64, 64)).astype(np.float32)
            fits.writeto(path, image)
            catalog = mock.Mock(); catalog.path.return_value = path
            self.assertIn('подсказка', solver.Solver(catalog, mock.Mock()).solve('x')['error'])


if __name__ == '__main__':
    unittest.main()
