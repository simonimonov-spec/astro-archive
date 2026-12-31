"""The "Plate solver" tool (chosen variant 1): settings and files on the left, the picture on the right.

It keeps every function of the Beta 1.4 plate solver:
- "Реши" solves the chosen pictures one after another (up to 200). A hint is needed:
  coordinates in the header or an object name (Sesame); the stars come online from Gaia;
- the files with ✓ / ✗ / … (the reason of a ✗ in its tooltip); the view follows the work
  until a file is picked;
- the picture with the RA/Dec grid and its labels, constellation lines and names, named
  stars and objects, each with its own switch;
- the result: time, RA, Dec, scale, rotation (mirrored), field, constellation, matched stars;
- a press on the picture tells what stands there, from the catalogues and from the frame itself; the wheel brings it closer;
- "Подсказка от хедъра", and "Запиши в хедъра" (off at every start, with a warning).
"""
from __future__ import annotations
from pathlib import Path
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QCheckBox, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QProgressBar, QVBoxLayout, QWidget
from Interface.fields import Fields, headed
from Interface.frame import ToolHeader
from Interface.quality_tool import STYLE, QualityTool
from Interface.rail import Rail
from Interface.sky_card import arc, hours, number
from Interface.sky_view import SkyView
from Interface.worker import background

LIMIT = 200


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


class SolverTool(QWidget):
    status = Signal(str)

    # The same opening to the right as the quality tool.
    _holder = QualityTool._holder
    _open_chart = QualityTool._open_chart
    _fit_in_area = QualityTool._fit_in_area
    NARROW = QualityTool.NARROW

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.setObjectName('qualitytool')
        self.setAttribute(Qt.WA_StyledBackground)
        self.app = app
        self.ids, self.names, self.results, self.selected, self.follow = [], {}, {}, '', True
        self.queue, self.task, self.reading = [], None, None
        self.setStyleSheet(STYLE + 'QListWidget{background:#1f1f20;border:none;border-radius:6px;padding:3px;outline:0}'
                           'QListWidget::item{padding:4px 6px;border-radius:4px} QListWidget::item:selected{background:#28456b;color:#ffffff}')
        self.header = ToolHeader('Plate solver')
        self.header.picture.hide()  # the rail beside it has the sign of the tool
        rail = self.rail = Rail(self.header.icon)
        self.b_solve = rail.add('sky', 'Реши', 'Реши всички снимки', self.solve_all, blue=True)
        rail.line()
        # What is drawn over the picture: blue while it is shown
        self.c_grid, self.c_lines, self.c_names = (rail.add(icon, word, f'{name}: покажи или скрий върху снимката', checkable=True) for icon, word, name in (
            ('radec', 'Мрежа', 'Мрежа RA / Dec'), ('figure', 'Съзвездия', 'Фигури на съзвездията'), ('named', 'Обекти', 'Звезди и обекти')))
        for b in (self.c_grid, self.c_lines, self.c_names):
            b.setChecked(True)

        page = self.fields = Fields()
        self.files, self.progress, self.phase, self.list = QLabel(), QProgressBar(), QLabel(), QListWidget()
        self.progress.setFormat('%v от %m')  # files solved, not a percentage
        self.progress.hide()
        self.list.setMinimumHeight(120)
        self.list.setTextElideMode(Qt.ElideLeft)  # the end of the name tells the frames apart
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        page.section('Кадри').note(self.files).put(self.progress).note(self.phase).put(self.list, fills=True)
        self.phase.hide()
        self.c_hint, self.c_write = QCheckBox('Използвай хедъра'), QCheckBox('Запиши координатите в хедъра')
        self.c_hint.setChecked(True)
        self.write_note = QLabel('Координатите ще се запишат във FITS файловете при решаването.')
        self.options_box = page.section('Решаване').tick(self.c_hint, tip='Подсказка от хедъра: координати или име на обект. Без подсказка снимката не се решава.')
        self.options_box.tick(self.c_write).note(self.write_note)
        self.write_note.setStyleSheet('color:#e0b050')
        self.write_note.hide()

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
        self.wide = 1022
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self.rail)
        row.addWidget(headed(self.header, page))
        row.addWidget(self.right_part, 1)

        self.answers, self.heard = [], 0   # what is known about the pressed place
        self.hearing = QTimer(self, interval=60, timeout=self._hear)
        self.sky.pressed.connect(self._press)
        self.sky.closer.connect(self._sharpen)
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
                self.names[ident] = Path(self.app.catalog.place(ident)).name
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
        for box in (self.list, self.c_grid, self.c_lines, self.c_names, self.options_box):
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
                (r['error'] if r else 'Натисни „Реши“. Нужен е интернет: звездите идват от каталога Gaia.')
            self.sky.show_result(None, text)
            self.result.setText(name)
            return
        self.sky.show_result(r)
        self.result.setText(result_text(r))

    # A press on the picture
    def _press(self, x, y, reach):
        self.answers, self.heard = self.app.tool_solver.press(self.selected, self.sky.result['wcs'], x, y, reach), 0
        self.hearing.start()

    def _hear(self):
        """The answer comes in two parts: what is measured at once, the names when the catalogues have answered."""
        if not self.sky.place:   # the card was closed, or another picture is shown
            self.hearing.stop()
        elif len(self.answers) > self.heard:
            self.heard = len(self.answers)
            answer = self.answers[self.heard - 1]
            self.sky.show_answer(answer)
            if not answer['waiting']:
                self.hearing.stop()

    def _sharpen(self):
        """The preview is too small to be brought closer: the file is read with all its pixels."""
        result, ident = self.sky.result, self.selected
        if self.reading is not result and result.get('levels'):
            self.reading = result
            background(lambda: self.app.viewer.full(self.app.catalog.path(ident), result['levels']), lambda pixels: self.reading is result and self.sky.sharpen(result, pixels))

    def hideEvent(self, event):
        """Closed or minimized: the catalogues and the big picture leave the memory."""
        super().hideEvent(event)
        self.hearing.stop()
        self.app.tool_solver.leave()
        self.sky.forget()
        self.sky.full = self.sky.pixels = self.reading = None

    def showEvent(self, event):
        super().showEvent(event)
        if self.sky.zoom:   # shown again as it was left
            self._sharpen()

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
