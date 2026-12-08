# Beta 1.3 UI
"""Project types in Plans: old plans, tasks and progress, charts, shown files and the end of a project. Temp folders only."""
import tempfile
import threading
import unittest
from pathlib import Path

from Backend.Foundation.runtime import Store
from tests.test_archive_database import write_fits
from tests.test_custom_archives import isolate


class ProjectTypeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        isolate(self, self.tmp)
        store = Store(self.tmp / 'state')
        from Backend.Archive import archives
        from Backend.Foundation.runtime import Settings
        settings = Settings(store)
        (self.tmp / 'frames').mkdir()
        settings.value['archives'] = [archives.normalize(dict(id='frames', name='F', type='frames', storage='folder', path=str(self.tmp / 'frames')))]
        settings.save()
        from Bridge.Core.service import Service
        self.service = Service(store, plugin_folder=self.tmp / 'Plugins')
        self.addCleanup(self.service.jobs.pool.shutdown, cancel_futures=True)
        files = [write_fits(self.tmp / 'src' / f'M31_{i}.fit', obj='M31', night=f'2026-10-1{i}', exposure=600, extra={'FILTER': 'L'}) for i in range(3)]
        self.service.catalog.import_files([str(f) for f in files], threading.Event(), lambda *a: None)
        self.plans = self.service.plans

    def save(self, **document):
        return self.service.call('plans.save', dict(plan=document))

    def test_old_plan_is_a_work_plan_and_fields_are_kept(self):
        with self.service.store.db() as db:
            db.execute("INSERT INTO plans VALUES('plan-old','{\"name\":\"Old\",\"targets\":[\"M31\"],\"goals\":[],\"status\":\"active\"}',0,0)")
        plan = self.plans.get('plan-old')
        self.assertEqual(plan['type'], 'work')
        plan = self.save(id='plan-old', tasks=[dict(text='Stack', done=True), dict(text='Process')])
        plan = self.save(id='plan-old', name='Renamed')  # the editor does not send tasks
        self.assertEqual([t['text'] for t in plan['tasks']], ['Stack', 'Process'])
        self.assertEqual(plan['overview']['progress'], 50)

    def test_charts_and_shown_files(self):
        plan = self.save(name='P', type='simple', targets=['M31'], charts=[dict(metric='exposure', split='night', kind='line')])
        points = plan['overview']['charts'][0]['points']
        self.assertEqual([p['label'] for p in points], ['2026-10-10', '2026-10-11', '2026-10-12'])
        self.assertEqual(points[0]['value'], 0.17)
        row = self.service.call('plans.files', dict(id=plan['id']))['rows'][0]
        plan = self.save(id=plan['id'], shown=[dict(source=row['source'], id=row['id'])])
        self.assertEqual([r['id'] for r in plan['overview']['gallery']], [row['id']])
        self.assertIsNone(plan['overview']['progress'])
        with self.assertRaises(ValueError):
            self.save(id=plan['id'], charts=[dict(metric='bogus', split='night')])

    def test_finite_automated_project_stops_taking_frames(self):
        plan = self.save(name='A', type='auto', targets=['M31'], end=dict(kind='frames', value=3))
        # Ended without its automation ever being switched on.
        self.assertEqual(plan['status'], 'done')
        self.assertTrue(plan['endedAt'])
        self.assertTrue(self.plans.check_end(plan['id']))
        late = write_fits(self.tmp / 'src' / 'M31_late.fit', obj='M31', night='2026-10-20', exposure=600, extra={'FILTER': 'L'})
        self.service.catalog.import_files([str(late)], threading.Event(), lambda *a: None)
        self.assertEqual(self.service.call('plans.files', dict(id=plan['id']))['total'], 3)

    def test_manual_intake_takes_only_given_files(self):
        plan = self.save(name='M', type='auto', targets=['M31'], intake='manual')
        self.assertEqual(self.service.call('plans.files', dict(id=plan['id']))['total'], 0)
        row = self.service.catalog.search.search(dict(object='M31'), limit=1)['rows'][0]
        self.service.call('plans.items.add', dict(id=plan['id'], items=[dict(source=row['source'], id=row['id'])]))
        self.assertEqual(self.service.call('plans.files', dict(id=plan['id']))['total'], 1)


if __name__ == '__main__':
    unittest.main()
