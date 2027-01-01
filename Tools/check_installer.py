"""The installer from end to end: a real package, its own window and the real program, started after each step.

    python Tools/check_installer.py <AstroArchiveSetup.exe> <private.pem> <earlier release.zip> [packages [part]]

The .exe is a test build, made with ASTRO_SETUP_TEST_KEY = the public half of <private.pem>:
    python -c "import sys; sys.path.insert(0, 'Tools'); import describe_release as d; d.new_key('test.pem', 'test.pub')"
Such a build has folders and a registry branch of its own (Rust/Installer/src/system.rs, `test`), and everything here runs
on desktops that are not shown: the real program, its shortcuts and its settings are never touched. Needs 5 GB. The new
packages are made from this folder; with [packages], a folder, they stay there for the next time. Two parts, together or the named one:
  update   the earlier release, unpacked by hand and with the user's files in it -> the new one; then the program, open,
           finds a newer one itself, closes, is updated and opens again; a repair; the removal leaves the user's files
  install  a new one in a guarded folder, through the process with the rights, with the data elsewhere and the archives
           of Beta 1.x linked; the internet goes in the middle; the power goes in the middle; the data to the Recycle Bin
"""
import contextlib
import copy
import ctypes
from ctypes import wintypes as w
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import winreg
import zipfile
import zlib
from concurrent.futures import ThreadPoolExecutor

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'Tools'))
sys.stdout.reconfigure(encoding='utf-8', line_buffering=True)
user32, kernel32 = ctypes.WinDLL('user32', use_last_error=True), ctypes.WinDLL('kernel32', use_last_error=True)
user32.SendMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, ctypes.c_void_p]
user32.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
user32.CreateDesktopW.restype = w.HANDLE
user32.WindowFromPoint.argtypes, user32.WindowFromPoint.restype = [w.POINT], w.HWND
UNINSTALL = r'Software\Microsoft\Windows\CurrentVersion\Uninstall\AstroArchive'
DESKTOP, MENU, PROGRAMS, LOCAL, DOWNLOADS = 'B4BFCC3A', 'A77F5D77', '905E63B6', 'F1B32785', '374DE290'  # as system.rs calls them
LANGUAGE, INSTALL, UPDATE, ASK_REMOVE, REMOVE, STOP, OPEN, REPAIR, RETRY, SHORTCUT, WITH_DATA, PLACE, HOME, LEAVE = \
    100, 103, 104, 105, 107, 108, 109, 110, 111, 115, 117, 118, 119, 120
failures, began = [], time.monotonic()


def check(name, good, more=''):
    print(f'{time.monotonic() - began:4.0f} s  ' + ('OK   ' if good else 'ГРЕШКА ') + name + ('' if good else f'  [{more}]'))
    if not good:
        failures.append(name)


def until(what, seconds=60, every=0.2):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = what()
        if value:
            return value
        time.sleep(every)
    return None


# --- windows --------------------------------------------------------------------------------------

def windows(parent=None):
    found = []
    each = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)(lambda window, _: found.append(window) or True)
    user32.EnumChildWindows(w.HWND(parent), each, 0) if parent else user32.EnumWindows(each, 0)
    return found


def text(window):
    value = ctypes.create_unicode_buffer(2048)
    user32.SendMessageW(window, 0x0D, 2048, value)
    return value.value


def class_of(window):
    value = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(w.HWND(window), value, 256)
    return value.value


