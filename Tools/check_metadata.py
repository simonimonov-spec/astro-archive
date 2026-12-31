"""Storage.dll's metadata (Rust/Storage/src/meta.rs) against the Python code it replaced.

    python Tools/check_metadata.py [folder with images ...]

Makes a few hundred files in a temporary folder (FITS headers of many kinds, dates, companion
files, JPG/PNG/TIFF with and without EXIF, broken files), adds the images of the given folders
(default: Archives/) and compares both results value by value. Nothing outside the temporary
folder is changed."""
from __future__ import annotations
import base64
import datetime as dt
import json
import math
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from Backend.Foundation.branding import companion as companion_path  # noqa: E402
from Backend.Fits.images import FITS, IMAGES, METADATA_VERSION, finite, missing_fields  # noqa: E402
from Core.storage_native import metadata_many  # noqa: E402


def without_nonfinite(value):
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {k: without_nonfinite(v) for k, v in value.items()}
    if isinstance(value, list):
        return [without_nonfinite(v) for v in value]
    return value


def python_metadata(argument):
    """images.metadata as it was before Storage.dll (Beta 2), kept here as the reference."""
    path = Path(argument); stat = path.stat(); h = {}; width = height = 0
    if path.suffix.lower() in FITS:
        from Core.archive_native import fits_header
        primary, image = fits_header(path)
        combined = dict(primary); combined.update(image)
        h = {k: v for k, v in combined.items() if isinstance(v, (str, int, float, bool))}
        width = int(h.get('NAXIS1', 0)); height = int(h.get('NAXIS2', 0))
        if isinstance(h.get('PSUTF8'), str) and len(h['PSUTF8']) < 32000:
            try:
                unicode_values = json.loads(base64.urlsafe_b64decode(h['PSUTF8']))
                if isinstance(unicode_values, dict):
                    h.update({k: v for k, v in unicode_values.items() if k in ('OBJECT', 'TELESCOP', 'FILTER', 'DETECTOR', 'PSTSCOPS') and isinstance(v, str)})
            except (ValueError, TypeError):
                pass
    else:
        from PIL import Image
        with Image.open(path) as image:
            width, height = image.size; exif = image.getexif(); stamp = exif.get(36867) or exif.get(306)
            if isinstance(stamp, str) and len(stamp) >= 19:
                try:
                    h['DATE'] = dt.datetime.strptime(stamp[:19], '%Y:%m:%d %H:%M:%S').isoformat()
                except ValueError:
                    pass
    exposure = next((v for k in ('EXPTIME', 'EXPOSURE') if (v := finite(h.get(k))) is not None and v >= 0), None)
    frame_count = next((int(v) for k in ('NCOMBINE', 'STACKCNT', 'STACKNUM', 'NFRAMES', 'NIMAGES') if (v := finite(h.get(k))) is not None and v >= 1 and v.is_integer()), None)
    frames = frame_count or 1
    total = next((v for k in ('TOTEXP', 'TOTALEXP', 'EXPTOT', 'TEXPTIME') if (v := finite(h.get(k))) is not None and v >= 0), None)
    assumed = total is None and frames > 1
    if total is None and exposure is not None:
        total = exposure * frames
    observed = str(h.get('DATE-OBS', h.get('DATE-BEG', '')))
    night = observed[:10]
    if observed:
        try:
            stamp = dt.datetime.fromisoformat(observed.replace('Z', '+00:00'))
            try:
                night = dt.date.fromisoformat(observed).isoformat()
            except ValueError:
                night = (stamp - dt.timedelta(hours=12)).date().isoformat()
        except ValueError:
            pass
    kind = 'stack' if frames > 1 or 'stack' in path.stem.lower() else 'frame' if path.suffix.lower() in FITS else 'photo'
    calibration = str(h.get('IMAGETYP', h.get('FRAME', ''))).lower()
    for word, name in (('offset', 'bias'), ('bias', 'bias'), ('flat', 'flat'), ('dark', 'dark')):  # the last one wins: a dark for the flats is a dark
        if word in calibration:
            kind = name
    frames_known = kind != 'stack' or frame_count is not None
    if not frames_known and not any(finite(h.get(k)) is not None and finite(h[k]) >= 0 for k in ('TOTEXP', 'TOTALEXP', 'EXPTOT', 'TEXPTIME')):
        total = None
    telescope = str(h.get('TELESCOP', h.get('INSTRUME', 'Неизвестен телескоп')))
    from Backend.Foundation.runtime import read_json
    side = companion_path(path)
    try:
        side_mtime = side.stat().st_mtime_ns
    except FileNotFoundError:
        side_mtime = 0; extra = {}
    else:
        # Decided after the review of 91ff712: NaN and Infinity (json.load accepts them) are
        # kept as None, since the catalogue's JSON cannot hold them.
        extra = without_nonfinite(read_json(side, {}))
    result = dict(object=str(h.get('OBJECT', 'Неизвестен обект')), telescope=telescope, night=str(h.get('PSNIGHT', night)),
                  observed=observed, filter=str(h.get('FILTER', '')), exposure=exposure, totalExposure=total, frames=frames,
                  kind=kind, width=width, height=height, headers=h, exposureAssumed=assumed,
                  size=stat.st_size, mtime=stat.st_mtime_ns, metadataVersion=METADATA_VERSION, framesKnown=frames_known, frameCountRecorded=frame_count is not None,
                  sensor=str(h.get('DETECTOR', h.get('CAMERA', h.get('INSTRUME', '')))), resolution=f'{width} × {height}',
                  created=str(h.get('DATE', dt.datetime.fromtimestamp(getattr(stat, 'st_birthtime', stat.st_mtime), dt.timezone.utc).isoformat())),
                  sourceStackCount=int(v) if (v := finite(h.get('PSSTKCNT'))) is not None and v >= 0 else None, telescopes=str(h.get('PSTSCOPS', telescope)).split(';'))
    result['companionMtime'] = side_mtime
    for key in ('object', 'telescope', 'night', 'observed', 'created', 'filter', 'sensor', 'exposure', 'totalExposure', 'frames', 'sourceStackCount', 'telescopes', 'sourceFiles', 'sourceNights', 'kind', 'provenanceOverride', 'sourceStacks', 'combination', 'processing', 'tag', 'manual', 'manualSort'):
        if key in extra:
            result[key] = extra[key]
    if 'tag' in result:
        from Backend.Archive.tags import normalize
        try:
            result['tag'] = normalize(result['tag'], stack=result.get('kind') == 'stack')
        except (ValueError, TypeError, AttributeError):
            result['tag'] = None
        if result['tag'] is None:
            result.pop('tag')
    if 'frames' in extra:
        result['framesKnown'] = True; result['frameCountRecorded'] = True
    result['missingFields'] = missing_fields(result); return result


