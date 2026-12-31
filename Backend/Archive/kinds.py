"""What a file or an object of the archive is, told from what is already known about it: nothing is read from the disk.

file_kind()    light, dark, flat, bias, stack, raw, video, image, edited, table, spectrum, analysis, solve, script, log, document, package, link, other
object_kind()  galaxy, nebula, open, globular, planetary, snr, star, planet, comet, sun, moon, asteroid, unknown
moon()         the Moon of a night

The kinds of the numbered objects are those of d3-celestial (Backend/Tools/data/kinds.json; the licence is beside it)."""
import datetime as dt
import functools
import json
import math
from pathlib import Path, PurePosixPath
import re

FILES = {
    'light': '.fit .fits .fts .fz .xisf',
    'raw': '.cr2 .cr3 .nef .arw .dng .raf .orf .rw2',
    'video': '.ser .avi .mov .mp4 .mkv .m4v .mts .insv .lrv',
    'image': '.jpg .jpeg .png .webp .gif .tif .tiff .bmp .heic .insp',
    'edited': '.psd .xcf .afphoto',
    'spectrum': '.spc .dat .spec',
    'table': '.csv .tsv .aavso .xlsx .ods',
    'script': '.seq .ssf .xpsm .json .xml',
    'solve': '.wcs .apm .ini',
    'log': '.log',
    'document': '.txt .pdf .docx .odt .md .html .svg .pptx .epub',
    'package': '.zip .7z .rar .gz',
    'link': '.lnk .url',
}
BY_SUFFIX = {suffix: kind for kind, suffixes in FILES.items() for suffix in suffixes.split()}
CALIBRATION = ('dark', 'flat', 'bias')
# At the start of a name, or a whole folder name: "Darks" and "dark_300s" are darks, "Dark Shark" is an object.
WORDS = [(kind, re.compile(r'(master[ _-]?)?' + word, re.I), re.compile(r'(master[ _-]?)?' + word + r'(?![a-z ])', re.I)) for kind, word in
         (('dark', r'(flat[ _-]?darks?|dark[ _-]?flats?|darks?)'), ('flat', r'flats?'), ('bias', r'(bias|biases|offsets?)'))]


def file_kind(name, kind='', folders=()):
    """kind: what the index found in the header ('frame', 'dark', 'stack', …); folders: the names above the file."""
    if kind in CALIBRATION or kind in ('analysis', 'link'):
        return kind
    found = BY_SUFFIX.get(PurePosixPath(name).suffix.lower(), 'other')
    if found != 'light':
        return found
    for role, whole, start in WORDS if kind != 'stack' else ():
        if start.match(name) or any(whole.fullmatch(folder) for folder in folders[-2:]):
            return role
    return 'stack' if kind == 'stack' or 'stack' in name.lower() else 'light'


LETTERS = {'g': 'galaxy', 'n': 'nebula', 'o': 'open', 'b': 'globular', 'p': 'planetary', 's': 'snr', '*': 'star'}
CATALOGUES = {'messier': 'M', 'm': 'M', 'м': 'M', 'caldwell': 'C', 'c': 'C', 'с': 'C', 'ngc': 'NGC', 'ic': 'IC'}
NUMBER = r'[\s_]*-?(\d+)(?!\d|/|-\d)'  # not C/2023 A3, not M 1-67
FIRST = re.compile(r'(messier|m|м|caldwell|c|с|ngc|ic)' + NUMBER)
INSIDE = re.compile(r'(?<![^\W_])(messier|m|м|caldwell|ngc|ic)' + NUMBER)
GREEK = set('alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi omicron pi rho sigma tau upsilon phi chi psi omega'.split())
SOLAR = {word: kind for kind, words in {
    'sun': 'sun solar слънце слънцето', 'moon': 'moon lunar луна луната',
    'planet': 'mercury venus mars jupiter saturn uranus neptune pluto planetary меркурий венера марс юпитер сатурн уран нептун плутон'}.items() for word in words.split()}
