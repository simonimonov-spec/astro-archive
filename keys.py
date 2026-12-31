"""Who this program is to the other computers. The private key is kept encrypted for this Windows user (DPAPI)."""
from __future__ import annotations
import ctypes, json, os
from ctypes import wintypes
from pathlib import Path


class _Blob(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_char))]


def _dpapi(name, data):
    crypt, kernel = ctypes.WinDLL('crypt32'), ctypes.WinDLL('kernel32')
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    source, out = _Blob(len(data), ctypes.create_string_buffer(data, len(data))), _Blob()
    if not getattr(crypt, name)(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(out)):  # 1: never show a window
        raise ValueError('Ключът за споделяне е на друг потребител на Windows. Включи споделянето и свържи компютрите отново.')
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        kernel.LocalFree(out.data)


def write(path, value):
    """Whole or not at all, even when the power goes."""
    part = Path(path).with_name(Path(path).name + '.part')
    with part.open('w', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False)
        stream.flush()
        os.fsync(stream.fileno())
    part.replace(path)


def read(path, other):
    try:
        value = json.loads(Path(path).read_text(encoding='utf-8'))
        return value if type(value) is type(other) else other
    except (OSError, ValueError):
        return other


def save(path, cert, key):
    write(path, dict(cert=cert, key=_dpapi('CryptProtectData', bytes.fromhex(key)).hex()))


def load(path):
    """{cert, key}, or {} when there is none yet. ValueError when the key cannot be opened: a new one is made only
    if the user agrees, because every connected computer knows the old one."""
    saved = read(path, {})
    if not saved:
        return {}
    try:
        return dict(cert=saved['cert'], key=_dpapi('CryptUnprotectData', bytes.fromhex(saved['key'])).hex())
    except (KeyError, TypeError) as error:
        raise ValueError('Файлът с ключа за споделяне е повреден.') from error
