"""Database archive: migration, SQL search, materials, source import and cleanup."""
import json
import sqlite3
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path

import numpy as np
from astropy.io import fits

from Backend.Archive import assets, profiles
from Backend.Archive.catalog import Catalog
from Backend.Archive.sources import importer, layouts
from Backend.Foundation.runtime import Events, MIGRATIONS, Settings, Store

NOOP = lambda *args, **kwargs: None


def write_fits(path, obj='M31', night='2026-10-10', exposure=10.0, extra=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    header = fits.Header()
    header['OBJECT'] = obj
    header['TELESCOP'] = 'Seestar S50'
    header['DATE-OBS'] = night + 'T21:00:00'
    header['EXPTIME'] = exposure
    for key, value in (extra or {}).items():
        header[key] = value
    data = np.full((8, 8), hash(str(path)) % 1000, dtype=np.uint16)
    fits.PrimaryHDU(data, header=header).writeto(path)
    return path


class Fixture(unittest.TestCase):
    def setUp(self):
        from tests.test_custom_archives import isolate
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        isolate(self, self.root / 'isolated')
        self.store = Store(self.root / 'state')
        self.settings = Settings(self.store)
        for archive in self.settings.value['archives']:
            folder = self.root / archive['id']
            folder.mkdir()
            archive['path'] = str(folder)
        self.catalog = Catalog(self.store, self.settings, Events())

    def tearDown(self):
        self.temp.cleanup()

    def scan(self, archive='frames'):
        self.catalog.scan(archive, threading.Event(), NOOP)


class MigrationTests(unittest.TestCase):
    def test_old_database_is_upgraded_without_losing_rows(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            from Backend.Foundation.runtime import SCHEMA
            db = sqlite3.connect(folder / 'catalog.sqlite3')
            db.executescript(SCHEMA)
            meta = dict(object='M42', telescope='Dwarf', night='2026-01-02', kind='frame', tag={'kind': 'astro'})
            db.execute('INSERT INTO files VALUES(?,?,?,?,?,?,?,?,0)', ('a', 'frames', 'Dwarf/M42/x.fits', 1, 1, 1.0, None, json.dumps(meta)))
            db.commit()
            db.close()
            store = Store(folder)
            with store.db() as db:
                self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], len(MIGRATIONS))
                self.assertEqual(tuple(db.execute('SELECT c_object, c_tag_kind FROM files').fetchone()), ('M42', 'astro'))
                self.assertEqual(db.execute("SELECT file FROM file_search WHERE file_search MATCH 'dwarf'").fetchone()[0], 'a')
            Store(folder)  # running the migrations again is harmless


