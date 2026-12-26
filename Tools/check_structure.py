"""Phase 3 (docs/PLAN-Rust-storage.md): Python and Rust give the same path of a file.

    python Tools/check_structure.py [--files 3000] [--seed N]

Compares destination() of Backend/Archive/structure.py with Storage.dll's (structure.rs) for
every built-in template, the old layouts without a style and layouts with the formulas a user
may write, each over made-up files (random values of every kind a record may hold, odd file
names, coordinates for the constellation) and the records of the live catalogue, read only.
Where Rust answers it must give Python's path exactly; where it leaves a file to Python it is
counted (the share of such files is printed)."""
from __future__ import annotations
import argparse
import copy
import json
from pathlib import Path
import random
import sqlite3
import sys
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from Backend.Archive import templates  # noqa: E402
from Backend.Archive.structure import destination  # noqa: E402
from Core.storage_native import destinations  # noqa: E402

TEXTS = ['M42', 'NGC 7000', ' M31 ', 'Sh2-155', 'Неизвестен обект', '', ' ', 'a/b', 'x:y', 'CON', 'com1', 'nul.txt',
         'Шарп — 2', 'α Ori', '...', 'a.', 'Very long name ' * 12, 'light', 'Dark frame', 'FLAT', 'Bias', '0', '-0',
         '1_000', ' 12.5 ', '1e3', 'inf', 'nan', 'True', '٣', '2026-10-25', '2026-1-5', '20261025', '２０２６-10-01']
NUMBERS = [0, 1, -1, 300, 300.0, 0.5, -10, -10.25, 120.0, 1e-5, 1e20, 123456.5, 1234567.0, 2.5e-7, 99999.95, -0.0,
           7, 1.0, 0.1 + 0.2, 10**25, True, False]


def value(rng, depth=0):
    roll = rng.random()
    if roll < 0.35:
        return rng.choice(TEXTS)
    if roll < 0.7:
        return rng.choice(NUMBERS)
    if roll < 0.8:
        return None
    if roll < 0.9 and depth == 0:
        return [value(rng, 1) for _ in range(rng.randrange(3))]
    if depth == 0:
        return {'kind': value(rng, 1), 'label': value(rng, 1)}
    return rng.choice(TEXTS)


def angle(rng, hours):
    roll = rng.random()
    if roll < 0.4:
        return round(rng.uniform(0, 360) if hours is None else rng.uniform(-90, 90), 4)
    if roll < 0.8:
        a, b, c = rng.randrange(24 if hours else 90), rng.randrange(60), round(rng.uniform(0, 60), 2)
        sign = '-' if not hours and rng.random() < 0.3 else ''
        return rng.choice([f'{sign}{a} {b} {c}', f'{sign}{a}:{b}:{c}', f"{sign}{a}h{b}m{c}s" if hours else f"{sign}{a}°{b}'{c}\"",
                           f'{sign}{a},{b}'])
    return rng.choice(TEXTS + NUMBERS)


def made_up(rng):
    headers = {}
    for key in ('IMAGETYP', 'FRAME', 'INSTRUME', 'GAIN', 'CCD-TEMP', 'XBINNING', 'YBINNING', 'FILTER', 'EXPTIME', 'DATE-OBS', 'OBJECT'):
        if rng.random() < 0.5:
            headers[key] = value(rng)
    if rng.random() < 0.6:
        headers['RA'], headers['DEC'] = angle(rng, None), angle(rng, False)
    if rng.random() < 0.4:
        headers['OBJCTRA'], headers['OBJCTDEC'] = angle(rng, True), angle(rng, False)
    meta = dict(headers=headers)
    for key in ('object', 'telescope', 'night', 'filter', 'sensor', 'exposure', 'frames', 'totalExposure', 'kind', 'created',
                'observed', 'size', 'otype', 'plan', 'tag', 'sourceStackCount', 'telescopes', 'resolution', 'INSTRUME', 'GAIN'):
        if rng.random() < 0.6:
            meta[key] = value(rng)
    if rng.random() < 0.3:
        meta['tag'] = {'kind': rng.choice(TEXTS), 'label': 'x'}
    if rng.random() < 0.3:
        meta['manual'] = {rng.choice(['object', 'telescope', 'night', 'filter', 'nope', 'camera']): rng.choice(TEXTS + [5, None])
                          for _ in range(rng.randrange(1, 3))}
    stem = rng.choice(['light_001', 'M42 Ha 300s', 'a', '.hidden', 'x.y.z', 'IMG 1', 'file.', 'Шарп', 'nul', 'com1'])
    suffix = rng.choice(['.fit', '.FITS', '.fts', '.xisf', '.cr2', '.ser', '.mp4', '.tif', '.png', '.json', '.txt', '.pdf', '',
                         '.unknown', '.Fit '])
    name = rng.choice([stem + suffix, stem + suffix, 'desktop.ini'])
    return meta, name


