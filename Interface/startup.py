"""What stands in the place of a part that is not ready yet: still grey bars, nothing blinks or pulses.

Skeleton is the picture of the main window, shown while the program loads. Later builds a part
of the window when it is first opened."""
from __future__ import annotations
import json
from pathlib import Path
from PySide6.QtCore import QEventLoop, QPoint, QRect, QRectF, QSettings, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QVBoxLayout, QWidget
from Core.appearance import FIELDS, validate
from Interface import theme
from Interface.side_dock import WIDTH

GRIP = 8  # px along each edge where the mouse resizes the frameless window (wide enough to catch easily)
PLACES = {False: ('fullRect', QSize(1400, 860)), True: ('compactRect', QSize(900, 640))}  # by reduced mode


def fitted(rect, screen):
    """The same place, or one on `screen` when its monitor is gone."""
    if QGuiApplication.screenAt(rect.center()) is None:
        area = screen.availableGeometry()
        rect.setSize(rect.size().boundedTo(area.size()))
        rect.moveTo(max(area.left(), min(rect.x(), area.right() + 1 - rect.width())),
                    max(area.top(), min(rect.y(), area.bottom() + 1 - rect.height())))
    return rect


def last_place(store, compact, screen):
    """Where the window was last used in this mode; the first time, the middle of the screen."""
    key, size = PLACES[compact]
    rect = store.value(key)
    if rect is None:
        area = screen.availableGeometry()
        rect = QRect(QPoint(0, 0), size.boundedTo(area.size()))
        rect.moveCenter(area.center())
    return fitted(rect, screen)


def draw_bars(p, area):
    """Up to eight list rows, each fainter than the one above."""
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(theme.ink('#3a3a3a')))
    for n, part in enumerate((.62, .48, .7, .55, .4, .66, .52, .44)):
        if (n + 1) * 27 > area.height():
            break
        p.setOpacity(1 - n / 8)
        p.drawRoundedRect(QRectF(area.x(), area.y() + n * 27 + 9, area.width() * part, 9), 4, 4)
    p.setOpacity(1)


class Bars(QWidget):
    def paintEvent(self, event):
        draw_bars(QPainter(self), self.rect().adjusted(10, 2, -10, 0))


class Later(Bars):
    """A part of the window that `make` builds once the bars in its place have been seen."""
    def __init__(self, make):
        super().__init__()
        self.make, self.part = make, None
        QVBoxLayout(self).setContentsMargins(0, 0, 0, 0)

    def paintEvent(self, event):
        if self.part is None:
            super().paintEvent(event)
            QTimer.singleShot(0, self._build)

    def _build(self):
        if self.part is None:
            self.part = self.make()
            self.layout().addWidget(self.part)


class Skeleton(QWidget):
    """The main window without its contents, in its place and theme. `folder` holds the profile."""
    def __init__(self, folder):
        super().__init__(None, Qt.SplashScreen | Qt.FramelessWindowHint)  # not a QSplashScreen: that one waits a second at show()
        self.setAttribute(Qt.WA_TranslucentBackground)
        try:
            saved = json.loads((folder / 'profile.json').read_text(encoding='utf-8-sig'))['preferences']
            theme.current = validate({k: v for k, v in saved.items() if k in FIELDS})
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass  # a first start, or a damaged profile, for which the program asks later
        store = QSettings(QSettings.IniFormat, QSettings.UserScope, 'AstroArchive', 'Beta2')
        self.compact, self.side = store.value('compact', False, bool), int(store.value('sidePanelWidth', WIDTH))
        self.setGeometry(last_place(store, self.compact, self.screen()))
        self.show()
        QGuiApplication.processEvents(QEventLoop.ExcludeUserInputEvents)  # drawn now: the loading that follows holds this thread

    def paintEvent(self, event):
        window = self.rect().adjusted(GRIP, GRIP, -GRIP, -GRIP)
        top, status = QRect(window.topLeft(), QSize(window.width(), 45)), window.adjusted(0, window.height() - 32, 0, 0)
        body = window.adjusted(0, top.height(), 0, -status.height())
        side = body if self.compact else body.adjusted(body.width() - self.side, 0, 0, 0)
        p = QPainter(self)
        p.fillRect(body, theme.work())
        for part, colour in ((top, theme.BAR), (status, theme.BAR), (side, theme.PANEL)):
            p.fillRect(part, QColor(theme.ink(colour)))
        if not self.compact:  # the grey logo, where the work area draws it
            at = body.adjusted(0, 0, -side.width() - 5, 0).center()
            QSvgRenderer(str(Path(__file__).with_name('assets') / 'logo-mono.svg')).render(p, QRectF(at.x() - 48, at.y() - 60, 96, 96))
        draw_bars(p, side.adjusted(12, 110, -12, 0))
        p.setBrush(QColor(theme.ink(theme.BUTTON)))
        x = top.x() + 8
        for width in (37, 37, 37) if self.compact else (37, 37, 37, 110, 85, 121):  # the buttons on the left
            p.drawRoundedRect(QRectF(x, top.y() + 8, width, 29), 5, 5)
            x += width + 5
