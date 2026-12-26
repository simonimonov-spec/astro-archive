"""The "Създаване на GIF" tool (chosen variant 1): settings on the left, the player on the right,
the frames in a strip under it.

It keeps every function of the Beta 1.4 GIF tool:
- the chosen frames (2 to 300) in time order, prepared by themselves; "Подравни по звездите" and
  "Еднакво разтягане" change the pixels, so the frames are prepared again;
- the player: ▶ / ❚❚, a slider over the frames, "n / N", the time on the frame;
- the strip: a click leaves a frame out or takes it back; the current one is marked;
- the crop: a dashed box moved with the mouse and resized from its corner;
- speed 1–30 frames/s, size 320–1024 px, time on the frame, back and forth;
- "Създай GIF…": into the frames' folder, a group's "Резултати" or a chosen folder.
The archive files are only read; the GIF is a new file.
"""
from __future__ import annotations
import base64
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout,
                               QLabel, QListView, QListWidget, QListWidgetItem, QProgressBar, QPushButton,
                               QRadioButton, QSlider, QToolButton, QVBoxLayout, QWidget)
from Interface.frame import NoWheel, ToolHeader
from Interface.quality_tool import QualityTool, bulgarian, section, small

SIZES = [320, 480, 640, 800, 1024]
LIMIT = 300


def picture(data_url):
    return QImage.fromData(base64.b64decode(data_url.split(',', 1)[1]))


def player_icon(play):
    """▶ or ❚❚ drawn as shapes: the text glyphs came out tiny in the button's font."""
    pix = QPixmap(32, 32)
    pix.setDevicePixelRatio(2)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor('#e6e6e6'))
    if play:
        p.drawPolygon([QPointF(4, 2), QPointF(14, 8), QPointF(4, 14)])
    else:
        p.drawRect(QRectF(3.5, 2, 3.5, 12))
        p.drawRect(QRectF(9, 2, 3.5, 12))
    p.end()
    return QIcon(pix)


