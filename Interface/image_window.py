"""An archive image in the work area, with small borderless coloured buttons on its right.

Laid out as in PixInsight (chosen variant 2): the frame's data sit in a small see-through
box at the top left of the picture, the histogram in another at the bottom left, and the
zoom is shown in the window title.

Buttons: histogram (hidden until pressed), link view (same zoom and place as the other
linked windows), same stretch (taken from the first window pressed; its button is
filled to show it is the source), fit, and auto/linear stretch. Wheel zooms, drag moves.
"""
from __future__ import annotations
import math
from pathlib import Path
import numpy as np
from PySide6.QtCore import QEasingCurve, QPoint, QPointF, QPropertyAnimation, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QTransform
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QSpinBox, QFormLayout, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton,
                               QApplication, QToolButton, QVBoxLayout, QWidget)
from Backend.Fits.images import pixels
from Backend.Imaging.display import reduced, stretch
from Core.imaging_native import histogram, to_bytes
from Interface import theme
from Interface.frame import OVER, ToolHeader

EDGE = 2400  # longest side kept for the screen; the file itself is never changed


def load(path, edge=EDGE):
    """Linear pixels reduced for the screen (debayered when the header says so), the header,
    and how many file pixels one screen pixel stands for."""
    data, header, _ = pixels(path)
    step = max(1, math.ceil(max(data.shape[:2]) / edge)) if edge else 1
    return reduced(data, header, step), header, step


def frame_info(header):
    """Object, filter, exposure and night, for the box on the picture."""
    def get(*keys):
        for k in keys:
            try:
                value = header.get(k)
            except Exception:
                value = None
            if value not in (None, ''):
                return value
        return None
    rows = [('Обект', get('OBJECT')), ('Филтър', get('FILTER', 'FILTNAME'))]
    exposure = get('EXPTIME', 'EXPOSURE')
    try:
        rows.append(('Експ.', f'{float(exposure):g} s' if exposure is not None else None))
    except ValueError:
        rows.append(('Експ.', str(exposure)))
    date = get('DATE-OBS', 'DATE')
    rows.append(('Нощ', str(date)[:10] if date else None))
    return [(k, str(v)) for k, v in rows if v not in (None, '')]


def overlay_box(p, box):
    p.setPen(QPen(QColor('#3a3a3a'), 1))
    p.setBrush(QColor(20, 20, 20, 200))
    p.drawRoundedRect(box, 6, 6)


def to_qimage(values):
    """0..1 floats -> 8-bit QImage (grey or RGB); Imaging.dll makes the bytes."""
    raw = to_bytes(values if values.ndim == 2 else values[..., :3])
    if raw.ndim == 2:
        return QImage(raw.data, raw.shape[1], raw.shape[0], raw.strides[0], QImage.Format_Grayscale8).copy()
    return QImage(raw.data, raw.shape[1], raw.shape[0], raw.strides[0], QImage.Format_RGB888).copy()


