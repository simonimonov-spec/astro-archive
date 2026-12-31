"""Switch to a verified catalogue copy on normal shutdown while holding the session lock.
Keep the previous folder intact. An incomplete destination is never selected."""
from __future__ import annotations
import json, os, shutil, sqlite3
from pathlib import Path

from Backend.Foundation.home import HOME, ROOT
CACHE=HOME/'Data'  # Beta 2: its own data
POINTER=HOME/'data-location.json'
DATABASE='catalog.sqlite3'
# Exact database file names; never match by prefix (catalog.sqlite3.bak must stay put).
DATABASE_FILES=(DATABASE,DATABASE+'-wal',DATABASE+'-shm',DATABASE+'-journal')
# Program-owned entries that travel with the database. Everything else
# (browser, window placement, desktop session, launcher files, Updates, user files) stays put.
OWNED_FILES=('protection.json','profile.json','profile.backup.json','profile.history.json','archive-check.json','viewer-preferences.json','plugin-catalog.json')
OWNED_DIRS=('Journal','Reports','Coverage','Recovery','Backups','Trash','TrashPreview','Exports','PluginWork','Plugins','RemovedPlugins')

def _write(pointer:Path,value):
    from Backend.Foundation.runtime import atomic_json
    atomic_json(pointer,value)

def _read(pointer:Path):
    try:
        value=json.loads(Path(pointer).read_text(encoding='utf-8-sig'))
    except FileNotFoundError:return {}
    if not isinstance(value,dict) or 'folder' not in value:raise ValueError('Невалиден указател на базата.')
    return value

def _text(value):
    return value if isinstance(value,str) and value.strip() else None

def _paths(pointer,default):
    return (Path(pointer) if pointer else POINTER),(Path(default) if default else CACHE)

def _same(a:Path,b:Path):
    try:return Path(a).resolve()==Path(b).resolve()
    except OSError:return False

def current_folder(pointer:Path=None,default:Path=None)->Path:
    """Read-only: the folder named by the pointer, or the default. Never moves or creates anything."""
    pointer,default=_paths(pointer,default)
    folder=_text(_read(pointer).get('folder'))
    current=Path(folder) if folder else default
    if folder and not _same(current,default) and not current.is_dir():
        raise ValueError(f'Папката с базата данни не е намерена: {current}. Свържи диска или върни мястото по подразбиране.')
    return current

