"""Reference archives: files stay where they are and the archive tree is virtual."""
import os
import tempfile
import threading
import unittest
from pathlib import Path

from Backend.Archive import archives
from Backend.Archive.structure import destination
from Backend.Fits.images import metadata
from Backend.Foundation.runtime import Events, Settings, Store
from tests.test_archive_database import write_fits
from tests.test_custom_archives import isolate


class ReferenceBase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        isolate(self, self.tmp)
        self.store = Store(self.tmp / 'state')
        self.settings = Settings(self.store)
        self.settings.value['archives'] = [archives.normalize(dict(id='r1', name='R', type='frames', storage='reference', path=''))]
        from Backend.Archive.catalog import Catalog
        self.catalog = Catalog(self.store, self.settings, Events())
        self.source = self.tmp / 'src'

    def files(self):
        return sorted(p for p in self.tmp.rglob('*') if p.is_file() and not p.is_relative_to(self.store.folder))

    def run_import(self, paths):
        return self.catalog.import_files([str(p) for p in paths], threading.Event(), lambda *a: None, forced_archive='r1')

    def row(self, table, ident):
        import json
        with self.store.db() as db:
            row = dict(db.execute(f'SELECT * FROM {table} WHERE id=?', (ident,)).fetchone())
        row['meta'] = json.loads(row['meta'])
        return row


