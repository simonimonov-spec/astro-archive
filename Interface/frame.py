"""The frame of a work-area window without the system title bar (tools and images share it)."""
from __future__ import annotations
from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QApplication, QComboBox, QHBoxLayout, QLabel, QToolButton, QWidget
from Interface import theme

SIDE, TOP, CORNER = 20, 5, .25  # where a dragged window snaps: px from a side and from the top, the share of a side that is its corner (as in KWin, checkQuickTilingMaximizationZones)
WHOLE = (0, 0, 1, 1)
OVER = '[over="true"]{background:rgba(24,24,24,110);border:none}'  # a row of a full window floats over the picture


class ToolHeader(QWidget):
    """A window's own slim top row, in place of the system title bar: its icon, an optional name and
    extra buttons, and the window buttons. Dragging it moves the window in the work area, and to an edge
    of it snaps the window there, as in Windows; a double click fills the work area. The mouse resting on ☐
    opens the layouts (snap_layouts.py)."""
    minimize, maximize, close = Signal(), Signal(), Signal()

    def __init__(self, name, title='', extras=(), icon_colour=None, icon=None):
        super().__init__()
        from Interface import icons
        self.name = name
        self.icon = icon or (icons.tool_icon(name, 16, icon_colour) if icon_colour else icons.tool_icon(name, 18))
        self.setObjectName('toolheader')
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet('QWidget#toolheader{background:#262626;border-bottom:1px solid #333}QWidget#toolheader' + OVER +
                           'QLabel#headname{color:#cfcfcf}QToolButton#window{border-radius:6px;padding:4px 7px}QToolButton#window:hover{background:#363636}')
        self.setCursor(Qt.SizeAllCursor)
        self.setToolTip((title or name) + ' · влачи, за да преместиш прозореца')
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 3, 4, 3)
        row.setSpacing(4)
        self.picture = QLabel()
        self.picture.setPixmap(self.icon.pixmap(18, 18))
        row.addWidget(self.picture)
        self.title = QLabel(title)
        self.title.setObjectName('headname')
        self.title.setVisible(bool(title))
        self.title.setMinimumWidth(40)
        from PySide6.QtWidgets import QSizePolicy
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        row.addWidget(self.title, 1)
        for w in extras:
            w.setCursor(Qt.ArrowCursor)
            row.addWidget(w)
        if not title:
            row.addStretch(1)
        for text, tip, signal in (('─', 'Смали', self.minimize), ('☐', 'Цялото работно поле', self.maximize), ('✕', 'Затвори', self.close)):
            b = QToolButton()
            b.setObjectName('window')
            b.setText(text)
            b.setToolTip(tip)
            b.setCursor(Qt.ArrowCursor)
            b.clicked.connect(signal)
            row.addWidget(b)
            if text == '☐':
                self.b_fill = b
                b.installEventFilter(self)
        self._rest = QTimer(self, singleShot=True, interval=400, timeout=self._layouts)  # how long the mouse rests on it, as in Windows
        self._start = self._sign = None

    def eventFilter(self, button, event):
        """The mouse on ☐: the layouts open there, and its hint would lie over them."""
        if event.type() == QEvent.Enter:
            self._rest.start()
        elif event.type() in (QEvent.Leave, QEvent.MouseButtonPress):
            self._rest.stop()
        return event.type() == QEvent.ToolTip

    def _layouts(self):
        from Interface.snap_layouts import SnapLayouts
        if self.window().findChild(QWidget, 'snaplayouts') is None:
            SnapLayouts(self._holder(), self.b_fill)

    def _holder(self):
        holder = self.parentWidget()
        while holder is not None and not holder.inherits('QMdiSubWindow'):
            holder = holder.parentWidget()
        return holder

    def mousePressEvent(self, event):
        holder = self._holder()
        if holder is not None and event.button() == Qt.LeftButton:
            self._start = (event.globalPosition().toPoint(), holder.pos(), held(holder) or holder.geometry())

    def mouseMoveEvent(self, event):
        holder = self._holder()
        if not self._start or holder is None:
            return
        point, (start, pos, own) = event.globalPosition().toPoint(), self._start
        if held(holder):  # pulled away, it takes its own size again, under the mouse
            if (point - start).manhattanLength() < QApplication.startDragDistance():
                return
            x = holder.mapFromGlobal(start).x()
            pos += QPoint(x - x * own.width() // holder.width(), 0)
            self._start = (start, pos, own)
            free(holder, QRect(pos, own.size()))
        holder.move(within(holder, pos + point - start))
        part = part_at(holder.parentWidget(), point)
        if part and not self._sign:
            self._sign = SnapSign(holder.parentWidget())
        if self._sign:
            self._sign.show_at(holder, part)

    def mouseReleaseEvent(self, event):
        holder, start, sign = self._holder(), self._start, self._sign
        self._start = self._sign = None
        if sign:
            sign.hide()
            sign.deleteLater()
        if start and sign and sign.part and holder is not None:
            snap(holder, sign.part, start[2])

    def mouseDoubleClickEvent(self, event):
        self.maximize.emit()


class SnapSign(QWidget):
    """Where the dragged window will stand when the mouse button is let go."""
    def __init__(self, area):
        super().__init__(area)
        self.setObjectName('snapsign')
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.part = None

    def show_at(self, window, part):
        self.part = part
        if part:
            self.setGeometry(placed(window, part))
            self.stackUnder(window)
        self.setVisible(bool(part))

    def paintEvent(self, event):
        p, blue = QPainter(self), QColor(theme.ink(theme.ACCENT))
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(blue, 1.5))
        blue.setAlpha(50)
        p.setBrush(blue)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(4, 4, -4, -4), 6, 6)


