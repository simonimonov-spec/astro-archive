"""Create and check an offline recovery set of a local Astro Archive installation.

Run with the program closed. The selected destination must not exist. Keep the
manifest and the backup private. A recovery exercise never changes the active profile.
"""
import argparse
import contextlib
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Backend.Foundation import datalocation as loc
from Backend.Foundation.runtime import digest, within


def _database(path):
    return contextlib.closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True))


def _catalog(data, archives, checks):
    with _database(data / loc.DATABASE) as db:
        if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
            raise ValueError('Невалиден каталог.')
        count = unknown = 0
        for table in ('files', 'assets'):
            for archive, rel, expected in db.execute(f'SELECT archive,relative,fingerprint FROM {table} WHERE deleted=0'):
                folder = archives.get(archive)
                value = checks.get((Path(folder) / rel).as_posix()) if folder else None
                if not value or (expected and value != expected):
                    raise ValueError(f'Липсващ или променен файл: {archive}/{rel}')
                count += 1
                unknown += not expected
    return dict(records=count, withoutBaseline=unknown)


def create(data, dest):
    data = data.resolve(strict=True)
    dest = dest.resolve()
    profile = json.loads((data / 'profile.json').read_text(encoding='utf-8-sig'))
    roots = {}
    for entry in profile['archives']:
        if entry.get('storage') == 'reference' or entry.get('sharedSource') or entry.get('ownerPlugin'):
            raise ValueError('Външен архив. Отделно копирай оригиналите на външните архиви.')
        if entry.get('path'):
            root = Path(entry['path'])
            if loc._is_link(root) or not root.is_absolute() or not root.is_dir():
                raise ValueError('Недостъпен локален архив.')
            roots[entry['id']] = root.resolve(strict=True)
    if any(loc._overlap(dest, p) for p in (data, *roots.values())):
        raise ValueError('Копието трябва да е извън базата и архивите.')
    if any(loc._overlap(data, p) for p in roots.values()):
        raise ValueError('Базата и архивите се припокриват.')
    dest.mkdir()
    target = dest / 'Data'
    target.mkdir()
    checks, archives = {}, {}

    def record(path, value):
        checks[path.relative_to(dest).as_posix()] = value

    loc.copy_catalog(data, target)
    for entry in data.iterdir():
        if entry.name in (*loc.DATABASE_FILES, *loc.OWNED_FILES, *loc.OWNED_DIRS, '.astro-beta2.session'):
            continue
        loc.copy_entry(entry, target / entry.name)
    for path in target.rglob('*'):
        if path.is_file():
            record(path, digest(path))
    for n, (ident, root) in enumerate(roots.items()):
        archives[ident] = f'Archive-{n+1}'
        loc.copy_entry(root, dest / archives[ident], record)
    stats = _catalog(target, archives, checks)
    manifest = dict(version=1, archives=archives, files=checks, **stats)
    with (dest / 'manifest.json').open('x', encoding='utf8') as stream:
        json.dump(manifest, stream, ensure_ascii=False, indent=2)
    return stats


def verify(dest):
    dest = dest.resolve(strict=True)
    manifest = json.loads(within(dest, 'manifest.json').read_text(encoding='utf8'))
    if manifest.get('version') != 1 or 'Data/catalog.sqlite3' not in manifest['files']:
        raise ValueError('Невалиден опис на копието.')
    for rel, expected in manifest['files'].items():
        if digest(within(dest, rel)) != expected:
            raise ValueError(f'Променен файл в копието: {rel}')
    return _catalog(dest / 'Data', manifest['archives'], manifest['files'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    parser.add_argument('--create-from', type=Path, metavar='DATA')
    args = parser.parse_args()
    if args.create_from:
        create(args.create_from, args.destination)
    print(verify(args.destination))
