"""The "Покритие" tool (chosen variant 1): settings in a column on the left, the map on the right.

It keeps every function of the coverage in Beta 1.4:
- it measures the frames first (the quality analysis gives their common placement; saved
  measurements are reused), then builds the coverage; excluded frames stay out, frames with no
  common placement are skipped and counted, and a coverage made before is reused;
- map: frame count or total exposure; palette black → white or blue → red;
- views: the coverage, side by side with the averaged preview, overlaid (with its opacity),
  and weak areas (red under a share of the largest exposure, with a warning when exposures
  are missing);
- a note with the size, the frames and the skipped ones, and a warning when the choice in the
  archive changed after the coverage was made;
- saving: into the "Анализи" archive (Покритие/<object>/Карти, Диаграми, Данни) or beside a stack.
"""
from __future__ import annotations
import copy
import numpy as np
from PySide6.QtCore import QBuffer, QIODevice, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QProgressBar, QPushButton, QRadioButton, QSlider, QVBoxLayout, QWidget)
from Backend.Analysis import saved
from Interface.frame import NoWheel, ToolHeader
from Interface.quality_tool import QualityTool, bulgarian, section, small
from Interface.worker import background

VIEWS = [('counts', 'Покритие'), ('compare', 'Едно до друго'), ('overlay', 'Наслагване'), ('low', 'Слаби зони')]
SPECTRUM = np.array([[40, 100, 255], [20, 190, 100], [245, 225, 30], [255, 140, 20], [230, 35, 55]], float)


def map_rgba(product, seconds=False, palette='gray'):
    """The coverage as RGBA pixels (uncovered pixels are clear), as Beta 1.4 drew it."""
    counts = np.asarray(product['counts'], float)
    grid = np.asarray(product['seconds'], float) if seconds and product.get('seconds') else counts
    values = grid[(counts > 0) & (grid > 0)]
    if not values.size:
        values = np.array([1.0])
    high = values.max()
    low = values.min() if seconds or product.get('continuous') else 1.0
    t = np.clip((grid - low) / ((high - low) or 1), 0, 1)
    if palette == 'spectrum':
        p = np.minimum(3.999, t * 4)
        j = p.astype(int)
        f = (p - j)[..., None]
        rgb = SPECTRUM[j] * (1 - f) + SPECTRUM[j + 1] * f
    else:
        rgb = np.repeat(t[..., None] * 255, 3, axis=2)
    out = np.zeros(counts.shape + (4,), np.uint8)
    out[..., :3] = np.rint(rgb)
    out[..., 3] = np.where(counts > 0, 255, 0)
    return out


def weak_rgba(product, share):
    """Red over the areas with less than `share` % of the largest exposure (stronger where weaker)."""
    counts = np.asarray(product['counts'], float)
    exposure = np.asarray(product['seconds'] if product.get('seconds') else product['counts'], float)
    threshold = max(exposure.max(), 1) * share / 100
    weak = (counts > 0) & (exposure < threshold)
    out = np.zeros(counts.shape + (4,), np.uint8)
    out[weak] = (255, 48, 65, 0)
    out[..., 3][weak] = np.rint(80 + 130 * (1 - exposure[weak] / threshold)).astype(np.uint8)
    return out


def image_of(rgba):
    h, w = rgba.shape[:2]
    data = np.ascontiguousarray(rgba)
    return QImage(data.data, w, h, w * 4, QImage.Format_RGBA8888).copy()