class ImageView(QWidget):
    viewChanged = Signal()
    resized = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.image, self.zoom, self.center, self.fitting = QImage(), 1.0, QPointF(0, 0), True
        self.histogram, self.show_histogram, self._drag = None, False, None
        self.info, self.caption, self.marks, self.show_info = [], '', (), True  # frame data; stretch name; black/white in 0..1 of the histogram
        self.base, self.turns = QImage(), 0  # the picture as read, and quarter turns to the right
        self.smooth, self.grid, self.cross = True, False, False
        self.filling = False  # fitted so that no empty band is left (the rest is dragged into view)
        self.top = self.bottom = 0  # how much the window's own rows cover (the full window lets them float)
        self.setMinimumSize(160, 120)

    def set_image(self, image, histogram):
        self.base, self.histogram = image, histogram
        self.image = image.transformed(QTransform().rotate(90 * self.turns)) if self.turns else image
        self.halves = [self.image]
        if self.fitting:
            self.fit()
        self.update()

    def rotate(self, step):
        """Turn the picture by a quarter, left (-1) or right (1); only the view turns."""
        self.turns = (self.turns + step) % 4
        self.fitting = True
        self.set_image(self.base, self.histogram)
        self.viewChanged.emit()

    def fit(self):
        if self.image.isNull():
            return
        self.zoom = self.fit_zoom(self.filling)
        self.center, self.fitting = QPointF(self.image.width() / 2, self.image.height() / 2), True
        self.update()
        self.viewChanged.emit()

    def toggle(self):
        """The whole picture, then the picture without empty bands, and back."""
        self.filling = self.fitting and not self.filling
        self.fit()

    def view(self):
        """Zoom and centre relative to the picture size, so different files can follow it."""
        w, h = max(1, self.image.width()), max(1, self.image.height())
        return dict(zoom=self.zoom * w, cx=self.center.x() / w, cy=self.center.y() / h)

    def apply_view(self, value):
        w, h = max(1, self.image.width()), max(1, self.image.height())
        self.zoom, self.center, self.fitting = value['zoom'] / w, QPointF(value['cx'] * w, value['cy'] * h), False
        self.update()

    def resizeEvent(self, event):
        if self.fitting:
            self.fit()
        self.resized.emit()

    def fit_zoom(self, filling=False):
        if self.image.isNull():
            return 1.0
        return (max if filling else min)(self.width() / self.image.width(), self.height() / self.image.height())

    def wheelEvent(self, event):
        """The wheel zooms inside the window and never changes its size."""
        if event.angleDelta().y() < 0 and self.zoom / 1.15 <= self.fit_zoom():
            self.filling = False
            self.fit()  # never smaller than the whole picture in the window
            return
        self.zoom *= 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
        self.fitting = False
        self.update()
        self.viewChanged.emit()

    def mousePressEvent(self, event):
        self._drag = (event.position(), QPointF(self.center))

    def mouseMoveEvent(self, event):
        if self._drag:
            start, center = self._drag
            self.center = center - (event.position() - start) / self.zoom
            self.fitting = False
            self.update()
            self.viewChanged.emit()

    def mouseReleaseEvent(self, event):
        self._drag = None

    def mouseDoubleClickEvent(self, event):
        self.toggle()

    def _shown(self):
        """The picture, halved as long as the screen shows at most every second pixel of it: drawing it
        smaller than half would leave pixels out."""
        level = 0
        while self.smooth and self.zoom * self.devicePixelRatioF() * 2 ** (level + 1) <= 1 and min(self.halves[level].width(), self.halves[level].height()) > 1:
            level += 1
            if level == len(self.halves):
                last = self.halves[-1]
                self.halves.append(last.scaled(last.width() // 2, last.height() // 2, Qt.IgnoreAspectRatio, Qt.SmoothTransformation))
        return self.halves[level]

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor('#050608'))
        if not self.image.isNull():
            p.setRenderHint(QPainter.SmoothPixmapTransform, self.smooth and self.zoom < 2)
            size = QPointF(self.image.width(), self.image.height()) * self.zoom
            top_left = QPointF(self.width() / 2, self.height() / 2) - self.center * self.zoom
            p.drawImage(QRectF(top_left.x(), top_left.y(), size.x(), size.y()), self._shown())
            if self.grid and self.zoom >= 8:  # pixel grid, only when pixels are large enough to see
                p.setPen(QPen(QColor(255, 255, 255, 40), 1))
                x0 = max(0, int(-top_left.x() / self.zoom))
                x1 = min(self.image.width(), int((self.width() - top_left.x()) / self.zoom) + 1)
                y0 = max(0, int(-top_left.y() / self.zoom))
                y1 = min(self.image.height(), int((self.height() - top_left.y()) / self.zoom) + 1)
                for x in range(x0, x1 + 1):
                    p.drawLine(QPointF(top_left.x() + x * self.zoom, 0), QPointF(top_left.x() + x * self.zoom, self.height()))
                for y in range(y0, y1 + 1):
                    p.drawLine(QPointF(0, top_left.y() + y * self.zoom), QPointF(self.width(), top_left.y() + y * self.zoom))
        if self.cross:
            p.setPen(QPen(QColor(240, 179, 90, 160), 1))
            p.drawLine(QPointF(self.width() / 2, 0), QPointF(self.width() / 2, self.height()))
            p.drawLine(QPointF(0, self.height() / 2), QPointF(self.width(), self.height() / 2))
        p.setRenderHint(QPainter.Antialiasing)
        if self.info and self.show_info:
            width = max(p.fontMetrics().horizontalAdvance(v) for _, v in self.info)
            box = QRectF(8, self.top + 8, 68 + width + 10, 10 + 17 * len(self.info))
            overlay_box(p, box)
            for i, (key, value) in enumerate(self.info):
                y = box.top() + 5 + 17 * i
                p.setPen(QColor(theme.MUTED))
                p.drawText(QRectF(box.left() + 8, y, 60, 17), Qt.AlignVCenter, key)
                p.setPen(QColor(theme.TEXT))
                p.drawText(QRectF(box.left() + 68, y, width + 4, 17), Qt.AlignVCenter, value)
        if self.show_histogram and self.histogram is not None:
            box = QRectF(8, self.height() - self.bottom - 92, min(260, self.width() - 16), 84)
            overlay_box(p, box)
            plot = QRectF(box.left() + 8, box.top() + 8, box.width() - 16, box.height() - 34)
            peak = max(1.0, float(np.log1p(self.histogram).max()))
            p.setPen(QPen(QColor(theme.HIST), 1))
            n = len(self.histogram)
            for i, v in enumerate(self.histogram):
                x = plot.left() + plot.width() * i / max(1, n - 1)
                p.drawLine(QPointF(x, plot.bottom()), QPointF(x, plot.bottom() - plot.height() * math.log1p(v) / peak))
            p.setPen(QPen(QColor('#9a9a9a'), 1))
            for m in self.marks:
                x = plot.left() + plot.width() * min(1, max(0, m))
                p.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            p.setPen(QColor(theme.MUTED))
            p.drawText(QRectF(plot.left(), plot.bottom() + 4, plot.width(), 18), Qt.AlignLeft | Qt.AlignVCenter, self.caption)
        p.end()


# Line icons of the side strip (style A: grey, blue with a soft tint when on).
STRIP_ICONS = dict(
    info='<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/>',
    hist='<path d="M5 19v-3M9 19v-8M13 19v-11M17 19v-6M3 19h18"/>',
    link='<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
    stretch='<circle cx="12" cy="12" r="9"/><path d="M12 3a9 9 0 0 0 0 18z" fill="{c}"/>',
    copy='<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3"/>',
    gear='<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M4.2 4.2l2.1 2.1M17.7 17.7l2.1 2.1M2 12h3M19 12h3M4.2 19.8l2.1-2.1M17.7 6.3l2.1-2.1"/>',
    trash='<path d="M4 7h16M10 11v6M14 11v6M5 7l1 13h12l1-13M9 7V4h6v3"/>',
    size='<path d="M4 9V5a1 1 0 0 1 1-1h4M20 9V5a1 1 0 0 0-1-1h-4M4 15v4a1 1 0 0 0 1 1h4M20 15v4a1 1 0 0 1-1 1h-4"/><rect x="8" y="8" width="8" height="8" rx="1"/>',
    tiles='<rect x="3" y="3" width="5" height="5" rx="1"/><rect x="9.5" y="3" width="5" height="5" rx="1"/><rect x="16" y="3" width="5" height="5" rx="1"/><rect x="3" y="9.5" width="5" height="5" rx="1"/><rect x="9.5" y="9.5" width="5" height="5" rx="1"/><rect x="16" y="9.5" width="5" height="5" rx="1"/><rect x="3" y="16" width="5" height="5" rx="1"/><rect x="9.5" y="16" width="5" height="5" rx="1"/><rect x="16" y="16" width="5" height="5" rx="1"/>',
    left='<path d="M4 4v6h6"/><path d="M4.5 10A8 8 0 1 1 6 17"/>',
    right='<path d="M20 4v6h-6"/><path d="M19.5 10A8 8 0 1 0 18 17"/>',
    plugin='<path d="M9 4h4v2a2 2 0 1 0 4 0V4h3v6h-2a2 2 0 1 0 0 4h2v6h-6v-2a2 2 0 1 0-4 0v2H4v-6h2a2 2 0 1 0 0-4H4V4z"/>',
)


def strip_icon(name, colour, size=16):
    from PySide6.QtCore import QByteArray
    from PySide6.QtGui import QIcon, QPixmap
    from PySide6.QtSvg import QSvgRenderer
    colour = theme.ink(colour)
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{colour}" stroke-width="1.7" '
           f'stroke-linecap="round" stroke-linejoin="round">{STRIP_ICONS[name].format(c=colour)}</svg>')
    pix = QPixmap(size * 2, size * 2)
    pix.setDevicePixelRatio(2)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    QSvgRenderer(QByteArray(svg.encode())).render(p, QRectF(0, 0, size, size))
    p.end()
    return QIcon(pix)