class SearchTests(Fixture):
    def setUp(self):
        super().setUp()
        frames = Path(self.settings.archive('frames')['path'])
        for index in range(6):
            write_fits(frames / 'S50' / ('M31' if index < 4 else 'M42') / f'f{index}.fits',
                       obj='M31' if index < 4 else 'M42', night=f'2026-10-0{index + 1}', exposure=10.0 + index)
        (frames / 'S50' / 'M31' / 'Материали').mkdir()
        (frames / 'S50' / 'M31' / 'Материали' / 'curve.csv').write_text('JD,mag\n2460000.5,12.1\n', encoding='utf-8')
        self.scan()

    def test_filters_sort_and_groups(self):
        result = self.catalog.search.search({'object': 'M31'}, [['exposure', 'desc']], group='object')
        self.assertEqual(result['total'], 5)  # four frames and the curve material
        images = [r for r in result['rows'] if r['source'] == 'files']
        self.assertEqual([r['exposure'] for r in images], [13.0, 12.0, 11.0, 10.0])
        self.assertEqual([(g['value'], g['count'], g['exposure']) for g in result['groups']], [('M31', 5, 46.0)])

    def test_material_is_indexed_but_hidden_from_images(self):
        material = self.catalog.search.search({'category': 'data'})['rows']
        self.assertEqual([r['name'] for r in material], ['curve.csv'])
        self.assertEqual(material[0]['object'], 'M31')
        self.assertTrue(all(not r['relative'].endswith('.csv') for r in self.catalog.query({'archive': 'frames'})))

    def test_text_search_and_partial_names(self):
        self.assertEqual(self.catalog.search.search({'text': 'm42'})['total'], 2)
        self.assertEqual(self.catalog.search.search({'text': 'f3'})['total'], 1)

    def test_rejects_unknown_fields(self):
        for sort in ([['meta); DROP TABLE files; --', 'asc']], [['object', 'sideways']]):
            with self.assertRaises(ValueError):
                self.catalog.search.search({}, sort)
        with self.assertRaises(ValueError):
            self.catalog.search.search({}, group='relative')

    def test_filtered_view_uses_sql_order(self):
        page = self.catalog.filtered({'archive': 'frames', 'object': 'M31'}, sort=[['night', 'desc']])
        self.assertEqual([Path(e['relativePath']).name for e in page['entries']], ['f3.fits', 'f2.fits', 'f1.fits', 'f0.fits'])

    def test_saved_views(self):
        saved = self.catalog.search.save_view({'name': 'Мои', 'sort': [['night', 'asc']], 'group': 'night'})
        self.assertIn(saved['id'], [v['id'] for v in self.catalog.search.views()['views']])
        self.catalog.search.delete_view(saved['id'])
        self.assertNotIn(saved['id'], [v['id'] for v in self.catalog.search.views()['views']])

    def test_speed_on_many_rows(self):
        with self.store.db() as db:
            db.executemany('INSERT INTO files VALUES(?,?,?,?,?,?,?,?,0)', [
                (uuid.uuid4().hex, 'frames', f'T/O{i % 300}/x{i}.fits', 1, 1, 1.0, None,
                 json.dumps(dict(object=f'O{i % 300}', telescope='T', night=f'2026-09-{i % 28 + 1:02d}', kind='frame')))
                for i in range(50_000)])
        started = time.perf_counter()
        result = self.catalog.search.search({'object': 'O7', 'archive': 'frames'}, [['night', 'desc']], limit=50)
        self.assertLess(time.perf_counter() - started, 1.0)
        self.assertGreater(result['total'], 100)


class RefreshTests(Fixture):
    """A refresh looks for new names and for FITS whose size changed outside the program."""
    def test_refresh_reads_new_and_resized_frames_only(self):
        frames = Path(self.settings.archive('frames')['path'])
        first = write_fits(frames / 'S50' / 'M31' / 'a.fits', obj='M31')
        self.scan()
        with first.open('ab') as stream:  # changed on disk, outside the program
            stream.write(b' ' * 2880)
        write_fits(frames / 'S50' / 'M31' / 'b.fits', obj='M31')
        result = self.catalog.scan('frames', threading.Event(), NOOP)
        self.assertEqual((result['files'], result['read']), (2, 2))  # the new name and the grown FITS
        first.unlink()
        self.scan()
        self.assertEqual([Path(r['relative']).name for r in self.catalog.query({'archive': 'frames'})], ['b.fits'])

    def test_other_images_and_materials_are_compared_by_size_and_date(self):
        photos = Path(self.settings.archive('photos')['path'])
        from PIL import Image
        Image.new('L', (4, 4)).save(photos / 'm31.png')
        self.scan('photos')
        Image.new('L', (8, 8)).save(photos / 'm31.png')
        self.assertEqual(self.catalog.scan('photos', threading.Event(), NOOP)['read'], 1)
        frames = Path(self.settings.archive('frames')['path'])
        (frames / 'notes.csv').write_text('JD,mag\n1,2\n', encoding='utf-8')
        self.scan()
        (frames / 'notes.csv').write_text('JD,mag\n1,2\n3,4\n', encoding='utf-8')
        self.scan()
        rows = self.catalog.search.search({'category': 'data'})['rows']
        self.assertEqual(rows[0]['size'], (frames / 'notes.csv').stat().st_size)