class CoverageMap(QWidget):
    """The map, the averaged preview, or both, fitted into the widget."""
    def __init__(self):
        super().__init__()
        self.mode, self.map, self.average, self.weak, self.alpha = 'counts', None, None, None, .4
        self.setMinimumSize(260, 200)

    def show_images(self, mode, map_image, average, weak, alpha):
        self.mode, self.map, self.average, self.weak, self.alpha = mode, map_image, average, weak, alpha
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor('#191919'))
        if self.map is None:
            p.end()
            return
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        compare = self.mode == 'compare' and self.average is not None
        top = 20 if compare else 0
        boxes = [QRectF(0, top, self.width() / 2 - 3, self.height() - top), QRectF(self.width() / 2 + 3, top, self.width() / 2 - 3, self.height() - top)] \
            if compare else [QRectF(self.rect())]
        w, h = self.map.width(), self.map.height()
        fits = []
        for box in boxes:
            scale = min(box.width() / w, box.height() / h)
            fits.append(QRectF(box.center().x() - w * scale / 2, box.center().y() - h * scale / 2, w * scale, h * scale))
        if compare:
            p.setPen(QColor('#9a9a9a'))
            for box, text in zip(boxes, ('Усреднен преглед', 'Покритие')):
                p.drawText(QRectF(box.left(), 0, box.width(), 18), Qt.AlignCenter, text)
            p.drawImage(fits[0], self.average)
            p.drawImage(fits[1], self.map)
        elif self.mode == 'counts' or self.average is None:
            p.drawImage(fits[0], self.map)
        else:
            p.drawImage(fits[0], self.average)
            if self.mode == 'overlay':
                p.setOpacity(self.alpha)
                p.drawImage(fits[0], self.map)
            elif self.weak is not None:
                p.drawImage(fits[0], self.weak)
        p.end()