RULES = [(kind, re.compile(rule)) for kind, rule in (  # names that say themselves what they are
    ('comet', r'[cpdx][/_]\s?\d{4}\s?[a-z]\d*|[cpdx]\s?\d{4}\s?[a-z]\d+|\d+p\b|(comet|комета)\b'),
    ('asteroid', r'ps1_\d|xy\d\d_p|asteroid\b|астероид|\(\d+\)|\d{4} [a-z]{2}\d*$'),
    ('snr', r'snr\b|simeis ?147'),
    ('nebula', r'(sh ?2|sharpless|lbn|ldn|rcw|vdb|ced|gum|b|barnard)[ -]?\d'),
    ('planetary', r'(pk|pn|abell pn)[ -]?\w*\d|(abell|a) ?([1-7]?\d|8[0-6])$'),
    ('open', r'(cr|collinder|mel|melotte|stock|tr|trumpler|king|berkeley)[ -]?\d'),
    ('globular', r'(pal|palomar|terzan) ?\d'),
    ('galaxy', r'(ugc|pgc|arp|mcg|hickson|hcg|abell)[ +-]?\d'),
    ('star', r'(hd|hip|sao|hr|tyc|gaia|gj|wasp|hat-p|toi|kepler|v)[ -]?\d'))]
SAID = (('nebula', ('nebula', 'мъглявина')), ('galaxy', ('galaxy', 'галактика', 'андромеда')), ('open', ('pleiades', 'плеяди', 'hyades', 'хиади')))


@functools.lru_cache(1)
def catalogue():
    try:
        return json.loads(Path(__file__).parents[1].joinpath('Tools', 'data', 'kinds.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):  # without the list only the names speak; the archive must open all the same
        return {}


def designation(text):
    """'NGC 281W', 'Panel 2 NGC 6514', 'M42' → ('NGC', 281), ('NGC', 6514), ('M', 42)"""
    found = FIRST.match(text) or INSIDE.search(text)
    return (CATALOGUES[found[1]], int(found[2])) if found else None


@functools.lru_cache(4096)
def object_kind(name):
    text = ' '.join(str(name or '').lower().split())
    for kind, rule in RULES[:2]:  # a comet's name begins like a Caldwell number
        if rule.match(text):
            return kind
    known, place = catalogue(), designation(text)
    letters = known.get(place[0], '') if place else ''
    letter = letters[place[1]] if place and place[1] < len(letters) else known.get('names', {}).get(text)
    if letter in LETTERS:
        return LETTERS[letter]
    for kind, rule in RULES[2:]:
        if rule.match(text):
            return kind
    words = re.findall(r'[^\W_]+', text)
    return (next((kind for kind, said in SAID if any(word in words for word in said)), None)  # "Saturn Nebula" is no planet
            or next((SOLAR[word] for word in words if word in SOLAR), None)
            or ('star' if words and words[0] in GREEK else 'unknown'))


def moon(night):
    """(the lit part 0 … 1, whether it grows) at the middle of the night that begins on the date `night`, or None.

    Meeus, Astronomical Algorithms, 2nd ed., chapter 48; the phase needs no more than its largest terms."""
    try:
        day = dt.date.fromisoformat(str(night)[:10]).toordinal()
    except ValueError:
        return None
    t = (day + 1721424.5 + 1 - 2451545) / 36525  # centuries from J2000 at 0h UT of the next date
    d, m, n = (math.radians(x % 360) for x in (297.8501921 + 445267.1114034 * t, 357.5291092 + 35999.0502909 * t, 134.9633964 + 477198.8675055 * t))
    angle = math.pi - d - math.radians(6.289 * math.sin(n) - 2.1 * math.sin(m) + 1.274 * math.sin(2 * d - n) + .658 * math.sin(2 * d) + .214 * math.sin(2 * n) + .11 * math.sin(d))
    return (1 + math.cos(angle)) / 2, d < math.pi
