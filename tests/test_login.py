import base64, hashlib, json, socket, struct, tempfile, threading, unittest
from pathlib import Path
from unittest import mock
from .support import login

COOKIES = [dict(name='.AspNet.ApplicationCookie', value='тайна')]


class Window(threading.Thread):
    """A browser window that speaks the least of WebSocket: one question, one answer."""
    def __init__(self, answers):
        super().__init__(daemon=True)
        self.server, self.answers, self.heard = socket.create_server(('127.0.0.1', 0)), answers, []
        self.port = self.server.getsockname()[1]
        self.start()

    def run(self):
        line, _ = self.server.accept()
        with line, line.makefile('rb') as stream:
            head = list(iter(stream.readline, b'\r\n'))
            key = next(l.split(b': ')[1].strip() for l in head if l.lower().startswith(b'sec-websocket-key'))
            accept = base64.b64encode(hashlib.sha1(key + b'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest())
            line.sendall(b'HTTP/1.1 101 Switching Protocols\r\nSec-WebSocket-Accept: ' + accept + b'\r\n\r\n')
            while head := stream.read(2):
                size = head[1] & 127
                size = struct.unpack('>H', stream.read(2))[0] if size == 126 else size
                mask = stream.read(4)
                asked = json.loads(bytes(b ^ mask[i % 4] for i, b in enumerate(stream.read(size))))
                self.heard.append(asked['method'])
                body = json.dumps(dict(id=asked['id'], **self.answers[asked['method']])).encode()
                line.sendall(b'\x81\x02{}')  # an event that nobody asked for comes first
                half = len(body) // 2      # and the answer comes in two parts
                for first, part in ((0x01, body[:half]), (0x80, body[half:])):
                    line.sendall(bytes([first]) + (bytes([len(part)]) if len(part) < 126 else b'\x7e' + struct.pack('>H', len(part))) + part)


class LoginTests(unittest.TestCase):
    def test_the_session_is_locked_by_windows(self):
        body = login.seal(COOKIES)
        self.assertNotIn('тайна'.encode(), body)
        self.assertNotIn(b'\\u0442', body)
        self.assertEqual(login.unseal(body), COOKIES)
        with self.assertRaises(ValueError):
            login.unseal(b'broken' + body)

    def test_cookies_of_a_firefox_window(self):
        row = lambda domain, name: dict(domain=domain, name=name, value=dict(type='string', value='v' * 200))
        window = Window({'session.new': dict(type='success', result={}), 'browser.close': dict(type='success', result={}),
                         'storage.getCookies': dict(type='success', result=dict(cookies=[row('iasc.cosmosearch.org', '.AspNet.ApplicationCookie'), row('example.org', 'other')]))})
        with tempfile.TemporaryDirectory() as folder:
            port_file = Path(folder) / 'port.json'
            port_file.write_text(json.dumps(dict(ws_port=window.port)))
            with mock.patch.object(login, 'show', return_value=(login.Firefox, port_file)):
                rows = login.sign_in(folder, threading.Event(), lambda *_: None, wait=5)
        self.assertEqual(rows, [dict(name='.AspNet.ApplicationCookie', value='v' * 200)])  # only those of IASC
        self.assertEqual(window.heard, ['session.new', 'storage.getCookies', 'browser.close'])

    def test_a_refusal_is_an_error(self):
        window = Window({'x': dict(type='error', error='no')})
        line = login.Socket(f'ws://127.0.0.1:{window.port}/session')
        with self.assertRaises(ConnectionError):
            line.ask('x')
        line.close()

    def test_only_this_computer(self):
        with self.assertRaises(ValueError):
            login.Socket('ws://example.org:80/x')

    def test_the_default_browser_is_asked_from_windows(self):
        with tempfile.TemporaryDirectory() as folder:
            program = Path(folder) / 'My Browser.exe'
            program.touch()
            with mock.patch.object(login, '_registry', side_effect=['MyHTML', f'"{program}" --single -- "%1"']):
                self.assertEqual(login.browser(), program)
            with mock.patch.object(login, '_registry', return_value=''), self.assertRaises(ValueError):
                login.browser()
        kinds = {name: login.kind(Path(name + '.exe')) for name in ('firefox', 'opera', 'chrome', 'msedge', 'brave')}
        self.assertEqual([k for k, v in kinds.items() if v is login.Firefox], ['firefox'])