class CoverageTool(QWidget):
    status = Signal(str)

    # The same opening to the right and sliding as the quality tool.
    _holder = QualityTool._holder
    _open_chart = QualityTool._open_chart
    _fit_in_area = QualityTool._fit_in_area
    _slide = QualityTool._slide

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.setObjectName('qualitytool')
        self.setAttribute(Qt.WA_StyledBackground)
        self.app = app
        self.ids, self.result, self.made_from, self.task, self.average = [], None, None, None, None
        self.setStyleSheet('QWidget#qleft{background:#252525} QFrame#qsection{border-bottom:1px solid #3a3a3a} QLabel#qhead{font-weight:600;color:#cccccc}'
                           ' QLabel#qhead:disabled{color:#5f5f5f} QWidget#qualitytool{background:#1e1e1e} QComboBox{background:#2a2a2a;'
                           'border:1px solid #3a3a3a;border-radius:4px;padding:1px 4px}')
        left = QWidget()
        left.setObjectName('qleft')
        col = QVBoxLayout(left)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        self.header = ToolHeader('Покритие')
        col.addWidget(self.header)

        box, lay = section('Данни')
        self.files = QLabel('Избери кадри в архива.')
        self.files.setObjectName('muted')
        self.files.setWordWrap(True)
        self.b_run = QPushButton('Изчисли')
        self.b_run.setObjectName('accent')
        self.b_run.setToolTip('Измерва кадрите (запазените измервания се използват) и създава покритието')
        self.progress = QProgressBar()
        self.progress.hide()
        self.phase = QLabel('')
        self.phase.setObjectName('muted')
        self.phase.setWordWrap(True)
        self.phase.hide()
        for w in (self.files, self.b_run, self.progress, self.phase):
            lay.addWidget(w)
        col.addWidget(box)

        self.map_box, lay = section('Карта')
        form = QFormLayout()
        form.setSpacing(3)
        self.kind, self.palette = QComboBox(), QComboBox()
        self.kind.addItem('Брой кадри', 'counts')
        self.kind.addItem('Обща експозиция', 'seconds')
        self.palette.addItem('Черно → бяло', 'gray')
        self.palette.addItem('Синьо → червено', 'spectrum')
        self.palette.setToolTip('Синьо → зелено → жълто → оранжево → червено')
        form.addRow('Показва', self.kind)
        form.addRow('Палитра', self.palette)
        lay.addLayout(form)
        col.addWidget(self.map_box)

        self.adjust_box, lay = section('Настройки')
        self.alpha_label, self.alpha = QLabel(), QSlider(Qt.Horizontal)
        self.alpha.setRange(0, 100)
        self.alpha.setValue(40)
        self.low_label, self.low = QLabel(), QSlider(Qt.Horizontal)
        self.low.setRange(5, 80)
        self.low.setValue(25)
        self.low.setToolTip('Предупреждение под този дял от максималната експозиция')
        for w in (self.alpha_label, self.alpha, self.low_label, self.low):
            lay.addWidget(w)
        for label in (self.alpha_label, self.low_label):
            label.setWordWrap(True)  # the column is narrow; long settings go on two lines, never cut
        col.addWidget(self.adjust_box)

        self.save_box, lay = section('Запазване')
        self.b_save = small('Запази…', 'В архива „Анализи“ или до стак')
        lay.addWidget(self.b_save)
        col.addWidget(self.save_box)
        col.addStretch(1)
        for combo in left.findChildren(QComboBox):
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(8)
            combo.setFocusPolicy(Qt.StrongFocus)
        self._no_wheel = NoWheel(self)
        for w in left.findChildren(QComboBox) + left.findChildren(QSlider):
            w.installEventFilter(self._no_wheel)
        left.setFixedWidth(250)

        # Right: the four views over the map, a note under it. Hidden until there is a coverage.
        self.right_part = QWidget()
        right = QHBoxLayout(self.right_part)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        line = QFrame()
        line.setObjectName('divider')
        line.setFixedWidth(1)
        right.addWidget(line)
        body = QVBoxLayout()
        body.setContentsMargins(8, 6, 8, 6)
        body.setSpacing(5)
        tabs = QHBoxLayout()
        tabs.setSpacing(4)
        self.views = QButtonGroup(self)
        for i, (key, text) in enumerate(VIEWS):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.setProperty('view', key)
            b.setStyleSheet('QPushButton{padding:3px 10px} QPushButton:checked{background:#3584e4;color:white}')
            self.views.addButton(b, i)
            tabs.addWidget(b)
        tabs.addStretch(1)
        body.addLayout(tabs)
        self.map = CoverageMap()
        body.addWidget(self.map, 1)
        self.warning = QLabel()
        self.warning.setWordWrap(True)
        self.warning.setStyleSheet('color:#e0b050')
        self.warning.hide()
        self.note = QLabel()
        self.note.setObjectName('muted')
        self.note.setWordWrap(True)
        body.addWidget(self.warning)
        body.addWidget(self.note)
        right.addLayout(body, 1)
        self.right_part.hide()
        self.wide = 900
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(left)
        row.addWidget(self.right_part, 1)

        self.b_run.clicked.connect(self.run)
        self.b_save.clicked.connect(self.save)
        for c in (self.kind, self.palette):
            c.currentIndexChanged.connect(self.draw)
        for s in (self.alpha, self.low):
            s.valueChanged.connect(self.draw)
        self.views.idToggled.connect(lambda _, on: on and self.draw())
        self.set_files([])

    # Data
    def set_files(self, ids):
        self.ids = list(ids)
        self.files.setText(f'{len(self.ids)} кадъра от архива' if self.ids else 'Избери кадри в архива.')
        self.draw()

    def _objects(self):
        try:
            return [o or 'без обект' for o in self.app.catalog.objects_of(self.ids)]
        except Exception:
            return []

    def _states(self):
        has = self.result is not None
        self.b_run.setEnabled(bool(self.ids) and self.task is None)
        for box in (self.map_box, self.adjust_box, self.save_box):
            box.setEnabled(has)
        self._open_chart(has)

    def view(self):
        return VIEWS[max(0, self.views.checkedId())][0]

    # Computing: measure (saved measurements are reused), then the coverage
    def run(self):
        if not self.ids:
            return
        objects = self._objects()
        if len(objects) > 1:
            ask = QMessageBox(QMessageBox.Warning, 'Различни обекти', 'Избраните кадри са от различни обекти:\n' + ', '.join(objects[:8])
                              + (' …' if len(objects) > 8 else '') + '\n\nПокритието ги събира в една карта. Да се изчислят ли заедно?', parent=self)
            go = ask.addButton('Добави въпреки това', QMessageBox.AcceptRole)
            ask.addButton('Откажи', QMessageBox.RejectRole)
            ask.exec()
            if ask.clickedButton() is not go:
                return
        self.made_from = sorted(self.ids)
        self._start('python.analysis.run', dict(ids=list(self.ids), force=False, kind='frames'), self._measured)

    def _measured(self, report):
        chosen = [r['id'] for r in report['frames'] if r.get('decision') != 'excluded']
        self._start('python.analysis.coverage', dict(resultId=report['id'], ids=chosen), self._covered)

    def _covered(self, result):
        self.result = result
        try:
            data = self.app.quality.coverage_image(result['averageAsset'])
            self.average = QImage.fromData(data, 'PNG')
        except Exception:
            self.average = None
        self.draw()

    def _start(self, method, params, then):
        try:
            started = self.app.call(method, params)
        except Exception as error:
            self._stop(str(error))
            return
        self.task, self.then = started['taskId'], then
        self.progress.setValue(0)
        self.progress.show()
        self.phase.show()
        self._states()
        if not getattr(self, 'timer', None):
            self.timer = QTimer(self, interval=250, timeout=self._poll)
        self.timer.start()

    def _poll(self):
        with self.app.jobs.lock:
            task = dict(self.app.jobs.tasks[self.task])
        self.progress.setValue(int(task.get('progress', 0) * 100))
        self.phase.setText(task.get('phase', ''))
        if task['state'] not in ('completed', 'blocked', 'cancelled'):
            return
        session = getattr(self.app, 'session', None)
        if session is not None and session.active:  # the shared analysis frees itself a moment after its task ends
            return
        self.timer.stop()
        self.task = None
        if task['state'] == 'completed':
            self.progress.hide()
            self.phase.hide()
            self.then(task['result'])
        else:
            self._stop(task.get('problem') or 'Изчисляването спря.')
        self._states()

    def _stop(self, text):
        self.task = None
        self.progress.hide()
        self.phase.setText(text)
        self.phase.show()
        self._states()

    # Drawing
    def draw(self, *_):
        self._states()
        r = self.result
        self.alpha_label.setText(f'Прозрачност на наслагването · {self.alpha.value()} %')
        self.low_label.setText(f'Слаби зони под {self.low.value()} % от най-голямата експозиция')
        if r is None:
            return
        mode = self.view()
        map_image = image_of(map_rgba(r, self.kind.currentData() == 'seconds', self.palette.currentData()))
        missing = r.get('exposureKnown') is False
        weak = None if missing else image_of(weak_rgba(r, self.low.value()))
        self.map.show_images(mode, map_image, self.average, weak, self.alpha.value() / 100)
        warnings = []
        if self.made_from is not None and sorted(self.ids) != self.made_from:
            warnings.append('Изборът в архива е сменен след изчисляването. Натисни „Изчисли“ за новия избор.')
        if mode == 'low' and missing:
            warnings.append(f"Липсва експозиция за {r.get('unknownExposures') or 0} кадъра. Слабите зони не се показват; допълни данните и изчисли отново.")
        self.warning.setText('\n'.join(warnings))
        self.warning.setVisible(bool(warnings))
        self.note.setText(f"{'От запазеното покритие · ' if r.get('cached') else ''}{r['width']} × {r['height']} px · {r['frames']} кадъра · "
                          f"{r.get('skipped') or 0} без общо разположение")
        self.note.setToolTip(r.get('note') or '')

    def map_png(self):
        buffer = QBuffer()
        buffer.open(QIODevice.WriteOnly)
        self.map.grab().save(buffer, 'PNG')
        return bytes(buffer.data())

    # Saving
    def obj(self):
        objects = self._objects()
        return objects[0] if len(objects) == 1 else ('Няколко обекта' if objects else 'Без обект')

    def save(self):
        d = CoverageSaveDialog(self.app, self.obj(), self)
        if d.exec() != QDialog.Accepted:
            return
        if d.beside.isChecked():
            stack = d.stacks.currentData()
            try:
                result = self.app.call('python.analysis.coverage.attach', dict(resultId=self._report_id(), stackId=stack))
                self.status.emit('Маската е до стака: ' + result['path'])
            except Exception as error:
                QMessageBox.warning(self, 'Запази до стак', str(error))
            return
        result, chart, name, obj, root = dict(self.result), self.map_png(), d.name.text().strip() or d.default, self.obj(), d.archive['path']
        background(lambda: saved.save_coverage(result, root, name, obj, chart),
                   lambda out: self.status.emit('Покритието е в архива: ' + out['folder']),
                   lambda e: QMessageBox.warning(self, 'Запази в архива', e))

    def _report_id(self):
        """The analysis the coverage was made from (the engine keeps it with the coverage)."""
        for ident, report in self.app.quality.results.items():
            if report.get('coverageKey') == self.result.get('key'):
                return ident
        raise ValueError('Анализът на покритието вече не е зареден. Изчисли го отново.')


