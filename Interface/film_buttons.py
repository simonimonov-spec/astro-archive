"""The round icon buttons for going through frames: the quick view, the frame opened in the work area and the
plugins' tables use the same ones. Drawn like the archive's line icons, in the colours of the theme."""
from __future__ import annotations
from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QToolButton
from Interface import icons

ICONS = dict(
    first='<path d="M6 5v14"/><path d="M19 5.500 9.500 12l9.500 6.500z" fill="{c}"/>',
    last='<path d="M18 5v14"/><path d="M5 5.500 14.500 12 5 18.500z" fill="{c}"/>',
    back='<path d="M15 5l-7 7 7 7"/>',
    next='<path d="M9 5l7 7-7 7"/>',
    play='<path d="M8 5.200v13.600L19 12z" fill="{c}"/>',
    pause='<rect x="7" y="5" width="3.600" height="14" rx="1" fill="{c}"/><rect x="13.400" y="5" width="3.600" height="14" rx="1" fill="{c}"/>',
    loop='<path d="M17 3l3.500 3.500L17 10"/><path d="M20 6.500H8a4.500 4.500 0 0 0-4.500 4.500v.5"/>'
         '<path d="M7 21l-3.500-3.500L7 14"/><path d="M4 17.500h12a4.500 4.500 0 0 0 4.500-4.500v-.5"/>',
    around='<path d="M4 6v12M20 6v12"/><path d="M8 12h8M13.500 9.500 16 12l-2.500 2.500M10.500 9.500 8 12l2.500 2.500"/>',
    yes='<path d="M5 12.500l4.500 4.500L19 7.500"/>',
    no='<path d="M6.500 6.500l11 11M17.500 6.500l-11 11"/>',
    column='<path d="M4 7h10M18 7h2M4 17h2M10 17h10"/><circle cx="16" cy="7" r="2.200"/><circle cx="8" cy="17" r="2.200"/>',
)
FILLS = {'play': ('#3584e4', '#4a94ea', '#ffffff'), 'no': ('#3a2626', '#4a2e2e', '#ef6262'), 'yes': ('#22362c', '#2b4638', '#5fd39a')}


class RoundButton(QToolButton):
    """An icon in a circle. ``fills`` names a filled one; one that can be switched on is drawn blue while it is."""
    def __init__(self, icon, tip, side=32, checkable=False, fill=''):
        super().__init__()
        self.icon_, self.side, self.fill = '', side, fill
        self.setToolTip(tip)
        self.setCheckable(checkable)
        self.setFixedSize(side, side)
        self.setFocusPolicy(Qt.NoFocus)  # the space bar plays, it does not press the last button
        size = round(side * .6)
        self.setIconSize(QSize(size, size))
        self.toggled.connect(lambda _: self.show_icon(self.icon_, True))
        self.show_icon(icon)

    def show_icon(self, icon, again=False):
        if icon == self.icon_ and not again:
            return
        self.icon_, on = icon, self.isChecked()
        back, over, ink = FILLS.get(self.fill, ('rgba(116,193,255,40)' if on else 'transparent', '#3a3a3a', '#74c1ff' if on else '#d6d6d6'))
        self.setIcon(icons.line_icon(ICONS[icon], ink, self.iconSize().width()))
        self.setStyleSheet(f'QToolButton{{border:none;border-radius:{self.side // 2}px;padding:0;background:{back}}}'
                           f'QToolButton:hover{{background:{over}}}QToolButton:disabled{{background:{back if self.fill != "play" else "#2f3b4a"}}}')
