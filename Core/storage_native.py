"""Python adapter for Storage.dll, the data engine that keeps the catalogue open for the session.

One Engine per data folder. Catalogue reads and writes that name its path (Core/archive_native.py)
go through the engine that has it open; see docs/PLAN-Rust-storage.md."""
from __future__ import annotations
import ctypes
from functools import lru_cache
import json
import math
import os
import re
from pathlib import Path
import threading
from Core.native import CoreError, _bind, _check_file

STORAGE_ABI = 2
Reply = ctypes.CFUNCTYPE(ctypes.c_uint8, ctypes.c_void_p, ctypes.c_size_t)
Poll = ctypes.CFUNCTYPE(ctypes.c_uint8)


@lru_cache(maxsize=1)
def _load():
    path = Path(__file__).resolve().parents[1] / 'Rust' / 'Storage.dll'
    _check_file(path)
    try:
        dll = ctypes.CDLL(str(path))
    except OSError as error:
        raise CoreError(f'Windows не успя да зареди {path}.\n{error}') from error
    version = _bind(dll, 'astro_storage_abi', [], ctypes.c_uint32)()
    if version != STORAGE_ABI:
        raise CoreError(f'Несъвместима Storage.dll. Очаквана версия {STORAGE_ABI}, намерена {version}.')
    return dict(
        open=_bind(dll, 'astro_storage_open', [ctypes.c_char_p, ctypes.c_size_t, Reply], ctypes.c_uint64),
        close=_bind(dll, 'astro_storage_close', [ctypes.c_uint64], ctypes.c_uint8),
        request=_bind(dll, 'astro_storage_request',
                      [ctypes.c_uint64, ctypes.c_char_p, ctypes.c_size_t, Reply, Poll], ctypes.c_uint8),
        call=_bind(dll, 'astro_storage_call', [ctypes.c_char_p, ctypes.c_size_t, Reply, Poll], ctypes.c_uint8))


def _send(function, payload, receive, cancel):
    """One command to Storage.dll; `receive` gets every answer packet. InterruptedError when
    `cancel` stopped it, CoreError with the DLL's message when it failed."""
    # A str is a request already in JSON (destinations() writes its parts once).
    raw = payload.encode() if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
    failed, native_error = [], []

    @Reply
    def callback(pointer, length):
        try:
            packet = json.loads(ctypes.string_at(pointer, length))
            if 'error' in packet:
                native_error.append(packet['error'])
            elif receive is not None:
                receive(packet)
            return 1
        except BaseException as error:
            failed.append(error)
            return 0

    @Poll
    def active():
        return int(cancel is None or not cancel.is_set())
    code = function(raw, len(raw), callback, active)
    if failed:
        raise failed[0]
    if code == 2:
        raise InterruptedError('Операцията е отменена.')
    if code:
        raise CoreError(native_error[0] if native_error else 'Неуспешна заявка към Storage.dll.')


def _workers(workers):
    return max(1, min(64, int(workers or os.cpu_count() or 1)))


def _each(op, paths, workers, cancel):
    """Results of `op` for every path, in the order of `paths` ({"meta"|"sha256"|"error"})."""
    paths = [str(p) for p in paths]
    out = [None] * len(paths)
    if paths:
        def receive(packet):
            for item in packet['results']:
                out[item['index']] = item
        _send(_load()['call'], dict(op=op, paths=paths, workers=_workers(workers)), receive, cancel)
    return out


def _problem(path, message):
    """The error Python's own code raised: FileNotFoundError for a missing file, else ValueError."""
    if not Path(path).exists():
        return FileNotFoundError(2, message, str(path))
    return ValueError(message)


def metadata_many(paths, workers=None, cancel=None):
    """metadata() of many files on several threads: [{"meta": ...} | {"error": text}] in order."""
    return _each('metadata', paths, workers, cancel)


def metadata(path):
    """The catalogue metadata of one image file (Rust/Storage/src/meta.rs)."""
    item, = metadata_many([path], 1)
    if 'error' in item:
        raise _problem(path, item['error'])
    return item['meta']


def sha256_many(paths, workers=None, cancel=None):
    """SHA-256 of many files, read in 4 MB parts: [{"sha256": hex} | {"error": text}] in order."""
    return _each('hash', paths, workers, cancel)


def sha256(path, cancel=None):
    item, = sha256_many([path], 1, cancel)
    if 'error' in item:
        if not Path(path).exists():
            raise FileNotFoundError(2, item['error'], str(path))
        raise OSError(item['error'])
    return item['sha256']


