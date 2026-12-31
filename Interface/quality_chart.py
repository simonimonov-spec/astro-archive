"""The chart of the quality tool: one point per frame, joined by a line in the order of the X axis.

As in Beta 1.4: a green curve of the same values sorted, "!" over frames with a warning,
excluded frames as faint points (or hidden), colours by standard score, AI index or night,
the wheel zooms, a drag selects a group, a double click returns to 1:1, the right button
offers actions. New in Beta 2: the points are joined by a line, and the frame that is open
in the work area is ringed.
"""
from __future__ import annotations
import math, time
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget

NIGHT_COLOURS = ['#5aa9ff', '#f0b35a', '#c77dff', '#5fd39a', '#ff7a7a', '#e6e05a', '#7ad7f0', '#ff9ed2']


def score_colour(value):
    """Green at 100 %, yellow at 50 %, red at 0 %, grey when not measured (as Beta 1.4)."""
    if value is None or not math.isfinite(value):
        return QColor('#536171')
    v = max(0.0, min(100.0, value)) / 100
    a, b, t = ((QColor('#ef6262'), QColor('#f0c644'), v * 2) if v < .5 else (QColor('#f0c644'), QColor('#55db75'), v * 2 - 1))
    return QColor(int(a.red() + (b.red() - a.red()) * t), int(a.green() + (b.green() - a.green()) * t), int(a.blue() + (b.blue() - a.blue()) * t))


def hours(low, high):
    """Round moments between two (seconds), at most nine, as the clock of this computer shows them."""
    step = next((s for s in (60, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400) if (high - low) / s <= 9), None)
    if step is None:
        step = math.ceil((high - low) / 9 / 86400) * 86400
    shift = time.localtime(low).tm_gmtoff
    first = math.ceil((low + shift) / step) * step - shift
    return [(t, time.strftime('%H:%M' if step < 86400 else '%d.%m', time.localtime(t))) for t in range(int(first), int(high) + 1, step)]


