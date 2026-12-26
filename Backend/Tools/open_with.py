""""Отвори с": the programs Windows knows for a file type, as Explorer lists them.

Read from the registry, nothing is changed: the default program for the extension, the
programs registered for it (OpenWithProgids) and the ones the user picked before
(OpenWithList, most recent first). A program is started with the file where it is.
"Избери друга програма…" opens the Windows "Open with" window.
"""
from __future__ import annotations
import ctypes, os, re, subprocess
from pathlib import Path

FILE_EXTS = r'Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts'
APP_PATHS = r'Software\Microsoft\Windows\CurrentVersion\App Paths'


def _read(root, key, name=''):
    """A registry value, or None (reader is replaced in tests)."""
    import winreg
    try:
        with winreg.OpenKey(root, key) as handle:
            return winreg.QueryValueEx(handle, name)[0]
    except OSError:
        return None


def _names(root, key, values=True):
    import winreg
    try:
        with winreg.OpenKey(root, key) as handle:
            out, index = [], 0
            while True:
                try:
                    out.append(winreg.EnumValue(handle, index)[0] if values else winreg.EnumKey(handle, index))
                except OSError:
                    return out
                index += 1
    except OSError:
        return []


def executable(command):
    """The program a command line starts: "C:\\x\\a.exe" "%1" → C:\\x\\a.exe."""
    if not command:
        return ''
    command = os.path.expandvars(command.strip())
    if command.startswith('"'):
        return command[1:].split('"', 1)[0]
    match = re.match(r'(.+?\.exe)\b', command, re.I)
    return match.group(1) if match else command.split(' ', 1)[0]


def _command_of_progid(progid):
    import winreg
    for verb in ('open', ''):
        command = _read(winreg.HKEY_CLASSES_ROOT, rf'{progid}\shell\{verb}\command' if verb else rf'{progid}\shell\command')
        if command:
            return command
    return None


def _command_of_app(exe):
    import winreg
    command = _read(winreg.HKEY_CLASSES_ROOT, rf'Applications\{exe}\shell\open\command')
    if command:
        return command
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        path = _read(root, rf'{APP_PATHS}\{exe}')
        if path:
            return f'"{path.strip(chr(34))}" "%1"'
    return None


def description(path):
    """The program's own name (FileDescription of the .exe), or its file name."""
    try:
        version = ctypes.windll.version
        size = version.GetFileVersionInfoSizeW(str(path), None)
        if size:
            data = ctypes.create_string_buffer(size)
            version.GetFileVersionInfoW(str(path), 0, size, data)
            pointer, length = ctypes.c_void_p(), ctypes.c_uint()
            if version.VerQueryValueW(data, r'\VarFileInfo\Translation', ctypes.byref(pointer), ctypes.byref(length)) and length.value:
                lang, page = ctypes.cast(pointer, ctypes.POINTER(ctypes.c_ushort * 2)).contents
                key = rf'\StringFileInfo\{lang:04x}{page:04x}\FileDescription'
                if version.VerQueryValueW(data, key, ctypes.byref(pointer), ctypes.byref(length)) and length.value:
                    text = ctypes.wstring_at(pointer, length.value).strip('\0 ')
                    if text:
                        return text
    except Exception:
        pass
    stem = Path(path).stem
    return stem[:1].upper() + stem[1:]  # "siril" → "Siril"


def handlers(extension):
    """[{name, exe, command, default}] for a file extension, default first, each program once."""
    import winreg
    ext = extension.lower() if extension.startswith('.') else '.' + extension.lower()
    found, seen = [], set()

    def add(command, default=False, name=None):
        exe = executable(command)
        if not command or not exe.lower().endswith('.exe') or not Path(exe).is_file() or 'windowsapps' in exe.lower():
            return  # store apps (they cannot be started from their folder) and broken entries are left out
        key = os.path.normcase(os.path.abspath(exe))
        if key in seen:
            return
        seen.add(key)
        name = name or description(exe)
        found.append(dict(name=name[:1].upper() + name[1:], exe=exe, command=command, default=default))  # "siril" → "Siril"

    chosen = _read(winreg.HKEY_CURRENT_USER, rf'{FILE_EXTS}\{ext}\UserChoice', 'ProgId') or _read(winreg.HKEY_CLASSES_ROOT, ext)
    if chosen:
        add(_command_of_app(chosen[len('Applications\\'):]) if chosen.startswith('Applications\\') else _command_of_progid(chosen), True)
    progids = _names(winreg.HKEY_CURRENT_USER, rf'{FILE_EXTS}\{ext}\OpenWithProgids') + _names(winreg.HKEY_CLASSES_ROOT, rf'{ext}\OpenWithProgids')
    recent = _read(winreg.HKEY_CURRENT_USER, rf'{FILE_EXTS}\{ext}\OpenWithList', 'MRUList') or ''
    apps = [_read(winreg.HKEY_CURRENT_USER, rf'{FILE_EXTS}\{ext}\OpenWithList', letter) for letter in recent]
    apps += _names(winreg.HKEY_CLASSES_ROOT, rf'{ext}\OpenWithList', values=False)
    for exe in apps:
        if exe:
            add(_command_of_app(exe), name=_read(winreg.HKEY_CLASSES_ROOT, rf'Applications\{exe}', 'FriendlyAppName'))
    for progid in progids:
        add(_command_of_progid(progid))
    return found


def command_line(command, paths):
    """The command for these files: %1 / %L is one file, %* all of them; none means the file goes last."""
    quoted = ' '.join(f'"{p}"' for p in paths)
    command = os.path.expandvars(command)
    line = re.sub(r'"?%([*1lL])"?|%\d', lambda found: quoted if found[1] == '*' else f'"{paths[0]}"' if found[1] else '', command)  # in one pass: a file's name may have % in it
    return line if line != command else f'{command} "{paths[0]}"'  # the command does not say where the file goes


def launch(handler, paths):
    """Start the program with the files: once with all of them (%*), otherwise once per file, as Explorer."""
    paths = [str(p) for p in paths]
    if not paths:
        return 0
    groups = [paths] if '%*' in handler['command'] else [[p] for p in paths]
    for group in groups:
        subprocess.Popen(command_line(handler['command'], group), cwd=str(Path(handler['exe']).parent))  # noqa: S603 - a program Windows has for this file type
    return len(paths)


def start(path):
    """Open a file with the program Windows opens it with, or let the user pick one."""
    try:
        os.startfile(path)  # noqa: S606 - the user's own file and program
    except OSError:
        choose_other(path)


def choose_other(path):
    """The Windows "Open with" window for one file."""
    subprocess.Popen(['rundll32.exe', 'shell32.dll,OpenAs_RunDLL', str(path)])  # noqa: S603,S607 - Windows' own dialog