def remove_verified(source, copy, sha256, *, zip_sha256=None):
    result = {}
    try:
        _send(_load()['call'], dict(op='removeVerified', source=str(source), copy=str(copy), sha256=sha256, zipSha256=zip_sha256), result.update, None)
    except CoreError as error:
        raise OSError(str(error)) from None
    if not result.get('removed'):
        raise OSError('Оригиналът не беше преместен.')


def move(source, target, hide_parent=False):
    """One rename on the same disk that never replaces anything (Rust/Storage/src/fsops.rs).
    Returns None when moved, 'exists' when the target is taken, 'otherDisk' when the two paths
    are on different disks; nothing is copied. OSError for any other failure."""
    out = {}
    try:
        _send(_load()['call'], dict(op='move', **{'from': str(source)}, to=str(target), hideParent=bool(hide_parent)),
              out.update, None)
    except CoreError as error:
        raise OSError(str(error)) from None
    return None if out.get('moved') else out.get('reason', 'failed')


def copy_many(items, workers=None, cancel=None, verify=True, journal=None):
    """Copy files into an archive (Rust/Storage/src/copy.rs). `items` are dict(source, target,
    sha256=None): the source is read once, its SHA-256 is computed from the bytes written and
    compared with sha256 when given; the copy is written to the disk, read back without the
    cache, and published at target or the next free name, never replacing anything.
    With root in an item the target must lie in that folder with no link (symlink, junction)
    on the way. The temporary copies are .astroarchive-<journal>-<index>.partial beside their
    targets (Backend/Archive/journal.py). Returns (results, stopped): results in the order of `items`, each dict(target, sha256, size,
    mtime) or dict(error); a file not reached is None. When `cancel` stopped the work, the files
    already published are in the results and `stopped` is True."""
    out = [None] * len(items)
    if not items:
        return out, False
    def receive(packet):
        for item in packet['results']:
            out[item.pop('index')] = item
    payload = dict(op='copy', items=[dict(source=str(i['source']), target=str(i['target']),
                                          **({'root': str(i['root'])} if i.get('root') else {}),
                                          **({'sha256': i['sha256']} if i.get('sha256') else {})) for i in items],
                   workers=_workers(workers), verify=bool(verify), **({'journal': journal} if journal else {}))
    try:
        _send(_load()['call'], payload, receive, cancel)
    except InterruptedError:
        return out, True
    return out, False


def verify_many(items, workers=None, cancel=None):
    """Read files back from the disk without the system cache, in a bounded worker pool,
    and compare each with its SHA-256 (Rust/Storage/src/copy.rs). `items` are dict(path, sha256).
    Returns (results, stopped): results in the order of `items`, each dict(same, sha256) or
    dict(error); a file not reached before `cancel` stopped the work is None."""
    out = [None] * len(items)
    if not items:
        return out, False
    def receive(packet):
        for item in packet['results']:
            out[item.pop('index')] = item
    payload = dict(op='verify', items=[dict(path=str(i['path']), sha256=i['sha256']) for i in items],
                   workers=_workers(workers))
    try:
        _send(_load()['call'], payload, receive, cancel)
    except InterruptedError:
        return out, True
    return out, False


_HEADERS = frozenset(('GAIN', 'CCD-TEMP', 'XBINNING', 'YBINNING', 'IMAGETYP', 'FRAME', 'INSTRUME', 'RA', 'DEC', 'OBJCTRA', 'OBJCTDEC'))


def _formulas(layout):
    levels = layout.get('levels') if isinstance(layout.get('levels'), list) else []
    return [str(f) for f in [layout.get('fileFormula', '{filename}'), *(l.get('formula', '') for l in levels if isinstance(l, dict))]]