def startup_folder():
    """При старт не замествай нечетим указател с празен каталог."""
    try:
        data = json.loads(POINTER.read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        data = {'folder': None}
    if not isinstance(data, dict) or 'folder' not in data:
        raise ValueError(f'Невалидно местоположение в {POINTER}')
    folder = data.get('folder')
    if folder is not None and (not _text(folder) or not Path(folder).is_absolute()):
        raise ValueError(f'Невалидна папка в {POINTER}')
    if folder is None:
        CACHE.mkdir(parents=True, exist_ok=True)
    return Path(folder or CACHE).resolve(strict=True)


def check_recovery(folder, state):
    """SQLite възстановява журнала при отваряне. Не изтривай WAL или временни файлове."""
    path = folder / DATABASE
    if not path.is_file():
        if (state != 2 or folder != CACHE.resolve() or (folder / 'profile.backup.json').exists()
                or (folder / 'profile.history.json').exists()
                or ((folder / 'profile.json').exists() and not _language_only(folder))
                or any((folder / name).exists() for name in DATABASE_FILES[1:])):
            raise ValueError(f'Липсва каталогът {path}. Няма да се създаде празна база.')
        return None
    if path.stat().st_size == 0:
        raise ValueError(f'Каталогът е празен: {path}')
    db = sqlite3.connect(path.as_uri() + '?mode=rw', uri=True)
    try:
        db.execute('PRAGMA query_only=ON')
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'files' not in tables:
            raise ValueError(f'Липсва таблицата на кадрите в {path}')
        staged = db.execute("SELECT count(*) FROM trash WHERE state='staged'").fetchone()[0] if 'trash' in tables else 0
        if (state != 0 or staged) and db.execute('PRAGMA quick_check(1)').fetchone() != ('ok',):
            raise ValueError(f'Каталогът не премина проверката: {path}')
    finally:
        db.close()
    return staged if state == 1 or staged else None


def _language_only(folder):
    """Първоначалният избор на език може да предхожда създаването на базата."""
    data = json.loads((folder / 'profile.json').read_text(encoding='utf-8-sig'))
    return (isinstance(data, dict) and set(data) == {'preferences'}
            and isinstance(data['preferences'], dict) and set(data['preferences']) == {'languageId'}
            and isinstance(data['preferences']['languageId'], str))


def pending(pointer:Path=None)->str|None:
    """Read-only: the folder waiting to become the database folder at next start."""
    pointer,_=_paths(pointer,None)
    return _text(_read(pointer).get('pending'))

def last_error(pointer:Path=None)->str|None:
    """Read-only: why the last recorded move failed at start, or None."""
    pointer,_=_paths(pointer,None)
    return _text(_read(pointer).get('lastError'))

def _is_network(path:Path):
    text=str(path)
    if text.startswith('\\\\') or text.startswith('//'):return True
    if os.name=='nt':
        try:
            import ctypes
            anchor=Path(text).anchor
            return bool(anchor) and ctypes.windll.kernel32.GetDriveTypeW(anchor)==4
        except (OSError,AttributeError):return False
    return False

_CLOUD_PARTS={'dropbox','google drive','my drive','iclouddrive'}

def _is_cloud(path:Path):
    parts={part.lower() for part in Path(path).parts}
    if parts&_CLOUD_PARTS:return True
    for name in ('OneDrive','OneDriveConsumer','OneDriveCommercial'):
        root=os.environ.get(name)
        if not root:continue
        try:
            if Path(path).resolve().is_relative_to(Path(root).resolve()):return True
        except OSError:pass
    return False

def _overlap(a:Path,b:Path):
    return a==b or a.is_relative_to(b) or b.is_relative_to(a)

def _check_default(default:Path,archives:list,current:Path=None)->Path:
    """Moving back to the default folder inside the program. It may already hold
    launcher and browser files, but none of the files that travel with the database."""
    resolved=Path(default).resolve()
    if resolved.exists() and not resolved.is_dir():raise ValueError('На мястото на папката има файл.')
    for archive in archives or []:
        path=archive.get('path') if isinstance(archive,dict) else None
        if not _text(path):continue
        if _overlap(resolved,Path(path).resolve()):raise ValueError('Папката не може да е вътре в архив или да съдържа архив.')
    if current is not None and _overlap(resolved,Path(current).resolve()):raise ValueError('Базата данни вече е в папката по подразбиране.')
    if resolved.is_dir() and any(_exists(resolved/name) for name in DATABASE_FILES+OWNED_FILES+OWNED_DIRS):
        raise ValueError('Папката по подразбиране още съдържа файлове на базата данни.')
    return resolved

def _exists(path:Path):
    return path.exists() or path.is_symlink()

def check_target(target:Path,archives:list,current:Path=None,default:Path=None)->Path:
    """The target must be an existing, empty, local folder outside the program and every archive.
    The only exception is ``default``, the default folder: see _check_default."""
    from Backend.Archive import archives as archive_model
    raw=Path(target)
    if default is not None and _same(raw,default):return _check_default(raw,archives,current)
    if _is_network(raw) or _is_cloud(raw):raise ValueError('Папката не може да е на мрежов или облачен диск.')
    if not raw.is_dir():raise ValueError('Папката не съществува.')
    resolved=raw.resolve()
    if _is_network(resolved) or _is_cloud(resolved):raise ValueError('Папката не може да е на мрежов или облачен диск.')
    if resolved==Path(resolved.anchor):raise ValueError('Избери папка, а не цял диск.')
    if _overlap(resolved,ROOT.resolve()):raise ValueError('Папката не може да е в папката на програмата.')
    if _overlap(resolved,Path(archive_model.PROGRAM_ARCHIVES).resolve()):raise ValueError('Папката не може да е в архивите на програмата.')
    for archive in archives or []:
        path=archive.get('path') if isinstance(archive,dict) else None
        if not _text(path):continue
        if _overlap(resolved,Path(path).resolve()):raise ValueError('Папката не може да е вътре в архив или да съдържа архив.')
    if current is not None and _overlap(resolved,Path(current).resolve()):raise ValueError('Новата папка се припокрива с текущата папка на базата данни.')
    if any(resolved.iterdir()):raise ValueError('Избери празна папка за базата данни.')
    return resolved

def request_move(target:Path,archives:list,pointer:Path=None,default:Path=None)->dict:
    """Validate and record the move for the next start. Reads the pointer only; never copies or deletes."""
    pointer,default=_paths(pointer,default)
    current=current_folder(pointer,default)
    resolved=check_target(target,archives,current,default)
    folder=_text(_read(pointer).get('folder'))
    _write(pointer,dict(version=2,folder=folder,pending=str(resolved),lastError=None))
    return dict(pending=str(resolved),restartRequired=True)

def request_default(archives:list,pointer:Path=None,default:Path=None)->dict:
    """Return to the default folder at next start. When the database is already
    there, only a waiting move is dropped. Never copies or deletes."""
    pointer,default=_paths(pointer,default)
    if _same(current_folder(pointer,default),default):
        _write(pointer,dict(version=1,folder=None,pending=None,lastError=None))
        return dict(pending=None,restartRequired=False)
    return request_move(default,archives,pointer,default)

def _is_link(path):
    return path.is_symlink() or path.is_junction()


def copy_entry(source, target, record=None):
    """Exclusive recursive copy. Reject links and verify every file against the input stream."""
    from Backend.Foundation.runtime import digest, stream_digest
    if _is_link(source):
        raise ValueError(f'Връзки не се копират: {source}')
    if source.is_dir():
        target.mkdir()
        for child in source.iterdir():
            copy_entry(child, target / child.name, record)
        return
    if not source.is_file():
        raise ValueError(f'Неподдържан файл: {source}')
    before = source.stat()
    with source.open('rb') as src, target.open('xb') as dst:
        value = stream_digest(src, None, dst)
        dst.flush()
        os.fsync(dst.fileno())
    after = source.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns) or digest(target) != value:
        raise OSError(f'Копието не съвпада: {source}')
    shutil.copystat(source, target)
    if record:record(target, value)


