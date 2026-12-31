"""Share.dll for Python: the encrypted connections and the files that move over them. Everything slow runs there."""
from __future__ import annotations
import ctypes, hashlib, json, os
from pathlib import Path

ABI = 1
Reply = ctypes.CFUNCTYPE(ctypes.c_uint8, ctypes.c_void_p, ctypes.c_size_t)
Poll = ctypes.CFUNCTYPE(ctypes.c_uint8)
AWAY = ('offline', 'timeout', 'stopped', 'busy')


class Trouble(OSError):
    """What went wrong, in words for the user; ``code`` is for the program."""
    def __init__(self, text, code):
        super().__init__(text)
        self.code = code


def library(folder):
    """The library, loaded from a copy in the plugin's own folder: Windows does not let a loaded file be replaced,
    and an update of the plugin has to replace it."""
    source = Path(__file__).with_name('Share.dll')
    expected = source.with_name('Share.dll.sha256').read_text(encoding='ascii').strip().lower()
    raw = source.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise RuntimeError('Share.dll е повредена. Инсталирай плъгина отново.')
    copy = Path(folder) / f'Share-{expected[:12]}.dll'
    for old in Path(folder).glob('Share-*.dll'):
        if old != copy:
            try:
                old.unlink()
            except OSError:
                pass  # still loaded from before the update; the next start removes it
    if not copy.is_file() or hashlib.sha256(copy.read_bytes()).hexdigest() != expected:
        part = copy.with_suffix('.part')
        part.write_bytes(raw)
        part.replace(copy)
    dll = ctypes.CDLL(str(copy))
    dll.astro_share_abi.restype = ctypes.c_uint32
    dll.astro_share_open.argtypes, dll.astro_share_open.restype = [ctypes.c_char_p, ctypes.c_size_t, Reply], ctypes.c_uint64
    dll.astro_share_request.argtypes = [ctypes.c_uint64, ctypes.c_char_p, ctypes.c_size_t, Reply, Poll]
    dll.astro_share_request.restype = ctypes.c_uint8
    dll.astro_share_close.argtypes, dll.astro_share_close.restype = [ctypes.c_uint64], ctypes.c_uint8
    if dll.astro_share_abi() != ABI:
        raise RuntimeError('Share.dll е от друга версия на плъгина. Инсталирай го отново.')
    return dll


class Engine:
    def __init__(self, folder, identity):
        """``identity``: {cert, key}, or {} to make a new one; it is then in ``self.made``."""
        self.dll = library(folder)
        raw, answer = json.dumps(identity).encode(), []
        def reply(pointer, length):
            answer.append(json.loads(ctypes.string_at(pointer, length)))
            return 1
        self.handle = self.dll.astro_share_open(raw, len(raw), Reply(reply))
        if not self.handle:
            raise Trouble(answer[-1]['error'] if answer else 'Споделянето не тръгна.', answer[-1].get('code', '') if answer else '')
        self.id, self.made = answer[-1]['id'], None if identity else dict(cert=answer[-1]['cert'], key=answer[-1]['key'])

    def request(self, do, cancel=None, progress=None, **p):
        """One request; ``progress`` gets {done, total, line, files, count, seconds} while files move."""
        raw, answer, failed = json.dumps(dict(p, do=do), ensure_ascii=False).encode(), [], []
        @Reply
        def reply(pointer, length):
            try:
                packet = json.loads(ctypes.string_at(pointer, length))
                if 'progress' not in packet:
                    answer.append(packet)
                elif progress:
                    progress(packet['progress'])
                return 1
            except BaseException as error:  # nothing may be raised into the library
                failed.append(error)
                return 0
        @Poll
        def active():
            return int(not failed and not (cancel is not None and cancel.is_set()))
        code = self.dll.astro_share_request(self.handle, raw, len(raw), reply, active)
        if failed:
            raise failed[0]
        if code:
            error = answer[-1] if answer else {}
            raise Trouble(error.get('error', 'Споделянето прекъсна.'), error.get('code', ''))
        return answer[-1]

    def close(self):
        self.dll.astro_share_close(self.handle)