class UniqueNameTests(Fixture):
    def test_same_name_different_data_gets_a_number(self):
        incoming = self.root / 'incoming'
        paths = [write_fits(incoming / str(i) / 'Light_001.fit', obj='M31', night='2026-10-10', exposure=10.0 + i) for i in range(3)]
        result = self.catalog.import_files([str(p) for p in paths], threading.Event(), NOOP)
        self.assertEqual(len(result['imported']), 3)
        names = sorted(Path(r['relative']).name for r in self.catalog.query({'archive': 'frames'}))
        self.assertEqual(names, ['Light_001 (1).fit', 'Light_001 (2).fit', 'Light_001.fit'])
        again = self.catalog.import_files([str(paths[0])], threading.Event(), NOOP)
        self.assertEqual(len(again['duplicates']), 1)  # same data: not imported twice


class AssetTests(unittest.TestCase):
    def test_categories(self):
        self.assertEqual(assets.category('a.fits'), 'frame')
        self.assertEqual(assets.category('jupiter.SER'), 'video')
        self.assertEqual(assets.category('a.fits.astroarchive.json'), None)
        self.assertFalse(assets.is_asset('a.png'))
        self.assertTrue(assets.is_asset('notes.pdf'))

    def test_aavso_table(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'report.txt'
            path.write_text('#TYPE=EXTENDED\n#STARID=SS Cyg\nNAME,DATE,MAG\nSS Cyg,2460000.5,11.2\n', encoding='utf-8')
            meta = assets.inspect(path)
            self.assertEqual((meta['format'], meta['object'], meta['dataType']), ('AAVSO', 'SS Cyg', 'photometry'))

    def test_profiles(self):
        with self.assertRaises(ValueError):
            profiles.validate(['astrology'])
        self.assertEqual(profiles.validate(['planetary', 'planetary']), ['planetary'])


def seestar_card(root):
    works = root / 'MyWorks'
    for index in range(3):
        sub = write_fits(works / 'M31_sub' / f'Light_M31_10.0s_IRCUT_20261010-21000{index}.fit', obj='M31')
        sub.with_suffix('.jpg').write_bytes(b'preview' + bytes([index]))
    write_fits(works / 'M31' / 'Stacked_30_M31_10.0s_IRCUT_20261010-210500.fit', obj='M31', extra={'STACKCNT': 30})
    (works / 'M31' / 'Stacked_30_M31_10.0s_IRCUT_20261010-210500.jpg').write_bytes(b'jpg copy')
    (works / 'M31' / 'Stacked_30_M31_10.0s_IRCUT_20261010-210500_thn.jpg').write_bytes(b'thumbnail')
    return works


class SourceTests(Fixture):
    def test_detect_layouts(self):
        works = seestar_card(self.root / 'card')
        plan = layouts.detect(self.root / 'card')
        self.assertEqual(plan['kind'], 'seestar')
        roles = {f['relative']: f['role'] for f in plan['groups'][0]['files']}
        self.assertEqual(roles['M31_sub/Light_M31_10.0s_IRCUT_20261010-210000.fit'], 'frame')
        self.assertEqual(roles['M31_sub/Light_M31_10.0s_IRCUT_20261010-210000.jpg'], 'copy')
        self.assertEqual(roles['M31/Stacked_30_M31_10.0s_IRCUT_20261010-210500.fit'], 'result')
        self.assertEqual(roles['M31/Stacked_30_M31_10.0s_IRCUT_20261010-210500_thn.jpg'], 'copy')
        self.assertEqual(layouts.recognise(self.root / 'card')['kind'], 'seestar')
        self.assertTrue(works.exists())

        dwarf = self.root / 'dwarf' / 'DWARF_RAW_M42_EXP_15_GAIN_80_2026-10-11-22-00-00'
        write_fits(dwarf / 'raw_0001.fits', obj='M42')
        write_fits(dwarf / 'stacked-16.fits', obj='M42')
        (dwarf / 'shotsInfo.json').write_text('{}', encoding='utf-8')
        plan = layouts.detect(self.root / 'dwarf')
        self.assertEqual((plan['kind'], plan['groups'][0]['object']), ('dwarf', 'M42'))
        self.assertEqual(sorted(f['role'] for f in plan['groups'][0]['files']), ['frame', 'material', 'result'])

        air = self.root / 'air' / 'Autorun' / 'Light' / 'NGC 7000'
        write_fits(air / 'Light_NGC 7000_300.0s_Bin1_Ha_20261012-220000_0001.fit', obj='NGC 7000')
        self.assertEqual(layouts.detect(self.root / 'air')['groups'][0]['object'], 'NGC 7000')

        siril = self.root / 'siril'
        write_fits(siril / 'lights' / 'l1.fit')
        write_fits(siril / 'process' / 'r_pp_light_00001.fit')
        (siril / 'process' / 'pp_light.seq').write_text('S', encoding='utf-8')
        write_fits(siril / 'result_stack.fit')
        roles = {f['relative']: f['role'] for f in layouts.detect(siril)['groups'][0]['files']}
        self.assertEqual(roles, {'lights/l1.fit': 'frame', 'process/pp_light.seq': 'intermediate',
                                 'process/r_pp_light_00001.fit': 'intermediate', 'result_stack.fit': 'result'})

    def test_import_and_clean_then_restore(self):
        works = seestar_card(self.root / 'card')
        plan = layouts.detect(self.root / 'card')
        report = importer.run(self.catalog, plan, {'preset': 'all-clean'}, threading.Event(), NOOP)
        self.assertEqual(report['errors'], [])
        self.assertEqual(report['imported'], 4)  # three subframes and the stack
        self.assertEqual(len(report['cleaned']), 2)
        self.assertFalse((works / 'M31_sub').exists())
        self.assertEqual(len(self.catalog.query({'archive': 'stacks'})), 1)
        entry = next(m for m in self.catalog.trash_list() if m['id'] == report['trash'][0])
        stored = {i['relative']: i['stored'] for i in entry['items']}
        self.assertTrue(any(stored.values()))   # previews are kept in the trash
        self.assertFalse(all(stored.values()))  # archived frames are referenced, not copied
        for ident in report['trash']:
            self.catalog.restore(ident)
        self.assertEqual(len(list((works / 'M31_sub').iterdir())), 6)

    def test_clean_is_skipped_when_a_file_was_not_imported(self):
        works = seestar_card(self.root / 'card')
        (works / 'M31_sub' / 'Light_M31_broken.fit').write_bytes(b'not a fits file')
        plan = layouts.detect(self.root / 'card')
        report = importer.run(self.catalog, plan, {'preset': 'all-clean'}, threading.Event(), NOOP)
        self.assertTrue(report['errors'])
        self.assertTrue((works / 'M31_sub' / 'Light_M31_broken.fit').exists())
        self.assertIn(str(works / 'M31_sub'), [k['path'] for k in report['kept']])

    def test_archive_folder_cannot_be_cleaned(self):
        with self.assertRaises(ValueError):
            self.catalog.source_cleanup.clean(self.settings.archive('frames')['path'])

    def test_materials_go_next_to_the_observation(self):
        folder = self.root / 'nina'
        write_fits(folder / 'M51' / 'L_0001.fits', obj='M51', night='2026-10-15')
        (folder / 'M51' / 'session.log').write_text('log', encoding='utf-8')
        plan = layouts.detect(folder, 'folder')
        report = importer.run(self.catalog, plan, {'preset': 'materials'}, threading.Event(), NOOP)
        self.assertEqual((report['imported'], report['materials']), (2, 1))
        rows = self.catalog.search.search({'category': 'log'})['rows']
        self.assertEqual(len(rows), 1)
        self.assertIn('/Материали/session.log', rows[0]['relative'])


if __name__ == '__main__':
    unittest.main()