class StripButton(QToolButton):
    """Style A: a grey line icon; when on, blue with a soft blue tint. The stretch source is filled stronger."""
    def __init__(self, icon, tip, colour=None, checkable=True, danger=False):
        super().__init__()
        self.setObjectName('strip')
        self.name, self.danger, self.source = icon, danger, False
        self.setToolTip(tip)
        self.setCheckable(checkable)
        self.setFixedSize(26, 26)
        self.setIconSize(QSize(16, 16))
        self.toggled.connect(lambda _: self.refresh())
        self.refresh()

    def refresh(self):
        on = self.isChecked()
        colour = '#e07a7a' if self.danger else '#74c1ff' if on else '#9a9a9a'
        self.setIcon(strip_icon(self.name, colour))
        # Qt reads 8-digit colours as #AARRGGBB, so transparent tints are written as rgba().
        fill = 'rgba(116,193,255,85)' if self.source else 'rgba(116,193,255,34)' if on else 'transparent'
        hover = '#4a2a2a' if self.danger else '#333333' if not on else 'rgba(116,193,255,51)'
        self.setStyleSheet(f'QToolButton{{border:none;border-radius:5px;padding:0;background:{fill}}}QToolButton:hover{{background:{hover}}}')


def header_button(text, tip):
    b = QToolButton()
    b.setText(text)
    b.setToolTip(tip)
    b.setStyleSheet('QToolButton{background:transparent;border:1px solid #3a3a3a;border-radius:4px;padding:0 6px;color:#9a9a9a;font-size:8pt}'
                    'QToolButton:hover{color:#e4e4e4;border-color:#555}')
    return b


TILE, GAP = 300, 4  # the inspection tiles: 300 × 300 file pixels, with a thin dark gap between them


