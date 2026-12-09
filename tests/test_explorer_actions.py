# Beta 1.3 UI
"""Archive like Explorer: copy/move of several files, new folders and pasting from outside. Temp folders only."""
import json
import tempfile
import threading
import unittest
from pathlib import Path

from astropy.io import fits

from Backend.Archive import archives
from Backend.Foundation.runtime import Settings, Store
from tests.test_archive_database import write_fits
from tests.test_custom_archives import isolate
from tests.test_manual_placement import TREE


class ExplorerActionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        isolate(self, self.tmp)
        store = Store(self.tmp / 'state')
        settings = Settings(store)
        self.archive = self.tmp / 'archive'
        self.archive.mkdir()
        settings.value['archives'] = [archives.normalize(dict(id='f1', name='F', type='frames', storage='folder', path=str(self.archive), structure=json.loads(json.dumps(TREE))))]
        settings.save()
        from Bridge.Core.service import Service
        self.service = Service(store, plugin_folder=self.tmp / 'Plugins')
        self.addCleanup(self.service.jobs.pool.shutdown, cancel_futures=True)
        self.catalog, self.editor = self.service.catalog, self.service.archive_editor
        source = self.tmp / 'src'
        files = [write_fits(source / f'{name}.fit', obj=name, extra={'FILTER': 'L'}) for name in ('M31', 'M42')]
        self.catalog.import_files([str(f) for f in files], threading.Event(), lambda *a: None, forced_archive='f1')

    def relative(self, name):
        return next(r['relative'] for r in self.catalog.query(dict(archive='f1')) if Path(r['relative']).name == name)

    def commit(self, plan):
        self.editor.commit(plan['token'], threading.Event(), lambda *a: None, True)
        self.catalog.scan('f1', threading.Event(), lambda *a: None, wait=True)

    def header(self, relative):
        return fits.getheader(self.archive / relative)['OBJECT']

    def test_new_folder_takes_copies_and_moves(self):
        telescope = Path(self.relative('M31.fit')).parts[0]
        made = self.service.call('archive.folder.create', dict(archiveId='f1', relativePath=telescope, name='M33'))
        self.assertEqual(made['relativePath'], telescope + '/M33')
        self.assertIn('M33', self.service.call('archive.structure.values', dict(archiveId='f1', level=1)))
        with self.assertRaises(ValueError):
            self.service.call('archive.folder.create', dict(archiveId='f1', relativePath=telescope, name='a/b'))

        original = self.relative('M31.fit')
        plan = self.service.call('archive.entries.movePreview', dict(archiveId='f1', relativePaths=[original], targetArchiveId='f1', targetRelativePath=made['relativePath'], copy=True))
        self.assertTrue(plan['copy'])
        self.commit(plan)
        self.assertEqual(self.header(original), 'M31')
        copies = [r['relative'] for r in self.catalog.query(dict(archive='f1')) if r['relative'].startswith(made['relativePath'] + '/')]
        self.assertEqual(len(copies), 1)
        self.assertEqual(self.header(copies[0]), 'M33')

        both = [original, self.relative('M42.fit')]
        self.commit(self.service.call('archive.entries.movePreview', dict(archiveId='f1', relativePaths=both, targetArchiveId='f1', targetRelativePath=made['relativePath'])))
        moved = [r['relative'] for r in self.catalog.query(dict(archive='f1'))]
        self.assertEqual(len(moved), 3)
        self.assertTrue(all(r.startswith(made['relativePath'] + '/') for r in moved), moved)
        self.assertTrue(all(self.header(r) == 'M33' for r in moved))
        self.assertFalse((self.archive / original).exists())

    def test_paste_mismatch_report(self):
        outside = write_fits(self.tmp / 'outside' / 'M51.fit', obj='M51', extra={'FILTER': 'L'})
        folder = str(Path(self.relative('M31.fit')).parent.parent.as_posix())
        report = self.service.paste_mismatches('f1', folder, [str(outside)])
        self.assertEqual(report[0]['fields'][0]['before'], 'M51')
        self.assertEqual(report[0]['fields'][0]['after'], 'M31')
        telescope = folder.split('/')[0]
        self.assertEqual(self.service.paste_mismatches('f1', telescope, [str(outside)]), [])

    def test_keep_pasted_files_here(self):
        outside = write_fits(self.tmp / 'outside' / 'M51.fit', obj='M51', extra={'FILTER': 'L'})
        folder = str(Path(self.relative('M31.fit')).parent.parent.as_posix())
        preview = self.service.call('archive.import.preview', dict(paths=[str(outside)], archiveId='f1', targetRelativePath=folder))
        preview = self.service.wait_task(preview)
        self.assertEqual(preview['mismatchCount'], 1)
        started = self.service.call('archive.import', dict(token=preview['token'], tags={}, keepHere=True, mode='copy'))
        result = self.service.wait_task(started)
        self.assertEqual(result['placed'], 1)
        placed = self.relative('M51.fit')
        self.assertTrue(placed.startswith(folder + '/'), placed)
        self.assertEqual(self.header(placed), 'M31')
        self.assertTrue(outside.exists())  # a copy: the original stays

    def test_automation_output_moves_results_into_an_archive_folder(self):
        # Beta 1.3 UI: "Изход → Връщане в архива" with a folder moves the results there and the header follows.
        from Backend.Plans import flow
        plan = self.service.plans.save(dict(type='auto', name='Проект'))
        group = self.service.plans.save_group(plan['id'], dict(name='Материали', kind='manual'))
        refs = [dict(source='files', id=r['id']) for r in self.catalog.query(dict(archive='f1'))]
        self.service.plans.add_items(plan['id'], refs, group['id'])
        telescope = Path(self.relative('M31.fit')).parts[0]
        scheme = flow.chain(('use', dict(group=group['id'], category='')), ('output', dict(target='archive', folder=telescope + '/M33')))
        self.service.automation.save(plan['id'], dict(enabled=False, flow=scheme))
        state = self.service.automation.run_now(plan['id'])['state']
        self.assertEqual(state['history'][0]['status'], 'done', state.get('message'))
        moved = [r['relative'] for r in self.catalog.query(dict(archive='f1'))]
        self.assertEqual(len(moved), 2)
        self.assertTrue(all(r.startswith(telescope + '/M33/') for r in moved), moved)
        self.assertTrue(all(self.header(r) == 'M33' for r in moved))

    def test_paste_into_a_project_adds_references(self):
        # Beta 1.3 UI: pasting into a project never copies files; it only points to them.
        plan = self.service.plans.save(dict(name='Проект'))
        group = self.service.plans.save_group(plan['id'], dict(name='Материали', kind='manual'))
        telescope = Path(self.relative('M31.fit')).parts[0]
        result = self.service.call('plans.paste', dict(id=plan['id'], groupId=group['id'], archiveId='f1', relativePaths=[telescope]))
        self.assertEqual(result['pasted'], 2)  # a whole folder: both frames
        self.assertEqual(self.service.plans.files(plan['id'], group['id'])['total'], 2)
        self.assertEqual(len(list(self.archive.rglob('*.fit'))), 2)  # nothing was copied

        other = self.service.plans.save(dict(name='Друг'))
        mine = self.service.plans.save_group(other['id'], dict(name='Материали', kind='manual'))
        inside = str(self.archive / self.relative('M42.fit'))
        outside = write_fits(self.tmp / 'outside' / 'M51.fit', obj='M51', extra={'FILTER': 'L'})
        report = self.service.wait_task(self.service.call('plans.paste.files', dict(id=other['id'], groupId=mine['id'], paths=[inside, str(outside)])))
        self.assertEqual((report['linked'], report['imported']), (1, 1))
        self.assertEqual(self.service.plans.files(other['id'], mine['id'])['total'], 2)

    def test_paste_setting(self):
        self.assertTrue(self.service.call('archive.paste.setting', {})['ask'])
        self.assertFalse(self.service.call('archive.paste.setting', dict(ask=False))['ask'])
        self.assertFalse(self.service.call('archive.paste.setting', {})['ask'])


if __name__ == '__main__':
    unittest.main()
