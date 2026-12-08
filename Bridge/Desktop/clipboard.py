# Beta 1.3 UI
"""Files on the Windows clipboard (CF_HDROP), so Explorer and other programs paste real files."""
import ctypes, struct, sys
from ctypes import wintypes

CF_HDROP = 15
GMEM_MOVEABLE = 0x2
COPY, MOVE = 1, 2


def _api():
    if sys.platform != 'win32':
        raise OSError('Клипбордът за файлове работи само в Windows.')
    user, kernel, shell = ctypes.windll.user32, ctypes.windll.kernel32, ctypes.windll.shell32
    user.OpenClipboard.argtypes = [wintypes.HWND]
    user.GetClipboardData.restype = wintypes.HANDLE
    user.GetClipboardData.argtypes = [wintypes.UINT]
    user.SetClipboardData.restype = wintypes.HANDLE
    user.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
    kernel.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel.GlobalLock.restype = ctypes.c_void_p
    kernel.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel.GlobalFree.argtypes = [wintypes.HGLOBAL]
    shell.DragQueryFileW.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
    return user, kernel, shell


class _Open:
    def __init__(self, user):
        self.user = user

    def __enter__(self):
        if not self.user.OpenClipboard(None):
            raise OSError('Клипбордът е зает от друга програма. Опитай отново.')

    def __exit__(self, *error):
        self.user.CloseClipboard()


def _put(user, kernel, kind, data):
    handle = kernel.GlobalAlloc(GMEM_MOVEABLE, len(data))
    pointer = kernel.GlobalLock(handle)
    ctypes.memmove(pointer, data, len(data))
    kernel.GlobalUnlock(handle)
    if not user.SetClipboardData(kind, handle):
        kernel.GlobalFree(handle)
        raise OSError('Файловете не могат да се поставят в клипборда.')


def write_files(paths, cut=False):
    """Put ``paths`` on the clipboard; ``cut`` tells the pasting program to move them."""
    user, kernel, _ = _api()
    names = ''.join(str(p) + '\0' for p in paths) + '\0'
    # DROPFILES: offset of the list, point, not-client flag, wide characters.
    drop = struct.pack('<IiiII', 20, 0, 0, 0, 1) + names.encode('utf-16-le')
    with _Open(user):
        user.EmptyClipboard()
        _put(user, kernel, CF_HDROP, drop)
        _put(user, kernel, user.RegisterClipboardFormatW('Preferred DropEffect'), struct.pack('<I', MOVE if cut else COPY))
    return dict(count=len(paths), cut=cut)


def read_files():
    """Files copied or cut in Explorer (or another program); empty when there are none."""
    user, kernel, shell = _api()
    with _Open(user):
        handle = user.GetClipboardData(CF_HDROP)
        if not handle:
            return dict(files=[], cut=False)
        count = shell.DragQueryFileW(handle, 0xFFFFFFFF, None, 0)
        files = []
        for index in range(count):
            size = shell.DragQueryFileW(handle, index, None, 0) + 1
            buffer = ctypes.create_unicode_buffer(size)
            shell.DragQueryFileW(handle, index, buffer, size)
            files.append(buffer.value)
        effect = user.GetClipboardData(user.RegisterClipboardFormatW('Preferred DropEffect'))
        cut = False
        if effect:
            pointer = kernel.GlobalLock(effect)
            if pointer:
                cut = bool(ctypes.c_uint32.from_address(pointer).value & MOVE)
                kernel.GlobalUnlock(effect)
        return dict(files=files, cut=cut)
