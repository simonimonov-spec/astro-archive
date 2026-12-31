"""The buttons of the program, in one look (theme.STYLE knows their names):

- ``plain``: only a sign, its name is in the hint; ``quiet``: a sign and a word, without a box;
- ``main``: the one thing a window is for, blue;
- ``Rail``: the strip at the left of a tool, a sign with its word under it. A low window takes the words
  away first, then puts what is left over under „⋯“, so every action can be reached in every size.
"""
from __future__ import annotations
from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QFrame, QMenu, QPushButton, QToolButton, QWidget
from Interface import icons
from Interface.icons import GREY, RED, WHITE


def sign(b, name, colour=GREY, size=18):
    """Draws the button's sign; the themer draws it again when the theme changes."""
    b.setProperty('glyph', f'{name} {colour} {size}')
    redraw(b)


def redraw(b):
    name, colour, size = b.property('glyph').split()
    b.setIcon(icons.glyph(name, colour, int(size)))
    b.setIconSize(QSize(int(size), int(size)))


def _look(b, kind, colour):
    b.setObjectName(kind)
    b.setProperty('danger', colour == RED)


def plain(b, name, tip='', colour=GREY, side=28):
    _look(b, 'plain', colour)
    b.setText('')
    if tip:
        b.setToolTip(tip)
    if isinstance(b, QToolButton):
        b.setToolButtonStyle(Qt.ToolButtonIconOnly)
    sign(b, name, colour)
    b.setFixedSize(side + 2, side)
    return b


def quiet(b, name, text=None, colour=GREY, height=28):
    _look(b, 'quiet', colour)
    if text is not None:
        b.setText(text)
    if isinstance(b, QToolButton):
        b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
    sign(b, name, colour, 17)
    b.setFixedHeight(height)
    return b


def main(b, name, text=None, height=30):
    _look(b, 'main', '')
    if text is not None:
        b.setText(text)
    sign(b, name, WHITE, 17)
    b.setFixedHeight(height)
    return b


def button(kind, name, text='', tip='', run=None, **more):
    """A new push button in one of the looks above: button(plain, 'plus', tip='Нова цел', run=…)."""
    b = QPushButton(text)
    kind(b, name, **more)
    b.setToolTip(tip or text)
    if run:
        b.clicked.connect(lambda *_: run())
    return b


def status_button(name, parent=None):
    """In the row at the bottom of the main window."""
    b = QToolButton(parent)
    b.setObjectName('flat')
    b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
    sign(b, name, '#9a9a9a', 15)
    return b


def rule(vertical=True, length=18):
    line = QFrame()
    line.setObjectName('rule')
    line.setFixedSize(*((1, length) if vertical else (length, 1)))
    return line


class RailButton(QToolButton):
    """``wanted``: shown by its tool; the rail itself hides the ones it has no room for."""
    def __init__(self, rail):
        super().__init__(rail)
        self.rail, self.wanted = rail, True
        self.setFocusPolicy(Qt.TabFocus)

    def setVisible(self, on):
        if on != self.wanted:
            self.wanted = on
            self.rail.fit()

    def show(self):
        self.setVisible(True)

    def hide(self):
        self.setVisible(False)