class CoverageSaveDialog(QDialog):
    """A small window: into the "Анализи" archive (Покритие/<object>/…) or beside a stack."""
    def __init__(self, app, obj, parent=None):
        super().__init__(parent)
        self.app, self.obj = app, obj
        self.setWindowTitle('Запази покритието')
        self.archive = saved.archive_of(app.settings.value.get('archives', []))
        self.default = f'{obj} · покритие'
        lay = QVBoxLayout(self)
        lay.setSpacing(5)
        self.name = QLineEdit(self.default)
        lay.addWidget(self.name)
        self.in_archive = QRadioButton('В архива „Анализи“')
        self.in_archive.setChecked(True)
        self.target = QLabel()
        self.target.setObjectName('muted')
        self.target.setWordWrap(True)
        self.create = small('Създай архив „Анализи“', 'До другите архиви')
        self.create.clicked.connect(self._create)
        self.beside = QRadioButton('До стак (маска .coverage.fits)')
        self.stacks = QComboBox()
        try:
            rows = app.call('python.archive.query', dict(filters=dict(archive='stacks'))).get('rows', [])
        except Exception:
            rows = []
        for r in rows:
            self.stacks.addItem(f"{r.get('name')} · {r.get('object') or '—'}", r['id'])
        part = QVBoxLayout()
        part.setContentsMargins(20, 0, 0, 4)
        part.addWidget(self.target)
        part.addWidget(self.create)
        lay.addWidget(self.in_archive)
        lay.addLayout(part)
        lay.addWidget(self.beside)
        stack_part = QHBoxLayout()
        stack_part.setContentsMargins(20, 0, 0, 0)
        stack_part.addWidget(self.stacks)
        lay.addLayout(stack_part)
        self.buttons = bulgarian(QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)
        for r in (self.in_archive, self.beside):
            r.toggled.connect(self._show)
        self.setFixedWidth(330)
        self._show()

    def _create(self):
        record = saved.new_archive(self.app.settings.value.get('archives', []))
        if QMessageBox.question(self, 'Архив „Анализи“', f"Да се създаде ли архив „Анализи“ в\n{record['path']}?") != QMessageBox.Yes:
            return
        try:
            from pathlib import Path
            Path(record['path']).mkdir(parents=True, exist_ok=True)
            self.app.save_settings(dict(archives=copy.deepcopy(self.app.settings.value['archives']) + [record]))
        except Exception as error:
            QMessageBox.warning(self, 'Архив „Анализи“', str(error))
            return
        self.archive = saved.archive_of(self.app.settings.value.get('archives', []))
        self._show()

    def _show(self, *_):
        a, archive = self.archive, self.in_archive.isChecked()
        self.target.setEnabled(archive)
        self.stacks.setEnabled(not archive)
        self.create.setVisible(archive and not a)
        self.buttons.button(QDialogButtonBox.Save).setEnabled(bool(a) if archive else self.stacks.count() > 0)
        if not self.stacks.count():  # nothing to put it beside
            self.beside.setText('До стак · няма стакове в архива')
            self.beside.setEnabled(False)
            self.stacks.hide()
        self.target.setText(f"{a['name']} › Покритие › {saved.clean(self.obj, 'Без обект')}\nв Карти, Диаграми и Данни" if a else 'Още няма архив „Анализи“.')
