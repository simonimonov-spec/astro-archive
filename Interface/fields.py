"""The settings of the tools and of „Настройки“ in one manner: sections with a title, in them a name and a filled
field, a box with a tick, a slider with its number. A section that is rarely needed is folded and says in a few words
what is set in it. The lists that open look the same everywhere: a tick on the chosen one, a line between the kinds."""
from __future__ import annotations
from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPalette, QPen
from PySide6.QtWidgets import (QAbstractSpinBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QListView, QScrollArea, QStyle, QStyledItemDelegate,
                               QStyleOptionComboBox, QStylePainter,
                               QVBoxLayout, QWidget)
from Interface import icons
from Interface.frame import NoWheel
from Interface.theme import ink

QWIDGETSIZE_MAX = 16777215  # Qt's „no limit“


# The lists
class Items(QStyledItemDelegate):
    @staticmethod
    def _line(index):
        return index.data(Qt.AccessibleDescriptionRole) == 'separator'

    def sizeHint(self, option, index):
        return QSize(option.fontMetrics.horizontalAdvance(str(index.data() or '')) + 46, 9 if self._line(index) else 26)

    def paint(self, p, option, index):
        r = option.rect
        if self._line(index):
            p.fillRect(QRect(r.left() + 6, r.center().y(), r.width() - 12, 1), QColor(ink('#454545')))
            return
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        can, chosen = bool(index.flags() & Qt.ItemIsEnabled), index.row() == self.parent().currentIndex()
        if can and option.state & (QStyle.State_Selected | QStyle.State_MouseOver):
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(ink('#3d3f43')))
            p.drawRoundedRect(r, 5, 5)
        if chosen:
            p.setPen(QPen(QColor(ink('#74c1ff')), 1.7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            y = r.center().y() + 1
            p.drawPolyline([QPoint(r.left() + 9, y), QPoint(r.left() + 12, y + 3), QPoint(r.left() + 18, y - 4)])
        p.setPen(QColor(ink('#5f5f5f' if not can else '#ffffff' if chosen else '#d6d6d6')))
        p.drawText(r.adjusted(26, 0, -8, 0), Qt.AlignVCenter | Qt.AlignLeft, str(index.data() or ''))
        p.restore()


def open_list(combo):
    """The look of the list of ``combo``, given just before it opens; it is as wide as its longest line."""
    if not isinstance(combo.itemDelegate(), Items):
        view = QListView()
        view.setMouseTracking(True)
        combo.setView(view)
        combo.setMaxVisibleItems(20)
        combo.setItemDelegate(Items(combo))
        view.setStyleSheet('QListView{background:#2c2d2f;border:1px solid #47494d;border-radius:8px;padding:4px;outline:0}')
        box = view.window()
        box.setWindowFlags(Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        box.setAttribute(Qt.WA_TranslucentBackground)  # the corners are round
        box.setStyleSheet('background:transparent;border:none')
    words = combo.fontMetrics()
    combo.view().setMinimumWidth(min(700, max([words.horizontalAdvance(combo.itemText(i)) for i in range(combo.count())] or [0]) + 58))


def dotted(combo):
    """Draws a list whose chosen name has no room, with „…“ at its end. False: there is room, the list draws itself."""
    option, words = QStyleOptionComboBox(), combo.fontMetrics()
    combo.initStyleOption(option)
    room = combo.style().subControlRect(QStyle.CC_ComboBox, option, QStyle.SC_ComboBoxEditField, combo).width() - 2
    if combo.isEditable() or words.horizontalAdvance(option.currentText) <= room:
        return False
    option.currentText = words.elidedText(option.currentText, Qt.ElideRight, room)
    p = QStylePainter(combo)
    p.drawComplexControl(QStyle.CC_ComboBox, option)
    p.drawControl(QStyle.CE_ComboBoxLabel, option)
    p.end()
    return True


def fill(combo, items, groups=()):
    """``items``: (key, name). ``groups``: the keys of each kind, with a line between the kinds."""
    names = dict(items)
    for n, keys in enumerate(groups or [names]):
        if n:
            combo.insertSeparator(combo.count())
        for key in keys:
            combo.addItem(names[key], key)


# The column
def _label(text, name):
    label = QLabel(text)
    label.setObjectName(name)
    return label


class Place(QLabel):
    """A folder or a file, cut in the middle when there is no room for all of it; the whole is in the hint."""
    def __init__(self, text='', name='fieldnote'):
        super().__init__()
        self.setObjectName(name)
        self.setTextFormat(Qt.PlainText)
        self.setMinimumWidth(1)
        self.setText(text)

    def setText(self, text):
        super().setText(text)
        self.setToolTip(text)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setPen(self.palette().color(QPalette.WindowText))
        p.drawText(self.rect(), Qt.AlignLeft | Qt.AlignVCenter, self.fontMetrics().elidedText(self.text(), Qt.ElideMiddle, self.width()))


class _Head(QWidget):
    """The title of a section that folds: pressed with the mouse, or with the space bar and Enter."""
    def __init__(self, turn):
        super().__init__()
        self.turn = turn
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.turn()

    def keyPressEvent(self, event):
        self.turn() if event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter) else super().keyPressEvent(event)

    def paintEvent(self, _):
        if self.hasFocus():
            p = QPainter(self)
            p.setPen(QColor(ink('#5a5c60')))
            p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 4, 4)


class Section(QFrame):
    """Every method adds one row and gives the section back."""
    def __init__(self, column, title, line, summary):
        super().__init__()
        self.column, self.summary = column, summary
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        if line and not title:  # more rows of the section above, which can be hidden on their own
            lay.addSpacing(7)
        elif line:
            lay.addSpacing(9)
            rule = QFrame()
            rule.setObjectName('fieldline')
            rule.setFixedHeight(1)
            lay.addWidget(rule)
            lay.addSpacing(8)
        self.head = _Head(self.turn) if summary else QWidget()
        bar = QHBoxLayout(self.head)
        bar.setContentsMargins(0, 0, 0 if column.field else 4, 0)
        bar.setSpacing(2 if column.field else 6)
        if column.field:
            self.head.setMinimumHeight(28)  # the titles of a wide page stand at one height, with buttons beside them or without
        self.title = _label(title, 'fieldhead')
        bar.addWidget(self.title)
        bar.addStretch(1)
        lay.addWidget(self.head)
        self.head.setVisible(bool(title))
        lay.addSpacing(5 if title else 0)
        self.body = QWidget()
        self.rows = QVBoxLayout(self.body)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(5 if column.field else 4)
        lay.addWidget(self.body)
        if summary:
            self.about, self.arrow = _label('', 'fieldabout'), QLabel()
            bar.addWidget(self.about)
            bar.addWidget(self.arrow)
            self.turn(False)

    def beside(self, button):
        """At the right of the section's title."""
        self.head.layout().addWidget(button)
        return self

    def clear(self):
        while self.rows.count():
            old = self.rows.takeAt(0).widget()
            old.setParent(None)
            old.deleteLater()

    def turn(self, on=None):
        """Open or folded; without ``on`` the other way."""
        on = self.body.isHidden() if on is None else on
        self.body.setVisible(on)
        self.about.setText(self.summary())
        self.about.setVisible(not on)
        self.arrow.setPixmap(icons.glyph('down' if on else 'right', '#a8a8a8', 16).pixmap(16, 16))

    def _row(self, height):
        box = QWidget()
        box.setFixedHeight(height)
        lay = QHBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.rows.addWidget(box)
        return lay

    def _name(self, text, wide=False):
        label = _label(text, 'fieldname')
        if not wide:
            label.setFixedWidth(self.column.names)
        return label

    def _calm(self, field):
        """The wheel scrolls the column, it never changes a setting by accident."""
        if field.focusPolicy() != Qt.NoFocus:
            field.setFocusPolicy(Qt.StrongFocus)
        field.installEventFilter(self.column.no_wheel)

    def pick(self, text, combo, *beside):
        """``beside``: small buttons after the list."""
        lay = self._row(26)
        combo.setMinimumWidth(0)
        combo.setMinimumContentsLength(4)
        combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)  # a long name is cut, not the column
        combo.setFixedHeight(26)
        self._calm(combo)
        if text:
            lay.addWidget(self._name(text))
        if self.column.field:
            combo.setFixedWidth(self.column.field)
            self._lay_out(lay, (combo, *beside, None))
            return self
        lay.addWidget(combo, 1)
        for b in beside:
            lay.addWidget(b)
        return self

    def num(self, text, spin, width=66, hint=''):
        """``hint``: the number stands right after its name, and the rest is said behind it."""
        lay = self._row(26)
        lay.addWidget(self._name(text, not hint), 0 if hint else 1)
        spin.setButtonSymbols(QAbstractSpinBox.NoButtons)
        spin.setAlignment(Qt.AlignRight)
        spin.setFixedSize(width, 24)
        self._calm(spin)
        lay.addWidget(spin)
        if hint:
            lay.addWidget(_label(hint, 'fieldnote'), 1)
        return self

    def text(self, text, field, below=False):
        """``below``: a long text stands under its name."""
        if below:
            self._row(20).addWidget(self._name(text, True))
        lay = self._row(26)
        if not below and text:
            lay.addWidget(self._name(text))
        field.setMinimumWidth(0)
        field.setFixedHeight(24)
        lay.addWidget(field, 1)
        return self

    def tick(self, check, text=None, tip=''):
        if text:
            check.setText(text)
        if tip:
            check.setToolTip(tip)
        check.setMinimumWidth(0)
        self._row(24).addWidget(check, 1)
        return self

    def slide(self, text, slider, words):
        """``words(value)``: the number at the right of the name."""
        lay = self._row(24)
        name = self._name(text, True)
        name.setToolTip(slider.toolTip())
        now = QLabel(words(slider.value()))
        slider.valueChanged.connect(lambda value: now.setText(words(value)))
        lay.addWidget(name, 1)
        lay.addWidget(now)
        self._calm(slider)
        self._row(18).addWidget(slider, 1)
        return self

    @staticmethod
    def _lay_out(lay, items):
        """The buttons that are only a sign stand close to what is before them."""
        lay.setSpacing(0)
        for item in items:
            field, stretch = item if isinstance(item, tuple) else (item, 0)
            if field is None:
                lay.addStretch(1)
                continue
            if lay.count():
                lay.addSpacing(2 if field.objectName() == 'plain' else 8)
            lay.addWidget(field, stretch)

    def line(self, *items, name=None, height=28):
        """Anything in one row: a widget, (a widget, 1) for the one that takes the free width, None for free width.
        ``height`` 0: as high as its text. The row itself stays in ``self.row``, to be hidden when it is not needed."""
        lay = self._row(height or 28)
        self.row = lay.parentWidget()
        if not height:
            self.row.setMinimumHeight(0)
            self.row.setMaximumHeight(QWIDGETSIZE_MAX)
        if name is not None:
            lay.addWidget(self._name(name))
        self._lay_out(lay, items)
        for combo in self.row.findChildren(QComboBox):
            self._calm(combo)
        return self

    def ticks(self, checks, columns):
        box = QWidget()
        grid = QGridLayout(box)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setVerticalSpacing(6)
        for n, check in enumerate(checks):
            grid.addWidget(check, n // columns, n % columns)
        for n in range(columns):
            grid.setColumnStretch(n, 1)
        return self.put(box)

    def note(self, label):
        if isinstance(label, str):
            label = QLabel(label)
        label.setObjectName('fieldnote')
        label.setWordWrap(True)
        label.setMinimumWidth(1)
        return self.put(label)

    def put(self, widget, fills=False):
        """``fills``: it takes the free height of the column."""
        self.rows.addWidget(widget, int(fills))
        if fills:
            self.column.full = True
            self.layout().setStretchFactor(self.body, 1)
            self.column.lay.setStretchFactor(self, 1)
        return self


class Fields(QWidget):
    """The column. ``names``: how wide the names before the fields are; ``field``: how wide a list is (0: all that is left)."""
    def __init__(self, names=74, field=0):
        super().__init__()
        self.names, self.field, self.no_wheel, self.full = names, field, NoWheel(self), False
        self.setObjectName('fields')
        self.setAttribute(Qt.WA_StyledBackground)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(10, 8, 10, 10)
        self.lay.setSpacing(0)

    def section(self, title, summary=None):
        """``summary()``: the section is folded, and these words stand beside its title."""
        made = Section(self, title, bool(self.lay.count()), summary)
        self.lay.addWidget(made)
        return made


BAR = ('QScrollBar:vertical{background:#252525;width:8px;border:none} QScrollBar::handle:vertical{background:#4a4a4a;border-radius:4px;min-height:24px}'
       'QScrollBar::add-page,QScrollBar::sub-page{background:#252525} QScrollBar::add-line,QScrollBar::sub-line{height:0}')


class Column(QScrollArea):
    """As wide as it was made; wider only when nothing stands beside it."""
    def sizeHint(self):
        return QSize(self.minimumWidth(), super().sizeHint().height())


def scrolled(page, width, stretches=False):
    """The column in a window that may be lower than it: it scrolls, but never sideways."""
    if not page.full:
        page.lay.addStretch(1)
    scroll = Column()
    scroll.setWidget(page)
    scroll.setWidgetResizable(True)
    scroll.setMinimumWidth(width)
    if not stretches:
        page.setMaximumWidth(width)
        scroll.setMaximumWidth(width)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    scroll.verticalScrollBar().setStyleSheet(BAR)
    return scroll


def headed(header, page, width=250):
    """The column of a tool: its title row stays on top while the settings scroll under it. Until there are results
    beside it, it takes the whole window."""
    column = QWidget()
    lay = QVBoxLayout(column)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(0)
    lay.addWidget(header)
    lay.addWidget(scrolled(page, width, stretches=True), 1)
    return column
