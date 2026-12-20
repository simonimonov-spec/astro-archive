"""Apply a downloaded, verified Beta 2 release after the program has closed, then start it again.

Runs from a temporary copy of the bundled Python (Backend/Foundation/updates.py install), so the
program's own .runtime can be replaced too. Data/, Plugins/ and data-location.json are never
touched. Changed files are saved first; any failure puts them back before the old program starts.
"""
import ctypes
from ctypes import wintypes
import hashlib
import json
import ntpath
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import zipfile

REQUIRED = {'start.pyw', 'Astro Archive Beta 2.cmd', '.runtime/python/pythonw.exe', 'Tools/apply_update.py'}
ROOT_FILES = {'start.pyw', 'Astro Archive Beta 2.cmd', 'README.md', 'LICENSE.txt', 'requirements.txt', 'requirements-lock.txt', 'release.json'}
PROGRAM_DIRS = {'Backend', 'Core', 'Interface', 'Rust', 'Tools', 'docs', '.runtime'}
PROTECTED = {'__pycache__'}  # Data/, Plugins/ and data-location.json are not in ROOT_FILES or PROGRAM_DIRS, so never written
MAX_UNPACKED = 4_000_000_000


def program_path(name):
    parts = name.split('/')
    if any(not part or part in {'.', '..'} or '\\' in part or ':' in part or ntpath.isreserved(part)
           or part.casefold() in PROTECTED for part in parts):
        raise ValueError('Невалиден програмен път в обновяването: ' + name)
    if name not in ROOT_FILES and (len(parts) == 1 or parts[0] not in PROGRAM_DIRS):
        raise ValueError('Неочакван файл в обновяването: ' + name)
    return Path(*parts)


def destination(root, relative):
    target = root / relative
    for path in (target, *target.parents):
        if path == root:
            break
        try:
            metadata = path.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(metadata.st_mode) or getattr(metadata, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError('Обновяването не може да записва през връзка: ' + str(path))
    return target


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def prepare(root, stage, package, expected):
    """Unpack into stage/incoming and save every file that will change into stage/backup."""
    incoming, backup = stage / 'incoming', stage / 'backup'
    for tree in (incoming, backup):
        if tree.exists():
            shutil.rmtree(tree)
        tree.mkdir()
    names, seen, changes = set(), set(), []
    with package.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
            raise ValueError('Контролната сума на изтегления пакет не съвпада.')
        stream.seek(0)
        with zipfile.ZipFile(stream) as archive:
            entries = archive.infolist()
            folders = {entry.filename.partition('/')[0] for entry in entries}
            if (len(folders) != 1 or not next(iter(folders)).startswith('AstroArchive2_')
                    or sum(entry.file_size for entry in entries) > MAX_UNPACKED):
                raise ValueError('Неочаквана структура на Windows пакета.')
            for entry in entries:
                name = entry.filename.partition('/')[2]
                if entry.is_dir() or not name:
                    continue
                relative = program_path(name)
                if name.casefold() in seen or stat.S_ISLNK(entry.external_attr >> 16):
                    raise ValueError('Повторен файл или връзка в пакета: ' + name)
                names.add(name)
                seen.add(name.casefold())
                target = destination(root, relative)
                staged = incoming / relative
                staged.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(entry) as source, staged.open('xb') as output:
                    shutil.copyfileobj(source, output, 4 << 20)
                existed = target.exists()
                if existed:
                    if target.stat().st_size == staged.stat().st_size and digest(staged) == digest(target):
                        continue
                    saved = backup / relative
                    saved.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(target, saved)
                changes.append((name, existed))
    if not REQUIRED <= names:
        raise ValueError('В Windows пакета липсват необходими програмни файлове.')
    return changes


def restore(root, stage, pending):
    for name, existed in reversed(json.loads(pending.read_text(encoding='utf-8'))):
        target = destination(root, program_path(name))
        if existed:
            saved = stage / 'backup' / program_path(name)
            if target.is_file() and digest(target) == digest(saved):
                continue
            temporary = stage / 'restore.tmp'
            shutil.copy2(saved, temporary)
            os.replace(temporary, target)
        else:
            target.unlink(missing_ok=True)
    pending.unlink()


def apply(root, stage, package, expected):
    pending = stage / 'pending.json'
    if pending.exists():
        restore(root, stage, pending)
    changes = prepare(root, stage, package, expected)
    temporary = stage / 'pending.tmp'
    with temporary.open('w', encoding='utf-8') as stream:
        json.dump(changes, stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, pending)
    try:
        for name, _ in changes:
            target = destination(root, program_path(name))
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(stage / 'incoming' / program_path(name), target)
        pending.unlink()
    except Exception:
        restore(root, stage, pending)
        raise


def wait_for(pid):
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if handle:
        try:
            if kernel.WaitForSingleObject(handle, 120000) != 0:
                raise RuntimeError('Програмата все още работи. Затвори я и опитай обновяването отново.')
        finally:
            kernel.CloseHandle(handle)


def start(root):
    subprocess.Popen([str(root / '.runtime' / 'python' / 'pythonw.exe'), str(root / 'start.pyw')], cwd=root,
                     creationflags=0x00000008 | 0x00000200)  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


def run(pid, root, package, expected):
    stage = Path(__file__).resolve().parent
    wait_for(pid)
    try:
        apply(root, stage, package, expected)
        (stage / 'done').write_text('ok', encoding='utf-8')
    finally:
        start(root)  # the new program, or the old one after a restore


if __name__ == '__main__':
    try:
        run(int(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4])
    except Exception as error:
        ctypes.windll.user32.MessageBoxW(0, str(error), 'Astro Archive | Обновяването е спряно', 0x10)
        sys.exit(1)