class DisplayPanel(QFrame):
    """The display settings, sliding in from the right over the picture (the "Показване" part of
    the Beta 1.4 viewer). They change only how the picture is shown; the file never changes."""
    changed = Signal()
    WIDTH = 236

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName('displaypanel')
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet('QFrame#displaypanel{background:rgba(37,37,37,244);border-left:1px solid #3a3a3a}'
                           'QLabel#phead{font-weight:600;color:#cccccc;border-bottom:1px solid #333;padding-bottom:2px}')
        self.setFixedWidth(self.WIDTH)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 10)
        lay.setSpacing(4)
        head = QLabel('Показване')
        head.setObjectName('phead')
        lay.addWidget(head)
        form = QFormLayout()
        form.setSpacing(4)
        self.channel = QComboBox()
        for label in ('Цвят', 'Яркост', 'Червен', 'Зелен', 'Син'):
            self.channel.addItem(label)
        self.mode = QComboBox()
        for label in ('Автоматично', 'Линейно', 'Ръчно · MTF'):
            self.mode.addItem(label)
        self.black, self.white = self._number(0, 50, 0, .1, ' %'), self._number(50, 100, 100, .1, ' %')
        self.midtone, self.gamma = self._number(.01, .99, .5, .01), self._number(.2, 3, 1, .05)
        self.palette = QComboBox()
        for label in ('Сиво', 'Топлинна', 'Синьо и златно'):
            self.palette.addItem(label)
        self.tile = QSpinBox()  # the size of the star-inspection tiles, remembered for every window
        self.tile.setRange(50, 1000)
        self.tile.setSingleStep(50)
        self.tile.setSuffix(' px')
        self.tile.setButtonSymbols(QSpinBox.NoButtons)
        self.tile.setToolTip('Колко пиксела от оригинала е всяко от деветте квадратчета за инспекция на звездите')
        from PySide6.QtCore import QSettings
        self.tile.setValue(int(QSettings(QSettings.IniFormat, QSettings.UserScope, 'AstroArchive', 'Beta2').value('inspectionTile', TILE)))
        for label, w in (('Канал', self.channel), ('Разтягане', self.mode), ('Черна точка', self.black), ('Бяла точка', self.white),
                         ('Средни тонове', self.midtone), ('Гама', self.gamma), ('Палитра', self.palette),
                         ('Квадратчета', self.tile)):
            form.addRow(label, w)
        lay.addLayout(form)
        self.separate, self.negative = QCheckBox('Отделни RGB канали'), QCheckBox('Негатив')
        self.smooth, self.grid, self.cross = QCheckBox('Заглаждане на пикселите'), QCheckBox('Мрежа на пикселите'), QCheckBox('Кръст в центъра')
        self.smooth.setChecked(True)
        for c in (self.separate, self.negative, self.smooth, self.grid, self.cross):
            lay.addWidget(c)
            c.toggled.connect(self._changed)
        note = QLabel('Настройките засягат само показването. Оригиналът не се променя.')
        note.setObjectName('muted')
        note.setWordWrap(True)
        self.b_reset = QPushButton('Върни показването')
        lay.addWidget(note)
        lay.addWidget(self.b_reset)
        lay.addStretch(1)
        for w in (self.channel, self.mode, self.palette):
            w.currentIndexChanged.connect(self._changed)
        for w in (self.black, self.white, self.midtone, self.gamma):
            w.valueChanged.connect(self._changed)
        self.tile.valueChanged.connect(self._tile)
        self.b_reset.clicked.connect(self.reset)
        self.animation = QPropertyAnimation(self, b'pos', self)
        self.animation.setDuration(theme.duration(200))
        self.animation.setEasingCurve(QEasingCurve.OutCubic)
        self.animation.finished.connect(lambda: self.setVisible(self.opened))
        self.opened = False
        self._manual()
        self.hide()

    @staticmethod
    def _number(low, high, value, step, suffix=''):
        w = QDoubleSpinBox()
        w.setRange(low, high)
        w.setSingleStep(step)
        w.setDecimals(2)
        w.setValue(value)
        w.setSuffix(suffix)
        w.setButtonSymbols(QDoubleSpinBox.NoButtons)
        return w

    def _tile(self, value):
        from PySide6.QtCore import QSettings
        QSettings(QSettings.IniFormat, QSettings.UserScope, 'AstroArchive', 'Beta2').setValue('inspectionTile', value)
        self.changed.emit()

    def _manual(self):
        manual = self.mode.currentIndex() == 2
        for w in (self.black, self.white, self.midtone):
            w.setEnabled(manual)

    def _changed(self, *_):
        self._manual()
        self.changed.emit()

    def options(self):
        return dict(mode=self.mode.currentIndex(), separateRgb=self.separate.isChecked(), channel=self.channel.currentIndex(),
                    blackPercent=self.black.value(), whitePercent=self.white.value(), midtone=self.midtone.value(),
                    gamma=self.gamma.value(), negative=self.negative.isChecked(), palette=self.palette.currentIndex())

    def reset(self):
        for w, v in ((self.channel, 0), (self.mode, 0), (self.palette, 0)):
            w.blockSignals(True)
            w.setCurrentIndex(v)
            w.blockSignals(False)
        for w, v in ((self.black, 0), (self.white, 100), (self.midtone, .5), (self.gamma, 1)):
            w.blockSignals(True)
            w.setValue(v)
            w.blockSignals(False)
        for c, v in ((self.separate, False), (self.negative, False), (self.smooth, True), (self.grid, False), (self.cross, False)):
            c.blockSignals(True)
            c.setChecked(v)
            c.blockSignals(False)
        self._changed()

    def place(self, side):
        """Beside the strip on the right, under which it slides away."""
        self.side = side
        self.setGeometry(side.left() - self.WIDTH if self.opened else side.left(), side.top(), self.WIDTH, side.height())

    def slide(self, show):
        self.opened = show
        self.show()
        self.animation.stop()
        self.animation.setStartValue(self.pos())
        self.animation.setEndValue(QPoint(self.side.left() - self.WIDTH if show else self.side.left(), self.side.top()))
        self.animation.start()


