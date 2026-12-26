"""The import of Phase 3 (docs/PLAN-Rust-storage.md): speed and safety of copying into an archive.

    python Tools/check_import.py [--big 20] [--big-mb 100] [--small 1000] [--small-kb 1024]

Works only in temporary folders. Makes a source folder of large and small FITS files with
random content, then imports it twice into an empty archive: once copying, once moving.
Checks: every file is in the archive with the SHA-256 of its original and has its record;
copying leaves every original; moving removes an original only after its copy is in the
archive; nothing else is left behind (no .partial files). Prints the time and the speed.
Then, on small files: copies of one file in one import and a file already in the archive are
duplicates (one copy, no extra file); a junction on the way into the archive is refused."""
from __future__ import annotations
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(1, str(ROOT / 'Tools'))
from Backend.Foundation.runtime import Store, Settings, Events  # noqa: E402
from Backend.Archive import archives  # noqa: E402
from Backend.Archive.catalog import Catalog  # noqa: E402
from check_scan import fits  # noqa: E402

failures = []


def check(name, condition, detail=''):
    print(('OK   ' if condition else 'FAIL ') + name + (f'  ({detail})' if detail else ''), flush=True)
    if not condition:
        failures.append(name)


def sha256(path):
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def make_source(folder, big, big_mb, small, small_kb):
    """Files of random content (nothing to gain from compression or deduplication)."""
    hashes = {}
    def write(path, night, size):
        with path.open('wb') as out:
            out.write(fits('M42', night))
            left = size
            while left > 0:
                part = min(left, 8 * 1024 * 1024)
                out.write(os.urandom(part))
                left -= part
        hashes[str(path)] = sha256(path)
    for n in range(big):
        write(folder / f'light_big_{n:03}.fit', f'2026-10-{n % 28 + 1:02}', big_mb * 1024 * 1024)
    for n in range(small):
        write(folder / f'light_{n:05}.fit', f'2026-11-{n % 28 + 1:02}', small_kb * 1024)
    return hashes


def run(mode, hashes, base):
    data, root = base / f'Data-{mode}', base / f'Archive-{mode}'
    data.mkdir(); root.mkdir()
    store = Store(data)
    try:
        settings = Settings(store)
        frames = next(a for a in settings.value['archives'] if a['id'] == 'frames')  # the default archive of frames
        frames.update(archives.normalize(dict(frames, path=str(root))))
        catalog = Catalog(store, settings, Events(settings.core))
        total = sum(Path(p).stat().st_size for p in hashes)
        started = time.perf_counter()
        result = catalog.import_files(list(hashes), threading.Event(), lambda *a: None, forced_archive='frames', mode=mode)
        seconds = time.perf_counter() - started
        started = time.perf_counter()
        verified = catalog.wait_verified(600)
        checking = time.perf_counter() - started
        db = sqlite3.connect(f'file:{quote(Path(store.path).as_posix())}?mode=ro', uri=True)
        rows = dict(db.execute("SELECT fingerprint, relative FROM files WHERE archive='frames' AND deleted=0").fetchall())
        db.close()
        copied = {sha256(p): p for p in root.rglob('*') if p.is_file() and p.suffix == '.fit'}
        print(f'     {mode}: {len(hashes)} файла, {total / 1e9:.2f} GB за {seconds:.1f} s = {total / 1e6 / seconds:.0f} MB/s'
              + (f' (проверката от диска след това: {checking:.1f} s)' if checking > 0.05 else ''), flush=True)
        check(f'{mode}: всяко копие е прочетено обратно от диска', verified)
        check(f'{mode}: без грешки', not result['errors'], str(result['errors'][:3]))
        check(f'{mode}: всеки файл е в архива със същия SHA-256 и има запис',
              set(hashes.values()) == set(copied) == set(rows) and len(result['imported']) == len(hashes))
        check(f'{mode}: не са останали .partial файлове', not any(p.name.endswith('.partial') for p in root.rglob('*')))
        left = [p for p in hashes if Path(p).exists()]
        if mode == 'copy':
            check('copy: всички оригинали са на мястото си', len(left) == len(hashes))
        else:
            check('move: оригиналите са махнати след проверено копие', not left and result['moved'] == len(hashes), f'останали {len(left)}')
        return seconds, total
    finally:
        store.close()


def open_catalog(data, root):
    store = Store(data)
    settings = Settings(store)
    frames = next(a for a in settings.value['archives'] if a['id'] == 'frames')
    frames.update(archives.normalize(dict(frames, path=str(root))))
    return store, Catalog(store, settings, Events(settings.core))


