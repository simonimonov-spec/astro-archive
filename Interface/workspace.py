"""The work area (as in PixInsight): only archive materials open here, each in its own window,
and the shelf with the minimized ones.

It always shows the grey logo and, now and then, one falling star crossing the field slowly,
behind any open windows (the owner asked for it). Nothing blinks or pulses.
"""
from __future__ import annotations
import math
import random
from pathlib import Path
from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QHBoxLayout, QListWidget, QListWidgetItem, QMdiArea, QToolButton, QWidget

ASSETS = Path(__file__).with_name('assets')


class Workspace(QMdiArea):
    def __init__(self, parent=None):
        super().__init__(parent)
        from Interface import theme
        self.setBackground(theme.work())
        self.picture = None  # the user's own, read by set_background
        self.logo = QSvgRenderer(str(ASSETS / 'logo-mono.svg'))
        self.star = None  # (start x, start y, progress 0..1)
        self.tick = QTimer(self, interval=33, timeout=self._move)
        self.next_star = QTimer(self, singleShot=True, timeout=self._launch)
        self.next_star.start(1500)
        self.subWindowActivated.connect(lambda *_: self.viewport().update())
        self.settled = QTimer(self, singleShot=True, interval=250, timeout=self._in_sight)  # once the side panel has slid

    def set_background(self, picture):
        """The work area's colour now, and `picture` (a data URL) if the user chose a picture for it."""
        from Interface import theme
        self.picture = None
        if theme.current.get('backgroundMode') == 'image':
            from PySide6.QtCore import QByteArray
            from PySide6.QtGui import QImage
            self.picture = QImage.fromData(QByteArray.fromBase64(str(picture).partition(',')[2].encode()))  # an empty one if it is damaged
        self.setBackground(theme.work())
        self.viewport().update()

    def empty(self):
        return not self.subWindowList()

    def resizeEvent(self, event):
        from Interface.frame import settle
        super().resizeEvent(event)
        for window in self.subWindowList():  # e.g. the archive panel was hidden: a full or a snapped window takes its place
            settle(window)
        self.settled.start()

    def _in_sight(self):
        """A smaller work area does not hide more than half of a window."""
        from Interface.frame import within
        for window in self.subWindowList():
            window.move(within(window, window.pos()))

    def _launch(self):
        if self.isVisible():  # also with windows open: the logo and the star stay behind them
            w, h = max(1, self.viewport().width()), max(1, self.viewport().height())
            self.star = (random.uniform(w * .35, w), random.uniform(0, h * .45), 0.0)
            self.tick.start()
        self.next_star.start(random.randint(4000, 9000))

    def _move(self):
        if not self.star:
            self.tick.stop()
            return
        x, y, t = self.star
        t += 0.02
        self.star = None if t >= 1 else (x, y, t)
        self.viewport().update()

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self.viewport())
        p.setRenderHint(QPainter.Antialiasing)
        r = self.viewport().rect()
        picture = self.picture
        if picture is not None and not picture.isNull():  # the user's picture fills the area, darkened so windows stay readable
            scale = max(r.width() / picture.width(), r.height() / picture.height())
            w, h = picture.width() * scale, picture.height() * scale
            p.drawImage(QRectF((r.width() - w) / 2, (r.height() - h) / 2, w, h), picture)
            p.fillRect(r, QColor(0, 0, 0, 110))
        size = 96
        self.logo.render(p, QRectF(r.center().x() - size / 2, r.center().y() - size / 2 - 12, size, size))
        p.setPen(QColor('#4a4a4a'))
        p.drawText(QRectF(0, r.center().y() + size / 2, r.width(), 24), Qt.AlignHCenter, 'ASTRO ARCHIVE')
        if self.star:
            x, y, t = self.star
            head = QPointF(x - 260 * t, y + 150 * t)
            tail = QPointF(head.x() + 70, head.y() - 40)
            fade = 1 - abs(t - .5) * 2  # in and out softly
            grad = QLinearGradient(tail, head)
            grad.setColorAt(0, QColor(207, 227, 255, 0))
            grad.setColorAt(1, QColor(207, 227, 255, int(220 * fade)))
            p.setPen(QPen(grad, 1.4))
            p.drawLine(tail, head)
        p.end()


class Shelf(QWidget):
    """The minimized windows of the work area, as in the Windows taskbar: one icon for each kind of
    window, with their number. One window opens at once; of several, a small picture of each is shown
    to choose from. It stands in the status bar, so it takes nothing from the work area."""
    PICTURE = QSize(190, 120)

    def __init__(self, workspace):
        super().__init__()
        self.workspace, self.offered = workspace, []
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(0, 0, 8, 0)
        self.row.setSpacing(2)
        self.choice = QListWidget(self)
        self.choice.setWindowFlags(Qt.Popup)
        self.choice.setViewMode(QListWidget.IconMode)
        self.choice.setMovement(QListWidget.Static)
        self.choice.setIconSize(self.PICTURE)
        self.choice.setGridSize(self.PICTURE + QSize(16, 34))
        self.choice.setTextElideMode(Qt.ElideMiddle)
        self.choice.setStyleSheet('QListWidget{background:#2b2b2b;border:1px solid #444;padding:4px 0 0 4px;activate-on-singleclick:1}')
        self.choice.itemActivated.connect(lambda item: self.open(self.offered[self.choice.row(item)]))

    def refresh(self):
        """An icon for each kind of window that is minimized now."""
        from Interface import icons
        while self.row.count():
            self.row.takeAt(0).widget().deleteLater()
        kinds = {}
        for window in self.workspace.subWindowList():
            if window.isHidden():
                kinds.setdefault(window.widget().header.name, []).append(window)
        for name, windows in kinds.items():
            b = QToolButton()
            b.setObjectName('flat')
            b.setIcon(windows[0].widget().header.icon)
            b.setIconSize(QSize(18, 18))
            if len(windows) > 1:
                b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
                b.setText(str(len(windows)))
            b.setToolTip('\n'.join(w.windowTitle() for w in windows))
            b.clicked.connect(lambda _, b=b, windows=windows: self.pick(b, windows))
            self.row.addWidget(b)

    def pick(self, button, windows):
        if len(windows) == 1:
            return self.open(windows[0])
        self.offered = windows
        self.choice.clear()
        for window in windows:
            content = window.widget()
            picture = QPixmap.fromImage(content.view.image) if content.header.name == 'Снимка' else content.grab()
            self.choice.addItem(QListWidgetItem(QIcon(picture.scaled(self.PICTURE * 2, Qt.KeepAspectRatio, Qt.SmoothTransformation)), window.windowTitle()))
        cell, columns = self.choice.gridSize(), min(4, len(windows))
        rows = min(4, math.ceil(len(windows) / columns))
        self.choice.resize(cell.width() * columns + 24, cell.height() * rows + 12)  # with room for the scroll bar
        at = button.mapToGlobal(QPoint(button.width() - self.choice.width(), -self.choice.height() - 6))
        self.choice.move(max(at.x(), self.screen().availableGeometry().left()), at.y())
        self.choice.show()

    def open(self, window):
        self.choice.hide()
        window.show()
        self.workspace.setActiveSubWindow(window)
        self.refresh()
