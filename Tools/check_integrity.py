"""Integration test using local FITS samples. The input folder is read-only throughout."""
import argparse
import json
import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'Tools')]
import numpy as np
from astropy.io import fits
from check_import import open_catalog, sha256
from Backend.Analysis import saved
from Backend.Analysis.psf import angular_scale, saturation_level
from Backend.Archive.editing import ArchiveEditor
from Backend.Archive.structure import _angle
from Backend.Fits.images import metadata
from Backend.Tools import solver


def change(path, keep_date=False):
    stat = path.stat()
    with path.open('r+b') as f:
        f.seek(-2000, 2)
        byte = f.read(1)
        f.seek(-1, 1)
        f.write(bytes([byte[0] ^ 1]))
    if keep_date:
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))


def run(base, samples):
    data, root, source = base / 'db', base / 'archive', base / 'source'
    for folder in (data, root, source):
        folder.mkdir()
    for i, sample in enumerate(samples):
        shutil.copyfile(sample, source / f'{i:03}.fit')
    copies = sorted(source.iterdir())
    with fits.open(copies[0], mode='update') as hdus:
        hdus[0].header.update(CTYPE1='RA---TAN-SIP', CTYPE2='DEC--TAN-SIP', A_ORDER=2, B_ORDER=2,
                              A_2_0=1.e-6, B_0_2=1.e-6, CDELT1=-1., CDELT2=1.)
    hashes = {sha256(p): p for p in copies}
    store, c = open_catalog(data, root)
    cancel = threading.Event()

    def progress(*args):
        pass

    def load(paths, mode='copy'):
        result = c.import_files(list(map(str, paths)), cancel, progress, forced_archive='frames', mode=mode)
        assert not result['errors'], result['errors'][:1]
        assert c.wait_verified(90)
        return result

    def audit():
        return c.scan('frames', cancel, progress, verify=True)

    def interrupted(item):
        ident = c.journal.open([item])
        j = json.loads(c.journal._path(ident).read_text(encoding='utf8'))
        c.journal._write(ident, dict(j, session='previous'))
        problems = c.recover_imports()['problems']
        assert problems and c.journal._path(ident).is_file()
        return problems

    try:
        ids = load(copies)['imported']
        assert len(ids) == len(hashes) >= 8
        assert {sha256(c.path(i)) for i in ids} == set(hashes)
        assert len(load(copies)['duplicates']) == len(copies)
        checked = audit()
        assert checked['verified'] == len(ids) and not checked['errors'], checked['errors'][:1]
        print('Imported, compared, deduplicated and audited', len(ids), store.engine.read(('SELECT sqlite_version()', [])))
        c.decide(ids[:3], 'excluded')
        c.decide(ids[:2], None)
        assert c.record(ids[0])['decision'] is None
        which = ids[2]
        original = c.path(which)
        sha = sha256(original)
        first = c.trash([which], confirmed=True)['trashed'][0]
        shutil.copyfile(copies[4], original)
        rel = original.relative_to(root).as_posix()
        second = c.put('frames', original, metadata(original), fingerprint=sha256(original))
        assert second != which and c.record(second)['decision'] is None
        try:
            c.restore(first)
            raise AssertionError('occupied destination accepted')
        except FileExistsError:
            pass
        assert sha256(original) == sha256(copies[4])
        c.trash([second], confirmed=True)
        c.restore(first)
        assert sha256(c.path(which)) == sha and c.record(which)['decision'] == 'excluded'
        print('Undo decision, trashed identities and occupied restore OK')

        ident = next(i for i in ids if c.record(i)['fingerprint'] == sha256(copies[0]))
        path = c.path(ident)
        before = sha256(path)
        pixels = fits.getdata(path)
        wcs = dict(ra=70., dec=25., crpix=[1080, 1920], cd=[[-.001, 0.], [0., .001]])
        service = solver.Solver(c, SimpleNamespace(preview_file=lambda *a: {'image': None}))
        c.set_file_lock([ident], True, confirmed=True)
        with patch.object(solver, 'solve_stars', return_value=dict(wcs=wcs)), \
                patch.object(solver, 'hints', return_value={'centre':[70, 25], 'scale':3.6}), \
                patch.object(solver, 'overlay', return_value={}), patch.object(solver, 'constellation', return_value=''), \
                patch.object(solver, 'detect', return_value=([], {}, (2160, 3840))) as detector:
            refused = service.solve(ident, write=True)
            assert 'error' in refused and sha256(path) == before and not detector.called
            c.set_file_lock([ident], False, confirmed=True)
            result = service.solve(ident, write=True)
        assert result.get('written'), result
        assert before != sha256(path) == c.record(ident)['fingerprint']
        head = fits.getheader(path)
        assert not set(head).intersection({'A_ORDER','B_ORDER','A_2_0','B_0_2','CDELT1','CDELT2'})
        assert head['CTYPE1'] == 'RA---TAN' and np.array_equal(pixels, fits.getdata(path))
        with fits.open(path) as hdus:
            assert hdus[0].verify_checksum() == 1 and hdus[0].verify_datasum() == 1
        ArchiveEditor(c).undo('frames', result['undoToken'], cancel, progress)
        assert sha256(path) == c.record(ident)['fingerprint'] == before
        print('Locked write refused, TAN, SIP, checksums, pixels and byte-for-byte undo OK')

        for i, keep in zip(ids[3:5], (True, False)):
            p = c.path(i)
            old = sha256(p)
            change(p, keep)
            report = audit()
            assert report['changed'] == 1 and report['errors'] and c.record(i)['fingerprint'] == old, report
            assert not c.duplicate('frames', hashes[old], old)
            shutil.copyfile(hashes[old], p)
        assert audit()['verified'] == len(ids)
        print('Both bit flips detected, including equal size and timestamp')

        checked = c.path(ids[5])
        offline = base / 'missing.fit'
        checked.rename(offline)
        c.scan('frames', cancel, progress)
        assert audit()['unchecked'] == 1
        moved = checked.with_name('scattered.fit')
        offline.rename(moved)
        assert audit()['errors'] and moved.exists() and not checked.exists()
        moved.rename(checked)
        assert audit()['verified'] == len(ids)
        print('Refresh preserves missing record, audit leaves original paths intact')

        for n in (0, 1):
            folder = base / str(n)
            folder.mkdir()
            shutil.copyfile(copies[n], folder / 'light.fit')
        frame_paths = {str(n): base / str(n) / 'light.fit' for n in (0, 1)}
        report = dict(frames=[dict(id=k, meta=dict(object='demo')) for k in frame_paths])
        saved.save(report, base / 'reports', 'same-name', frame_paths, files=('json',), frames='copy')
        assert {sha256(p) for p in (base / 'reports').rglob('*.fit')} == {sha256(p) for p in frame_paths.values()}
        print('Same-name export preserved both frames')

        t = root / 'orphan.fit'
        shutil.copyfile(copies[6], t)
        item = dict(root=str(root.resolve()), archive='frames', source=str(base / 'offline.fit'), target=str(t), meta=metadata(t), sha256=None)
        change(t)
        interrupted(item)
        assert t.exists() and not c.query(dict(archive='frames', relative=t.name))
        twin = c.path(ids[7])
        candidate = root / 'last.fit'
        shutil.copyfile(twin, candidate)
        expected = sha256(twin)
        twin.rename(base / 'offline-copy.fit')
        interrupted(dict(item, target=str(candidate), meta=metadata(candidate), sha256=expected))
        assert sha256(candidate) == expected
        print('Unverified crash candidate and last surviving copy preserved')
    finally:
        store.close()


