"""Signing in to IASC in the default browser of the computer, in a window with a profile of its own.

The password is typed on the page of IASC. The program never sees it: it takes only the sign-in cookie of
iasc.cosmosearch.org from this window and keeps it locked by Windows (DPAPI) for the present user. The own
profile is what lets it ask: browsers refuse such questions about the everyday profile, and it stays untouched.
Browsers made from Chromium answer over DevTools, Firefox over WebDriver BiDi, both on a local port.
"""
from __future__ import annotations
import base64, ctypes, json, re, secrets, socket, struct, subprocess, time, urllib.parse, urllib.request, winreg
from ctypes import wintypes
from pathlib import Path
from .site import HOST, ORIGIN, signed_in

WAIT = 600
HINT = 'Влез в отворения прозорец на браузъра и отметни „Remember me?“, за да важи входът по-дълго. Програмата не вижда паролата.'


class _Blob(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_char))]


def _dpapi(name, data):
    crypt, kernel = ctypes.WinDLL('crypt32'), ctypes.WinDLL('kernel32')
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    source, out = _Blob(len(data), ctypes.create_string_buffer(data, len(data))), _Blob()
    if not getattr(crypt, name)(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(out)):  # 1: never show a window
        raise ValueError('Запазеният вход не се отключва за този потребител на Windows. Влез отново.')
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        kernel.LocalFree(out.data)


def seal(cookies):
    return _dpapi('CryptProtectData', json.dumps(cookies).encode())


def unseal(data):
    return json.loads(_dpapi('CryptUnprotectData', data))


class Socket:
    """The little of RFC 6455 that a browser needs here: whole text messages over a local connection."""
    def __init__(self, url):
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != 'ws' or parts.hostname not in ('127.0.0.1', 'localhost'):
            raise ValueError('Невалидна връзка с прозореца за вход.')
        self.sock = socket.create_connection((parts.hostname, parts.port), 5)
        self.sock.settimeout(60)  # Firefox answers slowly while it starts, and it allows a single session
        key = base64.b64encode(secrets.token_bytes(16)).decode()
        self.sock.sendall(f'GET {parts.path} HTTP/1.1\r\nHost: {parts.netloc}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                          f'Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n'.encode())
        head = b''
        while not head.endswith(b'\r\n\r\n'):
            head += self._read(1)
        if b' 101 ' not in head.split(b'\r\n')[0]:
            raise ConnectionError('Прозорецът за вход не отговори.')

    def _read(self, size):
        data = b''
        while len(data) < size:
            part = self.sock.recv(size - len(data))
            if not part:
                raise ConnectionError('Прозорецът за вход е затворен.')
            data += part
        return data

    def ask(self, method, **params):
        body = json.dumps(dict(id=1, method=method, params=params)).encode()
        size = bytes([0x80 | len(body)]) if len(body) < 126 else b'\xfe' + struct.pack('>H', len(body))
        mask = secrets.token_bytes(4)
        self.sock.sendall(b'\x81' + size + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(body)))
        while True:
            text, last = b'', False
            while not last:
                first, size = self._read(2)
                size = struct.unpack('>H', self._read(2))[0] if size == 126 else struct.unpack('>Q', self._read(8))[0] if size == 127 else size
                text, last = text + self._read(size), first & 0x80
            if first & 0x0f in (0, 1) and (reply := json.loads(text)).get('id') == 1:
                if 'error' in reply:
                    raise ConnectionError('Браузърът отказа въпроса на плъгина.')
                return reply['result']

    def close(self):
        self.sock.close()


def _registry(root, path, name=''):
    try:
        with winreg.OpenKey(root, path) as key:
            return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return ''


def browser():
    """The program with which Windows opens links for this user."""
    choice = _registry(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice', 'ProgId')
    command = _registry(winreg.HKEY_CLASSES_ROOT, choice + r'\shell\open\command') if choice else ''
    match = re.match(r'\s*"([^"]+\.exe)"|\s*(\S+\.exe)', command, re.I)
    path = Path(match[1] or match[2]) if match else None
    if path is None or not path.is_file():
        raise ValueError('Windows не посочва браузър по подразбиране. Избери го в Настройки → Приложения → Приложения по подразбиране.')
    return path


class Chromium:
    """Chrome, Edge, Opera, Brave, Vivaldi and the like."""
    port_file = 'DevToolsActivePort'

    @staticmethod
    def command(program, profile, url, ask):
        return [program, f'--user-data-dir={profile}', '--no-first-run', '--no-default-browser-check', *(['--remote-debugging-port=0'] if ask else []), url]

    def __init__(self, port_file):
        port = int(port_file.read_text().split()[0])
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f'http://127.0.0.1:{port}/json/version', timeout=3) as response:
            self.socket = Socket(json.load(response)['webSocketDebuggerUrl'])

    def cookies(self):
        return [(c['domain'], c['name'], c['value']) for c in self.socket.ask('Storage.getCookies')['cookies']]

    def close(self):
        self.socket.ask('Browser.close')


class Firefox:
    port_file = 'WebDriverBiDiServer.json'

    @staticmethod
    def command(program, profile, url, ask):
        return [program, '-no-remote', '-profile', profile, *(['--remote-debugging-port=0'] if ask else []), url]

    def __init__(self, port_file):
        self.socket = Socket(f"ws://127.0.0.1:{int(json.loads(port_file.read_text())['ws_port'])}/session")
        self.socket.ask('session.new', capabilities={})

    def cookies(self):
        return [(c['domain'], c['name'], c['value']['value']) for c in self.socket.ask('storage.getCookies')['cookies'] if c['value']['type'] == 'string']

    def close(self):
        self.socket.ask('browser.close')


def kind(program):
    return Firefox if re.search('firefox|librewolf|waterfox|floorp|zen', program.stem, re.I) else Chromium


def show(folder, url, ask=False):
    """Open a page in the default browser with the profile of the plugin."""
    program = browser()
    profile = Path(folder) / program.stem.lower()  # each browser has its own form of a profile
    profile.mkdir(parents=True, exist_ok=True)
    port_file = profile / kind(program).port_file
    if ask:
        port_file.unlink(missing_ok=True)
    subprocess.Popen([str(part) for part in kind(program).command(program, profile, url, ask)],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return kind(program), port_file


def sign_in(folder, cancel, progress, wait=WAIT):
    """Wait until the user signs in and return the cookies of IASC; the window then closes."""
    make, port_file = show(folder, ORIGIN + '/Account/Login', ask=True)
    window, start = None, time.monotonic()
    try:
        while time.monotonic() - start < wait:
            if cancel.is_set():
                raise InterruptedError('Входът е отказан.')
            progress(0, 1, HINT)
            try:
                window = window or make(port_file)
                rows = [dict(name=name, value=value) for domain, name, value in window.cookies() if domain.lstrip('.') == HOST]
            except (OSError, ValueError, KeyError):
                if window:
                    raise InterruptedError('Прозорецът за вход е затворен.') from None
                if time.monotonic() - start > 40:  # it opened inside a window that was already there and does not listen
                    raise ValueError('Прозорецът на IASC вече е отворен. Затвори го и опитай пак.') from None
                rows = []
            if any(signed_in(row['name']) for row in rows):
                try:
                    window.close()
                except (OSError, ValueError, KeyError):  # it closes before it answers
                    pass
                return rows
            cancel.wait(1.5)
        raise ValueError('Времето за вход изтече. Натисни „Вход в IASC“ отново.')
    finally:
        if window:
            window.socket.close()


def everyday(url):
    """Open a page in the default browser as any other link, with the everyday profile of the user."""
    subprocess.Popen([str(browser()), url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