# Made-up files --------------------------------------------------------------------------------

def card(key, value=None, raw=None):
    if raw is not None:
        return f'{raw:<80}'[:80]
    if value is True or value is False:
        text = f'{"T" if value else "F":>20}'
    elif isinstance(value, str):
        text = "'" + value.replace("'", "''") + "'"
        text = f'{text:<20}' if len(text) < 20 else text
    elif value is None:
        text = ''
    else:
        text = f'{value!s:>20}'
    return f'{key:<8}= {text}'[:80].ljust(80)


def fits_bytes(cards, extension=None, data=True, width=4, height=3):
    def block(lines):
        raw = ''.join(lines) + 'END'.ljust(80)
        raw += ' ' * (-len(raw) % 2880)
        return raw.encode('latin-1')
    if extension is None:
        head = [card('SIMPLE', True), card('BITPIX', 8), card('NAXIS', 2), card('NAXIS1', width), card('NAXIS2', height)] + cards
        out = block(head)
        if data:
            out += b'\0' * 2880
        return out
    primary = [card('SIMPLE', True), card('BITPIX', 8), card('NAXIS', 0)] + cards
    image = [card('XTENSION', 'IMAGE'), card('BITPIX', 8), card('NAXIS', 2), card('NAXIS1', width), card('NAXIS2', height),
             card('PCOUNT', 0), card('GCOUNT', 1)] + extension
    return block(primary) + block(image) + b'\0' * 2880