class EdgeResize(QObject):
    """A window without a title bar is resized from its edges and corners. The grab zone is 8 px wide
    and lies over the window's own content, so the thin visible border need not be hit exactly.
    Snapped windows share their edge: it moves for all of them."""
    ZONE = 8

    def __init__(self, window):
        super().__init__(window)
        self.window, self.start, self.cursor = window, None, False
        layout = window.layout()
        if layout is not None:
            layout.setContentsMargins(1, 1, 1, 1)  # only the 1 px border shows

    def edges(self, pos):
        r, e, edges = self.window.rect(), self.ZONE, 0
        if not r.contains(pos):
            return 0
        if pos.x() < e: edges |= 1
        if pos.x() >= r.width() - e: edges |= 2
        if pos.y() < e: edges |= 4
        if pos.y() >= r.height() - e: edges |= 8
        return edges

    def _mine(self, global_pos, watched):
        """True when the window under the mouse is this one (not another window lying over it)."""
        under = QApplication.widgetAt(global_pos) or (watched if isinstance(watched, QWidget) else None)
        return under is not None and (under is self.window or self.window.isAncestorOf(under))

    def _cursor(self, shape):
        if shape and not self.cursor:
            QApplication.setOverrideCursor(shape)
            self.cursor = True
        elif shape and self.cursor:
            QApplication.changeOverrideCursor(shape)
        elif not shape and self.cursor:
            QApplication.restoreOverrideCursor()
            self.cursor = False

    def eventFilter(self, watched, event):
        t = event.type()
        if t not in (QEvent.MouseMove, QEvent.MouseButtonPress, QEvent.MouseButtonRelease):
            return False
        try:
            if not self.window.isVisible() or self.window.filled:
                self._cursor(None)
                return False
        except RuntimeError:  # the window was closed
            return False
        point = event.globalPosition().toPoint()
        if self.start:
            if t == QEvent.MouseMove:
                self._stretch(point - self.start[0])
            elif t == QEvent.MouseButtonRelease:
                self.start = None
                self._cursor(None)
            return True
        e = self.edges(self.window.mapFromGlobal(point)) if self._mine(point, watched) else 0
        if t == QEvent.MouseMove:
            self._cursor({1: Qt.SizeHorCursor, 2: Qt.SizeHorCursor, 4: Qt.SizeVerCursor, 8: Qt.SizeVerCursor,
                          5: Qt.SizeFDiagCursor, 10: Qt.SizeFDiagCursor, 6: Qt.SizeBDiagCursor, 9: Qt.SizeBDiagCursor}.get(e))
        elif t == QEvent.MouseButtonPress and event.button() == Qt.LeftButton and e:
            self.start = (point, self._sharing(e))
            return True
        return False

    def _sharing(self, e):
        """(window, its edges that move, its place now) for this window and the snapped ones on the same line."""
        g, area = self.window.geometry(), self.window.parentWidget()
        found = [(self.window, e, g)]
        if held(self.window):
            x, y = {1: g.left(), 2: g.right() + 1}.get(e & 3, 0), {4: g.top(), 8: g.bottom() + 1}.get(e & 12, 0)  # the lines that move
            x, y = x if x < area.width() else 0, y if y < area.height() else 0  # 0: an edge of the work area is not shared
            for w in self.window.mdiArea().subWindowList():
                o = w.geometry()
                same = (x and (o.left() == x) + 2 * (o.right() + 1 == x)) + (y and 4 * (o.top() == y) + 8 * (o.bottom() + 1 == y))
                if same and w is not self.window and w.isVisible() and held(w):
                    found.append((w, same, o))
        return found

    def _stretch(self, d):
        """Not smaller than the content, and not out of the work area."""
        area, x, y, windows = self.window.parentWidget().rect(), d.x(), d.y(), self.start[1]
        for w, e, g in windows:
            size = least(w)
            if e & 1: x = max(-g.left(), min(x, g.width() - size.width()))
            if e & 2: x = min(area.right() - g.right(), max(x, size.width() - g.width()))
            if e & 4: y = max(-g.top(), min(y, g.height() - size.height()))
            if e & 8: y = min(area.bottom() - g.bottom(), max(y, size.height() - g.height()))
        for w, e, g in windows:
            own = held(w)
            g = g.adjusted(x if e & 1 else 0, y if e & 4 else 0, x if e & 2 else 0, y if e & 8 else 0)
            if own:  # still snapped, with another share of the work area
                w.snapped = ((g.left() / area.width(), g.top() / area.height(), (g.right() + 1) / area.width(), (g.bottom() + 1) / area.height()), own, g)
            w.setGeometry(g)


