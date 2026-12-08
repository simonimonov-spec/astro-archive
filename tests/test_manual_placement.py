"""Manual placement values ("Къде да отиде?") and the example tree. Temp folders only."""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from Backend.Archive import archives, structure, templates
from Backend.Archive.tags import preview_groups
from Backend.Foundation.branding import companion
from Backend.Foundation.runtime import Events, Settings, Store
from tests.test_custom_archives import isolate


def write_jpg(path, shade=10):
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new('RGB', (4, 3), (shade, 20, 30)).save(path, 'JPEG')
    return path


def level(field, icon='folder'):
    return dict(field=field, formula='{' + field + '}', icon=icon, columns=[])


TREE = dict(style='tree', levels=[level('telescope'), level('object'), level('filter')], fileFormula='{filename}', fileColumns=[])


class ManualPlacementTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        isolate(self, self.tmp)
        self.store = Store(self.tmp / 'state')
        self.settings = Settings(self.store)
        self.archive = self.tmp / 'archive'
        self.archive.mkdir()
        self.settings.value['archives'] = [
            archives.normalize(dict(id='f1', name='F', type='frames', storage='folder', path=str(self.archive), structure=json.loads(json.dumps(TREE)))),
            archives.normalize(dict(id='r1', name='R', type='frames', storage='reference', path='', structure=json.loads(json.dumps(TREE)))),
        ]
        from Backend.Archive.catalog import Catalog
        self.catalog = Catalog(self.store, self.settings, Events())
        self.source = self.tmp / 'src'

    def run_import(self, paths, archive='f1', placements=None):
        return self.catalog.import_files([str(p) for p in paths], threading.Event(), lambda *a: None,
                                         forced_archive=archive, placements=placements)

    def rows(self, archive):
        return [r for r in self.catalog.query(dict(archive=archive))]

    def test_example_tree_for_template(self):
        frames = templates.TEMPLATES['frames']
        result = structure.example(frames['structure'], frames['accepts'])
        self.assertTrue(3 <= len([p for p in result['paths'] if p.endswith('.fit')]) <= 5)
        self.assertTrue(any('M42' in p and '2026-01-12' in p and 'Ha' in p for p in result['paths']), result['paths'])
        self.assertEqual(result['unsupported']['filter'], ['logs', 'raw', 'wcs'])
        self.assertEqual(structure.example(frames['structure'], ['fits'])['unsupported'], {})
        only_jpg = structure.example(frames['structure'], ['jpgpng'])
        self.assertIn('filter', only_jpg['unsupported'])
        self.assertEqual(only_jpg['unsupported']['filter'], ['jpgpng'])
        self.assertTrue(all(p.endswith('.jpg') for p in only_jpg['paths']))
        self.assertTrue(3 <= len(only_jpg['paths']) <= 5)
        # A styled tree level without a value shows "Неизвестно".
        jpg_tree = structure.example(TREE, ['jpgpng'])
        self.assertTrue(all(p.split('/')[2] == 'Неизвестно' for p in jpg_tree['paths']), jpg_tree['paths'])
        flat = structure.example(templates.TEMPLATES['mixed']['structure'], ['fits', 'jpgpng'])
        self.assertIn('FITS/M42_Ha_300s_001.fit', flat['paths'])
        with self.assertRaises(ValueError):
            structure.example(TREE, 'fits')

    def test_example_route(self):
        from Bridge.Core.service import Service
        service = Service(self.store, plugin_folder=self.tmp / 'Plugins')
        self.addCleanup(service.jobs.pool.shutdown, cancel_futures=True)
        result = service.call('archive.structure.example', dict(structure=TREE, accepts=['jpgpng']))
        self.assertEqual(result['unsupported']['filter'], [dict(id='jpgpng', label='JPG, PNG и други снимки')])
        self.assertTrue(result['paths'])

    def test_preview_reports_missing_fields(self):
        jpg = write_jpg(self.source / 'a.jpg')
        groups = preview_groups([str(jpg)], self.settings.value['archives'][0]['structure'])
        self.assertEqual(groups[0]['files'][0]['missing'], ['telescope', 'object', 'filter'])
        legacy = structure.preset('frames')
        self.assertNotIn('style', legacy)
        legacy['levels'].append(level('filter'))
        self.assertEqual(preview_groups([str(jpg)], legacy)[0]['files'][0]['missing'], [])
        self.assertEqual(preview_groups([str(jpg)])[0]['files'][0]['missing'], [])

    def test_preview_reports_placeholder_object_as_missing(self):
        jpg = write_jpg(self.source / 'a.jpg')
        layout = dict(style='tree', levels=[level('object')], fileFormula='{filename}', fileColumns=[])
        self.assertEqual(preview_groups([str(jpg)], layout)[0]['files'][0]['missing'], ['object'])
        both = dict(layout, levels=[level('telescope'), level('object'), level('filter')])
        self.assertEqual(preview_groups([str(jpg)], both)[0]['files'][0]['missing'], ['telescope', 'object', 'filter'])
        meta = dict(object='M42', telescope='S50', headers={})
        self.assertEqual(structure.missing(both, meta, 'a.jpg'), ['filter'])
        self.assertEqual(structure.missing(both, dict(meta, manual={'filter': 'L'}), 'a.jpg'), [])

    def test_preview_context_fills_missing_fields(self):
        jpg = write_jpg(self.source / 'a.jpg')
        layout = dict(style='tree', levels=[level('telescope'), level('object'), level('night')], fileFormula='{filename}', fileColumns=[])
        context = dict(object='M42', telescope='S50', night='2026-01-12')
        self.assertEqual(preview_groups([str(jpg)], layout, context)[0]['files'][0]['missing'], [])
        self.assertEqual(preview_groups([str(jpg)], layout, dict(object='M42'))[0]['files'][0]['missing'], ['telescope', 'night'])
        self.assertEqual(structure.missing(layout, {'headers': {}}, 'a.jpg', dict(object=' ', night=5)), ['telescope', 'object', 'night'])

    def test_import_with_placement_uses_manual_value(self):
        jpg = write_jpg(self.source / 'a.jpg')
        result = self.run_import([jpg], placements={str(jpg): {'filter': 'L'}})
        self.assertEqual(result['errors'], [])
        row = self.rows('f1')[0]
        self.assertEqual(Path(row['relative']).parts[2], 'L')
        self.assertEqual(row['meta']['manual'], {'filter': 'L'})
        self.assertIs(row['meta']['manualSort'], True)
        side = json.loads(companion(self.archive / row['relative']).read_text(encoding='utf-8'))
        self.assertEqual(side['manual'], {'filter': 'L'})
        self.assertIs(side['manualSort'], True)

    def test_import_rejects_bad_placement(self):
        jpg = write_jpg(self.source / 'a.jpg')
        for bad in ({'nope': 'x'}, {'filter': 5}, 'L', {'filter': 'x' * 200}):
            with self.subTest(bad=bad):
                result = self.run_import([jpg], placements={str(jpg): bad})
                self.assertEqual(len(result['errors']), 1)
                self.assertEqual(self.rows('f1'), [])

    def test_manual_value_survives_rescan(self):
        jpg = write_jpg(self.source / 'a.jpg')
        self.run_import([jpg], placements={str(jpg): {'filter': 'L'}})
        self.catalog.scan('f1', threading.Event(), lambda *a: None, verify=True)
        row = self.rows('f1')[0]
        self.assertEqual(row['meta']['manual'], {'filter': 'L'})
        self.assertIs(row['meta']['manualSort'], True)
        self.assertEqual(Path(row['relative']).parts[2], 'L')

    def test_reference_keeps_manual_value_only_in_database(self):
        jpg = write_jpg(self.source / 'a.jpg')
        result = self.run_import([jpg], archive='r1', placements={str(jpg): {'filter': 'OIII'}})
        self.assertEqual(result['errors'], [])
        self.assertFalse(companion(jpg).exists())
        self.catalog.scan('r1', threading.Event(), lambda *a: None, verify=True)
        row = self.rows('r1')[0]
        self.assertEqual(row['meta']['manual'], {'filter': 'OIII'})
        self.assertIs(row['meta']['manualSort'], True)
        self.assertEqual(Path(row['relative']).parts[2], 'OIII')
        self.assertFalse(companion(jpg).exists())

    def test_manual_value_wins_only_in_styled_fields(self):
        meta = dict(object='M42', telescope='S50', night='2026-01-12', filter='Ha', headers={}, manual={'filter': 'L', 'object': 'M43'})
        self.assertEqual(structure.fields(meta, 'a.fit', styled=True)['filter'], 'L')
        self.assertEqual(structure.render('{object}', meta, 'a.fit', styled=True), 'M43')
        self.assertEqual(structure.fields(meta, 'a.fit')['filter'], 'Ha')
        self.assertEqual(structure.render('{object}', meta, 'a.fit'), 'M42')

    def test_structure_values_lists_existing_folders(self):
        first, second, third = (write_jpg(self.source / n, shade) for n, shade in (('a.jpg', 10), ('b.jpg', 90), ('c.jpg', 170)))
        self.run_import([first, second, third], placements={str(first): {'filter': 'L'}, str(second): {'filter': 'Ha'}, str(third): {'filter': 'L'}})
        self.assertEqual(self.catalog.level_values('f1', 2), ['Ha', 'L'])
        self.assertEqual(self.catalog.level_values('f1', 0), ['Неизвестен телескоп'])
        self.assertEqual(self.catalog.level_values('f1', 3), [])
        for bad in (-1, 8, 'x', None, True):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.catalog.level_values('f1', bad)

    def test_service_maps_placement_indices_to_paths(self):
        from Bridge.Core.service import Service
        service = Service(self.store, plugin_folder=self.tmp / 'Plugins')
        self.addCleanup(service.jobs.pool.shutdown, cancel_futures=True)
        service.settings.value['archives'] = self.settings.value['archives']
        first, second = write_jpg(self.source / 'a.jpg'), write_jpg(self.source / 'b.jpg', 90)
        from Backend.Archive import tags as tag_model
        previews = service.__dict__.setdefault('import_previews', tag_model.ImportPreviews())
        token = previews.add([str(first), str(second)], 'f1')
        seen = {}

        def fake_import(paths, cancel, progress, **kwargs):
            seen.update(kwargs)
            return {}
        with mock.patch.object(service.catalog, 'import_files', fake_import), \
                mock.patch.object(service, 'task', lambda kind, title, fn, priority: fn(threading.Event(), lambda *a: None)):
            service.call('archive.import', dict(token=token, placements={'1': {'filter': 'L'}, '9': {'filter': 'x'}, 'a': {}}))
        self.assertEqual(seen['placements'], {str(second): {'filter': 'L'}})
        token = previews.add([str(first)], 'f1')
        with self.assertRaises(ValueError):
            service.call('archive.import', dict(token=token, placements=['x']))

    def test_preview_context_is_kept_for_import(self):
        from Bridge.Core.service import Service
        service = Service(self.store, plugin_folder=self.tmp / 'Plugins')
        self.addCleanup(service.jobs.pool.shutdown, cancel_futures=True)
        service.settings.value['archives'] = self.settings.value['archives']
        write_jpg(self.source / 'a.jpg')
        now = lambda kind, title, fn, priority: fn(threading.Event(), lambda *a: None)
        with mock.patch.object(service, 'task', now):
            preview = service.call('archive.import.preview', dict(folder=True, path=str(self.source), archiveId='f1',
                                                                   context=dict(object='M31', bogus='x')))
            self.assertEqual(preview['groups'][0]['files'][0]['missing'], ['telescope', 'filter'])
            result = service.call('archive.import', dict(token=preview['token'], placements={'0': {'filter': 'L', 'telescope': 'S50'}}))
        self.assertEqual(result['errors'], [])
        row = service.catalog.query(dict(archive='f1'))[0]
        self.assertEqual(Path(row['relative']).parts[:3], ('S50', 'M31', 'L'))
        self.assertEqual(row['meta']['object'], 'M31')

    def preview_service(self, extra):
        from Bridge.Core.service import Service
        service = Service(self.store, plugin_folder=self.tmp / 'Plugins')
        self.addCleanup(service.jobs.pool.shutdown, cancel_futures=True)
        service.settings.value['archives'] = self.settings.value['archives'] + [archives.normalize(a) for a in extra]
        write_jpg(self.source / 'a.jpg')
        return service

    def run_preview(self, service, **params):
        now = lambda kind, title, fn, priority: fn(threading.Event(), lambda *a: None)
        with mock.patch.object(service, 'task', now):
            return service.call('archive.import.preview', dict(folder=True, path=str(self.source), **params))

    def test_preview_without_archive_routes_each_file(self):
        photos = self.tmp / 'photos'
        photos.mkdir()
        styled = dict(style='tree', levels=[level('filter')], fileFormula='{filename}', fileColumns=[])
        service = self.preview_service([dict(id='p1', name='P', type='photos', storage='folder', path=str(photos), structure=styled)])
        preview = self.run_preview(service)
        item = preview['groups'][0]['files'][0]
        self.assertEqual((item['archiveId'], item['missing']), ('p1', ['filter']))
        self.assertEqual(preview['targets'], {'p1': dict(move=True)})
        # The token keeps no forced archive: the import still routes by kind.
        self.assertIsNone(service.import_previews.take(preview['token'])['archiveId'])

    def test_preview_without_archive_legacy_reports_nothing(self):
        photos = self.tmp / 'photos'
        photos.mkdir()
        legacy = dict(levels=[level('filter')], fileFormula='{filename}', fileColumns=[])
        service = self.preview_service([dict(id='p1', name='P', type='photos', storage='folder', path=str(photos), structure=legacy)])
        item = self.run_preview(service)['groups'][0]['files'][0]
        self.assertEqual((item['archiveId'], item['missing']), ('p1', []))

    def test_preview_unroutable_file_and_targets_without_move(self):
        service = self.preview_service([])
        preview = self.run_preview(service)  # no photos archive: the import reports the error itself
        self.assertEqual((preview['groups'][0]['files'][0]['archiveId'], preview['groups'][0]['files'][0]['missing']), (None, []))
        self.assertEqual(preview['targets'], {})
        reference = self.run_preview(service, archiveId='r1')
        self.assertEqual(reference['targets'], {'r1': dict(move=False)})
        self.assertEqual(reference['groups'][0]['files'][0]['missing'], ['telescope', 'object', 'filter'])
        shared = self.run_preview(service, archiveId='shared-x')
        self.assertEqual(shared['targets'], {'shared-x': dict(move=False)})
        self.assertEqual(shared['groups'][0]['files'][0]['missing'], [])

    def test_values_route(self):
        from Bridge.Core.service import Service
        service = Service(self.store, plugin_folder=self.tmp / 'Plugins')
        self.addCleanup(service.jobs.pool.shutdown, cancel_futures=True)
        with mock.patch.object(service.catalog, 'level_values', return_value=['L']) as values:
            self.assertEqual(service.call('archive.structure.values', dict(archiveId='f1', level=2)), ['L'])
        values.assert_called_once_with('f1', 2)


if __name__ == '__main__':
    unittest.main()