class ReferenceArchiveTests(ReferenceBase):
    def test_is_reference(self):
        self.settings.value['archives'].append(archives.normalize(dict(id='f1', name='F', path=str(self.tmp))))
        self.assertTrue(self.catalog.is_reference('r1'))
        self.assertFalse(self.catalog.is_reference('f1'))
        self.assertFalse(self.catalog.is_reference('nope'))

    def test_import_reference_keeps_file_in_place(self):
        fits = write_fits(self.source / 'a.fits')
        before = self.files()
        result = self.run_import([fits])
        self.assertEqual(result['errors'], [])
        self.assertEqual(len(result['imported']), 1)
        self.assertTrue(fits.is_file())
        self.assertEqual(self.files(), before)
        record = self.row('files', result['imported'][0])
        expected = destination(self.settings, 'r1', metadata(fits), fits.name).as_posix()
        self.assertEqual(record['relative'], expected)
        self.assertEqual(record['meta']['location'], str(fits.resolve()))
        self.assertEqual(self.catalog.path(result['imported'][0]), fits.resolve())
        self.assertEqual(self.catalog.resolve('r1', expected), fits.resolve())
        with self.assertRaises(FileNotFoundError):
            self.catalog.resolve('r1', 'nothing/here.fits')

    def test_import_assets_reference(self):
        self.source.mkdir()
        csv = self.source / 'p.csv'
        csv.write_text('a,b' + chr(10) + '1,2' + chr(10))
        before = self.files()
        result = self.catalog.import_assets([(csv, {})], threading.Event(), lambda *a: None, forced_archive='r1')
        self.assertEqual(result['errors'], [])
        self.assertEqual(len(result['imported']), 1)
        self.assertEqual(self.files(), before)
        record = self.row('assets', result['imported'][0])
        self.assertTrue(record['relative'].endswith('Материали/p.csv'))
        self.assertEqual(record['meta']['location'], str(csv.resolve()))
        self.assertEqual(self.catalog.resolve('r1', record['relative']), csv.resolve())

    def test_reference_duplicate(self):
        fits = write_fits(self.source / 'a.fits')
        self.assertEqual(len(self.run_import([fits])['imported']), 1)
        again = self.run_import([fits])
        self.assertEqual(again['imported'], [])
        self.assertEqual(again['duplicates'], [str(fits)])
        csv = self.source / 'p.csv'
        csv.write_text('a' + chr(10))
        run = lambda: self.catalog.import_assets([(csv, {})], threading.Event(), lambda *a: None, forced_archive='r1')
        self.assertEqual(len(run()['imported']), 1)
        self.assertEqual(run()['duplicates'], [str(csv)])

    def test_same_virtual_name_gets_free_relative(self):
        first = write_fits(self.source / 'one' / 'a.fits')
        second = write_fits(self.source / 'two' / 'a.fits', exposure=20.0)
        result = self.run_import([first, second])
        self.assertEqual(result['errors'], [])
        rows = [self.row('files', i) for i in result['imported']]
        self.assertEqual(len({r['relative'] for r in rows}), 2)
        self.assertEqual({r['meta']['location'] for r in rows}, {str(first.resolve()), str(second.resolve())})

    def test_reference_scan_updates_stat(self):
        fits = write_fits(self.source / 'a.fits', obj='M31')
        ident = self.run_import([fits])['imported'][0]
        relative = self.row('files', ident)['relative']
        cancel = threading.Event()
        result = self.catalog.scan('r1', cancel, lambda *a: None)
        self.assertEqual((result['files'], result['read']), (1, 0))
        fits.unlink()
        write_fits(fits, obj='M42', extra={'COMMENT': 'changed'})
        stat = fits.stat()
        os.utime(fits, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
        result = self.catalog.scan('r1', cancel, lambda *a: None)
        self.assertEqual(result['read'], 1)
        record = self.row('files', ident)
        self.assertEqual(record['relative'], relative)
        self.assertEqual(record['meta']['object'], 'M42')
        self.assertEqual((record['size'], record['mtime']), (fits.stat().st_size, fits.stat().st_mtime_ns))
        self.assertEqual(record['meta']['location'], str(fits.resolve()))

    def test_reference_scan_does_not_adopt_other_files(self):
        # Since Stage 3 Task 3 a vanished file is soft-deleted when its folder is still there;
        # an unrelated file nearby is never taken as its replacement.
        fits = write_fits(self.source / 'a.fits')
        ident = self.run_import([fits])['imported'][0]
        write_fits(self.source / 'stray.fits')
        fits.unlink()
        result = self.catalog.scan('r1', threading.Event(), lambda *a: None)
        self.assertEqual(result['read'], 0)
        self.assertEqual(self.row('files', ident)['deleted'], 1)
        with self.store.db() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM files').fetchone()[0], 1)

    def test_archived_path_and_cleanup_keep_referenced_original(self):
        from Backend.Foundation.runtime import digest
        fits = write_fits(self.source / 'a.fits')
        self.run_import([fits])
        value = digest(fits)
        self.assertEqual(self.catalog.archived_path(value), fits.resolve())
        self.assertTrue(self.catalog.archived(value))
        # The referenced file is its own only copy, so cleaning its folder must keep the bytes in the trash.
        outcome = self.catalog.source_cleanup.clean(self.source)
        self.assertEqual(outcome['stored'], 1)
        self.assertFalse(fits.exists())
        manifest = next(m for m in self.catalog.trash_list() if m['id'] == outcome['entry'])
        self.catalog.source_cleanup.restore(manifest)
        self.assertEqual(digest(fits), value)

    # --- Review fixes round 1 ---
    def test_virtual_tree_listing(self):
        fits = write_fits(self.source / 'a.fits', obj='M31')
        ident = self.run_import([fits])['imported'][0]
        csv = self.source / 'p.csv'
        csv.write_text('a' + chr(10))
        meta = metadata(fits)
        hints = dict(object=meta['object'], telescope=meta['telescope'], night=meta['night'])
        asset = self.catalog.import_assets([(csv, hints)], threading.Event(), lambda *a: None, forced_archive='r1')['imported'][0]
        relative = self.row('files', ident)['relative']
        parts = relative.split('/')
        self.assertEqual(self.row('assets', asset)['relative'], '/'.join(parts[:-1]) + '/Материали/p.csv')
        top = self.catalog.listing('r1')
        self.assertEqual([e['relativePath'] for e in top['entries']], [parts[0]])
        self.assertEqual(top['entries'][0]['kind'], 'folder')
        self.assertEqual(top['navigation']['entries'][0]['relativePath'], parts[0])
        for key in ('archiveId', 'relativePath', 'fullPath', 'total', 'offset', 'pageSize', 'directFiles',
                    'directFolders', 'entries', 'problem', 'columns', 'structure', 'navigation'):
            self.assertIn(key, top)
        parent = '/'.join(parts[:-1])
        page = self.catalog.listing('r1', parent)
        names = {e['name']: e for e in page['entries']}
        self.assertEqual(names[parts[-1]]['id'], ident)
        self.assertEqual(names[parts[-1]]['kind'], 'fits')
        self.assertEqual(names['Материали']['kind'], 'folder')
        self.assertEqual(page['directFiles'], 1)
        self.assertNotIn('p.csv', names)
        self.assertEqual([e['name'] for e in self.catalog.listing_menu('r1', parent)], ['Материали'])
        with self.assertRaises(FileNotFoundError):
            self.catalog.listing('r1', 'nowhere')

    def test_service_lists_reference_archive_and_disk_is_none(self):
        from unittest import mock
        from Bridge.Core.service import Service
        service = Service(self.store, plugin_folder=self.tmp / 'Plugins')
        self.addCleanup(service.jobs.pool.shutdown, cancel_futures=True)
        service.settings.value['archives'].append(archives.normalize(dict(id='r1', name='R', type='frames', storage='reference', path='')))
        fits = write_fits(self.source / 'a.fits')
        service.catalog.import_files([str(fits)], threading.Event(), lambda *a: None, forced_archive='r1')
        with mock.patch.object(service, 'ensure_index') as ensure:
            page = service.call('archive.list', dict(archiveId='r1'))
        ensure.assert_called_once_with('r1')
        self.assertEqual(page['total'], 1)
        self.assertIsNone(service.disk('r1'))

    def test_clean_group_keeps_folder_for_reference_import(self):
        from Backend.Archive.sources import importer, layouts
        folder = self.source / 'night'
        fits = write_fits(folder / 'M51' / 'L_0001.fits', obj='M51')
        plan = layouts.detect(folder, 'folder')
        report = importer.run(self.catalog, plan, {'preset': 'all-clean', 'archiveId': 'r1'}, threading.Event(), lambda *a: None)
        self.assertEqual(report['imported'], 1)
        self.assertEqual(report['cleaned'], [])
        self.assertTrue(any('няма проверено копие' in k['reason'] for k in report['kept']))
        self.assertTrue(fits.exists())

    def test_cleanup_does_not_rely_on_reference_copy_elsewhere(self):
        from Backend.Foundation.runtime import digest
        import shutil
        a = write_fits(self.source / 'A' / 'x.fits')
        self.run_import([a])
        other = self.tmp / 'B'
        other.mkdir()
        shutil.copy2(a, other / 'x.fits')
        self.assertIsNone(self.catalog.archived_path(digest(a), owned=True))
        outcome = self.catalog.source_cleanup.clean(other)
        manifest = next(m for m in self.catalog.trash_list() if m['id'] == outcome['entry'])
        self.assertEqual([i['stored'] for i in manifest['items']], [True])
        self.assertTrue(a.exists())

    def test_trash_and_restore_round_trip(self):
        from Backend.Foundation.runtime import digest
        fits = write_fits(self.source / 'a.fits')
        value = digest(fits)
        ident = self.run_import([fits])['imported'][0]
        relative = self.row('files', ident)['relative']
        entry = self.catalog.trash([ident], confirmed=True)['trashed'][0]
        self.assertFalse(fits.exists())
        self.catalog.restore(entry)
        self.assertEqual(digest(fits), value)
        record = self.row('files', ident)
        self.assertEqual((record['relative'], record['deleted']), (relative, 0))
        self.assertEqual(self.catalog.path(ident), fits.resolve())

    def test_import_context_and_tag_survive_reread(self):
        fits = write_fits(self.source / 'a.fits', obj='M31')
        before = self.files()
        result = self.catalog.import_files([str(fits)], threading.Event(), lambda *a: None, forced_archive='r1',
                                           context=dict(object='NGC 224', telescope='Mine'), tags={str(fits): {'kind': 'astro'}})
        self.assertEqual(result['errors'], [])
        ident = result['imported'][0]
        self.assertEqual(self.files(), before)  # no companion file in the user's folder
        self.catalog.scan('r1', threading.Event(), lambda *a: None, verify=True)
        meta = self.row('files', ident)['meta']
        self.assertEqual((meta['object'], meta['telescope']), ('NGC 224', 'Mine'))
        self.assertEqual(meta['tag']['kind'], 'astro')
        self.catalog.set_tag([ident], None)
        self.assertEqual(self.files(), before)
        self.catalog.scan('r1', threading.Event(), lambda *a: None, verify=True)
        meta = self.row('files', ident)['meta']
        self.assertNotIn('tag', meta)
        self.assertEqual(meta['object'], 'NGC 224')

    def test_restore_does_not_overwrite_new_import_on_same_virtual_path(self):
        from Backend.Foundation.runtime import digest
        a = write_fits(self.source / 'one' / 'a.fits')
        a_hash = digest(a)
        first = self.run_import([a])['imported'][0]
        entry = self.catalog.trash([first], confirmed=True)['trashed'][0]
        b = write_fits(self.source / 'two' / 'a.fits', exposure=20.0)
        second = self.run_import([b])['imported'][0]
        self.assertNotEqual(second, first)
        self.catalog.restore(entry)
        rows = {i: self.row('files', i) for i in (first, second)}
        self.assertEqual([rows[i]['deleted'] for i in (first, second)], [0, 0])
        self.assertNotEqual(rows[first]['relative'], rows[second]['relative'])
        self.assertEqual(self.catalog.path(first), a.resolve())
        self.assertEqual(self.catalog.path(second), b.resolve())
        self.assertEqual(digest(a), a_hash)

    def test_restore_picks_free_relative_when_active_row_holds_it(self):
        fits = write_fits(self.source / 'a.fits')
        ident = self.run_import([fits])['imported'][0]
        relative = self.row('files', ident)['relative']
        entry = self.catalog.trash([ident], confirmed=True)['trashed'][0]
        with self.store.db() as db:  # an older database may already hold the name with another active row
            db.execute('UPDATE files SET relative=? WHERE id=?', (relative + '.old', ident))
            db.execute("INSERT INTO files SELECT 'other',archive,?,size,mtime,added,fingerprint,meta,0 FROM files WHERE id=?", (relative, ident))
        self.catalog.restore(entry)
        restored = [r for r in (self.row('files', 'other'),) if r['deleted'] == 0]
        self.assertEqual(restored[0]['relative'], relative)
        with self.store.db() as db:
            active = [r[0] for r in db.execute('SELECT relative FROM files WHERE deleted=0 ORDER BY relative')]
        self.assertEqual(len(active), 2)
        self.assertEqual(len(set(active)), 2)

    def test_resolve_prefers_active_row(self):
        import json
        fits = write_fits(self.source / 'a.fits')
        ident = self.run_import([fits])['imported'][0]
        relative = self.row('files', ident)['relative']
        with self.store.db() as db:
            db.execute('UPDATE files SET deleted=1 WHERE id=?', (ident,))
            db.execute('INSERT INTO assets VALUES(?,?,?,?,?,?,?,?,?,0)', ('x', 'r1', relative, 'document', 1, 1, 0, None,
                                                                         json.dumps(dict(location=str(self.tmp / 'other.fits')))))
        self.assertEqual(self.catalog.resolve('r1', relative), self.tmp / 'other.fits')
        with self.store.db() as db:
            db.execute('DELETE FROM assets')
        self.assertEqual(self.catalog.resolve('r1', relative), fits.resolve())



class ReferenceResortAndRemoveTests(ReferenceBase):
    """Re-sort and removal. Reuses the temp-folder setUp, every Store is explicit."""

    def import_two(self):
        a = write_fits(self.source / 'a.fits', obj='M31', night='2026-10-10')
        b = write_fits(self.source / 'b.fits', obj='M42', night='2026-10-11')
        self.assertEqual(self.run_import([a, b])['errors'], [])
        return a, b

    def test_restructure_reference_updates_paths_only(self):
        from Backend.Archive.editing import ArchiveEditor
        a, b = self.import_two()
        before_disk = self.files()
        old = {r['id']: r['relative'] for r in self.catalog.query(dict(archive='r1'))}
        self.settings.value['archives'][0]['structure'] = dict(style='flat', levels=[], fileFormula='{filename}')
        editor = ArchiveEditor(self.catalog)
        plan = editor.preview('r1', '', {}, True)
        self.assertEqual(plan['count'], 2)
        result = editor.commit(plan['token'], threading.Event(), lambda *x: None, True)
        self.assertEqual(result['updated'], 2)
        self.assertEqual(self.files(), before_disk)
        new = {r['id']: r['relative'] for r in self.catalog.query(dict(archive='r1'))}
        self.assertEqual(sorted(new.values()), ['a.fits', 'b.fits'])
        self.assertNotEqual(new, old)
        for ident, relative in new.items():
            self.assertEqual(self.catalog.path(ident), (self.source / relative).resolve())

    def test_remove_archive_keeps_files(self):
        from Bridge.Core.service import Service
        service = Service(self.store, plugin_folder=self.tmp / 'Plugins')
        self.addCleanup(service.jobs.pool.shutdown, cancel_futures=True)
        service.settings.value['archives'].append(archives.normalize(dict(id='r1', name='R', type='frames', storage='reference', path='')))
        a = write_fits(self.source / 'a.fits')
        self.source.mkdir(exist_ok=True)
        csv = self.source / 'p.csv'
        csv.write_text('a' + chr(10))
        result = service.catalog.import_files([str(a)], threading.Event(), lambda *x: None, forced_archive='r1')
        service.catalog.import_assets([(csv, {})], threading.Event(), lambda *x: None, forced_archive='r1')
        ident = result['imported'][0]
        with self.store.db() as db:
            db.execute("INSERT OR REPLACE INTO decisions VALUES(?,?,0)", (ident, 'accepted'))
            db.execute("INSERT OR REPLACE INTO archive_index VALUES('r1','{}')")
        before = self.files()
        with self.assertRaises(ValueError):
            service.call('archive.remove', dict(archiveId='r1'))
        self.assertTrue(any(x['id'] == 'r1' for x in service.settings.value['archives']))
        self.assertEqual(service.call('archive.remove', dict(archiveId='r1', confirmed=True)), dict(removed=2))
        self.assertFalse(any(x['id'] == 'r1' for x in service.settings.value['archives']))
        with self.store.db() as db:
            for table, column in (('files', 'archive'), ('assets', 'archive'), ('archive_index', 'archive')):
                self.assertEqual(db.execute(f'SELECT COUNT(*) FROM {table} WHERE {column}=?', ('r1',)).fetchone()[0], 0)
            for table in ('file_fields', 'decisions'):
                self.assertEqual(db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0], 0)
        self.assertEqual(self.files(), before)
        self.assertTrue(a.is_file() and csv.is_file())

    def test_remove_shared_or_plugin_refused(self):
        from Bridge.Core.service import Service
        service = Service(self.store, plugin_folder=self.tmp / 'Plugins')
        self.addCleanup(service.jobs.pool.shutdown, cancel_futures=True)
        for ident in ('shared-x', 'plugin-p-c'):
            service.settings.value['archives'].append(dict(id=ident, name=ident, path=str(self.tmp)))
            with self.assertRaisesRegex(ValueError, 'Управлява се от плъгина'):
                service.call('archive.remove', dict(archiveId=ident, confirmed=True))
            self.assertTrue(any(x['id'] == ident for x in service.settings.value['archives']))

    def test_restructure_folder_moves_files(self):
        from Backend.Archive.editing import ArchiveEditor
        from Backend.Archive.catalog import Catalog
        folder = self.tmp / 'folder'
        self.settings.value['archives'].append(archives.normalize(dict(id='f1', name='F', type='frames', path=str(folder))))
        fits = write_fits(folder / 'loose' / 'a.fits')
        catalog = Catalog(self.store, self.settings, Events())
        catalog.scan('f1', threading.Event(), lambda *x: None, wait=True)
        editor = ArchiveEditor(catalog)
        plan = editor.preview('f1', '', {}, True)
        editor.commit(plan['token'], threading.Event(), lambda *x: None, True)
        self.assertFalse(fits.exists())
        moved = [p for p in folder.rglob('a.fits') if '.astroarchive' not in str(p)]
        self.assertEqual(len(moved), 1)

    # --- Final review fixes ---
    def test_remove_shared_source_refused(self):
        from Bridge.Core.service import Service
        service = Service(self.store, plugin_folder=self.tmp / 'Plugins')
        self.addCleanup(service.jobs.pool.shutdown, cancel_futures=True)
        service.settings.value['archives'].append(dict(id='mine', name='mine', path=str(self.tmp / 'shared'), sharedSource={'host': 'x'}))
        with self.assertRaisesRegex(ValueError, 'Управлява се от плъгина'):
            service.call('archive.remove', dict(archiveId='mine', confirmed=True))
        self.assertTrue(any(x['id'] == 'mine' for x in service.settings.value['archives']))

    def test_reference_import_refuses_archive_and_data_folder(self):
        folder = self.tmp / 'folder'
        self.settings.value['archives'].append(archives.normalize(dict(id='f1', name='F', type='frames', path=str(folder))))
        inside = write_fits(folder / 'x.fits')
        data = write_fits(self.store.folder / 'Inbox' / 'y.fits')
        before = self.files()
        result = self.run_import([inside, data])
        self.assertEqual(result['imported'], [])
        self.assertEqual([e['problem'] for e in result['errors']], ['Файлът вече е в архив или в папката на програмата.'] * 2)
        material = folder / 'Материали' / 'p.csv'
        material.parent.mkdir()
        material.write_text('a' + chr(10))
        outcome = self.catalog.import_assets([(material, {})], threading.Event(), lambda *a: None, forced_archive='r1')
        self.assertEqual(outcome['imported'], [])
        self.assertEqual(outcome['errors'][0]['problem'], 'Файлът вече е в архив или в папката на програмата.')
        self.assertTrue(inside.is_file() and data.is_file())
        self.assertEqual([p for p in self.files() if p != material], before)

    def test_restructure_reference_moves_materials(self):
        from Backend.Archive.editing import ArchiveEditor
        fits = write_fits(self.source / 'a.fits', obj='M31')
        ident = self.run_import([fits])['imported'][0]
        csv = self.source / 'p.csv'
        csv.write_text('a' + chr(10))
        meta = metadata(fits)
        hints = dict(object=meta['object'], telescope=meta['telescope'], night=meta['night'])
        asset = self.catalog.import_assets([(csv, hints)], threading.Event(), lambda *a: None, forced_archive='r1')['imported'][0]
        self.assertTrue(self.row('assets', asset)['relative'].endswith('/Материали/p.csv'))
        self.settings.value['archives'][0]['structure'] = dict(style='flat', levels=[], fileFormula='{filename}', fileColumns=[])
        editor = ArchiveEditor(self.catalog)
        plan = editor.preview('r1', '', {}, True)
        result = editor.commit(plan['token'], threading.Event(), lambda *x: None, True)
        self.assertEqual((result['updated'], result['materials']), (1, 1))
        self.assertEqual(self.row('files', ident)['relative'], 'a.fits')
        self.assertEqual(self.row('assets', asset)['relative'], 'Материали/p.csv')
        self.assertEqual(self.catalog.resolve('r1', 'Материали/p.csv'), csv.resolve())
        top = {e['relativePath'] for e in self.catalog.listing('r1')['entries']}
        self.assertTrue(top <= {'a.fits', 'Материали'}, top)  # no orphan folder of the old layout
        self.assertTrue(fits.is_file() and csv.is_file())

    @unittest.skipUnless(os.name == 'nt', 'paths differ only by case on Windows')
    def test_cleanup_refuses_reference_location_in_other_case(self):
        fits = write_fits(self.source / 'a.fits')
        ident = self.run_import([fits])['imported'][0]
        with self.store.db() as db:
            db.execute("UPDATE files SET meta=json_set(meta,'$.location',?) WHERE id=?", (str(fits.resolve()).upper(), ident))
        with self.assertRaisesRegex(ValueError, 'без преместване'):
            self.catalog.source_cleanup.refuse(fits)
        outcome = self.catalog.source_cleanup.discard([fits], 'x')
        self.assertEqual(outcome['removed'], 0)
        self.assertTrue(fits.is_file())

    def test_discard_verifies_the_known_archive_copy(self):
        import shutil
        from unittest import mock
        from Backend.Foundation.runtime import digest
        good = write_fits(self.tmp / 'in' / 'good.fits')
        bad = write_fits(self.tmp / 'in' / 'bad.fits', obj='M42')
        copies = self.tmp / 'copies'
        copies.mkdir()
        shutil.copy2(good, copies / 'good.fits')
        write_fits(copies / 'bad.fits', obj='M33')  # the "copy" holds other bytes
        expected = {str(good): digest(good), str(bad): digest(bad)}
        cleanup = self.catalog.source_cleanup
        with mock.patch.object(self.catalog, 'archived_path', side_effect=AssertionError('size-only lookup used')):
            outcome = cleanup.discard([good, bad], 'x', expected=expected,
                                      copies={str(good): copies / 'good.fits', str(bad): copies / 'bad.fits'})
        self.assertEqual((outcome['removed'], outcome['errors']), (2, []))
        manifest = next(m for m in self.catalog.trash_list() if m['id'] == outcome['entry'])
        stored = {i['relative']: i['stored'] for i in manifest['items']}
        self.assertEqual(stored, {'good.fits': False, 'bad.fits': True})


if __name__ == '__main__':
    unittest.main()
