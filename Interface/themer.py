"""Puts the chosen theme on every window, also on the ones opened later.

Each widget keeps the style sheet its code wrote (for the night sky); the themer swaps in the
recoloured one whenever a widget gets a new style sheet or is shown. In the red observing mode the
pictures can be tinted red too, so nothing white reaches the eyes at night.
"""
from __future__ import annotations
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QComboBox, QGraphicsEffect, QToolTip
from Interface import fields, theme

PICTURES = {'ImageView', 'CoverageMap', 'SkyView', 'GifView', 'QualityChart'}  # painted pictures: tinted red only on request


def restyle(widget):
    if widget.property('noTheme'):  # shows a real colour (a colour swatch): never recoloured
        return
    css = widget.styleSheet()
    if css and css == widget.property('themedStyle'):
        base = widget.property('baseStyle') or css
    else:
        base = css  # written by the code just now (or the first time seen)
        widget.setProperty('baseStyle', base)
    if not base:
        return
    themed = theme.recolour(base)
    widget.setProperty('themedStyle', themed)
    if themed != css:
        widget.setStyleSheet(themed)


class RedTint(QGraphicsEffect):
    """The picture in red only, as bright as it was: black stays black (a colourise filter lit it up)."""
    def draw(self, painter):
        import numpy as np
        pix = self.sourcePixmap(Qt.LogicalCoordinates)  # PySide returns only the pixmap
        if pix.isNull():
            return
        image = pix.toImage().convertToFormat(QImage.Format_RGB32)
        data = np.ndarray((image.height(), image.bytesPerLine() // 4, 4), np.uint8, image.bits())  # B, G, R, A
        light = (data[..., 2] * .299 + data[..., 1] * .587 + data[..., 0] * .114).astype(np.uint8)
        data[..., 2], data[..., 1], data[..., 0] = light, 0, 0
        painter.drawImage(self.sourceBoundingRect(Qt.LogicalCoordinates).topLeft(), image)


def tint(widget):
    if type(widget).__name__ not in PICTURES:
        return
    red = theme.current.get('themeId') == 'builtin.red' and theme.current.get('redImageTint')
    effect = widget.graphicsEffect()
    if red and not isinstance(effect, RedTint):
        widget.setGraphicsEffect(RedTint(widget))
    elif not red and isinstance(effect, RedTint):
        widget.setGraphicsEffect(None)


class Themer(QObject):
    def eventFilter(self, watched, event):
        if event.type() == QEvent.Paint and isinstance(watched, QComboBox):
            return fields.dotted(watched)
        if event.type() in (QEvent.MouseButtonPress, QEvent.KeyPress) and isinstance(watched, QComboBox):
            fields.open_list(watched)  # just before it can open
        if event.type() == QEvent.ToolTip and isinstance(watched, QComboBox) and not watched.toolTip():
            text = watched.currentText()
            if watched.fontMetrics().horizontalAdvance(text) > watched.width() - 30:  # it is cut in the field
                QToolTip.showText(event.globalPos(), text, watched)
                return True
        if event.type() in (QEvent.StyleChange, QEvent.Show) and watched.isWidgetType():
            try:
                restyle(watched)
                if event.type() == QEvent.Show:
                    tint(watched)
            except RuntimeError:  # the widget is being deleted
                pass
        return False


_themer = None


def install():
    """Watch every widget from now on (once)."""
    global _themer
    if _themer is None:
        qt = QApplication.instance()
        _themer = Themer(qt)
        qt.installEventFilter(_themer)


def apply(preferences):
    """Use these appearance settings now, for every window."""
    qt = QApplication.instance()
    theme.current = dict(preferences or {})
    theme.ANIMATE = (preferences or {}).get('animations', True) is not False
    style = theme.style()
    if qt.styleSheet() != style:  # setting it again repolishes every widget for nothing
        qt.setStyleSheet(style)
    install()
    from Interface import rail
    for widget in qt.allWidgets():
        if widget.property('glyph'):
            rail.redraw(widget)
        if widget.isVisible():  # hidden ones get the theme when they are shown
            restyle(widget)
            tint(widget)
