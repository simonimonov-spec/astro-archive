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
QWidget#topbar QToolButton#window {{ background: transparent; border: none; color: {MUTED}; padding: 4px 9px; }}
QWidget#topbar QToolButton#window:hover {{ background: #454545; color: {TEXT}; }}
QToolButton#flat:hover {{ background: #333; }}
QMenu {{ background: #2f2f2f; border: 1px solid #444; border-radius: 6px; padding: 4px; }}
QMenu::item {{ padding: 5px 22px 5px 10px; border-radius: 4px; }}
QMenu::item:selected {{ background: #3d3d3d; }}
QMenu::item:disabled {{ color: #5f5f5f; }}
QMenu::separator {{ height: 1px; background: #444; margin: 4px 6px; }}
QLabel#muted {{ color: {MUTED}; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 13px; height: 13px; border: 1px solid #5a5a5a; background: #1b1b1b; border-radius: 3px; }}
QRadioButton::indicator {{ border-radius: 7px; }}
QCheckBox::indicator:checked, QRadioButton::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {{ background: #2a2a2a; border-color: #3a3a3a; }}
QCheckBox::indicator:checked:disabled {{ background: #2f5f99; border-color: #2f5f99; }}
QDialog {{ background: #2b2b2b; }}
QComboBox {{ background: #2a2a2a; border: 1px solid {LINE}; border-radius: 4px; padding: 2px 6px; }}
QComboBox:hover {{ border-color: #555; }}
QSpinBox, QDoubleSpinBox {{ background: #2a2a2a; border: 1px solid {LINE}; border-radius: 4px; padding: 2px 6px; }}
QComboBox QAbstractItemView {{ background: #2f2f2f; border: 1px solid #444; selection-background-color: {SELECT}; }}
QPushButton::menu-indicator {{ image: none; width: 0; }}
/* Unavailable controls are clearly dimmed, the blue ones too. */
QPushButton:disabled {{ background: #2c2c2c; color: #5f5f5f; }}
QPushButton#accent:disabled, QPushButton:checked:disabled {{ background: #263a52; color: #6d7d90; }}
QLabel:disabled, QLabel#muted:disabled, QCheckBox:disabled, QRadioButton:disabled {{ color: #5f5f5f; }}
QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QLineEdit:disabled {{ color: #5f5f5f; background: #242424; border-color: #303030; }}
QSlider::groove:horizontal {{ height: 4px; background: #3a3a3a; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: #3584e4; border-radius: 2px; }}
QSlider::handle:horizontal {{ width: 12px; margin: -5px 0; background: #d8d8d8; border-radius: 6px; }}
QSlider::sub-page:horizontal:disabled {{ background: #2f4a6b; }}
QSlider::handle:horizontal:disabled {{ background: #555555; }}
QLabel#title {{ font-size: 10pt; font-weight: 600; }}
QWidget#side {{ background: {PANEL}; }}
QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 6px 10px; border: none; border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {ACCENT}; }}
QLineEdit {{ background: #1b1b1b; border: 1px solid {LINE}; border-radius: 5px; padding: 4px 6px; }}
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


def style():
    return recolour(STYLE)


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
