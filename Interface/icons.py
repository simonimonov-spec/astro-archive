"""The program's own line icons, drawn as SVG in the colours of the theme: the signs of the buttons, the kinds of
archives and things in them, and the pictures of the tools and plugins."""
from __future__ import annotations
from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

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


# The signs of the buttons, drawn like the archive's line icons (24 × 24, stroked). {c} is the button's colour, {a} the orange mark.
GLYPHS = {
    'undo': '<path d="M9 14 4 9l5-5M4 9h10a5.500 5.500 0 0 1 0 11h-4"/>',
    'redo': '<path d="M15 14l5-5-5-5M20 9H10a5.500 5.500 0 0 0 0 11h4"/>',
    'refresh': '<path d="M20 4v6h-6M19.300 10A8 8 0 1 0 20 14"/>',
    'tools': '<path d="M4 7h9M18 7h2M4 17h3M12 17h8"/><circle cx="15.5" cy="7" r="2.5"/><circle cx="9.5" cy="17" r="2.5"/>',
    'plugin': '<path d="M9 4h4v2a2 2 0 1 0 4 0V4h3v6h-2a2 2 0 1 0 0 4h2v6h-6v-2a2 2 0 1 0-4 0v2H4v-6h2a2 2 0 1 0 0-4H4V4z"/>',
    'auto': '<path d="M13 3 5 13.500h6L10 21l9-11h-6.500z"/>',
    'panel': '<rect x="3.5" y="5" width="17" height="14" rx="2"/><path d="M14 5v14"/><path d="M16.500 9h1.500M16.500 12h1.500"/>',
    'shrink': '<path d="M10 4v6H4M10 10 4 4M14 20v-6h6M14 14l6 6"/>',
    'menu': '<path d="M4 7h16M4 12h16M4 17h16"/>',
    'tree': '<rect x="3.5" y="5" width="17" height="14" rx="2"/><path d="M9.500 5v14"/>',
    'up': '<path d="M12 19.500V5M6 11l6-6 6 6"/>',
    'goback': '<path d="M19.500 12H5M11 6l-6 6 6 6"/>',
    'goforth': '<path d="M4.500 12H19M13 6l6 6-6 6"/>',
    'cut': '<circle cx="6.5" cy="17.5" r="2.5"/><circle cx="17.5" cy="17.5" r="2.5"/><path d="M8 15.500 16.500 4M16 15.500 7.500 4"/>',
    'copy': '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3"/>',
    'paste': '<path d="M9 6H6a1 1 0 0 0-1 1v12a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V7a1 1 0 0 0-1-1h-3"/><rect x="9" y="3.5" width="6" height="4" rx="1"/>',
    'rename': '<path d="M17 4.500v15M14.500 4.500h5M14.500 19.500h5M13 8.500H4v7h9"/>',
    'togroup': '<path d="M3 19V5h6l2 2.500h10V19zM12 10.500v5.500M9.250 13.250h5.500"/>',
    'trash': '<path d="M4 7h16M10 11v6M14 11v6M5.500 7l1 13h11l1-13M9 7V4h6v3"/>',
    'sort': '<path d="M8 5v14M4.500 15.500 8 19l3.500-3.500M16 19V5M12.500 8.500 16 5l3.500 3.500"/>',
    'view': ('<rect x="4" y="4" width="7" height="7" rx="1"/><rect x="13" y="4" width="7" height="7" rx="1"/><rect x="4" y="13" width="7" height="7" rx="1"/>'
         '<rect x="13" y="13" width="7" height="7" rx="1"/>'),
    'plus': '<path d="M12 5v14M5 12h14"/>',
    'bring': '<path d="M12 4v11M7.500 11l4.500 4.500 4.500-4.500M4 20h16"/>',
    'good': '<circle cx="12" cy="12" r="8.5"/><path d="M8 12.500l3 3 5-6"/>',
    'history': '<path d="M4 4v5h5M4.700 9A8.300 8.300 0 1 1 3.800 13"/><path d="M12 8v4.500l3 2"/>',
    'speech': '<path d="M4 5h16v11h-9l-4 4v-4H4z"/>',
    'measure': '<path d="M4 17.500a8.500 8.500 0 1 1 16 0"/><path d="M12 16l4-5.500"/><circle cx="12" cy="16.5" r="1.2" fill="{c}"/>',
    'open': '<path d="M3 19V5h6l2 2.500h8V10M3 19l3-9h15l-3 9z"/>',
    'save': '<path d="M5 4h11l3 3v13H5zM8.500 4v5h6.500V4M8.500 20v-6h7v6"/>',
    'compare': '<path d="M3 17l5-7 4 4 4-8 5 4"/><path d="M3 12.500l5 5 5-3 8 4" stroke="{a}"/>',
    'worst': '<path d="M12 4.500 2.800 20h18.400zM12 10v4.500M12 17.200v.1"/>',
    'eye': '<path d="M2.500 12S6 5.500 12 5.500 21.500 12 21.500 12 18 18.500 12 18.500 2.500 12 2.500 12z"/><circle cx="12" cy="12" r="2.8"/>',
    'grid': ('<rect x="3" y="3" width="5" height="5" rx="1"/><rect x="9.5" y="3" width="5" height="5" rx="1"/><rect x="16" y="3" width="5" height="5" rx="1"/>'
         '<rect x="3" y="9.5" width="5" height="5" rx="1"/><rect x="9.5" y="9.5" width="5" height="5" rx="1"/><rect x="16" y="9.5" width="5" height="5" rx="1"/>'
         '<rect x="3" y="16" width="5" height="5" rx="1"/><rect x="9.5" y="16" width="5" height="5" rx="1"/><rect x="16" y="16" width="5" height="5" rx="1"/>'),
    'out': '<circle cx="12" cy="12" r="8.5"/><path d="M9 9l6 6M15 9l-6 6"/>',
    'restore': '<path d="M4 4v6h6M4.700 10A8 8 0 1 1 6 17.300"/>',
    'keep': '<path d="M3 19V5h6l2 2.500h10V19zM8.500 13.200l2.500 2.500 4.500-5"/>',
    'turnleft': '<rect x="10" y="10.5" width="10" height="10" rx="1.5"/><path d="M14.500 5H11a6 6 0 0 0-6 6v2.500M2.500 11 5 13.500 7.500 11"/>',
    'turnright': '<rect x="4" y="10.5" width="10" height="10" rx="1.5"/><path d="M9.500 5H13a6 6 0 0 1 6 6v2.500M16.500 11l2.500 2.500L21.500 11"/>',
    'info': '<circle cx="12" cy="12" r="8.5"/><path d="M12 11v5M12 8h.01"/>',
    'hist': '<path d="M5 19v-3M9 19v-8M13 19v-11M17 19v-6M3 19h18"/>',
    'stretch': '<circle cx="12" cy="12" r="8.5"/><path d="M12 3.500a8.500 8.500 0 0 1 0 17z" fill="{c}"/>',
    'link': '<path d="M10 14a4 4 0 0 0 5.700 0l3-3a4 4 0 0 0-5.700-5.700l-1 1M14 10a4 4 0 0 0-5.700 0l-3 3a4 4 0 0 0 5.700 5.700l1-1"/>',
    'frame': '<path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5"/><rect x="9" y="9" width="6" height="6" rx="1"/>',
    'play': '<path d="M8 5.500v13l10.500-6.500z" fill="{c}"/>',
    'pause': '<path d="M9 6v12M15 6v12" stroke-width="3"/>',
    'tick': '<path d="M5 12.500l4.500 4.500L19 7"/>',
    'again': '<path d="M4 12a8 8 0 0 1 14-5.300L20 9M20 4v5h-5M20 12a8 8 0 0 1-14 5.300L4 15M4 20v-5h5"/>',
    'right': '<path d="M10 7l5 5-5 5"/>',
    'down': '<path d="M7 10l5 5 5-5"/>',
    'close': '<path d="M6 6l12 12M18 6 6 18"/>',
    'more': '<circle cx="5.5" cy="12" r="1.3" fill="{c}"/><circle cx="12" cy="12" r="1.3" fill="{c}"/><circle cx="18.5" cy="12" r="1.3" fill="{c}"/>',
    'back': '<path d="M14.500 5.500 8 12l6.500 6.500"/>',
    'reveal': '<path d="M12 19H3V5h6l2 2.500h10V11"/><circle cx="16.5" cy="15.5" r="3"/><path d="M19 18l2.500 2.500"/>',
    'pack': '<path d="M4 12h16M12 2.500v6M9 6l3 3 3-3M12 21.500v-6M9 18l3-3 3 3"/>',
    'sky': '<circle cx="12" cy="12" r="8"/><path d="M12 2v4M12 18v4M2 12h4M18 12h4"/><circle cx="12" cy="12" r="2" fill="{a}" stroke="{a}"/>',
    'radec': ('<circle cx="12" cy="12" r="8.5"/>'
         '<path d="M3.500 12h17M12 3.500c3 2.600 4.300 5.400 4.300 8.500s-1.300 5.900-4.300 8.500M12 3.500c-3 2.600-4.300 5.400-4.300 8.500s1.300 5.900 4.300 8.500"/>'),
    'figure': ('<path d="M4.500 17.500 9 8.500l6.500 3L20 5M15.500 11.500l2 7.500"/><circle cx="4.5" cy="17.5" r="1.5" fill="{c}"/>'
         '<circle cx="9" cy="8.5" r="1.5" fill="{c}"/><circle cx="15.5" cy="11.5" r="1.5" fill="{c}"/><circle cx="20" cy="5" r="1.5" fill="{c}"/>'
         '<circle cx="17.5" cy="19" r="1.5" fill="{c}"/>'),
    'named': '<path d="M9 4.500l1.700 3.700 4 .4-3 2.700.9 4L9 13.200l-3.600 2.100.9-4-3-2.700 4-.4z"/><path d="M14 19.500h7M17 15.500h4"/>',
    'table': '<rect x="4" y="5" width="16" height="14" rx="1.5"/><path d="M4 10h16M4 14.500h16M10 5v14"/>',
    'picture': '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M4 17l5-6 4 4 3-3 4 4.500"/><path d="M16 8.200h.01"/>',
    'goal': '<circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="4.5"/><circle cx="12" cy="12" r="0.8" fill="{c}"/>',
    'task': '<rect x="4" y="4" width="16" height="16" rx="2.5"/><path d="M8 12.300l3 3 5-6"/>',
    'chart': '<path d="M4 4v16h16"/><path d="M7.500 15l3.500-4 3 2.500L19 8" stroke="{a}"/>',
    'note': '<path d="M5 4h14v11l-5 5H5zM14 20v-5h5M8.500 8.500h7M8.500 12h4"/>',
    'diary': '<path d="M6.500 4H19v16H6.500A1.500 1.500 0 0 1 5 18.500v-13A1.500 1.500 0 0 1 6.500 4zM5 17h14M9 8h6"/>',
    'stats': '<path d="M5 20v-9M12 20V4M19 20v-6"/>',
    'filter': '<path d="M4 5h16l-6 7.500V19.500l-4-2.500v-4.500z"/>',
    'subtask': '<path d="M5 4v10a2 2 0 0 0 2 2h4"/><path d="M17 12.500v7M13.500 16h7"/>',
    'edit': '<path d="M4 20l1-4.500L16 4.500l3.500 3.500L8.500 19z"/>',
    'login': '<path d="M11 4h8v16h-8M3.500 12h11M10.500 8l4 4-4 4"/>',
    'user': '<circle cx="12" cy="8" r="3.5"/><path d="M5 20a7 7 0 0 1 14 0"/>',
    'palette': ('<path d="M12 3.500a8.500 8.500 0 1 0 0 17c1.500 0 2-1 1.500-2.200-.6-1.500.3-2.800 1.900-2.800h2.200c1.800 0 2.900-1.300 2.900-3.300 0-4.900-3.800-8.700-8.500-8.700z"/>'
         '<circle cx="7.8" cy="12" r="1.1" fill="{c}"/><circle cx="9.6" cy="8" r="1.1" fill="{c}"/><circle cx="14" cy="7.3" r="1.1" fill="{c}"/>'
         '<circle cx="17" cy="10.5" r="1.1" fill="{c}"/>'),
    'folder': '<path d="M3 19V5h6l2 2.500h10V19z"/>',
    'telescope': ('<path d="M3.500 11.800 15.200 5.500l2.600 4.900L6.100 16.700zM15.900 4.200l2.200-1.200 3.600 6.800-2.200 1.200M11.500 14v2.500M11.500 16.500 8 21.500M11.500 16.500l3.500 5"/>'),
    'shield': '<path d="M12 3l7.500 2.800v5.700c0 4.500-3 7.700-7.500 9.500-4.500-1.800-7.500-5-7.500-9.500V5.800zM8.500 11.800l2.700 2.700 4.500-5"/>',
    'computer': '<rect x="3.500" y="5" width="17" height="11" rx="1.500"/><path d="M9 20h6M12 16v4"/>',
    'network': '<circle cx="12" cy="5.500" r="2.500"/><circle cx="6" cy="18" r="2.500"/><circle cx="18" cy="18" r="2.500"/><path d="M10.900 7.800 7.100 15.700M13.100 7.800l3.800 7.900"/>',
    'disk': '<rect x="3.5" y="6" width="17" height="12" rx="2"/><path d="M3.500 13.500h17M16.500 15.800h.01"/>',
    'grow': '<path d="M20 10V4h-6M20 4l-6 6M4 14v6h6M4 20l6-6"/>',
}
GREY, BLUE, RED, GREEN, WHITE = '#c2c2c2', '#74c1ff', '#e58080', '#6fd8a4', '#ffffff'

