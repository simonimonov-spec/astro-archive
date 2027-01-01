"""The signs of the archive: every kind of file, object, folder and night has its own, and a word for it.

What a thing is says Backend/Archive/kinds.py; here it gets its look, drawn in lines as the rest of the program. The
objects have the signs of the star charts: an ellipse for a galaxy, a dotted circle for an open cluster, a crossed one
for a globular cluster, a box for a nebula, a diamond for a supernova remnant, a circle with four lines for a planetary
nebula. A night's sign is its Moon."""
from __future__ import annotations
import datetime as dt
import re
from PySide6.QtCore import QByteArray, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from Backend.Archive import kinds
from Interface import icons, theme
from Interface.translate import tr

STAR = 'M12 3 13.900 10.100 21 12 13.900 13.900 12 21 10.100 13.900 3 12 10.100 10.100z'
SHEET = 'M6.200 2h8.300L19.500 7v13.300a1.700 1.700 0 0 1-1.700 1.700H6.200a1.700 1.700 0 0 1-1.700-1.700V3.700A1.700 1.700 0 0 1 6.200 2z'
# {s} a line, {f} a filled part, {c} the colour alone, {b} a thicker line; 24 × 24.
FOLDERS = {
    'telescope': ('Телескоп', '#8fa6c2', f'<path {{s}} d="{icons.ARCHIVE["telescope"]}"/>'),
    'folder': ('Папка', '#9aa4b1', f'<path {{s}} d="{icons.ARCHIVE["folder"]}"/>'),
    'night': ('Нощ', '#d9d2b8', ''),
    'galaxy': ('Галактика', '#e3c567', '<g transform="rotate(-28 12 12)"><ellipse {s} cx="12" cy="12" rx="10" ry="4.4"/><ellipse {f} cx="12" cy="12" rx="2.8" ry="1.7"/></g>'),
    'nebula': ('Мъглявина', '#ef8f97', '<rect {s} x="4" y="4" width="16" height="16" rx="2"/>'
               '<path fill="{c}" fill-opacity=".75" d="M8.200 16a2.700 2.700 0 0 1-.200-5.300 4.200 4.200 0 0 1 7.900-.600A3 3 0 0 1 15.800 16z"/>'),
    'open': ('Разсеян куп', '#86c3ff', '<circle fill="none" stroke="{c}" stroke-linecap="round" stroke-dasharray="0.1 5.335" stroke-width="{b}" cx="12" cy="12" r="8.65"/>'
             '<g {f}><circle cx="10" cy="10" r="1.3"/><circle cx="14" cy="11.5" r="1.3"/><circle cx="11" cy="14.5" r="1.3"/></g>'),
    'globular': ('Сферичен куп', '#86c3ff', '<circle {s} cx="12" cy="12" r="8.5"/><path {s} d="M12 3.500v17M3.500 12h17"/>'),
    'planetary': ('Планетарна мъглявина', '#5fd0c0', '<circle {s} cx="12" cy="12" r="5"/><path {s} d="M12 2.500V7M12 17v4.500M2.500 12H7M17 12h4.500"/>'),
    'snr': ('Останка от свръхнова', '#c39bf0', '<path {s} d="M12 2.800 21.200 12 12 21.200 2.800 12z"/><circle {f} cx="12" cy="12" r="1.6"/>'),
    'star': ('Звезда', '#f4f1e4', f'<path {{f}} d="{STAR}"/>'),
    'planet': ('Планета', '#e0a870', '<circle {s} cx="12" cy="12" r="5"/><ellipse {s} cx="12" cy="12" rx="11" ry="3" transform="rotate(-28 12 12)"/>'),
    'comet': ('Комета', '#8fe3d0', '<circle {f} cx="7" cy="17" r="3"/><path {s} d="M10 14 20 4M6.500 12.500 12 4.500M11.500 17.500 19.500 12"/>'),
    'sun': ('Слънце', '#ffc94d', '<circle {f} cx="12" cy="12" r="4.600"/><path {s} d="M12 2v2.600M12 19.400V22M2 12h2.600M19.400 12H22M4.900 4.900l1.900 1.900M17.200 17.200l1.900 1.900M4.900 19.100l1.900-1.900M17.200 6.800l1.900-1.900"/>'),
    'moon': ('Луна', '#e6dfc6', '<path {f} d="M15.500 3.600A9 9 0 1 0 20.600 15 7.500 7.500 0 0 1 15.500 3.600z"/>'),
    'asteroid': ('Астероид', '#b9a58c', '<path {s} d="M8 4.500 14.500 3.500 20 8l.500 6.500L16 20l-7 .500-5.500-5L4 9z"/><circle {f} cx="10" cy="10" r="1.5"/><circle {f} cx="14.500" cy="14" r="1.2"/>'),
    'unknown': ('Непознат обект', '#9fb2c8', '<circle {s} cx="12" cy="12" r="8.500"/><circle {f} cx="12" cy="12" r="1.7"/>'),
}
FILES = {  # drawn on a sheet, except the stack
    'light': ('Light', '#74c1ff', f'<path {{f}} d="{STAR}"/>'),
    'dark': ('Dark', '#9b8cf0', '<circle {f} cx="12" cy="12" r="8.500"/>'),
    'flat': ('Flat', '#f0c95a', '<circle {s} cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="8" fill="{c}" fill-opacity=".38"/>'),
    'bias': ('Bias', '#a9b0ba', '<path {s} d="M3 7l3 2 3-3 3 3 3-3 3 3 3-2M3 16.500l3 2 3-3 3 3 3-3 3 3 3-2"/>'),
    'stack': ('Стак', '#4fd0c8', f'<path {{s}} d="{icons.ARCHIVE["archive-stacks"]}"/>'),
    'image': ('Снимка', '#e79ac2', '<path {s} d="M3 18 9 9l5 7 3-3.500L21 18M17 6.500h.010"/>'),
    'raw': ('RAW снимка', '#e79ac2', '<path {s} d="M3 8h4.500l2-3h5l2 3H21v11H3z"/><circle {s} cx="12" cy="13" r="3"/>'),
    'video': ('Видео', '#e79ac2', '<path fill="{c}" stroke="{c}" stroke-width="{w}" stroke-linejoin="round" d="M7 5l12 7-12 7z"/>'),
    'edited': ('Обработка', '#e79ac2', '<path {s} d="M4 20c0-3 1.500-5 4-5s3.500 2 2.500 3.500S7 20 4 20zM10.500 14.500 19 4.500"/>'),
    'table': ('Таблица', '#f0a35a', '<g {f}><circle cx="3.500" cy="7" r="2"/><circle cx="8" cy="8.500" r="2"/><circle cx="12" cy="17" r="2"/><circle cx="16" cy="8.500" r="2"/><circle cx="20.500" cy="7" r="2"/></g>'),
    'spectrum': ('Спектър', '#f0a35a', '<path {s} d="M4 4v16M9 4v16M12.500 4v16M20 4v16"/>'),
    'analysis': ('Анализ', '#f0a35a', '<path {s} d="M3 18l5-7 4 4 4-9 5 6"/>'),
    'solve': ('Решение на полето', '#7fcf8f', '<path {s} d="M9 3 6 21M18 3l-3 18M3.500 8.500H21M3 15.500h17.500"/>'),
    'script': ('Скрипт', '#a9b0ba', '<path {s} d="M4 6l6 6-6 6M12 18h8"/>'),
    'log': ('Дневник', '#a9b0ba', '<path {s} d="M4 7h.010M9 7h11M4 12h.010M9 12h11M4 17h.010M9 17h11"/>'),
    'document': ('Документ', '#a9b0ba', '<path {s} d="M5 7h14M5 12h14M5 17h9"/>'),
    'package': ('Архив ZIP', '#a9b0ba', '<path {s} d="M12 2v3M12 8v3M9 14h6v7H9z"/>'),
    'link': ('Препратка', '#a9b0ba', '<path {s} d="M6 18 18 6M9 6h9v9"/>'),
    'other': ('Файл', '#8b929c', ''),
}
KINDS = FOLDERS | FILES
GOOD, OUT, ASK, REST = '#5fd39a', '#888888', '#f0b35a', '#3d3f43'  # approved, excluded, for review, not judged yet
MONTHS = 'яну фев мар апр май юни юли авг сеп окт ное дек'.split()
NIGHT = re.compile(r'(?:Наблюдателна нощ |Нощ )?(\d{4}-\d\d-\d\d)')


