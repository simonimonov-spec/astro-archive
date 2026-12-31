"""What the archive takes a file and an object for (Backend/Archive/kinds.py), the kinds the core reads from the headers, and the Moon.

    python Tools/check_kinds.py

Makes its few files in a temporary folder. The Moon is compared with astropy's own ephemeris, without the network."""
from __future__ import annotations
import datetime as dt
import math
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding='utf-8')
import numpy as np  # noqa: E402
from astropy.io import fits  # noqa: E402
from Backend.Archive import formats, kinds  # noqa: E402
from Backend.Fits.images import metadata  # noqa: E402

failed = []


def check(name, wrong):
    print(('ok    ' if not wrong else 'WRONG ') + name + (f': {wrong}' if wrong else ''))
    if wrong:
        failed.append(name)


accepted = [suffix for group in formats.GROUPS.values() for suffix in group['suffixes']]
check(f'всички {len(accepted)} разширения на архива имат вид', [s for s in accepted if kinds.file_kind('a' + s) == 'other'])

NAMES = [('Dark_10.0s_2.fit', '', (), 'dark'), ('masterflat_LP.fits', '', (), 'flat'), ('offset_001.fit', '', (), 'bias'), ('flatdark-01.fit', '', (), 'dark'), ('0001.fit', '', ('Darks',), 'dark'),
         ('0001.fit', '', ('M 42', 'FLAT'), 'flat'), ('Dark Shark_10s.fit', '', ('Dark Shark',), 'light'), ('Darkness_1.fit', '', (), 'light'), ('Light_M 42.fit', '', ('Flat Top Mountain',), 'light'),
         ('Stacked_9_IC 443.fit', '', (), 'stack'), ('a.b.fit.fz', '', (), 'light'), ('без разширение', '', (), 'other'), ('M 31.CR3', '', (), 'raw'), ('M31.ser', '', (), 'video'),
         ('Light_1.fit', 'frame', ('Darks',), 'dark'), ('x.fit', 'dark', (), 'dark'), ('x.fit', 'stack', ('Darks',), 'stack'), ('Stacked_9.jpg', 'stack', (), 'image'), ('q.json', 'analysis', (), 'analysis'),
         ('кадър.lnk', 'link', (), 'link'), ('', '', (), 'other')]
check('видът на файла по име, папка и хедър', [(n, k, f, kinds.file_kind(n, k, f), want) for n, k, f, want in NAMES if kinds.file_kind(n, k, f) != want])

with tempfile.TemporaryDirectory(prefix='astro-kinds-') as folder:
    wrong = []
    for n, (text, want) in enumerate({'Light': 'frame', 'Light Frame': 'frame', 'DARK': 'dark', 'Dark Frame': 'dark', 'FLAT': 'flat', 'Flat Field': 'flat', 'BIAS': 'bias', 'Bias Frame': 'bias', 'DARKFLAT': 'dark',
                                      'Flat Dark': 'dark', 'Offset': 'bias', 'Master Dark': 'dark', 'masterFlat': 'flat', '': 'frame'}.items()):
        header, path = fits.Header(), Path(folder) / f'{n:02}.fit'
        if text:
            header['IMAGETYP'] = text
        fits.PrimaryHDU(np.zeros((8, 8), 'u2'), header).writeto(path)
        got = metadata(path)['kind']
        if got != want:
            wrong.append((text, got, want))
    check('IMAGETYP, както го пишат различните програми', wrong)

OBJECTS = {
    'galaxy': 'M 31|M31|м 31|Messier 101|NGC 891|NGC 4565|NGC 5907|C 23|Caldwell 23|PGC 1234|UGC 12158|Abell 2151|Andromeda|Галактика Андромеда|Sombrero|Panel 2 M 33',
    'nebula': 'M 42|M_42|NGC 7000|NGC 281W|NGC 6514 145|IC 1805|IC 2118|C 9|C 49|C 99|Sh2-101|LBN 552|LDN 1235|vdB 152|B 33|Barnard 33|Orion Nebula|Мъглявина Орион|Saturn Nebula',
    'open': 'M 45|M45|M 24|NGC 869|C 14|C 41|Mel 15|Collinder 399|Плеяди|Pleiades', 'globular': 'M 13|NGC 5139|C 80|Palomar 5', 'planetary': 'M 27|M57|NGC 7293|C 6|PK 164+31.1|Abell 39',
    'snr': 'M 1|IC 443|NGC 6960|NGC 6992|C 33|C 34|Simeis 147|SNR G180', 'star': 'Sigma Orionis|HD 189733|V 404 Cyg|M 40|alpha lyrae',
    'comet': 'C/2023 A3|12P/Pons-Brooks|C/2025 N1 (ATLAS)|Comet Lemmon|C2023 A3|C_2023 A3', 'asteroid': 'ps1_12|(433) Eros|2024 YR4', 'sun': 'Solar|Sun|Слънце', 'moon': 'Moon|Lunar|Луна|Пълна луна',
    'planet': 'Jupiter|Юпитер|Saturn 2|Mars', 'unknown': 'Marsupial|M 1-67|M 999|NGC 0|NGC 99999|IC 9999999999|Проба|Неизвестен обект||Darks'}
check('видът на обекта', [(name, kinds.object_kind(name), want) for want, names in OBJECTS.items() for name in names.split('|') if kinds.object_kind(name) != want])
check('всички обекти от Messier и Caldwell имат вид', [f'{letter} {n}' for letter, last in (('M', 110), ('C', 109)) for n in range(1, last + 1) if kinds.object_kind(f'{letter} {n}') == 'unknown'])
check('празно и чуждо име не спират архива', [value for value in (None, '', '/', '\n', 'я' * 5000, 7) if kinds.object_kind(value) != 'unknown'])

# The Moon at 0h UT of the next date, the middle of the night in Europe.
from astropy.coordinates import get_body  # noqa: E402
from astropy.time import Time  # noqa: E402
from astropy.utils import iers  # noqa: E402
iers.conf.auto_download = False
iers.conf.auto_max_age = None
nights = [dt.date(2026, 1, 1) + dt.timedelta(days=5 * n) for n in range(80)]
times = Time([f'{night + dt.timedelta(days=1)}T00:00:00' for night in nights])
sun, body = get_body('sun', times), get_body('moon', times)
apart = body.separation(sun).rad
angle = np.arctan2(sun.distance.km * np.sin(apart), body.distance.km - sun.distance.km * np.cos(apart))
lit = (1 + np.cos(angle)) / 2
off = [abs(kinds.moon(night)[0] - float(part)) for night, part in zip(nights, lit)]
check(f'Луната: до {max(off) * 100:.2f} % от astropy', [f'{off_:.4f}' for off_ in off if off_ > .01])
grows = [bool(math.sin(m - s) > 0) for m, s in zip(body.geocentrictrueecliptic.lon.rad, sun.geocentrictrueecliptic.lon.rad)]
check('Луната расте или намалява', [str(night) for night, up, part in zip(nights, grows, lit) if .01 < part < .99 and kinds.moon(night)[1] != up])
check('нощ без дата няма Луна', [value for value in ('', None, 'няма', '2026-13-40') if kinds.moon(value) is not None])
print('\n' + ('всичко е наред' if not failed else f'не минаха: {len(failed)}'))
sys.exit(bool(failed))