DATES = ['2026-10-01T22:15:03', '2026-10-02T03:00:00.123Z', '2026-10-01', '2026-10-01T11:59:59.999999', '2026-10-01T12:00:00',
         '2026-03-01T01:00:00+02:00', '2026-03-01T01:00:00-05:30', '2026-10-01T22:15:03.1234567', '2026-10-01 22:15:03',
         '20261001T221503', '20261001', '2026-W40-4', '2026W404T13:00', '2026-10-01T24:00:00', '2026-12-31T24:00',
         '2026-02-29T22:00:00', '2024-02-29T22:00:00', '2026-13-01T22:00:00', '2026-10-01T22:15:0', '2026-10-01T22',
         '2026-10-01T2215', '2026-10-01T22:15:03,5', '2026-10-01T22:15:03+0130', '2026-10-01T22:15:03+01:30:15',
         '2026-10-01T22:15:03+24:00', '2026-10-01T22:15:03Z+01', '2026-10-01X22:15:03', '2026-10-1', 'garbage',
         '2026-10-01T22:15:03 ', ' 2026-10-01', '2026-10-01T22:15:03.', '0001-01-01T13:00:00', '2026-10-01T03:00:00+00:00',
         '2026-10-01T22:15:03-00:00', '2026-1001', '2026-W53-1', '2020-W53-7', '2026-W00-1']

EXIF_DATES = ['2026:10:01 22:15:03', '2026:1:5 2:15:03   ', '2026:10:01  22:15:03', '2026:02:30 22:15:03', '2026:10:01 22:15:60',
              '2026:10: 1 22:15:03', '2026-10-01 22:15:03', '2026:10:01 22:15:03 extra', '0000:00:00 00:00:00', '2026:10:01\t22:15:3x',
              '    :  :     :  :  ', '2026:12:31 23:59:59']


