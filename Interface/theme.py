"""Colours and the look of controls, taken from Siril (dark GTK). Nothing blinks or pulses."""
BG = '#1e1e1e'
BAR = '#2d2d2d'
BUTTON = '#3a3a3a'
HOVER = '#454545'
LINE = '#383838'
PANEL = '#252525'
TEXT = '#e4e4e4'
MUTED = '#9a9a9a'
ACCENT = '#3584e4'
FIELD = '#323337'
SELECT = '#28456b'
WORK = (14, 14, 14, 230)  # the work area: darker, 90 % opaque
DIVIDER = '#4a4a4a'      # the line between the work area and the right-hand panel
HIST, VIEW, STRETCH = '#7fb0ef', '#5fd39a', '#f0b35a'  # the small buttons beside an image

STYLE = f"""
* {{ font-family: 'Segoe UI'; font-size: 9pt; color: {TEXT}; }}
QMainWindow, QWidget#root {{ background: transparent; }}
QWidget#topbar {{ background: qlineargradient(x1:0, y1:1, x2:0, y2:0, stop:0 #262626, stop:1 #2b2b2b); border-bottom: 1px solid #070707; }}
QToolButton, QPushButton {{ background: {BUTTON}; border: none; border-radius: 5px; padding: 5px 10px; }}
QToolButton:hover, QPushButton:hover {{ background: {HOVER}; }}
QToolButton:checked, QPushButton:checked, QPushButton#accent {{ background: {ACCENT}; color: white; }}
QToolButton:disabled {{ color: #666; }}
QToolButton::menu-indicator {{ image: none; }}
QToolButton#flat, QToolButton#strip, QToolButton#window {{ background: transparent; padding: 4px 6px; }}
QToolButton#window {{ color: {MUTED}; padding: 4px 9px; }}
QToolButton#window:hover {{ background: #454545; color: {TEXT}; }}
/* The top bar copies Siril's GTK Adwaita (dark) header-bar buttons. */
QWidget#topbar QToolButton {{ color: #eeeeec; padding: 4px 8px; border: 1px solid #1b1b1b; border-bottom-color: #070707; border-radius: 5px;
    background: qlineargradient(x1:0, y1:1, x2:0, y2:0, stop:0 #373737, stop:0.1 #3a3a3a, stop:1 #3a3a3a); }}
QWidget#topbar QToolButton:hover {{ background: qlineargradient(x1:0, y1:1, x2:0, y2:0, stop:0 #3a3a3a, stop:1 #444444); }}
QWidget#topbar QToolButton:pressed, QWidget#topbar QToolButton:checked, QWidget#topbar QToolButton:open {{ background: #232323; color: #eeeeec; }}
QWidget#topbar QToolButton:disabled {{ background: #323232; color: #919190; border-color: #202020; }}
QWidget#topbar QToolButton#suggested {{ color: white; border-color: #0f3b71; border-bottom-color: #0b2e58;
    background: qlineargradient(x1:0, y1:1, x2:0, y2:0, stop:0 #155eb4, stop:0.1 #15539e, stop:1 #15539e); }}
QWidget#topbar QToolButton#suggested:hover {{ background: qlineargradient(x1:0, y1:1, x2:0, y2:0, stop:0 #1961b9, stop:1 #1b6acb); }}
QWidget#topbar QToolButton#suggested:pressed, QWidget#topbar QToolButton#suggested:open {{ background: #124a8c; }}
QWidget#topbar QToolButton#opens, QWidget#topbar QToolButton#suggested {{ padding: 4px 32px 4px 8px; }}
QWidget#topbar QToolButton#opens::menu-indicator, QWidget#topbar QToolButton#suggested::menu-indicator {{ image: @opens; subcontrol-origin: border;
    subcontrol-position: right center; width: 18px; height: 12px; right: 8px; }}
QWidget#topbar QToolButton#suggested::menu-indicator {{ image: @opens-blue; }}
QWidget#topbar QToolButton#opens::menu-indicator:open, QWidget#topbar QToolButton#opens::menu-indicator:pressed {{ image: @closes; }}
QWidget#topbar QToolButton#suggested::menu-indicator:open, QWidget#topbar QToolButton#suggested::menu-indicator:pressed {{ image: @closes-blue; }}
QWidget#topbar QToolButton#plain {{ background: transparent; border: 1px solid transparent; border-radius: 6px; padding: 0; }}
QWidget#topbar QToolButton#plain:hover {{ background: #3b3b3b; }}
QWidget#topbar QToolButton#plain:checked, QWidget#topbar QToolButton#plain:open {{ background: rgba(53,132,228,56); }}
QWidget#topbar QToolButton#window {{ background: transparent; border: none; color: {MUTED}; padding: 4px 9px; }}
QWidget#topbar QToolButton#window:hover {{ background: #454545; color: {TEXT}; }}
QToolButton#flat:hover {{ background: #333; }}
QMenu {{ background: #2f2f2f; border: 1px solid #444; border-radius: 6px; padding: 4px; }}
QMenu::item {{ padding: 5px 22px 5px 10px; border-radius: 4px; }}
QMenu::item:selected {{ background: #3d3d3d; }}
QMenu::item:disabled {{ color: #5f5f5f; }}
QMenu#signs::item {{ padding: 5px 24px 5px 8px; }}
QMenu#signs::icon {{ padding-left: 8px; }}
QMenu::separator {{ height: 1px; background: #444; margin: 4px 6px; }}
QLabel#muted {{ color: {MUTED}; }}
QCheckBox, QRadioButton {{ spacing: 9px; color: #d6d6d6; background: transparent; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 16px; height: 16px; border: none; background: transparent; }}
QCheckBox::indicator {{ image: @tick-off; }}
QCheckBox::indicator:checked {{ image: @tick-on; }}
QCheckBox::indicator:disabled {{ image: @tick-off-dim; }}
QCheckBox::indicator:checked:disabled {{ image: @tick-on-dim; }}
QRadioButton::indicator {{ image: @dot-off; }}
QRadioButton::indicator:checked {{ image: @dot-on; }}
QRadioButton::indicator:disabled {{ image: @dot-off-dim; }}
QRadioButton::indicator:checked:disabled {{ image: @dot-on-dim; }}
QDialog {{ background: #2b2b2b; }}
/* The fields: filled, without a frame; the one that takes the typing has a blue line round it. */
QComboBox {{ background: {FIELD}; border: 1px solid transparent; border-radius: 6px; padding: 3px 2px 3px 7px; color: #e2e2e2; }}
QComboBox:hover {{ background: #3b3d41; }}
QComboBox::drop-down {{ border: none; background: transparent; width: 20px; }}
QComboBox::down-arrow {{ image: @down; width: 12px; height: 12px; }}
QComboBox::down-arrow:disabled {{ image: @down-dim; }}
QSpinBox, QDoubleSpinBox, QLineEdit {{ background: {FIELD}; border: 1px solid transparent; border-radius: 5px; padding: 3px 7px; color: #e2e2e2; }}
QSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus {{ border-color: {ACCENT}; }}
QComboBox:focus {{ border-color: #5a5c60; }}
QComboBox QAbstractItemView {{ background: #2f2f2f; border: 1px solid #444; selection-background-color: {SELECT}; }}
QPushButton::menu-indicator {{ image: none; width: 0; }}
/* Unavailable controls are clearly dimmed, the blue ones too. */
QPushButton:disabled {{ background: #2c2c2c; color: #5f5f5f; }}
QPushButton#accent:disabled, QPushButton:checked:disabled {{ background: #263a52; color: #6d7d90; }}
/* The buttons of Interface/rail.py: a sign, a sign with a word, the blue one, and the strip at the left of a tool. */
QWidget#railstrip {{ background: #212121; border-right: 1px solid #343434; }}
QWidget#railstrip[over="true"] {{ background: rgba(24,24,24,110); border: none; }}
QToolButton#rail[source="true"] {{ background: rgba(53,132,228,120); }}
QFrame#rule {{ background: #3d3d3d; border: none; }}
QToolButton#plain, QPushButton#plain, QToolButton#quiet, QPushButton#quiet, QToolButton#rail {{ background: transparent; border: 1px solid transparent; border-radius: 6px; padding: 0; }}
QToolButton#quiet, QPushButton#quiet {{ padding: 1px 7px 1px 5px; color: #dcdcdc; text-align: left; }}
QToolButton#rail, QToolButton#railmain {{ padding: 2px 0 0 0; font-size: 7.5pt; color: #b9b9b9; }}
QToolButton#plain:hover, QPushButton#plain:hover, QToolButton#quiet:hover, QPushButton#quiet:hover, QToolButton#rail:hover {{ background: #363636; }}
QToolButton#plain:checked, QPushButton#plain:checked, QToolButton#quiet:checked, QPushButton#quiet:checked, QToolButton#rail:checked {{ background: rgba(53,132,228,56); color: #ffffff; }}
QToolButton#plain[danger="true"]:hover, QPushButton#plain[danger="true"]:hover, QToolButton#quiet[danger="true"]:hover, QPushButton#quiet[danger="true"]:hover, QToolButton#rail[danger="true"]:hover {{ background: #4a2c2c; }}
QToolButton#quiet[danger="true"], QPushButton#quiet[danger="true"] {{ color: #e58080; }}
QToolButton#plain:disabled, QPushButton#plain:disabled, QToolButton#quiet:disabled, QPushButton#quiet:disabled, QToolButton#rail:disabled {{ background: transparent; color: #5a5a5a; }}
QToolButton#main, QPushButton#main, QToolButton#railmain {{ background: {ACCENT}; border: 1px solid {ACCENT}; border-radius: 6px; color: white; }}
QToolButton#main, QPushButton#main {{ padding: 1px 13px 1px 9px; }}
QToolButton#main:hover, QPushButton#main:hover, QToolButton#railmain:hover {{ background: #4a93ec; border-color: #4a93ec; }}
QToolButton#main:disabled, QPushButton#main:disabled, QToolButton#railmain:disabled {{ background: #263a52; border-color: #263a52; color: #6d7d90; }}
QToolButton#plain:focus, QPushButton#plain:focus, QToolButton#quiet:focus, QPushButton#quiet:focus, QToolButton#rail:focus {{ border-color: #5a5c60; }}
QToolButton#main:focus, QPushButton#main:focus, QToolButton#railmain:focus {{ border-color: #b7d3f6; }}
/* The columns of Interface/fields.py. */
QWidget#fields {{ background: {PANEL}; }}
QLabel#fieldhead {{ color: #dcdcdc; font-weight: 600; }}
QLabel#fieldname {{ color: #b4b4b4; }}
QLabel#fieldnote {{ color: #8f8f8f; }}
QLabel#fieldvalue {{ color: #e2e2e2; }}
QLabel#fieldwarn {{ color: #e8bc78; }}
QLabel#fieldabout {{ color: #8f8f8f; font-size: 8pt; }}
QFrame#fieldline {{ background: #353535; border: none; }}
QFrame#pluginrow {{ background: #2a2a2a; border-radius: 4px; }}
QLabel#fieldhead:disabled, QLabel#fieldname:disabled, QLabel#fieldnote:disabled {{ color: #5f5f5f; }}
/* Ways of looking at the same thing, side by side: the chosen one is grey, the blue is for the action. */
QPushButton#segment {{ background: transparent; border: none; border-radius: 6px; padding: 4px 10px; color: #a8a8a8; }}
QPushButton#segment:hover {{ background: #303030; }}
QPushButton#segment:checked {{ background: #3a3d42; color: #ffffff; }}
QPushButton#segment:disabled {{ background: transparent; color: #5a5a5a; }}
QLabel:disabled, QLabel#muted:disabled, QCheckBox:disabled, QRadioButton:disabled {{ color: #5f5f5f; }}
QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QLineEdit:disabled {{ color: #5f5f5f; background: #292929; }}
QSlider::groove:horizontal {{ height: 4px; background: #404144; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: #3584e4; border-radius: 2px; }}
QSlider::handle:horizontal {{ width: 14px; height: 14px; margin: -5px 0; background: #f0f0f0; border-radius: 7px; }}
QSlider::sub-page:horizontal:disabled {{ background: #2f4a6b; }}
QSlider::handle:horizontal:disabled {{ background: #555555; }}
QLabel#title {{ font-size: 10pt; font-weight: 600; }}
QWidget#side {{ background: {PANEL}; }}
QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 6px 10px; border: none; border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {ACCENT}; }}
QPlainTextEdit, QTextEdit {{ background: #1b1b1b; border: 1px solid {LINE}; border-radius: 5px; }}
QTreeView::item:selected, QListView::item:selected, QTableView::item:selected {{ background: {SELECT}; color: {TEXT}; }}
QTreeView::item:hover:!selected, QListView::item:hover:!selected {{ background: #2f2f2f; }}
QTreeView, QTableView, QListView {{ background: {PANEL}; border: none; alternate-background-color: #282828; selection-background-color: {SELECT}; outline: none; }}
QHeaderView::section {{ background: {PANEL}; color: {MUTED}; border: none; border-bottom: 1px solid #3a3a3a; border-right: 1px solid #3a3a3a; padding: 4px 6px; }}
QFrame#divider {{ background: #3a3a3a; border: none; }}
QSplitter::handle {{ background: #3a3a3a; }}
QScrollBar:vertical, QScrollBar:horizontal {{ background: transparent; width: 10px; height: 10px; border: none; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QScrollBar::handle {{ background: #444; border-radius: 4px; min-height: 24px; min-width: 24px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QMdiArea {{ background: transparent; }}
QMdiSubWindow {{ background: #232323; border: 1px solid #3a3a3a; }}
QProgressBar {{ background: #3a3a3a; border: none; border-radius: 3px; height: 6px; text-align: center; }}
QProgressBar::chunk {{ background: {VIEW}; border-radius: 3px; }}
QStatusBar {{ background: {BAR}; color: {MUTED}; border-top: 1px solid {LINE}; }}
"""