def test_recovery(base, samples):
    from Backend.Foundation import datalocation as loc
    import backup_archive

    data, root, source = base / 'Data', base / 'Archive', base / 'Input'
    for folder in (data, root, source):
        folder.mkdir()
    store, c = open_catalog(data, root)
    frames = c.settings.archive('frames')
    frames['accepts'] = None
    c.settings.value['archives'] = [frames]
    c.settings.save()
    cancel = threading.Event()
    def progress(*args):
        pass
    try:
        for i, sample in enumerate(samples[:4]):
            shutil.copyfile(sample, source / f'sample{i}.fit')
        result = c.import_files(list(map(str,source.iterdir())),cancel,progress,forced_archive='frames',mode='move')
        assert result['moved'] == 4, result
        for item in c.trash_list():
            if item.get('kind') == 'source':
                c.restore(item['id'])
        assert {sha256(p) for p in source.glob('*.fit')} == {sha256(p) for p in samples[:4]}
        # A writer replaces the source during journal persistence, even keeping its size and timestamp.
        cleaner = c.source_cleanup
        original = next(source.glob('*.fit'))
        save = cleaner._save
        def concurrent_write(manifest, state):
            save(manifest, state)
            if state == 'staged':
                change(original, True)
        target = next(c.path(i) for i in result['imported'] if sha256(c.path(i)) == sha256(original))
        expected = sha256(original)
        with patch.object(cleaner, '_save', side_effect=concurrent_write):
            guarded = cleaner.discard([original], 'guard', expected={str(original): expected}, copies={str(original):target})
        assert guarded['removed'] == 0 and guarded['errors'] and original.exists()
        assert sha256(original) != expected == sha256(target)
        print('Concurrent rewrite at last journal write survived')
        from Backend.Foundation.branding import marker
        tag = marker(root, 'archive')
        old_tag = tag.read_bytes() if tag.exists() else None
        tag.write_text(json.dumps(dict(id='unrelated',version=1)))
        try:
            refused = c.import_files([str(original)],cancel,progress,forced_archive='frames',mode='move')
            assert refused['errors'] and not refused['moved'] and not refused['imported']
        finally:
            if old_tag is not None:
                tag.write_bytes(old_tag)
            else:
                tag.unlink()
        assert original.is_file() and len(list(root.rglob('*.fit'))) == 4
        print('Unrelated archive marker rejected before any transfer')
        note = source / 'log.csv'
        note.write_text('time,flux\n1,2\n')
        asset = c.import_assets([(note,{})],cancel,progress,forced_archive='frames',mode='copy')
        assert len(asset['imported']) == 1, asset
        with store.db() as db:
            rel = db.execute('SELECT relative FROM assets WHERE deleted=0').fetchone()[0]
        c.rename('frames', Path(rel).parent.as_posix(), 'measurements')
        with store.db() as db:
            rel = db.execute('SELECT relative FROM assets WHERE deleted=0').fetchone()[0]
        assert Path(rel).parent.name == 'measurements' and sha256(root / rel) == sha256(note)
        assert c.scan('frames',cancel,progress,verify=True)['verified'] == 5
    finally:
        store.close()
    print('Move, source restore, material import and directory rename OK')

    pointer = base / 'data-location.json'
    new = base / 'NewData'
    new.mkdir()
    loc.request_move(new, [frames], pointer, data)
    loc.apply_pending(data, pointer, data)
    assert loc.current_folder(pointer, data) == new
    assert (data / loc.DATABASE).exists() and (new / loc.DATABASE).exists()
    blocked = base / 'Blocked'
    blocked.mkdir()
    loc.request_move(blocked, [frames], pointer, data)
    (blocked / 'mine').write_bytes(b'keep')
    try:
        loc.apply_pending(new, pointer, data)
        raise AssertionError('occupied destination accepted')
    except ValueError:
        pass
    assert loc.current_folder(pointer, data) == new and (blocked / 'mine').read_bytes() == b'keep'
    recovery = base / 'OfflineBackup'
    assert backup_archive.create(new, recovery)['records'] == 5
    assert backup_archive.verify(recovery) == dict(records=5, withoutBaseline=0)
    restored = base / 'Restored'
    shutil.copytree(recovery, restored)
    assert backup_archive.verify(restored)['records'] == 5
    for frame in restored.rglob('*.fit'):
        assert fits.getdata(frame).size
    change(next(restored.rglob('*.fit')), True)
    try:
        backup_archive.verify(restored)
        raise AssertionError('corrupted backup accepted')
    except ValueError:
        pass
    print('Catalogue switch, offline copy, restore and corruption check OK')


