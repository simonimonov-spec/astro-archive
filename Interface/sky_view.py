"""The solved picture of the „Plate solver“: the sky drawn over it, the wheel that brings it closer, and a press that asks
what stands at a place (chosen by the owner, 2026-12-31)."""
from __future__ import annotations
import base64
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget
from Interface import theme
from Interface.sky_card import Card, arc, hours, number
from Interface.translate import tr

MOST = 16.   # screen pixels for one pixel of the file, at the closest
BLUE, GREY = '#74c1ff', '#9a9a9a'


class SkyView(QWidget):
    """The wheel brings the picture closer, dragging moves it, a double click shows it whole again. A press on it is told
    with ``pressed``; the answer comes with ``show_answer`` and stands in a card beside the place."""
    pressed = Signal(float, float, float)   # the place and how far around it to look, in pixels of the file
    closer = Signal()                       # the preview is too small for this zoom

    def __init__(self):
        super().__init__()
        self.image, self.result, self.message = None, None, 'Натисни „Реши“. Нужен е интернет: звездите идват от каталога Gaia.'
        self.grid = self.lines = self.names = True
        self.zoom, self.middle = None, QPointF()     # no zoom: the whole picture; else screen pixels for a pixel, and what is in the middle
        self.full = self.pixels = self.drag = None   # the picture with all its pixels, once it is read
        self.place = self.answer = self.card = None
        self.faint = 1.
        self.fading = QTimer(self, interval=30, timeout=self._fade)
        self.setMinimumSize(300, 220)

    def show_result(self, result, message=''):
        if result is not None and result is self.result:   # another file of the list was solved
            return
        self.result, self.message = result, message
        self.image, self.full, self.zoom, self.drag = None, None, None, None
        self.forget()
        if result and str(result.get('image', '')).startswith('data:image'):
            self.image = QImage.fromData(base64.b64decode(result['image'].split(',', 1)[1]), 'PNG')
        self.setCursor(Qt.CrossCursor if self._shown() else Qt.ArrowCursor)
        self.update()

    def _shown(self):
        return bool(self.result) and self.image is not None and not self.image.isNull()

    # Where things are
    def _box(self):
        """(where the whole picture stands in the widget, the screen pixels of one of its pixels, the same when it is whole)."""
        width, height = self.result['size']
        whole = min(self.width() / width, self.height() / height)
        scale = max(whole, self.zoom or 0)
        middle = [length / 2 if length * scale <= room else min(max(place, room / 2 / scale), length - room / 2 / scale)   # no empty band
                  for place, length, room in ((self.middle.x(), width, self.width()), (self.middle.y(), height, self.height()))]
        self.middle = QPointF(*middle)
        return QRectF(self.width() / 2 - middle[0] * scale, self.height() / 2 - middle[1] * scale, width * scale, height * scale), scale, whole

    def _at(self, x, y):
        """The screen place of the middle of a pixel."""
        box, scale, _ = self._box()
        return QPointF(box.left() + (x + .5) * scale, box.top() + (y + .5) * scale)

    def _moved(self):
        if self.card:
            place = self.place   # a trail or a galaxy may be long: its card stays where it was pressed
            if self.answer['kind'] not in ('trail', 'extended', None):
                place = self.answer['x'], self.answer['y']
            point = self._at(*place)
            self.card.beside(point.x(), point.y(), self.geometry())
        self.update()

    # The hand
    def wheelEvent(self, event):
        turn = event.angleDelta().y()
        if not self._shown() or not turn:
            return
        box, scale, whole = self._box()
        zoom, at = min(max(MOST, whole), scale * 1.25 ** (turn / 120)), event.position()
        spot = (at - box.topLeft()) / scale
        self.zoom = zoom if zoom > whole * 1.001 else None
        self.middle = spot - (at - QPointF(self.width() / 2, self.height() / 2)) / zoom
        if self.zoom and self.full is None and self.image.width() < self.result['size'][0]:
            self.closer.emit()
        self._moved()

    def mousePressEvent(self, event):
        if self._shown() and event.button() == Qt.LeftButton:
            self.drag = event.position(), QPointF(self.middle), False

    def mouseMoveEvent(self, event):
        if self.drag:
            start, middle, moving = self.drag
            way = event.position() - start
            if moving or way.manhattanLength() > 4:
                self.drag = start, middle, True
                self.middle = middle - way / self._box()[1]
                self._moved()

    def mouseReleaseEvent(self, event):
        drag, self.drag = self.drag, None
        if not drag or drag[2] or event.button() != Qt.LeftButton:
            return
        box, scale, _ = self._box()
        spot, (width, height) = (event.position() - box.topLeft()) / scale, self.result['size']
        self.forget()
        if 0 <= spot.x() < width and 0 <= spot.y() < height:
            self.place = spot.x() - .5, spot.y() - .5
            self.pressed.emit(*self.place, max(6., 7 / scale))
        self.update()

    def mouseDoubleClickEvent(self, event):
        self.zoom, self.drag = None, None
        self._moved()

    def resizeEvent(self, event):
        if self._shown():
            self._moved()

    # The answer
    def forget(self):
        """Without a place, an answer and a card."""
        self.fading.stop()
        self.place = self.answer = None
        self._drop()
        self.update()

    def _drop(self):
        if self.card:
            self.card.hide()
            self.card.deleteLater()
            self.card = None

    def show_answer(self, answer):
        self._drop()
        self.answer = answer
        if answer['kind'] or answer.get('error'):
            self.card = Card(self.parentWidget(), answer, self.result['wcs']['scale'])   # over the picture, not in it: the red theme tints pictures
            self.card.closed.connect(self.forget)
            self.card.show()
        elif not answer['waiting']:   # nothing is there: the ring goes away
            self.faint = 1.
            self.fading.start()
        self._moved()

    def _fade(self):
        self.faint -= .08
        if self.faint <= 0 or not theme.ANIMATE:
            self.forget()
        self.update()

    # The picture
    def sharpen(self, result, pixels):
        """All pixels of the file (rows × columns, and 3 for a colour), when its picture is still shown."""
        if result is self.result:
            kind = QImage.Format_Grayscale8 if pixels.ndim == 2 else QImage.Format_RGB888
            self.pixels = pixels   # QImage only looks at them
            self.full = QImage(pixels.data, pixels.shape[1], pixels.shape[0], pixels.strides[0], kind)
            self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor('#0d0f14'))
        r = self.result
        if not self._shown():
            p.setPen(QColor(GREY))
            p.drawText(self.rect().adjusted(20, 20, -20, -20), Qt.AlignCenter | Qt.TextWordWrap, tr(self.message))
            p.end()
            return
        width, height = r['size']
        box, scale, whole = self._box()
        seen = box.intersected(QRectF(self.rect()))   # the part of the picture in the window
        if self.zoom:
            image = self.full or self.image
            p.setRenderHint(QPainter.SmoothPixmapTransform, scale < 2)
            part = QRectF((seen.left() - box.left()) / box.width() * image.width(), (seen.top() - box.top()) / box.height() * image.height(),
                          seen.width() / box.width() * image.width(), seen.height() / box.height() * image.height())
            p.drawImage(seen, image, part)
        else:
            p.drawImage(box, self.image)
        p.setClipRect(seen)
        at = lambda x, y: QPointF(box.left() + (x + .5) * scale, box.top() + (y + .5) * scale)
        unit = height / 42 * whole   # the signs and the names keep their size when the picture comes closer
        size = max(10.0, unit)
        font = QFont(p.font())
        font.setPixelSize(int(size))
        p.setFont(font)

        def pieces(points, pen):
            path, start = QPainterPath(), True
            for point in points:
                if point is None:
                    start = True
                    continue
                path.moveTo(at(*point)) if start else path.lineTo(at(*point))
                start = False
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)

        taken = []  # names already written: one that would cover another is left out

        def label(x, y, text, colour, gap=0.0, lower=0.0):
            point = at(x, y)
            gap, foot = gap * unit, point.y() + lower * unit
            metrics = p.fontMetrics()
            advance = metrics.horizontalAdvance(text)
            left = point.x() + gap
            if left + advance > seen.right():  # it would run off the picture: the name goes to the left of its point
                left = point.x() - gap - advance
            place = QRectF(left, foot - metrics.ascent(), advance, metrics.height())
            if any(place.intersects(other) for other in taken):
                return False
            taken.append(place)
            p.setPen(QColor(colour))
            p.drawText(QPointF(left, foot), text)
            return True

        overlay = r.get('overlay') or {}
        if self.grid:
            near = QRectF((seen.left() - box.left()) / scale, (seen.top() - box.top()) / scale, seen.width() / scale, seen.height() / scale)
            for line in overlay.get('grid', []):
                pieces(line['points'], QPen(QColor(120, 170, 255, 110), 1))
                inside = [q for q in line['points'] if q and near.left() <= q[0] <= near.right() and near.top() <= q[1] <= near.bottom()]
                if inside:  # declination named at the left edge, right ascension at the bottom
                    x, y = max(inside, key=lambda q: q[1]) if line['kind'] == 'ra' else min(inside, key=lambda q: q[0])
                    text = hours(line['value'])[:7] if line['kind'] == 'ra' else arc(line['value'], False)
                    label(x, y, text, '#8fb4ff', .3, -.4)
        if self.lines:
            for line in overlay.get('lines', []):
                pieces(line, QPen(QColor(240, 179, 90, 150), 1.2))
        for item in overlay.get('labels', []):
            kind = item['kind']
            if (kind == 'constellation' and not self.lines) or (kind != 'constellation' and not self.names):
                continue
            point = at(item['x'], item['y'])
            if self.zoom and not seen.contains(point):
                continue
            name = f"{item['name']} · {item['alt']}" if kind == 'object' and item.get('alt') and item['alt'] != item['name'] else item['name']
            colour = {'constellation': '#f0c98a', 'star': '#e6e6e6', 'object': '#f0b35a'}[kind]
            if not label(item['x'], item['y'], name, colour, 0 if kind == 'constellation' else 1.4, .35):
                continue  # the same object under another name (M16 and M 16) is drawn once
            if kind == 'object':
                p.setPen(QPen(QColor('#f0b35a'), 1.2))
                p.drawEllipse(point, size * 1.2, size * 1.2)
            elif kind == 'star':
                p.setPen(QPen(QColor('#e6e6e6'), 1))
                p.drawEllipse(point, size * .5, size * .5)
        self._mark(p, at, scale)
        p.setClipping(False)
        self._badge(p, scale / whole if self.zoom else 0)
        p.end()

    def _mark(self, p, at, scale):
        """A grey ring at the pressed place while it is asked, a blue one round what was found; two dashed lines along a trail."""
        if not self.place:
            return
        found = self.answer if self.answer and self.answer['kind'] else None
        p.setBrush(Qt.NoBrush)
        if found is None:
            colour = QColor(GREY)
            colour.setAlphaF(max(0., self.faint) if self.fading.isActive() else 1.)
            p.setPen(QPen(colour, 1.2))
            p.drawEllipse(at(*self.place), 9., 9.)
        elif found['kind'] == 'trail':
            line = found['line']
            a, b = at(line['x1'], line['y1']), at(line['x2'], line['y2'])
            way = b - a
            length = max(1e-6, (way.x() ** 2 + way.y() ** 2) ** .5)
            side = QPointF(-way.y(), way.x()) / length * max(7., line['width'] * scale)
            p.setPen(QPen(QColor(BLUE), 1.6, Qt.DashLine))
            p.drawLine(a + side, b + side)
            p.drawLine(a - side, b - side)
        else:
            wide = (found.get('measured') or {}).get('fwhm') or 3
            p.setPen(QPen(QColor(BLUE), 1.6))
            p.drawEllipse(at(found['x'], found['y']), *[max(9., wide * 1.8 * scale)] * 2)

    def _badge(self, p, times):
        """How close the picture is, at its lower left corner."""
        words = f'× {number(times)}' if times else tr('цялата снимка')
        font = QFont(self.font())
        p.setFont(font)
        box = QRectF(8, self.height() - 30, p.fontMetrics().horizontalAdvance(words) + 18, 22)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(30, 30, 30, 204))
        p.drawRoundedRect(box, 6, 6)
        p.setPen(QColor('#c9c9c9'))
        p.drawText(box, Qt.AlignCenter, words)
