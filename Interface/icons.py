"""Icons in the style of the program each part copies.

The archive copies the Windows 11 Explorer, so its buttons use the glyphs of Explorer's own font
(Segoe Fluent Icons, or Segoe MDL2 Assets on Windows 10). The top bar copies Siril, so its
buttons use small symbolic icons drawn like the GTK Adwaita ones Siril shows.
"""
from __future__ import annotations
from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

# Explorer's command bar glyphs (code points of Segoe Fluent Icons / Segoe MDL2 Assets).
EXPLORER = dict(new='', download='', cut='', copy='', paste='', rename='', group='',
                trash='', sort='', view='', pane='', up='')

# Adwaita-like symbolic icons, 16 × 16.
ADWAITA = dict(
    back='M7 2 1 8l6 6 1.4-1.4L4.8 9H15V7H4.8l3.6-3.6z',
    forward='M9 2l6 6-6 6-1.4-1.4L11.2 9H1V7h10.2L7.6 3.4z',
    refresh='M8 2a6 6 0 1 0 6 6h-2a4 4 0 1 1-1.17-2.83L9 7h5V2l-1.76 1.76A6 6 0 0 0 8 2z',
    menu='M2 3h12v2H2zm0 4h12v2H2zm0 4h12v2H2z',
    archive='M2 2h12v5H2zm4 2v1h4V4zM2 8h12v6H2zm4 2v1h4v-1z',
    mode='M1 2h14v12H1zm2 4v6h10V6z',
)

# The archive's own line icons, the same shapes as the Beta 1.x archive (24 × 24, stroked).
ARCHIVE = {
    'archive': 'M3 7h18v13H3zM2 3h20v4H2zM9 11h6',
    'archive-frames': 'M5 4h11a2 2 0 0 1 2 2v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2zM7 21h14V7M6 15l4-5 5 6M14 8h.01',
    'archive-stacks': 'm12 3 10 5-10 5L2 8zm-10 9 10 5 10-5M2 16l10 5 10-5',
    'archive-photos': 'M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2zm-1 13 5-6 4 4 3-3 5 6M16 8h.01',
    'telescope': 'm4 10 12-7 4 7-12 7zm10 4 4 7m-6-6-3 6m3-6v7M3 11l-1-2 4-2',
    'object': 'M7 12a5 5 0 1 0 10 0 5 5 0 1 0-10 0M19 3v3m-1.5-1.5h3',
    'day': 'M5 5h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2zM7 2v6m10-6v6M3 10h18M7 14h3m4 0h3m-10 4h3',
    'folder': 'M2 7V4h7l3 3h10v13H2z',
    'fits': 'M6 2h12a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2zm6 4 1.5 4.5L18 12l-4.5 1.5L12 18l-1.5-4.5L6 12l4.5-1.5z',
    'image': 'M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2zm-1 13 5-6 4 4 3-3 5 6M16 8h.01',
    'analysis': 'M4 3h16v18H4zM7 17l3-5 3 3 4-7M7 7h4',          # a saved quality analysis: a chart on a page
    'file': 'M6 2h8l5 5v15H6zM14 2v5h5M9 13h7M9 17h7',  # any other file (a table, a document)
    'link': 'M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1',
}
ARCHIVE_COLOR = '#74c1ff'  # the Beta 1.x accent the icons were drawn in