class QualityChart(QWidget):
    clicked = Signal(str)         # a frame id
    opened = Signal(str)          # double click on a point
    selected = Signal(list)       # ids inside a dragged box
    menu = Signal(object, object)  # global position, the frame id under the mouse (or None)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows, self.compare = [], []    # compare: rows of a saved analysis drawn beside
        self.x, self.y = (lambda r: r.get('frameIndex')), (lambda r: r.get('fwhm'))
        self.x_label, self.y_label = 'Кадър', 'FWHM [px]'
        self.x_time = False  # the X axis is a moment in seconds: hours are written under it
        self.colour = lambda r: QColor('#5aa9ff')
        self.sorted, self.warnings, self.show_excluded = True, True, True
        self.chosen, self.current = set(), None
        self.window = None  # zoomed x range (low, high) or None for 1:1
        self._drag, self._box, self._points, self._reset = None, None, [], QRectF()
        self._base = None  # everything but the choice, drawn once: a film of a thousand frames moves only the ring
        self.setMinimumHeight(140)
        self.setMouseTracking(True)

    def update(self, *region):
        self._base = None
        super().update(*region)

    def ring(self, current, chosen):
        """Only the choice is another."""
        self.current, self.chosen = current, chosen
        super().update()

    # Data
    def set_rows(self, rows):
        self.rows = rows
        self.update()

    def visible(self):
        return [r for r in self.rows if self.show_excluded or r.get('decision') != 'excluded']

    def _values(self, rows):
        out = []
        for r in rows:
            x, y = self.x(r), self.y(r)
            if isinstance(x, (int, float)) and isinstance(y, (int, float)) and math.isfinite(x) and math.isfinite(y):
                out.append((float(x), float(y), r))
        return out

    def _ranges(self, values):
        xs = [v[0] for v in values] or [0, 1]
        ys = [v[1] for v in values] or [0, 1]
        low, high = self.window or (min(xs), max(xs))
        if high <= low:
            low, high = low - 1, high + 1
        y0, y1 = min(ys), max(ys)
        pad = (y1 - y0) * .08 or 1
        return low, high, y0 - pad, y1 + pad

    def zoom_text(self):
        values = self._values(self.visible())
        if not self.window or not values:
            return '1:1 · 100 %'
        xs = [v[0] for v in values]
        return f'{100 * (max(xs) - min(xs)) / max(1e-9, self.window[1] - self.window[0]):.0f} %'

    # Drawing
    def paintEvent(self, event):
        ratio = self.devicePixelRatioF()
        if self._base is None or self._base[0] != (self.size(), ratio):
            picture = QPixmap(self.size() * ratio)
            picture.setDevicePixelRatio(ratio)
            self._draw(picture)
            self._base = (self.size(), ratio), picture
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.drawPixmap(0, 0, self._base[1])
        p.setClipRect(self.plot().adjusted(-6, -6, 6, 6))
        for point, r in self._points if self.chosen else ():
            if r['id'] in self.chosen:
                p.setPen(QPen(QColor('#ffffff'), 1.5))
                p.setBrush(self._shade(r))
                p.drawEllipse(point, 3.6, 3.6)
        here = next((point for point, r in self._points if r['id'] == self.current), None)
        if here is not None:
            p.setPen(QPen(QColor('white'), 1.6))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(here, 8, 8)
        if self._box:
            p.setPen(QPen(QColor('#3584e4'), 1, Qt.DashLine))
            p.setBrush(QColor(53, 132, 228, 30))
            p.drawRect(self._box)
        p.end()

    def plot(self):
        return QRectF(46, 22, self.width() - 58, self.height() - 44)

    def _shade(self, r):
        colour = QColor(self.colour(r))
        if r.get('decision') == 'excluded':
            colour.setAlpha(80)
        return colour

    def _draw(self, picture):
        p = QPainter(picture)
        p.setFont(self.font())
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor('#191919'))
        plot = self.plot()
        values = self._values(self.visible())
        extra = self._values(self.compare)
        low, high, y0, y1 = self._ranges(values + extra)
        px = lambda x: plot.left() + plot.width() * (x - low) / (high - low)
        py = lambda y: plot.bottom() - plot.height() * (y - y0) / (y1 - y0)
        p.setPen(QPen(QColor('#333333'), 1))
        for i in range(5):
            y = plot.top() + plot.height() * i / 4
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
        p.setPen(QColor('#9a9a9a'))
        for i in range(5):
            v = y1 - (y1 - y0) * i / 4
            p.drawText(QRectF(0, plot.top() + plot.height() * i / 4 - 8, 42, 16), Qt.AlignRight | Qt.AlignVCenter, f'{v:.3g}'.replace('.', ','))
        p.drawText(QRectF(plot.left(), 2, plot.width(), 18), Qt.AlignLeft | Qt.AlignVCenter, f'{self.y_label} · {self.x_label}')
        # "1:1 · 100 %" is a small button in the corner: it returns the chart to its start.
        text = self.zoom_text()
        width = p.fontMetrics().horizontalAdvance(text) + 14
        self._reset = QRectF(plot.right() - width, 2, width, 18)
        p.setPen(QPen(QColor('#4a4a4a'), 1))
        p.setBrush(QColor('#2f2f2f') if self.window else Qt.NoBrush)
        p.drawRoundedRect(self._reset, 4, 4)
        p.setPen(QColor('#e4e4e4') if self.window else QColor('#9a9a9a'))
        p.drawText(self._reset, Qt.AlignCenter, text)
        if self.x_time and values:
            for moment, word in hours(low, high):
                p.drawText(QRectF(px(moment) - 30, plot.bottom() + 4, 60, 16), Qt.AlignHCenter, word)
        else:
            p.drawText(QRectF(plot.left(), plot.bottom() + 4, 60, 16), Qt.AlignLeft, f'{low:.4g}'.replace('.', ','))
            p.drawText(QRectF(plot.right() - 60, plot.bottom() + 4, 60, 16), Qt.AlignRight, f'{high:.4g}'.replace('.', ','))
        p.setClipRect(plot.adjusted(-6, -6, 6, 6))
        inside = [v for v in values if low <= v[0] <= high]
        if self.sorted and inside:  # the same values sorted, spread over the same width
            ys = sorted(v[1] for v in inside)
            path = QPainterPath()
            for i, y in enumerate(ys):
                point = QPointF(plot.left() + plot.width() * i / max(1, len(ys) - 1), py(y))
                path.moveTo(point) if i == 0 else path.lineTo(point)
            p.setPen(QPen(QColor(85, 219, 117, 150), 1))
            p.drawPath(path)
        for series, colour in ((extra, '#777777'), (inside, '#8aa0b8')):
            if len(series) > 1:  # points joined in the order of the X axis
                path = QPainterPath()
                for i, (x, y, _) in enumerate(sorted(series, key=lambda v: v[0])):
                    path.moveTo(px(x), py(y)) if i == 0 else path.lineTo(px(x), py(y))
                p.setPen(QPen(QColor(colour), 1.2))
                p.drawPath(path)
        for x, y, _ in extra:
            p.setPen(QPen(QColor('#9a9a9a'), 1))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(px(x), py(y)), 3, 3)
        self._points = []
        for x, y, r in inside:
            point = QPointF(px(x), py(y))
            self._points.append((point, r))
            p.setPen(Qt.NoPen)
            p.setBrush(self._shade(r))
            p.drawEllipse(point, 3.6, 3.6)
            if self.warnings and (r.get('warnings') or r.get('standardStatus') == 'review'):
                p.setPen(QColor('#e0b050'))
                p.drawText(QRectF(point.x() - 5, point.y() - 19, 10, 12), Qt.AlignCenter, '!')
        p.end()

    # Mouse
    def _hit(self, pos):
        best = min(self._points, key=lambda t: (t[0].x() - pos.x()) ** 2 + (t[0].y() - pos.y()) ** 2, default=None)
        if best and (best[0].x() - pos.x()) ** 2 + (best[0].y() - pos.y()) ** 2 <= 64:
            return best[1]
        return None

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self._reset.contains(event.position()):
            self.reset()
            return
        if event.button() == Qt.RightButton:
            hit = self._hit(event.position())
            self.menu.emit(event.globalPosition().toPoint(), hit['id'] if hit else None)
            return
        self._drag = event.position()

    def mouseMoveEvent(self, event):
        self.setCursor(Qt.PointingHandCursor if self._reset.contains(event.position()) else Qt.ArrowCursor)
        hit = self._hit(event.position())
        if hit:
            x, y = self.x(hit), self.y(hit)
            x = time.strftime('%H:%M:%S', time.localtime(x)) if self.x_time and x is not None else x
            self.setToolTip(f"№ {hit.get('frameIndex')} · {hit.get('name')}\n{(hit.get('meta') or {}).get('night') or ''}\n"
                            f"{self.x_label}: {x}\n{self.y_label}: {y}\n{hit.get('statusText') or ''}")
        else:
            self.setToolTip('')
        if self._drag is not None and (event.position() - self._drag).manhattanLength() > 4:
            self._box = QRectF(self._drag, event.position()).normalized()
            super().update()

    def mouseReleaseEvent(self, event):
        if self._box:
            ids = [r['id'] for point, r in self._points if self._box.contains(point)]
            self._box = None
            self.selected.emit(ids)
        elif self._drag is not None:
            hit = self._hit(event.position())
            if hit:
                self.clicked.emit(hit['id'])
        self._drag = None
        super().update()

    def mouseDoubleClickEvent(self, event):
        hit = self._hit(event.position())
        if hit:
            self.opened.emit(hit['id'])
        else:
            self.reset()

    def wheelEvent(self, event):
        values = self._values(self.visible())
        if not values:
            return
        low, high, _, _ = self._ranges(values)
        plot_left, plot_width = 46, max(1, self.width() - 58)
        at = low + (high - low) * min(1, max(0, (event.position().x() - plot_left) / plot_width))
        factor = 1 / 1.25 if event.angleDelta().y() > 0 else 1.25
        self.window = (at - (at - low) * factor, at + (high - at) * factor)
        xs = [v[0] for v in values]
        if self.window[1] - self.window[0] >= max(xs) - min(xs):
            self.window = None
        self.update()

    def reset(self):
        self.window = None
        self.update()

    def zoom_to(self, ids):
        xs = [v[0] for v in self._values(self.visible()) if v[2]['id'] in ids]
        if xs:
            pad = max(1.0, (max(xs) - min(xs)) * .1)
            self.window = (min(xs) - pad, max(xs) + pad)
            self.update()