# What a thing is ------------------------------------------------------------------------------
def night_of(e):
    """The date on which the night of a folder begins, or ''."""
    known = ((e.get('details') or {}).get('lastObservation') or '')[:10]
    found = NIGHT.fullmatch(e['name'])
    return known or (found[1] if found else '')


def role(archive, e):
    """Which sign an entry of the archive gets; archive: its settings, with the structure."""
    if e['kind'] not in ('folder', 'archive'):
        return kinds.file_kind(e['name'], e['kind'] if e['kind'] in ('link', 'analysis') else (e.get('info') or {}).get('kind') or '', e['relativePath'].split('/')[:-1])
    level = icons.archive_role(archive, e['relativePath'], e['kind'])
    if level in ('kind', 'conditions'):  # of a dark, a flat or a bias
        parts = e['relativePath'].split('/')
        kind = next((k for k in kinds.CALIBRATION if k == parts[1].lower()), 'folder')
        return 'telescope' if kind == 'flat' and len(parts) == 3 else kind
    if level == 'object':
        kind = kinds.object_kind(e['name'])
        return kind if kind != 'unknown' else kinds.object_kind((e.get('info') or {}).get('object'))
    if level == 'day':
        return 'night' if kinds.moon(night_of(e)) else 'folder'
    return level if level in KINDS or level.startswith('archive') else 'folder'