class Setup:
    """The window of the installer, driven by its real buttons."""

    def window(self):
        return next((x for x in windows() if class_of(x) == 'AstroArchiveSetup'), None)

    def controls(self):
        window = self.window()
        return {user32.GetDlgCtrlID(w.HWND(c)): c for c in windows(window)} if window else {}

    def says(self):
        return ' | '.join(text(c) for c in self.controls().values())

    def ready(self, act, seconds=60):
        def there():
            control = self.controls().get(act)
            return control if control and user32.IsWindowEnabled(w.HWND(control)) else None
        control = until(there, seconds)
        if not control:
            raise RuntimeError(f'няма бутон {act}: {self.says()}')
        return control

    def press(self, act, seconds=60):
        """With the mouse, where the button is seen: a button that has lost its place still answers to its number."""
        def reached():
            control, area = self.ready(act, seconds), w.RECT()
            user32.GetWindowRect(w.HWND(control), ctypes.byref(area))
            over = user32.WindowFromPoint(w.POINT((area.left + area.right) // 2, (area.top + area.bottom) // 2))
            return (control, area) if over == control and area.right - area.left > 15 else None
        found = until(reached, 10)
        if not found:
            raise RuntimeError(f'мишката не стига до бутон {act}: {self.says()}')
        control, area = found
        middle = (area.right - area.left) // 2 | (area.bottom - area.top) // 2 << 16
        user32.PostMessageW(control, 0x201, 1, middle)  # WM_LBUTTONDOWN, WM_LBUTTONUP
        user32.PostMessageW(control, 0x202, 0, middle)

    def write(self, act, value):
        user32.SendMessageW(self.ready(act), 0x0C, 0, ctypes.create_unicode_buffer(str(value)))  # WM_SETTEXT

    def until(self, *words, seconds=150):
        def there():
            now = self.says()
            return now if any(x in now for x in words) else None
        now = until(there, seconds)
        if not now:
            raise RuntimeError(f'не се появи „{words[0]}“: {self.says()}')
        return now

    def close(self):
        if self.window():
            user32.PostMessageW(self.window(), 0x10, 0, 0)
        if not until(lambda: not self.window() and not running(base, 'AstroArchiveSetup.exe'), 20):
            raise RuntimeError('инсталаторът не се затвори: ' + self.says())


def running(place, name=''):
    """The processes from this folder; all of them were started by this check."""
    size, ids = w.DWORD(), (w.DWORD * 4096)()
    ctypes.WinDLL('psapi').EnumProcesses(ids, ctypes.sizeof(ids), ctypes.byref(size))
    found = []
    for process in ids[:size.value // 4]:
        handle = kernel32.OpenProcess(0x1000, False, process)
        if handle:
            path, length = ctypes.create_unicode_buffer(1024), w.DWORD(1024)
            if kernel32.QueryFullProcessImageNameW(w.HANDLE(handle), 0, path, ctypes.byref(length)):
                if Path(path.value).is_relative_to(place) and path.value.endswith(name):
                    found.append(process)
            kernel32.CloseHandle(w.HANDLE(handle))
    return found


def kill(processes):
    for process in processes:
        handle = kernel32.OpenProcess(1, False, process)
        if handle:
            kernel32.TerminateProcess(w.HANDLE(handle), 1)
            kernel32.CloseHandle(w.HANDLE(handle))


def main_window(place):
    """The program's window, once it is really open (not its skeleton)."""
    ours = set(running(place, 'pythonw.exe'))
    for window in windows():
        owner = w.DWORD()
        user32.GetWindowThreadProcessId(w.HWND(window), ctypes.byref(owner))
        if owner.value in ours and user32.IsWindowVisible(w.HWND(window)) and ' · ' in text(window):
            return window
    return None


# --- the packages and their server ----------------------------------------------------------------

class Server(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    folder, releases, taken, slow, gone = None, [], 0, 0.0, False

    def do_GET(self):
        if Server.gone:
            self.close_connection = True
            return
        path = self.path.partition('?')[0].strip('/')
        body = json.dumps(self.releases).encode() if path == 'releases' else (self.folder / path)
        size = len(body) if isinstance(body, bytes) else body.stat().st_size
        start, stop, code = 0, size, 200
        if 'Range' in self.headers:
            first, last = self.headers['Range'].removeprefix('bytes=').split('-')
            start, stop, code = int(first), int(last or size - 1) + 1, 206
        self.send_response(code)
        self.send_header('Content-Length', str(stop - start))
        if code == 206:
            self.send_header('Content-Range', f'bytes {start}-{stop - 1}/{size}')
        self.end_headers()
        try:
            if isinstance(body, bytes):
                self.wfile.write(body[start:stop])
                return
            with body.open('rb') as file:
                file.seek(start)
                while start < stop and not Server.gone:
                    part = file.read(min(1 << 18, stop - start))
                    self.wfile.write(part)
                    start += len(part)
                    Server.taken += len(part)
                    time.sleep(self.slow)
            self.close_connection = Server.gone
        except OSError:
            self.close_connection = True

    def log_message(self, *_):
        pass


def pack(source, target, tag, published, changes):
    """`source` with other files: the same packed bytes are copied, only the changes are packed."""
    name = target.stem
    with zipfile.ZipFile(source) as old, source.open('rb') as raw, zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED, compresslevel=1) as new:
        for item in old.infolist():
            path = item.filename.partition('/')[2]
            if item.is_dir() or path in changes or path == 'release.json':
                continue
            raw.seek(item.header_offset + 26)
            lengths = raw.read(4)
            raw.seek(item.header_offset + 30 + int.from_bytes(lengths[:2], 'little') + int.from_bytes(lengths[2:], 'little'))
            moved = copy.copy(item)
            moved.filename, moved.header_offset, moved.flag_bits, moved.extra = f'{name}/{path}', new.fp.tell(), item.flag_bits & ~8, b''
            new.fp.write(moved.FileHeader(False) + raw.read(item.compress_size))
            new.filelist.append(moved)
            new.NameToInfo[moved.filename] = moved
            new.start_dir, new._didModify = new.fp.tell(), True
        for path, data in changes.items():
            if data is not None:
                new.writestr(f'{name}/{path}', data)
        new.writestr(f'{name}/release.json', json.dumps(dict(tag=tag, published=published)))


def packages(setup, key, earlier):
    """The program as it is now in this folder, and one after it, where only a few files are different."""
    import describe_release
    with zipfile.ZipFile(earlier) as old:
        sizes = {i.filename.partition('/')[2]: i.file_size for i in old.infolist() if not i.is_dir()}
    tops = {path.partition('/')[0] for path in sizes} - {'.runtime', 'Tools', 'release.json'}
    listed = subprocess.run(['git', '-c', 'core.quotepath=off', 'ls-files', '-co', '--exclude-standard'], cwd=ROOT, capture_output=True, encoding='utf-8', check=True)
    changes = {path: None for path in sizes if not path.startswith('.runtime/')}
    for path in listed.stdout.splitlines():
        if path.partition('/')[0] in tops and (ROOT / path).is_file():
            changes[path] = (ROOT / path).read_bytes()
    for folder, inside, files in os.walk(ROOT / '.runtime'):
        inside[:] = [x for x in inside if x != '__pycache__']
        for file in files:
            path = Path(folder, file)
            name = path.relative_to(ROOT).as_posix()
            if path.suffix != '.pyc' and sizes.get(name) != path.stat().st_size:
                changes[name] = path.read_bytes()
    # only in this check: the settings of the windows are not those of whoever runs it
    apart = b"import os, sys\nsys.dont_write_bytecode = True\nfrom PySide6.QtCore import QSettings\nsys.dont_write_bytecode = False\nQSettings.setPath(QSettings.IniFormat, QSettings.UserScope, os.environ['ASTRO_TEST_INI'])\n"
    changes['start.pyw'] = apart + changes['start.pyw']
    changes['Tools/AstroArchiveSetup.exe'] = setup.read_bytes()
    changes['Tools/apply_update.py'] = (ROOT / 'Tools/apply_update.py').read_bytes()
    first, second = (Server.folder / f'AstroArchive2_Beta{n}.package' for n in ('2.1', '2.2'))
    pack(earlier, first, 'beta2.1', '2027-01-05T10:00:00+00:00', changes)
    pack(first, second, 'beta2.2', '2027-02-05T10:00:00+00:00', {'README.md': b'2.2', 'Core/history.py': changes['Core/history.py'] + b'\n# 2.2\n', 'docs/NEW.md': b'new'})
    news = Server.folder / 'news.json'
    news.write_text(json.dumps(dict(bg=['Проба'], en=['A trial'])), encoding='utf-8')
    one = describe_release.describe(first, key, news, [earlier])
    describe_release.describe(second, key, news, [one])


def publish(*numbers):
    """As on GitHub: people see a release with the installer alone; the files of the program are in another one."""
    def release(tag, when, *names):
        return dict(tag_name=tag, draft=False, published_at=when, assets=[dict(name=n, browser_download_url=f'{address}/{n}') for n in names])
    Server.releases = [r for n, month in (('2.2', '02'), ('2.1', '01')) if n in numbers for r in (
        release(f'beta{n}', f'2027-{month}-05T10:05:00Z', 'AstroArchiveSetup.exe'),
        release(f'files-{n}', f'2027-{month}-05T10:00:00Z', f'AstroArchive2_Beta{n}.package', f'AstroArchive2_Beta{n}.files'))]


# --- what is on the disk and in the registry ------------------------------------------------------

def sums(folder, names):
    return {str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest()
            for name in names for p in ([folder / name] if (folder / name).is_file() else (folder / name).rglob('*')) if p.is_file()}


def wrong(place, number):
    """The files that are not as in the package; what Python made of a module counts only when the module is gone."""
    with zipfile.ZipFile(Server.folder / f'AstroArchive2_Beta{number}.package') as package:
        names = {i.filename.partition('/')[2]: i.CRC for i in package.infolist()}
    def differs(name):
        return not (place / name).is_file() or zlib.crc32((place / name).read_bytes()) != names[name]
    with ThreadPoolExecutor(4) as pool:
        bad = [name for name, other in zip(names, pool.map(differs, names)) if other]
    made = lambda p: p.parent.name == '__pycache__' and (p.parent.parent / (p.name.partition('.cpython-')[0] + '.py')).is_file()
    here = {p.relative_to(place).as_posix() for p in place.rglob('*') if p.is_file() and not made(p)}
    kept = ('Data/', 'Archives/', 'Plugins/', 'Changed files/')
    more = [x for x in here if x not in names and not x.startswith(kept) and x not in ('home.json', '.runtime/release.files', 'data-location.json')]
    return bad + more


def exact(name, place, number):
    bad = wrong(place, number)
    if bad:  # a virus scanner may still hold what is being deleted
        print(f'            след миг пак: {bad[:5]}')
        time.sleep(3)
        bad = wrong(place, number)
    check(name, not bad, bad[:5])


def value(branch, key, name):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf'Software\AstroArchiveTest\{base.name}\{branch}\{key}') as at:
            return winreg.QueryValueEx(at, name)[0]
    except OSError:
        return None


def forget(key):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as at:
            for name in [winreg.EnumKey(at, i) for i in range(winreg.QueryInfoKey(at)[0])]:
                forget(rf'{key}\{name}')
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
    except FileNotFoundError:
        pass


def opens(name, place, data, how=None):
    """The real program starts, its window opens and it closes by itself; its catalogue is in `data`."""
    if how:
        how()
    window = until(lambda: main_window(place), 150)
    check(f'{name}: програмата се отваря', bool(window), [text(x) for x in windows() if user32.IsWindowVisible(w.HWND(x))])
    check(f'{name}: каталогът е където трябва', (data / 'catalog.sqlite3').is_file(), data)
    return window


def shut(place):
    window = main_window(place)
    if window:
        user32.PostMessageW(window, 0x10, 0, 0)
    if not until(lambda: not running(place), 60):
        left = [text(x) for x in windows() if user32.IsWindowVisible(w.HWND(x))]
        kill(running(place))
        check('програмата се затваря сама', False, left)


# --- the parts ------------------------------------------------------------------------------------

def start(*arguments, exe=None, **more):
    subprocess.Popen([str(exe or outside), *map(str, arguments)], cwd=base, env=dict(os.environ, **more))
    return Setup()


def from_windows(branch, place, **more):
    """As Settings > Apps does it: the entry has all it shows there, and its own command is started."""
    entry = {name: value(branch, UNINSTALL, name) for name in ('DisplayName', 'DisplayVersion', 'Publisher', 'DisplayIcon', 'EstimatedSize', 'UninstallString', 'SystemComponent')}
    check('Настройки → Приложения: има име, версия, издател, икона, размер и команда', entry['DisplayName'] == 'Astro Archive' and entry['DisplayVersion'] == 'Beta 2.2'
          and entry['Publisher'] and Path(entry['DisplayIcon'] or '').is_file() and (entry['EstimatedSize'] or 0) > 100_000 and not entry['SystemComponent']
          and entry['UninstallString'] == f'"{place / "Tools/AstroArchiveSetup.exe"}" --remove', entry)
    subprocess.Popen(entry['UninstallString'], cwd=os.environ['SystemRoot'], env=dict(os.environ, **more))
    setup = Setup()
    setup.ready(REMOVE)
    check('Настройки → Приложения: „Деинсталиране“ отваря екрана за изтриване', True)
    return setup


def update():
    place = base / DOWNLOADS / 'AstroArchive2_Beta2.0.1_Windows_x64' / 'AstroArchive2_Beta2.0.1_Windows_x64'
    place.parent.mkdir(parents=True)
    def unpack(part):
        with zipfile.ZipFile(earlier) as package:
            package.extractall(place.parent, package.infolist()[part::4])
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(unpack, range(4)))
    if not place.is_dir():
        next(p for p in place.parent.iterdir() if p.is_dir()).rename(place)
    for name, data in {'Data/Reports/old.html': b'report', 'Data/user/notes.txt': 'бележка'.encode(), 'Archives/Кадри/M 31/light_1.fit': os.urandom(300_000),
                       'Plugins/mine/plugin.json': b'{}'}.items():
        (place / name).parent.mkdir(parents=True, exist_ok=True)
        (place / name).write_bytes(data)
    mine = sums(place, ['Data', 'Archives', 'Plugins'])
    # as after some use: Python's own files, and what its own updating had left
    subprocess.run([place / '.runtime/python/python.exe', '-m', 'compileall', '-q', 'Backend', 'Core', 'Interface'], cwd=place, check=True, creationflags=0x08000000)
    stale = [p for name in ('Backend/Foundation', 'Interface') for p in (place / name / '__pycache__').glob('*.pyc') if p.name.partition('.')[0] in ('updates', 'update_download', 'tool_window')]
    for name in ('AstroArchive2_Beta2.0.1_Windows_x64.zip', 'stage-0123456789ab/apply_update.py', 'stage-0123456789ab/python/python.exe'):
        (place / 'Data/Updates' / name).parent.mkdir(parents=True, exist_ok=True)
        (place / 'Data/Updates' / name).write_bytes(b'x')

    publish('2.1')
    setup = start()
    now = setup.until('Обнови', 'Update')
    check('обновяване: сам намира разопакованата програма и новата версия', 'Beta 2.0.1' in now and 'Beta 2.1' in now, now)
    setup.press(LEAVE)
    check('обновяване: „По-късно“ затваря инсталатора', bool(until(lambda: not setup.window(), 10)))
    setup = start()
    setup.until('Обнови', 'Update')
    Server.taken = 0
    setup.press(UPDATE)
    setup.ready(OPEN, 300)
    exact('обновяване: файловете са точно новите, излишните ги няма', place, '2.1')
    check('обновяване: няма компилирани копия на махнатите модули', len(stale) == 3 and not any(p.exists() for p in stale), stale)
    check('обновяване: старите изтеглени пакети ги няма', not (place / 'Data/Updates').exists())
    check(f'обновяване: изтеглени са {Server.taken / 1e6:.1f} MB, не целият пакет', 0 < Server.taken < 40e6, Server.taken)
    check('обновяване: данните, архивите и плъгините са непокътнати', sums(place, ['Data', 'Archives', 'Plugins']) == mine)
    check('обновяване: Windows знае за програмата', value('User', UNINSTALL, 'DisplayVersion') == 'Beta 2.1' and value('User', UNINSTALL, 'InstallLocation') == str(place), value('User', UNINSTALL, 'DisplayVersion'))
    opens('след обновяване', place, place / 'Data', lambda: setup.press(OPEN))
    check('инсталаторът се затваря след „Отвори“', bool(until(lambda: not setup.window(), 10)))
    time.sleep(7)  # five seconds after the start the program looks for a new version
    check('програмата: без нова версия инсталаторът не се показва', not setup.window() and bool(until(lambda: not running(base, 'AstroArchiveSetup.exe'), 20)))
    shut(place)

    publish('2.1', '2.2')
    mine = sums(place, ['Archives', 'Plugins', 'Data/user', 'Data/Reports'])
    opens('втори път', place, place / 'Data', lambda: subprocess.Popen([place / '.runtime/python/pythonw.exe', place / 'start.pyw'], cwd=place))
    now = setup.until('Beta 2.2', seconds=60)
    check('програмата: новата версия сама показва инсталатора', bool(setup.controls().get(UPDATE)), now)
    before = running(place, 'pythonw.exe')
    setup.press(UPDATE)
    setup.until('отваря отново', 'opens again', seconds=200)
    exact('отворена програма: затваря се и се обновява', place, '2.2')
    opens('сама се отваря отново', place, place / 'Data')
    check('отворена програма: това е нов процес', not set(before) & set(running(place, 'pythonw.exe')))
    check('отворена програма: файловете на човека са същите', {k: v for k, v in sums(place, ['Archives', 'Plugins', 'Data/user', 'Data/Reports']).items() if k in mine} == mine)
    setup.close()
    shut(place)

    (place / 'Core/app.py').write_text('broken', encoding='utf-8')
    (place / 'Interface/theme.py').unlink()
    setup = start('--update', '--program', place, exe=place / 'Tools/AstroArchiveSetup.exe')
    setup.press(REPAIR)
    setup.until('Обновяването е готово', 'The update is ready', seconds=150)  # „Отвори“ is there before it too
    exact('поправка: повредените файлове са върнати', place, '2.2')
    check('поправка: промененият на ръка файл е запазен', (place / 'Changed files/Core/app.py').read_text(encoding='utf-8') == 'broken')
    shutil.rmtree(place / 'Changed files')
    setup.close()

    Server.releases = None  # the removal needs no internet
    setup = from_windows('User', place)
    setup.press(REMOVE)
    setup.until('е изтрита', 'is removed', seconds=200)
    left = {p.relative_to(place).parts[0] for p in place.rglob('*') if p.is_file()}
    check('изтриване: остават само файловете на човека', left <= {'Data', 'Archives', 'Plugins', 'data-location.json'} and {'Data', 'Archives', 'Plugins'} <= left, left)
    check('изтриване: те са същите', {k: v for k, v in sums(place, ['Archives', 'Plugins', 'Data/user', 'Data/Reports']).items() if k in mine} == mine)
    check('изтриване: Windows вече не знае за нея', not value('User', UNINSTALL, 'DisplayName') and not list((base / MENU).glob('*.lnk')) and not list((base / DESKTOP).glob('*.lnk')))
    setup.close()


def install():
    place, home, old = base / PROGRAMS / 'Astro Archive', base / LOCAL / 'Astro Archive', base / DESKTOP / 'Astro Archive Beta 1.4'
    archive = base / 'Снимки' / 'Кадри'
    archive.mkdir(parents=True)
    (archive / 'note.txt').write_text('mine', encoding='utf-8')
    (old / 'Backend/Cache/data').mkdir(parents=True)
    (old / 'AstroArchive.exe').write_bytes(b'x')
    (old / 'Backend/Cache/data/profile.json').write_text(json.dumps(dict(archives=[dict(id='frames', name='Моите кадри', type='frames', path=str(archive), identity='a1')])), encoding='utf-8')
    rights = dict(ASTRO_SETUP_NO_RIGHTS=str(base / PROGRAMS))

    publish('2.1')
    setup = start(**rights)
    now = setup.until('Beta 1')
    check('нова: казва за архивите на Beta 1.4', 'Моите кадри' in now or '1 ' in now, now)
    check('нова: мястото по подразбиране е при програмите', text(setup.ready(PLACE)) == str(place) if PLACE in setup.controls() else True, now)
    Server.slow = 0.02
    setup.press(INSTALL)
    until(lambda: Server.taken > 60e6, 60)
    Server.gone = True  # the internet goes
    server.shutdown()
    server.server_close()
    now = setup.until('Няма връзка', 'No internet', seconds=150)  # after three more tries, each up to 30 s
    check('нова: прекъснат интернет се казва, папката на програмата още я няма', not place.exists(), now)
    first, Server.taken, Server.slow, Server.gone = Server.taken, 0, 0.0, False
    serve(server.server_address[1])
    setup.press(RETRY)
    until(lambda: (place / '.update/new').is_dir() and len(list((place / '.update/new').iterdir())) > 2, 90)
    whole = (Server.folder / 'AstroArchive2_Beta2.1.package').stat().st_size
    check(f'нова: изтеглянето продължава, не започва отначало ({first / 1e6:.0f} + {Server.taken / 1e6:.0f} от {whole / 1e6:.0f} MB)', Server.taken < whole - first / 2)
    setup.ready(OPEN, 300)
    exact('нова: файловете са точно тези от пакета', place, '2.1')
    check('нова: записана е за целия компютър, преките пътища са направени', value('Machine', UNINSTALL, 'InstallLocation') == str(place)
          and len(list((base / MENU).glob('*.lnk'))) == 1 and len(list((base / DESKTOP).glob('*.lnk'))) == 1)
    opens('нова', place, home / 'Data', lambda: setup.press(OPEN))
    shut(place)
    # it may stand where only an administrator can write; home.py is read before it is known where the rest goes
    made = [str(p) for p in place.rglob('*.pyc') if p.name != 'home.cpython-313.pyc']
    check('нова: програмата не пише нищо в папката си', not wrong(place, '2.1') and not made and (home / 'Data/Compiled').is_dir(), wrong(place, '2.1')[:5] + made[:5])
    profile = json.loads((home / 'Data/profile.json').read_text(encoding='utf-8'))
    check('нова: архивът от Beta 1.4 е свързан и файлът в него е непокътнат', any(a.get('path') == str(archive) for a in profile['archives'])
          and (archive / 'note.txt').read_text(encoding='utf-8') == 'mine', [a.get('path') for a in profile['archives']])
    with contextlib.closing(sqlite3.connect(home / 'Data/catalog.sqlite3')) as catalog:
        check('нова: каталогът е здрав', catalog.execute('pragma quick_check').fetchone()[0] == 'ok')

    publish('2.1', '2.2')
    setup = start(**rights)
    setup.until('Beta 2.2')
    held = (place / 'README.md').open('rb')  # another program reads one of the files that are to change
    setup.press(UPDATE)
    now = setup.until('Не стана', 'did not work', seconds=150)
    held.close()
    check('зает файл: нищо не се сменя и се казва кой е', not wrong(place, '2.1') and 'README.md' in now, (now, wrong(place, '2.1')[:5]))
    setup.press(RETRY)
    setup.ready(OPEN, 150)
    exact('зает файл: после „Опитай пак“ минава', place, '2.2')
    setup.close()

    # the power goes: a journal is written, a part of the files is exchanged
    work = place / '.update'
    for name in ('Core/app.py', 'README.md', 'Interface/theme.py'):
        (work / 'new' / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(place / name, work / 'new' / name)
    (place / 'Core/app.py').write_text('old', encoding='utf-8')
    (place / 'README.md').unlink()
    (work / 'journal').write_text('+Core/app.py\n+README.md\n+Interface/theme.py', encoding='utf-8')
    opens('спрян ток', place, home / 'Data', lambda: subprocess.Popen([place / '.runtime/python/pythonw.exe', place / 'start.pyw'], cwd=place, env=dict(os.environ, **rights)))
    shut(place)
    exact('спрян ток: започнатото е довършено при пускането на програмата', place, '2.2')

    setup = from_windows('Machine', place, **rights)
    setup.press(WITH_DATA)
    setup.press(REMOVE)
    setup.until('е изтрита', 'is removed', seconds=200)
    check('изтриване с данните: няма ги нито програмата, нито данните', not place.exists() and not home.exists(), [str(p) for p in (place, home) if p.exists()])
    check('изтриване с данните: архивът и Beta 1.4 стоят', (archive / 'note.txt').is_file() and (old / 'AstroArchive.exe').is_file())
    check('изтриване с данните: регистърът и преките пътища са чисти', not value('Machine', UNINSTALL, 'DisplayName') and not value('User', r'Software\AstroArchive', 'Home')
          and not list((base / MENU).glob('*.lnk')) and not list((base / DESKTOP).glob('*.lnk')))
    setup.close()


def serve(port=0):
    global server, address
    server = ThreadingHTTPServer(('127.0.0.1', port), Server)
    server.daemon_threads, server.handle_error = True, lambda *_: None  # a stopped installer breaks its connections
    address = f'http://127.0.0.1:{server.server_address[1]}'
    threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()


def hidden(part, folder):
    """One part, on a desktop of its own that nobody sees. Gives its process."""
    class Startup(ctypes.Structure):
        _fields_ = [('size', w.DWORD), ('a', w.LPWSTR), ('desktop', w.LPWSTR), ('title', w.LPWSTR), ('b', w.DWORD * 7), ('flags', w.DWORD), ('show', w.WORD),
                    ('c', w.WORD), ('d', ctypes.c_void_p), ('input', w.HANDLE), ('output', w.HANDLE), ('error', w.HANDLE)]
    how, made = Startup(), (w.HANDLE * 3)()  # process, thread, their numbers
    how.size, how.desktop = ctypes.sizeof(how), f'AstroArchive-{part}'
    line = ctypes.create_unicode_buffer(subprocess.list2cmdline([sys.executable, '-I', __file__, *sys.argv[1:4], '--part', part, str(folder)]))
    if not user32.CreateDesktopW(how.desktop, None, None, 0, 0x10000000, None) \
            or not kernel32.CreateProcessW(None, line, None, None, False, 0x08000000, None, str(ROOT), ctypes.byref(how), made):
        raise ctypes.WinError(ctypes.get_last_error())
    return made[0]


def one(part, folder):
    """In the process on the hidden desktop: its words go to a file."""
    global base, outside
    sys.stdout = (folder / f'{part.__name__}.txt').open('w', encoding='utf-8', buffering=1)
    base, Server.folder = folder / part.__name__, web
    for name in ('ini', 'temp', DESKTOP, MENU, PROGRAMS, LOCAL, DOWNLOADS):
        (base / name).mkdir(parents=True)
    outside = base / 'AstroArchiveSetup.exe'  # as downloaded
    shutil.copy2(exe, outside)
    serve()
    os.environ.pop('PYTHONDONTWRITEBYTECODE', None)  # the program is to run as it does for its users
    os.environ.update(ASTRO_SETUP_PLACES=str(base), ASTRO_SETUP_SOURCE=address + '/releases', ASTRO_TEST_INI=str(base / 'ini'), LOCALAPPDATA=str(base / LOCAL),
                      TEMP=str(base / 'temp'), TMP=str(base / 'temp'))
    try:
        part()
    except Exception as error:
        check(part.__name__, False, f'{type(error).__name__}: {error}')
        if not outside.exists():
            print('            Антивирусът е махнал инсталатора, затова останалото не е проверено.')
    finally:
        kill(running(base))
        forget(rf'Software\AstroArchiveTest\{base.name}')
    sys.exit(bool(failures))


if __name__ == '__main__':
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    exe, key, earlier = (Path(p).resolve() for p in sys.argv[1:4])
    if '--part' in sys.argv:
        web = Path(sys.argv[6]) / 'web'
        if (web / 'where').is_file():
            web = Path((web / 'where').read_text(encoding='utf-8'))
        one(dict(update=update, install=install)[sys.argv[5]], Path(sys.argv[6]))
    with tempfile.TemporaryDirectory(prefix='aa-', ignore_cleanup_errors=True) as folder:
        folder = Path(folder).resolve()
        (folder / 'web').mkdir()
        Server.folder = folder / 'web'
        if sys.argv[4:]:
            Server.folder = Path(sys.argv[4]).resolve()
            Server.folder.mkdir(exist_ok=True)
            (folder / 'web/where').write_text(str(Server.folder), encoding='utf-8')
        if not (Server.folder / 'AstroArchive2_Beta2.2.files').is_file():
            packages(exe, key, earlier)
        print(f'{time.monotonic() - began:4.0f} s  пакетите са готови')
        parts = {name: hidden(name, folder) for name in sys.argv[5:] or ('update', 'install')}
        good = True
        for name, process in parts.items():
            code = w.DWORD(1)
            if kernel32.WaitForSingleObject(w.HANDLE(process), 900_000):
                kernel32.TerminateProcess(w.HANDLE(process), 1)
                kill(running(folder))
            kernel32.GetExitCodeProcess(w.HANDLE(process), ctypes.byref(code))
            good &= code.value == 0
            print(f'\n{name}\n' + (folder / f'{name}.txt').read_text(encoding='utf-8'))
        time.sleep(0.5)
    if not sys.argv[5:]:
        forget(r'Software\AstroArchiveTest')
    print('Всичко е наред.' if good else 'Има грешки.')
    sys.exit(not good)