def layouts():
    out = {f'шаблон {key}': copy.deepcopy(t['structure']) for key, t in templates.TEMPLATES.items()}
    out.update({f'стар {kind}': templates.legacy_structure(kind) for kind in ('frames', 'stacks', 'photos')})
    custom = dict(style='tree', fileFormula='{basename}_{exposure:0.0}s{extension}', levels=[
        dict(formula='{constellation}'), dict(formula='{camera} {gain} {binning}'), dict(formula='{imagetype} · {year}'),
        dict(formula='{tag} {otype} {plan} {kind}'), dict(formula='{EXPTIME:0.##} / {GAIN:0.00} / {FILTER} {missing}'),
        dict(formula='{realTelescope}|{size}|{frames}|{totalExposure}'), dict(formula='{{object}} {DATE-OBS} { } {x:y:z}')])
    out['ръчна: всички полета'] = custom
    out['ръчна без стил'] = {k: v for k, v in custom.items() if k != 'style'}
    out['ръчна: формули, които Python смята сам'] = dict(style='tree', fileFormula='{filename}',
                                                       levels=[dict(formula='{=exposure*2}'), dict(formula="object + '_' + night"),
                                                               dict(formula='{DATE-OBS:yyyy-MM}')])
    return out


def live_records():
    path = ROOT / 'Data' / 'catalog.sqlite3'
    if not path.exists():
        return []
    db = sqlite3.connect(f'file:{quote(path.as_posix())}?mode=ro', uri=True)
    try:
        rows = db.execute('SELECT relative, meta FROM files WHERE deleted=0').fetchall()
    finally:
        db.close()
    return [(json.loads(meta), Path(relative).name) for relative, meta in rows]


def python_path(meta, name, layout):
    try:
        return destination(None, None, meta, name, layout).as_posix()
    except Exception as error:  # Rust must then leave the file to Python
        return f'<{type(error).__name__}>'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--files', type=int, default=3000)
    parser.add_argument('--seed', type=int, default=None)
    args = parser.parse_args()
    seed = args.seed if args.seed is not None else random.randrange(1 << 30)
    rng = random.Random(seed)
    items = [made_up(rng) for _ in range(args.files)]
    live = live_records()
    print(f'seed {seed}; измислени файлове {len(items)}, записи от каталога {len(live)}', flush=True)
    failures = 0
    for label, layout in layouts().items():
        everything = items + live
        rust = destinations(layout, everything)
        differ, left = [], 0
        for (meta, name), got in zip(everything, rust):
            if got is None:
                left += 1
                continue
            expected = python_path(meta, name, layout)
            if got != expected:
                differ.append((name, meta, expected, got))
        status = 'OK  ' if not differ else 'FAIL'
        print(f'{status} {label}: {len(everything) - left} от {len(everything)} пътя от Rust, '
              f'{left} оставени на Python, разлики {len(differ)}', flush=True)
        for name, meta, expected, got in differ[:3]:
            print(f'       {name!r} {json.dumps(meta, ensure_ascii=False, default=str)[:300]}\n'
                  f'       Python: {expected!r}\n       Rust:   {got!r}')
        failures += bool(differ)
    print('\n' + ('Всички пътища съвпадат.' if not failures else f'Неуспешни подредби: {failures} (seed {seed})'))
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
