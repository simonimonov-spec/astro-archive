"""Location of the single archive database folder: pointer file and move applied at next start.

Reading the location never moves anything. The move itself runs only through
apply_pending(), which the desktop host calls once at start, before any Store exists.
"""
from __future__ import annotations
import json, os, shutil, sqlite3
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
CACHE=ROOT/'Data'  # Beta 2: its own data
POINTER=ROOT/'data-location.json'
DATABASE='catalog.sqlite3'
# Exact database file names; never match by prefix (catalog.sqlite3.bak must stay put).
DATABASE_FILES=(DATABASE,DATABASE+'-wal',DATABASE+'-shm',DATABASE+'-journal')
# Program-owned entries that travel with the database. Everything else
# (browser, window placement, desktop session, launcher files, Updates, user files) stays put.
OWNED_FILES=('profile.json','profile.backup.json','profile.history.json','archive-check.json','viewer-preferences.json','plugin-catalog.json')
OWNED_DIRS=('Reports','Coverage','Recovery','Backups','Trash','TrashPreview','Exports','PluginWork','Plugins','RemovedPlugins')

def _write(pointer:Path,value):
    from Backend.Foundation.runtime import atomic_json
    atomic_json(pointer,value)

def _read(pointer:Path):
    try:
        value=json.loads(Path(pointer).read_text(encoding='utf-8-sig'))
    except (OSError,ValueError):return {}
    return value if isinstance(value,dict) else {}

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
    _write(pointer,dict(version=1,folder=folder,pending=str(resolved),lastError=None))
    return dict(pending=str(resolved),restartRequired=True)

def request_default(archives:list,pointer:Path=None,default:Path=None)->dict:
    """Return to the default folder at next start. When the database is already
    there, only a waiting move is dropped. Never copies or deletes."""
    pointer,default=_paths(pointer,default)
    if _same(current_folder(pointer,default),default):
        _write(pointer,dict(version=1,folder=None,pending=None,lastError=None))
        return dict(pending=None,restartRequired=False)
    return request_move(default,archives,pointer,default)

def _count(path:Path):
    db=sqlite3.connect(path)
    try:
        check=db.execute('PRAGMA integrity_check').fetchone()[0]
        return check,db.execute('SELECT count(*) FROM files').fetchone()[0]
    finally:db.close()

def _is_link(path:Path):
    return path.is_symlink() or getattr(path,'is_junction',lambda:False)()

def _owned(source:Path):
    """Program-owned entries present in the source, refusing links anywhere inside them."""
    entries=[]
    for name in OWNED_FILES+OWNED_DIRS:
        entry=source/name
        if not (entry.exists() or entry.is_symlink()):continue
        if _is_link(entry):raise OSError(f'{name} е връзка към друга папка.')
        if entry.is_dir():
            for root,dirs,files in os.walk(entry):
                for item in dirs+files:
                    if _is_link(Path(root)/item):raise OSError(f'{name} съдържа връзка към друга папка.')
        entries.append(entry)
    return entries

def _files(path:Path):
    from Backend.Foundation.runtime import digest
    if path.is_file():return {'':(path.stat().st_size,digest(path))}
    result={}
    for root,dirs,files in os.walk(path):
        for name in dirs:result[str((Path(root)/name).relative_to(path))+os.sep]=None
        for name in files:
            item=Path(root)/name
            result[str(item.relative_to(path))]=(item.stat().st_size,digest(item))
    return result

def _copy(source:Path,target:Path,created:list):
    entries=_owned(source)
    src=sqlite3.connect(source/DATABASE)
    try:
        created.append(target/DATABASE)
        dst=sqlite3.connect(target/DATABASE)
        try:src.backup(dst)
        finally:dst.close()
    finally:src.close()
    copied=[]
    for entry in entries:
        destination=target/entry.name
        if destination.exists():raise OSError(f'Целта вече съдържа {entry.name}.')
        created.append(destination);copied.append(entry.name)
        if entry.is_dir():shutil.copytree(entry,destination,copy_function=lambda a,b:shutil.copy2(a,b))
        else:shutil.copy2(entry,destination)
    original=_count(source/DATABASE);copy=_count(target/DATABASE)
    if copy[0]!='ok' or original[1]!=copy[1]:raise OSError('Копието на базата не съвпада с оригинала.')
    for name in copied:
        if _files(source/name)!=_files(target/name):raise OSError(f'Копието на {name} не съвпада с оригинала.')
    return copied

def _cleanup(created:list):
    for path in created:
        try:
            if path.is_dir() and not _is_link(path):shutil.rmtree(path,ignore_errors=True)
            else:
                path.unlink(missing_ok=True)
                if path.name==DATABASE:
                    for name in DATABASE_FILES[1:]:(path.parent/name).unlink(missing_ok=True)
        except OSError:pass

def _archives(folder:Path):
    try:value=json.loads((folder/'profile.json').read_text(encoding='utf-8-sig'))
    except (OSError,ValueError):return []
    archives=value.get('archives') if isinstance(value,dict) else None
    return archives if isinstance(archives,list) else []

def apply_pending(pointer:Path=None,default:Path=None)->Path:
    """Perform a recorded move. Call exactly once at start, before any Store is created."""
    pointer,default=_paths(pointer,default)
    data=_read(pointer)
    folder=_text(data.get('folder'));target=_text(data.get('pending'))
    current=Path(folder) if folder else default
    if not target:return current
    created=[]
    try:
        if not (current/DATABASE).is_file():raise OSError('Няма база данни за преместване.')
        home=_same(Path(target),default)
        resolved=check_target(Path(target),_archives(current),current,default)
        if home:resolved.mkdir(parents=True,exist_ok=True)
        copied=_copy(current,resolved,created)
        # Back home the pointer names no folder, like before the first move.
        _write(pointer,dict(version=1,folder=None if home else str(resolved),pending=None,lastError=None))
    except Exception as error:
        _cleanup(created)
        try:_write(pointer,dict(version=1,folder=folder,pending=None,lastError=str(error) or type(error).__name__))
        except Exception:pass
        return current
    # The pointer now names the new folder: only now remove the old copies.
    # Delete only the exact database files and the program-owned entries that were copied.
    for name in [*DATABASE_FILES,*copied]:
        entry=current/name
        try:
            if entry.is_dir() and not _is_link(entry):shutil.rmtree(entry,ignore_errors=True)
            else:entry.unlink(missing_ok=True)
        except OSError:pass
    return resolved
