"""Lossless compression of frames: "name.fit" → "name.fit.fz".

The pixels are Rice coded in tiles, one per row, as the FITS standard describes (FITS 4.0, section 10;
Pence, Seaman, White 2009, PASP 121, 414) and as fpack of CFITSIO does. Siril, Astropy and every program
on CFITSIO read the file directly. Only whole numbers are packed: for decimals (stacks) Rice loses detail.
"""
from __future__ import annotations
import io, os, shutil, uuid
from pathlib import Path
from Backend.Fits.images import FITS

# These describe the storage, not the picture; the compressed file has its own.
STORAGE = {'SIMPLE', 'XTENSION', 'EXTEND', 'PCOUNT', 'GCOUNT', 'CHECKSUM', 'DATASUM', 'EXTNAME'}
SHAPE = {'BITPIX', 'NAXIS', 'NAXIS1', 'NAXIS2', 'NAXIS3', 'BZERO', 'BSCALE'}  # the same values; Astropy words the comments


LEAST = .95   # bigger than this part of the original: not worth it (12-bit cameras through NINA: 0,97)
SAMPLE = 256  # rows read for an estimate


def packable(path):
    """True for a FITS file that is not compressed yet, by its name."""
    suffix = Path(path).suffix.lower()
    return suffix in FITS and suffix != '.fz'


def _cards(header):
    """The header as it must come back: the cards in their order, and the shape and scaling by value.
    A keyword written twice with the same value (Pan-STARRS frames) counts once, as Astropy keeps it."""
    cards, shape, seen = [], {'BZERO': 0, 'BSCALE': 1}, set()
    for card in header.cards:
        key, value = card.keyword, card.value
        if key in STORAGE:
            continue
        if key in SHAPE:
            shape[key] = value
        elif key in ('COMMENT', 'HISTORY', '') or (key, str(value)) not in seen:
            cards.append((key, value, card.comment))
            seen.add((key, str(value)))
    return cards, shape


def _image(hdus):
    """The one image of the file, when all of it can be kept; called before the data are read: scaling changes the header."""
    image = hdus[0]
    raw, zero, scale = image.header['BITPIX'], image.header.get('BZERO', 0), image.header.get('BSCALE', 1)
    if len(hdus) != 1 or image.header['NAXIS'] < 2:
        raise ValueError('Файлът не е обикновен кадър с едно изображение.')
    if raw not in (8, 16, 32) or scale != 1 or zero not in (0, 1 << (raw - 1)):
        raise ValueError('Кадърът пази дробни стойности и не може да се компресира без загуба.')
    return image


def ratio(source):
    """About what part of its size the frame will take, from SAMPLE rows in its middle (every row is compressed by itself).
    1 when it cannot be compressed or it is not worth it."""
    from astropy.io import fits
    with fits.open(source, memmap=False) as hdus:
        try:
            image = _image(hdus)
        except ValueError:
            return 1
        top = max(0, image.shape[-2] - SAMPLE) // 2
        part = image.section[..., top:top + SAMPLE, :]
    out = io.BytesIO()
    fits.HDUList([fits.PrimaryHDU(), fits.CompImageHDU(part, compression_type='RICE_1')]).writeto(out)
    found = out.tell() / part.nbytes
    return found if found < LEAST else 1


def _same(packed, header, data):
    """The compressed file gives exactly these pixels and this header."""
    import numpy as np
    from astropy.io import fits
    with fits.open(packed, memmap=False) as hdus:
        again = hdus[1]
        return _cards(again.header) == _cards(header) and again.data.dtype == data.dtype and np.array_equal(again.data, data)


def holds(packed, source):
    """True when the compressed file ``packed`` was made of the frame ``source``, or of a copy of it."""
    from astropy.io import fits
    with fits.open(source, memmap=False) as hdus:
        image = _image(hdus)
        return _same(packed, image.header.copy(), image.data)


def pack_file(source, folder=None):
    """Write the compressed copy of ``source`` under a hidden temporary name in its folder and return
    that path. The copy is read back and must give the same pixels and the same header; otherwise it
    is removed and ValueError says why. ``source`` is only read."""
    from astropy.io import fits
    source = Path(source)
    temporary = Path(folder or source.parent) / f'.{uuid.uuid4().hex}.partial'
    try:
        with fits.open(source, memmap=False) as hdus:
            image = _image(hdus)
            header, data = image.header.copy(), image.data
            fits.HDUList([fits.PrimaryHDU(), fits.CompImageHDU(data, header, compression_type='RICE_1')]).writeto(temporary)
        with temporary.open('r+b') as stream:
            os.fsync(stream.fileno())
        if not _same(temporary, header, data):
            raise ValueError('Компресираното копие не съвпада с кадъра. Оригиналът е запазен.')
        if temporary.stat().st_size > LEAST * source.stat().st_size:  # e.g. 12-bit cameras through NINA: 3 %
            raise ValueError('Кадърът почти не се смалява, затова остава както е.')
        shutil.copystat(source, temporary)
        return temporary
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