def test_guards(base, samples):
    from Backend.Archive import locate
    from Backend.Foundation.branding import marker
    from Core import storage_native

    root, data = base / 'frames', base / 'data'
    root.mkdir()
    data.mkdir()
    store, c = open_catalog(data, root)
    cancel = threading.Event()
    def tick(*args):
        pass
    try:
        # Simulate another volume at the same path by changing the configured folder.
        records = c.import_files(list(map(str, samples[:6])), cancel, tick,
                                 forced_archive='frames', mode='copy')['imported']
        assert len(records) == 6 and c.wait_verified(90)
        settings = c.settings.archive('frames')
        settings['identity'] = 'expected'
        tag = marker(root, 'archive')
        tag.write_text(json.dumps(dict(id='expected', version=1)))
        foreign = base / 'foreign'
        for i in records:
            original = c.path(i)
            f = foreign / original.relative_to(root)
            f.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(original, f)
            change(f, True)
        assert locate.folder_state(c, 'frames', foreign) == 'unavailable'
        assert not marker(foreign, 'archive').exists()
        assert locate.folder_state(c, 'frames', root) == 'ok'
        print('Six wrong hashes at the right names and sizes rejected')
        entry = c.trash([records[0]], confirmed=True)['trashed'][0]
        settings['path'] = str(foreign)
        try:
            assert c.empty_trash(confirmed=True)['deleted'] == 0
            assert c.trash_list(entry)
        finally:
            settings['path'] = str(root)
        c.restore(entry)
        assert c.path(records[0]).exists()
        print('Wrong volume preserved trash entry and restore succeeded')
        original = c.path(records[1])
        old = sha256(original)
        remove = storage_native.remove_verified
        def switch(path, *args, **kwargs):
            if path == original:
                change(path, True)
            return remove(path, *args, **kwargs)
        with patch.object(c, '_trash_in_place', return_value=False), patch.object(storage_native, 'remove_verified', side_effect=switch):
            try:
                c.trash([records[1]], confirmed=True)
            except OSError:
                pass
            else:
                raise AssertionError('Changed ZIP source was removed')
        assert original.exists() and sha256(original) != old and c.trash_list()[0]['state'] == 'staged'
        print('ZIP transfer refused concurrent source replacement')
        with patch.object(c, '_trash_in_place', return_value=False):
            entry = c.trash([records[2]], confirmed=True)['trashed'][0]
        c.restore(entry)
        assert sha256(c.path(records[2])) in {sha256(p) for p in samples[:6]}
        print('ZIP restore verified')
        incoming = base / 'incoming'
        incoming.mkdir()
        copies = {}
        for i in records[3:]:
            path = incoming / (i + '.fit')
            copies[path] = c.path(i)
            shutil.copyfile(copies[path], path)
        cleaner = c.source_cleanup
        def checked(path, *args, **kwargs):
            with store.db() as db:
                row = db.execute("SELECT manifest FROM trash WHERE state='staged' AND json_extract(manifest,'$.kind')='source'").fetchone()
            assert row and path.name in [i['relative'] for i in json.loads(row[0])['items']]
            remove(path, *args, **kwargs)
        with patch.object(storage_native, 'remove_verified', side_effect=checked):
            r = cleaner.discard(list(copies), 'group', expected={str(k): sha256(k) for k in copies},
                                copies={str(k): v for k,v in copies.items()})
        assert r['removed'] == 3 and not r['errors'], r
        for item in c.trash_list():
            if item.get('kind') == 'source':
                c.restore(item['id'])
        assert all(sha256(k) == sha256(v) for k,v in copies.items())
        print('Journal contained each original path before removal and restored all three')
    finally:
        store.close()


