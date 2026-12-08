"""Import with copy or move. Every file lives in a temp folder; nothing real is touched."""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from Backend.Archive import archives
from Backend.Foundation.runtime import Events, Settings, Store, digest
from tests.test_archive_database import write_fits
from tests.test_custom_archives import isolate


class ImportModeTests(unittest.TestCase):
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
            archives.normalize(dict(id='f1', name='F', type='frames', storage='folder', path=str(self.archive))),
            archives.normalize(dict(id='r1', name='R', type='frames', storage='reference', path='')),
        ]
        from Backend.Archive.catalog import Catalog
        self.catalog = Catalog(self.store, self.settings, Events())
        self.source = self.tmp / 'src'

    def run_import(self, paths, archive='f1', mode=None):
        kwargs = {} if mode is None else dict(mode=mode)
        return self.catalog.import_files([str(p) for p in paths], threading.Event(), lambda *a: None, forced_archive=archive, **kwargs)

    def archived(self):
        return sorted(p for p in self.archive.rglob('*.fits'))

    def test_move_sends_original_to_trash(self):
        fits = write_fits(self.source / 'night' / 'a.fits')
        other = write_fits(self.source / 'b.fits', obj='M42')
        value = digest(fits)
        result = self.run_import([fits, other], mode='move')
        self.assertEqual(result['errors'], [])
        self.assertEqual(len(result['imported']), 2)
        self.assertEqual(result['moved'], 2)
        self.assertFalse(fits.exists())
        self.assertFalse(other.exists())
        self.assertEqual(len(self.archived()), 2)
        entries = [m for m in self.catalog.trash_list() if m.get('kind') == 'source']
        self.assertEqual(len(entries), 1)
        self.assertEqual(Path(entries[0]['root']), self.source)
        self.catalog.restore(entries[0]['id'])
        self.assertTrue(fits.is_file())
        self.assertEqual(digest(fits), value)
        self.assertTrue(other.is_file())
        self.assertEqual(self.catalog.trash_list(), [])

    def test_move_keeps_original_when_copy_fails(self):
        fits = write_fits(self.source / 'a.fits')
        real = digest

        def broken(path):
            return 'bad' if str(path).endswith('.partial') else real(path)
        with mock.patch('Backend.Archive.catalog.digest', broken):
            result = self.run_import([fits], mode='move')
        self.assertEqual(len(result['errors']), 1)
        self.assertEqual(result['imported'], [])
        self.assertEqual(result['moved'], 0)
        self.assertTrue(fits.is_file())
        self.assertEqual(self.archived(), [])
        self.assertEqual(self.catalog.trash_list(), [])

    def test_move_duplicate_keeps_original(self):
        first = write_fits(self.source / 'a.fits')
        self.run_import([first])
        copy = self.tmp / 'again' / 'a.fits'
        copy.parent.mkdir()
        copy.write_bytes(first.read_bytes())
        result = self.run_import([copy], mode='move')
        self.assertEqual(result['duplicates'], [str(copy)])
        self.assertEqual(result['moved'], 0)
        self.assertTrue(copy.is_file())
        self.assertEqual(self.catalog.trash_list(), [])

    def test_move_refuses_source_inside_archive_or_data_folder(self):
        inside = write_fits(self.archive / 'loose' / 'x.fits')
        data = write_fits(self.store.folder / 'stray' / 'y.fits', obj='M42')
        result = self.run_import([inside, data], mode='move')
        self.assertEqual(len(result['errors']), 2)
        self.assertEqual(result['moved'], 0)
        self.assertTrue(inside.is_file())
        self.assertTrue(data.is_file())
        self.assertEqual(self.archived(), [inside])
        self.assertEqual(self.catalog.trash_list(), [])
        outcome = self.catalog.source_cleanup.discard([inside, data], 'x')
        self.assertEqual((outcome['removed'], outcome['entry'], len(outcome['errors'])), (0, None, 2))
        self.assertTrue(inside.is_file() and data.is_file())

    def test_mode_is_remembered(self):
        fits = write_fits(self.source / 'a.fits')
        self.run_import([fits], mode='move')
        self.assertEqual(self.settings.archive('f1')['importDefault'], 'move')
        saved = json.loads((self.store.folder / 'profile.json').read_text(encoding='utf-8'))
        self.assertEqual(next(a for a in saved['archives'] if a['id'] == 'f1')['importDefault'], 'move')
        # importDefault only preselects the UI choice: without mode the import is a copy.
        other = write_fits(self.source / 'b.fits', obj='M42')
        result = self.run_import([other])
        self.assertEqual(result['moved'], 0)
        self.assertTrue(other.is_file())
        self.assertEqual(self.settings.archive('f1')['importDefault'], 'move')

    def test_default_is_copy(self):
        fits = write_fits(self.source / 'a.fits')
        result = self.run_import([fits])
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['moved'], 0)
        self.assertTrue(fits.is_file())
        self.assertEqual(len(self.archived()), 1)
        self.assertEqual(self.settings.archive('f1')['importDefault'], 'copy')
        self.assertFalse((self.store.folder / 'profile.json').exists())

    def test_unknown_mode_is_refused(self):
        fits = write_fits(self.source / 'a.fits')
        with self.assertRaises(ValueError):
            self.run_import([fits], mode='delete')
        self.assertTrue(fits.is_file())

    def test_reference_ignores_mode(self):
        fits = write_fits(self.source / 'a.fits')
        result = self.run_import([fits], archive='r1', mode='move')
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['moved'], 0)
        self.assertTrue(fits.is_file())
        self.assertEqual(self.settings.archive('r1')['importDefault'], 'copy')
        self.assertEqual(self.catalog.trash_list(), [])

    def test_shared_archive_ignores_move(self):
        self.settings.value['archives'].append(archives.normalize(dict(id='s1', name='S', type='frames', path=str(self.tmp / 'shared'), sharedSource={'a': 1})))
        fits = write_fits(self.source / 'a.fits')
        shared = mock.Mock()
        shared.get.return_value = {'a': 1}
        shared.import_file.return_value = (['shared-1'], False)
        self.catalog.shared_sources = shared
        result = self.run_import([fits], archive='s1', mode='move')
        self.assertEqual(result['imported'], ['shared-1'])
        self.assertEqual(result['moved'], 0)
        self.assertTrue(fits.is_file())
        self.assertEqual(self.settings.archive('s1')['importDefault'], 'copy')
        self.assertEqual(self.catalog.trash_list(), [])

    def test_move_refuses_original_of_reference_archive(self):
        fits = write_fits(self.source / 'a.fits')
        self.run_import([fits], archive='r1')
        result = self.run_import([fits], mode='move')
        self.assertEqual(len(result['errors']), 1)
        self.assertEqual(result['moved'], 0)
        self.assertTrue(fits.is_file())
        self.assertEqual(self.archived(), [])

    def test_discard_is_per_file(self):
        good = write_fits(self.source / 'a.fits')
        inside = write_fits(self.archive / 'x.fits', obj='M42')
        outcome = self.catalog.source_cleanup.discard([inside, good, self.source / 'missing.fits'], 'x')
        self.assertEqual(outcome['removed'], 1)
        self.assertEqual(len(outcome['errors']), 2)
        self.assertFalse(good.exists())
        self.assertTrue(inside.is_file())
        self.catalog.restore(outcome['entry'])
        self.assertTrue(good.is_file())

    def test_changed_original_stays(self):
        fits = write_fits(self.source / 'a.fits')
        other = write_fits(self.source / 'b.fits', obj='M42')
        old = digest(fits)
        fits.write_bytes(fits.read_bytes() + b'changed')
        outcome = self.catalog.source_cleanup.discard([fits, other], 'x', expected={str(fits): old, str(other): digest(other)})
        self.assertEqual(outcome['removed'], 1)
        self.assertEqual(outcome['errors'], [dict(path=str(fits), problem='Файлът е променен след копирането; оставен е на мястото си.')])
        self.assertTrue(fits.is_file())
        self.assertFalse(other.exists())

    def test_move_takes_companion_and_prunes_empty_folders(self):
        from Backend.Foundation.branding import companion
        fits = write_fits(self.source / 'deep' / 'night' / 'a.fits')
        top = write_fits(self.source / 'b.fits', obj='M42')
        side = companion(fits)
        side.write_text('{"note": 1}', encoding='utf-8')
        result = self.run_import([fits, top], mode='move')
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['moved'], 2)
        self.assertFalse(side.exists())
        self.assertFalse((self.source / 'deep').exists())
        self.assertTrue(self.source.is_dir())  # the entry root itself stays
        entry = [m for m in self.catalog.trash_list() if m.get('kind') == 'source'][0]
        self.assertEqual(Path(entry['root']), self.source)
        self.catalog.restore(entry['id'])
        self.assertTrue(fits.is_file())
        self.assertEqual(side.read_text(encoding='utf-8'), '{"note": 1}')

    def test_root_is_not_pruned(self):
        fits = write_fits(self.source / 'deep' / 'a.fits')
        self.run_import([fits], mode='move')
        self.assertFalse(fits.exists())
        self.assertTrue((self.source / 'deep').is_dir())

    def test_groups_by_drive(self):
        from Backend.Archive.sources.cleanup import SourceCleanup
        groups = SourceCleanup.groups([Path('C:/a/x.fits'), Path('D:/b/y.fits'), Path('C:/c/z.fits')])
        self.assertEqual(groups, [[Path('C:/a/x.fits'), Path('C:/c/z.fits')], [Path('D:/b/y.fits')]])

    def test_each_drive_gets_an_entry(self):
        from Backend.Archive.sources.cleanup import SourceCleanup
        a = write_fits(self.source / 'one' / 'a.fits')
        b = write_fits(self.source / 'two' / 'b.fits', obj='M42')
        split = lambda files: [[f] for f in files]
        with mock.patch.object(SourceCleanup, 'groups', staticmethod(split)):
            outcome = self.catalog.source_cleanup.discard([a, b], 'x')
        self.assertEqual(outcome['removed'], 2)
        self.assertEqual(len(outcome['entries']), 2)
        self.assertFalse(a.exists() or b.exists())

    def test_cancel_keeps_all_originals(self):
        files = [write_fits(self.source / f'{n}.fits', obj=f'M{n}') for n in range(3)]
        cancel = threading.Event()
        with self.assertRaises(InterruptedError):
            self.catalog.import_files([str(p) for p in files], cancel, lambda *a: cancel.set(), forced_archive='f1', mode='move')
        self.assertTrue(all(p.is_file() for p in files))
        self.assertEqual(self.catalog.trash_list(), [])

    def test_move_assets(self):
        self.source.mkdir()
        csv = self.source / 'p.csv'
        csv.write_text('a,b\n1,2\n')
        result = self.catalog.import_assets([(csv, {})], threading.Event(), lambda *a: None, forced_archive='f1', mode='move')
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['moved'], 1)
        self.assertFalse(csv.exists())
        entry = [m for m in self.catalog.trash_list() if m.get('kind') == 'source'][0]
        self.catalog.restore(entry['id'])
        self.assertEqual(csv.read_text(), 'a,b\n1,2\n')

    def test_copy_assets_keeps_original(self):
        self.source.mkdir()
        csv = self.source / 'p.csv'
        csv.write_text('a,b\n1,2\n')
        result = self.catalog.import_assets([(csv, {})], threading.Event(), lambda *a: None, forced_archive='f1')
        self.assertEqual(result['moved'], 0)
        self.assertTrue(csv.is_file())

    # --- Stage 4 follow-ups ---
    def test_move_refuse_reads_references_once(self):
        files = [write_fits(self.source / f'{n}.fits', obj=f'M{n}') for n in range(3)]
        cleanup = self.catalog.source_cleanup
        with mock.patch.object(cleanup, 'referenced', wraps=cleanup.referenced) as counted:
            result = self.run_import(files, mode='move')
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['moved'], 3)
        self.assertLessEqual(counted.call_count, 2)  # once for the batch, once before the trash

    def test_move_assets_reads_references_once(self):
        self.source.mkdir()
        items = []
        for n in range(3):
            csv = self.source / f'p{n}.csv'
            csv.write_text(f'a,b\n{n},2\n')
            items.append((csv, {}))
        cleanup = self.catalog.source_cleanup
        with mock.patch.object(cleanup, 'referenced', wraps=cleanup.referenced) as counted:
            result = self.catalog.import_assets(items, threading.Event(), lambda *a: None, forced_archive='f1', mode='move')
        self.assertEqual((result['errors'], result['moved']), ([], 3))
        self.assertLessEqual(counted.call_count, 2)  # once for the batch, once before the trash

    def test_detect_offers_only_accepted_formats(self):
        from Backend.Archive.sources import detect, importer
        self.settings.value['archives'][0]['accepts'] = ['fits']
        watched = self.tmp / 'watched'
        fits = write_fits(watched / 'a.fits')
        picture = watched / 'b.jpg'
        picture.write_bytes(b'not really a picture')
        self.settings.value['watchFolders'] = [dict(id='w1', path=str(watched), kind='folder', enabled=True, archiveId='f1')]
        jobs = mock.Mock()
        jobs.submit.side_effect = lambda kind, label, work, priority: work(threading.Event(), lambda *a: None)
        watcher = detect.Watcher(self.catalog, Events(), jobs)
        offered = []
        watcher._import = lambda paths, watch, cancel, progress: offered.extend(paths)
        watcher.check_watched()
        watcher.check_watched()
        self.assertEqual(offered, [str(fits)])
        # A detected source imported into the same archive offers only the accepted files too.
        plan = dict(kind='folder', root=str(watched), label='W', groups=[dict(
            object='M31', telescope='S50', nights=[], roots=[str(watched)], cleanRoots=[],
            files=[dict(path=str(fits), relative='a.fits', role='frame', size=fits.stat().st_size),
                   dict(path=str(picture), relative='b.jpg', role='frame', size=picture.stat().st_size)])])
        report = importer.run(self.catalog, plan, dict(preset='frames', archiveId='f1'), threading.Event(), lambda *a: None)
        self.assertEqual(report['imported'], 1)
        self.assertEqual(report['errors'], [dict(path=str(picture), problem='Архивът не приема този формат.')])
        with self.store.db() as db:
            recorded = [r[0] for r in db.execute('SELECT original_path FROM source_imports')]
        self.assertEqual(recorded, [str(fits)])

    def test_detect_offers_everything_to_shared_archive(self):
        from Backend.Archive.sources import detect
        self.settings.value['archives'][0]['accepts'] = ['fits']
        shared = mock.Mock()
        shared.get.side_effect = lambda ident: {'a': 1} if ident == 'f1' else None
        self.catalog.shared_sources = shared
        self.assertTrue(detect.accepted(self.catalog, 'f1', self.tmp / 'b.jpg'))
        self.catalog.shared_sources = None
        self.assertFalse(detect.accepted(self.catalog, 'f1', self.tmp / 'b.jpg'))


if __name__ == '__main__':
    unittest.main()