DISABLED = '#5f5f5f'  # an unavailable command, drawn in the theme's dim colour (Qt's own grey is not red at night)


def _with_disabled(draw):
    """An icon drawn in its colour, and dimmed in the theme for the disabled state."""
    from Interface.theme import ink
    icon = QIcon(draw(ink(draw.colour)))
    icon.addPixmap(draw(ink(DISABLED)), QIcon.Disabled)
    return icon


def drawn(body, colour, size=18, width=1.8):
    """A picture of a line icon: ``body`` with {c} in ``colour`` and {a} in the theme's orange."""
    from Interface.theme import ink
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{colour}" stroke-width="{width}" '
           f'stroke-linecap="round" stroke-linejoin="round">{body.format(c=colour, a=ink("#f0b35a"))}</svg>')
    pix = QPixmap(size * 2, size * 2)
    pix.setDevicePixelRatio(2)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    QSvgRenderer(QByteArray(svg.encode())).render(p, QRectF(0, 0, size, size))
    p.end()
    return pix


def line_icon(body, colour, size=18, width=1.8):
    """A line icon (24 × 24, stroked) in a colour of the theme, dimmed while its button cannot be pressed."""
    def draw(shade):
        return drawn(body, shade, size, width)
    draw.colour = colour
    return _with_disabled(draw)


def glyph(name, colour=GREY, size=18):
    """The sign of a button: blue while it is switched on, dimmed while it cannot be pressed."""
    from Interface.theme import ink
    body = GLYPHS[name]
    icon = QIcon(drawn(body, colour if colour == WHITE else ink(colour), size, 1.6))  # white stands on the accent in every theme
    if colour == GREY:
        icon.addPixmap(drawn(body, ink(BLUE), size, 1.6), QIcon.Normal, QIcon.On)
    icon.addPixmap(drawn(body.replace('{a}', '{c}'), ink(DISABLED), size, 1.6), QIcon.Disabled)
    return icon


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
