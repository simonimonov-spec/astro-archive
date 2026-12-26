"""The "Plate solver" tool (chosen variant 1): settings and files on the left, the picture on the right.

It keeps every function of the Beta 1.4 plate solver:
- "Реши всички" solves the chosen pictures one after another (up to 200). A hint is needed:
  coordinates in the header or an object name (Sesame); the stars come online from Gaia;
- the files with ✓ / ✗ / … (the reason of a ✗ in its tooltip); the view follows the work
  until a file is picked;
- the picture with the RA/Dec grid and its labels, constellation lines and names, named
  stars and objects, each with its own switch;
- the result: time, RA, Dec, scale, rotation (mirrored), field, constellation, matched stars;
- "Подсказка от хедъра", and "Запиши в хедъра" (off at every start, with a warning).
"""
from __future__ import annotations
import base64
from pathlib import Path
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QCheckBox, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QProgressBar, QPushButton, QVBoxLayout, QWidget
from Interface.frame import ToolHeader
from Interface.quality_tool import QualityTool, section

LIMIT = 200


def hours(degrees):
    total = round(((degrees % 360) + 360) % 360 / 15 * 3600)
    return f'{total // 3600 % 24:02d}h {total // 60 % 60:02d}m {total % 60:02d}s'


def arc(degrees, seconds=True):
    total = round(abs(degrees) * 3600)
    text = f"{'−' if degrees < 0 else '+'}{total // 3600:02d}° {total // 60 % 60:02d}′"
    return text + (f' {total % 60:02d}″' if seconds else '')


def number(value, digits=1):
    return f'{value:.{digits}f}'.replace('.', ',')


def field(degrees):
    return number(degrees) + '°' if degrees >= 1 else number(degrees * 60, 0) + '′'


def result_text(r):
    """The result in one line under the picture."""
    w = r['wcs']
    parts = [f"RA {hours(w['centreRa'])}", f"Dec {arc(w['centreDec'])}", f"{number(w['scale'], 2)}″/px",
             f"завъртане {number(w['rotation'])}°" + (' · огледално' if w.get('flipped') else ''),
             f"поле {field(w['width'])} × {field(w['height'])}", r.get('constellation') or '—',
             f"звезди {r['matched']} от {r['stars']} · {number(r['rms'])}″", f"за {number(r['seconds'])} с"]
    if r.get('written'):
        parts.append('записано в хедъра · оригиналът е запазен в ' + r['backup'])
    return '  ·  '.join(parts)


class SkyView(QWidget):
    """The picture fitted into the widget with the solved sky drawn over it."""
    def __init__(self):
        super().__init__()
        self.image, self.result, self.message = None, None, 'Натисни „Реши всички“. Нужен е интернет: звездите идват от каталога Gaia.'
        self.grid = self.lines = self.names = True
        self.setMinimumSize(300, 220)

    def show_result(self, result, message=''):
        self.result, self.message = result, message
        self.image = None
        if result and str(result.get('image', '')).startswith('data:image'):
            self.image = QImage.fromData(base64.b64decode(result['image'].split(',', 1)[1]), 'PNG')
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor('#0d0f14'))
        r = self.result
        if self.image is None or self.image.isNull() or not r:
            p.setPen(QColor('#9a9a9a'))
            p.drawText(self.rect().adjusted(20, 20, -20, -20), Qt.AlignCenter | Qt.TextWordWrap, self.message)
            p.end()
            return
        width, height = r['size']
        scale = min(self.width() / width, self.height() / height)
        box = QRectF((self.width() - width * scale) / 2, (self.height() - height * scale) / 2, width * scale, height * scale)
        p.drawImage(box, self.image)
        p.setClipRect(box)
        at = lambda x, y: QPointF(box.left() + x * scale, box.top() + y * scale)
        size = max(10.0, height / 42 * scale)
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

        def label(x, y, text, colour, gap=0.0):
            point, gap = at(x, y), gap * scale
            metrics = p.fontMetrics()
            advance = metrics.horizontalAdvance(text)
            left = point.x() + gap
            if left + advance > box.right():  # it would run off the picture: the name goes to the left of its point
                left = point.x() - gap - advance
            place = QRectF(left, point.y() - metrics.ascent(), advance, metrics.height())
            if any(place.intersects(other) for other in taken):
                return False
            taken.append(place)
            p.setPen(QColor(colour))
            p.drawText(QPointF(left, point.y()), text)
            return True

        overlay = r.get('overlay') or {}
        if self.grid:
            for line in overlay.get('grid', []):
                pieces(line['points'], QPen(QColor(120, 170, 255, 110), 1))
                inside = [q for q in line['points'] if q and 0 <= q[0] <= width and 0 <= q[1] <= height]
                if inside:  # declination named at the left edge, right ascension at the bottom
                    x, y = max(inside, key=lambda q: q[1]) if line['kind'] == 'ra' else min(inside, key=lambda q: q[0])
                    text = hours(line['value'])[:7] if line['kind'] == 'ra' else arc(line['value'], False)
                    label(x, y - height / 42 * .4, text, '#8fb4ff', height / 42 * .3)
        if self.lines:
            for line in overlay.get('lines', []):
                pieces(line, QPen(QColor(240, 179, 90, 150), 1.2))
        for item in overlay.get('labels', []):
            kind = item['kind']
            if (kind == 'constellation' and not self.lines) or (kind != 'constellation' and not self.names):
                continue
            point = at(item['x'], item['y'])
            name = f"{item['name']} · {item['alt']}" if kind == 'object' and item.get('alt') and item['alt'] != item['name'] else item['name']
            colour = {'constellation': '#f0c98a', 'star': '#e6e6e6', 'object': '#f0b35a'}[kind]
            if not label(item['x'], item['y'] + height / 42 * .35, name, colour, 0 if kind == 'constellation' else height / 42 * 1.4):
                continue  # the same object under another name (M16 and M 16) is drawn once
            if kind == 'object':
                p.setPen(QPen(QColor('#f0b35a'), 1.2))
                p.drawEllipse(point, size * 1.2, size * 1.2)
            elif kind == 'star':
                p.setPen(QPen(QColor('#e6e6e6'), 1))
                p.drawEllipse(point, size * .5, size * .5)
        p.end()