def least(window):
    """The smallest size of a window; a tool with no data yet is only its left column."""
    return QSize(max(260, window.minimumSizeHint().width()), 200)


def held(window):
    """The own size and place of a window that fills the work area or is snapped to a part of it; None for a free one."""
    return window.filled or (window.snapped[1] if window.snapped and window.snapped[2] == window.geometry() else None)


def free(window, rect):
    window.filled = window.snapped = None
    window.setGeometry(rect)


def within(window, pos):
    """Half of a window may hide behind the edges of the work area; its top row never does."""
    area, w, h = window.parentWidget().rect(), window.width(), window.height()
    return QPoint(max(-(w // 2), min(pos.x(), area.width() - w + w // 2)), max(0, min(pos.y(), area.height() - h + h // 2)))


def part_at(area, point):
    """The part of the work area for a window let go with the mouse here, as in Windows: at a side a half, in a
    corner a quarter, at the top everything. (left, top, right, bottom) as shares, or None."""
    pos, w, h = area.mapFromGlobal(point), area.width(), area.height()
    if SIDE < pos.x() < w - SIDE:
        return WHOLE if pos.y() <= TOP else None
    left, up, down = pos.x() <= SIDE, pos.y() <= h * CORNER, pos.y() >= h * (1 - CORNER)
    return 0 if left else .5, .5 if down else 0, .5 if left else 1, .5 if up else 1


def placed(window, part):
    """The part in pixels; a window that needs more takes it from the part beside."""
    area, size = window.parentWidget().rect(), least(window)
    left, top, right, bottom = (round(share * side) for share, side in zip(part, (area.width(), area.height()) * 2))
    w, h = min(area.width(), max(right - left, size.width())), min(area.height(), max(bottom - top, size.height()))
    return QRect(left if part[0] == 0 else right - w, top if part[1] == 0 else bottom - h, w, h)


def snap(window, part, own):
    """Put the window in a part of the work area; `own` is the size and place it had before."""
    if part == WHOLE:
        window.filled = own
        return window.setGeometry(window.parentWidget().rect())
    rect = placed(window, part)
    window.filled, window.snapped = None, (part, own, rect)
    window.setGeometry(rect)


def settle(window):
    """The work area has another size: what fills it or a part of it follows."""
    own = held(window)
    if own:
        snap(window, WHOLE if window.filled else window.snapped[0], own)


def fill(window):
    """Fill the work area with this window, or give it back its size. Done by hand, because Qt's own
    maximized state makes every other window in the work area maximized too. `filled` holds the size to
    give back, and is set first: the content reads it when it gets its new size."""
    if window.filled:
        free(window, window.filled)
        window.move(within(window, window.pos()))  # the work area may be smaller now
    else:
        snap(window, WHOLE, held(window) or window.geometry())
        window.raise_()


def frameless(window, header):
    """An MDI window without its title bar: the header moves, minimizes, maximizes and closes it,
    its edges resize it. Minimized, it is only hidden; the shelf in the status bar shows its icon."""
    window.setWindowFlags(Qt.SubWindow | Qt.FramelessWindowHint)
    window.setStyleSheet('QMdiSubWindow{border:1px solid #3a3a3a}')  # without a title bar the edge still shows
    window.filled = window.snapped = None
    header.minimize.connect(window.hide)
    header.maximize.connect(lambda: fill(window))
    header.close.connect(window.close)
    window.resizer = EdgeResize(window)
    QApplication.instance().installEventFilter(window.resizer)  # sees the mouse over the window's content too
    window.show()


class NoWheel(QObject):
    """Lists and numbers in the column ignore the mouse wheel unless clicked first, so scrolling
    the column never changes a setting by accident."""
    def eventFilter(self, watched, event):
        if event.type() == QEvent.Wheel and (isinstance(watched, QComboBox) or not watched.hasFocus()):
            event.ignore()
            return True
        return False