def inspection_tiles(data, tile=TILE, gap=GAP):
    """Nine tiles of the full-resolution picture for checking the stars across the field: the four
    corners, the middle of the four edges (on the cross through the centre) and the centre."""
    h, w = data.shape[:2]
    t = min(tile, h // 3, w // 3) or 1
    xs = (0, (w - t) // 2, w - t)
    ys = (0, (h - t) // 2, h - t)
    shape = (3 * t + 2 * gap, 3 * t + 2 * gap) + data.shape[2:]
    out = np.full(shape, np.nan, dtype=np.float32)
    for r, y in enumerate(ys):
        for c, x in enumerate(xs):
            out[r * (t + gap):r * (t + gap) + t, c * (t + gap):c * (t + gap) + t] = data[y:y + t, x:x + t]
    return out


def apply_view_options(shown, options):
    """Channel and palette, as the Beta 1.4 viewer did them (on the already stretched picture)."""
    channel, palette = options.get('channel', 0), options.get('palette', 0)
    if channel and shown.ndim == 3:
        shown = shown[..., :3].mean(axis=2) if channel == 1 else shown[..., min(channel - 2, shown.shape[-1] - 1)]
    if shown.ndim == 2 and palette:
        x = np.clip(shown, 0, 1)
        shown = (np.stack([np.clip(3 * x - 1, 0, 1), np.clip(3 * x, 0, 1), np.clip(2 - 3 * x, 0, 1)], axis=-1) if palette == 1
                 else np.stack([x, x, np.sqrt(x)], axis=-1))
    return shown


class Grip(QWidget):
    """The small triangle in the bottom-right corner: drag it to make the window bigger or smaller."""
    def __init__(self):
        super().__init__()
        self.setFixedSize(16, 16)
        self.setCursor(Qt.SizeFDiagCursor)
        self.setToolTip('Влачи, за да смениш размера на прозореца')
        self.start = None

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor('#6a6a6a'))
        from PySide6.QtGui import QPolygonF
        p.drawPolygon(QPolygonF([QPointF(15, 3), QPointF(15, 15), QPointF(3, 15)]))
        p.end()

    def _holder(self):
        holder = self.parentWidget()
        while holder is not None and not holder.inherits('QMdiSubWindow'):
            holder = holder.parentWidget()
        return holder

    def mousePressEvent(self, event):
        holder = self._holder()
        if holder is not None and event.button() == Qt.LeftButton:
            self.start = (event.globalPosition().toPoint(), holder.size())

    def mouseMoveEvent(self, event):
        holder = self._holder()
        if self.start and holder is not None:
            origin, size = self.start
            d = event.globalPosition().toPoint() - origin
            holder.filled = None
            holder.resize(max(260, size.width() + d.x()), max(200, size.height() + d.y()))

    def mouseReleaseEvent(self, event):
        self.start = None


class ImageWindow(QWidget):
    """The content of a work-area window. `sync` coordinates the linked windows.

    The window has no system title bar: its own slim top row shows the icon, the name, rotate
    left/right, the zoom (press it for the whole picture or for no empty bands) and 1:1 (one file pixel on
    one screen pixel, read at full resolution). The strip on the right: information, histogram, link
    view, same stretch, copy, display settings, and the trash at the bottom (images from the archive).
    The picture lies under them all: in a normal window its margins keep it clear of them, in a window
    that fills the work area it has no margins and they float over it, see-through."""
    deleteRequested = Signal()

    def __init__(self, path, title, sync, parent=None):
        super().__init__(parent)
        self.path, self.title, self.sync = Path(path), title, sync
        self.data, header, self.step = load(self.path)
        self.full = False  # True once read at full resolution for 1:1
        self.levels = None  # when following another window's stretch
        self.setObjectName('imagewindow')
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet('QWidget#imagewindow{background:#1e1e1e}')
        self.view = ImageView()
        self.header_info = frame_info(header)
        self.view.info = list(self.header_info)
        self.view.show_info = False
        self.b_left, self.b_right = QToolButton(), QToolButton()
        for b, key, tip in ((self.b_left, 'left', 'Завърти наляво'), (self.b_right, 'right', 'Завърти надясно')):
            b.setIcon(strip_icon(key, '#9a9a9a', 14))
            b.setToolTip(tip)
            b.setStyleSheet('QToolButton{background:transparent;border:none;border-radius:4px;padding:2px}QToolButton:hover{background:#333}')
        self.b_zoom = header_button('100 %', 'Цялата снимка ↔ без празни ленти (и с двойно натискане върху снимката)')
        self.b_one = header_button('1:1', 'Пиксел за пиксел: един пиксел от файла на един пиксел от екрана, без смаляване')
        self.header = ToolHeader('Снимка', title, (self.b_left, self.b_right, self.b_zoom, self.b_one), icon_colour='#eeeeee')
        self.b_info = StripButton('info', 'Информация: покажи или скрий данните на кадъра')  # hidden at first
        self.b_hist = StripButton('hist', 'Хистограма')
        self.b_view = StripButton('link', 'Синхронизирай изгледа с другите свързани прозорци')
        self.b_stretch = StripButton('stretch', 'Еднакво разтягане: от първия натиснат прозорец')
        self.b_copy = StripButton('copy', 'Копирай файла (после го постави в архива или в Explorer)', checkable=False)
        self.b_settings = StripButton('gear', 'Настройки на показването')
        self.b_tiles = StripButton('tiles', 'Инспекция на звездите: центърът, средите на 4-те ръба и 4-те ъгъла, по 300 × 300 пиксела от оригинала')
        self.b_trash = StripButton('trash', 'Изтрий: премести файла в кошчето (връща се с „Назад“)', checkable=False, danger=True)
        self.b_trash.hide()  # only images opened from the archive can be deleted from here
        self.b_size = StripButton('size', 'Рамката на прозореца е залепена за краищата на снимката: при влачене на ръба снимката се мащабира равномерно')
        self._sizing = False
        self.grip = Grip()
        strip = QVBoxLayout()
        strip.setContentsMargins(3, 6, 3, 6)
        strip.setSpacing(4)
        for b in (self.b_info, self.b_hist, self.b_view, self.b_stretch, self.b_tiles, self.b_copy, self.b_settings):
            strip.addWidget(b)
        strip.addStretch(1)
        strip.addWidget(self.b_size)
        strip.addWidget(self.b_trash)
        strip.addWidget(self.grip, 0, Qt.AlignRight)
        side = self.side = QWidget()
        side.setObjectName('strip')
        side.setAttribute(Qt.WA_StyledBackground)
        side.setStyleSheet('QWidget#strip{background:#222222;border-left:1px solid #333}QWidget#strip' + OVER)
        side.setLayout(strip)
        self.bar = self.floating = None  # a row of this window under the picture (frames), if any; do the rows float over it
        self.picture = QVBoxLayout()
        self.picture.addWidget(self.view)
        self.outer = QGridLayout(self)
        self.outer.setContentsMargins(0, 0, 0, 0)
        self.outer.setSpacing(0)
        self.outer.setRowStretch(1, 1)
        self.outer.setColumnStretch(0, 1)
        self.outer.addLayout(self.picture, 0, 0, 3, 2)
        self.panel = DisplayPanel(self)
        self.outer.addWidget(self.header, 0, 0, 1, 2)
        self.outer.addWidget(side, 1, 1)
        self.plugin_panels = []
        self._float()
        self.b_info.toggled.connect(self._info)
        self.b_hist.toggled.connect(self._histogram)
        self.b_view.toggled.connect(lambda on: self.sync.link_view(self, on))
        self.b_stretch.toggled.connect(lambda on: self.sync.link_stretch(self, on))
        self.b_copy.clicked.connect(self.copy)
        self.b_settings.toggled.connect(self.panel.slide)
        self.b_tiles.toggled.connect(self._tiles)
        self.b_trash.clicked.connect(self.deleteRequested)
        self.b_size.toggled.connect(lambda on: on and self.size_to_picture())
        self.view.resized.connect(self._follow_resize)
        self.b_zoom.clicked.connect(self.view.toggle)
        self.b_one.clicked.connect(self.one_to_one)
        self.b_left.clicked.connect(lambda: self._turn(-1))
        self.b_right.clicked.connect(lambda: self._turn(1))
        self.panel.changed.connect(self._display)
        self.view.viewChanged.connect(lambda: self.sync.view_moved(self))
        self.view.viewChanged.connect(self._title)
        self.render()

    @property
    def mode(self):
        return self.panel.mode.currentIndex()

    def _float(self):
        """Free the picture's margins in a window that fills the work area, and give them back."""
        on = bool(getattr(self.parentWidget(), 'filled', None))
        if on != self.floating:
            self.floating = self.view.filling = on
            rows = [w for w in (self.header, self.side, self.bar) if w]
            for w in rows:
                w.setProperty('over', on)
                w.style().unpolish(w)  # the style sheet reads the property anew
                w.style().polish(w)
            top, right, bottom = self.header.sizeHint().height(), self.side.sizeHint().width(), self.bar.sizeHint().height() if self.bar else 0
            self.view.top, self.view.bottom = (top, bottom) if on else (0, 0)
            self.picture.setContentsMargins(*((0, 0, 0, 0) if on else (0, top, right, bottom)))
            self.outer.activate()
            if self.view.fitting:
                self.view.fit()

    def resizeEvent(self, event):
        self._float()
        self.place_panels()

    def place_panels(self):
        side = self.side.geometry()
        self.panel.place(side)
        for panel in self.plugin_panels:
            panel.setGeometry(side.left() - 290, side.top(), 290, side.height())

    def add_plugin(self, plugin, entry, context):
        """A plugin's picture tool (viewer-tools): a strip button opening its fields beside the picture."""
        from Interface.plugin_ui import PluginPanel
        button = StripButton('plugin', (entry.get('title') or plugin['name']) + ' · плъгин')
        self.side.layout().insertWidget(self.side.layout().indexOf(self.b_settings) + 1, button)
        panel = None  # made when first opened
        def toggled(on):
            nonlocal panel
            if on and panel is None:
                panel = PluginPanel(self.plugin_app, plugin, entry, context, self)
                self.plugin_panels.append(panel)
                self.place_panels()
                panel.activate(context())
            if panel is not None:
                panel.setVisible(on)
                panel.raise_()
        button.toggled.connect(toggled)
        return button

    def set_bar(self, bar):
        self.bar, self.floating = bar, None
        self.outer.addWidget(bar, 2, 0, 1, 2)
        self._float()

    def set_lines(self, lines):
        """The frame's data from an analysis, shown under the header data in the box."""
        self.view.info = self.header_info + [(k, v) for k, v in lines]
        self.view.update()

    def show_file(self, path, title, lines=()):
        """Step to another file in the same window, keeping zoom, stretch and links."""
        self.path, self.title = Path(path), title
        self.data, header, self.step = load(self.path)
        self.full = False
        self.header_info = frame_info(header)
        self.header.title.setText(title)
        self.set_lines(lines)
        self.levels = self.levels if self.sync.source not in (None, self) else None
        self.render()
        self.sync.stretch_changed(self)
        self._title()
        if self.b_size.isChecked():
            self.size_to_picture()

    def _tiles(self, on):
        """Switch between the whole picture and the nine inspection tiles (same display settings)."""
        self.view.fitting = True
        self.render()

    def _turn(self, step):
        self.view.rotate(step)
        if self.b_size.isChecked():
            self.size_to_picture()

    def one_to_one(self):
        """One file pixel on one screen pixel: the file is read at full resolution, nothing is shrunk."""
        if self.step > 1 and not self.full:
            try:
                data, _, _ = load(self.path, edge=None)
            except Exception:
                data = None
            if data is not None:
                centre = self.view.view()
                self.data, self.step, self.full, self.levels = data, 1, True, self.used_levels  # the same stretch
                self.render()
                self.view.apply_view(centre)
        ratio = self.devicePixelRatioF() or 1
        self.view.zoom, self.view.fitting = 1 / ratio, False
        self.view.update()
        self.view.viewChanged.emit()

    def size_to_picture(self):
        """The window takes the size of the picture at the current zoom (smaller if the work area is
        smaller, then the picture is fitted), so there is no empty band around it. While the button is
        on, this follows every change: zoom, 1:1, turning, the next frame."""
        holder = self.parentWidget()
        area = holder.parentWidget() if holder is not None else None
        if self._sizing or holder is None or area is None or self.view.image.isNull():
            return
        self._sizing = True
        try:
            self._size_to_picture(holder, area)
        finally:
            self._sizing = False

    def zoom_limits(self):
        """While the window follows the picture: the smallest zoom keeps the window at least as wide as
        its top row and as tall as its side strip (so no band appears); the largest fills the work area."""
        holder = self.parentWidget()
        area = holder.parentWidget() if holder is not None else None
        iw, ih = max(1, self.view.image.width()), max(1, self.view.image.height())
        extra_w, extra_h = holder.width() - self.view.width(), holder.height() - self.view.height()
        least_w = self.header.minimumSizeHint().width() + 2
        least_h = self.header.height() + self.side.minimumSizeHint().height() + 2
        low = max((least_w - extra_w) / iw, (least_h - extra_h) / ih)
        high = min((area.width() - holder.x() - extra_w) / iw, (area.height() - holder.y() - extra_h) / ih) if area else low
        return low, max(low, high), extra_w, extra_h

    def _size_to_picture(self, holder, area):
        low, high, extra_w, extra_h = self.zoom_limits()
        wanted = max(low, self.view.zoom)
        shown = min(wanted, high)  # the window grows with the picture up to the edge of the work area
        iw, ih = self.view.image.width(), self.view.image.height()
        if getattr(holder, 'filled', None):
            holder.filled = None
        holder.resize(round(iw * shown) + extra_w, round(ih * shown) + extra_h)
        QApplication.processEvents()  # let the layout give the picture its new size
        self.view.fitting = False
        if wanted <= high:  # the frame of the window sits on the edges of the picture
            self.view.zoom = self.view.fit_zoom()
            self.view.center = QPointF(iw / 2, ih / 2)
        else:  # bigger than the work area: the window stays at the edge and the picture zooms inside it
            self.view.zoom = wanted
        self.view.update()
        self._title()

    def _follow_resize(self):
        """Dragging an edge or the corner while the window follows the picture scales the picture
        evenly, as zooming does: the side that moved more sets the zoom, and the frame snaps to it."""
        if not self.b_size.isChecked() or self._sizing or self.view.image.isNull():
            return
        rw = self.view.width() / self.view.image.width()
        rh = self.view.height() / self.view.image.height()
        wanted = rw if abs(rw - self.view.zoom) >= abs(rh - self.view.zoom) else rh
        low, high, _, _ = self.zoom_limits()
        self.view.zoom = min(max(wanted, low), high)  # dragging never unlocks the frame: it stops at the work area's edge
        self.size_to_picture()

    def copy(self):
        from PySide6.QtCore import QMimeData, QUrl
        from PySide6.QtWidgets import QApplication
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(str(self.path))])
        QApplication.clipboard().setMimeData(data)
        holder = self.window()
        if hasattr(holder, 'status'):
            holder.status.showMessage(f'Копиран: {self.path.name}', 3000)

    def _title(self):
        """The zoom, in file pixels, on the zoom button (and in the hidden title for a minimized window)."""
        step = 1 if self.b_tiles.isChecked() else self.step  # the tiles are always full-resolution pixels
        percent = f'{self.view.zoom / step * 100:.0f} %'
        self.b_zoom.setText(percent)
        holder = self.parentWidget()
        if holder is not None and holder.inherits('QMdiSubWindow'):
            holder.setWindowTitle(f'{self.title} · {percent}')

    def showEvent(self, event):
        super().showEvent(event)
        self._title()

    def _info(self, on):
        self.view.show_info = on
        self.view.update()

    def _histogram(self, on):
        self.view.show_histogram = on
        self.view.update()

    def _display(self):
        self.levels = None
        self.render()
        self.sync.stretch_changed(self)

    def render(self):
        options = self.panel.options()
        if self.levels:
            options['fixed'] = self.levels
        source = self.data
        if self.b_tiles.isChecked():  # tiles come from the file at full resolution, stretched like the whole picture
            if getattr(self, 'full_data', None) is None or self.full_path != self.path:
                self.full_data, self.full_path = (self.data if self.step == 1 else load(self.path, edge=None)[0]), self.path
            source = inspection_tiles(self.full_data, tile=self.panel.tile.value())
            options['fixed'] = self.levels or stretch(self.data, dict(options, fixed=None))[1]
        try:
            shown, used = stretch(source, options)
        except ValueError:  # the other window's levels do not fit (a flat picture): use this picture's own
            options.pop('fixed', None)
            shown, used = stretch(source, options)
        if not self.b_tiles.isChecked():
            self.used_levels = used
        shown = apply_view_options(shown, options)
        counts, found = histogram(self.data[::4, ::4], 128)
        hist, marks = None, ()
        if found['finite']:
            hist = counts[0]
            low, span = found['low'], max(1e-12, float(np.float32(found['high']) - np.float32(found['low'])))
            first = self.used_levels[0]
            marks = ((first['black'] - low) / span, (first['white'] - low) / span)
        self.view.marks = marks
        lv = self.used_levels[0]
        num = lambda v: (f'{v:.0f}' if abs(v) >= 100 else f'{v:.3g}').replace('.', ',')
        self.view.caption = ('Автоматично', 'Линейно', 'Ръчно')[min(2, options['mode'])] + f" · {num(lv['black'])} – {num(lv['white'])}"
        self.view.smooth, self.view.grid, self.view.cross = self.panel.smooth.isChecked(), self.panel.grid.isChecked(), self.panel.cross.isChecked()
        self.view.set_image(to_qimage(shown), hist)

    def follow(self, mode, levels):
        self.panel.mode.blockSignals(True)
        self.panel.mode.setCurrentIndex(min(2, mode))
        self.panel.mode.blockSignals(False)
        self.levels = levels
        self.render()