# Tool icons, drawn like the archive's line icons; the orange part is the detail that matters.
TOOL_ICONS = {
    'Качество на кадрите': ('<path d="M3 3v18h18"/><path d="M6 15l3-2 3 1 3-8 3 7"/>'
                            '<circle cx="6" cy="15" r="1.3" fill="{c}"/><circle cx="9" cy="13" r="1.3" fill="{c}"/>'
                            '<circle cx="12" cy="14" r="1.3" fill="{c}"/><circle cx="15" cy="6" r="1.6" fill="{a}" stroke="{a}"/>'
                            '<circle cx="18" cy="13" r="1.3" fill="{c}"/>'),
    # Coverage: three frames laid over one another, the overlap they all share marked.
    'Покритие': ('<rect x="3" y="3" width="12" height="10" rx="1"/><rect x="9" y="7" width="12" height="10" rx="1"/>'
                 '<rect x="5" y="11" width="12" height="10" rx="1"/><rect x="9" y="11" width="6" height="2" fill="{a}" stroke="{a}"/>'),
    # Memory: blocks of different size, one marked.
    'Памет': ('<rect x="3" y="3" width="18" height="18" rx="1.5"/><path d="M13 3v18M13 11h8M3 15h10"/>'
              '<rect x="15.5" y="13.5" width="3" height="5" fill="{a}" stroke="{a}"/>'),
    # Quick look: a pile of frames that plays.
    'Бърз преглед': ('<rect x="7" y="3" width="14" height="14" rx="1.5"/><path d="M4 7v11.5a1.5 1.5 0 0 0 1.5 1.5H17"/>'
                     '<path d="M12 7v6l5-3z" fill="{a}" stroke="{a}"/>'),
    # Report: a sheet with columns.
    'Отчет за обект': ('<path d="M6 2h9l4 4v16H6z"/><path d="M9 18v-3M12.500 18v-7M16 18v-5" stroke="{a}"/><path d="M9 7h4"/>'),
    # Plate solver: a sky circle with a crosshair, the found place marked.
    'Plate solver': ('<circle cx="12" cy="12" r="8"/><path d="M12 2v4M12 18v4M2 12h4M18 12h4"/>'
                     '<circle cx="12" cy="12" r="2" fill="{a}" stroke="{a}"/>'),
    # GIF: a film strip with a play triangle.
    'Създаване на GIF': ('<rect x="3" y="5" width="18" height="14" rx="1.5"/><path d="M3 9h18M3 15h18M7 5v4M12 5v4M17 5v4M7 15v4M12 15v4M17 15v4"/>'
                         '<path d="M10.5 10.5v3l3-1.5z" fill="{a}" stroke="{a}"/>'),
    # Run a program: a window with a prompt.
    'Пусни програма': ('<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 10l3 2-3 2"/><path d="M12 15h5" stroke="{a}"/>'),
    # A plugin's tool: a puzzle piece.
    'Плъгин': ('<path d="M9 4h4v2a2 2 0 1 0 4 0V4h3v6h-2a2 2 0 1 0 0 4h2v6h-6v-2a2 2 0 1 0-4 0v2H4v-6h2a2 2 0 1 0 0-4H4V4z"/>'),
    # The image window: a frame with a small histogram in it, as the window itself shows (variant 3).
    'Снимка': ('<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M6 17v-2M8.5 17v-5M11 17v-7M13.5 17v-4M16 17v-2" stroke="{a}"/>'
               '<circle cx="17" cy="8" r="1" fill="{c}"/>'),
}


def tool_icon(name, size=18, colour=ARCHIVE_COLOR):
    """The tool's own icon (thicker lines at 16 px so it stays readable). In a title bar, which turns
    blue when active, it is drawn light so the outline does not vanish."""
    body = TOOL_ICONS.get(name)
    if body is None:
        return QIcon()
    from Interface.theme import ink
    colour = ink(colour)
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{colour}" '
           f'stroke-width="{2 if size <= 16 else 1.7}" stroke-linecap="round" stroke-linejoin="round">'
           + body.format(c=colour, a=ink('#f0b35a')) + '</svg>')
    pix = QPixmap(size * 2, size * 2)
    pix.setDevicePixelRatio(2)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    QSvgRenderer(QByteArray(svg.encode())).render(p, QRectF(0, 0, size, size))
    p.end()
    return QIcon(pix)


def plugin_icon(plugin):
    """A plugin's own logo, or the puzzle piece of a plugin that has none."""
    import base64
    pix = QPixmap()
    pix.loadFromData(base64.b64decode((plugin.get('logoDataUrl') or '').partition(',')[2]))
    return tool_icon('Плъгин') if pix.isNull() else QIcon(pix)