def make_files(folder):
    made = []
    def fits(name, cards, **kw):
        path = folder / name
        path.write_bytes(fits_bytes(cards, **kw))
        made.append(path)
        return path
    for i, date in enumerate(DATES):
        fits(f'date{i:02}.fit', [card('DATE-OBS', date), card('OBJECT', 'M31'), card('TELESCOP', 'Seestar S50'), card('EXPTIME', 10.0)])
    fits('datebeg.fits', [card('DATE-BEG', '2026-10-01T23:00:00'), card('EXPTIME', 30)])
    fits('dateobs-num.fit', [card('DATE-OBS', 20261001)])
    numbers = [('EXPTIME', 30), ('EXPTIME', 30.5), ('EXPTIME', "'30'"), ('EXPTIME', -1), ('EXPOSURE', 15.0), ('EXPTIME', "' 1_000 '"),
               ('EXPTIME', "'inf'"), ('EXPTIME', "'abc'"), ('EXPTIME', 'T'), ('EXPTIME', '1.5D2'), ('EXPTIME', '1E400')]
    for i, (key, value) in enumerate(numbers):
        raw = f'{key:<8}= {value:>20}' if isinstance(value, str) else None
        fits(f'num{i:02}.fit', [card(key, value, raw=raw)])
    stacks = [[card('NCOMBINE', 5), card('EXPTIME', 10.0)], [card('STACKCNT', 2.5), card('EXPTIME', 10.0)],
              [card('NCOMBINE', 1), card('TOTEXP', 300.0)], [card('NFRAMES', "'7'", raw="NFRAMES = '7'"), card('EXPTIME', 10.0)],
              [card('NCOMBINE', 0), card('TOTALEXP', -5.0)], [card('NIMAGES', 3), card('TEXPTIME', 99.5)],
              [card('PSSTKCNT', 3.7), card('PSTSCOPS', 'Seestar S50;Dwarf 3')], [card('PSSTKCNT', -1)]]
    for i, cards in enumerate(stacks):
        fits(f'stack{i:02}.fit', cards)
    fits('M31_Stack_final.fit', [card('EXPTIME', 10.0)])
    fits('M31_STACKED_total.fit', [card('EXPTIME', 10.0), card('TOTEXP', 120.0)])
    for i, kind in enumerate(['Dark Frame', 'Flat Field', 'BIAS', 'Light Frame', 'dark flat', 'Master Bias Dark']):
        fits(f'cal{i:02}.fit', [card('IMAGETYP', kind)])
    fits('frametype.fit', [card('FRAME', 'Flat')])
    fits('frametype-num.fit', [card('IMAGETYP', 5)])
    fits('instrume.fit', [card('INSTRUME', 'ZWO ASI2600MM')])
    fits('camera.fit', [card('CAMERA', 'Canon'), card('DETECTOR', 'IMX571')])
    fits('numbers-as-text.fit', [card('OBJECT', 42), card('FILTER', 1.5), card('TELESCOP', True), card('PSNIGHT', 20261001), card('DATE', 1.0e-5)])
    fits('filter-big.fit', [card('FILTER', 12345678901234567890), card('OBJECT', 1.0e16)])
    packed = base64.urlsafe_b64encode(json.dumps(dict(OBJECT='Андромеда', TELESCOP='Сиистар', FILTER=5, DETECTOR='Камера', OTHER='x')).encode()).decode()
    fits('psutf8.fit', [card('PSUTF8', packed), card('OBJECT', 'Andromeda')])
    fits('psutf8-nopad.fit', [card('PSUTF8', packed.rstrip('='))])
    fits('psutf8-bad.fit', [card('PSUTF8', '!!!not base64!!!')])
    fits('psutf8-list.fit', [card('PSUTF8', base64.urlsafe_b64encode(b'[1,2]').decode())])
    fits('long.fit', [card('OBJECT', None, raw="OBJECT  = 'Very long object name that goes on &'"), card('X', None, raw="CONTINUE  'and on'")])
    fits('hierarch.fit', [card('', None, raw="HIERARCH ESO OBS NAME = 'test'"), card('OBJECT', 'M42')])
    fits('extension.fits', [card('TELESCOP', 'Primary scope'), card('OBJECT', 'primary object')], extension=[card('OBJECT', 'M42'), card('EXPTIME', 60.0)])
    fits('empty-value.fit', [card('OBJECT', None, raw='OBJECT  =')])
    fits('lower.FTS', [card('OBJECT', 'M1')])
    # Broken FITS: not FITS, cut short, no image.
    for name, raw in [('notfits.fit', b'hello world' * 300), ('cut.fit', fits_bytes([card('OBJECT', 'x')])[:3000]), ('nodata.fit', fits_bytes([], data=False))]:
        (folder / name).write_bytes(raw); made.append(folder / name)
    (folder / 'zero.fit').write_bytes(fits_bytes([], width=0)); made.append(folder / 'zero.fit')
    # Companion files.
    companions = [dict(object='NGC 7000', night='2026-09-01', frames=12, totalExposure=3600),
                  dict(tag=dict(kind='photometry', type='variable')), dict(tag=dict(kind='photometry', type='other', label='  Моята звезда със много дълго име, по-дълго от четиридесет  ')),
                  dict(tag=dict(kind='photometry', type='bad')), dict(tag=dict(kind='astro')), dict(tag='astro'), dict(tag=None),
                  dict(tag=dict(kind='photometry', type='other', label=123)), dict(kind='stack', tag=dict(kind='photometry', type='variable')),
                  dict(object='', telescope='Неизвестен телескоп', totalExposure='12.5', width=0), dict(manual={'object': 'x'}, manualSort=3, unknown=1),
                  dict(provenanceOverride=dict(frames=3), sourceFiles=['a', 'b'], combination='mean'), [1, 2], 'text']
    for i, extra in enumerate(companions):
        path = fits(f'side{i:02}.fit', [card('OBJECT', 'M31'), card('EXPTIME', 10.0)])
        companion_path(path).write_text(json.dumps(extra, ensure_ascii=False), encoding='utf-8')
    path = fits('side-bom.fit', [card('OBJECT', 'M31')])
    companion_path(path).write_bytes(b'\xef\xbb\xbf' + json.dumps(dict(object='BOM')).encode())
    path = fits('side-legacy.fit', [card('OBJECT', 'M31')])
    path.with_name(path.name + '.photosorter.json').write_text(json.dumps(dict(object='Legacy')), encoding='utf-8')
    path = fits('side-broken.fit', [card('OBJECT', 'M31')])
    companion_path(path).write_text('{not json', encoding='utf-8')
    # Pictures.
    from PIL import Image, TiffImagePlugin
    def picture(name, size=(40, 30), mode='RGB', exif=None, fmt=None, **kw):
        path = folder / name
        image = Image.new(mode, size, (10, 20, 30) if mode == 'RGB' else 128)
        if exif is not None:
            kw['exif'] = exif
        image.save(path, fmt, **kw)
        made.append(path)
        return path
    for i, stamp in enumerate(EXIF_DATES):
        exif = Image.Exif(); exif[306] = stamp
        picture(f'exif{i:02}.jpg', exif=exif.tobytes())
        info = TiffImagePlugin.ImageFileDirectory_v2(); info[306] = stamp
        picture(f'exif{i:02}.tif', tiffinfo=info)
    exif = Image.Exif(); exif[36867] = '2025:01:02 03:04:05'; exif[306] = '2026:10:01 22:15:03'
    picture('both.jpg', exif=exif.tobytes())
    exif = Image.Exif(); exif[306] = '2026:10:01 22:15:03'
    picture('exif.png', exif=exif.tobytes())
    picture('exif.webp-named.png', exif=exif.tobytes(), fmt='PNG')
    picture('plain.jpg'); picture('plain.png', size=(7, 9)); picture('gray.png', mode='L'); picture('plain.tiff', size=(3, 5))
    picture('big.jpg', size=(2000, 1500)); picture('progressive.jpg', progressive=True)
    picture('png-as.jpg', fmt='PNG')
    for name, raw in [('broken.jpg', b'\xff\xd8\xff\xe0' + b'\0' * 20), ('text.png', b'just text'), ('empty.tif', b'')]:
        (folder / name).write_bytes(raw); made.append(folder / name)
    # The differences found by the review of 91ff712.
    fits('huge.fit', [card('NCOMBINE', "'1e20'", raw="NCOMBINE= '1e20'")])
    fits('huge-num.fit', [card('NCOMBINE', '1E20', raw='NCOMBINE=                 1E20'), card('PSSTKCNT', '3E19', raw='PSSTKCNT=                 3E19')])
    for name, literal in [('nan.fit', 'NaN'), ('inf.fit', 'Infinity'), ('ninf.fit', '-Infinity')]:
        side = fits(name, [card('OBJECT', 'M31')])
        Path(str(side) + '.astroarchive.json').write_text('{"exposure":' + literal + ',"object":"NaN Infinity","sourceNights":[NaN,"2026-10-01"]}', encoding='utf-8')
    fits('ps-bom.fit', [card('PSUTF8', '77u/eyJPQkpFQ1QiOiJNMzEifQ==')])
    for name, raw in [('short.png', base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwC')),
                      ('foreign.tif', bytes.fromhex('49492A0008000000030000010400010000000100000001010400010000000100000032010200150000003200000000000000FF') + b'2026:10:01 22:15:03\0')]:
        (folder / name).write_bytes(raw); made.append(folder / name)
    return made


def same(a, b):
    # Exact: a float is never equal to an int, and the keys are in the same order.
    if isinstance(a, float) and isinstance(b, float):
        return a == b or (math.isnan(a) and math.isnan(b))
    if isinstance(a, dict) and isinstance(b, dict):
        return list(a) == list(b) and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return type(a) is type(b) and a == b


def main():
    folders = [Path(p) for p in sys.argv[1:]] or [ROOT / 'Archives']
    base = Path(tempfile.mkdtemp(prefix='astro-metadata-check-'))
    try:
        files = make_files(base)
        made = len(files)
        for folder in folders:
            files += sorted(p for p in folder.rglob('*') if p.is_file() and p.suffix.lower() in IMAGES)
        native = metadata_many(files, workers=8)
        failures = []
        for path, rust in zip(files, native):
            try:
                expected = json.loads(json.dumps(python_metadata(path)))
            except Exception as error:
                expected = None
                reason = f'{type(error).__name__}: {error}'
            if expected is None:
                if 'error' not in rust:
                    failures.append((path, f'Python отказа ({reason}), Rust даде резултат'))
            elif 'error' in rust:
                failures.append((path, f'Rust отказа: {rust["error"]}'))
            elif not same(expected, rust['meta']):
                keys = sorted(k for k in expected.keys() | rust['meta'].keys() if not same(expected.get(k), rust['meta'].get(k)))
                failures.append((path, '; '.join(f'{k}: Python {expected.get(k)!r} / Rust {rust["meta"].get(k)!r}' for k in keys)))
        errors = sum(1 for r in native if 'error' in r)
        print(f'Сравнени файлове: {len(files)} ({made} направени тук, {len(files) - made} от {", ".join(map(str, folders))}); отказани и от двете: {errors - sum(1 for _, m in failures if m.startswith("Rust"))}')
        for path, message in failures[:40]:
            print(f'FAIL {path.name}: {message}')
        print('\n' + ('Всички резултати съвпадат.' if not failures else f'Различни: {len(failures)}'))
        return 1 if failures else 0
    finally:
        shutil.rmtree(base, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