def destinations(layout, items):
    """Paths of files in an archive by its layout (Rust/Storage/src/structure.rs): `items` are
    (meta, name). Returns a list of "/"-separated paths, None where Python must compute the path
    (Backend/Archive/structure.py destinations())."""
    out = [None] * len(items)
    if any(level.get('only') for level in layout.get('levels') or []) or any('conditions' in formula for formula in _formulas(layout)):
        return out  # the layout of the calibration frames is known only to Python
    # Only the headers the layout can read go to Rust: those of the derived fields and those a
    # formula names. The others cannot change a path, and FITS headers are long.
    wanted = _HEADERS | {key for formula in _formulas(layout) for key in re.findall(r'\{([^{}:]{1,200})', formula)}
    parts, places = [], []
    for index, (meta, name) in enumerate(items):
        headers = meta.get('headers')
        small = dict(meta, headers={k: v for k, v in headers.items() if k in wanted}) if isinstance(headers, dict) else meta
        try:
            parts.append(json.dumps(dict(meta=small, name=name), ensure_ascii=False, allow_nan=False))
        except (TypeError, ValueError):
            continue  # NaN or infinity: json has no word for it; Python computes this one
        places.append(index)
    if not parts:
        return out
    found = []
    request = '{"op":"destinations","layout":' + json.dumps(layout, ensure_ascii=False) + ',"items":[' + ','.join(parts) + ']}'
    _send(_load()['call'], request, lambda packet: found.extend(packet['paths']), None)
    for index, path in zip(places, found):
        out[index] = path
    return out


def _key(path):
    return os.path.normcase(os.path.abspath(str(path)))


_open = {}  # catalogue path -> Engine
_guard = threading.Lock()


def for_catalog(path):
    """The engine that has the catalogue at `path` open, or None."""
    with _guard:
        return _open.get(_key(path))


class Engine:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.path = self.folder / 'catalog.sqlite3'
        errors = []

        @Reply
        def collect(pointer, length):
            errors.append(json.loads(ctypes.string_at(pointer, length)).get('error', ''))
            return 1
        raw = str(self.folder).encode('utf-8')
        self.handle = _load()['open'](raw, len(raw), collect)
        if not self.handle:
            raise CoreError(errors[0] if errors else 'Каталогът не беше отворен.')
        with _guard:
            _open[_key(self.path)] = self

    def request(self, payload, receive=None, cancel=None):
        """Send one command; `receive` gets every answer packet. Raises InterruptedError when
        `cancel` stopped it and CoreError with the engine's message when it failed."""
        if not self.handle:
            raise CoreError('Каталогът е затворен.')
        handle = self.handle
        _send(lambda *args: _load()['request'](handle, *args), payload, receive, cancel)

    def one(self, payload):
        """A command whose answer is one packet."""
        result = {}
        self.request(payload, result.update)
        return result

    def migrate(self, backup=None):
        return self.one(dict(op='migrate', backup=str(backup) if backup else None))['version']

    def read(self, *queries, count_from_page=None):
        results = []

        def receive(packet):
            if 'columns' in packet:
                results.append((packet['columns'], []))
            else:
                results[-1][1].extend(packet['rows'])
        prepared = [dict(sql=sql, args=[None if isinstance(a, float) and not math.isfinite(a) else a for a in args])
                    for sql, args in queries]
        if count_from_page is not None:
            page_limit, page_offset = count_from_page
            prepared[1].update(pageLimit=page_limit, pageOffset=page_offset)
        self.request(dict(op='read', queries=prepared), receive)
        return results

    def put(self, archive, items, op='put'):
        ids = []
        self.request(dict(op=op, archive=archive, items=items), lambda packet: ids.extend(packet['ids']))
        return ids

    def index(self, archive, items, receive, cancel=None, stacks=False, reference=False, workers=None):
        """Read and record the changed files of a scan (the loop of Catalog.scan): `items` are
        dict(path, relative, added=None, location=None). `receive` gets {"done": n,
        "problems": [{"path", "problem"}]} as the work goes on. Files already read are recorded
        before InterruptedError when `cancel` stops it."""
        if not items:
            return
        self.request(dict(op='index', archive=archive, items=items, stacks=bool(stacks),
                          reference=bool(reference), workers=_workers(workers)), receive, cancel)

    def browse(self, archive):
        """(rows, groups, children) of BrowseIndex: the archive's active records as Catalog.query
        (slim=True) gives them, the totals of every folder and each folder's direct children."""
        rows, out = [], {}

        def receive(packet):
            if 'rows' in packet:
                rows.extend(packet['rows'])
            else:
                out.update(packet)
        self.request(dict(op='browse', archive=archive), receive)
        return rows, out['groups'], {parent: set(names) for parent, names in out['children'].items()}

    def backup(self, target):
        """A consistent copy of the catalogue at `target`, taken while the program keeps working."""
        return self.one(dict(op='backup', target=str(target)))['target']

    def close(self):
        with _guard:
            if _open.get(_key(self.path)) is self:
                del _open[_key(self.path)]
        handle, self.handle = self.handle, 0
        if handle:
            _load()['close'](handle)
