"""Drives Astrometrica 4.10 for one image set: open the frames, reduce them, mark the known objects, blink.

Astrometrica has no command line and no interface for other programs, so this sends its windows the same
messages as a mouse would: files dropped on the main window and commands of its own menu. It runs with a user
folder and settings of the plugin, so the settings, the reports and the windows of the user stay untouched.
Measuring, and accepting what is an asteroid, stays with the user.
"""
from __future__ import annotations
import ctypes, os, re, struct, subprocess, time
from ctypes import wintypes as w
from pathlib import Path

VERSION = '4.10.'.encode('utf-16le')
CODES = dict(PS1='F51', PS2='F52')
REPORTS = ('MPCReport.txt', 'PhotReport.txt', 'Astrometrica.log')
# Places in the menu of version 4.10: (menu, item). The names there are drawn by the program itself and cannot be read.
RESET, REDUCE, BLINK, KNOWN, CLOSE_IMAGES = (0, 10), (2, 0), (4, 0), (4, 6), (6, 3)
MESSAGE, SPLASH, MAIN, IMAGE, SETUP, NO_MATCH, BLINKER, VERIFY = '#32770', 'TSplashWin', 'TMainForm', 'TImageForm', 'TRaDeForm', 'TRefStarErrorForm', 'TBlinkForm', 'TVerifyForm'
WORKING = ('TProgressWin', 'TDownloadWin', SPLASH)
WM_CLOSE, WM_GETTEXT, WM_COMMAND, WM_SYSCOMMAND, BM_CLICK, WM_DROPFILES, SC_RESTORE = 0x10, 0x0D, 0x111, 0x112, 0xF5, 0x233, 0xF120
CANCEL, YES, NO = 2, 6, 7

user = ctypes.WinDLL('user32', use_last_error=True)
kernel = ctypes.WinDLL('kernel32', use_last_error=True)
_EACH = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
for library, name, result, arguments in (
        (kernel, 'GlobalAlloc', w.HGLOBAL, (w.UINT, ctypes.c_size_t)), (kernel, 'GlobalLock', ctypes.c_void_p, (w.HGLOBAL,)),
        (kernel, 'OpenProcess', w.HANDLE, (w.DWORD, w.BOOL, w.DWORD)), (kernel, 'CloseHandle', w.BOOL, (w.HANDLE,)),
        (kernel, 'GetExitCodeProcess', w.BOOL, (w.HANDLE, ctypes.c_void_p)),
        (kernel, 'QueryFullProcessImageNameW', w.BOOL, (w.HANDLE, w.DWORD, w.LPWSTR, ctypes.c_void_p)),
        (kernel, 'GlobalUnlock', w.BOOL, (w.HGLOBAL,)), (user, 'PostMessageW', w.BOOL, (w.HWND, w.UINT, ctypes.c_size_t, ctypes.c_ssize_t)),
        (user, 'GetMenu', w.HMENU, (w.HWND,)), (user, 'GetSubMenu', w.HMENU, (w.HMENU, ctypes.c_int)),
        (user, 'GetMenuItemID', w.UINT, (w.HMENU, ctypes.c_int)), (user, 'EnumWindows', w.BOOL, (_EACH, w.LPARAM)),
        (user, 'EnumChildWindows', w.BOOL, (w.HWND, _EACH, w.LPARAM)), (user, 'SetForegroundWindow', w.BOOL, (w.HWND,)),
        (user, 'SendMessageTimeoutW', ctypes.c_ssize_t, (w.HWND, w.UINT, ctypes.c_size_t, ctypes.c_wchar_p, w.UINT, w.UINT, ctypes.c_void_p))):
    function = getattr(library, name)
    function.restype, function.argtypes = result, arguments


def _class(handle):
    text = ctypes.create_unicode_buffer(80)
    user.GetClassNameW(handle, text, 80)
    return text.value


def _text(handle):
    text = ctypes.create_unicode_buffer(500)
    user.SendMessageTimeoutW(handle, WM_GETTEXT, 500, text, 2, 800, None)
    return text.value


def _process(handle):
    ident = w.DWORD()
    user.GetWindowThreadProcessId(handle, ctypes.byref(ident))
    return ident.value


