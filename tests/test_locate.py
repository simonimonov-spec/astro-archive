"""Self-healing of archive records whose file has moved or vanished.

Every file here lives in a temp folder; no test can reach the real data folder."""
import json
import os
import shutil
import tempfile
import threading
import unittest
from unittest import mock
from pathlib import Path, PureWindowsPath

from Backend.Archive import archives
from Backend.Fits.images import metadata
from Backend.Foundation.branding import companion as companion_path, marker as archive_marker
from Backend.Foundation.runtime import Events, Settings, Store, digest
from tests.test_archive_database import write_fits
from tests.test_custom_archives import isolate


def missing_drive():
    for letter in 'QRSTUVWXYZ':
        if not os.path.isdir(letter + ':\\'):
            return letter + ':\\'
    return None


class LocateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        isolate(self, self.tmp)
        self.store = Store(self.tmp / 'state')
        self.settings = Settings(self.store)
        self.root = self.tmp / 'arch'
        self.root.mkdir()
        self.settings.value['archives'] = [
            archives.normalize(dict(id='f1', name='F', type='frames', path=str(self.root))),
            archives.normalize(dict(id='r1', name='R', type='frames', storage='reference', path='')),
        ]
        # Like an archive saved from Settings: it has an identity and a marker in its folder.
        self.with_identity()
        from Backend.Archive.catalog import Catalog
        self.catalog = Catalog(self.store, self.settings, Events())
        self.source = self.tmp / 'src'

    def legacy(self):
        """An old archive saved before identities existed: no identity, no marker."""
        self.settings.value['archives'][0]['identity'] = None
        archive_marker(self.root, 'archive').unlink()

    # helpers
    def add(self, relative, **kw):
        path = write_fits(self.root / relative, **kw)
        return self.catalog.put('f1', path, metadata(path), fingerprint=digest(path))

    def scan(self, archive='f1'):
        return self.catalog.scan(archive, threading.Event(), lambda *a: None)

    def row(self, ident):
        with self.store.db() as db:
            row = dict(db.execute('SELECT * FROM files WHERE id=?', (ident,)).fetchone())
        row['meta'] = json.loads(row['meta'])
        return row

    def count(self, archive, deleted=0):
        with self.store.db() as db:
            return db.execute('SELECT COUNT(*) FROM files WHERE archive=? AND deleted=?', (archive, deleted)).fetchone()[0]

    def reference(self, path):
        result = self.catalog.import_files([str(path)], threading.Event(), lambda *a: None, forced_archive='r1')
        self.assertEqual(result['errors'], [])
        return result['imported'][0]

    # folder archives
    def test_moved_file_is_moved_back(self):
        ident = self.add('S50/M31/a.fits')
        original = self.root / 'S50/M31/a.fits'
        side = companion_path(original)
        side.write_text('{"tag": "x"}', encoding='utf-8')
        value = digest(original)
        moved = self.root / 'Other' / 'a.fits'
        moved.parent.mkdir()
        os.rename(original, moved)
        os.rename(side, companion_path(moved))
        result = self.scan()
        self.assertTrue(original.is_file())
        self.assertEqual(digest(original), value)
        self.assertTrue(side.is_file())
        self.assertFalse(moved.exists())
        self.assertFalse(companion_path(moved).exists())
        record = self.row(ident)
        self.assertEqual((record['relative'], record['deleted']), ('S50/M31/a.fits', 0))
        self.assertEqual(self.count('f1'), 1)
        self.assertEqual(result['healed']['restored'], 1)

    def test_moved_back_target_taken_updates_path(self):
        from Backend.Archive import locate
        ident = self.add('A/a.fits')
        original = self.root / 'A/a.fits'
        moved = self.root / 'B' / 'a.fits'
        moved.parent.mkdir()
        os.rename(original, moved)
        write_fits(original, obj='M42')
        other = digest(original)
        with self.store.db() as db:
            row = dict(db.execute('SELECT id,relative,size,fingerprint,meta FROM files WHERE id=?', (ident,)).fetchone())
        outcome = locate.heal(self.catalog, 'f1', [row], {'B/a.fits': moved}, threading.Event())
        self.assertEqual((outcome['restored'], outcome['updated'], outcome['removed']), (0, 1, 0))
        self.assertEqual(digest(original), other)  # never overwritten
        self.assertTrue(moved.is_file())
        self.assertEqual(self.row(ident)['relative'], 'B/a.fits')
        self.assertEqual(self.catalog.path(ident), moved.resolve())

    def test_missing_file_record_removed(self):
        ident = self.add('A/a.fits')
        keep = self.add('A/b.fits', obj='M42')
        (self.root / 'A/a.fits').unlink()
        result = self.scan()
        self.assertEqual(self.row(ident)['deleted'], 1)
        self.assertEqual(self.row(keep)['deleted'], 0)
        self.assertEqual(result['healed']['removed'], 1)
        with self.assertRaises(FileNotFoundError):
            self.catalog.record(ident)

    def test_unavailable_root_deletes_nothing(self):
        self.add('A/a.fits')
        self.add('A/b.fits', obj='M42')
        self.scan()
        os.rename(self.root, self.tmp / 'arch-gone')
        result = self.scan()
        self.assertTrue(result['unavailable'])
        self.assertEqual(self.catalog.index_status('f1')['state'], 'unavailable')
        self.assertEqual(self.count('f1'), 2)
        self.assertEqual(self.count('f1', deleted=1), 0)
        self.assertTrue((self.tmp / 'arch-gone' / 'A' / 'a.fits').is_file())

    def test_path_heals_on_access(self):
        ident = self.add('A/a.fits')
        original = self.root / 'A/a.fits'
        value = digest(original)
        moved = self.root / 'C' / 'renamed.fits'
        moved.parent.mkdir()
        os.rename(original, moved)
        path = self.catalog.path(ident)
        self.assertTrue(path.is_file())
        self.assertEqual(digest(path), value)
        self.assertEqual(self.row(ident)['deleted'], 0)

    def test_path_unavailable_archive_raises(self):
        ident = self.add('A/a.fits')
        os.rename(self.root, self.tmp / 'arch-gone')
        with self.assertRaisesRegex(FileNotFoundError, 'Архивът не е достъпен'):
            self.catalog.path(ident)
        self.assertEqual(self.row(ident)['deleted'], 0)

    def test_path_missing_file_raises_and_keeps_record(self):
        ident = self.add('A/a.fits')
        (self.root / 'A/a.fits').unlink()
        with self.assertRaises(FileNotFoundError):
            self.catalog.path(ident)
        self.assertEqual(self.row(ident)['deleted'], 0)  # removal is left to scan()

    # review round 1
    def with_identity(self):
        self.settings.value['archives'][0]['identity'] = 'abc123'
        archive_marker(self.root, 'archive').write_text('{"id": "abc123", "version": 1}', encoding='utf-8')

    def test_empty_root_with_identity_is_unavailable(self):
        self.add('A/a.fits')
        self.add('A/b.fits', obj='M42')
        self.assertFalse(self.scan().get('unavailable'))
        # An empty mount point: the folder exists but holds neither files nor the marker.
        shutil.rmtree(self.root)
        self.root.mkdir()
        result = self.scan()
        self.assertTrue(result['unavailable'])
        self.assertEqual(self.catalog.index_status('f1')['state'], 'unavailable')
        self.assertEqual((self.count('f1'), self.count('f1', deleted=1)), (2, 0))

    def test_other_disk_without_marker_is_unavailable(self):
        ident = self.add('A/a.fits')
        archive_marker(self.root, 'archive').unlink()
        (self.root / 'A/a.fits').unlink()
        write_fits(self.root / 'Other' / 'x.fits')
        self.assertTrue(self.scan()['unavailable'])
        self.assertEqual(self.row(ident)['deleted'], 0)
        with self.assertRaisesRegex(FileNotFoundError, 'Архивът не е достъпен'):
            self.catalog.path(ident)

    def test_empty_root_without_identity_is_unavailable(self):
        self.legacy()
        self.add('A/a.fits')
        (self.root / 'A/a.fits').unlink()
        self.assertTrue(self.scan()['unavailable'])
        self.assertEqual(self.count('f1', deleted=1), 0)

    def test_mass_loss_needs_review(self):
        idents = [self.add(f'A/f{i}.fits', exposure=10.0 + i) for i in range(12)]
        for i in range(10):
            (self.root / f'A/f{i}.fits').unlink()
        result = self.scan()
        self.assertTrue(result['needsReview'])
        state = self.catalog.index_status('f1')
        self.assertEqual((state['state'], state['lostCount'], state['activeCount']), ('needsReview', 10, 12))
        self.assertEqual(self.count('f1', deleted=1), 0)
        self.assertTrue(all(self.row(i)['deleted'] == 0 for i in idents))

    def test_unavailable_keeps_previous_totals(self):
        self.add('A/a.fits')
        self.add('A/b.fits', obj='M42')
        self.scan()
        self.assertEqual(self.catalog.index_status('f1')['totalFiles'], 2)
        os.rename(self.root, self.tmp / 'arch-gone')
        self.scan()
        state = self.catalog.index_status('f1')
        self.assertEqual((state['state'], state['totalFiles'], state['scannedFiles']), ('unavailable', 2, 2))

    def test_folder_presence_error_marks_nothing(self):
        ident = self.add('A/a.fits')
        self.add('A/b.fits', obj='M42')
        lost = str(self.root / 'A' / 'a.fits')
        real = os.lstat
        def lstat(path, *a, **k):
            if os.path.normcase(str(path)) == os.path.normcase(lost):
                raise PermissionError('denied')
            return real(path, *a, **k)
        (self.root / 'A/a.fits').unlink()
        with mock.patch('os.lstat', lstat):
            result = self.scan()
        self.assertEqual(self.row(ident)['deleted'], 0)
        self.assertTrue(result['errors'])

    def test_reference_permission_error_marks_nothing(self):
        fits = write_fits(self.source / 'a.fits')
        ident = self.reference(fits)
        fits.unlink()
        area = os.path.normcase(str(self.tmp))
        real = os.scandir
        def scandir(path='.'):
            if os.path.normcase(str(path)) == area:
                raise PermissionError('denied')
            return real(path)
        with mock.patch('os.scandir', scandir):
            result = self.scan('r1')
        self.assertEqual(self.row(ident)['deleted'], 0)
        self.assertTrue(result['errors'])

    def test_access_heal_budget_is_respected(self):
        from Backend.Archive import locate
        ident = self.add('A/a.fits')
        (self.root / 'A/a.fits').unlink()
        for i in range(25):
            write_fits(self.root / 'Other' / f'x{i}.fits')  # same size, different content
        with mock.patch.object(locate, 'digest', wraps=locate.digest) as hashed:
            with self.assertRaises(FileNotFoundError):
                self.catalog.path(ident)
        self.assertLessEqual(hashed.call_count, self.catalog.HEAL_HASHES)
        self.assertGreater(hashed.call_count, 0)
        self.assertEqual(self.row(ident)['deleted'], 0)

    def test_access_heal_time_budget(self):
        from Backend.Archive import locate
        budget = locate.Budget(seconds=2, hashes=None)
        with mock.patch.object(locate.time, 'monotonic', return_value=budget.deadline + 1):
            with self.assertRaises(locate.BudgetExhausted):
                budget.spend()

    def test_access_miss_is_cached(self):
        from Backend.Archive import locate
        ident = self.add('A/a.fits')
        (self.root / 'A/a.fits').unlink()
        with mock.patch.object(locate, 'heal', wraps=locate.heal) as heal:
            for _ in range(2):
                with self.assertRaises(FileNotFoundError):
                    self.catalog.path(ident)
        self.assertEqual(heal.call_count, 1)

    def test_deleted_row_holding_slot_is_moved_aside(self):
        from Backend.Archive import locate
        old = self.add('B/a.fits', obj='M42')
        (self.root / 'B/a.fits').unlink()
        with self.store.db() as db:
            db.execute('UPDATE files SET deleted=1 WHERE id=?', (old,))
        ident = self.add('A/a.fits')
        original = self.root / 'A/a.fits'
        moved = self.root / 'B' / 'a.fits'
        os.rename(original, moved)
        write_fits(original, obj='M33')
        with self.store.db() as db:
            row = dict(db.execute('SELECT id,relative,size,fingerprint,meta FROM files WHERE id=?', (ident,)).fetchone())
        outcome = locate.heal(self.catalog, 'f1', [row], {'B/a.fits': moved}, threading.Event())
        self.assertEqual(outcome['updated'], 1)
        self.assertEqual(self.row(ident)['relative'], 'B/a.fits')
        aside = self.row(old)
        self.assertEqual(aside['deleted'], 1)
        self.assertNotEqual(aside['relative'], 'B/a.fits')

    def test_failed_companion_move_is_reported(self):
        from Backend.Archive import locate
        ident = self.add('A/a.fits')
        original = self.root / 'A/a.fits'
        moved = self.root / 'B' / 'a.fits'
        moved.parent.mkdir()
        os.rename(original, moved)
        companion_path(moved).write_text('{}', encoding='utf-8')
        real = os.rename
        def rename(src, dst, *a, **k):
            if str(src).endswith('.json'):
                raise PermissionError('locked')
            return real(src, dst, *a, **k)
        with self.store.db() as db:
            row = dict(db.execute('SELECT id,relative,size,fingerprint,meta FROM files WHERE id=?', (ident,)).fetchone())
        with mock.patch('os.rename', rename):
            outcome = locate.heal(self.catalog, 'f1', [row], {'B/a.fits': moved}, threading.Event())
        self.assertEqual(outcome['restored'], 1)
        self.assertTrue(original.is_file())
        self.assertTrue(companion_path(moved).is_file())  # left in place, never deleted
        self.assertTrue(any('Придружаващият' in e['problem'] for e in outcome['errors']))

    def test_healed_path_stat_error_is_scan_error(self):
        from Backend.Archive import locate
        ident = self.add('A/a.fits')
        self.add('A/b.fits', obj='M42')
        (self.root / 'A/a.fits').unlink()
        fake = dict(restored=1, updated=0, removed=0, absent=[], paths={'A/a.fits': self.root / 'nope.fits'},
                    consumed=[], errors=[], exhausted=False)
        with mock.patch.object(locate, 'heal', return_value=fake):
            result = self.scan()
        self.assertTrue(any('nope.fits' in e['path'] for e in result['errors']))
        self.assertEqual(self.row(ident)['deleted'], 0)

    # review round 2
    def test_unhashable_candidate_keeps_record(self):
        from Backend.Archive import locate
        ident = self.add('A/a.fits')
        self.add('A/b.fits', obj='M42')
        (self.root / 'A/a.fits').unlink()
        candidate = write_fits(self.root / 'B' / 'x.fits')
        real = locate.digest
        def digest_or_fail(path):
            if os.path.normcase(str(path)) == os.path.normcase(str(candidate)):
                raise PermissionError('locked')
            return real(path)
        with mock.patch.object(locate, 'digest', digest_or_fail):
            result = self.scan()
        self.assertEqual(self.row(ident)['deleted'], 0)
        self.assertTrue(any('x.fits' in e['path'] for e in result['errors']))

    def test_unhashable_candidate_keeps_reference_record(self):
        from Backend.Archive import locate
        fits = write_fits(self.source / 'a.fits')
        ident = self.reference(fits)
        fits.unlink()
        candidate = write_fits(self.source / 'other.fits')
        real = locate.digest
        def digest_or_fail(path):
            if os.path.normcase(str(path)) == os.path.normcase(str(candidate)):
                raise PermissionError('locked')
            return real(path)
        with mock.patch.object(locate, 'digest', digest_or_fail):
            result = self.scan('r1')
        self.assertEqual(self.row(ident)['deleted'], 0)
        self.assertTrue(result['errors'])

    def test_legacy_mount_with_unrelated_image_is_unavailable(self):
        self.legacy()
        idents = [self.add(f'A/f{i}.fits', exposure=10.0 + i) for i in range(9)]
        shutil.rmtree(self.root / 'A')
        write_fits(self.root / 'stranger.fits', obj='NGC7000')
        result = self.scan()
        self.assertTrue(result['unavailable'])
        self.assertEqual(self.count('f1', deleted=1), 0)
        self.assertTrue(all(self.row(i)['deleted'] == 0 for i in idents))
        self.assertFalse(archive_marker(self.root, 'archive').exists())
        self.assertIsNone(self.settings.archive('f1')['identity'])

    def nine(self):
        return [self.add(f'A/f{i}.fits', exposure=10.0 + i) for i in range(9)]

    def test_legacy_stranger_file_of_other_size_is_unavailable(self):
        self.legacy()
        idents = self.nine()
        shutil.rmtree(self.root / 'A')
        stranger = self.root / 'A' / 'f0.fits'
        stranger.parent.mkdir()
        stranger.write_bytes(b'not the archived frame')
        result = self.scan()
        self.assertTrue(result['unavailable'])
        self.assertFalse(archive_marker(self.root, 'archive').exists())
        self.assertIsNone(self.settings.archive('f1')['identity'])
        self.assertTrue(all(self.row(i)['deleted'] == 0 for i in idents))

    def test_legacy_stranger_file_same_size_other_hash_is_unavailable(self):
        self.legacy()
        idents = self.nine()
        shutil.rmtree(self.root / 'A')
        write_fits(self.root / 'A' / 'f0.fits', obj='NGC7000', exposure=10.0)  # same size, other content
        self.assertEqual((self.root / 'A' / 'f0.fits').stat().st_size, self.row(idents[0])['size'])
        result = self.scan()
        self.assertTrue(result['unavailable'])
        self.assertFalse(archive_marker(self.root, 'archive').exists())
        self.assertEqual(self.count('f1', deleted=1), 0)

    def test_single_record_stranger_is_not_proof(self):
        # One record needs one proof, so only size and SHA-256 can reject the stranger:
        # its file is indexed as changed, but no marker is written and nothing is removed.
        self.legacy()
        ident = self.add('A/a.fits')
        self.add('A/b.fits', obj='M42')
        for name in ('a', 'b'):
            (self.root / f'A/{name}.fits').unlink()
        write_fits(self.root / 'A' / 'a.fits', obj='NGC7000')  # same size, other content
        self.assertEqual((self.root / 'A' / 'a.fits').stat().st_size, self.row(ident)['size'])
        result = self.scan()
        self.assertFalse(result.get('unavailable'))
        self.assertTrue(self.catalog.index_status('f1').get('unproven'))
        self.assertFalse(archive_marker(self.root, 'archive').exists())
        self.assertIsNone(self.settings.archive('f1')['identity'])
        self.assertEqual(self.count('f1', deleted=1), 0)  # b.fits is gone, but nothing proves this folder
        (self.root / 'A' / 'a.fits').unlink()
        (self.root / 'A' / 'a.fits').write_bytes(b'other size')
        self.scan()
        self.assertFalse(archive_marker(self.root, 'archive').exists())
        self.assertEqual(self.count('f1', deleted=1), 0)

    def test_hash_read_error_is_not_proof(self):
        from Backend.Archive import locate
        self.legacy()
        ident = self.add('A/a.fits')
        self.add('A/b.fits', obj='M42')
        (self.root / 'A/b.fits').unlink()
        with mock.patch.object(locate, 'digest', side_effect=PermissionError('locked')):
            self.scan()
        self.assertFalse(archive_marker(self.root, 'archive').exists())  # not proven, not adopted
        self.assertEqual(self.count('f1', deleted=1), 0)

    def test_lost_marker_with_one_of_nine_present_is_unavailable(self):
        idents = self.nine()
        archive_marker(self.root, 'archive').unlink()
        for i in range(1, 9):
            (self.root / f'A/f{i}.fits').unlink()
        result = self.scan()
        self.assertTrue(result['unavailable'])
        self.assertFalse(archive_marker(self.root, 'archive').exists())
        self.assertTrue(all(self.row(i)['deleted'] == 0 for i in idents))
        with self.assertRaisesRegex(FileNotFoundError, 'Архивът не е достъпен'):
            self.catalog.path(idents[1])

    def test_lost_marker_with_six_of_nine_present_is_adopted(self):
        idents = self.nine()
        archive_marker(self.root, 'archive').unlink()
        for i in range(6, 9):
            (self.root / f'A/f{i}.fits').unlink()
        result = self.scan()
        self.assertFalse(result.get('unavailable'))
        marker = json.loads(archive_marker(self.root, 'archive').read_text(encoding='utf-8'))
        self.assertEqual(marker['id'], 'abc123')
        self.assertEqual([self.row(i)['deleted'] for i in idents], [0] * 6 + [1] * 3)

    def test_legacy_six_of_nine_gets_identity(self):
        self.legacy()
        idents = self.nine()
        for i in range(6, 9):
            (self.root / f'A/f{i}.fits').unlink()
        result = self.scan()
        self.assertFalse(result.get('unavailable'))
        identity = self.settings.archive('f1')['identity']
        self.assertTrue(identity)
        marker = json.loads(archive_marker(self.root, 'archive').read_text(encoding='utf-8'))
        self.assertEqual(marker['id'], identity)
        saved = json.loads(self.settings.path.read_text(encoding='utf-8'))
        self.assertEqual(next(a for a in saved['archives'] if a['id'] == 'f1')['identity'], identity)
        self.assertEqual([self.row(i)['deleted'] for i in idents], [0] * 6 + [1] * 3)

    def test_legacy_one_of_three_present_is_unavailable(self):
        self.legacy()
        idents = [self.add('A/a.fits'), self.add('A/b.fits', obj='M42'), self.add('A/c.fits', obj='M33')]
        for name in ('b', 'c'):
            (self.root / f'A/{name}.fits').unlink()
        self.assertTrue(self.scan()['unavailable'])
        self.assertIsNone(self.settings.archive('f1')['identity'])
        self.assertTrue(all(self.row(i)['deleted'] == 0 for i in idents))

    def test_marker_matches_but_all_gone_needs_review(self):
        idents = [self.add('A/a.fits'), self.add('A/b.fits', obj='M42')]
        for name in ('a', 'b'):
            (self.root / f'A/{name}.fits').unlink()
        result = self.scan()
        self.assertFalse(result.get('unavailable'))
        self.assertTrue(result['needsReview'])
        self.assertEqual(self.catalog.index_status('f1')['state'], 'needsReview')
        self.assertTrue(all(self.row(i)['deleted'] == 0 for i in idents))

    def test_missing_marker_with_known_records_is_readopted(self):
        ident = self.add('A/a.fits')
        archive_marker(self.root, 'archive').unlink()
        result = self.scan()
        self.assertFalse(result.get('unavailable'))
        self.assertEqual(self.catalog.index_status('f1')['state'], 'completed')
        marker = json.loads(archive_marker(self.root, 'archive').read_text(encoding='utf-8'))
        self.assertEqual(marker['id'], 'abc123')
        self.assertEqual(self.row(ident)['deleted'], 0)

    def test_other_archive_marker_is_unavailable(self):
        ident = self.add('A/a.fits')
        archive_marker(self.root, 'archive').write_text('{"id": "someone-else", "version": 1}', encoding='utf-8')
        self.assertTrue(self.scan()['unavailable'])
        self.assertEqual(self.row(ident)['deleted'], 0)

    def test_heal_misses_are_capped(self):
        ident = self.add('A/a.fits')
        self.add('A/b.fits', obj='M42')
        (self.root / 'A/a.fits').unlink()
        limit = self.catalog.HEAL_MISS_LIMIT
        self.catalog.heal_misses.update((f'old{i}', 0.0) for i in range(limit))
        with self.assertRaises(FileNotFoundError):
            self.catalog.path(ident)
        self.assertEqual(len(self.catalog.heal_misses), limit)
        self.assertNotIn('old0', self.catalog.heal_misses)
        self.assertIn(ident, self.catalog.heal_misses)

    def test_unreadable_new_file_is_reported(self):
        from Backend.Archive import locate
        ident = self.add('A/a.fits')
        with self.store.db() as db:
            row = dict(db.execute('SELECT id,relative,size,fingerprint,meta FROM files WHERE id=?', (ident,)).fetchone())
        outcome = locate.heal(self.catalog, 'f1', [row], {'X/ghost.fits': self.root / 'X' / 'ghost.fits'}, threading.Event(), remove=False)
        self.assertTrue(any('ghost.fits' in e['path'] for e in outcome['errors']))

    # reference archives
    def test_reference_renamed_file_found(self):
        fits = write_fits(self.source / 'a.fits')
        ident = self.reference(fits)
        renamed = self.source / 'b.fits'
        os.rename(fits, renamed)
        result = self.scan('r1')
        record = self.row(ident)
        self.assertEqual(record['deleted'], 0)
        self.assertEqual(record['meta']['location'], str(renamed.resolve()))
        self.assertEqual(result['healed']['updated'], 1)
        self.assertTrue(renamed.is_file())

    def test_reference_moved_to_sibling_folder_found(self):
        fits = write_fits(self.source / 'a.fits')
        ident = self.reference(fits)
        moved = self.tmp / 'elsewhere' / 'deep' / 'a.fits'
        moved.parent.mkdir(parents=True)
        os.rename(fits, moved)
        self.assertEqual(self.catalog.path(ident), moved.resolve())
        self.assertEqual(self.row(ident)['meta']['location'], str(moved.resolve()))

    def test_reference_deleted_file_removed(self):
        fits = write_fits(self.source / 'a.fits')
        ident = self.reference(fits)
        fits.unlink()
        self.scan('r1')
        self.assertEqual(self.row(ident)['deleted'], 1)

    def test_reference_missing_folder_marks_nothing(self):
        fits = write_fits(self.source / 'a.fits')
        ident = self.reference(fits)
        shutil.rmtree(self.source)
        self.scan('r1')
        self.assertEqual(self.row(ident)['deleted'], 0)

    @unittest.skipUnless(os.name == 'nt' and missing_drive(), 'needs a free Windows drive letter')
    def test_reference_drive_missing_deletes_nothing(self):
        fits = write_fits(self.source / 'a.fits')
        ident = self.reference(fits)
        gone = os.path.join(missing_drive(), 'Astro', 'a.fits')
        with self.store.db() as db:
            db.execute("UPDATE files SET meta=json_set(meta,'$.location',?) WHERE id=?", (gone, ident))
        result = self.scan('r1')
        self.assertTrue(result['unavailable'])
        self.assertEqual(self.catalog.index_status('r1')['state'], 'unavailable')
        record = self.row(ident)
        self.assertEqual((record['deleted'], record['meta']['location']), (0, gone))
        with self.assertRaisesRegex(FileNotFoundError, 'Архивът не е достъпен'):
            self.catalog.path(ident)

    def test_search_area_is_bounded(self):
        from Backend.Archive import locate
        self.assertEqual(locate.search_area(PureWindowsPath('D:/Astro/Night/a.fits')), (PureWindowsPath('D:/Astro'), True))
        self.assertEqual(locate.search_area(PureWindowsPath('D:/Astro/a.fits')), (PureWindowsPath('D:/Astro'), True))
        self.assertEqual(locate.search_area(PureWindowsPath('D:/a.fits')), (PureWindowsPath('D:/'), False))


    # --- Final review fixes ---
    def lost_records(self, count, fingerprint):
        idents = []
        for i in range(count):
            path = write_fits(self.root / 'A' / f'f{i}.fits', exposure=10.0 + i)
            idents.append(self.catalog.put('f1', path, metadata(path), fingerprint=digest(path) if fingerprint else None))
        for i in range(count):
            (self.root / 'A' / f'f{i}.fits').unlink()
        return idents

    def test_access_without_fingerprint_never_walks(self):
        from Backend.Archive import catalog as catalog_module, locate
        idents = self.lost_records(50, fingerprint=False)
        with mock.patch.object(catalog_module, 'listing', wraps=catalog_module.listing) as walked, \
                mock.patch.object(locate, '_known_present', wraps=locate._known_present) as swept:
            for ident in idents:
                with self.assertRaises(FileNotFoundError):
                    self.catalog.path(ident)
        self.assertEqual((walked.call_count, swept.call_count), (0, 0))
        self.assertEqual(self.count('f1'), 50)

    def test_access_failed_heal_rests_the_archive(self):
        from Backend.Archive import catalog as catalog_module, locate
        first, second = self.lost_records(2, fingerprint=True)
        with mock.patch.object(catalog_module, 'listing', wraps=catalog_module.listing) as walked, \
                mock.patch.object(locate, '_known_present', wraps=locate._known_present) as swept:
            for ident in (first, second):
                with self.assertRaises(FileNotFoundError):
                    self.catalog.path(ident)
        self.assertEqual((walked.call_count, swept.call_count), (1, 0))
        self.assertEqual(self.count('f1'), 2)
        # After the rest a missing file is looked for again.
        self.catalog.heal_cooldowns['f1'] -= self.catalog.HEAL_COOLDOWN_SECONDS + 1
        with mock.patch.object(catalog_module, 'listing', wraps=catalog_module.listing) as walked:
            with self.assertRaises(FileNotFoundError):
                self.catalog.path(second)
        self.assertEqual(walked.call_count, 1)

    def test_search_area_never_reaches_home(self):
        from Backend.Archive import locate
        home = PureWindowsPath('E:/Home/me')
        with mock.patch.object(locate, '_home', return_value=home):
            self.assertEqual(locate.search_area(PureWindowsPath('E:/Home/me/Pictures/a.fits')), (PureWindowsPath('E:/Home/me/Pictures'), True))
            self.assertEqual(locate.search_area(PureWindowsPath('E:/Home/me/a.fits')), (home, False))
            self.assertEqual(locate.search_area(PureWindowsPath('E:/Home/a.fits')), (PureWindowsPath('E:/Home'), False))
            self.assertEqual(locate.search_area(PureWindowsPath('E:/Home/me/Astro/Night/a.fits')), (PureWindowsPath('E:/Home/me/Astro'), True))

    def test_reference_under_home_searches_only_its_folder(self):
        from Backend.Archive import locate
        fits = write_fits(self.source / 'a.fits')
        ident = self.reference(fits)
        moved = self.tmp / 'elsewhere' / 'a.fits'
        moved.parent.mkdir()
        os.rename(fits, moved)
        with mock.patch.object(locate, '_home', return_value=self.tmp):
            with self.assertRaises(FileNotFoundError):
                self.catalog.path(ident)
            self.catalog.heal_cooldowns.clear()
            self.scan('r1')
        record = self.row(ident)  # moved further away: dropped from the list, the file stays
        self.assertEqual(record['deleted'], 1)
        self.assertTrue(moved.is_file())

    def test_reference_skips_hidden_folders_and_their_errors(self):
        fits = write_fits(self.source / 'a.fits')
        ident = self.reference(fits)
        hidden = self.tmp / 'AppData' / 'a.fits'
        hidden.parent.mkdir()
        os.rename(fits, hidden)
        area = os.path.normcase(str(hidden.parent))
        real = os.scandir
        def scandir(path='.'):
            if os.path.normcase(str(path)) == area:
                raise PermissionError('denied')
            return real(path)
        with mock.patch('os.scandir', scandir):
            result = self.scan('r1')
        self.assertFalse([e for e in result['errors'] if 'AppData' in e['path']])
        self.assertEqual(self.row(ident)['deleted'], 1)
        self.assertTrue(hidden.is_file())

    def test_cloud_placeholder_is_never_hashed(self):
        from Backend.Archive import locate
        fits = write_fits(self.source / 'a.fits')
        ident = self.reference(fits)
        placeholder = self.source / 'b.fits'
        os.rename(fits, placeholder)
        flags = lambda entry: locate.RECALL_ON_DATA_ACCESS if entry.name == 'b.fits' else 0
        with mock.patch.object(locate, 'attributes', side_effect=flags), \
                mock.patch.object(locate, 'digest', wraps=locate.digest) as hashed:
            with self.assertRaises(FileNotFoundError):
                self.catalog.path(ident)
        self.assertFalse([c for c in hashed.call_args_list if Path(c.args[0]).name == 'b.fits'])
        self.assertEqual(self.row(ident)['deleted'], 0)

    def test_placeholder_same_size_keeps_record(self):
        from Backend.Archive import locate
        fits = write_fits(self.source / 'a.fits')
        ident = self.reference(fits)
        placeholder = self.source / 'b.fits'
        os.rename(fits, placeholder)  # the cloud keeps it online only: it may be the lost file
        flags = lambda entry: locate.RECALL_ON_DATA_ACCESS if entry.name == 'b.fits' else 0
        with mock.patch.object(locate, 'attributes', side_effect=flags), \
                mock.patch.object(locate, 'digest', wraps=locate.digest) as hashed:
            self.scan('r1')
        self.assertFalse([c for c in hashed.call_args_list if Path(c.args[0]).name == 'b.fits'])
        self.assertEqual(self.row(ident)['deleted'], 0)
        self.assertEqual(self.row(ident)['meta']['location'], str(fits.resolve()))

    def test_placeholder_other_size_is_no_reason_to_keep(self):
        from Backend.Archive import locate
        fits = write_fits(self.source / 'a.fits')
        ident = self.reference(fits)
        fits.unlink()
        (self.source / 'b.fits').write_bytes(b'x' * 7)
        flags = lambda entry: locate.RECALL_ON_DATA_ACCESS if entry.name == 'b.fits' else 0
        with mock.patch.object(locate, 'attributes', side_effect=flags):
            self.scan('r1')
        self.assertEqual(self.row(ident)['deleted'], 1)

    def test_no_identity_missing_file_message(self):
        self.legacy()
        ident = self.add('A/a.fits')
        (self.root / 'A/a.fits').unlink()
        with self.assertRaises(FileNotFoundError) as caught:
            self.catalog.path(ident)
        self.assertEqual(str(caught.exception), 'Файлът липсва.')
        self.assertEqual(self.row(ident)['deleted'], 0)

    def test_reference_scan_budget_leaves_records(self):
        from Backend.Archive.catalog import Catalog
        idents = [self.reference(write_fits(self.source / f'{n}.fits')) for n in 'ab']
        for n in 'ab':
            (self.source / f'{n}.fits').unlink()
        write_fits(self.source / 'stray.fits')  # same size, other bytes: must be hashed
        with mock.patch.object(Catalog, 'REFERENCE_HEAL_HASHES', 0):
            self.scan('r1')
        self.assertEqual([self.row(i)['deleted'] for i in idents], [0, 0])
        self.assertTrue(self.catalog.index_status('r1').get('healLimited'))
        self.scan('r1')  # within budget the vanished files are proven gone
        self.assertEqual([self.row(i)['deleted'] for i in idents], [1, 1])

    def test_plugin_archive_heal_only_repoints(self):
        from Backend.Archive import locate
        folder = self.tmp / 'plugin'
        self.settings.value['archives'].append(archives.normalize(dict(id='plugin-p-c', name='P', type='frames', ownerPlugin='p', path=str(folder))))
        original = write_fits(folder / 'A' / 'a.fits')
        ident = self.catalog.put('plugin-p-c', original, metadata(original), fingerprint=digest(original))
        moved = folder / 'B' / 'a.fits'
        moved.parent.mkdir()
        os.rename(original, moved)
        with self.store.db() as db:
            row = dict(db.execute('SELECT id,relative,size,fingerprint,meta FROM files WHERE id=?', (ident,)).fetchone())
        outcome = locate.heal(self.catalog, 'plugin-p-c', [row], {'B/a.fits': moved}, threading.Event())
        self.assertEqual((outcome['restored'], outcome['updated']), (0, 1))
        self.assertTrue(moved.is_file())
        self.assertFalse(original.exists())
        self.assertEqual(self.row(ident)['relative'], 'B/a.fits')

    def test_heal_does_not_remove_by_default(self):
        from Backend.Archive import locate
        ident = self.add('A/a.fits')
        (self.root / 'A/a.fits').unlink()
        with self.store.db() as db:
            row = dict(db.execute('SELECT id,relative,size,fingerprint,meta FROM files WHERE id=?', (ident,)).fetchone())
        outcome = locate.heal(self.catalog, 'f1', [row], {}, threading.Event())
        self.assertEqual((outcome['absent'], outcome['removed']), ([ident], 0))
        self.assertEqual(self.row(ident)['deleted'], 0)

    def test_legacy_fits_grown_outside_is_proven_on_second_scan(self):
        self.legacy()
        names = [f'A/f{i}.fits' for i in range(3)]
        idents = [self.add(name, exposure=10.0 + i) for i, name in enumerate(names)]
        for i, name in enumerate(names):  # ASTAP/Siril add a header block: +2880 bytes
            path = self.root / name
            size = path.stat().st_size
            path.unlink()
            write_fits(path, exposure=10.0 + i, extra={f'X{n:03d}': n for n in range(36)})
            self.assertEqual(path.stat().st_size, size + 2880)
        self.scan()
        state = self.catalog.index_status('f1')
        self.assertTrue(state.get('unproven'))
        self.assertFalse(archive_marker(self.root, 'archive').exists())
        self.assertEqual([self.row(i)['size'] for i in idents], [(self.root / n).stat().st_size for n in names])
        self.scan()
        state = self.catalog.index_status('f1')
        self.assertEqual(state['state'], 'completed')
        self.assertFalse(state.get('unproven'))
        self.assertTrue(archive_marker(self.root, 'archive').exists())
        self.assertTrue(self.settings.archive('f1').get('identity'))
        self.assertEqual((self.count('f1'), self.count('f1', deleted=1)), (3, 0))
        touched = self.root / names[0]  # a FITS date alone is not compared
        os.utime(touched, ns=(touched.stat().st_atime_ns, touched.stat().st_mtime_ns + 5_000_000_000))
        self.assertEqual(self.scan()['read'], 0)


if __name__ == '__main__':
    unittest.main()