class Rail(QWidget):
    WIDTH, SIDE = 62, 56
    WORDS, SIGNS, GAP, RULE = 44, 30, 2, 1

    def __init__(self, picture=None, top=10):
        """``picture``: the tool's own icon, when the window has no title row over the rail."""
        super().__init__()
        self.setObjectName('railstrip')
        self.setAttribute(Qt.WA_StyledBackground)
        self.setFixedWidth(self.WIDTH)
        self.entries, self.top = [], top
        if picture is not None:
            from PySide6.QtWidgets import QLabel
            head = QLabel(self)
            head.setPixmap(picture.pixmap(20, 20))
            head.setAlignment(Qt.AlignCenter)
            head.setGeometry(3, 6, self.SIDE, 22)
            self.top = 34
        self.last = None  # the one that stands at the bottom
        self.more = self._made('more', 'Още', 'Още действия', GREY, 'rail')
        self.more.setPopupMode(QToolButton.InstantPopup)
        self.more.setMenu(QMenu(self.more))
        self.more.menu().aboutToShow.connect(self._fill)
        self.left_over = []

    def _made(self, icon, word, tip, colour, kind):
        b = RailButton(self)
        _look(b, kind, colour)
        b.setText(word)
        b.setToolTip(tip or word)
        if isinstance(icon, str):
            sign(b, icon, colour, 20)
        else:
            b.setIcon(icon)
            b.setIconSize(QSize(20, 20))
        return b

    def add(self, icon, word, tip='', run=None, colour=GREY, checkable=False, blue=False, after=None):
        """``icon``: a name of icons.GLYPHS, or an icon of its own. ``blue``: the main action. ``after``: the button above it."""
        b = self._made(icon, word, tip, WHITE if blue else colour, 'railmain' if blue else 'rail')
        b.setCheckable(checkable)
        if run:
            b.clicked.connect(lambda *_: run())
        self.entries.insert(self.entries.index(after) + 1 if after else len(self.entries), b)
        self.fit()
        return b

    def foot(self, icon, word, tip, run):
        """The one that stands at the bottom, apart from the others."""
        self.last = self._made(icon, word, tip, GREY, 'rail')
        self.last.clicked.connect(lambda *_: run())
        self.fit()
        return self.last

    def line(self):
        self.entries.append(rule(False, 34))
        self.entries[-1].setParent(self)
        self.fit()

    def clear(self):
        for e in self.entries:
            e.setParent(None)
            e.deleteLater()
        self.entries = []
        self.fit()

    def buttons(self):
        """The ones that can be used now (a tool may hide some)."""
        return [e for e in self.entries if isinstance(e, RailButton) and e.wanted]

    # Room
    def _shown(self):
        """The wanted buttons, with a line only between two of them."""
        out, line = [], None
        for e in self.entries:
            if isinstance(e, QFrame):
                line = e if out else None
            elif e.wanted:
                out += [line, e] if line else [e]
                line = None
        return out

    def _tall(self, entries, side):
        return self.top + sum((self.RULE if isinstance(e, QFrame) else side) + self.GAP for e in entries) + 4

    def fit(self):
        entries, room = self._shown(), self.height() - (self.WORDS + self.GAP if self.last else 0)
        side = self.WORDS if self._tall(entries, self.WORDS) <= room else self.SIGNS
        self.left_over = []
        while entries and self._tall(entries + ([self.more] if self.left_over else []), side) > room:
            e = entries.pop()
            if not isinstance(e, QFrame):
                self.left_over.insert(0, e)
        placed, y = entries + ([self.more] if self.left_over else []), self.top
        for e in self.entries + [self.more]:
            if e not in placed:
                QWidget.setVisible(e, False)
        for e in placed:
            if isinstance(e, QFrame):
                e.move((self.WIDTH - 1 - e.width()) // 2, y)
            else:
                e.setToolButtonStyle(Qt.ToolButtonTextUnderIcon if side == self.WORDS else Qt.ToolButtonIconOnly)
                e.setGeometry(3, y, self.SIDE, side)
            QWidget.setVisible(e, True)
            y += e.height() + self.GAP
        if self.last:
            self.last.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            self.last.setGeometry(3, self.height() - self.WORDS - 4, self.SIDE, self.WORDS)

    def _fill(self):
        """What had no room, under „⋯“."""
        menu = self.more.menu()
        menu.clear()
        for b in self.left_over:
            if b.menu():
                action = menu.addMenu(b.menu())
                action.setText(b.text())
                action.setIcon(b.icon())
            else:
                action = menu.addAction(b.icon(), b.text(), b.click)
                action.setCheckable(b.isCheckable())
                action.setChecked(b.isChecked())
            action.setEnabled(b.isEnabled())

    def resizeEvent(self, event):
        self.fit()

    def sizeHint(self):
        return QSize(self.WIDTH, self._tall(self._shown(), self.WORDS))

    def minimumSizeHint(self):
        return QSize(self.WIDTH, self.top + 3 * (self.SIGNS + self.GAP))