def duplicates_and_links(base):
    data, root, source = base / 'Data-dup', base / 'Archive-dup', base / 'Source-dup'
    for folder in (data, root, source):
        folder.mkdir()
    import subprocess
    store, catalog = open_catalog(data, root)
    try:
        body = os.urandom(300_000)
        for name in ('a.fit', 'a-copy.fit', 'b.fit'):  # a and a-copy are the same file
            (source / name).write_bytes(fits('M31', '2026-09-01') + (body if name != 'b.fit' else os.urandom(300_000)))
        first = catalog.import_files([str(source / 'a.fit'), str(source / 'a-copy.fit'), str(source / 'b.fit')],
                                     threading.Event(), lambda *a: None, forced_archive='frames', mode='copy')
        stored = [p for p in root.rglob('*') if p.is_file() and p.suffix == '.fit']
        check('дубликат в същия внос: едно копие, другото е отчетено', len(first['imported']) == 2 and len(first['duplicates']) == 1
              and len(stored) == 2 and not first['errors'], f"{len(first['imported'])} внесени, {first['duplicates']}, {len(stored)} файла")
        again = catalog.import_files([str(source / 'a.fit')], threading.Event(), lambda *a: None, forced_archive='frames', mode='copy')
        stored = [p for p in root.rglob('*') if p.is_file() and p.suffix == '.fit']
        check('файл, който вече е в архива: дубликат, без нов файл', not again['imported'] and len(again['duplicates']) == 1 and len(stored) == 2)
        # A copy that differs at the check from the disk is copied again from its original.
        catalog.wait_verified(60)
        bad = next(p for p in stored if sha256(p) == sha256(source / 'b.fit'))
        stat = bad.stat()
        data_bytes = bytearray(bad.read_bytes())
        data_bytes[-1000] ^= 0xFF
        bad.write_bytes(bytes(data_bytes))
        os.utime(bad, ns=(stat.st_atime_ns, stat.st_mtime_ns))  # same size and date: only the bytes differ
        notices = []
        emit = catalog.events.emit
        catalog.events.emit = lambda name, **payload: (notices.append((name, payload)), emit(name, **payload))[1]
        catalog.journal.verify('0' * 32, [dict(archive='frames', root=str(root.resolve()), target=str(bad), source=str(source / 'b.fit'),
                                                sha256=sha256(source / 'b.fit'), size=stat.st_size, mtime=stat.st_mtime_ns, meta={})])
        catalog.verify_later()
        done = catalog.wait_verified(60)
        catalog.events.emit = emit
        check('копие, различно при проверката от диска: копирано наново от оригинала',
              done and sha256(bad) == sha256(source / 'b.fit') and not list(bad.parent.glob('.astroarchive-*'))
              and any(n == 'plans.notify' for n, _ in notices), str(notices[:2]))
        # A junction in place of the folder an import would go to: the copy must not follow it.
        outside = base / 'Outside'
        outside.mkdir()
        target_folder = next(p.parent for p in stored)
        moved_away = target_folder.with_name(target_folder.name + '-was')
        target_folder.rename(moved_away)
        subprocess.run(['cmd', '/c', 'mklink', '/J', str(target_folder), str(outside)], check=True, capture_output=True)
        try:
            (source / 'c.fit').write_bytes(fits('M31', '2026-09-01') + os.urandom(300_000))
            linked = catalog.import_files([str(source / 'c.fit')], threading.Event(), lambda *a: None, forced_archive='frames', mode='copy')
            check('връзка (junction) по пътя към архива: отказано, нищо извън архива',
                  not linked['imported'] and linked['errors'] and not any(outside.iterdir()), str(linked['errors'][:1]))
        finally:
            os.rmdir(target_folder)  # removes the junction, not the folder it points to
    finally:
        store.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--big', type=int, default=20)
    parser.add_argument('--big-mb', type=int, default=100)
    parser.add_argument('--small', type=int, default=1000)
    parser.add_argument('--small-kb', type=int, default=1024)
    parser.add_argument('--pause', type=float, default=0,
                        help='секунди почивка преди всеки внос (кешът на SSD диска да се освободи)')
    parser.add_argument('--profile', action='store_true', help='профил на вноса с копиране')
    args = parser.parse_args()
    base = Path(tempfile.mkdtemp(prefix='astro-import-check-'))
    try:
        source = base / 'Source'
        source.mkdir()
        started = time.perf_counter()
        hashes = make_source(source, args.big, args.big_mb, args.small, args.small_kb)
        print(f'Направени {len(hashes)} файла за {time.perf_counter() - started:.1f} s', flush=True)
        for mode in ('copy', 'move'):
            time.sleep(args.pause)
            if args.profile and mode == 'copy':
                import cProfile, pstats
                profile = cProfile.Profile()
                profile.runcall(run, mode, hashes, base)
                pstats.Stats(profile).sort_stats('cumulative').print_stats(25)
            else:
                run(mode, hashes, base)
        duplicates_and_links(base)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    print('\n' + ('Всички проверки минаха.' if not failures else f'Неуспешни: {len(failures)}'))
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