_cache = {}
_font = None


def _explorer_font():
    global _font
    if _font is None:
        families = set(QFontDatabase.families())
        _font = next((f for f in ('Segoe Fluent Icons', 'Segoe MDL2 Assets') if f in families), '')
    return _font


DISABLED = '#5f5f5f'  # an unavailable command, drawn in the theme's dim colour (Qt's own grey is not red at night)


def _with_disabled(draw):
    """An icon drawn in its colour, and dimmed in the theme for the disabled state."""
    from Interface.theme import ink
    icon = QIcon(draw(ink(draw.colour)))
    icon.addPixmap(draw(ink(DISABLED)), QIcon.Disabled)
    return icon


def explorer(name, color='#e4e4e4', size=16):
    """An Explorer command-bar icon; empty if the Windows icon font is missing."""
    family = _explorer_font()
    if not family:
        return QIcon()
    def draw(colour):
        pix = QPixmap(size * 2, size * 2)  # drawn at double size so it stays sharp on scaled screens
        pix.setDevicePixelRatio(2)
        pix.fill(Qt.transparent)
        p = QPainter(pix)
        font = QFont(family)
        font.setPixelSize(size - 2)
        p.setFont(font)
        p.setPen(QColor(colour))
        p.drawText(QRectF(0, 0, size, size), Qt.AlignCenter, EXPLORER[name])
        p.end()
        return pix
    draw.colour = color
    return _with_disabled(draw)


def adwaita(name, color='#eeeeec', size=16):
    """A Siril / Adwaita symbolic icon."""
    def draw(colour):
        svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 16 16"><path fill="{colour}" fill-rule="evenodd" d="{ADWAITA[name]}"/></svg>'
        pix = QPixmap(size * 2, size * 2)
        pix.setDevicePixelRatio(2)
        pix.fill(Qt.transparent)
        p = QPainter(pix)
        QSvgRenderer(QByteArray(svg.encode())).render(p, QRectF(0, 0, size, size))
        p.end()
        return pix
    draw.colour = color
    return _with_disabled(draw)


def archive_icon(role, size=18):
    """An archive icon by role (archive, telescope, object, day, folder, fits, image)."""
    from Interface.theme import ink, current
    key = (role, size, current.get('themeId'), str(current.get('customColors')))
    if key not in _cache:
        extra = '<ellipse cx="12" cy="12" rx="11" ry="3" transform="rotate(-28 12 12)"/>' if role == 'object' else ''
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{ink(ARCHIVE_COLOR)}" stroke-width="1.6" '
               f'stroke-linecap="round" stroke-linejoin="round"><path d="{ARCHIVE.get(role, ARCHIVE["folder"])}"/>{extra}</svg>')
        pix = QPixmap(size * 2, size * 2)
        pix.setDevicePixelRatio(2)
        pix.fill(Qt.transparent)
        p = QPainter(pix)
        QSvgRenderer(QByteArray(svg.encode())).render(p, QRectF(0, 0, size, size))
        p.end()
        _cache[key] = QIcon(pix)
    return _cache[key]


def archive_role(archive, relative, kind='folder'):
    """Which icon an entry gets, as the Beta 1.x archive chose it.

    archive: the archive settings (with its 'structure'); relative: the entry's path inside it.
    """
    if kind == 'archive':
        role = f"archive-{archive.get('id')}"
        return role if role in ARCHIVE else 'archive'
    if kind != 'folder':
        return kind if kind in ('image', 'analysis', 'link', 'file') else 'fits'
    depth = len([p for p in (relative or '').replace(chr(92), '/').split('/') if p])
    if (archive.get('structure') or {}).get('style') in ('flat', 'type'):
        return 'folder'  # no telescope/object/night levels: plain folders
    levels = (archive.get('structure') or {}).get('levels') or []
    if 0 < depth <= len(levels) and levels[depth - 1].get('icon'):
        return levels[depth - 1]['icon']
    return ['folder', 'telescope', 'object', 'day'][depth] if depth < 4 else 'folder'