class ImageSync:
    """Links windows: their view, and their stretch (from the first window pressed)."""
    def __init__(self):
        self.viewers, self.stretched, self.source, self._busy = [], [], None, False

    def link_view(self, window, on):
        if on and window not in self.viewers:
            self.viewers.append(window)
            others = [w for w in self.viewers if w is not window]
            if others:
                window.view.apply_view(others[0].view.view())
        elif not on and window in self.viewers:
            self.viewers.remove(window)

    def view_moved(self, window):
        if self._busy or window not in self.viewers:
            return
        self._busy = True
        try:
            for other in self.viewers:
                if other is not window:
                    other.view.apply_view(window.view.view())
        finally:
            self._busy = False

    def link_stretch(self, window, on):
        if on:
            self.stretched.append(window)
            if self.source is None:
                self.source = window
                window.b_stretch.source = True
                window.b_stretch.refresh()
            else:
                window.follow(self.source.mode, self.source.used_levels)
        else:
            if window in self.stretched:
                self.stretched.remove(window)
            window.levels = None
            window.render()
            if self.source is window:
                window.b_stretch.source = False
                window.b_stretch.refresh()
                self.source = self.stretched[0] if self.stretched else None
                if self.source:
                    self.source.levels = None
                    self.source.b_stretch.source = True
                    self.source.b_stretch.refresh()
                    self.source.render()
                    self.stretch_changed(self.source)

    def stretch_changed(self, window):
        if window is self.source:
            for other in self.stretched:
                if other is not window:
                    other.follow(window.mode, window.used_levels)

    def forget(self, window):
        if window in self.viewers:
            self.viewers.remove(window)
        if window in self.stretched:
            window.b_stretch.setChecked(False)


