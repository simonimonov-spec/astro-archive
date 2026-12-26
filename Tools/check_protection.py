"""Exercise the data protection manager using real FITS copies in isolated folders."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'Tools')]
from check_import import open_catalog, sha256
from Backend.Foundation.branding import marker
from Backend.Foundation.protection import Vault, recover, ProtectionError, valid_name
from Backend.Foundation.protection_manager import Manager


def expect_error(run):
    try:
        run()
    except (OSError, ProtectionError, ValueError, InterruptedError):
        return
    raise AssertionError('unsafe operation accepted')


def flip(file):
    st = file.stat()
    with file.open('r+b') as out:
        out.seek(-117, 2)
        b = out.read(1)
        out.seek(-1, 1)
        out.write(bytes([b[0] ^ 1]))
    os.utime(file, ns=(st.st_atime_ns, st.st_mtime_ns))


def run(base, samples):
    source, data, root, one, two = [base / n for n in ('copies', 'Data', 'Frames', 'DiskB', 'DiskC')]
    for path in (source, data, root, one, two):
        path.mkdir()
    for i, p in enumerate(samples):
        shutil.copyfile(p, source / f'{i:04}.fit')
    expected = {sha256(p) for p in samples}
    store, c = open_catalog(data, root)
    manager = Manager(c, c.events)
    c.protection = manager
    try:
        frames = c.settings.archive('frames')
        frames.update(identity='test-archive', storage='program')
        c.settings.value['archives'] = [frames]
        c.settings.value['watchFolders'] = [dict(id='new', path=str(source), enabled=True, kind='folder')]
        c.settings.save()
        marker(root, 'archive').write_text(json.dumps(dict(id=frames['identity'], version=1)))
        report = c.import_files(list(map(str, sorted(source.glob('*.fit')))), threading.Event(),
                                lambda *a: None, forced_archive='frames', mode='copy')
        assert len(report['imported']) == len(expected) and not report['errors']
        assert c.wait_verified(90)
        ids = report['imported']
        c.decide(ids[:2], 'excluded')
        original = c.path(ids[0])
        rel = original.relative_to(root)
        before = sha256(original)
        (root / 'note.txt').write_text('v1')
        expect_error(lambda: manager.configure([str(root)], 24))
        expect_error(lambda: manager.configure([str(one), str(one)], 24))
        expect_error(lambda: manager.configure([str(source)], 24))
        assert not list(one.iterdir()) and not manager.config['targets']
        print('Overlaps, same folder and nonempty target refused')
        clean = base / 'clean'
        clean.mkdir()
        shutil.copyfile(original, clean / 'source.fit')
        source_entry = c.source_cleanup.clean(clean)
        assert not source_entry['stored'] and source_entry['removed'] == 1
        manager.configure([str(one), str(two)], 24)
        assert not manager.independent()
        expect_error(lambda: c.trash(ids, confirmed=True))
        clean.mkdir(exist_ok=True)
        shutil.copyfile(original, clean / 'unprotected.fit')
        expect_error(lambda: c.source_cleanup.clean(clean))
        assert sha256(clean / 'unprotected.fit') == before
        expect_error(lambda: c.empty_trash(True))
        expect_error(lambda: c.source_cleanup.clean(one))
        expect_error(lambda: c.source_cleanup.refuse(one / '.astroarchive-backup.json'))
        for invalid in ('../file', 'C:/image', 'Data/file:stream', 'Data/CON', 'Archive-1/../evil'):
            expect_error(lambda: valid_name(invalid))
        (data / 'Journal').mkdir(exist_ok=True)
        (data / 'Journal' / 'old.txt').write_text('passive')
        first = manager.run_due()
        assert all(t.get('verified') and t.get('backup') for t in manager.config['targets']), manager.config
        assert manager.run_due() is None
        assert first['ok'] and len(first['results']) == 2, first
        a, b = [Vault.open(p) for p in (one, two)]
        version = a.versions()[0]
        assert a.verify(version)['records'] == len(ids)
        assert a.object(before).is_file()
        assert not a.object(before).samefile(original)
        assert not a.object(before).samefile(b.object(before))
        print('Two separate verified repositories', len(ids), 'frames')
        c.trash([ids[-1]], confirmed=True)
        record = next(m for m in c.trash_list() if m.get('kind') != 'source')
        assert record['storage'] == 'folder'
        folder = c._trash_folder(record)
        surprise = folder / 'unexpected.txt'
        surprise.write_text('keep')
        expect_error(lambda: c.empty_trash(True, [record['id']]))
        assert surprise.read_text() == 'keep'
        surprise.rename(base / 'unexpected.txt')
        expect_error(lambda: manager.guard_purge([record]))
        with patch('Backend.Foundation.protection_manager.disks', return_value=set()):
            expect_error(lambda: manager.guard_purge([record]))
        with patch('Backend.Foundation.protection_manager.disks',
                   side_effect=lambda path: {1} if path == one else {0}):
            manager.guard_purge([record])
        expect_error(lambda: c.source_cleanup.clean(clean))
        expect_error(lambda: c.source_cleanup.discard([clean / 'unprotected.fit'], 'test'))
        assert sha256(clean / 'unprotected.fit') == before
        print('Purge and cleanup refused on same disk, simulated independent disk accepted')
        c.restore(record['id'])
        assert c.path(ids[-1]).exists()
        with patch('Backend.Foundation.protection.shutil.disk_usage', return_value=type('Disk', (), {'free': 0})):
            expect_error(lambda: recover(a, version, base / 'too-small'))
            assert not (base / 'too-small').exists()
        print('Low space and unexpected trash file refused')
        (root / 'note.txt').write_text('v2')
        second = manager.run('backup')
        assert second['ok'] and len(a.versions()) == 2
        assert second['results'][0]['written'] < len(ids)
        last = a.versions()[0]
        for missing in (last, version):
            old = one / 'versions' / missing
            hidden = base / 'unplugged'
            old.rename(hidden)
            try:
                if missing == last:
                    assert not manager.run('verify')['ok']
                else:
                    expect_error(a.verify_all)
            finally:
                hidden.rename(old)
        with patch.object(manager, '_tick', side_effect=lambda *unused: manager.cancel.set()):
            assert not manager.run('backup')['ok']
        assert len(a.versions()) == len(b.versions()) == 2
        assert manager.run('verify')['ok']
        print('Scheduling, purge guard, interrupted copy, missing versions and paths OK')
        print('Versioned and incremental copy, complete verification OK')
        flip(original)
        saved = manager.run('backup')
        assert not saved['ok'] and len(a.versions()) == 2, saved
        assert all(r.get('partial') == len(ids) - 1 for r in saved['results']), saved
        partial = a.versions(partial=True)[0]
        assert a.verify(partial)['partial'] and a.history()[0] == last
        assert a.manifest()['created'] == int(last[:20])
        fresh = base / 'emergency'
        fresh.mkdir()
        isolated = Vault.create(fresh)
        rescue = manager._collect([dict(id=isolated.ident, path=str(fresh))], True)
        assert not rescue[0]['ok'] and rescue[0]['partial'] == len(ids) - 1
        assert not isolated.versions() and not isolated.object(before).exists()
        expect_error(lambda: recover(isolated, None, base / 'auto'))
        rescued = base / 'rescued'
        recovered = recover(isolated, isolated.history()[0], rescued)
        assert recovered['partial'] and not (rescued / 'Data').exists()
        assert {sha256(p) for p in rescued.rglob('*.fit')} == expected - {before}
        print('Rescued all healthy frames on fresh storage, no false full version', recovered['records'])
        assert not manager.run('verify')['ok']
        assert sha256(original) != before
        extracted = base / 'rescued.fit'
        a.extract(version, 'Archive-1/' + rel.as_posix(), extracted)
        assert sha256(extracted) == before and sha256(original) != before
        expect_error(lambda: a.extract(version, 'Archive-1/' + rel.as_posix(), extracted))
        assert c.restore(source_entry['entry'])['restored']
        assert sha256(clean / 'source.fit') == before
        flip(original)
        print('Equal size/time corruption caught, healthy file extracted without overwrite')
        external = base / 'external'
        external.mkdir()
        (external / 'private.txt').write_text('external')
        settings = c.settings.value['archives']
        settings.append(dict(frames, id='external', identity='external', storage='reference',
                             path=str(external), name='external'))
        try:
            c.settings.save()
            mixed = manager._collect([dict(id=isolated.ident, path=str(fresh))], True)
            assert not mixed[0]['ok'] and mixed[0]['partial'] == len(ids), mixed
            assert not isolated.versions() and not isolated.object(sha256(external / 'private.txt')).exists()
            print('Mixed profile preserved all verified local frames and left external files alone')
        finally:
            settings.pop()
            c.settings.save()
        flip(a.object(before))
        assert not manager.run('verify')['ok']
        expect_error(lambda: recover(a, version, base / 'bad'))
        assert not (base / 'bad').exists()
        assert not manager.run('backup')['ok']
        assert len(a.versions()) == 2 and len(b.versions()) == 3
        assert b.verify(b.versions()[0])['records'] == len(ids)
        print('Damaged repository isolated, other destination still protected')
        moved = base / 'offline'
        one.rename(moved)
        try:
            one.mkdir()
            assert not manager.run('verify')['ok']
            assert not list(one.iterdir())
        finally:
            one.rmdir()
            moved.rename(one)
        print('Wrong disk and missing identity refused')
        expect_error(lambda: recover(b, b.versions()[0], root))
        assert sha256(original) == before
    finally:
        manager.close()
        store.close()

    # Simulate loss without deleting anything. No application profile or old path is available.
    for p in (source, root, data):
        p.rename(base / ('offline-' + p.name))
    restored = base / 'Recovered'
    cli = [sys.executable, '-B', str(ROOT / 'Tools/restore_protected.py')]
    def invoke(*args):
        return json.loads(subprocess.check_output([*cli, *args], encoding='utf8'))
    assert invoke(one, 'list') == [last, version, partial]
    assert invoke(two, 'verify')['verified'] == 3
    outcome = invoke(one, 'restore', '--version', version, '--also', two, '--to', restored)
    assert (restored / 'Original/Journal/old.txt').read_text() == 'passive'
    assert not (restored / 'Data/Journal').exists()
    assert outcome['fallback'] >= 1
    assert (restored / 'Archive-1/note.txt').read_text() == 'v1'
    assert sha256(restored / 'Archive-1' / rel) == before
    assert {sha256(p) for p in (restored / 'Archive-1').rglob('*.fit')} == expected
    expect_error(lambda: recover(b, b.versions()[0], restored))
    profile = json.loads((restored / 'Data/profile.json').read_text(encoding='utf8'))
    assert Path(profile['archives'][0]['path']) == restored / 'Archive-1'
    assert not any(w['enabled'] for w in profile.get('watchFolders', []))
    assert not root.exists() and not data.exists()
    from Backend.Foundation.runtime import Store, Settings, Events
    from Backend.Archive.catalog import Catalog
    new = Store(restored / 'Data')
    try:
        settings = Settings(new)
        catalog = Catalog(new, settings, Events(settings.core))
        assert len(catalog.query()) == len(ids)
        assert catalog.restore(source_entry['entry'])['restored']
        restored_source = restored / 'RecoveredSources' / source_entry['entry'] / 'source.fit'
        assert sha256(restored_source) == before
        assert catalog.record(ids[0])['decision'] == 'excluded'
        assert all(catalog.path(i).is_relative_to(restored) for i in ids)
        audit = catalog.scan('frames', threading.Event(), lambda *a: None, verify=True)
        assert audit['verified'] == len(ids), audit
        # The manually created text note was never indexed in the original database.
        # Its saved bytes match v1. The scanner must not invent an earlier baseline.
        assert [e['path'] for e in audit['errors']] == ['note.txt'] and audit['unchecked'] == 1, audit
    finally:
        new.close()
    print('Simulated loss: restored all frames, decisions, original version, paths and audit', len(ids))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('samples', type=Path)
    parser.add_argument('--count', type=int, default=24)
    args = parser.parse_args()
    samples = sorted(args.samples.glob('*.fit'))[:args.count]
    assert len(samples) >= 10
    hashes = [sha256(p) for p in samples]
    with tempfile.TemporaryDirectory(prefix='astro-protection-') as name:
        with patch('Backend.Archive.archives.PROGRAM_ARCHIVES', Path(name)):
            run(Path(name), samples)
    assert hashes == [sha256(p) for p in samples]
    print('Read-only test inputs OK')


if __name__ == '__main__':
    main()
