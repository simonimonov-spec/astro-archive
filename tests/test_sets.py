import io, tempfile, threading, unittest, zipfile
from pathlib import Path
from unittest import mock
from astropy.io import fits
from .support import Site, frame, package, sets

GO, quiet = threading.Event(), lambda *_: None


class SetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)
        self.target = self.folder / 'All Bulgaria 2027-01' / 'ps1-1_XY37_p11'

    def tearDown(self):
        self.temp.cleanup()

    def get(self, body):
        return sets.download(Site({'a': (body, False)}), '/ImageSets/a.zip', self.target, self.folder / 'cache', GO, quiet)

    def test_a_set_arrives_whole(self):
        seen = self.get(package())
        self.assertEqual((len(seen), seen[0]['telescope'], seen[0]['time']), (4, 'PS1', '2025-11-23T12:07:27'))
        self.assertEqual(len(sets.frames(self.target)), 4)
        self.assertEqual(list((self.folder / 'cache').iterdir()), [])

    def test_nothing_is_left_after_a_bad_package(self):
        cut = io.BytesIO()
        with zipfile.ZipFile(cut, 'w') as archive:
            archive.writestr('a/cut.fits', frame()[:4000])
        climbing = io.BytesIO()
        with zipfile.ZipFile(climbing, 'w') as archive:
            archive.writestr('../out.fits', frame())
        for body in (b'<html>Not a package</html>', package()[:-3000], cut.getvalue(), climbing.getvalue()):
            with self.assertRaises(ValueError):
                self.get(body)
            self.assertFalse(self.target.exists())
            self.assertEqual([p for p in self.folder.rglob('*') if p.is_file()], [])

    def test_an_existing_folder_is_not_touched(self):
        self.target.mkdir(parents=True)
        (self.target / 'mine.txt').write_text('x')
        with self.assertRaises(ValueError):
            self.get(package())
        self.assertEqual([p.name for p in self.target.iterdir()], ['mine.txt'])

    def test_compress_and_back(self):
        self.get(package())
        before = {p.name: p.read_bytes() for p in sets.frames(self.target)}
        made = sets.pack(self.target, GO)
        self.assertFalse(self.target.exists())
        sets.unpack(made, self.target, GO)
        self.assertEqual({p.name: p.read_bytes() for p in sets.frames(self.target)}, before)

    def test_frames_that_the_program_has_compressed(self):
        self.get(package())
        whole = {p.name: fits.getdata(p, memmap=False) for p in sets.frames(self.target)}
        told = [sets.seen(p) for p in sets.frames(self.target)]
        for path in sets.frames(self.target)[1:]:
            fits.HDUList([fits.PrimaryHDU(), fits.CompImageHDU(fits.getdata(path, memmap=False), fits.getheader(path))]).writeto(path.with_name(path.name + '.fz'))
            path.unlink()
        left = sorted(p.name for p in self.target.iterdir())
        ready = sets.plain(self.target, self.folder / 'Frames')
        self.assertEqual([p.name for p in ready], sorted(whole))
        self.assertEqual([sets.seen(p) for p in ready], told)
        self.assertTrue(all((fits.getdata(p, memmap=False) == whole[p.name]).all() for p in ready))
        self.assertEqual(sorted(p.name for p in self.target.iterdir()), left)

    def test_frames_stay_when_the_check_fails(self):
        self.get(package())
        with mock.patch.object(sets, '_digest', side_effect=range(99)), self.assertRaises(ValueError):
            sets.pack(self.target, GO)
        self.assertEqual(len(sets.frames(self.target)), 4)
        self.assertEqual([p.name for p in self.target.parent.iterdir()], [self.target.name])

    def test_names_for_windows(self):
        self.assertEqual(sets.folder_name('a/b:c*? '), 'a_b_c__')
        self.assertEqual(sets.folder_name('CON'), '_CON')
        self.assertEqual(sets.folder_name('...'), '_')