# Themes ------------------------------------------------------------------------------------
# Every colour of the interface is written for the night sky (above). Another theme recolours
# the style sheets as they are set: greys become the theme's surfaces and text, blues its accent.
# Pictures, charts and maps are painted in code and stay dark in every theme (owner, 2026-12-14),
# so the frames are seen as they are.
import colorsys
import re

_HEX = re.compile(r'#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b')
_RGBA = re.compile(r'rgba\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,')
current = dict(themeId='builtin.night')
ANIMATE = True


def duration(ms):
    """An animation's length, or none when "Плавни анимации" is off."""
    return ms if ANIMATE else 0


def _mix(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def _rgb(hex_colour):
    h = hex_colour.lstrip('#')
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _stops(colour, stops):
    """A grey level along the custom colours: darkest → background … lightest → text."""
    level = sum(colour) / 3
    for (low, a), (high, b) in zip(stops, stops[1:]):
        if level <= high:
            return _mix(a, b, (level - low) / max(1, high - low))
    return stops[-1][1]


def recolour_rgb(rgb, preferences=None):
    """One colour (r, g, b) for the chosen theme."""
    p = preferences or current
    ident = p.get('themeId', 'builtin.night')
    r, g, b = rgb
    h, l, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
    grey = s < .12
    if ident == 'builtin.violet':
        if grey:
            return _mix(rgb, (min(255, r + 18), g, min(255, b + 34)), .6 if l < .6 else .25)
        if .5 < h < .72:  # blues become violet
            r2, g2, b2 = colorsys.hls_to_rgb(.75, l, s)
            return round(r2 * 255), round(g2 * 255), round(b2 * 255)
        return rgb
    if ident == 'builtin.red':  # night vision: only red, as bright as the colour was
        light = .299 * r + .587 * g + .114 * b
        return round(min(255, light * 1.15)), round(light * .16), round(light * .16)
    if ident == 'builtin.day':
        if grey:  # light panels, dark text
            v = max(0, min(255, round(255 - .9 * (r + g + b) / 3)))
            return v, v, v
        l = .86 if l < .32 else min(l, .42)  # dark colour fills become light tints; colours dark enough to read on white
        r2, g2, b2 = colorsys.hls_to_rgb(h, l, min(1, s))
        return round(r2 * 255), round(g2 * 255), round(b2 * 255)
    if ident == 'builtin.custom':
        from Core.appearance import NIGHT
        own = dict(NIGHT, **(p.get('customColors') or {}))
        if grey or (.5 < h < .72 and s < .35):  # greys and blue-greys follow the own surfaces and text
            stops = [(0, _rgb(own['background'])), (0x25, _rgb(own['surface'])), (0x3a, _rgb(own['border'])),
                     (0x9a, _rgb(own['muted'])), (0xe4, _rgb(own['text']))]
            return _stops(rgb, stops)
        if .5 < h < .72:  # blues: the own accent; dark blue fills a dim accent, so text on them stays readable
            return _mix(_rgb(own['accent']), _rgb(own['background']), .6) if l < .35 else _rgb(own['accent'])
        return rgb
    return rgb


def recolour(css, preferences=None):
    """A style sheet with every colour changed for the chosen theme (unchanged for the night sky)."""
    p = preferences or current
    if not css or p.get('themeId', 'builtin.night') == 'builtin.night':
        return css
    def hex_sub(m):
        h = m.group(1)
        if len(h) == 3:
            h = ''.join(c * 2 for c in h)
        return '#%02x%02x%02x' % recolour_rgb(_rgb(h), p)
    def rgba_sub(m):
        return 'rgba(%d, %d, %d,' % recolour_rgb(tuple(int(x) for x in m.groups()), p)
    return _RGBA.sub(rgba_sub, _HEX.sub(hex_sub, css))


# The pictures a style sheet can only take from a file: @name in STYLE. Their colours follow the theme too.
_TICK = '<path d="M4.200 8.400l2.600 2.600 5-5.800" fill="none" stroke="{}" stroke-width="1.700" stroke-linecap="round" stroke-linejoin="round"/>'
_BOX = '<rect x=".9" y=".9" width="14.200" height="14.200" rx="3.800" fill="{}" stroke="{}" stroke-width="1.200"/>'
_RING = '<circle cx="8" cy="8" r="7.100" fill="{}" stroke="{}" stroke-width="1.200"/>'
_DOWN = '<path d="M2.500 4.500 6 8l3.500-3.500" fill="none" stroke="{}" stroke-width="1.400" stroke-linecap="round" stroke-linejoin="round"/>'
PICTURES = {
    'tick-on': (16, '<rect x=".5" y=".5" width="15" height="15" rx="4" fill="#3584e4"/>' + _TICK.format('white')), 'tick-off': (16, _BOX.format('#1f1f1f', '#6f6f6f')),
    'tick-on-dim': (16, '<rect x=".5" y=".5" width="15" height="15" rx="4" fill="#2f4a6b"/>' + _TICK.format('#8a98a8')), 'tick-off-dim': (16, _BOX.format('#2a2a2a', '#444444')),
    'dot-on': (16, '<circle cx="8" cy="8" r="7.500" fill="#3584e4"/><circle cx="8" cy="8" r="3" fill="white"/>'), 'dot-off': (16, _RING.format('#1f1f1f', '#6f6f6f')),
    'dot-on-dim': (16, '<circle cx="8" cy="8" r="7.500" fill="#2f4a6b"/><circle cx="8" cy="8" r="3" fill="#8a98a8"/>'), 'dot-off-dim': (16, _RING.format('#2a2a2a', '#444444')),
    'down': (12, _DOWN.format('#a8a8a8')), 'down-dim': (12, _DOWN.format('#5a5a5a')),
}
_LINE = '<path d="M.5-2v16" stroke="{0}" stroke-opacity=".28"/><path d="{1}" fill="none" stroke="{0}" stroke-width="1.500" stroke-linecap="round" stroke-linejoin="round"/>'
for _name, _colour in (('', '#b4b4b4'), ('-blue', 'white')):  # white stands on the blue in every theme
    PICTURES['opens' + _name] = ((18, 12), _LINE.format(_colour, 'M8.500 4.500 12 8l3.500-3.500'))
    PICTURES['closes' + _name] = ((18, 12), _LINE.format(_colour if _name else '#ffffff', 'M8.500 7.500 12 4l3.500 3.500'))
_folder = None


def _picture(match):
    """A picture in the colours of the theme, written once for each of its looks; the folder goes with the program."""
    global _folder
    import atexit, hashlib, shutil, tempfile
    from pathlib import Path
    if _folder is None:
        _folder = Path(tempfile.mkdtemp(prefix='astro-archive-look-'))
        atexit.register(shutil.rmtree, _folder, True)
    size, body = PICTURES[match.group(1)]
    width, height = size if isinstance(size, tuple) else (size, size)
    body = recolour(body)
    path = _folder / f'{match.group(1)}-{hashlib.md5(body.encode()).hexdigest()[:8]}.svg'  # another name for another look: Qt keeps what it has read
    if not path.exists():
        path.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">{body}</svg>', encoding='utf-8')
    return f'url("{path.as_posix()}")'


def style():
    return re.sub(r'@([a-z-]+)', _picture, recolour(STYLE))


def ink(hex_colour):
    """A drawn colour (icons) for the chosen theme."""
    return '#%02x%02x%02x' % recolour_rgb(_rgb(hex_colour))


def work():
    """The work area's colour: the user's own (Settings → Облик), or the theme's."""
    from PySide6.QtGui import QColor
    own = QColor(str(current.get('backgroundColor') or '#0c111a')) if current.get('backgroundMode') == 'color' else QColor()
    if own.isValid():  # a damaged one must not stop the start
        return own
    return QColor(*(WORK[:3] if current.get('themeId') == 'builtin.day' else recolour_rgb(WORK[:3])), WORK[3])  # the day theme keeps the place for pictures dark
