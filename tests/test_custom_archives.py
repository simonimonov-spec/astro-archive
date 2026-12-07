import tempfile
import unittest
from pathlib import Path
from unittest import mock

from Backend.Archive import archives
from Backend.Foundation import datalocation
from Backend.Foundation.runtime import Settings, Store


def isolate(case, tmp):
    """Point every global data path at a temp folder so no test can reach the real cache."""
    for target, name, value in ((datalocation, 'CACHE', tmp / 'global-cache'),
                                (datalocation, 'POINTER', tmp / 'global-pointer.json'),
                                (archives, 'PROGRAM_ARCHIVES', tmp / 'ProgramArchives')):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        case.addCleanup(patcher.stop)


class CustomArchiveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.program = self.tmp / 'ProgramArchives'
        isolate(self, self.tmp)
        self.store = Store(self.tmp / 'data')

    def service(self):
        from Bridge.Core.service import Service
        service = Service(self.store, plugin_folder=self.tmp / 'Plugins')
        self.addCleanup(service.jobs.pool.shutdown, cancel_futures=True)
        return service

    def test_normalize_old_profile_keeps_ids_and_adds_defaults(self):
        a = archives.normalize(dict(id='frames', name='x', path='', identity=None))
        self.assertEqual(a['id'], 'frames')
        self.assertEqual(a['type'], 'frames')
        self.assertEqual(a['storage'], 'folder')
        self.assertEqual(a['importDefault'], 'copy')
        self.assertIsNone(a['accepts'])
        self.assertEqual(archives.normalize(dict(id='stacks'))['type'], 'stacks')
        self.assertEqual(archives.normalize(dict(id='u1'))['type'], 'frames')

    def test_normalize_keeps_plugin_fields(self):
        a = archives.normalize(dict(id='plugin-p', ownerPlugin='p', sharedSource={'a': 1}, hidden=True))
        self.assertEqual((a['ownerPlugin'], a['sharedSource'], a['hidden']), ('p', {'a': 1}, True))

    def test_reference_without_path_is_usable(self):
        settings = Settings(self.store)
        settings.value['archives'].append(archives.normalize(dict(id='r1', storage='reference', path='')))
        self.assertEqual(settings.archive('r1')['id'], 'r1')
        with self.assertRaises(ValueError):
            settings.archive('frames')

    def test_archive_for_routes_by_type(self):
        a = [dict(id='u1', type='stacks', path='X'), dict(id='u2', type='frames', path='Y')]
        self.assertEqual(archives.archive_for(a, 'stack'), 'u1')
        self.assertEqual(archives.archive_for(a, 'frame'), 'u2')
        with self.assertRaises(ValueError) as caught:
            archives.archive_for(a, 'photo')
        self.assertIn('Няма архив', str(caught.exception))

    def test_archive_for_skips_plugin_shared_and_reference(self):
        a = [dict(id='plug', type='frames', path='P', ownerPlugin='p'),
             dict(id='shared', type='frames', path='S', sharedSource={'a': 1}),
             dict(id='ref', type='frames', storage='reference', path=''),
             dict(id='ref2', type='frames', storage='reference', path='R'),
             dict(id='hidden', type='frames', path='H', hidden=True),
             dict(id='prog', type='frames', storage='program', path='G'),
             dict(id='own', type='frames', storage='folder', path='F')]
        self.assertEqual(archives.archive_for(a, 'frame'), 'prog')
        self.assertEqual(archives.archive_for(a[:5] + a[6:], 'frame'), 'own')
        for only in a[:5]:
            with self.subTest(archive=only['id']), self.assertRaises(ValueError):
                archives.archive_for([only], 'frame')

    def test_save_settings_allows_custom_archives(self):
        folder = self.tmp / 'mine'
        folder.mkdir()
        service = self.service()
        result = service.save_settings(dict(archives=[dict(id='u1', name='Мой', type='frames', path=str(folder))]))
        self.assertEqual([a['id'] for a in result['archives']], ['u1'])
        self.assertEqual(result['archives'][0]['storage'], 'folder')

    def test_save_settings_rejects_archive_in_data_folder(self):
        folder = self.store.folder / 'inside'
        folder.mkdir()
        service = self.service()
        with self.assertRaises(ValueError) as caught:
            service.save_settings(dict(archives=[dict(id='u1', name='X', type='frames', path=str(folder))]))
        self.assertIn('базата данни', str(caught.exception))

    def test_save_settings_program_storage(self):
        service = self.service()
        result = service.save_settings(dict(archives=[dict(id='u2', name='Програмен', storage='program')]))
        path = Path(result['archives'][0]['path'])
        self.assertTrue(path.resolve().is_relative_to(self.program.resolve()))
        self.assertTrue(path.is_dir())

    def test_save_settings_rejects_bad_storage(self):
        service = self.service()
        with self.assertRaises(ValueError):
            service.save_settings(dict(archives=[dict(id='u3', name='X', storage='cloud')]))

    def test_save_settings_validates_accepts_and_template(self):
        service = self.service()
        for extra in (dict(accepts=[]), dict(accepts='fits'), dict(accepts=['nope']), dict(accepts=[5]),
                      dict(template='nope'), dict(template=5)):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                service.save_settings(dict(archives=[dict(id='u9', name='X', storage='program', **extra)]))
        result = service.save_settings(dict(archives=[dict(id='u9', name='X', storage='program', accepts=['fits', 'xisf'], template='planetary')]))
        self.assertEqual(result['archives'][0]['accepts'], ['fits', 'xisf'])
        result = service.save_settings(dict(archives=[dict(id='u9', name='X', storage='program', accepts=None, template='user-ab12')]))
        self.assertIsNone(result['archives'][0]['accepts'])
        with self.assertRaises(ValueError) as caught:
            service.save_settings(dict(archives=[dict(id='u9', name='X', storage='program', accepts=[])]))
        self.assertIn('поне един формат', str(caught.exception))

    def test_hostile_program_names_are_rejected(self):
        for name in (r'x\..\..\evil', r'..\..', r'\evil', '..', '.', '../evil'):
            with self.subTest(name=name):
                before = set(self.tmp.iterdir())
                try:
                    a = archives.validate_storage(archives.normalize(dict(id='h', name=name, storage='program')))
                except ValueError:
                    a = None
                if a is not None:
                    self.assertTrue(Path(a['path']).resolve().is_relative_to(self.program.resolve()))
                    self.assertNotEqual(Path(a['path']).resolve(), self.program.resolve())
                self.assertFalse(any(p.name == 'evil' for p in self.tmp.rglob('evil') if not p.resolve().is_relative_to(self.program.resolve())))
                self.assertLessEqual(set(self.tmp.iterdir()) - before, {self.program})

    def test_dotdot_names_raise(self):
        for name in ('..', '.', '...', ' .. '):
            with self.assertRaises(ValueError):
                archives.validate_storage(archives.normalize(dict(id='h', name=name, storage='program')))
        self.assertFalse(self.program.exists() and any(self.program.iterdir()))

    def test_existing_path_equal_to_base_is_replaced(self):
        a = archives.validate_storage(archives.normalize(dict(id='b', name='Ok', storage='program', path=str(self.program))))
        self.assertEqual(Path(a['path']).name, 'Ok')

    def test_data_location_routes(self):
        from Backend.Foundation import datalocation
        pointer = self.tmp / 'pointer' / 'data-location.json'
        for name, value in (('POINTER', pointer), ('CACHE', self.tmp / 'cache')):
            patcher = mock.patch.object(datalocation, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        service = self.service()
        got = service.call('data.location.get', {})
        self.assertEqual(got['folder'], str(self.store.folder))
        self.assertIsNone(got['pending'])
        target = self.tmp / 'NewData'
        target.mkdir()
        with mock.patch.object(service, 'choose_folder', return_value=target):
            moved = service.call('data.location.choose', {})
        self.assertIs(moved['restartRequired'], True)
        self.assertEqual(service.call('data.location.get', {})['pending'], moved['pending'])
        with mock.patch.object(service, 'choose_folder', side_effect=InterruptedError):
            self.assertEqual(service.call('data.location.choose', {}), dict(cancelled=True))


class ImportRoutingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        isolate(self, self.tmp)
        self.store = Store(self.tmp / 'state')
        self.settings = Settings(self.store)

    def catalog(self, items):
        from Backend.Archive.catalog import Catalog
        from Backend.Foundation.runtime import Events
        self.settings.value['archives'] = items
        return Catalog(self.store, self.settings, Events())

    def run_import(self, catalog, source, **kw):
        import threading
        return catalog.import_files([source], threading.Event(), lambda *a: None, **kw)

    def test_import_routes_to_custom_archive(self):
        from tests.test_archive_database import write_fits
        folder = self.tmp / 'u'
        folder.mkdir()
        catalog = self.catalog([archives.normalize(dict(id='u-frames', name='U', type='frames', path=str(folder)))])
        result = self.run_import(catalog, write_fits(self.tmp / 'src' / 'a.fits'))
        self.assertEqual(result['errors'], [])
        with self.store.db() as db:
            rows = db.execute('SELECT archive FROM files').fetchall()
        self.assertEqual([r[0] for r in rows], ['u-frames'])

    def test_import_without_matching_archive_reports_error(self):
        from tests.test_archive_database import write_fits
        folder = self.tmp / 'p'
        folder.mkdir()
        catalog = self.catalog([archives.normalize(dict(id='p1', name='P', type='photos', path=str(folder)))])
        result = self.run_import(catalog, write_fits(self.tmp / 'src' / 'a.fits'))
        self.assertEqual(len(result['errors']), 1)
        self.assertIn('Няма архив', result['errors'][0]['problem'])
        self.assertEqual(result['imported'], [])
        with self.store.db() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM files').fetchone()[0], 0)

    def test_import_into_reference_archive_is_refused(self):
        from tests.test_archive_database import write_fits
        catalog = self.catalog([archives.normalize(dict(id='r1', name='R', type='frames', storage='reference', path=''))])
        source = write_fits(self.tmp / 'src' / 'a.fits')
        # A reference archive is never chosen automatically; forced imports are covered in test_reference_archives.
        with self.assertRaises(ValueError):
            catalog.copy_root('r1')
        for kw, text in (({}, 'Няма архив'),):
            before = set(Path.cwd().iterdir())
            result = self.run_import(catalog, source, **kw)
            self.assertEqual(len(result['errors']), 1)
            self.assertIn(text, result['errors'][0]['problem'])
            self.assertEqual(result['imported'], [])
            self.assertEqual(set(Path.cwd().iterdir()), before)

    def asset(self):
        source = self.tmp / 'src' / 'n.txt'
        source.parent.mkdir(exist_ok=True)
        source.write_text('x')
        return source

    def run_assets(self, catalog, **kw):
        import threading
        return catalog.import_assets([(self.asset(), {})], threading.Event(), lambda *a: None, **kw)

    def test_materials_default_archive_uses_frames_type(self):
        import threading
        folder = self.tmp / 'u'
        folder.mkdir()
        catalog = self.catalog([archives.normalize(dict(id='u-frames', name='U', type='frames', path=str(folder)))])
        with mock.patch('Backend.Archive.catalog.archive_for', return_value='u-frames') as chosen:
            catalog.import_assets([], threading.Event(), lambda *a: None)
        chosen.assert_not_called()
        with mock.patch('Backend.Archive.catalog.archive_for', return_value='u-frames') as chosen:
            self.run_assets(catalog)
        chosen.assert_called_once_with(catalog.settings.value['archives'], 'frame')

    def test_assets_into_reference_archive_are_refused(self):
        catalog = self.catalog([archives.normalize(dict(id='r1', name='R', type='frames', storage='reference', path=''))])
        for kw, text in (({}, 'Няма архив'),):
            before = set(Path.cwd().iterdir())
            result = self.run_assets(catalog, **kw)
            self.assertEqual(len(result['errors']), 1)
            self.assertIn(text, result['errors'][0]['problem'])
            self.assertEqual(result['imported'], [])
            self.assertEqual(set(Path.cwd().iterdir()), before)

    def test_root_of_empty_path_archive_raises(self):
        catalog = self.catalog([archives.normalize(dict(id='r1', name='R', type='frames', storage='reference', path=''))])
        with self.assertRaises(ValueError) as caught:
            catalog.root('r1')
        self.assertIn('няма папка', str(caught.exception))

    def test_assets_without_frames_archive_report_error(self):
        folder = self.tmp / 'p'
        folder.mkdir()
        catalog = self.catalog([archives.normalize(dict(id='p1', name='P', type='photos', path=str(folder)))])
        result = self.run_assets(catalog)
        self.assertEqual(len(result['errors']), 1)
        self.assertIn('Няма архив', result['errors'][0]['problem'])

    def png(self):
        from PIL import Image
        source = self.tmp / 'src' / 'm31.png'
        source.parent.mkdir(exist_ok=True)
        Image.new('L', (4, 4)).save(source)
        return str(source)

    def accepting(self, accepts, type_='photos'):
        folder = self.tmp / 'u'
        folder.mkdir(exist_ok=True)
        return self.catalog([archives.normalize(dict(id='u1', name='U', type=type_, path=str(folder), accepts=accepts))])

    def count(self, table):
        with self.store.db() as db:
            return db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]

    def test_import_rejects_unaccepted_format(self):
        catalog = self.accepting(['fits'])
        result = self.run_import(catalog, self.png(), forced_archive='u1')
        self.assertEqual(len(result['errors']), 1)
        self.assertIn('не приема', result['errors'][0]['problem'])
        self.assertEqual(self.count('files'), 0)

    def test_import_rejection_does_not_stop_the_batch(self):
        import threading
        from tests.test_archive_database import write_fits
        catalog = self.accepting(['fits'], 'frames')
        result = catalog.import_files([self.png(), write_fits(self.tmp / 'src' / 'a.fits')], threading.Event(), lambda *a: None, forced_archive='u1')
        self.assertEqual(len(result['errors']), 1)
        self.assertEqual(self.count('files'), 1)

    def test_import_accepts_none_takes_all(self):
        catalog = self.accepting(None)
        result = self.run_import(catalog, self.png())
        self.assertEqual(result['errors'], [])
        self.assertEqual(self.count('files'), 1)

    def test_assets_respect_accepts(self):
        import threading
        source = self.tmp / 'src' / 'p.csv'
        source.parent.mkdir(exist_ok=True)
        source.write_text('a,b' + chr(10) + '1,2' + chr(10))
        run = lambda catalog: catalog.import_assets([(source, {})], threading.Event(), lambda *a: None)
        result = run(self.accepting(['fits'], 'frames'))
        self.assertEqual(len(result['errors']), 1)
        self.assertIn('не приема', result['errors'][0]['problem'])
        self.assertEqual(self.count('assets'), 0)
        result = run(self.accepting(['fits', 'photometry'], 'frames'))
        self.assertEqual(result['errors'], [])
        self.assertEqual(self.count('assets'), 1)

    def test_shared_only_in_shared_sources_is_not_refused(self):
        import threading
        catalog = self.accepting(['fits'])
        catalog.shared_sources = mock.Mock()
        catalog.shared_sources.get.return_value = {'a': 1}
        catalog.shared_sources.import_file.return_value = (['r1'], False)
        result = catalog.import_files([self.png()], threading.Event(), lambda *a: None, forced_archive='remote')
        self.assertEqual(result['errors'], [])
        catalog.shared_sources.import_file.assert_called_once()

    def test_plugin_archive_with_restricted_accepts_is_not_refused(self):
        folder = self.tmp / 'pl'
        folder.mkdir()
        catalog = self.catalog([archives.normalize(dict(id='plugin-p', name='P', type='photos', path=str(folder), ownerPlugin='p', accepts=['fits']))])
        result = self.run_import(catalog, self.png(), forced_archive='plugin-p')
        self.assertEqual(result['errors'], [])
        self.assertEqual(self.count('files'), 1)

    def test_unknown_archive_keeps_later_error(self):
        catalog = self.accepting(['fits'])
        result = self.run_import(catalog, self.png(), forced_archive='nope')
        self.assertEqual(len(result['errors']), 1)
        self.assertNotIn('не приема', result['errors'][0]['problem'])

    def test_shared_and_plugin_archives_skip_accepts_check(self):
        from Backend.Archive.catalog import Catalog
        for archive, expected in ((dict(id='shared-x', accepts=['fits']), True), (dict(id='plugin-p', accepts=['fits']), True),
                                  (dict(id='p', ownerPlugin='p', accepts=['fits']), True),
                                  (dict(id='s', sharedSource={'a': 1}, accepts=['fits']), True),
                                  (dict(id='u', accepts=['fits']), False)):
            with self.subTest(archive=archive['id']):
                self.assertEqual(Catalog.accepts_file(archive, 'a.png'), expected)


if __name__ == '__main__':
    unittest.main()
