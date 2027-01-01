"""Run: .runtime/python/python.exe -B -m unittest discover -s Plugins/shared-archives/tests -t Plugins/shared-archives"""
import base64, json, os, sys, tempfile, threading, time, unittest
from pathlib import Path


class NoWindow:
    """Sharing must work on a computer without a window: any use of PySide6 is a failure."""
    def find_spec(self, name, path=None, target=None):
        if name.split('.')[0] in ('PySide6', 'shiboken6'):
            raise ImportError('no window here: ' + name)


sys.meta_path.insert(0, NoWindow())
import numpy as np
from astropy.io import fits
from tests.support import NAME, Program, frame, join, until


class Two(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(prefix='sharing-', ignore_cleanup_errors=True)
        work = Path(cls.folder.name).resolve()
        cls.host, cls.guest = Program(work / 'host', archive=True), Program(work / 'guest')
        cls.host.add(*range(6))
        cls.code = join(cls.host, cls.guest)
        cls.archive = cls.guest.foreign()[0]['id']

    @classmethod
    def tearDownClass(cls):
        cls.guest.close(), cls.host.close()
        cls.folder.cleanup()

    def rows(self):
        return self.guest.catalog.query(dict(archive=self.archive))

    def test_1_records_come_without_files(self):
        self.assertEqual(len(self.rows()), 6)
        self.assertEqual(self.guest.catalog.foreign.used(), (0, 0))
        self.assertEqual({r['meta']['object'] for r in self.rows()}, {'M 45'})
        until(lambda: 'ms' in self.guest.panel()['sources']['items'][0]['status'])

    def test_2_a_frame_is_the_same_file(self):
        row = self.rows()[0]
        there = self.host.catalog.query(dict(archive='frames'))[0]
        self.assertEqual(self.guest.catalog.path(row['id']).read_bytes(), self.host.catalog.path(there['id']).read_bytes())

    def test_2a_a_small_copy_comes_first(self):
        foreign, plugin = self.guest.catalog.foreign, self.guest.plugin
        row = next(r for r in self.rows() if not foreign.here(r))
        plugin.pace.clear()  # on this computer the file itself is as quick
        small = self.guest.catalog.glance(row['id'])
        whole = next(r for r in self.host.catalog.query() if r['relative'] == row['relative'])
        with fits.open(small) as a, fits.open(self.host.catalog.path(whole['id'])) as b:
            self.assertEqual((a[0].data.shape, a[0].header['OBJECT']), ((300, 450), 'M 45'))
            mean = b[0].data.astype(float).reshape(300, 2, 450, 2).mean((1, 3))
            noise = 8 / 2  # of frame(), in the mean of 4 pixels
            self.assertLessEqual(abs(a[0].data - mean).max(), noise / 4 + .5)  # whole numbers, and then steps of at most half the noise
            for found in (np.min, np.median, np.max):  # the brightness is of its own pixels
                self.assertAlmostEqual(found(a[1].data), found(b[0].data), delta=.5)
        small.unlink()
        self.assertFalse(foreign.here(row))
        real, asked = plugin.request, []
        def older(do, *a, **k):
            asked.append(do)
            raise type(plugin).glance.__globals__['Trouble']('Непозната заявка.', 'protocol')
        plugin.request = older
        try:
            self.assertIsNone(self.guest.catalog.glance(row['id']))
            self.assertIsNone(self.guest.catalog.glance(row['id']))
            self.assertEqual(asked, ['glance'])  # a plugin that does not know it is not asked every time
            plugin.plain.clear()
            plugin.pace[next(iter(plugin.sources))] = 1e9
            self.assertIsNone(self.guest.catalog.glance(row['id']))
            self.assertEqual(asked, ['glance'])  # nor on a quick line
        finally:
            plugin.request = real
            plugin.pace.clear()
        self.assertEqual(list((foreign.home / 'Glance').iterdir()), [])

    def test_3_quality_of_all(self):
        app = self.guest.app
        result = app.wait_task(app.start_analysis(dict(ids=[r['id'] for r in self.rows()])))
        self.assertEqual([bool(f.get('error')) or f['stars'] < 10 for f in result['frames']], [False] * 6)

    def test_4_a_new_frame_shows_up(self):
        self.host.add(10)
        self.host.plugin.host_wake.set()
        until(lambda: self.host.plugin.shared['frames'][0] == next(a for a in self.host.app.plugins.archive_services.share(NAME, 'share-list', {})['archives'])['revision'], 40)
        self.guest.app.wait_task(self.guest.app.start_index(self.archive))
        self.assertEqual(len(self.rows()), 7)

    def test_5_writing_is_only_by_permission(self):
        new = Path(self.folder.name) / 'mine.fit'
        frame(new, 20)
        def send():
            return self.guest.catalog.import_files([new], threading.Event(), lambda *a: None, forced_archive=self.archive)
        with self.assertRaises(OSError):
            send()
        self.host.press('writable', True)
        self.guest.app.wait_task(self.guest.app.start_index(self.archive))
        before = len(self.host.catalog.query())
        report = send()
        self.assertEqual((report['errors'], len(self.host.catalog.query())), ([], before + 1))
        self.assertTrue(new.is_file())
        again = send()
        self.assertEqual((len(again['duplicates']), len(self.host.catalog.query())), (1, before + 1))
        # The guest believes it may, the host does not allow it: the host decides.
        self.host.press('writable', False)
        frame(Path(self.folder.name) / 'other.fit', 21)
        report = self.guest.catalog.import_files([Path(self.folder.name) / 'other.fit'], threading.Event(), lambda *a: None, forced_archive=self.archive)
        self.assertEqual((len(report['errors']), len(self.host.catalog.query())), (1, before + 1))

    def test_6_a_code_works_once(self):
        self.guest.app.plugins.input(NAME, 'panel', 'connect', dict(code=self.code))
        until(lambda: 'Поискай нов' in self.guest.panel()['note']['value'])

    def test_7_nothing_secret_lies_open(self):
        storage = self.host.app.plugins.settings_path(NAME).parent
        saved = json.loads((storage / 'identity.json').read_text(encoding='utf-8'))
        key = self.host.plugin.engine  # the key itself never leaves the library after the start
        self.assertFalse(hasattr(key, 'key'))
        self.assertTrue(saved['key'].startswith('01000000d08c9ddf'))  # a DPAPI blob
        everything = ''.join(p.read_text(encoding='utf-8', errors='replace') for p in storage.rglob('*.json'))
        self.assertNotIn(self.code, everything)

    def test_8_away_and_back(self):
        self.host.press('on', False)
        until(lambda: not self.host.plugin.hosting)
        missing = next(r for r in reversed(self.rows()) if not self.guest.catalog.foreign.here(r)) if any(not self.guest.catalog.foreign.here(r) for r in self.rows()) else None
        begun = time.monotonic()
        state = self.guest.app.wait_task(self.guest.app.start_index(self.archive))
        self.assertTrue(state['unavailable'])
        self.assertEqual(self.guest.catalog.index_status(self.archive)['state'], 'unavailable')
        self.assertGreaterEqual(len(self.rows()), 7)
        if missing:
            for _ in range(20):
                with self.assertRaises(OSError):
                    self.guest.catalog.path(missing['id'])
        self.assertLess(time.monotonic() - begun, 20)
        self.assertEqual(self.guest.panel()['sources']['items'][0]['status'], 'няма връзка')
        self.host.press('on', True)
        until(lambda: self.host.plugin.shared)
        self.guest.press('look') if 'look' in self.guest.panel() else self.guest.plugin.look_now({})
        until(lambda: 'ms' in self.guest.panel()['sources']['items'][0]['status'])
        status = self.guest.catalog.index_status(self.archive)
        self.assertEqual((status['state'], status['complete']), ('completed', True))  # with nothing new there, too

    def test_8b_an_odd_answer_breaks_nothing(self):
        plugin, ident = self.guest.plugin, next(iter(self.guest.plugin.sources))
        real, count = plugin.request, len(self.rows())
        odd = [dict(), dict(name='x' * 5000, archives='no', writable=1, ms='fast'), dict(name=7, archives=[7, {}, dict(id='frames', name='y' * 5000, kind=[], revision=None, files='many', bytes=-1, packed='1')]),
               dict(name='Друг', archives=[dict(id=f'a{n}', name='n', kind='frames', revision='r', files=1, bytes=1, packed=10**12) for n in range(500)])]
        try:
            for answer in odd:
                plugin.request = lambda do, *a, answer=answer, **k: dict(answer) if do == 'hello' else real(do, *a, **k)
                try:
                    plugin.look(ident)
                except OSError:
                    pass
                self.assertEqual(len(self.guest.panel()['sources']['items']), 1)
                self.assertEqual(len(self.rows()), count)
                self.assertLess(len(self.guest.foreign()), 60)
        finally:
            plugin.request = real
        plugin.look(ident)
        for archive in self.guest.foreign():  # what the odd answers added
            if archive['id'] != self.archive:
                self.guest.app.plugins.archive_services.share(NAME, 'share-detach', dict(id=archive['id']))

    def test_8c_a_lost_catalogue_comes_again(self):
        count = len(self.rows())
        with self.guest.catalog.store.db() as db:
            db.execute('DELETE FROM files WHERE archive=?', (self.archive,))
            db.execute('DELETE FROM archive_index WHERE archive=?', (self.archive,))
        self.guest.catalog.scan_states.pop(self.archive)  # as after a restart
        self.guest.plugin.look(next(iter(self.guest.plugin.sources)))
        self.assertEqual(len(self.rows()), count)

    def test_8d_the_other_side_always_gets_an_answer(self):
        """Whatever goes wrong while a file is added here, the sender hears it at once."""
        host, archives = self.host.plugin, self.host.plugin.ctx.archives
        self.host.press('writable', True)
        self.guest.plugin.look(next(iter(self.guest.plugin.sources)))
        frame(Path(self.folder.name) / 'third.fit', 33)
        def broken(action, p=None):
            if action == 'share-ingest':
                raise RuntimeError('нещо неочаквано')
            return archives(action, p)
        host.ctx.archives = broken
        try:
            begun = time.monotonic()
            report = self.guest.catalog.import_files([Path(self.folder.name) / 'third.fit'], threading.Event(), lambda *a: None, forced_archive=self.archive)
        finally:
            host.ctx.archives = archives
            self.host.press('writable', False)
        self.assertEqual(len(report['errors']), 1)
        self.assertLess(time.monotonic() - begun, 10)
        left = host.folder / 'Incoming'
        self.assertEqual(list(left.iterdir()), [])
        for name, days in (('old', 9), ('new', 1)):  # an upload that never ended, and one that may still go on
            (left / name).mkdir()
            (left / name / 'x.part').write_bytes(b'1')
            os.utime(left / name / 'x.part', (time.time() - days * 86400,) * 2)
        host.tidy()
        self.assertEqual([p.name for p in left.iterdir()], ['new'])

    def test_8a_a_code_leads_where_it_listens(self):
        """The network was changed a moment ago: no code, or one with the new address; never one with the old."""
        net = sys.modules[type(self.host.plugin).__module__].net
        real, net.networks = net.networks, lambda: [('home', '127.0.0.2'), ('here', '127.0.0.1')]
        self.host.plugin.draw()
        try:
            for kind, ip in [('home', '127.0.0.2'), ('here', '127.0.0.1')] * 3:
                self.host.press('via', f'{kind} {ip}')
                for _ in range(400):
                    try:
                        code = self.host.plugin.invite({})['uiActions'][0]['text']
                    except (ValueError, OSError):
                        time.sleep(.005)
                        continue
                    self.assertEqual('.'.join(map(str, base64.urlsafe_b64decode(code[4:12])[:4])), ip)
                    if self.host.plugin.hosting.startswith(ip):
                        break
                else:
                    self.fail('no code came')
        finally:
            net.networks = real
        self.guest.plugin.look_now({})

    def test_8_the_disks_of_the_copies(self):
        from Backend.Archive import foreign
        here, disk = self.guest.catalog.foreign, Path(self.folder.name) / 'X'
        disk.mkdir()
        drives, place = foreign.drives, foreign.Foreign.folder_of
        foreign.drives = lambda: {'X:': 10**12}
        foreign.Foreign.folder_of = lambda self, drive: disk / foreign.TEMP if drive else place(self, drive)
        try:
            self.guest.press('disk-0', '50')
            self.assertEqual((here.disks, [o['value'] for o in self.guest.panel()['add']['options']]), ([('', 50 * 10**9)], ['', 'X:']))
            self.guest.press('add', 'X:')
            self.assertEqual(here.disks, [('', 50 * 10**9), ('X:', 100 * 10**9)])
            self.assertNotIn('add', self.guest.panel())
            self.guest.press('down-0')
            self.assertEqual(here.disks, [('X:', 100 * 10**9), ('', 50 * 10**9)])
            self.assertTrue(self.guest.panel()['up-0']['disabled'] and self.guest.panel()['down-1']['disabled'])
            self.guest.catalog.foreign.clear([r['id'] for r in self.rows()])
            self.assertTrue(self.guest.catalog.path(self.rows()[0]['id']).is_relative_to(disk))
            self.assertEqual(self.guest.plugin.ctx.settings()['disks'], [['X:', 100], ['', 50]])
            self.guest.press('off-0')
            self.assertEqual((here.disks, [*disk.iterdir()]), ([('', 50 * 10**9)], []))
            self.guest.press('together', True)
            self.assertEqual(self.guest.catalog.joint.names()[self.archive], self.host.plugin.options['name'])
            self.assertTrue(self.guest.catalog.joint.on)
            self.guest.press('together', False)
            self.assertFalse(self.guest.catalog.joint.on)
        finally:
            foreign.drives, foreign.Foreign.folder_of = drives, place

    def test_8_saved_settings(self):
        clean = sys.modules[type(self.guest.plugin).__module__].clean
        self.assertEqual(clean(dict(room=50))['disks'], [['', 50]])  # from V-3.0
        self.assertEqual(clean({})['disks'], [['', 20]])
        self.assertEqual(clean(dict(disks=[['D:', 200], ['', 7], ['../x', 20], 5]))['disks'], [['D:', 200], ['', 20]])
        self.assertFalse(clean({})['together'])

    def test_9_removed_by_the_owner(self):
        ident = self.host.panel()['allowed']['items'][0]['id']
        self.host.press('allowed', item=ident)
        self.guest.catalog.foreign.keep_on([('', 0)])
        self.guest.catalog.foreign.keep_on([('', 10**9)])
        with self.assertRaises(OSError):
            self.guest.catalog.path(self.rows()[0]['id'])
        source = self.guest.panel()['sources']['items'][0]['id']
        self.guest.press('sources', item=source)
        self.assertEqual((self.guest.foreign(), self.rows()), ([], []))
        self.assertGreaterEqual(len(self.host.catalog.query()), 7)
        self.assertFalse(any(m.startswith('PySide6') for m in sys.modules))


if __name__ == '__main__':
    unittest.main()