class SolverTool(QWidget):
    status = Signal(str)

    # The same opening to the right as the quality tool.
    _holder = QualityTool._holder
    _open_chart = QualityTool._open_chart
    _fit_in_area = QualityTool._fit_in_area

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.setObjectName('qualitytool')
        self.setAttribute(Qt.WA_StyledBackground)
        self.app = app
        self.ids, self.names, self.results, self.selected, self.follow = [], {}, {}, '', True
        self.queue, self.task = [], None
        self.setStyleSheet('QWidget#qleft{background:#252525} QFrame#qsection{border-bottom:1px solid #3a3a3a} QLabel#qhead{font-weight:600;color:#cccccc}'
                           ' QLabel#qhead:disabled{color:#5f5f5f} QWidget#qualitytool{background:#1e1e1e}'
                           ' QListWidget{background:#202020;border:1px solid #333;border-radius:4px}')
        left = QWidget()
        left.setObjectName('qleft')
        col = QVBoxLayout(left)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        self.header = ToolHeader('Plate solver')
        col.addWidget(self.header)

        box, lay = section('Данни')
        self.files = QLabel()
        self.files.setObjectName('muted')
        self.files.setWordWrap(True)
        self.b_solve = QPushButton('Реши всички')
        self.b_solve.setObjectName('accent')
        self.progress = QProgressBar()
        self.progress.setFormat('%v от %m')  # files solved, not a percentage
        self.progress.hide()
        self.phase = QLabel()
        self.phase.setObjectName('muted')
        self.phase.setWordWrap(True)
        self.phase.hide()
        for w in (self.files, self.b_solve, self.progress, self.phase):
            lay.addWidget(w)
        col.addWidget(box)

        self.list_box, lay = section('Файлове')
        self.list = QListWidget()
        self.list.setMinimumHeight(80)
        lay.addWidget(self.list, 1)
        col.addWidget(self.list_box, 1)

        self.show_box, lay = section('Показване')
        self.c_grid, self.c_lines, self.c_names = QCheckBox('Мрежа RA / Dec'), QCheckBox('Съзвездия'), QCheckBox('Звезди и обекти')
        for c in (self.c_grid, self.c_lines, self.c_names):
            c.setChecked(True)
            lay.addWidget(c)
        col.addWidget(self.show_box)

        self.options_box, lay = section('Настройки')
        self.c_hint = QCheckBox('Подсказка от хедъра')
        self.c_hint.setChecked(True)
        self.c_hint.setToolTip('Координати или име на обект от хедъра. Без подсказка снимката не се решава.')
        self.c_write = QCheckBox('Запиши координатите в хедъра')
        self.write_note = QLabel('Координатите ще се запишат във FITS файловете при решаването.')
        self.write_note.setWordWrap(True)
        self.write_note.setStyleSheet('color:#e0b050')
        self.write_note.hide()
        for w in (self.c_hint, self.c_write, self.write_note):
            lay.addWidget(w)
        col.addWidget(self.options_box)
        for w in left.findChildren(QCheckBox) + left.findChildren(QLabel):
            w.setMinimumWidth(0)
        left.setFixedWidth(250)

        self.right_part = QWidget()
        right = QHBoxLayout(self.right_part)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        line = QFrame()
        line.setObjectName('divider')
        line.setFixedWidth(1)
        right.addWidget(line)
        body = QVBoxLayout()
        body.setContentsMargins(6, 6, 6, 6)
        body.setSpacing(5)
        self.sky = SkyView()
        body.addWidget(self.sky, 1)
        self.result = QLabel()
        self.result.setObjectName('muted')
        self.result.setWordWrap(True)
        self.result.setTextInteractionFlags(Qt.TextSelectableByMouse)  # the coordinates can be copied
        body.addWidget(self.result)
        right.addLayout(body, 1)
        self.right_part.hide()
        self.wide = 960
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(left)
        row.addWidget(self.right_part, 1)

        self.b_solve.clicked.connect(self.solve_all)
        self.list.currentRowChanged.connect(self._picked)
        for c in (self.c_grid, self.c_lines, self.c_names):
            c.toggled.connect(self._layers)
        self.c_write.toggled.connect(self.write_note.setVisible)
        self.set_files([])

    # Files
    def set_files(self, ids):
        if self.task is not None:  # the running work keeps its own files
            return
        self.ids = list(ids)[:LIMIT]
        self.names = {}
        for ident in self.ids:
            try:
                self.names[ident] = Path(self.app.catalog.path(ident)).name
            except Exception:
                self.names[ident] = ident
        self.results = {k: v for k, v in self.results.items() if k in self.names}
        if self.selected not in self.names:
            self.selected = self.ids[0] if self.ids else ''
        more = f' (първите {LIMIT})' if len(ids) > LIMIT else ''
        self.files.setText(f'{len(self.ids)} снимки от архива{more}' if self.ids else 'Избери снимки в архива.')
        self.refresh()

    def _states(self):
        busy = self.task is not None or bool(self.queue)
        self.b_solve.setEnabled(bool(self.ids) and not busy)
        for box in (self.list_box, self.show_box, self.options_box):
            box.setEnabled(bool(self.ids))
        self.c_write.setEnabled(not busy)
        self.c_hint.setEnabled(not busy)
        self._open_chart(bool(self.results))

    def _list(self):
        self.list.blockSignals(True)
        self.list.clear()
        for ident in self.ids:
            r = self.results.get(ident)
            mark = '' if r is None else ' …' if r.get('busy') else ' ✗' if r.get('error') else ' ✓'
            item = QListWidgetItem(self.names[ident] + mark)
            item.setData(Qt.UserRole, ident)
            if r and r.get('error'):
                item.setForeground(QColor('#ef6262'))
                item.setToolTip(r['error'])
            elif r and not r.get('busy'):
                item.setForeground(QColor('#5fd39a'))
            self.list.addItem(item)
            if ident == self.selected:
                self.list.setCurrentItem(item)
        self.list.blockSignals(False)

    def _picked(self, row):
        item = self.list.item(row)
        if item is not None:
            self.selected, self.follow = item.data(Qt.UserRole), False
            self.refresh()

    def _layers(self):
        self.sky.grid, self.sky.lines, self.sky.names = self.c_grid.isChecked(), self.c_lines.isChecked(), self.c_names.isChecked()
        self.sky.update()

    def refresh(self):
        self._list()
        self._states()
        r, name = self.results.get(self.selected), self.names.get(self.selected, '')
        if r is None or r.get('busy') or r.get('error'):
            text = (f"Решавам {name}…" + (f" · {r['phase']}" if r.get('phase') else '')) if r and r.get('busy') else \
                (r['error'] if r else 'Натисни „Реши всички“. Нужен е интернет: звездите идват от каталога Gaia.')
            self.sky.show_result(None, text)
            self.result.setText(name)
            return
        self.sky.show_result(r)
        self.result.setText(result_text(r))

    # Solving, one file after another
    def solve_all(self):
        if not self.ids or self.task is not None:
            return
        self.follow = True
        self.queue = list(self.ids)
        self.progress.setRange(0, len(self.queue))
        self.progress.setValue(0)
        self.progress.show()
        self._next()

    def _next(self):
        if not self.queue:
            self.task = None
            self.progress.hide()
            self.phase.hide()
            done = sum(1 for r in self.results.values() if not r.get('error') and not r.get('busy'))
            self.status.emit(f'Plate solver: решени {done} от {len(self.ids)}')
            self.refresh()
            return
        ident = self.queue.pop(0)
        self.current = ident
        self.results[ident] = dict(busy=True)
        if self.follow:
            self.selected = ident
        try:
            self.task = self.app.call('tools.solver.solve', dict(id=ident, useHeader=self.c_hint.isChecked(), write=self.c_write.isChecked()))['taskId']
        except Exception as error:
            self.results[ident] = dict(error=str(error))
            self.task = None
            QTimer.singleShot(0, self._next)
            return
        self.refresh()
        if not getattr(self, 'timer', None):
            self.timer = QTimer(self, interval=250, timeout=self._poll)
        self.timer.start()

    def _poll(self):
        with self.app.jobs.lock:
            task = dict(self.app.jobs.tasks[self.task])
        busy = self.results.get(self.current, {})
        if task['state'] not in ('completed', 'blocked', 'cancelled'):
            if busy.get('phase') != task.get('phase'):
                busy['phase'] = task.get('phase', '')
                if self.selected == self.current:
                    self.refresh()
            return
        self.timer.stop()
        self.task = None
        if task['state'] == 'completed':
            self.results[self.current] = task['result'] or dict(error='Няма отговор.')
        else:
            self.results[self.current] = dict(error=task.get('problem') or 'Решаването спря.')
        self.progress.setValue(self.progress.value() + 1)
        self._next()
