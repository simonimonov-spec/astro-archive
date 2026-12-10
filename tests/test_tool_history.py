# Beta 1.3 UI
"""Tools: history entries and the project files handed to a tool. Temp folders only."""
import unittest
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

    # The plan tests are inherited; skip running them twice.
    test_validation = test_plan_gathers_target_data_and_goals = test_groups_and_manual_items = None
    test_import_into_plan_sets_object = test_export_copies_and_lists_files = test_delete_needs_confirmation_and_keeps_files = None


if __name__ == '__main__':
    unittest.main()
