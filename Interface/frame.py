"""The frame of a work-area window without the system title bar (tools and images share it)."""
from __future__ import annotations
from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QToolButton, QWidget


class ToolHeader(QWidget):
    """A window's own slim top row, in place of the system title bar: its icon, an optional name and
    extra buttons, and the window buttons. Dragging it moves the window in the work area; a double
    click fills the work area."""
    minimize, maximize, close = Signal(), Signal(), Signal()

    def __init__(self, name, title='', extras=(), icon_colour=None):
        super().__init__()
        from Interface import icons
        self.setObjectName('toolheader')
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet('QWidget#toolheader{background:#262626;border-bottom:1px solid #333}'
                           'QLabel#headname{color:#cfcfcf}')
        self.setCursor(Qt.SizeAllCursor)
        self.setToolTip((title or name) + ' · влачи, за да преместиш прозореца')
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 3, 4, 3)
        row.setSpacing(4)
        icon = QLabel()
        icon.setPixmap((icons.tool_icon(name, 16, icon_colour) if icon_colour else icons.tool_icon(name, 18)).pixmap(18, 18))
        row.addWidget(icon)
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
        self._start = None

    def _holder(self):
        holder = self.parentWidget()
        while holder is not None and not holder.inherits('QMdiSubWindow'):
            holder = holder.parentWidget()
        return holder

    def mousePressEvent(self, event):
        holder = self._holder()
        if holder is not None and event.button() == Qt.LeftButton:
            self._start = (event.globalPosition().toPoint(), holder.pos())

    def mouseMoveEvent(self, event):
        holder = self._holder()
        if self._start and holder is not None and not holder.isMaximized():
            if getattr(holder, 'filled', None):
                return  # a window that fills the work area stays put; ☐ gives it back its size
            start, pos = self._start
            holder.move(pos + event.globalPosition().toPoint() - start)

    def mouseReleaseEvent(self, event):
        self._start = None

    def mouseDoubleClickEvent(self, event):
        self.maximize.emit()


class EdgeResize(QObject):
    """A window without a title bar is resized from its edges and corners. The grab zone is 8 px wide
    and lies over the window's own content, so the thin visible border need not be hit exactly."""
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
        from PySide6.QtWidgets import QApplication, QWidget
        under = QApplication.widgetAt(global_pos) or (watched if isinstance(watched, QWidget) else None)
        return under is not None and (under is self.window or self.window.isAncestorOf(under))

    def _cursor(self, shape):
        from PySide6.QtWidgets import QApplication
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
            if not self.window.isVisible() or getattr(self.window, 'filled', None) or self.window.isMinimized():
                self._cursor(None)
                return False
        except RuntimeError:  # the window was closed
            return False
        point = event.globalPosition().toPoint()
        if self.start:
            if t == QEvent.MouseMove:
                e, origin, g = self.start
                d = point - origin
                left, top, right, bottom = g.left(), g.top(), g.right(), g.bottom()
                least = max(260, self.window.minimumSizeHint().width())  # a tool with no data yet is only its left column
                if e & 1: left = min(left + d.x(), right - least)
                if e & 2: right = max(right + d.x(), left + least)
                if e & 4: top = min(top + d.y(), bottom - 200)
                if e & 8: bottom = max(bottom + d.y(), top + 200)
                self.window.setGeometry(left, top, right - left + 1, bottom - top + 1)
            elif t == QEvent.MouseButtonRelease:
                self.start = None
                self._cursor(None)
            return True
        e = self.edges(self.window.mapFromGlobal(point)) if self._mine(point, watched) else 0
        if t == QEvent.MouseMove:
            self._cursor({1: Qt.SizeHorCursor, 2: Qt.SizeHorCursor, 4: Qt.SizeVerCursor, 8: Qt.SizeVerCursor,
                          5: Qt.SizeFDiagCursor, 10: Qt.SizeFDiagCursor, 6: Qt.SizeBDiagCursor, 9: Qt.SizeBDiagCursor}.get(e))
        elif t == QEvent.MouseButtonPress and event.button() == Qt.LeftButton and e:
            self.start = (e, point, self.window.geometry())
            return True
        return False


def fill(window):
    """Fill the work area with this window, or give it back its size. Done by hand, because Qt's own
    maximized state makes every other window in the work area maximized too."""
    area = window.parentWidget()
    if getattr(window, 'filled', None):
        window.setGeometry(window.filled)
        window.filled = None
    elif area is not None:
        window.filled = window.geometry()
        window.setGeometry(area.rect())
        window.raise_()


def frameless(window, header, icon):
    """An MDI window without its title bar: the header moves, minimizes, maximizes and closes it,
    its edges resize it. Minimized, it gets its title bar back with its icon."""
    window.setWindowIcon(icon)
    window.setWindowFlags(Qt.SubWindow | Qt.FramelessWindowHint)
    window.setStyleSheet('QMdiSubWindow{border:1px solid #3a3a3a}')  # without a title bar the edge still shows
    def minimize():
        window.setWindowFlags(Qt.SubWindow)  # a minimized window needs its little title bar to be found again
        window.showMinimized()
    window.filled = None
    def maximize():
        fill(window)
    def state(old, new):
        if not new & Qt.WindowMinimized and old & Qt.WindowMinimized:
            window.setWindowFlags(Qt.SubWindow | Qt.FramelessWindowHint)
            window.show()
    header.minimize.connect(minimize)
    header.maximize.connect(maximize)
    header.close.connect(window.close)
    window.windowStateChanged.connect(state)
    from PySide6.QtWidgets import QApplication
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
