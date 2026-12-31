"""The menu of the ☐ button of a window in the work area: small pictures of the ways windows can share the area, the
snap layouts of Windows 11. A click on a part puts the window there."""
from __future__ import annotations
from PySide6.QtCore import QEvent, QPoint, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget
from Interface import theme
from Interface.frame import held, snap

A, B = 1 / 3, 2 / 3
LAYOUTS = (((0, 0, .5, 1), (.5, 0, 1, 1)),
           ((0, 0, B, 1), (B, 0, 1, 1)),
           ((0, 0, A, 1), (A, 0, B, 1), (B, 0, 1, 1)),
           ((0, 0, .5, 1), (.5, 0, 1, .5), (.5, .5, 1, 1)),
           ((0, 0, .5, .5), (.5, 0, 1, .5), (0, .5, .5, 1), (.5, .5, 1, 1)),
           ((0, 0, .25, 1), (.25, 0, .75, 1), (.75, 0, 1, 1)))  # the six of Windows 11, in its order; (left, top, right, bottom) as shares
NARROWEST = 320  # px: as wide as a tool; a layout with a narrower part is not offered
WIDE, HIGH, GAP, PAD = 98, 64, 12, 14  # one picture, between them and round them


class SnapLayouts(QWidget):
    """It takes no mouse grab, so the button under which it stands can still be clicked."""
    def __init__(self, window, button):
        main = button.window()
        super().__init__(main)
        self.setObjectName('snaplayouts')
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setMouseTracking(True)
        self.target, self.over = window, None
        room = window.parentWidget().width()
        offered = [layout for layout in LAYOUTS if layout is LAYOUTS[0] or min(p[2] - p[0] for p in layout) * room >= NARROWEST]
        columns = min(3, len(offered))
        self.zones = [(p, QRectF(PAD + n % columns * (WIDE + GAP) + p[0] * WIDE, PAD + n // columns * (HIGH + GAP) + p[1] * HIGH,
                                 (p[2] - p[0]) * WIDE, (p[3] - p[1]) * HIGH).adjusted(1.5, 1.5, -1.5, -1.5)) for n, layout in enumerate(offered) for p in layout]
        rows = -(-len(offered) // columns)
        self.resize(2 * PAD + columns * (WIDE + GAP) - GAP, 2 * PAD + rows * (HIGH + GAP) - GAP)
        at = button.mapTo(main, QPoint(button.width() // 2 - self.width() // 2, button.height() + 4))
        if at.y() + self.height() > main.height() - 8:  # no room below: over the button
            at.setY(at.y() - button.height() - 8 - self.height())
        self.move(max(8, min(at.x(), main.width() - 8 - self.width())), at.y())
        self.leaving = QTimer(self, singleShot=True, interval=300, timeout=self.close)  # time to come from the button
        button.installEventFilter(self)
        window.destroyed.connect(self.close)
        self.show()
        self.raise_()

    def eventFilter(self, button, event):
        if event.type() == QEvent.Enter:
            self.leaving.stop()
        elif event.type() == QEvent.Leave:
            self.leaving.start()
        elif event.type() == QEvent.MouseButtonPress:
            self.close()
        return False

    def enterEvent(self, event):
        self.leaving.stop()

    def leaveEvent(self, event):
        self.leaving.start()
        self._point(None)

    def mouseMoveEvent(self, event):
        self._point(next((n for n, (_, rect) in enumerate(self.zones) if rect.contains(event.position())), None))

    def _point(self, zone):
        if zone != self.over:
            self.over = zone
            self.update()

    def mouseReleaseEvent(self, event):
        if self.over is None or event.button() != Qt.LeftButton:
            return
        window, part = self.target, self.zones[self.over][0]
        self.close()
        snap(window, part, held(window) or window.geometry())
        window.mdiArea().setActiveSubWindow(window)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QColor(theme.ink('#4a4a4a')))
        p.setBrush(QColor(theme.ink('#2b2b2b')))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 8, 8)
        for n, (_, rect) in enumerate(self.zones):
            p.setPen(QColor(theme.ink(theme.ACCENT if n == self.over else '#6a6a6a')))
            p.setBrush(QColor(theme.ink(theme.ACCENT if n == self.over else '#3d3d3d')))
            p.drawRoundedRect(rect, 3, 3)