def branch(archive, e):
    """The sign of a folder in a tree: there the folders inside „Dark“ and „Bias“ are plain ones."""
    kind = role(archive, e)
    return 'folder' if kind in kinds.CALIBRATION and e['relativePath'].count('/') > 1 else kind


def word(kind, name=''):
    """What the column „Тип“ says."""
    suffix = name.rpartition('.')[2].upper() if '.' in name else ''
    return f'Файл {suffix}'.strip() if kind == 'other' else KINDS.get(kind, KINDS['folder'])[0]


# What is said ---------------------------------------------------------------------------------
def night_name(iso, year=True):
    """The evening's and the morning's date: 13/14 дек 2026. What is no date stays as it is."""
    try:
        a = dt.date.fromisoformat(str(iso or '')[:10])
        b = a + dt.timedelta(1)
    except (ValueError, OverflowError):
        return str(iso or '')
    first, second = tr(MONTHS[a.month - 1]), tr(MONTHS[b.month - 1])
    return (f'{a.day}/{b.day} {first}' if a.month == b.month else f'{a.day} {first}/{b.day} {second}') + (f' {a.year}' if year else '')


def day_name(iso):
    """5 сеп 2026"""
    try:
        day = dt.date.fromisoformat(str(iso or '')[:10])
    except ValueError:
        return str(iso or '')
    return f'{day.day} {tr(MONTHS[day.month - 1])} {day.year}'


def shown_name(e):
    """The name an entry is shown with: a night's folder is read as a date, one the user named keeps its own name."""
    found = e['kind'] == 'folder' and NIGHT.fullmatch(e['name'])
    return night_name(found[1]) if found and e.get('icon') == 'day' else e['displayName']


def span(seconds):
    """A total exposure: 1 ч 08 мин, 5 мин 40 с, 50 с."""
    s = round(seconds or 0)
    hours, minutes, rest = s // 3600, s % 3600 // 60, s % 60
    parts = [(hours, 'ч'), (minutes, 'мин')] if hours else [(minutes, 'мин'), (rest, 'с')] if minutes else [(rest, 'с')]
    return ' '.join(f"{n:{'02' if at else ''}} {tr(unit)}" for at, (n, unit) in enumerate(parts) if n or not at)


def count(n, one, many):
    return f'{n} {tr(one if n == 1 else many)}'


# Drawing --------------------------------------------------------------------------------------
def draw_moon(p, box, night):
    """The Moon of the night: its lit part, seen from the north."""
    lit, grows = kinds.moon(night)
    day = theme.current.get('themeId') == 'builtin.day'  # on white paper a lit Moon stays light
    light, shade = ('#f3e9c4', '#7d8086') if day else (theme.ink('#e6dfc6'), theme.ink('#4a4b4e'))
    r, c, side = box.width() / 2, box.center(), 1 if grows else -1
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(shade))
    p.drawEllipse(box)
    path = QPainterPath()
    path.moveTo(c.x(), c.y() - r)
    path.arcTo(box, 90, -180 * side)
    bulge = r * abs(1 - 2 * lit)
    path.arcTo(QRectF(c.x() - bulge, c.y() - r, 2 * bulge, 2 * r), -90, (180 if lit < .5 else -180) * side)
    p.setBrush(QColor(light))
    p.drawPath(path)
    p.setPen(QPen(QColor('#7d8086') if day else QColor(0, 0, 0, 60), max(.6, box.width() / 40)))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(box)
    if box.width() > 26:  # its seas are seen only when it is big
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(90, 84, 66, 46))
        for x, y, size in ((.36, .36, .13), (.55, .3, .09), (.62, .47, .08), (.33, .6, .1), (.56, .72, .06)):
            p.drawEllipse(QPointF(box.left() + x * box.width(), box.top() + y * box.height()), size * box.width(), size * box.width() * .85)
    p.restore()