def copy_catalog(source, target):
    """The source is closed by the application, still under its single-instance lock."""
    import contextlib
    database = source / DATABASE
    if not database.is_file() or _is_link(database):
        raise ValueError('Липсва локална база за копиране.')
    for name in OWNED_FILES + OWNED_DIRS:
        if _exists(source / name):
            copy_entry(source / name, target / name)
    dest = target / DATABASE
    if any(_exists(target / name) for name in DATABASE_FILES):
        raise FileExistsError('Целта вече съдържа база.')
    with dest.open('xb'):
        pass
    with (contextlib.closing(sqlite3.connect(database.as_uri()+'?mode=ro', uri=True)) as src,
          contextlib.closing(sqlite3.connect(dest)) as dst):
        src.backup(dst)
        dst.execute('PRAGMA journal_mode=DELETE')
        if dst.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
            raise OSError('Копието не премина проверката за цялост.')
        for table in ('files','assets','trash'):
            query = f'SELECT count(*) FROM {table}'
            if src.execute(query).fetchone() != dst.execute(query).fetchone():
                raise OSError(f'Разлика в таблица {table}.')


def apply_pending(active, pointer=None, default=None):
    """Only honour requests made by the non-destructive copy workflow."""
    pointer, default = _paths(pointer, default)
    data = _read(pointer)
    target = _text(data.get('pending'))
    if not target:
        return
    current = current_folder(pointer, default)
    if not _same(active, current):
        raise ValueError('Мястото на базата е променено по време на работа.')
    try:
        if data.get('version') != 2:
            raise ValueError('Стара незавършена заявка. Избери отново папка за базата.')
        settings = json.loads((current / 'profile.json').read_text(encoding='utf-8-sig'))
        resolved = check_target(Path(target), settings['archives'], current, default)
        resolved.mkdir(parents=True, exist_ok=True)
        copy_catalog(current, resolved)
        _write(pointer, dict(version=2, folder=None if _same(resolved, default) else str(resolved),
                             pending=None, lastError=None))
    except Exception as error:
        _write(pointer, dict(data, pending=None, lastError=str(error)))
        raise ValueError(f'Базата остава в предишната папка. {error}') from error
