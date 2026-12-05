"""Plans: projects for objects that gather archive data, groups, import and hand-over."""
import csv
import tempfile
import threading
import unittest
from pathlib import Path

from Backend.Archive.catalog import Catalog
from Backend.Foundation.runtime import Events, Settings, Store
from Backend.Plans.plans import Plans, validate
from Backend.Preparation.workflow import Workflow
from Backend.Foundation.runtime import Jobs
from tests.test_archive_database import NOOP, write_fits


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = Store(self.root / 'state')
        self.settings = Settings(self.store)
        for archive in self.settings.value['archives']:
            folder = self.root / archive['id']
            folder.mkdir()
            archive['path'] = str(folder)
        events = Events()
        self.catalog = Catalog(self.store, self.settings, events)
        self.plans = Plans(self.catalog, Workflow(self.catalog, Jobs(events)))
        frames = self.root / 'frames'
        for index, (obj, filt) in enumerate([('M31', 'Ha'), ('M31', 'Ha'), ('M31', 'OIII'), ('M42', 'L')]):
            write_fits(frames / 'S50' / obj / f'f{index}.fits', obj=obj, night=f'2026-10-0{index + 1}', exposure=300.0,
                       extra={'FILTER': filt})
        self.catalog.scan('frames', threading.Event(), NOOP)

    def tearDown(self):
        self.temp.cleanup()

    def test_validation(self):
        with self.assertRaises(ValueError):
            validate({'name': ''})
        with self.assertRaises(ValueError):
            validate({'name': 'x', 'goals': [{'filter': 'Ha', 'hours': -1}]})
        self.assertEqual(validate({'name': ' A ', 'targets': ['M31', 'M31', '']})['targets'], ['M31'])

    def test_plan_gathers_target_data_and_goals(self):
        plan = self.plans.save({'name': 'Андромеда', 'targets': ['m31'], 'goals': [{'filter': 'Ha', 'hours': 1}, {'filter': '', 'hours': 2}]})
        overview = plan['overview']
        self.assertEqual(overview['files'], 3)
        goals = {g['filter']: round(g['doneHours'], 3) for g in overview['goals']}
        self.assertEqual(goals, {'Ha': round(600 / 3600, 3), '': 0.25})
        self.assertEqual(self.plans.list()['plans'][0]['files'], 3)

    def test_groups_and_manual_items(self):
        plan = self.plans.save({'name': 'Мъглявини', 'targets': ['M31']})
        orion = self.catalog.search.search({'object': 'M42'})['rows'][0]
        manual = self.plans.save_group(plan['id'], {'name': 'Сравнение', 'kind': 'manual'})
        self.plans.add_items(plan['id'], [{'source': 'files', 'id': orion['id']}], manual['id'])
        self.assertEqual(self.plans.files(plan['id'])['total'], 4)  # targets plus the hand-picked frame
        self.assertEqual(self.plans.files(plan['id'], manual['id'])['total'], 1)
        query = self.plans.save_group(plan['id'], {'name': 'Ha', 'kind': 'query', 'filters': {'filter': 'Ha'}})
        self.assertEqual(self.plans.files(plan['id'], query['id'])['total'], 2)
        with self.assertRaises(ValueError):
            self.plans.add_items(plan['id'], [{'source': 'files', 'id': orion['id']}], query['id'])
        self.plans.delete_group(plan['id'], manual['id'])
        self.assertEqual(self.plans.files(plan['id'])['total'], 3)

    def test_import_into_plan_sets_object(self):
        plan = self.plans.save({'name': 'Нов', 'targets': ['NGC 7000']})
        outside = self.root / 'incoming'
        source = write_fits(outside / 'x.fits', obj='Unknown')
        (outside / 'notes.pdf').write_bytes(b'%PDF-1.4')
        report = self.plans.import_files(plan['id'], [str(source), str(outside / 'notes.pdf')], None, threading.Event(), NOOP)
        self.assertEqual((report['imported'], report['errors']), (2, []))
        self.assertEqual(self.plans.get(plan['id'])['overview']['files'], 2)

    def test_export_copies_and_lists_files(self):
        plan = self.plans.save({'name': 'Андромеда', 'targets': ['M31']})
        destination = self.root / 'handover'
        result = self.plans.export(plan['id'], destination, threading.Event(), NOOP)
        self.assertEqual(len(result['files']), 3)
        with open(result['manifest'], encoding='utf-8-sig') as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual({r['filter'] for r in rows}, {'Ha', 'OIII'})
        with self.assertRaises(ValueError):
            self.plans.export(plan['id'], self.root / 'frames' / 'x', threading.Event(), NOOP)

    def test_delete_needs_confirmation_and_keeps_files(self):
        plan = self.plans.save({'name': 'X', 'targets': ['M31']})
        with self.assertRaises(ValueError):
            self.plans.delete(plan['id'])
        self.plans.delete(plan['id'], True)
        self.assertEqual(self.plans.list()['plans'], [])
        self.assertEqual(len(self.catalog.query({'archive': 'frames'})), 4)


if __name__ == '__main__':
    unittest.main()
