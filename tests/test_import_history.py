# Beta 1.3 UI
"""Import history and watched folders that ask first. Temp folders only."""
import tempfile
import threading
import unittest
from pathlib import Path

from Backend.Foundation.runtime import Store
from tests.test_archive_database import write_fits
from tests.test_custom_archives import isolate


class ImportHistoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        isolate(self, self.tmp)
        from Bridge.Core.service import Service
        self.service = Service(Store(self.tmp / 'state'), plugin_folder=self.tmp / 'Plugins')
        self.addCleanup(self.service.jobs.pool.shutdown, cancel_futures=True)

    def test_history_keeps_kind_newest_first_and_old_entries(self):
        a, b = self.tmp / 'a', self.tmp / 'b'
        a.mkdir(); b.mkdir()
        self.service.settings.value['recentFolders'] = [str(a)]  # an older profile without history
        self.service.remember_folder(a, 'nina')
        self.service.remember_folder(b)
        self.service.remember_folder(a, 'seestar')
        history = self.service.call('archive.import.history', {})
        self.assertEqual([(h['path'], h['kind']) for h in history], [(str(a), 'seestar'), (str(b), 'folder')])
        b.rmdir()
        self.assertEqual(len(self.service.call('archive.import.history', {})), 1)

    def test_watched_folder_asks_first(self):
        watched = self.tmp / 'capture'
        frame = write_fits(watched / 'M31_001.fit', obj='M31')
        watcher = self.service.source_watcher
        self.service.settings.value['watchFolders'] = [dict(id='w1', path=str(watched), kind='folder', enabled=True, ask=True)]
        imported = []
        watcher._import = lambda paths, watch, cancel, progress: imported.extend(paths)
        watcher.check_watched()   # first look: size noted
        watcher.check_watched()   # unchanged: ready, but it waits for an answer
        self.assertEqual(watcher.list()['waiting'], [dict(id='w1', path=str(watched), count=1)])
        self.assertEqual(imported, [])
        watcher.check_watched()   # still waiting, not offered twice
        self.assertEqual(len(watcher.waiting['w1']), 1)
        self.assertTrue(watcher.answer('w1', False)['answered'])
        self.assertTrue(watcher._imported(str(frame), frame.stat().st_size))
        watcher.check_watched(); watcher.check_watched()
        self.assertEqual(watcher.waiting, {})

    def test_dropped_files_are_removed_after_import(self):
        session = Path(self.service.store.folder) / 'Drop' / ('a' * 32)
        frame = write_fits(session / 'sub' / 'M31.fit')
        other = write_fits(Path(self.service.store.folder) / 'Drop' / ('b' * 32) / 'M42.fit')
        self.service.clear_drops([str(frame), str(self.tmp / 'elsewhere.fit')])
        self.assertFalse(session.exists())
        self.assertTrue(other.exists())


if __name__ == '__main__':
    unittest.main()
