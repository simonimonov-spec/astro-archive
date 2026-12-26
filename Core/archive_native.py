"""Python adapter for the native archive DLL. SQL values stay parameterized."""
import ctypes
from functools import lru_cache
import json
import math
from pathlib import Path
from Core.native import CoreError, _bind, _check_file

Reply=ctypes.CFUNCTYPE(ctypes.c_uint8,ctypes.c_void_p,ctypes.c_size_t)
Poll=ctypes.CFUNCTYPE(ctypes.c_uint8)


@lru_cache(maxsize=1)
def _load():
    path=Path(__file__).resolve().parents[1]/'Rust'/'Archive.dll'
    _check_file(path)
    dll=ctypes.CDLL(str(path))
    if _bind(dll,'astro_archive_abi',[],ctypes.c_uint32)() != 1:
        raise CoreError('Несъвместима версия на Archive.dll.')
    return _bind(dll,'astro_archive_request',
                 [ctypes.c_char_p,ctypes.c_size_t,Reply,Poll],ctypes.c_uint8)


def _request(payload,receive,cancel=None):
    raw=json.dumps(payload,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()
    failed=[]
    native_error=[]
    @Reply
    def callback(pointer,length):
        try:
            packet=json.loads(ctypes.string_at(pointer,length))
            if 'error' in packet:
                native_error.append(packet['error'])
            else:
                receive(packet)
            return 1
        except BaseException as error:
            failed.append(error)
            return 0
    @Poll
    def active():
        return int(cancel is None or not cancel.is_set())
    code=_load()(raw,len(raw),callback,active)
    if failed:
        raise failed[0]
    if code==2:
        raise InterruptedError('Индексирането е отменено.')
    if code:
        raise CoreError(native_error[0] if native_error else 'Неуспешна заявка към Archive.dll.')


def read(path,*queries,count_from_page=None):
    from Core.storage_native import for_catalog
    engine=for_catalog(path)  # the catalogue open for the session (Storage.dll)
    if engine is not None:
        return engine.read(*queries,count_from_page=count_from_page)
    results=[]
    def receive(packet):
        if 'columns' in packet:
            results.append((packet['columns'],[]))
        else:
            results[-1][1].extend(packet['rows'])
    prepared=[
        dict(sql=sql,args=[None if isinstance(a,float) and not math.isfinite(a) else a for a in args])
        for sql,args in queries]
    if count_from_page is not None:
        page_limit,page_offset=count_from_page
        prepared[1].update(pageLimit=page_limit,pageOffset=page_offset)
    _request(dict(op='read',path=str(path),queries=prepared),receive)
    return results


def read_rows(path,sql,args):
    (columns,rows),=read(path,(sql,args))
    return [dict(zip(columns,row)) for row in rows]


def fits_header(path,primary_only=False):
    """Primary and image header cards as (key, value) pairs; no pixel data is read. With
    primary_only just the first header (the image header is then empty)."""
    result={}
    try:_request(dict(op='fits',path=str(path),primaryOnly=bool(primary_only)),result.update)
    except CoreError as error:raise ValueError(str(error)) from None
    return result['primary'],result['image']


def fits_edit(path,operations):
    """Apply header operations to a FITS file as astropy did (see Rust/Archive/src/fitsedit.rs);
    {"fallback": reason} when astropy must do it, else {"resized": bool}."""
    result={}
    try:_request(dict(op='fitsEdit',path=str(path),operations=operations),result.update)
    except CoreError as error:raise ValueError(str(error)) from None
    return result


def fits_new_headers(hdus):
    """The header texts astropy writes for new HDUs (see Rust/Archive/src/fitsedit.rs new_headers):
    {"headers": [...]} or {"fallback": reason} when astropy must write the file."""
    result={}
    try:_request(dict(op='fitsNew',hdus=hdus),result.update)
    except CoreError as error:raise ValueError(str(error)) from None
    return result


def ecsv(keys,columns,limitations,linesep):
    """An ECSV report as astropy's Table wrote it (see Rust/Archive/src/ecsv.rs): {"text": ...} or
    {"fallback": reason} when astropy must write it."""
    result={}
    try:_request(dict(op='ecsv',keys=keys,columns=columns,limitations=limitations,linesep=linesep),result.update)
    except CoreError as error:raise ValueError(str(error)) from None
    return result


def constellations(points):
    """Long IAU constellation names for [(ra, dec)] in ICRS degrees, as astropy's get_constellation
    (see Rust/Archive/src/constellation.rs); '' for an invalid point."""
    names=[]
    try:_request(dict(op='constellation',points=[[float(r),float(d)] for r,d in points]),lambda packet:names.extend(packet['names']))
    except CoreError as error:raise ValueError(str(error)) from None
    return names


def put_files(path,archive,items,op='put'):
    """Write frame records ('put') or materials ('putAssets') in one transaction; returns their ids in order."""
    from Core.storage_native import for_catalog
    engine=for_catalog(path)  # the catalogue open for the session (Storage.dll)
    if engine is not None:
        try:return engine.put(archive,items,op)
        except CoreError as error:raise ValueError(str(error)) from None
    ids=[]
    try:_request(dict(op=op,path=str(path),archive=archive,items=items),lambda packet:ids.extend(packet['ids']))
    except CoreError as error:raise ValueError(str(error)) from None
    return ids


def search_area(folder,recursive,cancel,seconds=None):
    """Files of a search area for lost records: {files: [[path, size]], placeholders, errors, complete,
    exhausted}; see _pool in Backend/Archive/locate.py. Raises InterruptedError when cancelled."""
    import os
    result={}
    try:_request(dict(op='searchArea',folder=str(folder),recursive=bool(recursive),workers=min(8,os.cpu_count() or 1),seconds=seconds),result.update,cancel)
    except CoreError as error:raise OSError(str(error)) from None
    return result


def walk(root,image_extensions,asset_extensions,cancel,receive,workers=1):
    _request(dict(op='listing',root=str(root),images=sorted(e[1:] for e in image_extensions),
                  assets=sorted(e[1:] for e in asset_extensions),workers=workers),receive,cancel)
