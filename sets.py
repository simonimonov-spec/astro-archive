"""The frames of an image set on the disk: download, check, compress after the campaign, open again.

A folder appears in the archive whole or not at all, and existing files are never replaced.
"""
from __future__ import annotations
import hashlib, os, re, shutil, uuid, zipfile
from pathlib import Path, PurePosixPath

FITS = ('.fits', '.fit', '.fts')
MOST_ZIP, MOST_SET, ROOM = 500 * 2**20, 2 * 2**30, 64 * 2**20
BLOCK = 2**20


def check(cancel):
    if cancel.is_set():
        raise InterruptedError('Спряно.')


def folder_name(value):
    """A name from the site as a folder name that Windows accepts."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', str(value)).strip(' .')[:80].rstrip(' .')
    return '_' + name if not name or re.match(r'(?i)(CON|PRN|AUX|NUL|COM\d|LPT\d)(\.|$)', name) else name


def frames(folder):
    return sorted((p for p in Path(folder).glob('*') if p.suffix.lower() in FITS), key=lambda p: p.name.casefold())


def squeezed(folder):
    """The frames that the program itself has compressed (.fits.fz, the tool for memory)."""
    return sorted(Path(folder).glob('*.fz'))


def plain(folder, spare):
    """The frames of a set as Astrometrica reads them. The squeezed ones are written out in `spare`; the archive stays as it is."""
    files, packed = frames(folder), squeezed(folder)
    if packed:
        from astropy.io import fits
        shutil.rmtree(spare, ignore_errors=True)
        spare.mkdir(parents=True, exist_ok=True)
    for path in packed:
        if path.with_suffix('') not in files:
            with fits.open(path, memmap=False) as hdus:
                fits.PrimaryHDU(hdus[1].data, hdus[1].header).writeto(spare / path.stem, overwrite=True)
            files.append(spare / path.stem)
    return sorted(files, key=lambda p: p.name.casefold())


def seen(path):
    """When a frame was exposed, from its header; also proves that the file is a whole FITS picture."""
    from astropy.io import fits
    try:
        with fits.open(path, memmap=True, do_not_scale_image_data=True) as hdus:
            picture = next((h for h in hdus if h.header.get('NAXIS', 0) >= 2), None)
            if picture is None or path.stat().st_size < hdus[-1].fileinfo()['datLoc'] + hdus[-1].size:
                raise ValueError
            head = picture.header
            return dict(telescope=str(head.get('TELESCOP', '')).strip(), time=str(head.get('DATE-OBS', ''))[:19], ra=float(head['CRVAL1']), dec=float(head['CRVAL2']))
    except (OSError, ValueError, KeyError, TypeError):
        raise ValueError(f'Кадърът {path.name} е повреден или непълен.') from None


def _members(archive):
    """The FITS files of a package. Everything else in it is left out, and unsafe paths are refused."""
    result, names, total = [], set(), 0
    for info in archive.infolist():
        path = PurePosixPath(info.filename.replace('\\', '/'))
        if info.is_dir() or path.suffix.lower() not in FITS:
            continue
        total += info.file_size
        if path.is_absolute() or '..' in path.parts or info.flag_bits & 1 or folder_name(path.name) != path.name or path.name.casefold() in names:
            raise ValueError('Пакетът от IASC съдържа недопустими имена.')
        if total > MOST_SET or len(result) >= 100:
            raise ValueError('Пакетът от IASC е неочаквано голям.')
        names.add(path.name.casefold())
        result.append((info, path.name))
    if not result:
        raise ValueError('В пакета от IASC няма FITS кадри.')
    return result, total


def unpack(package, target, cancel, progress=lambda *_: None):
    """All frames of a ZIP into a new folder; its checksums are verified by reading to the end."""
    target = Path(target)
    if target.exists():
        raise ValueError(f'Папката „{target.name}“ вече съществува. Нищо не е променено.')
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = target.parent / ('.iasc-' + uuid.uuid4().hex)
    try:
        with zipfile.ZipFile(package) as archive:
            members, total = _members(archive)
            if shutil.disk_usage(target.parent).free < total + ROOM:
                raise ValueError('Няма място на диска за кадрите.')
            staging.mkdir()
            for number, (info, name) in enumerate(members, 1):
                progress(number, len(members), f'Разархивиране · {name}')
                with archive.open(info) as source, open(staging / name, 'xb') as out:
                    while chunk := source.read(BLOCK):
                        check(cancel)
                        out.write(chunk)
                    out.flush()
                    os.fsync(out.fileno())
        result = [seen(path) for path in frames(staging)]
        staging.rename(target)
        return result
    except zipfile.BadZipFile:
        raise ValueError('Пакетът е повреден. Нищо не е добавено в архива.') from None
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def download(client, url, target, cache, cancel, progress):
    """One image set from IASC into its own folder; returns the time and place of each frame."""
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    package = cache / (uuid.uuid4().hex + '.part')
    name = Path(target).name
    try:
        with client.open(url, 60) as response, open(package, 'xb') as out:
            total, size = int(response.headers.get('Content-Length') or 0), 0
            if total > MOST_ZIP or shutil.disk_usage(cache).free < (total or MOST_ZIP) + ROOM:
                raise ValueError('Няма място на диска за пакета или той е неочаквано голям.')
            while chunk := response.read(BLOCK):
                check(cancel)
                size += len(chunk)
                if size > MOST_ZIP:
                    raise ValueError('Пакетът от IASC е неочаквано голям.')
                out.write(chunk)
                progress(size, max(total, size), f'{name} · {size / 1e6:.0f} MB')
        if total and size != total:
            raise ValueError('Изтеглянето прекъсна. Ще се опита отново.')
        return unpack(package, target, cancel, progress)
    finally:
        package.unlink(missing_ok=True)


def _digest(stream, cancel):
    value = hashlib.sha256()
    while chunk := stream.read(BLOCK):
        check(cancel)
        value.update(chunk)
    return value.digest()


def pack(folder, cancel, progress=lambda *_: None):
    """Compress a set beside its folder. The frames go only after the ZIP is read back and is the same."""
    folder = Path(folder)
    files, package = frames(folder), folder.with_name(folder.name + '.zip')
    if not files or package.exists():
        raise ValueError(f'„{folder.name}“ няма кадри или вече е компресиран.')
    part = package.with_name('.iasc-' + uuid.uuid4().hex)
    try:
        with zipfile.ZipFile(part, 'x', zipfile.ZIP_DEFLATED) as archive:
            for number, path in enumerate(files, 1):
                check(cancel)
                progress(number, len(files), f'Компресиране · {folder.name}')
                archive.write(path, path.name)
        with zipfile.ZipFile(part) as archive:
            for path in files:
                with open(path, 'rb') as original, archive.open(path.name) as packed:
                    if _digest(original, cancel) != _digest(packed, cancel):
                        raise ValueError(f'Проверката на „{package.name}“ не мина. Кадрите са оставени.')
        part.rename(package)
    finally:
        part.unlink(missing_ok=True)
    for path in files:
        path.unlink()
    if not any(folder.iterdir()):
        folder.rmdir()
    return package


def recycle(folder):
    """Move the frames of a set to the Recycle Bin of Windows."""
    from PySide6.QtCore import QFile
    if not QFile.moveToTrash(str(folder)):
        raise ValueError(f'„{Path(folder).name}“ не се премести в Кошчето. Кадрите са оставени.')