def _collect(each, *arguments):
    found = []
    each(*arguments, _EACH(lambda handle, _: found.append(handle) or True), 0)
    return found


def _windows(process):
    """The top windows of a process as (handle, class). The main window counts also when hidden: a minimised Astrometrica hides it."""
    rows = [(h, _class(h)) for h in _collect(user.EnumWindows) if _process(h) == process]
    return [(h, c) for h, c in rows if c in (MAIN, 'TApplication') or user.IsWindowVisible(h)]


def _opened():
    """True when any Astrometrica runs, also one of the user."""
    return any(_class(h) == MAIN and _text(h).startswith('Astrometrica') for h in _collect(user.EnumWindows))


def _children(handle, name=None):
    return [h for h in _collect(user.EnumChildWindows, handle) if name is None or _class(h) == name]


def settings(base, values):
    """A settings file of Astrometrica with some values changed; everything else stays byte by byte."""
    for key, value in values.items():
        line = key.encode() + b'=' + str(value).encode('mbcs')
        base, count = re.subn(rb'(?m)^' + key.encode() + rb'=[^\r\n]*', lambda _: line, base)
        if not count:
            raise ValueError('Файлът с настройки на Astrometrica не е разпознат.')
    return base


def _runs(process, program):
    """Whether this process number still belongs to this program."""
    handle = kernel.OpenProcess(0x1000, False, process)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        path, size, code = ctypes.create_unicode_buffer(1000), w.DWORD(1000), w.DWORD()
        kernel.GetExitCodeProcess(handle, ctypes.byref(code))
        return code.value == 259 and bool(kernel.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size))) and os.path.samefile(path.value, program)
    except OSError:
        return False
    finally:
        kernel.CloseHandle(handle)


def combined(offered, installed):
    """The settings that IASC gives for a campaign, with the folders of this computer. When something is missing in them, the installed ones."""
    read = lambda body: dict(re.findall(rb'(?m)^(\w+)=([^\r\n]*)', body))
    ours, theirs = read(installed), read(offered)
    if not ours or ours.keys() - theirs.keys():
        return installed
    return settings(offered, {k.decode(): v.decode('mbcs') for k, v in ours.items() if k.endswith(b'Dir')})


