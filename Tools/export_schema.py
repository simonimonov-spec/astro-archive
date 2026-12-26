"""Write the catalogue schema of Backend/Foundation/runtime.py into Rust/Storage/schema/.

Storage.dll embeds these files, so the Rust migrations run exactly the SQL the Python ones do.
    python Tools/export_schema.py          write the files
    python Tools/export_schema.py --check  exit 1 when the files differ from runtime.py
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from Backend.Foundation.runtime import DRAIN_SEARCH, MIGRATIONS, SCHEMA  # noqa: E402

FOLDER = ROOT / 'Rust' / 'Storage' / 'schema'


def expected():
    files = {'schema.sql': SCHEMA, 'drain_search.sql': DRAIN_SEARCH}
    files.update({f'migration_{number:02}.sql': step for number, step in enumerate(MIGRATIONS, 1)})
    return files


def main():
    files = expected()
    if '--check' in sys.argv:
        stale = [name for name, text in files.items()
                 if not (FOLDER / name).is_file() or (FOLDER / name).read_bytes() != text.encode('utf-8')]
        extra = [p.name for p in FOLDER.glob('migration_*.sql') if p.name not in files] if FOLDER.is_dir() else []
        if stale or extra:
            print('Различни от runtime.py:', ', '.join(stale + extra))
            return 1
        print(f'Схемата съвпада ({len(MIGRATIONS)} миграции).')
        return 0
    FOLDER.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (FOLDER / name).write_bytes(text.encode('utf-8'))
    (FOLDER / 'count.txt').write_text(str(len(MIGRATIONS)), encoding='ascii')
    print(f'Записани {len(files)} файла в {FOLDER}.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
