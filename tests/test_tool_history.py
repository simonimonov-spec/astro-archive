# Beta 1.3 UI
"""Tools: history entries and the project files handed to a tool. Temp folders only."""
import unittest
from pathlib import Path
from unittest import mock

from Backend.Tools import history as history_module
from Backend.Tools.history import History
from Backend.Tools.programs import Programs
from tests import test_plans


class ToolHistoryTests(test_plans.PlanTests):
    def setUp(self):
        super().setUp()
        self.history = History(self.store)

    def test_automatic_entries_are_trimmed_and_saved_ones_stay(self):
        with mock.patch.object(history_module, 'KEEP', 2):
            saved = self.history.save('quality', ['a'], dict(reportId='r1'), 'M31 Ha', saved=True)
            for index in range(3):
                self.history.save('viewer', [str(index)], {})
        entries = self.history.list()['entries']
        self.assertEqual([e['saved'] for e in entries], [True, False, False])
        self.assertEqual(self.history.get(saved['id'])['state'], dict(reportId='r1'))
        with self.assertRaises(ValueError):
            self.history.save('quality', [], {}, '', saved=True)  # a saved entry needs a name
        self.history.delete(saved['id'])
        with self.assertRaises(ValueError):
            self.history.get(saved['id'])

    def test_query_by_ids_returns_only_those_files(self):
        rows = self.catalog.query(dict(archive='frames'), slim=True)
        chosen = [rows[0]['id'], rows[2]['id']]
        found = self.catalog.query(dict(ids=chosen), slim=True)
        self.assertEqual(sorted(r['id'] for r in found), sorted(chosen))

    def test_run_program_passes_the_archive_files(self):
        exe = self.root / 'Viewer.exe'; exe.write_bytes(b'MZ')
        programs = Programs(self.settings, self.catalog, lambda: str(exe))
        ident = programs.add()['programs'][0]['id']
        rows = self.catalog.query(dict(archive='frames'), slim=True)[:2]
        with mock.patch('subprocess.Popen') as popen:
            self.assertEqual(programs.run(ident, [r['id'] for r in rows])['files'], 2)
        self.assertEqual(popen.call_args.args[0][1:], [str(self.catalog.path(r['id'])) for r in rows])
        programs.update(ident, stacks_only=True)
        with self.assertRaises(ValueError):
            programs.run(ident, [rows[0]['id']])  # only stacks, and a frame was chosen
        self.assertEqual(programs.remove(ident)['programs'], [])

    def test_compare_measures_stars_of_a_file(self):
        from Backend.Tools import compare
        import numpy as np
        from astropy.io import fits
        row = self.catalog.query(dict(archive='frames'), slim=True)[0]
        y, x = np.mgrid[:128, :128]
        image = np.random.default_rng(2).normal(100, 3, (128, 128))
        for cy, cx in ((30, 40), (70, 90), (100, 20), (50, 60)):
            image += 3000 * np.exp(-((x - cx) ** 2 + (y - cy) ** 2) / (2 * 1.5 ** 2))
        fits.writeto(self.catalog.path(row['id']), image.astype(np.float32), overwrite=True)
        result = compare.measure(self.catalog, row['id'])
        self.assertEqual(result['stars'], 4)
        self.assertAlmostEqual(result['fwhm'], 2.355 * 1.5, delta=.5)
        self.assertIsNone(result['fwhmArcsec'])  # no scale in the header

    def test_same_stretch_reuses_the_reference_levels(self):
        import numpy as np
        from Backend.Imaging.display import mtf, stretch
        rng = np.random.default_rng(1)
        first, second = rng.normal(100, 5, (64, 64)), rng.normal(400, 20, (64, 64))
        _, levels = stretch(first, dict(mode=0))
        shown, used = stretch(second, dict(mode=0, fixed=levels))
        self.assertEqual(used, levels)
        expected = mtf((second - levels[0]['black']) / (levels[0]['white'] - levels[0]['black']), levels[0]['midtones'])
        self.assertTrue(np.allclose(shown, np.clip(expected, 0, 1)))
        for bad in ([dict(black=1, white=0, midtones=.5)], 'x'):
            with self.assertRaises(ValueError):
                stretch(second, dict(mode=0, fixed=bad))

    def _star_frames(self):
        """Three frames of one star field, shifted, written over the test files; times out of order."""
        import numpy as np
        from astropy.io import fits
        rows = self.catalog.query(dict(archive='frames'), slim=True)[:3]
        y, x = np.mgrid[:96, :96]
        stars = np.random.default_rng(3).uniform(15, 80, (12, 2))
        for row, (dy, dx), hour in zip(rows, ((0, 0), (3, -2), (-4, 5)), ('23', '21', '22')):
            image = np.random.default_rng(int(hour)).normal(100, 2, (96, 96))
            for sy, sx in stars:
                image += 2000 * np.exp(-((x - sx - dx) ** 2 + (y - sy - dy) ** 2) / 4)
            header = fits.Header(); header['DATE-OBS'] = f'2026-10-01T{hour}:00:00'; header['OBJECT'] = 'M31'
            fits.writeto(self.catalog.path(row['id']), image.astype(np.float32), header, overwrite=True)
        return rows

    def test_gif_frames_go_in_time_order_and_line_up(self):
        import numpy as np
        from Backend.Tools import gif
        rows = self._star_frames()
        items = [(r['id'], self.catalog.path(r['id'])) for r in rows]
        frames = gif.render(items, 96, align=True)
        self.assertEqual([key for key, _, _ in frames], [rows[1]['id'], rows[2]['id'], rows[0]['id']])
        from Backend.Tools.gif import Gif
        shown = Gif(self.catalog, self.plans).preview([r['id'] for r in rows], True, True, None, None)['frames']
        self.assertEqual([f['name'] for f in shown], [self.catalog.path(r['id']).name for r in (rows[1], rows[2], rows[0])])
        def error(result):
            first, *others = [np.asarray(image, float)[10:-10, 10:-10] for _, image, _ in result]
            return max(np.abs(other - first).mean() for other in others)
        self.assertLess(error(frames), error(gif.render(items, 96, align=False)) / 2)

    def test_gif_is_saved_next_to_the_frames_and_in_the_project(self):
        from PIL import Image
        from Backend.Tools.gif import Gif
        rows = self._star_frames()
        maker = Gif(self.catalog, self.plans)
        ids = [r['id'] for r in rows]
        result = maker.save(ids, edge=96, fps=4, pingpong=True, crop=dict(x=.25, y=.25, w=.5, h=.5))
        with Image.open(result['path']) as made:
            self.assertEqual((made.n_frames, made.size), (4, (48, 48)))  # 3 frames and one back
        self.assertEqual(Path(result['path']).parent, self.catalog.path(rows[0]['id']).parent)
        plan = self.plans.save(dict(name='Юпитер', targets=['M31']))['id']
        self.assertTrue(maker.save(ids, edge=96, target='project', plan=plan)['project'])
        group = next(g for g in self.plans.groups(plan) if g['name'] == 'Резултати')
        self.assertEqual(group['count'], 1)
        with self.assertRaises(ValueError):
            maker.save(ids, crop=dict(x=.9, y=0, w=.5, h=1))

    # The plan tests are inherited; skip running them twice.
    test_validation = test_plan_gathers_target_data_and_goals = test_groups_and_manual_items = None
    test_import_into_plan_sets_object = test_export_copies_and_lists_files = test_delete_needs_confirmation_and_keeps_files = None


if __name__ == '__main__':
    unittest.main()
