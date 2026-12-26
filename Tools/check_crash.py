"""Phase 3 acceptance (docs/PLAN-Rust-storage.md): an import killed at random moments loses and
damages nothing.

    python Tools/check_crash.py [--rounds 50] [--seed N]

Works only in temporary folders. Each round imports a source folder (copying or moving, by
turns) in a separate process and kills that process (TerminateProcess, as a crash or a power
cut would leave it) after a random time. Then, as at the next start of the program, the
catalogue is opened again and the journal of the import is recovered. Checks after each round:
  - no file is lost: each original is in its place unchanged, or in the archive with its record;
  - no file is damaged: each file in the archive has the SHA-256 of an original;
  - nothing is left half done: no .partial or .damaged files, no journal, every archive file has its record
    and every record its file, and the catalogue passes integrity_check;
  - the same import run again finishes the work without errors and copies nothing twice."""
from __future__ import annotations
import argparse
import hashlib
import os
from pathlib import Path
import random
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(1, str(ROOT / 'Tools'))

failures = []


def check(name, condition, detail=''):
    if not condition:
        print('FAIL ' + name + (f'  ({detail})' if detail else ''), flush=True)
        failures.append(name)
    return condition


def sha256(path):
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def open_catalog(data, root):
    from Backend.Foundation.runtime import Store, Settings, Events
    from Backend.Archive import archives
    from Backend.Archive.catalog import Catalog
    store = Store(data)
    settings = Settings(store)
    frames = next(a for a in settings.value['archives'] if a['id'] == 'frames')
    frames.update(archives.normalize(dict(frames, path=str(root))))
    return store, Catalog(store, settings, Events(settings.core))


def child(data, root, source, mode):
    """The import that gets killed."""
    store, catalog = open_catalog(Path(data), Path(root))
    catalog.settings.save()  # existing, valid archive before simulating a crash during import
    paths = sorted(str(p) for p in Path(source).iterdir() if p.suffix == '.fit')
    print('started', flush=True)  # the parent counts the time to the kill from here
    catalog.import_files(paths, threading.Event(), lambda *a: None, forced_archive='frames', mode=mode)
    catalog.wait_verified()  # the program goes on running: the check from the disk is part of the import
    store.close()
    print('finished', flush=True)


def make_source(folder, big, small):
    from check_scan import fits
    hashes = {}
    for n in range(big + small):
        path = folder / f'light_{n:04}.fit'
        size = 40 * 1024 * 1024 if n < big else 256 * 1024
        with path.open('wb') as out:
            out.write(fits('M42', f'2026-10-{n % 28 + 1:02}'))
            out.write(os.urandom(size))
        hashes[path.name] = sha256(path)
    return hashes


def archive_state(data, root):
    files = {p: None for p in root.rglob('*') if p.is_file() and p.suffix == '.fit'}
    db = sqlite3.connect(f'file:{quote((data / "catalog.sqlite3").as_posix())}?mode=ro', uri=True)
    try:
        rows = db.execute("SELECT relative, fingerprint FROM files WHERE archive='frames' AND deleted=0").fetchall()
        integrity = db.execute('PRAGMA integrity_check').fetchone()[0]
    finally:
        db.close()
    return files, dict(rows), integrity


def verify(label, data, root, source, hashes, mode):
    """The checks of one round; True when all pass."""
    ok = True
    leftovers = [p for p in root.rglob('*') if p.name.endswith(('.partial', '.damaged'))]
    ok &= check(f'{label}: няма .partial файлове', not leftovers, str(leftovers[:2]))
    journals = list((data / 'Journal').glob('import-*')) if (data / 'Journal').is_dir() else []
    ok &= check(f'{label}: няма останал дневник', not journals, str(journals[:2]))
    files, rows, integrity = archive_state(data, root)
    ok &= check(f'{label}: каталогът е цял', integrity == 'ok', integrity)
    stored = {}
    for path in files:
        value = sha256(path)
        stored.setdefault(value, []).append(path)
    known = set(hashes.values())
    ok &= check(f'{label}: всеки файл в архива е цял (SHA-256 на оригинал)', set(stored) <= known,
                str([str(p) for v, ps in stored.items() if v not in known for p in ps][:2]))
    relatives = {p.relative_to(root).as_posix() for p in files}
    ok &= check(f'{label}: всеки файл в архива има запис', relatives <= set(rows), str(sorted(relatives - set(rows))[:2]))
    ok &= check(f'{label}: всеки запис има файла си със същия SHA-256',
                all(r in relatives and sha256(root / r) == v for r, v in rows.items()))
    for name, value in hashes.items():
        original = source / name
        here = original.is_file() and sha256(original) == value
        if mode == 'copy':
            ok &= check(f'{label}: оригиналът е на мястото си при копиране ({name})', here)
        ok &= check(f'{label}: {name} не е изгубен', here or (value in stored and value in rows.values()))
    return ok, stored


