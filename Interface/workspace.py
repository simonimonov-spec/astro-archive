"""The work area (as in PixInsight): only archive materials open here, each in its own window.

It always shows the grey logo and, now and then, one falling star crossing the field slowly,
behind any open windows (the owner asked for it). Nothing blinks or pulses.
"""
from __future__ import annotations
import random
from pathlib import Path
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QMdiArea

ASSETS = Path(__file__).with_name('assets')


class Workspace(QMdiArea):
    def __init__(self, parent=None):
        super().__init__(parent)
        from Interface import theme
        self.setBackground(QColor(*theme.WORK))  # darker and 90 % opaque
        self.logo = QSvgRenderer(str(ASSETS / 'logo-mono.svg'))
        self.star = None  # (start x, start y, progress 0..1)
        self.tick = QTimer(self, interval=33, timeout=self._move)
        self.next_star = QTimer(self, singleShot=True, timeout=self._launch)
        self.next_star.start(1500)
        self.subWindowActivated.connect(lambda *_: self.viewport().update())

    def set_background(self, preferences, picture=None):
        """Settings → Облик: the work area's own colour or picture (the theme's dark one otherwise)."""
        from Interface import theme
        import base64
        from PySide6.QtGui import QImage
        mode = (preferences or {}).get('backgroundMode', 'theme')
        self.picture = None
        if mode == 'image' and picture and picture.startswith('data:image'):
            self.picture = QImage.fromData(base64.b64decode(picture.split(',', 1)[1]))
        colour = QColor((preferences or {}).get('backgroundColor') or '#0c111a') if mode == 'color' else QColor(*(theme.WORK[:3] if theme.current.get('themeId') == 'builtin.day' else theme.recolour_rgb(theme.WORK[:3])), theme.WORK[3])  # the day theme keeps the place for pictures dark
        self.setBackground(colour)
        self.viewport().update()

    def empty(self):
        return not self.subWindowList()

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
        picture = getattr(self, 'picture', None)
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