class Astrometrica:
    def __init__(self, program, folder, stars, process=0, kind=''):
        """`process`, `kind`: an Astrometrica that this plugin started before the program was restarted."""
        self.program, self.folder, self.stars = Path(program), Path(folder), stars
        self.out, self.home = self.folder / 'Reports', self.folder / 'User'
        self.process, self.kind = process, kind

    def alive(self):
        return bool(self.process) and _runs(self.process, self.program)

    # ---------- start ----------
    def start(self, kind, base, wait, keep=False):
        """`kind`: PS1 or PS2, the telescope whose settings are needed. `base`: the settings file from IASC.
        `keep`: go on with the measurements of the set that was open when Astrometrica was closed."""
        if not self.program.is_file():
            raise ValueError('Astrometrica не е намерена. Инсталирай я от страницата на IASC.')
        if _opened():
            raise ValueError('Astrometrica вече е отворена от теб. Запази работата си в нея, затвори я и опитай пак.')
        if VERSION not in self.program.read_bytes():
            raise ValueError('Плъгинът познава само Astrometrica 4.10, която дава IASC. Тази е друга версия.')
        if f'MPCCode={CODES[kind]}'.encode() not in base:
            raise ValueError(f'Настройките {kind}.cfg не са за {CODES[kind]}.')
        for part in (self.out, self.home / 'AppData/Local/Astrometrica', self.home / 'AppData/Roaming'):
            part.mkdir(parents=True, exist_ok=True)
        if not keep:
            self.clear()
        file = self.folder / f'{kind}.cfg'
        file.write_bytes(settings(base, dict(OutDir=self.out, CCDDir=self.folder, VizierServer=self.stars.start(), VizierPath='/viz-bin/VizieR')))
        own = Path(os.environ.get('LOCALAPPDATA', '')) / 'Astrometrica/Astrometrica.ini'
        view = own.read_bytes() if own.is_file() else b'[CFGFile]\r\nFile=\r\n'
        (self.home / 'AppData/Local/Astrometrica/Astrometrica.ini').write_bytes(settings(view, dict(File=file)))
        self.process = subprocess.Popen([str(self.program)], cwd=self.program.parent, env=dict(
            os.environ, USERPROFILE=str(self.home), LOCALAPPDATA=str(self.home / 'AppData/Local'), APPDATA=str(self.home / 'AppData/Roaming'))).pid
        self.kind = kind
        # It reads 320 MB of asteroid orbits behind its first picture. Files dropped before the end break it.
        self._until(lambda: any(c == SPLASH for _, c in _windows(self.process)), wait, 30, 'Astrometrica не тръгна.')
        asked = self._settle(wait, 'Astrometrica чете орбитите на астероидите', 300)
        if asked and keep:  # „MPCReport.txt already exists. Replace existing File?“
            user.PostMessageW(asked[0], WM_COMMAND, NO, 0)
            wait(.6)
            asked = self._settle(wait, 'Astrometrica чете орбитите на астероидите', 300)
        self._plain(asked)

    def clear(self):
        """The reports of the plugin's own folder; the text is already in the archive when this is called."""
        for name in REPORTS:
            (self.out / name).unlink(missing_ok=True)

    # ---------- waiting ----------
    def _until(self, ready, wait, limit, problem):
        end = time.monotonic() + limit
        while not ready():
            if not self.alive():
                raise ValueError('Astrometrica беше затворена.')
            if time.monotonic() > end:
                raise ValueError(problem)
            wait(.2)

    def _main(self):
        handle = next((h for h, c in _windows(self.process) if c == MAIN), None) if self.alive() else None
        if handle is None:
            raise ValueError('Astrometrica беше затворена.')
        return handle

    def _settle(self, wait, step, limit=150):
        """Wait until Astrometrica takes input again. A window with a question is returned: (handle, class, text)."""
        end, quiet = time.monotonic() + limit, 0
        while quiet < 5:
            wait(.25, step)
            if not self.alive():
                raise ValueError('Astrometrica беше затворена.')
            if time.monotonic() > end:
                raise ValueError('Astrometrica не отговаря. Виж прозореца ѝ.')
            shown = _windows(self.process)
            asking = next(((h, c) for h, c in shown if c not in (MAIN, 'TApplication', *WORKING) and user.IsWindowEnabled(h)), None)
            if asking:
                wait(.4)
                return *asking, ' '.join(filter(None, map(_text, _children(asking[0], 'Static')))) or _text(asking[0])
            main = next((h for h, c in shown if c == MAIN), None)
            busy = main is None or not user.IsWindowEnabled(main) or any(c in WORKING for _, c in shown)
            quiet = 0 if busy else quiet + 1

    def _menu(self, item):
        main = self._main()
        user.PostMessageW(main, WM_COMMAND, user.GetMenuItemID(user.GetSubMenu(user.GetMenu(main), item[0]), item[1]), 0)

    def images(self):
        return len(_children(self._main(), IMAGE)) if self.alive() else 0

    # ---------- one set ----------
    def load(self, files, wait):
        """Show the frames of a set in place of the previous ones. What is still said about them no longer matters."""
        self._quiet(wait, 'Предишните кадри се затварят')
        if self.images():
            self._menu(CLOSE_IMAGES)
            self._until(lambda: not self.images(), wait, 30, 'Предишният комплект не се затвори. Затвори го в Astrometrica.')
        self._drop(files)
        self._until(lambda: self.images() == len(files), wait, 90, 'Astrometrica не отвори кадрите.')
        self._plain(self._settle(wait, 'Кадрите се зареждат'))

    def prepare(self, wait):
        """Make the loaded frames ready for searching: measured against the stars, known objects marked, blinking."""
        self._reduce(wait)
        self._menu(KNOWN)
        self._plain(self._settle(wait, 'Познатите обекти се отбелязват'))
        self._menu(BLINK)
        self._plain(self._settle(wait, 'Кадрите започват да мигат'))
        self.show()

    def show(self):
        for handle, name in _windows(self.process):
            if name == 'TApplication' and user.IsIconic(handle):
                user.PostMessageW(handle, WM_SYSCOMMAND, SC_RESTORE, 0)
        user.SetForegroundWindow(self._main())

    def _drop(self, files):
        names = ('\0'.join(str(Path(f).resolve()) for f in files) + '\0\0').encode('utf-16le')
        block = kernel.GlobalAlloc(0x42, 20 + len(names))
        ctypes.memmove(kernel.GlobalLock(block), struct.pack('<IiiII', 20, 10, 10, 0, 1) + names, 20 + len(names))
        kernel.GlobalUnlock(block)
        user.PostMessageW(self._main(), WM_DROPFILES, block, 0)  # Astrometrica frees the block

    def _plain(self, asked):
        """Nothing was expected here: tell the user what Astrometrica says and leave its window open."""
        if asked and asked[1] != BLINKER:
            raise ValueError(f'Astrometrica пита или съобщава нещо: {asked[2][:200] or asked[1]}')

    def _click(self, window, label):
        user.PostMessageW(next((h for h in _children(window) if _text(h).replace('&', '').startswith(label)), None), BM_CLICK, 0, 0)

    def _quiet(self, wait, step):
        """Close what Astrometrica still says about the previous work; one message may bring the next."""
        asked = self._settle(wait, step)
        while asked and asked[1] in (MESSAGE, SETUP, NO_MATCH, VERIFY):
            user.PostMessageW(asked[0], *((WM_COMMAND, CANCEL) if asked[1] == MESSAGE else (WM_CLOSE, 0)), 0)
            wait(.6)
            asked = self._settle(wait, step)
        self._plain(asked)

    def _reduce(self, wait):
        """Data Reduction with the values from the settings. A late star list is asked for once more."""
        for last in (False, True):
            self._menu(REDUCE)
            asked = self._settle(wait, 'Кадрите се измерват спрямо звездите')
            if asked and asked[1] == SETUP:
                self._click(asked[0], 'OK')
                wait(.5)
                asked = self._settle(wait, 'Кадрите се измерват спрямо звездите')
            for _ in range(self.images()):  # a dense field needs the wider search of Astrometrica, once for a frame
                if asked and asked[1] == NO_MATCH:
                    self._click(asked[0], 'Automatic Reference Star Match')
                    wait(.3)
                    self._click(asked[0], 'OK')
                    wait(1)
                    asked = self._settle(wait, 'Звездите се търсят в по-широко поле')
            if not asked:
                return
            if asked[1] == NO_MATCH:
                raise ValueError('Звездите не съвпаднаха и при автоматичното търсене. В прозореца на Astrometrica избери „Manual Reference Star Match“.')
            if last or asked[1] != MESSAGE:
                raise ValueError(self.stars.problem or f'Измерването спря: {asked[2][:200]}')
            self._quiet(wait, 'Звездите се получават')  # „Read Timeout“ for each frame; meanwhile the stars were received
            while self.stars.busy:
                wait(.3, 'Звездите се получават')

    def report(self):
        """The MPC report with everything measured so far, or an empty text."""
        try:
            return (self.out / REPORTS[0]).read_text(encoding='mbcs').replace('\r\n', '\n').strip()
        except OSError:
            return ''

    def reset(self, wait):
        """Begin a new report: File, Reset Files. The window of the last measurement may still be open; what was accepted in it is saved."""
        self._quiet(wait, 'Нов отчет')
        self._menu(RESET)
        asked = self._settle(wait, 'Нов отчет')
        if asked:
            user.PostMessageW(asked[0], WM_COMMAND, YES, 0)
            self._plain(self._settle(wait, 'Нов отчет'))

    def close(self, wait):
        """End it as its user would; a question whether to end is answered with yes."""
        if self.alive():
            self._quiet(wait, 'Astrometrica се затваря')
            user.PostMessageW(self._main(), WM_CLOSE, 0, 0)
            end = time.monotonic() + 20
            while self.alive() and time.monotonic() < end:
                for handle, name in _windows(self.process):
                    if name == MESSAGE:
                        user.PostMessageW(handle, WM_COMMAND, YES, 0)
                wait(.5)