def test_watched(base, samples):
    from Backend.Archive.sources import detect, importer, layouts
    data, root, source = base / 'data', base / 'archive', base / 'camera'
    for folder in (data, root, source):
        folder.mkdir()
    store, c = open_catalog(data, root)
    cancel = threading.Event()
    def tick(*args, **kwargs):
        pass
    try:
        # Keep the watch manual so no background worker can touch real directories.
        watch = dict(id='sample', kind='folder', path=str(source), enabled=True, ask=True)
        c.settings.value['watchFolders'] = [watch]
        watcher = detect.Watcher(c, SimpleNamespace(emit=tick), None)
        first = source / 'light.fit'
        shutil.copyfile(samples[0], first)
        watcher.check_watched()
        watcher.check_watched()
        assert list(watcher.waiting.pop('sample')) == [str(first)]
        result = watcher._import_ready([str(first)], dict(watch, archiveId='frames'), cancel, tick)
        assert not result['errors'] and len(result['imported']) == 1
        watcher.check_watched()
        watcher.check_watched()
        assert not watcher.waiting
        # The next exposure arrives after the cleanup preview.
        item = dict(object='test', cleanRoots=[str(source)], files=layouts.classify(source))
        second = source / 'late.fit'
        shutil.copyfile(samples[1], second)
        report = dict(kept=[], cleaned=[], trash=[])
        importer.clean_group(c, item, item['files'], set(), report, cancel, tick)
        assert report['kept'] and not report['cleaned'] and not report['trash']
        assert sha256(first) == sha256(samples[0]) and sha256(second) == sha256(samples[1])
        print('Unexpected file stopped previewed cleanup and both frames survived')
        # A camera wraps its counter, even retaining size and last-write time.
        st = first.stat()
        assert st.st_size == second.stat().st_size
        os.utime(second, ns=(st.st_atime_ns, st.st_mtime_ns))
        os.replace(second, first)
        watcher.check_watched()
        watcher.check_watched()
        assert list(watcher.waiting.pop('sample')) == [str(first)]
        result = watcher._import_ready([str(first)], dict(watch, archiveId='frames'), cancel, tick)
        assert not result['errors'] and len(result['imported']) == 1
        assert {sha256(c.path(row['id'])) for row in c.query()} == {sha256(p) for p in samples[:2]}
        print('Watcher detected reuse of filename, size and time')
        item['files'] = layouts.classify(source)
        report = dict(kept=[], cleaned=[], trash=[])
        importer.clean_group(c, item, item['files'], set(), report, cancel, tick)
        assert not report['kept'] and report['cleaned'] and len(report['trash']) == 1, report
        assert not first.exists()
        c.restore(report['trash'][0])
        assert sha256(first) == sha256(samples[1])
        print('Unchanged cleanup and restore OK')
    finally:
        store.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('samples', type=Path)
    args = parser.parse_args()
    samples = sorted(args.samples.glob('*.fit'))[:24]
    if len(samples) < 8:
        parser.error('Supply at least eight different .fit samples.')
    baseline = [sha256(p) for p in samples]
    with tempfile.TemporaryDirectory(prefix='astro-watch-') as name:
        test_watched(Path(name), samples)
    with tempfile.TemporaryDirectory(prefix='astro-guards-') as name:
        test_guards(Path(name), samples)
    with tempfile.TemporaryDirectory(prefix='astro-integrity-') as name:
        run(Path(name), samples)
    with tempfile.TemporaryDirectory(prefix='astro-recovery-') as name:
        test_recovery(Path(name), samples)
    assert baseline == [sha256(p) for p in samples]
    assert angular_scale(dict(CDELT1=-1., CD1_1=-.0005, CD2_1=0.)) == 1.8
    assert angular_scale(dict(CDELT1=1., PC1_1=0., PC2_1=1., CDELT2=.0005)) == 1.8
    assert abs(_angle('05 35 17.3', True) - 83.82208333) < .00001
    assert _angle('83.822', True) == 83.822
    assert _angle('45d 30m', True) == 45.5
    assert _angle('45:41:50.24', True) is None and _angle('5:60:00', True) is None
    assert saturation_level(dict(BITPIX=16, BZERO=32768), np.full(20, 65520), 65520) == 65520
    print('Sample hashes, scale, angles and saturation OK')


if __name__ == '__main__':
    main()
