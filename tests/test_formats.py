import unittest

from Backend.Archive import assets, formats


class FormatsTests(unittest.TestCase):
    def test_group_ids_and_order(self):
        self.assertEqual(list(formats.GROUPS), ['fits', 'xisf', 'raw', 'ser', 'video', 'tiff', 'psd', 'jpgpng',
                                                'spectra', 'photometry', 'projects', 'logs', 'wcs', 'documents'])

    def test_group_of(self):
        self.assertEqual(formats.group_of('a.FITS'), 'fits')
        self.assertEqual(formats.group_of('b.cr3'), 'raw')
        self.assertIsNone(formats.group_of('c.xyz'))

    def test_accepts(self):
        self.assertTrue(formats.accepts(dict(accepts=None), 'a.jpg'))
        self.assertFalse(formats.accepts(dict(accepts=['fits']), 'a.jpg'))
        self.assertTrue(formats.accepts(dict(accepts=['fits']), 'a.fit'))
        self.assertTrue(formats.accepts({}, 'a.pdf'))

    def test_field_matrix(self):
        groups = formats.GROUPS
        self.assertTrue({'object', 'night', 'telescope', 'camera', 'filter', 'imagetype', 'exposure', 'gain',
                         'binning', 'year', 'constellation'} <= groups['fits']['fields'])
        self.assertNotIn('filter', groups['jpgpng']['fields'])
        self.assertTrue({'night', 'year'} <= groups['jpgpng']['fields'])
        self.assertTrue({'night', 'camera'} <= groups['ser']['fields'])
        self.assertEqual(groups['documents']['fields'], frozenset({'kind', 'year'}))

    def test_unsupported_rejects_non_list(self):
        for bad in ('fits', 5, dict(a=1)):
            with self.assertRaises(ValueError):
                formats.unsupported(bad, ['object'])

    def test_unsupported(self):
        self.assertEqual(formats.unsupported(['fits', 'jpgpng'], ['object', 'filter']), {'filter': ['jpgpng']})
        self.assertEqual(formats.unsupported(['fits'], ['filter']), {})
        self.assertIn('documents', formats.unsupported(None, ['night'])['night'])

    def test_assets_new_categories(self):
        self.assertEqual(assets.category('x.psd'), 'processed')
        self.assertEqual(assets.category('x.wcs'), 'solve')
        self.assertEqual(assets.category('x.xpsm'), 'log')

    def test_desktop_ini_ignored(self):
        self.assertEqual(assets.category('M31.ini'), 'solve')
        self.assertEqual(formats.group_of('M31.ini'), 'wcs')
        self.assertIsNone(assets.category('Desktop.INI'))
        self.assertIsNone(formats.group_of('Desktop.INI'))
        self.assertFalse(assets.is_asset('Desktop.INI'))


if __name__ == '__main__':
    unittest.main()