class GifView(QWidget):
    """The current frame fitted into the widget, its time, and the dashed crop box."""
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.image, self.time, self.crop = None, '', None  # crop: [x, y, w, h] as fractions, or None when off
        self.message = ''
        self._drag = None
        self.setMinimumSize(260, 180)
        self.setMouseTracking(True)

    def picture_box(self):
        if self.image is None or self.image.isNull():
            return QRectF()
        scale = min(self.width() / self.image.width(), self.height() / self.image.height())
        w, h = self.image.width() * scale, self.image.height() * scale
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    def crop_box(self):
        p, (x, y, w, h) = self.picture_box(), self.crop
        return QRectF(p.left() + x * p.width(), p.top() + y * p.height(), w * p.width(), h * p.height())

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor('#0d0f14'))
        box = self.picture_box()
        if box.isEmpty():
            p.setPen(QColor('#9a9a9a'))
            p.drawText(self.rect().adjusted(20, 20, -20, -20), Qt.AlignCenter | Qt.TextWordWrap, self.message)
            p.end()
            return
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.drawImage(box, self.image)
        if self.time:
            metrics = p.fontMetrics()
            tag = QRectF(box.left() + 6, box.bottom() - metrics.height() - 10, metrics.horizontalAdvance(self.time) + 12, metrics.height() + 4)
            p.fillRect(tag, QColor(0, 0, 0, 200))
            p.setPen(QColor('#ebebeb'))
            p.drawText(tag, Qt.AlignCenter, self.time)
        if self.crop:
            c = self.crop_box()
            p.setPen(QPen(QColor('#f0b35a'), 1.4, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawRect(c)
            p.fillRect(QRectF(c.right() - 8, c.bottom() - 8, 8, 8), QColor('#f0b35a'))  # the corner that resizes
        p.end()

    def _on_corner(self, pos):
        c = self.crop_box()
        return abs(pos.x() - c.right()) < 12 and abs(pos.y() - c.bottom()) < 12

    def mousePressEvent(self, event):
        if self.crop and event.button() == Qt.LeftButton:
            pos = event.position()
            if self._on_corner(pos) or self.crop_box().contains(pos):
                self._drag = (pos, list(self.crop), self._on_corner(pos))

    def mouseMoveEvent(self, event):
        pos = event.position()
        if self._drag is None:
            if self.crop:
                self.setCursor(Qt.SizeFDiagCursor if self._on_corner(pos) else Qt.SizeAllCursor if self.crop_box().contains(pos) else Qt.ArrowCursor)
            return
        start, (x, y, w, h), corner = self._drag
        box = self.picture_box()
        dx, dy = (pos.x() - start.x()) / box.width(), (pos.y() - start.y()) / box.height()
        if corner:
            w, h = min(1 - x, max(.05, w + dx)), min(1 - y, max(.05, h + dy))
        else:
            x, y = min(1 - w, max(0, x + dx)), min(1 - h, max(0, y + dy))
        self.crop = [x, y, w, h]
        self.update()

    def mouseReleaseEvent(self, event):
        if self._drag is not None:
            self._drag = None
            self.changed.emit()


class GifTool(QWidget):
    status = Signal(str)

    _holder = QualityTool._holder
    _open_chart = QualityTool._open_chart
    _fit_in_area = QualityTool._fit_in_area

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.setObjectName('qualitytool')
        self.setAttribute(Qt.WA_StyledBackground)
        self.app = app
        self.ids, self.frames, self.images, self.excluded, self.position = [], [], {}, set(), 0
        self.task, self.prepared_for, self.saving = None, None, False
        self.box = [.1, .1, .8, .8]
        self.setStyleSheet('QWidget#qleft{background:#252525} QFrame#qsection{border-bottom:1px solid #3a3a3a} QLabel#qhead{font-weight:600;color:#cccccc}'
                           ' QLabel#qhead:disabled{color:#5f5f5f} QWidget#qualitytool{background:#1e1e1e} QComboBox{background:#2a2a2a;'
                           'border:1px solid #3a3a3a;border-radius:4px;padding:1px 4px}'
                           ' QListWidget#strip{background:#1b1b1b;border:none;border-top:1px solid #333}'
                           ' QListWidget#strip::item{border:1px solid #444;border-radius:2px;margin:2px}'
                           ' QListWidget#strip::item:selected{border:2px solid #3584e4;background:transparent}')
        left = QWidget()
        left.setObjectName('qleft')
        col = QVBoxLayout(left)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        self.header = ToolHeader('Създаване на GIF')
        col.addWidget(self.header)

        box, lay = section('Данни')
        self.files = QLabel()
        self.files.setObjectName('muted')
        self.files.setWordWrap(True)
        self.progress = QProgressBar()
        self.progress.hide()
        self.phase = QLabel()
        self.phase.setObjectName('muted')
        self.phase.setWordWrap(True)
        self.phase.hide()
        for w in (self.files, self.progress, self.phase):
            lay.addWidget(w)
        col.addWidget(box)

        self.frames_box, lay = section('Кадри')
        self.c_align, self.c_same = QCheckBox('Подравни по звездите'), QCheckBox('Еднакво разтягане')
        for c in (self.c_align, self.c_same):
            c.setChecked(True)
            lay.addWidget(c)
        col.addWidget(self.frames_box)

        self.anim_box, lay = section('Анимация')
        self.speed_label, self.speed = QLabel(), QSlider(Qt.Horizontal)
        self.speed.setRange(1, 30)
        self.speed.setValue(8)
        lay.addWidget(self.speed_label)
        lay.addWidget(self.speed)
        form = QFormLayout()
        form.setSpacing(3)
        self.size = QComboBox()
        for value in SIZES:
            self.size.addItem(f'{value} px', value)
        self.size.setCurrentIndex(SIZES.index(640))
        form.addRow('Размер', self.size)
        lay.addLayout(form)
        self.c_crop, self.c_time, self.c_pingpong = QCheckBox('Изрязване (пунктирът)'), QCheckBox('Час върху кадъра'), QCheckBox('Обратно и напред')
        self.c_time.setChecked(True)
        for c in (self.c_crop, self.c_time, self.c_pingpong):
            lay.addWidget(c)
        col.addWidget(self.anim_box)

        self.save_box, lay = section('Запазване')
        self.b_create = QPushButton('Създай GIF…')
        self.b_create.setObjectName('accent')
        lay.addWidget(self.b_create)
        col.addWidget(self.save_box)
        col.addStretch(1)
        self._no_wheel = NoWheel(self)
        for w in left.findChildren(QComboBox) + left.findChildren(QSlider):
            w.setFocusPolicy(Qt.StrongFocus)
            w.installEventFilter(self._no_wheel)
        for w in left.findChildren(QCheckBox) + left.findChildren(QLabel):
            w.setMinimumWidth(0)
        left.setFixedWidth(250)

        # Right: the frame, the player and the strip. Hidden until the frames are ready.
        self.right_part = QWidget()
        right = QHBoxLayout(self.right_part)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        line = QFrame()
        line.setObjectName('divider')
        line.setFixedWidth(1)
        right.addWidget(line)
        body = QVBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self.view = GifView()
        body.addWidget(self.view, 1)
        player = QHBoxLayout()
        player.setContentsMargins(8, 4, 8, 4)
        self.b_play = QToolButton()
        self.b_play.setFixedSize(30, 24)
        self.b_play.setIconSize(QSize(16, 16))
        self.b_play.setIcon(player_icon(True))
        self.b_play.setToolTip('Пусни / спри')
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setToolTip('Кадър')
        self.count = QLabel()
        self.count.setObjectName('muted')
        player.addWidget(self.b_play)
        player.addWidget(self.slider, 1)
        player.addWidget(self.count)
        body.addLayout(player)
        self.strip = QListWidget()
        self.strip.setObjectName('strip')
        self.strip.setViewMode(QListView.IconMode)
        self.strip.setFlow(QListView.LeftToRight)
        self.strip.setWrapping(False)
        self.strip.setMovement(QListView.Static)
        self.strip.setIconSize(QSize(64, 44))
        self.strip.setFixedHeight(80)
        self.strip.horizontalScrollBar().setStyleSheet('QScrollBar:horizontal{background:#1b1b1b;height:8px;border:none}'
                                                       'QScrollBar::handle:horizontal{background:#4a4a4a;border-radius:4px;min-width:24px}'
                                                       'QScrollBar::add-page,QScrollBar::sub-page{background:#1b1b1b}'
                                                       'QScrollBar::add-line,QScrollBar::sub-line{width:0}')
        self.strip.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.strip.setToolTip('Клик = изключи / включи кадър')
        body.addWidget(self.strip)
        right.addLayout(body, 1)
        self.right_part.hide()
        self.wide = 920
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(left)
        row.addWidget(self.right_part, 1)

        self.timer = QTimer(self, timeout=self._tick)
        self.poller = QTimer(self, interval=200, timeout=self._poll)
        self.later = QTimer(self, singleShot=True, interval=300, timeout=self.prepare)  # waits for the choice in the archive to settle
        self.b_play.clicked.connect(lambda: self.stop() if self.timer.isActive() else self.play())
        self.slider.valueChanged.connect(self._seek)
        self.strip.itemClicked.connect(self._toggle)
        self.speed.valueChanged.connect(self._speed)
        for c in (self.c_align, self.c_same):
            c.toggled.connect(lambda *_: self.prepare(force=True))
        self.c_crop.toggled.connect(self.refresh)
        self.c_time.toggled.connect(self.refresh)
        self.c_pingpong.toggled.connect(lambda *_: (setattr(self, 'position', 0), self.refresh()))
        self.view.changed.connect(lambda: setattr(self, 'box', list(self.view.crop)))
        self.b_create.clicked.connect(self.save)
        self._speed()
        self.set_files([])

    # Frames
    def set_files(self, ids):
        self.ids = list(ids)
        enough = 2 <= len(self.ids) <= LIMIT
        self.files.setText(f'{len(self.ids)} кадъра от архива' if enough else
                           'Избери поне 2 кадъра в архива.' if len(self.ids) < 2 else f'Най-много {LIMIT} кадъра в един GIF.')
        if enough and self.prepared_for != self.ids:
            self.later.start()
        self.refresh()

    def prepare(self, force=False):
        if not 2 <= len(self.ids) <= LIMIT or self.task is not None or (self.prepared_for == self.ids and not force):
            return
        self.stop()
        self.prepared_for = list(self.ids)
        try:
            self.task = self.app.call('tools.gif.preview', dict(ids=self.ids, align=self.c_align.isChecked(), same=self.c_same.isChecked()))['taskId']
        except Exception as error:
            self._problem(str(error))
            return
        self.saving = False
        self.phase.setText('Подготвям кадрите…')
        self._busy(True)

    def _busy(self, on):
        self.progress.setVisible(on)
        self.progress.setValue(0)
        self.phase.setVisible(on or bool(self.phase.text()))
        if on:
            self.poller.start()
        self.refresh()

    def _problem(self, text):
        self.task = None
        self.phase.setText(text)
        self._busy(False)

    def _poll(self):
        with self.app.jobs.lock:
            task = dict(self.app.jobs.tasks[self.task])
        self.progress.setValue(int(task.get('progress', 0) * 100))
        if task['state'] not in ('completed', 'blocked', 'cancelled'):
            return
        self.poller.stop()
        self.task = None
        if task['state'] != 'completed':
            self._problem(task.get('problem') or 'Спряно.')
            return
        self.phase.setText('')
        if self.saving:
            r = task['result']
            self.status.emit('GIF-ът е добавен в групата, в „Резултати“.' if r.get('project') else f"Записан: {r.get('path')}")
            self.phase.setText('Добавен в групата, в „Резултати“.' if r.get('project') else f"Записан: {r.get('path')}")
            self._busy(False)
            return
        if self.prepared_for != self.ids:  # the choice changed while preparing
            self._busy(False)
            self.later.start()
            return
        self.frames = task['result']['frames']
        if missed := task['result']['missed']:
            self.phase.setText(f'Без подравняване: {missed} от {len(self.frames)}')
        self.images = {f['id']: picture(f['image']) for f in self.frames}
        self.excluded &= {f['id'] for f in self.frames}
        self.position = 0
        self._strip()
        self._busy(False)

    def _strip(self):
        self.strip.clear()
        for f in self.frames:
            image = self.images[f['id']]
            pix = QPixmap.fromImage(image.scaled(64, 44, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            if f['id'] in self.excluded:  # left out: faded
                faded = QPixmap(pix.size())
                faded.fill(Qt.transparent)
                p = QPainter(faded)
                p.setOpacity(.25)
                p.drawPixmap(0, 0, pix)
                p.end()
                pix = faded
            icon = QIcon(pix)
            icon.addPixmap(pix, QIcon.Selected)  # the current frame gets a blue border, not a blue tint
            item = QListWidgetItem(icon, '')
            item.setData(Qt.UserRole, f['id'])
            item.setToolTip(f['name'] + (' · ' + f['time'] if f.get('time') else '') + ('\nИзключен · клик го връща' if f['id'] in self.excluded else '\nКлик го изключва'))
            item.setSizeHint(QSize(70, 52))
            self.strip.addItem(item)

    def kept(self):
        return [f for f in self.frames if f['id'] not in self.excluded]

    def sequence(self):
        """The played order: the kept frames, and back again for "Обратно и напред"."""
        kept = self.kept()
        return kept + kept[-2:0:-1] if self.c_pingpong.isChecked() and len(kept) > 2 else kept

    def _toggle(self, item):
        ident = item.data(Qt.UserRole)
        self.excluded ^= {ident}
        row = self.strip.row(item)
        self._strip()
        self.strip.scrollToItem(self.strip.item(row))
        self.refresh()

    # Player
    def _speed(self, *_):
        self.speed_label.setText(f'Скорост · {self.speed.value()} кадъра/с')
        self.timer.setInterval(round(1000 / self.speed.value()))

    def play(self):
        if len(self.sequence()) >= 2:
            self.timer.start()
            self.b_play.setIcon(player_icon(False))

    def stop(self):
        self.timer.stop()
        self.b_play.setIcon(player_icon(True))

    def _tick(self):
        played = self.sequence()
        self.position = (self.position + 1) % max(1, len(played))
        self.refresh()

    def _seek(self, value):
        if value != self.position:
            self.stop()
            self.position = value
            self.refresh()

    def refresh(self, *_):
        busy = self.task is not None
        has = bool(self.frames) and self.prepared_for == self.ids
        self.frames_box.setEnabled(len(self.ids) >= 2 and not busy)
        self.anim_box.setEnabled(has)
        self.save_box.setEnabled(has and not busy and bool(self.kept()))
        self._open_chart(has)
        played = self.sequence() if has else []
        self.position = min(self.position, max(0, len(played) - 1))
        current = played[self.position] if played else None
        self.view.image = self.images.get(current['id']) if current else None
        self.view.time = current.get('time', '') if current and self.c_time.isChecked() else ''
        self.view.crop = self.box if self.c_crop.isChecked() and current else None
        self.view.message = 'Всички кадри са изключени. Клик върху кадър в лентата го връща.' if has and not played else ''
        self.view.update()
        self.slider.blockSignals(True)
        self.slider.setRange(0, max(0, len(played) - 1))
        self.slider.setValue(self.position)
        self.slider.blockSignals(False)
        self.count.setText(f'{self.position + 1} / {len(played)}' if played else '')
        for i in range(self.strip.count()):
            item = self.strip.item(i)
            item.setSelected(bool(current) and item.data(Qt.UserRole) == current['id'])

    # Saving
    def save(self):
        d = GifSaveDialog(self.app, self)
        if d.exec() != QDialog.Accepted:
            return
        target, plan, folder = d.target(), d.groups.currentData() or '', None
        if target == 'folder':
            folder = QFileDialog.getExistingDirectory(self, 'Къде да се запише GIF-ът')
            if not folder:
                return
        ids, crop = [f['id'] for f in self.kept()], (dict(zip('xywh', self.box)) if self.c_crop.isChecked() else None)
        args = (ids, self.size.currentData(), self.speed.value(), self.c_align.isChecked(), self.c_same.isChecked(), crop,
                self.c_time.isChecked(), self.c_pingpong.isChecked(), target, plan, folder)
        self.task = self.app.task('tools', 'Запис на GIF', lambda c, r: self.app.tool_gif.save(*args, c, r))['taskId']
        self.saving = True
        self.phase.setText('Записвам GIF…')
        self._busy(True)


class GifSaveDialog(QDialog):
    """A small window: where the GIF goes."""
    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Създай GIF')
        lay = QVBoxLayout(self)
        lay.setSpacing(5)
        lay.addWidget(QLabel('Запиши в:'))
        self.frames = QRadioButton('Папката на кадрите')
        self.frames.setChecked(True)
        self.group = QRadioButton('Група → „Резултати“')
        self.groups = QComboBox()
        try:
            plans = app.plans.list()['plans']
        except Exception:
            plans = []
        for plan in plans:
            self.groups.addItem(plan.get('name') or plan.get('title') or plan['id'], plan['id'])
        self.folder = QRadioButton('Избрана папка…')
        part = QHBoxLayout()
        part.setContentsMargins(20, 0, 0, 0)
        part.addWidget(self.groups)
        for w in (self.frames, self.group):
            lay.addWidget(w)
        lay.addLayout(part)
        lay.addWidget(self.folder)
        if not plans:
            self.group.setText('Група → „Резултати“ · още няма групи')
            self.group.setEnabled(False)
            self.groups.hide()
        self.group.toggled.connect(self.groups.setEnabled)
        self.groups.setEnabled(False)
        buttons = bulgarian(QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel))
        buttons.button(QDialogButtonBox.Save).setText('Създай')
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self.setFixedWidth(300)

    def target(self):
        return 'project' if self.group.isChecked() else 'folder' if self.folder.isChecked() else 'frames'
