import unittest
from pathlib import Path
from unittest import mock

from Backend.Archive import formats, structure


class StructureFieldsTests(unittest.TestCase):
    def test_new_fields_from_fits_headers(self):
        meta = dict(night='2026-12-05', headers=dict(INSTRUME='ASI2600MM', IMAGETYP='Light Frame', GAIN=100,
                                                      **{'CCD-TEMP': -10}, XBINNING=1, YBINNING=1))
        values = structure.fields(meta, 'a.fit', styled=True)
        self.assertEqual(values['camera'], 'ASI2600MM')
        self.assertEqual(values['imagetype'], 'Light')
        self.assertEqual(values['gain'], 'G100 -10C')
        self.assertEqual(values['binning'], '1x1')
        self.assertEqual(values['year'], '2026-12')
        self.assertEqual(values['kind'], formats.GROUPS['fits']['label'])

    def test_camera_falls_back_to_sensor_and_tag(self):
        values = structure.fields(dict(sensor='IMX571', tag=dict(kind='photometry'), kind='dark'), 'a.fit', styled=True)
        self.assertEqual((values['camera'], values['tag'], values['imagetype']), ('IMX571', 'photometry', 'Dark'))
        self.assertIsNone(structure.fields({}, 'a.fit', styled=True)['gain'])

    def test_constellation(self):
        # Full English name, as returned by astropy.
        self.assertEqual(structure.fields(dict(headers=dict(RA=10.68, DEC=41.27)), 'a.fit', styled=True)['constellation'], 'Andromeda')
        self.assertEqual(structure.fields(dict(headers=dict(OBJCTRA='00 42 44', OBJCTDEC='+41 16 09')), 'a.fit', styled=True)['constellation'], 'Andromeda')
        self.assertIsNone(structure.fields({}, 'a.fit', styled=True)['constellation'])
        for bad in (dict(RA='x', DEC=1), dict(RA=10, DEC=123), dict(RA=float('nan'), DEC=1), dict(RA=10)):
            self.assertIsNone(structure.fields(dict(headers=bad), 'a.fit', styled=True)['constellation'])

    def test_manual_values_only(self):
        values = structure.fields(dict(otype='Галактика', plan='P1'), 'a.fit', styled=True)
        self.assertEqual((values['otype'], values['plan']), ('Галактика', 'P1'))
        self.assertIsNone(structure.fields({}, 'a.fit', styled=True)['otype'])

    def test_style_type_and_flat(self):
        level = dict(field='object', formula='{object}')
        got = structure.destination(None, 'x', dict(object='M31'), 'a.jpg',
                                    layout=dict(style='type', levels=[level], fileFormula='{filename}'))
        self.assertEqual(got, Path(formats.GROUPS['jpgpng']['label']) / 'a.jpg')
        got = structure.destination(None, 'x', dict(object='M31'), 'a.jpg',
                                    layout=dict(style='flat', levels=[], fileFormula='{filename}'))
        self.assertEqual(got, Path('a.jpg'))

    def test_old_structure_unchanged(self):
        meta = dict(object='M31', telescope='S50', night='2026-12-05', headers={})
        got = structure.destination(None, 'x', meta, 'a.fit', layout=structure.preset('frames'))
        self.assertEqual(got, Path('S50') / 'M31' / 'Наблюдателна нощ 2026-12-05' / 'a.fit')
        tree = dict(structure.preset('frames'), style='tree')
        self.assertEqual(structure.destination(None, 'x', meta, 'a.fit', layout=tree), got)
        # A legacy preset keeps its old text for a missing value.
        self.assertEqual(structure.destination(None, 'x', dict(telescope='S50'), 'a.fit',
                                               layout=structure.preset('frames')).parts[1], '—')

    def test_missing_value_folder(self):
        layout = dict(style='tree', levels=[dict(field='filter', formula='{filter}')], fileFormula='{filename}')
        self.assertEqual(structure.destination(None, 'x', dict(object='M31'), 'a.jpg', layout=layout),
                         Path('Неизвестно') / 'a.jpg')
        layout = dict(levels=[dict(field='camera', formula='{camera}')], fileFormula='{filename}')
        self.assertEqual(structure.destination(None, 'x', {}, 'a.jpg', layout=layout), Path('—') / 'a.jpg')

    def test_legacy_kind_formula_keeps_meta_kind(self):
        level = dict(field='kind', formula='{kind}')
        meta = dict(kind='frame', headers={})
        legacy = dict(levels=[level], fileFormula='{filename}')  # no preset, no style
        self.assertEqual(structure.destination(None, 'x', meta, 'a.fit', layout=legacy), Path('frame') / 'a.fit')
        preset = dict(structure.preset('frames'), levels=[level])
        self.assertEqual(structure.destination(None, 'x', meta, 'a.fit', layout=preset), Path('frame') / 'a.fit')
        styled = dict(legacy, style='tree')
        self.assertEqual(structure.destination(None, 'x', meta, 'a.fit', layout=styled),
                         Path(formats.GROUPS['fits']['label']) / 'a.fit')

    def test_no_preset_no_style_is_legacy(self):
        layout = dict(levels=[dict(field='object', formula='{object}')], fileFormula='{filename}')
        self.assertEqual(structure.destination(None, 'x', {}, 'a.fit', layout=layout), Path('—') / 'a.fit')

    def test_partial_missing_value(self):
        level = dict(field='night', formula='Нощ {night}')
        styled = dict(style='tree', levels=[level], fileFormula='{filename}')
        self.assertEqual(structure.destination(None, 'x', {}, 'a.fit', layout=styled), Path('Нощ Неизвестно') / 'a.fit')
        legacy = dict(levels=[level], fileFormula='{filename}')
        self.assertEqual(structure.destination(None, 'x', {}, 'a.fit', layout=legacy), Path('Нощ —') / 'a.fit')
        camera = dict(style='tree', levels=[dict(field='camera', formula='Камера {camera}')], fileFormula='{filename}')
        self.assertEqual(structure.destination(None, 'x', {}, 'a.fit', layout=camera), Path('Камера Неизвестно') / 'a.fit')

    def test_styled_tag_level_uses_derived_string_not_dict(self):
        meta = dict(object='M31', tag=dict(kind='photometry', type='variable', label=None))
        layout = dict(style='tree', levels=[dict(field='tag', formula='{tag}')], fileFormula='{filename}')
        got = structure.destination(None, 'x', meta, 'a.fit', layout=layout)
        self.assertEqual(got, Path('photometry') / 'a.fit')
        meta['tag'] = dict(kind='', type='variable', label=None)
        self.assertEqual(structure.destination(None, 'x', meta, 'a.fit', layout=layout), Path('Неизвестно') / 'a.fit')

    def test_legacy_layout_adds_no_derived_values(self):
        meta = dict(object='M31', night='2026-12-05', sensor='IMX', headers=dict(INSTRUME='ASI', GAIN=100))
        for formula in ('{camera}', '{year}', '{gain}', '{tag}', '{constellation}'):
            layout = dict(levels=[dict(field='x', formula=formula)], fileFormula='{filename}')
            self.assertEqual(structure.destination(None, 'x', meta, 'a.fit', layout=layout), Path('—') / 'a.fit', formula)
        layout = dict(levels=[dict(field='camera', formula='{camera}'), dict(field='year', formula='{year}')], fileFormula='{filename}')
        self.assertEqual(structure.destination(None, 'x', {}, 'a.fit', layout=layout), Path('—') / '—' / 'a.fit')
        self.assertNotIn('camera', structure.fields(meta, 'a.fit'))

    def test_year_month_folder_uses_dash(self):
        layout = dict(style='tree', levels=[dict(field='year', formula='{year}')], fileFormula='{filename}')
        self.assertEqual(structure.destination(None, 'x', dict(night='2026-10-25'), 'a.fit', layout=layout), Path('2026-10') / 'a.fit')

    def test_constellation_computed_only_when_referenced(self):
        meta = dict(headers=dict(RA=10.68, DEC=41.27))
        with mock.patch.object(structure, 'constellation', return_value='X') as call:
            layout = dict(style='tree', levels=[dict(field='object', formula='{object}')], fileFormula='{filename}')
            structure.destination(None, 'x', meta, 'a.fit', layout=layout)
            call.assert_not_called()
            layout = dict(style='tree', levels=[dict(field='constellation', formula='{constellation}')], fileFormula='{filename}')
            self.assertEqual(structure.destination(None, 'x', meta, 'a.fit', layout=layout), Path('X') / 'a.fit')
            call.assert_called()

    def test_type_style_unknown_extension(self):
        layout = dict(style='type', levels=[], fileFormula='{filename}')
        self.assertEqual(structure.destination(None, 'x', {}, 'a.xyz', layout=layout), Path('Неизвестно') / 'a.xyz')

    def test_validate_style(self):
        with self.assertRaises(ValueError):
            structure.validate(dict(style='weird', levels=[dict(field='object', formula='{object}')]))
        with self.assertRaises(ValueError):
            structure.validate(dict(style='tree', levels=[]))
        ok = structure.validate(dict(style='flat', levels=[]))
        self.assertEqual((ok['style'], ok['levels']), ('flat', []))
        self.assertNotIn('style', structure.validate(None))


if __name__ == '__main__':
    unittest.main()