def run_round(n, base, hashes, pristine, mode, delay):
    work = base / f'round-{n:02}'
    data, root, source = work / 'Data', work / 'Archive', work / 'Source'
    for folder in (data, root, source):
        folder.mkdir(parents=True)
    for name in hashes:
        os.link(pristine / name, source / name)  # the same bytes; moving removes only this name
    process = subprocess.Popen([sys.executable, __file__, '--child', str(data), str(root), str(source), mode],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8')
    first = process.stdout.readline()  # the catalogue is open: the import starts now
    try:
        process.wait(timeout=delay)
    except subprocess.TimeoutExpired:
        process.kill()  # TerminateProcess: no cleanup runs, as after a crash
    process.wait()
    out, err = process.communicate()
    out = first + out
    finished = 'finished' in out
    if process.returncode not in (0, 1) and not finished and 'Traceback' in err and 'started' in out:
        check(f'кръг {n}: вносът не трябва да пада сам', False, err.strip().splitlines()[-1])
    # The next start: the catalogue is opened again and the journal recovered.
    store, catalog = open_catalog(data, root)
    try:
        recovered = catalog.recover_imports()
        check(f'кръг {n}: възстановяването без проблеми', not recovered['problems'], str(recovered['problems'][:2]))
        catalog.verify_later()
        check(f'кръг {n}: проверката на копията довършена', catalog.wait_verified(300))
    finally:
        store.close()
    label = f'кръг {n} ({mode}, спрян след {delay:.2f} s{", завършил" if finished else ""})'
    ok, _ = verify(label, data, root, source, hashes, mode)
    # The same import again finishes the work and copies nothing twice.
    store, catalog = open_catalog(data, root)
    try:
        left = sorted(str(p) for p in source.iterdir() if p.suffix == '.fit')
        result = catalog.import_files(left, threading.Event(), lambda *a: None, forced_archive='frames', mode=mode)
        catalog.wait_verified(300)
    finally:
        store.close()
    ok &= check(f'{label}: повторният внос е без грешки', not result['errors'], str(result['errors'][:2]))
    again, stored = verify(label + ', след повторния внос', data, root, source, hashes, mode)
    ok &= again
    ok &= check(f'{label}: всеки оригинал е в архива точно веднъж',
                set(stored) == set(hashes.values()) and all(len(p) == 1 for p in stored.values()),
                str({v[:8]: len(p) for v, p in stored.items() if len(p) != 1}))
    print(('OK   ' if ok else 'FAIL ') + label + f' · възстановени записи {recovered["recorded"]}, махнати .partial {recovered["removed"]}', flush=True)
    shutil.rmtree(work, ignore_errors=True)


def main():
    if len(sys.argv) > 1 and sys.argv[1] == '--child':
        child(*sys.argv[2:6])
        return 0
    parser = argparse.ArgumentParser()
    parser.add_argument('--samples', type=Path, help='Папка с копия на FITS кадри. Използва се само за четене.')
    parser.add_argument('--rounds', type=int, default=50)
    parser.add_argument('--seed', type=int, default=None)
    parser.add_argument('--big', type=int, default=10, help='файлове по 40 MB')
    parser.add_argument('--small', type=int, default=400, help='файлове по 256 KB')
    args = parser.parse_args()
    seed = args.seed if args.seed is not None else random.randrange(1 << 30)
    rng = random.Random(seed)
    print(f'seed {seed}', flush=True)
    base = Path(tempfile.mkdtemp(prefix='astro-crash-check-'))
    try:
        pristine = base / 'Pristine'
        pristine.mkdir()
        if args.samples:
            hashes = {}
            for n, source in enumerate(sorted(args.samples.glob('*.fit'))):
                path = pristine / f'light_{n:04}.fit'
                shutil.copyfile(source, path)
                hashes[path.name] = sha256(path)
            if not hashes:
                parser.error('Няма .fit файлове в тестовата папка.')
        else:
            hashes = make_source(pristine, args.big, args.small)
        # How long a whole import takes, to spread the kills over all of it.
        durations = {}
        for mode in ('copy', 'move'):
            work = base / f'measure-{mode}'
            data, root, source = work / 'Data', work / 'Archive', work / 'Source'
            for folder in (data, root, source):
                folder.mkdir(parents=True)
            for name in hashes:
                os.link(pristine / name, source / name)
            process = subprocess.Popen([sys.executable, __file__, '--child', str(data), str(root), str(source), mode],
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8')
            process.stdout.readline()
            started = time.perf_counter()
            out, err = process.communicate()
            durations[mode] = time.perf_counter() - started
            if process.returncode:
                raise SystemExit(f'Вносът ({mode}) не завърши: {err.strip()[-500:]}')
            shutil.rmtree(work, ignore_errors=True)
        print('Цял внос с проверката: ' + ', '.join(f'{m} {d:.1f} s' for m, d in durations.items()), flush=True)
        for n in range(1, args.rounds + 1):
            mode = 'copy' if n % 2 else 'move'
            run_round(n, base, hashes, pristine, mode, rng.uniform(0, durations[mode] * 1.05))
    finally:
        shutil.rmtree(base, ignore_errors=True)
    print('\n' + ('Всички проверки минаха.' if not failures else f'Неуспешни: {len(failures)} (seed {seed})'))
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