def draw_bar(p, box, approved, excluded, review, all_):
    """How far the selection of a folder is: approved, for review, excluded; the rest waits."""
    clip, x = QPainterPath(), box.left()
    clip.addRoundedRect(box, box.height() / 2, box.height() / 2)
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setClipPath(clip)
    p.fillRect(box, QColor(theme.ink(REST)))
    for n, colour in ((approved, GOOD), (review, ASK), (excluded, OUT)):
        width = box.width() * n / max(1, all_)
        p.fillRect(QRectF(x, box.top(), width, box.height()), QColor(theme.ink(colour)))
        x += width
    p.restore()


def draw_dot(p, centre, decision, size=7):
    """A frame's judgement; an empty ring for one that waits."""
    colour = {'approved': GOOD, 'excluded': OUT, 'review': ASK}.get(decision)
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen if colour else QPen(QColor(theme.ink('#6a6c70')), 1.2))
    p.setBrush(QColor(theme.ink(colour)) if colour else Qt.NoBrush)
    p.drawEllipse(QRectF(centre.x() - size / 2, centre.y() - size / 2, size, size))
    p.restore()


def computer(name):
    """The word for a computer: '' is this one."""
    return name or tr('Локален')


def computers_width(metrics, names):
    return sum(metrics.horizontalAdvance(computer(name)) + 34 for name in names)


def draw_computers(p, r, names):
    """Where something is, one label beside the other; the last is cut when it has no room."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    left = r.left()
    for name in names:
        words = p.fontMetrics()
        wide = min(words.horizontalAdvance(computer(name)) + 28, r.right() - left)
        if wide < 24:
            break
        colour = '#7fb0ef' if name else '#c4c4c4'
        box = QRectF(left + .5, r.center().y() - 8.5, wide, 18)
        p.setPen(QPen(QColor(theme.ink('#3f5b7d' if name else '#4a4a4a')), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(box, 5, 5)
        p.drawPixmap(QPointF(left + 5, r.center().y() - 6), icons.glyph('network' if name else 'computer', colour, 13).pixmap(13, 13))
        p.setPen(QColor(theme.ink(colour)))
        p.drawText(box.adjusted(22, 0, -4, 0), Qt.AlignVCenter | Qt.AlignLeft, words.elidedText(computer(name), Qt.ElideRight, int(wide) - 26))
        left += wide + 6
    p.restore()


def draw_cover(p, box, pixmap, radius=6):
    """A picture that fills the box, cut at its edges."""
    clip, ratio, size = QPainterPath(), box.width() / box.height(), pixmap.size()
    clip.addRoundedRect(box, radius, radius)
    w, h = min(size.width(), size.height() * ratio), min(size.height(), size.width() / ratio)
    p.save()
    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
    p.setClipPath(clip)
    p.drawPixmap(box, pixmap, QRectF((size.width() - w) / 2, (size.height() - h) / 2, w, h))
    p.restore()


def _svg(kind):
    _, colour, body = KINDS[kind]
    c, sheet = theme.ink(colour), kind in FILES and kind != 'stack'
    w = 2.6 if sheet else 1.6
    body = body.format(c=c, w=w, b=w * 1.5, f=f'fill="{c}" stroke="none"', s=f'fill="none" stroke="{c}" stroke-width="{w}" stroke-linecap="round" stroke-linejoin="round"')
    if sheet:  # the sign small on a page; its lines keep their strength
        body = f'<path fill="{c}" fill-opacity=".1" stroke="{c}" stroke-width="1.6" stroke-linejoin="round" d="{SHEET}"/><g transform="translate(6.48 7.68) scale(.46)">{body}</g>'
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{body}</svg>'.encode()


def picture(kind, size, night=''):
    """The sign as a picture, twice as sharp as its size; drawn once for each kind, size and theme."""
    lit = kinds.moon(night) if kind == 'night' else None
    key = ('sign', kind if lit or kind != 'night' else 'folder', size, lit and (round(lit[0] * 50), lit[1]), theme.current.get('themeId'), str(theme.current.get('customColors')))
    if key not in icons._cache:
        pixmap = QPixmap(size * 2, size * 2)
        pixmap.setDevicePixelRatio(2)
        pixmap.fill(Qt.transparent)
        p = QPainter(pixmap)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        if lit:
            draw_moon(p, QRectF(size * .12, size * .12, size * .76, size * .76), night)
        else:
            QSvgRenderer(QByteArray(_svg(key[1]))).render(p, QRectF(0, 0, size, size))
        p.end()
        icons._cache[key] = pixmap
    return icons._cache[key]


def icon(kind, size=20, night=''):
    return icons.archive_icon(kind, size) if kind.startswith('archive') else QIcon(picture(kind, size, night))