def bar_button(text, tip):
    b = QToolButton()
    b.setText(text)
    b.setToolTip(tip)
    b.setStyleSheet('QToolButton{background:#373737;border:1px solid #1b1b1b;border-radius:5px;padding:2px 8px}QToolButton:hover{background:#454545}')
    return b


class FrameBar(QWidget):
    """Under a frame opened from the quality tool: step through the chosen frames, exclude or keep.
    Only frames opened from the tool get it; images opened from the archive get the trash in the strip."""
    step = Signal(int)       # the new position
    decide = Signal(str)     # 'excluded' | 'approved'

    def __init__(self, label, count, decisions=True):
        super().__init__()
        self.label, self.count, self.at = label, count, 0
        self.setObjectName('imagebar')
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet('QWidget#imagebar{background:#141414;border-top:1px solid #333}QWidget#imagebar' + OVER)
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 4, 8, 4)
        row.setSpacing(5)
        self.b_first, self.b_back = bar_button('|◀', 'Първи'), bar_button('◀', 'Предишен')
        self.where = QLabel()
        self.b_next, self.b_last = bar_button('▶', 'Следващ'), bar_button('▶|', 'Последен')
        for w in (self.b_first, self.b_back, self.where, self.b_next, self.b_last):
            row.addWidget(w)
        row.addStretch(1)
        self.b_exclude, self.b_keep = bar_button('Изключи', 'Изключи кадъра и мини на следващия'), bar_button('Остави', 'Остави кадъра и мини на следващия')
        for b in (self.b_exclude, self.b_keep):
            b.setMinimumWidth(b.sizeHint().width())
            row.addWidget(b)
            b.setVisible(decisions)
        self.b_first.clicked.connect(lambda: self.go(0))
        self.b_back.clicked.connect(lambda: self.go(self.at - 1))
        self.b_next.clicked.connect(lambda: self.go(self.at + 1))
        self.b_last.clicked.connect(lambda: self.go(self.count - 1))
        self.b_exclude.clicked.connect(lambda: self.decide.emit('excluded'))
        self.b_keep.clicked.connect(lambda: self.decide.emit('approved'))
        self.show_at(0)

    def show_at(self, at):
        self.at = at
        self.where.setText(f'{self.label}: {at + 1} / {self.count}')
        self.where.setMinimumWidth(self.where.fontMetrics().horizontalAdvance(self.where.text()) + 8)  # never cut short
        self.b_first.setEnabled(at > 0)
        self.b_back.setEnabled(at > 0)
        self.b_next.setEnabled(at < self.count - 1)
        self.b_last.setEnabled(at < self.count - 1)

    def go(self, at):
        if 0 <= at < self.count and at != self.at:
            self.show_at(at)
            self.step.emit(at)


class ButtonBar(QWidget):
    """Under a frame opened from a saved analysis: one button on the right."""
    def __init__(self, text, tip, pressed):
        super().__init__()
        self.setObjectName('imagebar')
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet('QWidget#imagebar{background:#141414;border-top:1px solid #333}QWidget#imagebar' + OVER)
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 4, 8, 4)
        row.addStretch(1)
        b = bar_button(text, tip)
        b.clicked.connect(pressed)
        row.addWidget(b)
