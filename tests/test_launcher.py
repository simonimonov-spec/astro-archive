"""Installation isolation and launcher handshake boundaries."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from Bridge.Desktop.identity import installation_id, matches, signal_ready, window_title
from Bridge.Desktop.single_instance import mutex_name
from Bridge.Desktop.dialogs import native_dialog

ROOT = Path(__file__).resolve().parents[1]


class LauncherIsolationTests(unittest.TestCase):
    def test_copies_do_not_share_identity_mutex_or_window(self):
        first, second = ROOT / 'copy-a', ROOT / 'copy-b'
        self.assertNotEqual(installation_id(first), installation_id(second))
        self.assertNotEqual(mutex_name(first), mutex_name(second))
        self.assertNotEqual(window_title(first), window_title(second))
        self.assertTrue(matches({'installation': installation_id(first)}, first))
        self.assertFalse(matches({'installation': installation_id(first)}, second))
        self.assertFalse(matches({'app': 'Astro Archive'}, first))
        self.assertFalse(matches(None, first))

    def test_canonical_paths_are_same_copy(self):
        self.assertEqual(installation_id(ROOT), installation_id(ROOT / 'Bridge' / '..'))

    def test_ready_file_is_limited_to_own_cache(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as temp:
            root = Path(temp)
            folder = root / 'Backend' / 'Cache' / 'data'
            folder.mkdir(parents=True)
            ready = folder / 'launcher-ready-test.json'
            with patch.dict(os.environ, {'ASTRO_ARCHIVE_READY': str(ready)}):
                signal_ready(root)
                self.assertNotIn('ASTRO_ARCHIVE_READY', os.environ)
            self.assertEqual(json.loads(ready.read_text()), {'ready': True})
            for invalid in (root / 'launcher-ready-test.json', folder / 'profile.json'):
                with self.subTest(path=invalid), patch.dict(os.environ, {'ASTRO_ARCHIVE_READY': str(invalid)}):
                    with self.assertRaises(ValueError):
                        signal_ready(root)
                self.assertFalse(invalid.exists())

    def test_direct_developer_start_needs_no_handshake(self):
        with patch.dict(os.environ, {}, clear=True):
            signal_ready(ROOT)

    def dialog_process(self, returncode, stdout):
        process = SimpleNamespace(returncode=returncode, communicate=lambda text: (setattr(process, 'sent', text), (stdout, ''))[1])
        return process

    def test_native_dialog_preserves_unicode_paths_and_multiple_files(self):
        expected = ['D:/Снимки/кадър 1.fits', 'D:/Снимки/кадър 2.fits']
        process = self.dialog_process(0, json.dumps({'value': expected}))
        with patch('Bridge.Desktop.dialogs.subprocess.Popen', return_value=process) as popen:
            self.assertEqual(native_dialog(ROOT / 'AstroArchive.exe', 'files', {'title': 'Избери кадри'}), expected)
        self.assertEqual(popen.call_args[0][0], [str(ROOT / 'AstroArchive.exe'), '--native-dialog'])
        self.assertEqual(json.loads(process.sent)['options']['title'], 'Избери кадри')

    def test_native_dialog_cancellation_and_errors(self):
        with patch('Bridge.Desktop.dialogs.subprocess.Popen', return_value=self.dialog_process(0, '{"value":[]}')):
            self.assertEqual(native_dialog(ROOT / 'AstroArchive.exe', 'files', {}), [])
        with patch('Bridge.Desktop.dialogs.subprocess.Popen', return_value=self.dialog_process(1, '{"error":"failed"}')):
            with self.assertRaisesRegex(RuntimeError, 'failed'):
                native_dialog(ROOT / 'AstroArchive.exe', 'file', {})
        # Cancelled from Astro Archive: the helper is terminated and prints nothing.
        with patch('Bridge.Desktop.dialogs.subprocess.Popen', return_value=self.dialog_process(1, '')):
            self.assertEqual(native_dialog(ROOT / 'AstroArchive.exe', 'folder', {}), '')

    def test_dialog_events_focus_and_cancel(self):
        from Bridge.Desktop.dialogs import Dialogs
        from Backend.Foundation.runtime import Events
        events = Events()
        release = __import__('threading').Event()
        killed = []
        def fake(executable, kind, options, started=None):
            started(SimpleNamespace(terminate=lambda: (killed.append(True), release.set())))
            release.wait(5)
            self.assertEqual(options['owner'], ' · 12345678')
            return ''
        with patch('Bridge.Desktop.dialogs.native_dialog', side_effect=fake), patch('Bridge.Desktop.dialogs.os.name', 'nt'):
            dialogs = Dialogs(events, ' · 12345678')
            waiter = __import__('threading').Thread(target=lambda: self.assertEqual(dialogs.choose('folder', title='Папка'), ''))
            waiter.start()
            for _ in range(100):
                if dialogs.current: break
                __import__('time').sleep(.02)
            self.assertEqual(dialogs.cancel(), {'cancelled': True})
            waiter.join(5)
        names = [e['name'] for e in events.since(0)]
        self.assertEqual((names, killed), (['dialog.opened', 'dialog.closed'], [True]))
        self.assertEqual(dialogs.cancel(), {'cancelled': False})

class StartupLanguageTests(unittest.TestCase):
    """start.pyw reads the language from the database folder named by the pointer."""
    def setUp(self):
        import importlib.machinery, importlib.util
        loader = importlib.machinery.SourceFileLoader('astro_start', str(ROOT / 'start.pyw'))
        spec = importlib.util.spec_from_loader('astro_start', loader)
        self.start = importlib.util.module_from_spec(spec)
        loader.exec_module(self.start)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.default = self.root / 'Backend' / 'Cache' / 'data'
        self.default.mkdir(parents=True)
        self.pointer = self.root / 'Backend' / 'Cache' / 'data-location.json'

    def profile(self, folder, language):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'profile.json').write_text(json.dumps({'preferences': {'languageId': language}}), encoding='utf-8')

    def test_start_language_follows_pointer(self):
        self.profile(self.default, 'de')
        self.assertEqual(self.start.startup_language(self.root), 'de')
        moved = self.root / 'elsewhere'
        self.profile(moved, 'bg')
        self.pointer.write_text(json.dumps({'version': 1, 'folder': str(moved), 'pending': None}), encoding='utf-8')
        self.assertEqual(self.start.startup_language(self.root), 'bg')

    def test_start_language_falls_back_to_default_folder(self):
        self.profile(self.default, 'de')
        for broken in ('{', json.dumps({'folder': str(self.root / 'missing')}), json.dumps({'folder': 5}), json.dumps([1])):
            with self.subTest(pointer=broken):
                self.pointer.write_text(broken, encoding='utf-8')
                self.assertEqual(self.start.startup_language(self.root), 'de')
        self.pointer.unlink()
        (self.default / 'profile.json').unlink()
        self.assertEqual(self.start.startup_language(self.root), 'en')

    def test_launcher_reads_pointer(self):
        source = (ROOT / 'Tools' / 'Launcher' / 'Launcher.cs').read_text(encoding='utf-8')
        self.assertIn('"data-location.json"', source)
        self.assertIn('ReadLanguage(ProfilePath(InstallationRoot))', source)
        self.assertIn('TestProfilePath()', source)


if __name__ == '__main__':
    unittest.main()
