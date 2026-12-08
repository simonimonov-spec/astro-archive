"""Movable database location: pointer file and pending move."""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from Backend.Archive import archives
from Backend.Foundation import datalocation
from Backend.Foundation.runtime import Store


class DataLocationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.p = self.base / 'ptr' / 'data-location.json'
        self.d = self.base / 'default'
        self.t = self.base / 'target'
        self.t.mkdir()
        # Never let a test reach the real cache, pointer or program archives.
        for target, name, value in ((datalocation, 'CACHE', self.base / 'global-cache'),
                                    (datalocation, 'POINTER', self.base / 'global-pointer.json'),
                                    (archives, 'PROGRAM_ARCHIVES', self.base / 'ProgramArchives')):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        real = Path(__file__).resolve().parents[1] / 'Backend' / 'Cache'
        for path in (datalocation.CACHE, datalocation.POINTER, archives.PROGRAM_ARCHIVES):
            self.assertFalse(Path(path).resolve().is_relative_to(real.resolve()))

    def pointer(self):
        return json.loads(self.p.read_text(encoding='utf-8'))

    def test_request_move_never_touches_global_cache(self):
        sentinel = datalocation.CACHE
        sentinel.mkdir()
        (sentinel / 'catalog.sqlite3').write_bytes(b'sentinel')
        (sentinel / 'keep.txt').write_text('keep', encoding='utf-8')
        datalocation.request_move(self.t, [], self.p, self.d)
        datalocation.apply_pending(self.p, self.d)
        self.assertEqual((sentinel / 'catalog.sqlite3').read_bytes(), b'sentinel')
        self.assertEqual((sentinel / 'keep.txt').read_text(encoding='utf-8'), 'keep')
        self.assertFalse((self.t / 'catalog.sqlite3').exists())

    def test_missing_pointer_uses_default(self):
        self.assertEqual(datalocation.current_folder(self.p, self.d), self.d)
        self.assertEqual(datalocation.apply_pending(self.p, self.d), self.d)
        self.assertIsNone(datalocation.pending(self.p))

    def test_corrupt_pointer_uses_default(self):
        self.p.parent.mkdir()
        self.p.write_text('{', encoding='utf-8')
        self.assertEqual(datalocation.current_folder(self.p, self.d), self.d)
        self.assertEqual(datalocation.apply_pending(self.p, self.d), self.d)

    def _populate(self):
        store = Store(self.d)
        store.history('probe', value=1)
        (self.d / 'profile.json').write_text('{}', encoding='utf-8')
        (self.d / 'Recovery').mkdir()
        (self.d / 'Recovery' / 'x.txt').write_text('x', encoding='utf-8')

    def test_pending_move_copies_and_switches(self):
        self._populate()
        result = datalocation.request_move(self.t, [], self.p, self.d)
        self.assertTrue(result['restartRequired'])
        self.assertEqual(result['pending'], str(self.t.resolve()))
        # Nothing moves before the next start; reading the location is read-only.
        self.assertEqual(datalocation.current_folder(self.p, self.d), self.d)
        self.assertTrue((self.d / 'catalog.sqlite3').exists())
        self.assertEqual(list(self.t.iterdir()), [])
        self.assertEqual(datalocation.apply_pending(self.p, self.d), self.t.resolve())
        moved = Store(self.t)
        with moved.db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM history').fetchone()[0], 1)
        self.assertTrue((self.t / 'profile.json').exists())
        self.assertTrue((self.t / 'Recovery' / 'x.txt').exists())
        self.assertFalse((self.d / 'catalog.sqlite3').exists())
        self.assertFalse((self.d / 'Recovery').exists())
        self.assertIsNone(self.pointer()['pending'])
        self.assertEqual(Path(self.pointer()['folder']), self.t.resolve())
        self.assertEqual(datalocation.current_folder(self.p, self.d), self.t.resolve())

    def test_second_request_before_restart_moves_nothing(self):
        self._populate()
        other = self.base / 'other'
        other.mkdir()
        datalocation.request_move(self.t, [], self.p, self.d)
        datalocation.request_move(other, [], self.p, self.d)
        self.assertEqual(datalocation.pending(self.p), str(other.resolve()))
        self.assertTrue((self.d / 'catalog.sqlite3').exists())
        self.assertTrue((self.d / 'Recovery' / 'x.txt').exists())
        self.assertEqual(list(self.t.iterdir()), [])
        self.assertEqual(list(other.iterdir()), [])
        with Store(self.d).db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM history').fetchone()[0], 1)

    def test_store_construction_never_moves(self):
        self._populate()
        datalocation._write(datalocation.POINTER, dict(version=1, folder=str(self.d), pending=str(self.t)))
        store = Store()
        self.assertEqual(store.folder, self.d)
        self.assertEqual(list(self.t.iterdir()), [])
        self.assertEqual(datalocation.pending(), str(self.t))

    def test_failed_copy_keeps_old(self):
        self._populate()
        datalocation.request_move(self.t, [], self.p, self.d)
        with mock.patch.object(shutil, 'copy2', side_effect=OSError('disk')):
            self.assertEqual(datalocation.apply_pending(self.p, self.d), self.d)
        self.assertIsNone(self.pointer()['pending'])
        self.assertTrue((self.d / 'catalog.sqlite3').exists())
        self.assertTrue((self.d / 'Recovery' / 'x.txt').exists())
        self.assertFalse((self.t / 'catalog.sqlite3').exists())
        self.assertFalse((self.t / 'Recovery').exists())

    def test_corrupted_copy_is_detected(self):
        self._populate()
        datalocation.request_move(self.t, [], self.p, self.d)
        real = shutil.copy2

        def corrupt(src, dst, *a, **kw):
            result = real(src, dst, *a, **kw)
            if Path(src).name == 'x.txt':
                Path(dst).write_text('y', encoding='utf-8')
            return result

        with mock.patch.object(shutil, 'copy2', side_effect=corrupt):
            self.assertEqual(datalocation.apply_pending(self.p, self.d), self.d)
        self.assertIsNone(self.pointer()['pending'])
        self.assertEqual((self.d / 'Recovery' / 'x.txt').read_text(encoding='utf-8'), 'x')
        self.assertTrue((self.d / 'catalog.sqlite3').exists())
        self.assertEqual(list(self.t.iterdir()), [])

    def test_move_leaves_unowned_entries(self):
        self._populate()
        (self.d / 'keep.txt').write_text('keep', encoding='utf-8')
        (self.d / 'catalog.sqlite3.bak').write_bytes(b'backup')
        (self.d / 'window-placement.json').write_text('{}', encoding='utf-8')
        (self.d / 'browser').mkdir()
        (self.d / 'browser' / 'state').write_text('b', encoding='utf-8')
        (self.d / 'Updates').mkdir()
        datalocation.request_move(self.t, [], self.p, self.d)
        self.assertEqual(datalocation.apply_pending(self.p, self.d), self.t.resolve())
        self.assertEqual((self.d / 'keep.txt').read_text(encoding='utf-8'), 'keep')
        self.assertEqual((self.d / 'catalog.sqlite3.bak').read_bytes(), b'backup')
        self.assertTrue((self.d / 'window-placement.json').exists())
        self.assertEqual((self.d / 'browser' / 'state').read_text(encoding='utf-8'), 'b')
        self.assertTrue((self.d / 'Updates').is_dir())
        for name in ('keep.txt', 'catalog.sqlite3.bak', 'browser', 'Updates', 'window-placement.json'):
            self.assertFalse((self.t / name).exists(), name)
        self.assertFalse((self.d / 'catalog.sqlite3').exists())

    def test_apply_rechecks_target(self):
        self._populate()
        datalocation.request_move(self.t, [], self.p, self.d)
        (self.t / 'later.txt').write_text('user', encoding='utf-8')
        self.assertEqual(datalocation.apply_pending(self.p, self.d), self.d)
        self.assertEqual(sorted(p.name for p in self.t.iterdir()), ['later.txt'])
        self.assertTrue((self.d / 'catalog.sqlite3').exists())
        self.assertIsNone(self.pointer()['pending'])

    def test_rejects_unc_and_archive_inside(self):
        with self.assertRaises(ValueError):
            datalocation.check_target(Path(r'\\nas\share'), [])
        root = self.base / 'archive'
        inner = root / 'db'
        inner.mkdir(parents=True)
        with self.assertRaises(ValueError) as caught:
            datalocation.check_target(inner, [dict(path=str(root))])
        self.assertIn('архив', str(caught.exception))

    def test_rejects_target_containing_archive(self):
        archive = self.t / 'Frames'
        archive.mkdir()
        with self.assertRaises(ValueError) as caught:
            datalocation.check_target(self.t, [dict(path=str(archive))])
        self.assertIn('архив', str(caught.exception))

    def test_rejects_non_empty_target(self):
        (self.t / 'something.txt').write_text('x', encoding='utf-8')
        with self.assertRaises(ValueError) as caught:
            datalocation.check_target(self.t, [])
        self.assertIn('празна', str(caught.exception))

    def test_rejects_program_folders(self):
        with self.assertRaises(ValueError) as caught:
            datalocation.check_target(datalocation.ROOT / 'Backend', [])
        self.assertIn('програмата', str(caught.exception))
        program = Path(archives.PROGRAM_ARCHIVES)
        program.mkdir()
        for target in (program, program.parent):
            with self.subTest(target=target), self.assertRaises(ValueError) as caught:
                datalocation.check_target(target, [])
            self.assertIn('архивите на програмата', str(caught.exception))

    def test_rejects_overlap_with_current(self):
        self._populate()
        inner = self.d / 'inner'
        inner.mkdir()
        with self.assertRaises(ValueError):
            datalocation.request_move(inner, [], self.p, self.d)
        self.assertIsNone(datalocation.pending(self.p))

    @unittest.skipUnless(os.name == 'nt', 'Windows drive types')
    def test_rejects_remote_drive_type(self):
        fake = mock.MagicMock()
        fake.kernel32.GetDriveTypeW.return_value = 4
        with mock.patch('ctypes.windll', fake, create=True):
            with self.assertRaises(ValueError):
                datalocation.check_target(self.t, [])

    def test_rejects_cloud_folder(self):
        for name in ('Dropbox', 'iCloudDrive'):
            cloud = self.base / name / 'db'
            cloud.mkdir(parents=True)
            with self.subTest(name=name), self.assertRaises(ValueError) as caught:
                datalocation.check_target(cloud, [])
            self.assertIn('облачен', str(caught.exception))

    def test_defaults_follow_patched_globals(self):
        datalocation._write(datalocation.POINTER, dict(version=1, folder=str(self.t), pending=None))
        self.assertEqual(datalocation.current_folder(), self.t)

    def test_missing_named_folder_raises_without_creating(self):
        missing = self.base / 'unplugged' / 'data'
        datalocation._write(datalocation.POINTER, dict(version=1, folder=str(missing), pending=None))
        with self.assertRaises(ValueError) as caught:
            datalocation.current_folder()
        self.assertIn('не е намерена', str(caught.exception))
        with self.assertRaises(ValueError):
            Store()
        self.assertFalse((self.base / 'unplugged').exists())

    def test_missing_default_folder_is_created(self):
        store = Store()
        self.assertEqual(store.folder, datalocation.CACHE)
        self.assertTrue((datalocation.CACHE / 'catalog.sqlite3').exists())

    def test_overlap_guard(self):
        self._populate()
        inner = self.d / 'inner'
        inner.mkdir()
        datalocation._write(self.p, dict(version=1, folder=str(self.d), pending=str(inner)))
        self.assertEqual(datalocation.apply_pending(self.p, self.d), self.d)
        self.assertTrue((self.d / 'catalog.sqlite3').exists())
        self.assertTrue((self.d / 'Recovery' / 'x.txt').exists())
        self.assertIsNone(self.pointer()['pending'])

    # --- Stage 4 follow-ups ---
    def test_failed_move_sets_last_error(self):
        self._populate()
        datalocation.request_move(self.t, [], self.p, self.d)
        with mock.patch.object(shutil, 'copy2', side_effect=OSError('disk full')):
            self.assertEqual(datalocation.apply_pending(self.p, self.d), self.d)
        self.assertIsNone(self.pointer()['pending'])
        self.assertIn('disk full', self.pointer()['lastError'])
        self.assertIn('disk full', datalocation.last_error(self.p))
        # A later successful move clears the error.
        datalocation.request_move(self.t, [], self.p, self.d)
        self.assertEqual(datalocation.apply_pending(self.p, self.d), self.t.resolve())
        self.assertIsNone(self.pointer()['lastError'])
        self.assertIsNone(datalocation.last_error(self.p))

    def test_last_error_route(self):
        from Backend.Foundation.runtime import Store as RealStore
        from Bridge.Core.service import Service
        datalocation._write(datalocation.POINTER, dict(version=1, folder=None, pending=None, lastError='Копието не съвпада.'))
        service = Service(RealStore(self.base / 'state'), plugin_folder=self.base / 'Plugins')
        self.addCleanup(service.jobs.pool.shutdown, cancel_futures=True)
        self.assertEqual(service.call('data.location.get', {})['lastError'], 'Копието не съвпада.')

    def test_move_back_to_default(self):
        # The default folder lives inside the program and already holds launcher files.
        default = datalocation.CACHE
        default.mkdir()
        (default / 'launcher.json').write_text('{}', encoding='utf-8')
        (default / 'browser').mkdir()
        moved = self.base / 'moved'
        moved.mkdir()
        Store(moved).history('probe', value=1)
        (moved / 'profile.json').write_text('{}', encoding='utf-8')
        datalocation._write(datalocation.POINTER, dict(version=1, folder=str(moved), pending=None))
        with mock.patch.object(datalocation, 'ROOT', self.base):  # the default folder is inside the program
            result = datalocation.request_move(default, [])
            self.assertEqual(result['pending'], str(default.resolve()))
            self.assertEqual(datalocation.apply_pending(), default.resolve())
        self.assertEqual(datalocation.current_folder(), default.resolve())
        with Store(default).db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM history').fetchone()[0], 1)
        self.assertTrue((default / 'profile.json').exists())
        self.assertTrue((default / 'launcher.json').exists())
        self.assertFalse((moved / 'catalog.sqlite3').exists())
        self.assertFalse((moved / 'profile.json').exists())

    def test_request_default(self):
        # Away from the default: records a move back for the next start, copies nothing.
        moved = self.base / 'moved'
        moved.mkdir()
        datalocation._write(self.p, dict(version=1, folder=str(moved), pending=None, lastError='old'))
        result = datalocation.request_default([], self.p, self.d)
        self.assertEqual(result, dict(pending=str(self.d.resolve()), restartRequired=True))
        self.assertEqual(self.pointer()['folder'], str(moved))
        self.assertIsNone(self.pointer()['lastError'])
        self.assertFalse(self.d.exists())
        # Already at the default: only a waiting move is dropped.
        datalocation._write(self.p, dict(version=1, folder=None, pending=str(self.t), lastError='old'))
        self.assertEqual(datalocation.request_default([], self.p, self.d), dict(pending=None, restartRequired=False))
        self.assertIsNone(datalocation.pending(self.p))
        self.assertIsNone(datalocation.last_error(self.p))
        self.assertEqual(list(self.t.iterdir()), [])

    def test_move_back_to_default_refuses_owned_files(self):
        default = datalocation.CACHE
        default.mkdir()
        (default / 'profile.json').write_text('{}', encoding='utf-8')
        moved = self.base / 'moved'
        moved.mkdir()
        Store(moved)
        datalocation._write(datalocation.POINTER, dict(version=1, folder=str(moved), pending=None))
        with mock.patch.object(datalocation, 'ROOT', self.base):
            with self.assertRaises(ValueError):
                datalocation.request_move(default, [])
            (default / 'profile.json').unlink()
            (default / 'catalog.sqlite3').write_bytes(b'')
            with self.assertRaises(ValueError):
                datalocation.request_move(default, [])
        self.assertIsNone(datalocation.pending())

    def test_move_back_to_default_refuses_a_file(self):
        default = datalocation.CACHE
        default.write_text('not a folder', encoding='utf-8')
        moved = self.base / 'moved'
        moved.mkdir()
        Store(moved)
        datalocation._write(datalocation.POINTER, dict(version=1, folder=str(moved), pending=None))
        with mock.patch.object(datalocation, 'ROOT', self.base):
            with self.assertRaises(ValueError) as caught:
                datalocation.request_move(default, [])
        self.assertEqual(str(caught.exception), 'На мястото на папката има файл.')
        self.assertEqual(default.read_text(encoding='utf-8'), 'not a folder')

    def test_rejects_missing_and_existing_catalog(self):
        with self.assertRaises(ValueError):
            datalocation.check_target(self.base / 'nope', [])
        (self.t / 'catalog.sqlite3').write_bytes(b'')
        with self.assertRaises(ValueError):
            datalocation.check_target(self.t, [])


if __name__ == '__main__':
    unittest.main()
