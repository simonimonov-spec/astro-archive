"""The "Качество на кадрите" tool, laid out as PixInsight's SubframeSelector (chosen variant 2).

Left: a rail with everything that can be done, beside it a column with the settings only (the frames,
the chart, what is shown, the plugins, the star detection). Right: the chart over the full table.
It keeps every function of the Beta 1.4 tool except the coverage, which is a tool of its own.
It opens only as a window in the work area. "Най-лошите" opens the first of the worst frames
in the work area with buttons to step through them; the chart rings the frame that is open.
Analyses are saved into the archive made from the "Анализи" template.
"""
from __future__ import annotations
import calendar, copy, json, math, time
from pathlib import Path
from PySide6.QtCore import QSize, QBuffer, QEasingCurve, QIODevice, QPropertyAnimation, Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMenu, QMessageBox, QProgressBar, QPushButton, QRadioButton,
                               QSpinBox, QSplitter, QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget)
from Backend.Analysis import saved
from Interface import icons, theme
from Interface.fields import Fields, fill, headed
from Interface.quality_chart import NIGHT_COLOURS, QualityChart, score_colour
from Interface.worker import background, frame_path
from Interface.frame import ToolHeader, held
from Interface.rail import Rail

# key, label, shown without "Разширени показатели" (the Beta 1.4 glossary)
METRICS = [('fwhm', 'FWHM X [px]', True), ('fwhmY', 'FWHM Y [px]', True), ('roundness', 'Кръглост', True),
           ('stars', 'Брой звезди', True), ('background', 'Фон', True), ('weightedFwhm', 'wFWHM [px]', True),
           ('shiftX', 'X Position [px]', True), ('shiftY', 'Y Position [px]', True), ('hfr', 'HFR [px]', False),
           ('eccentricity', 'Ексцентрицитет', False), ('noise', 'Шум', False), ('peakSnr', 'Пиков SNR', False)]
STYLE = 'QWidget#qualitytool{background:#1e1e1e}'
KINDS = (('fwhm', 'fwhmY', 'weightedFwhm', 'hfr', 'roundness', 'eccentricity'), ('stars', 'peakSnr', 'background', 'noise'), ('shiftX', 'shiftY'))  # in the list: the stars' shape, the light, the place
WIDTHS = {'fwhm', 'fwhmY', 'hfr', 'weightedFwhm'}  # shown in arcseconds when asked
X_AXES = [('frameIndex', 'Кадър'), ('observed', 'Време')] + [(k, l) for k, l, _ in METRICS]
COLOURS = [('plot', 'Стандартна крива'), ('classic', 'По стандартна оценка'), ('night', 'По вечер')]
AI_COLOUR = ('ai', 'По AI индекс')  # only when a plugin (the AI inspector) measured the frames
DECISION = {'approved': 'Одобрен', 'review': 'За преглед', 'excluded': 'Изключен'}


def classic_scores(frames, config):
    """Standard score, 0..100, ranked within each comparable group (a port of Beta 1.4's quality-score.js)."""
    weights = config.get('weights') or {}
    groups, scores = {}, {}
    for r in frames:
        m = r.get('meta') or {}
        groups.setdefault((m.get('telescope'), m.get('object'), m.get('night'), m.get('filter'), m.get('exposure')), []).append(r)
        scores[r['id']] = None
    for group in groups.values():
        acc = {r['id']: [0.0, 0.0, 0] for r in group}
        for key in ('fwhm', 'fwhmY', 'roundness', 'stars', 'background'):
            weight = float(weights.get(key, 0) or 0)
            values = sorted(((abs(1 - r[key]) if key == 'roundness' else r[key]), r['id']) for r in group
                            if isinstance(r.get(key), (int, float)) and math.isfinite(r[key]))
            if weight <= 0 or len(values) < 3:
                continue
            start = 0
            while start < len(values):
                end = start + 1
                while end < len(values) and values[end][0] == values[start][0]:
                    end += 1
                rank = (start + end - 1) / 2 / (len(values) - 1)
                value = 100 * (rank if key == 'stars' else 1 - rank)
                for i in range(start, end):
                    a = acc[values[i][1]]
                    a[0] += value * weight
                    a[1] += weight
                    a[2] += 1
                start = end
        for ident, (total, weight, count) in acc.items():
            if count >= 2 and weight > 0:
                scores[ident] = round(total / weight, 1)
    return scores


def ai_index(row):
    """The AI inspector's index, when a plugin measured one."""
    for v in (row.get('inspectionMetrics') or {}).values():
        if isinstance(v, dict) and isinstance(v.get('quality'), (int, float)):
            return v
    return {}


COUNTS = {'stars'}  # whole numbers, never "91,00"


def number(value, digits=2):
    if not isinstance(value, (int, float)) or not math.isfinite(value):
        return '—'
    if isinstance(value, int) or float(value).is_integer() and digits == 0:
        return str(int(value))
    return (f'{value:.0f}' if abs(value) >= 1000 else f'{value:.{digits}f}').replace('.', ',')


def bulgarian(box):
    """Qt's standard buttons say Save/Cancel; the program speaks Bulgarian."""
    for which, text in ((QDialogButtonBox.Save, 'Запази'), (QDialogButtonBox.Cancel, 'Отказ'), (QDialogButtonBox.Ok, 'Добре')):
        if box.button(which):
            box.button(which).setText(text)
    return box


def small(text, tip=''):
    b = QPushButton(text)
    b.setToolTip(tip or text)
    b.setStyleSheet('padding:3px 8px')
    return b


class QualityTable(QTableWidget):
    """The frames under the chart. The frame shown elsewhere is a blue row; pointing at another one, choosing a row
    or a new decision draws only the rows it is about."""
    picked = Signal(list)  # the ids of the rows the user chose
    HERE = QColor('#15539e')

    def __init__(self):
        super().__init__()
        self.cells, self.at, self.here = None, {}, None
        self.setWordWrap(False)  # names and dates in one line, never cut at a space
        self.itemSelectionChanged.connect(lambda: self.picked.emit(self.chosen()))
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(20)
        self.setAlternatingRowColors(True)
        self.setContextMenuPolicy(Qt.CustomContextMenu)

    def fill(self, heads, rows, cells):
        """``cells(row)``: (text, colour or None) for each of the ``heads``."""
        self.blockSignals(True)
        self.setUpdatesEnabled(False)
        self.clear()
        self.cells, self.at = cells, {r['id']: i for i, r in enumerate(rows)}
        self.setColumnCount(len(heads))
        self.setHorizontalHeaderLabels(heads)
        self.setRowCount(len(rows))
        for i, r in enumerate(rows):
            for j, (text, colour) in enumerate(cells(r)):
                item = QTableWidgetItem(text)
                item.setData(Qt.UserRole, r['id'])
                if colour:
                    item.setForeground(QColor(colour))
                self.setItem(i, j, item)
        self._paint(self.here, True)
        self.resizeColumnsToContents()
        for j in range(1, len(heads)):
            self.setColumnWidth(j, self.columnWidth(j) + 14)  # the style's own margins are not counted by Qt
        self.setUpdatesEnabled(True)
        self.blockSignals(False)

    def redraw(self, rows):
        """The same frames with other values."""
        self.blockSignals(True)
        for r in rows:
            i = self.at.get(r['id'])
            for j, (text, colour) in enumerate(self.cells(r) if i is not None else ()):
                item = self.item(i, j)
                item.setText(text)
                item.setData(Qt.ForegroundRole, QColor(colour) if colour else None)
        self.blockSignals(False)
        self.viewport().update()

    def _paint(self, ident, on):
        i = self.at.get(ident)
        for j in range(self.columnCount() if i is not None else 0):
            self.item(i, j).setData(Qt.BackgroundRole, self.HERE if on else None)

    def point(self, ident):
        """The frame that is shown elsewhere (None: no more)."""
        if ident == self.here:
            return
        self.blockSignals(True)
        self._paint(self.here, False)
        self.here = ident
        self._paint(ident, True)
        self.blockSignals(False)
        if ident in self.at:
            self.scrollTo(self.model().index(self.at[ident], 0))
        self.viewport().update()

    def choose(self, ids):
        """These rows are chosen, not by the user."""
        from PySide6.QtCore import QItemSelection, QItemSelectionModel
        rows, model = [self.at[i] for i in ids if i in self.at], self.model()
        chosen = QItemSelection()
        for i in rows:
            chosen.select(model.index(i, 0), model.index(i, max(0, self.columnCount() - 1)))
        self.blockSignals(True)
        self.selectionModel().select(chosen, QItemSelectionModel.ClearAndSelect)
        if rows:
            self.selectionModel().setCurrentIndex(model.index(rows[0], 0), QItemSelectionModel.NoUpdate)
        self.blockSignals(False)
        if rows:
            self.scrollTo(model.index(rows[0], 0))
        self.viewport().update()

    def chosen(self):
        return [self.item(i.row(), 0).data(Qt.UserRole) for i in self.selectionModel().selectedRows()]


class QualityTool(QWidget):
    """The tool. `openFrames(ids, current id, label)` asks the work area to show frames with stepping."""
    openFrames = Signal(list, str, str)
    status = Signal(str)
    picked, changed = Signal(str), Signal()  # for the quick view that is linked: a frame was chosen; other rows, colours or a filter
    title = 'Качество на кадрите'
    NARROW = Rail.WIDTH + 250  # the window before there are data: the rail and the column

    def __init__(self, app, history, parent=None):
        super().__init__(parent)
        from Interface.plugin_ui import events
        self.setObjectName('qualitytool')
        self.setAttribute(Qt.WA_StyledBackground)
        self.app, self.history = app, history
        self.ids, self.report, self.scores, self.chosen = [], None, {}, set()
        self.compare_report, self.task, self.inspecting = None, None, []
        self.config = self._read('python.analysis.qualityConfig', {}).get('config') or dict(threshold=20, weights={})
        self.setStyleSheet(STYLE)
        self.header = ToolHeader('Качество на кадрите', 'Качество')
        self.header.picture.hide()  # the rail beside it has the sign of the tool
        self._rail()
        self._column()
        self.advanced.setChecked(bool(((app.settings.value.get('preferences') or {}).get('customization') or {}).get('qualityExtended')))  # Settings → Архиви
        self.chart = QualityChart()
        self.table = QualityTable()
        split = QSplitter(Qt.Vertical)
        split.addWidget(self.chart)
        split.addWidget(self.table)
        split.setSizes([260, 220])
        self.split = split
        # The chart and the table: hidden until there are data, then the window opens to the right.
        self.right_part = QWidget()
        right = QHBoxLayout(self.right_part)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        line = QFrame()
        line.setObjectName('divider')
        line.setFixedWidth(1)
        right.addWidget(line)
        right.addWidget(split, 1)
        self.right_part.hide()
        self.wide = 1042  # the window's width with the chart; remembered when the user resizes it
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self.rail)
        row.addWidget(headed(self.header, self.fields))
        row.addWidget(self.right_part, 1)

        self.b_run.clicked.connect(self.run)
        for c in (self.scope_object, self.scope_night, self.x_axis, self.y_axis, self.colours, self.units):
            c.currentIndexChanged.connect(self.render)
        for c in (self.show_excluded, self.sorted, self.marks, self.advanced):
            c.toggled.connect(self.render)
        self.b_worst.clicked.connect(self.worst)
        self.b_quick.clicked.connect(lambda: self.window().quick_view(self))
        self.b_inspect.clicked.connect(lambda: self.inspect(self.chosen_ids()))
        self.b_exclude.clicked.connect(lambda: self.decide('excluded', self.chosen_ids()))
        self.b_restore.clicked.connect(self.restore)
        self.b_gallery.clicked.connect(self.gallery)
        self.b_noise.clicked.connect(self.noise)
        self.b_save.clicked.connect(self.save)
        self.b_keep.clicked.connect(self.keep)
        for b, rows in ((self.b_open, self._saved_menu), (self.b_compare, self._compare_menu)):
            b.setPopupMode(QToolButton.InstantPopup)
            b.setMenu(QMenu(b))
            b.menu().aboutToShow.connect(lambda b=b, rows=rows: rows(b.menu()))
        self.chart.clicked.connect(self._click)
        self.chart.selected.connect(self._box)
        self.chart.opened.connect(lambda ident: self.inspect([ident], ident))
        self.chart.menu.connect(self._chart_menu)
        self.table.picked.connect(self._table_selection)
        events(app).decided.connect(self._decided)
        self.table.cellDoubleClicked.connect(lambda row, _: self.inspect([self.table.item(row, 1).data(Qt.UserRole)]))
        self.table.customContextMenuRequested.connect(lambda pos: self._chart_menu(self.table.viewport().mapToGlobal(pos), None))
        self._fill_colours()
        self._plugins()
        self.b_noise.hide()
        self.set_files([])
        self.render()

    def _rail(self):
        """What is done: measured, kept and compared, looked at, chosen, finished."""
        add, line = (rail := Rail(self.header.icon)).add, rail.line
        self.rail = rail
        self.b_run = add('measure', 'Измери', 'Измерва избраните в архива кадри или стакове', blue=True)
        line()
        self.b_open = add('open', 'Отвори', 'Отвори запазен анализ')
        self.b_save = add('save', 'Запази', 'Запази анализа: в архива „Анализи“, за по-късно в програмата или във файл')
        self.b_compare = add('compare', 'Сравни', 'Сравни: насложи запазен анализ върху диаграмата')
        line()
        self.b_quick = add(icons.tool_icon('Бърз преглед', 20), 'Филм', 'Бърз преглед: кадрите един след друг, като филм. Избраният тук кадър се показва там, и обратно')
        self.b_worst = add('worst', 'Лошите', 'Най-лошите: избира кадрите със стандартно предупреждение и отваря първия')
        self.b_inspect = add('eye', 'Преглед', 'Преглед на избраните')
        self.b_gallery = add('grid', 'Всички', 'Всички анализирани кадри, включително изключените')
        self.b_noise = add('hist', 'Шум', 'Карта на шума, само за стакове')
        line()
        self.b_exclude = add('out', 'Изключи', 'Изключи избраните', colour=icons.RED)
        self.b_restore = add('restore', 'Върни', 'Върни изключените: всички от този анализ, независимо от показаната вечер')
        line()
        self.b_keep = add('keep', 'Приключи', 'Запази избраните файлове: одобрените остават; само ръчно изключените отиват в кошчето след потвърждение')

    def _column(self):
        page = self.fields = Fields(names=54)
        self.files, self.progress, self.phase = QLabel(), QProgressBar(), QLabel()
        self.progress.hide()
        page.section('Кадри').note(self.files).put(self.progress).note(self.phase)
        self.phase.hide()  # shown only while measuring or after a problem
        self.scope_object, self.scope_night = QComboBox(), QComboBox()
        self.scope_box = page.section('').pick('Обект', self.scope_object).pick('Вечер', self.scope_night)

        self.x_axis, self.y_axis, self.colours, self.units = QComboBox(), QComboBox(), QComboBox(), QComboBox()
        fill(self.x_axis, X_AXES)
        fill(self.y_axis, [(key, label) for key, label, _ in METRICS], KINDS)
        fill(self.units, (('px', 'Пиксели [px]'), ('arcsec', 'Дъгови секунди [″]')))
        self.units.setToolTip('В какво са FWHM, HFR и wFWHM')
        self.chart_box = page.section('Диаграма').pick('Ос X', self.x_axis).pick('Ос Y', self.y_axis).pick('Цвят', self.colours).pick('Единица', self.units)

        self.show_excluded, self.sorted = QCheckBox('Изключените, бледо'), QCheckBox('Подредени · зелена крива')
        self.marks, self.advanced = QCheckBox('Знаци за предупреждения'), QCheckBox('Всички показатели')
        for c in (self.show_excluded, self.sorted, self.marks):
            c.setChecked(True)
        self.show_box = page.section('Покажи').tick(self.show_excluded, tip='Покажи изключените като полупрозрачни точки')
        self.show_box.tick(self.sorted, tip='Подредени стойности · зелена крива').tick(self.marks).tick(self.advanced, tip='Разширени показатели в таблицата')
        for box in self.shown_with_data():  # opened by an animation when data arrive
            box.setMaximumHeight(0)
            box.hide()

        self.plugin_box = page.section('Плъгини')
        self.plugin_lay = self.plugin_box.rows

        # Star detection: rarely changed, so it is folded and says its two main numbers
        self.sigma, self.roundness = self._spin(QDoubleSpinBox(), .05, 10, 1, .05), self._spin(QDoubleSpinBox(), 0, .95, .5, .05)
        self.radius, self.max_stars = self._spin(QSpinBox(), 3, 20, 5, 1), self._spin(QSpinBox(), 20, 2000, 2000, 20)
        self.force = QCheckBox('Преизчисли запазените')
        self.detect_box = page.section('Откриване на звезди', lambda: f'σ {self.sigma.text()} · {self.radius.text()} px')
        self.detect_box.num('Праг · σ', self.sigma).num('Най-малка кръглост', self.roundness).num('Радиус, px', self.radius).num('Най-много звезди', self.max_stars)
        self.detect_box.tick(self.force, tip='Преизчисли запазените измервания').note('Оригинални пиксели · Gaussian PSF')

    def shown_with_data(self):
        return self.scope_box, self.chart_box, self.show_box

    # Helpers
    def _read(self, method, p):
        try:
            return self.app.call(method, p)
        except Exception:
            return {}

    @staticmethod
    def _spin(w, low, high, value, step):
        w.setRange(low, high)
        w.setSingleStep(step)
        w.setValue(value)
        return w

    def set_files(self, ids):
        self.ids = list(ids)
        self.kind = self.kind_of(self.ids)
        self._count()
        self._states()

    def _count(self):
        """How many frames are chosen in the archive, and how many of the measured ones here."""
        self.files.setText(f"{len(self.ids)} {'стака' if self.kind == 'stacks' else 'кадъра'} от архива" + (f' · избрани: {len(self.chosen)}' if self.chosen else '')
                           if self.ids else f'Избрани: {len(self.chosen)}' if self.chosen else 'Избери кадри или стакове в архива.')
        for b in (self.b_inspect, self.b_exclude):
            b.setEnabled(bool(self.report and self.chosen))

    def kind_of(self, ids):
        """Frames or stacks, found from the archives the files are in (stacks only when all are stacks)."""
        types = {a['id']: a.get('type') for a in self.app.settings.value.get('archives', [])}
        kinds = set()
        for ident in ids[:500]:
            try:
                kinds.add(types.get(self.app.catalog.record(ident)['archive']))
            except Exception:
                pass
        return 'stacks' if kinds == {'stacks'} else 'frames'

    def _objects(self):
        try:
            return [o or 'без обект' for o in self.app.catalog.objects_of(self.ids)]
        except Exception:
            return []

    def _states(self):
        """Not measured yet: only „Измери“ and a saved analysis. Measured: everything, and the chart settings slide in."""
        has = bool(self.report)
        self.b_run.setEnabled(bool(self.ids) and self.task is None)
        for w in (self.b_save, self.b_compare, self.b_quick, self.b_worst, self.b_gallery, self.b_noise, self.b_restore, self.b_keep, self.plugin_box):
            w.setEnabled(has)
        self._count()
        for box in self.shown_with_data():
            self._slide(box, has)
        self._open_chart(has)

    def _holder(self):
        holder = self.parentWidget()
        return holder if holder is not None and holder.inherits('QMdiSubWindow') else None

    def _open_chart(self, show):
        """Without data the window is only the left column; with data it opens to the right, animated."""
        if show != self.right_part.isHidden():  # isVisible() is also false in a minimized window
            return
        holder = self._holder()
        if holder is None:
            self.right_part.setVisible(show)
            return
        frame = holder.width() - self.width()  # the window's border around the tool
        narrow = self.NARROW + frame
        if own := held(holder):  # it fills the work area or a part of it: only the size it will get back changes
            self.right_part.setVisible(show)
            own.setWidth(max(own.width(), self.wide) if show else narrow)
            return
        if not show:
            self.wide = max(self.wide, holder.width()) if holder.width() > narrow + 50 else self.wide
            self.right_part.hide()
            holder.resize(narrow, holder.height())
            return
        self.right_part.show()
        room = holder.parentWidget().width() - holder.x() if holder.parentWidget() else self.wide
        target = max(narrow + 300, min(self.wide, room), holder.width())
        animation = getattr(self, 'opening', None) or QPropertyAnimation(holder, b'size', self)
        self.opening = animation
        animation.stop()
        animation.setDuration(theme.duration(260))
        animation.setEasingCurve(QEasingCurve.OutCubic)
        animation.setStartValue(holder.size())
        animation.setEndValue(QSize(target, max(holder.height(), 560)))
        if not getattr(self, 'opening_wired', False):
            animation.finished.connect(self._fit_in_area)
            self.opening_wired = True
        animation.start()

    def _fit_in_area(self):
        """Never wider or taller than the work area (the right panel may have opened meanwhile)."""
        holder = self._holder()
        area = holder.parentWidget() if holder is not None else None
        if area is None or holder.isMaximized():
            return
        width = min(holder.width(), area.width() - holder.x())
        height = min(holder.height(), area.height() - holder.y())
        if (width, height) != (holder.width(), holder.height()):
            holder.resize(max(260, width), max(200, height))

    def _slide(self, box, show):
        if show == (box.isVisible() and box.maximumHeight() > 0):
            return
        animation = getattr(box, 'animation', None) or QPropertyAnimation(box, b'maximumHeight', box)
        box.animation = animation
        animation.stop()
        full = box.sizeHint().height()
        box.show()
        animation.setDuration(theme.duration(220))
        animation.setEasingCurve(QEasingCurve.OutCubic)
        animation.setStartValue(box.maximumHeight() if box.maximumHeight() < 10000 else full)
        animation.setEndValue(full if show else 0)
        box.showing = show  # read when it ends, so a reversed slide ends the right way
        if not getattr(box, 'wired', False):
            animation.finished.connect(lambda: box.setMaximumHeight(16777215) if box.showing else box.hide())
            box.wired = True
        animation.start()

    def _fill_colours(self):
        chosen = self.colours.currentData() or 'classic'
        measured_by_ai = any(ai_index(r) for r in self.frames())
        self.colours.blockSignals(True)
        self.colours.clear()
        for key, label in COLOURS + ([AI_COLOUR] if measured_by_ai else []):
            self.colours.addItem(label, key)
        self.colours.setCurrentIndex(max(0, self.colours.findData(chosen)))
        self.colours.blockSignals(False)

    def frames(self):
        return self.report['frames'] if self.report else []

    def scoped(self):
        o, n = self.scope_object.currentData(), self.scope_night.currentData()
        return [r for r in self.frames() if (not o or (r.get('meta') or {}).get('object') == o) and (not n or (r.get('meta') or {}).get('night') == n)]

    def chosen_ids(self):
        return [r['id'] for r in self.frames() if r['id'] in self.chosen]

    def value(self, row, key):
        if key == 'observed':
            text = (row.get('meta') or {}).get('observed') or ''
            try:
                return calendar.timegm(time.strptime(text[:19], '%Y-%m-%dT%H:%M:%S'))  # UTC in the file; the chart writes the clock of this computer
            except ValueError:
                return None
        v = row.get(key)
        if key in WIDTHS and self.units.currentData() == 'arcsec' and isinstance(v, (int, float)):
            scale = row.get('pixelScale')
            return v * scale if isinstance(scale, (int, float)) and scale > 0 else None
        return v

    def label(self, key):
        text = dict(X_AXES).get(key, key)
        return text.replace('[px]', '[″]') if key in WIDTHS and self.units.currentData() == 'arcsec' else text

    # Measuring
    def detector(self):
        return dict(sigma=round(self.sigma.value(), 2), radius=self.radius.value(), roundness=round(self.roundness.value(), 2), maxStars=self.max_stars.value())

    def run(self):
        if not self.ids:
            return
        objects = self._objects()
        if len(objects) > 1:  # different objects are usually a wrong choice in the archive
            ask = QMessageBox(QMessageBox.Warning, 'Различни обекти', 'Избраните файлове са от различни обекти:\n' + ', '.join(objects[:8])
                              + (' …' if len(objects) > 8 else '') + '\n\nОценката сравнява кадрите помежду им. Да се измерят ли заедно?', parent=self)
            go = ask.addButton('Добави въпреки това', QMessageBox.AcceptRole)
            ask.addButton('Откажи', QMessageBox.RejectRole)
            ask.exec()
            if ask.clickedButton() is not go:
                return
        try:
            started = self.app.call('python.analysis.run', dict(ids=self.ids, force=self.force.isChecked(),
                                                                 kind=self.kind_of(self.ids), detector=self.detector()))
        except Exception as error:
            QMessageBox.warning(self, 'Качество на кадрите', str(error))
            return
        self.task = started['taskId']
        self.phase.show()
        self._states()
        self.progress.setValue(0)
        self.progress.show()
        self.timer = QTimer(self, interval=250, timeout=self._poll)
        self.timer.start()

    def _poll(self):
        with self.app.jobs.lock:
            task = dict(self.app.jobs.tasks[self.task])
        self.progress.setValue(int(task.get('progress', 0) * 100))
        self.phase.setText(task.get('phase', ''))
        if task['state'] not in ('completed', 'blocked', 'cancelled'):
            return
        self.timer.stop()
        self.task = None
        self.progress.hide()
        self._states()
        if task['state'] == 'completed':
            self.phase.setText('')
            self.phase.hide()
            self.show_report(task['result'])
        else:
            self.phase.setText(task.get('problem') or 'Измерването спря.')

    def show_report(self, report):
        self.report = report
        self.chosen = set()
        self.compare_report = None
        self.scores = classic_scores(report['frames'], self.config)
        for r in report['frames']:
            r['classicQuality'] = self.scores.get(r['id'])
        self.b_noise.setVisible(report.get('kind') == 'stacks')
        for combo, key, everything in ((self.scope_object, 'object', 'Всички обекти'), (self.scope_night, 'night', 'Всички вечери')):
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(everything, '')
            for v in sorted({(r.get('meta') or {}).get(key) or '' for r in report['frames']}):
                combo.addItem(v or 'Неизвестно', v)
            combo.blockSignals(False)
        self._fill_colours()
        self.render()

    # Drawing
    def render(self, *_):
        has = bool(self.report)
        self._states()
        if not has:
            return
        rows = self.scoped()
        x, y, mode = self.x_axis.currentData(), self.y_axis.currentData(), self.colours.currentData()
        nights = sorted({(r.get('meta') or {}).get('night') or '' for r in self.frames()})
        def colour(r):
            if mode == 'classic':
                return score_colour(r.get('classicQuality'))
            if mode == 'ai':
                return score_colour(ai_index(r).get('quality'))
            if mode == 'night':
                return QColor(NIGHT_COLOURS[nights.index((r.get('meta') or {}).get('night') or '') % len(NIGHT_COLOURS)])
            return QColor('#5aa9ff')
        c = self.chart
        c.x, c.y, c.colour = (lambda r: self.value(r, x)), (lambda r: self.value(r, y)), colour
        c.x_label, c.y_label, c.x_time = self.label(x), self.label(y), x == 'observed'
        c.sorted, c.warnings, c.show_excluded, c.chosen = self.sorted.isChecked(), self.marks.isChecked(), self.show_excluded.isChecked(), self.chosen
        c.compare = self.compare_report['frames'] if self.compare_report else []
        c.set_rows(rows)
        self._table(rows)
        self.changed.emit()

    def _columns(self):
        return [(k, self.label(k)) for k, _, basic in METRICS if basic or self.advanced.isChecked()]

    def _table(self, rows):
        columns = self._columns()
        ai = any(ai_index(r) for r in rows)  # the AI columns come with the plugin that measures them
        heads = ['', '№', 'Кадър', 'Вечер', 'Подбор'] + [l for _, l in columns] + ['Ст. оценка'] + (
            ['AI индекс [%]', 'AI сравнена област [%]', 'AI референции'] if ai else []) + ['Предупреждения']
        def cells(r):
            index = ai_index(r)
            texts = ['✓' if r.get('decision') != 'excluded' else '✕', str(r.get('frameIndex', '')), r.get('name', ''), (r.get('meta') or {}).get('night', ''),
                     DECISION.get(r.get('decision'), 'Одобрен')] + [number(self.value(r, k), 0 if k in COUNTS else 2) for k, _ in columns] + [
                     number(r.get('classicQuality'), 1)] + ([number(index.get('quality'), 1), number(index.get('coverage'), 1), str(index.get('references', '—'))]
                     if ai else []) + [' · '.join(w.get('message', '') for w in r.get('warnings') or [])]
            colour = '#e07070' if r.get('decision') == 'excluded' else '#e0b050' if r.get('standardStatus') == 'review' else None
            return [(text, colour) for text in texts]
        self.table.fill(heads, rows, cells)
        self.table.choose(self.chosen)

    # Choosing
    def _choose(self, ids):
        """These frames are chosen: rows of the table and points with a white ring."""
        self.chosen = set(ids)
        self.chart.ring(self.chart.current, self.chosen)
        self._count()

    def _click(self, ident):
        self._choose([ident])
        self.table.choose([ident])
        self.picked.emit(ident)

    def _box(self, ids):
        self._choose(ids)
        self.table.choose(ids)

    def _table_selection(self, ids):
        self._choose(ids)
        if len(ids) == 1:
            self.picked.emit(ids[0])

    def _chart_menu(self, where, ident):
        m = QMenu(self)
        if ident:
            row = next(r for r in self.frames() if r['id'] == ident)
            back = row.get('decision') == 'excluded'
            m.addAction(('Върни кадър №' if back else 'Изключи кадър №') + str(row.get('frameIndex')),
                        lambda: self.decide('approved' if back else 'excluded', [ident]))
            m.addAction(f"Покажи кадър №{row.get('frameIndex')}", lambda: self.inspect([ident], ident))
        elif self.chosen:
            m.addAction('Приближи до избора', lambda: self.chart.zoom_to(self.chosen))
            m.addAction('Остави само точките в избора', lambda: self.decide('excluded', [r['id'] for r in self.chart.visible() if r['id'] not in self.chosen]))
            m.addAction('Изключи избраните точки', lambda: self.decide('excluded', self.chosen_ids()))
            m.addAction('Преглед на избраните', lambda: self.inspect(self.chosen_ids()))
            m.addAction('Върни в подбора', lambda: self.decide('approved', self.chosen_ids()))
        else:
            return
        m.exec(where)

    # Decisions (back/forward undo them)
    def _decided(self, ids, decision):
        """The choice was changed, here or in another tool."""
        try:
            wanted = set(ids)
            rows = [r for r in self.frames() if r['id'] in wanted]
            for r in rows:
                r['decision'] = decision
            if rows:
                self.table.redraw(rows)
                self.chart.update()
                self.changed.emit()
        except RuntimeError:  # the tool was closed
            pass

    def decide(self, decision, ids, record=True):
        from Interface.plugin_ui import events
        ids = [i for i in ids if i]
        if not ids:
            return
        before = self.app.catalog.decisions(ids)  # a frame never judged goes back to that, not to "approved"
        def apply(value):
            groups = {}
            for i in ids:
                groups.setdefault(value(i), []).append(i)
            for d, chunk in groups.items():
                self.app.call('python.archive.decide', dict(ids=chunk, decision=d))
            events(self.app).poll()  # this and every other open tool show it now
        try:
            apply(lambda i: decision)
        except Exception as error:
            QMessageBox.warning(self, 'Подбор', str(error))
            return
        if record:
            self.history.record(f'подбор: {DECISION[decision]} ({len(ids)})', lambda: apply(before.get), lambda: apply(lambda i: decision))

    def restore(self):
        excluded = [r for r in self.frames() if r.get('decision') == 'excluded']
        if not excluded:
            QMessageBox.information(self, 'Върни изключени', 'В този анализ няма изключени кадри.')
            return
        d = QDialog(self)
        d.setWindowTitle('Върни изключени кадри')
        lay = QVBoxLayout(d)
        note = QLabel('Всички изключени от този анализ, независимо от показаната вечер.')
        note.setObjectName('muted')
        items = QListWidget()
        for r in excluded:
            item = QListWidgetItem(f"№ {r.get('frameIndex')} · {r.get('name')} · {(r.get('meta') or {}).get('night', '')}")
            item.setData(Qt.UserRole, r['id'])
            item.setCheckState(Qt.Checked)
            items.addItem(item)
        buttons = QDialogButtonBox()
        buttons.addButton(f'Върни ({len(excluded)})', QDialogButtonBox.AcceptRole)
        buttons.addButton(QDialogButtonBox.Cancel)
        bulgarian(buttons)
        buttons.accepted.connect(d.accept)
        buttons.rejected.connect(d.reject)
        for w in (note, items, buttons):
            lay.addWidget(w)
        if d.exec() == QDialog.Accepted:
            self.decide('approved', [items.item(i).data(Qt.UserRole) for i in range(items.count()) if items.item(i).checkState() == Qt.Checked])

    def keep(self):
        """"Запази избраните файлове": the approved stay; only frames excluded by hand go to the trash, after a question."""
        rejected = [r['id'] for r in self.frames() if r.get('decision') == 'excluded' and not r['id'].startswith('shared-')]
        approved = [r['id'] for r in self.frames() if r.get('decision') != 'excluded']
        if not approved:
            QMessageBox.warning(self, 'Запази избраните', 'Няма останали одобрени файлове. Върни поне един в подбора.')
            return
        if rejected and QMessageBox.question(self, 'Запази и премести изключените',
                                             f'{len(approved)} одобрени файла остават в архива. {len(rejected)} ръчно изключени ще се преместят в '
                                             'компресираното кошче. Можеш да ги възстановиш оттам.') != QMessageBox.Yes:
            return
        def work():
            if rejected:
                self.app.wait_task(self.app.call('python.archive.trash', dict(ids=rejected, confirmed=True)))
            self.app.call('python.archive.decide', dict(ids=approved, decision='approved'))
        def done(_):
            gone = set(rejected)
            self.report['frames'] = [r for r in self.frames() if r['id'] not in gone]
            self.render()
            self.status.emit(f'Подборът е запазен: {len(approved)} одобрени файла.')
        background(work, done, lambda e: QMessageBox.warning(self, 'Запази избраните', e))

    # Inspection
    def worst(self):
        """Frames with a standard warning, worst score first; the first opens in the work area."""
        rows = [r for r in self.scoped() if r.get('decision') != 'excluded' and (r.get('standardStatus') == 'review' or r.get('recommended') in ('review', 'exclude'))]
        rows.sort(key=lambda r: (r.get('classicQuality') if isinstance(r.get('classicQuality'), (int, float)) else 101))
        if not rows:
            QMessageBox.information(self, 'Най-лошите', 'Стандартната проверка не намери кадри за преглед.')
            return
        self.chosen = {r['id'] for r in rows}
        self.render()
        self.inspect([r['id'] for r in rows], rows[0]['id'], 'Най-лоши')

    def inspect(self, ids, current=None, label='Преглед'):
        ids = [i for i in ids if i]
        if ids:
            self.inspecting = ids
            self.openFrames.emit(ids, current or ids[0], label)

    def mark(self, ident):
        """The frame open in the work area: ringed on the chart and blue in the table. When one frame or none was
        chosen here, it is the chosen one now; a chosen group stays."""
        self.chart.ring(ident, self.chosen)
        self.table.point(ident)
        if ident and len(self.chosen) < 2 and ident in self.table.at:
            self._choose([ident])
            self.table.choose([ident])

    def row(self, ident):
        return next((r for r in self.frames() if r['id'] == ident), None)

    # For the quick view that is linked (Interface/blink_tool.py)
    def frame_ids(self):
        return [r['id'] for r in self.frames()], [r['id'] for r in self.scoped()]

    def current_frame(self):
        return self.chart.current or next(iter(self.chosen_ids()), None)

    def bar_word(self):
        return self.chart.y_label

    def frame_bar(self, ident):
        r = self._by_id().get(ident)
        return (self.chart.y(r), self.chart.colour(r)) if r else (None, '#5d6b7a')

    def frame_note(self, ident):
        r = self._by_id().get(ident)
        return f"Оценка  {number(r.get('classicQuality'), 0)}" if r else ''

    def _by_id(self):
        frames = self.frames()
        if getattr(self, 'found', (None,))[0] is not frames:
            self.found = frames, {r['id']: r for r in frames}
        return self.found[1]

    def gallery(self):
        d = QDialog(self)
        d.setWindowTitle('Всички кадри')
        d.resize(760, 520)
        items = QListWidget()
        items.setViewMode(QListWidget.IconMode)
        from PySide6.QtCore import QSize
        from PySide6.QtGui import QIcon, QPixmap
        items.setIconSize(QSize(150, 110))
        items.setResizeMode(QListWidget.Adjust)
        items.setSpacing(6)
        for r in self.frames():
            item = QListWidgetItem(f"№ {r.get('frameIndex')} · {DECISION.get(r.get('decision'), 'Одобрен')}")
            item.setData(Qt.UserRole, r['id'])
            if r.get('decision') == 'excluded':
                item.setForeground(QColor('#e07070'))
            items.addItem(item)
        lay = QVBoxLayout(d)
        note = QLabel('Всички анализирани кадри, включително изключените. Двоен клик отваря кадъра.')
        note.setObjectName('muted')
        lay.addWidget(note)
        lay.addWidget(items)
        items.itemDoubleClicked.connect(lambda item: self.inspect([r['id'] for r in self.frames()], item.data(Qt.UserRole), 'Всички'))
        def thumbs():
            out = {}
            for r in self.frames()[:300]:
                try:
                    out[r['id']] = self.app.viewer.thumbnail(r['id'])['image']
                except Exception:
                    pass
            return out
        def show(images):
            import base64
            for i in range(items.count()):
                data = images.get(items.item(i).data(Qt.UserRole))
                if data:
                    pix = QPixmap()
                    pix.loadFromData(base64.b64decode(data.split(',', 1)[1]))
                    items.item(i).setIcon(QIcon(pix))
        background(thumbs, show)
        d.show()

    def noise(self):
        rows = [r for r in self.frames() if r.get('noiseMap')]
        row = next((r for r in rows if r['id'] in self.chosen), rows[0] if rows else None)
        if not row:
            QMessageBox.information(self, 'Карта на шума', 'Картата на шума се прави при анализ на стакове.')
            return
        NoiseMap(row, self).show()

    # Plugins
    def _plugins(self):
        """The plugins' fields for the analysis (analysis-tools), each in the "Плъгини" section."""
        from Interface.plugin_ui import PluginColumn, approved, context_for, events
        while self.plugin_lay.count():
            item = self.plugin_lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        found = approved(self.app, 'analysis-tools')
        for p, c in found:
            head = QLabel(c.get('title') or p['name'])
            head.setObjectName('muted')
            head.setWordWrap(True)
            form = PluginColumn(self.app, p['id'], c['id'], lambda p=p: context_for(p, None, self.chosen_ids() or self.ids))
            form.render(c.get('elements', []))
            def changed(item, form=form, p=p, c=c):
                try:
                    if item.get('name') == 'plugin.ui.changed' and item.get('plugin') == p['id'] and item.get('contribution') == c['id']:
                        form.render(item.get('elements') or [])
                except RuntimeError:
                    pass
            events(self.app).event.connect(changed)
            self.plugin_lay.addWidget(head)
            self.plugin_lay.addWidget(form)
        self.plugin_box.setVisible(bool(found))

    # Saved analyses, comparison, export
    def _history(self):
        try:
            return self.app.quality.history()['entries']
        except Exception:
            return []

    def _saved_menu(self, m):
        m.clear()
        for e in self._history()[:20]:
            m.addAction(f"{e['name']} · {e['frames']} кадъра", lambda e=e: self._load(e['id']))
        if not self._history():
            m.addAction('Няма запазени анализи').setEnabled(False)

    def _compare_menu(self, m):
        m.clear()
        if self.compare_report:
            m.addAction('Без сравнение', lambda: (setattr(self, 'compare_report', None), self.render()))
            m.addSeparator()
        for e in self._history()[:20]:
            if self.report and e['id'] == self.report.get('id'):
                continue
            m.addAction(e['name'], lambda e=e: self._compare(e['id']))
        if m.isEmpty():
            m.addAction('Няма запазени анализи').setEnabled(False)

    def _load(self, ident):
        try:
            self.show_report(self.app.quality.load(ident))
        except Exception as error:
            QMessageBox.warning(self, 'Запазен анализ', str(error))

    def _compare(self, ident):
        try:
            self.compare_report = self.app.quality.load(ident)
        except Exception as error:
            QMessageBox.warning(self, 'Сравнение', str(error))
            return
        self.render()

    def chart_png(self):
        buffer = QBuffer()
        buffer.open(QIODevice.WriteOnly)
        self.chart.grab().save(buffer, 'PNG')
        return bytes(buffer.data())

    def save(self):
        """One button, a small window: into the "Анализи" archive, for later in the program, or to a file."""
        d = SaveDialog(self.app, self.report, self)
        if d.exec() != QDialog.Accepted:
            return
        where, name = d.where(), d.name.text().strip() or saved.default_name(self.report)
        try:
            if where == 'later':
                self.app.call('python.analysis.save', dict(id=self.report['id'], name=name))
                self.status.emit(f'Анализът е запазен за по-късно: {name}')
            elif where == 'file':
                fmt = d.format.currentData()
                target, _ = QFileDialog.getSaveFileName(self, 'Запази във файл', saved.clean(name) + '.' + fmt, f'*.{fmt}')
                if not target:
                    return
                if fmt == 'csv':
                    saved.write_csv(self.report, target)
                elif fmt == 'png':
                    Path(target).write_bytes(self.chart_png())
                else:
                    Path(target).write_text(json.dumps(self.report, ensure_ascii=False, default=str), encoding='utf-8')
                self.status.emit(f'Записано: {target}')
            else:
                self._to_archive(d.archive, name, d.files(), d.frames.currentData())
        except Exception as error:
            QMessageBox.warning(self, 'Запази', str(error))

    def _to_archive(self, archive, name, files, frames):
        report = copy.deepcopy(self.report)
        paths = {}
        for r in report['frames']:
            try:
                paths[r['id']] = str(frame_path(self.app.catalog, r['id']))
            except Exception:
                pass
        chart = self.chart_png()
        def work():
            return saved.save(report, archive['path'], name, paths, files, frames, chart)
        def done(result):
            kind = {'symlink': ' · символни връзки', 'shortcut': ' · преки пътища (дискът не поддържа символни връзки)', 'copy': ' · копия'}.get(result['links'], '')
            self.status.emit(f"Анализът е в архива: {result['folder']}{kind}")
        background(work, done, lambda e: QMessageBox.warning(self, 'Запази в архива', e))


def lines_for(r):
    """Rows for the data box over a frame opened from an analysis."""
    ai = ai_index(r)
    out = [('FWHM', f"{number(r.get('fwhm'))} px"), ('Звезди', str(r.get('stars', '—'))), ('Оценка', number(r.get('classicQuality'), 1)),
           ('Подбор', DECISION.get(r.get('decision'), 'Одобрен'))]
    if ai:
        out.append(('AI', number(ai.get('quality'), 1) + ' %'))
    for w in (r.get('warnings') or [])[:2]:
        out.append(('!', w.get('message', '')))
    return out


class SaveDialog(QDialog):
    """A small window: where to save the analysis. The "Анализи" archive is chosen by itself."""
    def __init__(self, app, report, parent=None):
        super().__init__(parent)
        self.app, self.report = app, report
        self.setWindowTitle('Запази анализа')
        self.archive = saved.archive_of(app.settings.value.get('archives', []))
        lay = QVBoxLayout(self)
        lay.setSpacing(5)
        self.name = QLineEdit(saved.default_name(report))
        lay.addWidget(self.name)
        self.in_archive = QRadioButton('В архива „Анализи“')
        self.in_archive.setChecked(True)
        self.target = QLabel()
        self.target.setObjectName('muted')
        self.target.setWordWrap(True)
        self.create = small('Създай архив „Анализи“', 'До другите архиви')
        self.create.clicked.connect(self._create)
        self.frames = QComboBox()
        self.frames.addItem('Кадрите: връзки, без копиране', 'links')
        self.frames.addItem('Кадрите: само списък', 'list')
        self.frames.addItem('Кадрите: копия', 'copy')
        self.extras = QCheckBox('И таблица (.csv), и картина (.png)')
        self.extras.setChecked(True)
        self.later = QRadioButton('За по-късно в програмата')
        self.file = QRadioButton('Във файл')
        self.format = QComboBox()
        for label, fmt in (('Таблица (.csv)', 'csv'), ('Целият анализ (.json)', 'json'), ('Диаграмата (.png)', 'png')):
            self.format.addItem(label, fmt)
        archive_part = QVBoxLayout()
        archive_part.setContentsMargins(20, 0, 0, 4)
        for w in (self.target, self.create, self.frames, self.extras):
            archive_part.addWidget(w)
        file_part = QHBoxLayout()
        file_part.setContentsMargins(20, 0, 0, 0)
        file_part.addWidget(self.format)
        lay.addWidget(self.in_archive)
        lay.addLayout(archive_part)
        lay.addWidget(self.later)
        lay.addWidget(self.file)
        lay.addLayout(file_part)
        self.buttons = bulgarian(QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)
        for r in (self.in_archive, self.later, self.file):
            r.toggled.connect(self._show)
        self.name.textChanged.connect(self._show)
        self.setFixedWidth(330)
        self._show()

    def where(self):
        return 'later' if self.later.isChecked() else 'file' if self.file.isChecked() else 'archive'

    def files(self):
        return ['json'] + (['csv', 'png'] if self.extras.isChecked() else [])

    def _create(self):
        record = saved.new_archive(self.app.settings.value.get('archives', []))
        if QMessageBox.question(self, 'Архив „Анализи“', f"Да се създаде ли архив „Анализи“ в\n{record['path']}?") != QMessageBox.Yes:
            return
        try:
            Path(record['path']).mkdir(parents=True, exist_ok=True)
            self.app.save_settings(dict(archives=copy.deepcopy(self.app.settings.value['archives']) + [record]))
        except Exception as error:
            QMessageBox.warning(self, 'Архив „Анализи“', str(error))
            return
        self.archive = saved.archive_of(self.app.settings.value.get('archives', []))
        self._show()

    def _show(self, *_):
        a, archive = self.archive, self.in_archive.isChecked()
        for w in (self.target, self.frames, self.extras):
            w.setEnabled(archive)
        self.format.setEnabled(self.file.isChecked())
        self.create.setVisible(archive and not a)
        self.buttons.button(QDialogButtonBox.Save).setEnabled(not archive or bool(a))
        if not a:
            self.target.setText('Още няма архив „Анализи“.')
            return
        obj = saved.clean(saved.first_object(self.report['frames']), 'Без обект')
        links = 'символни връзки' if Path(a['path']).exists() and saved.can_symlink(a['path']) else 'преки пътища (дискът не поддържа символни връзки)'
        self.target.setText(f"{a['name']} › Качество › {obj}\nв Данни, Таблици, Диаграми и Кадри\nВръзки: {links}")


class NoiseMap(QDialog):
    """A stack's noise map, black to white or blue to red (the palettes of Beta 1.4)."""
    def __init__(self, row, parent=None):
        super().__init__(parent)
        self.row = row
        self.setWindowTitle(f"Карта на шума · {row.get('name')}")
        self.palette = QComboBox()
        self.palette.addItem('Черно → бяло', 'gray')
        self.palette.addItem('Синьо → зелено → жълто → оранжево → червено', 'spectrum')
        self.picture = QLabel()
        self.picture.setAlignment(Qt.AlignCenter)
        self.picture.setMinimumSize(360, 260)
        lay = QVBoxLayout(self)
        row_ = QHBoxLayout()
        row_.addWidget(QLabel('Палитра'))
        row_.addWidget(self.palette, 1)
        lay.addLayout(row_)
        lay.addWidget(self.picture, 1)
        self.palette.currentIndexChanged.connect(self.draw)
        self.draw()

    def draw(self, *_):
        import numpy as np
        from PySide6.QtGui import QImage, QPixmap
        grid = self.row['noiseMap']
        values = np.array([[np.nan if v is None else v for v in line] for line in (grid.get('noise') if isinstance(grid, dict) else grid)], dtype=float)
        if values.ndim != 2 or not values.size:
            self.picture.setText('Картата на шума е празна.')
            return
        finite = values[np.isfinite(values)]
        low, high = (float(finite.min()), float(finite.max())) if finite.size else (0, 1)
        v = np.clip((np.nan_to_num(values, nan=low) - low) / max(1e-12, high - low), 0, 1)
        if self.palette.currentData() == 'gray':
            rgb = np.repeat((v * 255).astype(np.uint8)[..., None], 3, axis=2)
        else:
            stops = np.array([[59, 76, 192], [85, 219, 117], [240, 198, 68], [240, 140, 60], [239, 98, 98]], float)
            pos = v * (len(stops) - 1)
            i = np.clip(pos.astype(int), 0, len(stops) - 2)
            t = (pos - i)[..., None]
            rgb = (stops[i] * (1 - t) + stops[i + 1] * t).astype(np.uint8)
        rgb = np.ascontiguousarray(rgb)
        image = QImage(rgb.data, rgb.shape[1], rgb.shape[0], rgb.strides[0], QImage.Format_RGB888).copy()
        self.picture.setPixmap(QPixmap.fromImage(image).scaled(self.picture.size(), Qt.KeepAspectRatio, Qt.FastTransformation))


class SavedAnalysis(QWidget):
    """A saved analysis opened from the archive: the same chart and table, without the left column.
    "☰ Списък" shows or hides the table; a point opens its frame."""
    openFrames = Signal(list, str, str)

    def __init__(self, path, parent=None):
        super().__init__(parent)
        self.path = Path(path)
        self.setObjectName('savedanalysis')
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet('QWidget#savedanalysis{background:#1e1e1e}')
        self.document = saved.read(path)
        self.report = self.document['analysis']
        self.scores = classic_scores(self.report['frames'], {'weights': dict(fwhm=1, fwhmY=1, roundness=1, stars=1, background=1)})
        for r in self.report['frames']:
            r.setdefault('classicQuality', self.scores.get(r['id']))
        self.y, self.colours = QComboBox(), QComboBox()
        for key, label, _ in METRICS:
            self.y.addItem('Y: ' + label, key)
        for key, label in COLOURS:
            self.colours.addItem('Цвят: ' + label.lower(), key)
        self.colours.setCurrentIndex(max(0, self.colours.findData('classic')))
        self.b_list = QPushButton('☰ Списък')
        self.b_list.setCheckable(True)
        self.b_list.setChecked(True)
        self.b_export = QPushButton('Изнеси')
        menu = QMenu(self.b_export)
        menu.addAction('Таблица (.csv)', self._csv)
        menu.addAction('Диаграма (.png)', self._png)
        self.b_export.setMenu(menu)
        for w in (self.y, self.colours, self.b_list, self.b_export):
            w.setStyleSheet('padding:1px 6px')
        # The same slim top row as the tool and the images, in place of the system title bar.
        self.header = ToolHeader('Качество на кадрите', f"{self.document.get('name') or self.path.stem} · {len(self.report['frames'])} кадъра",
                                 (self.y, self.colours, self.b_list, self.b_export))
        self.chart = QualityChart()
        self.table = QualityTable()
        split = QSplitter(Qt.Vertical)
        split.addWidget(self.chart)
        split.addWidget(self.table)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.header)
        lay.addWidget(split, 1)
        self.y.currentIndexChanged.connect(self.render)
        self.colours.currentIndexChanged.connect(self.render)
        self.b_list.toggled.connect(self.table.setVisible)
        self.chart.opened.connect(lambda ident: self.openFrames.emit([r['id'] for r in self.report['frames']], ident, 'Анализ'))
        self.table.cellDoubleClicked.connect(lambda row, _: self.openFrames.emit([r['id'] for r in self.report['frames']],
                                                                                 self.table.item(row, 1).data(Qt.UserRole), 'Анализ'))
        self.render()

    def render(self, *_):
        key, mode = self.y.currentData(), self.colours.currentData()
        nights = sorted({(r.get('meta') or {}).get('night') or '' for r in self.report['frames']})
        c = self.chart
        c.y, c.y_label = (lambda r: r.get(key)), self.y.currentText()[3:]
        c.colour = (lambda r: score_colour(r.get('classicQuality'))) if mode == 'classic' else (lambda r: score_colour(ai_index(r).get('quality'))) \
            if mode == 'ai' else (lambda r: QColor(NIGHT_COLOURS[nights.index((r.get('meta') or {}).get('night') or '') % len(NIGHT_COLOURS)])) \
            if mode == 'night' else (lambda r: QColor('#5aa9ff'))
        c.set_rows(self.report['frames'])
        heads = ['', '№', 'Кадър', 'Вечер', 'Подбор'] + [l for _, l, b in METRICS if b] + ['Ст. оценка', 'Предупреждения']
        def cells(r):
            texts = ['✓' if r.get('decision') != 'excluded' else '✕', str(r.get('frameIndex', '')), r.get('name', ''), (r.get('meta') or {}).get('night', ''),
                     DECISION.get(r.get('decision'), 'Одобрен')] + [number(r.get(k), 0 if k in COUNTS else 2) for k, _, b in METRICS if b] + [
                     number(r.get('classicQuality'), 1), ' · '.join(w.get('message', '') for w in r.get('warnings') or [])]
            return [(text, '#e07070' if r.get('decision') == 'excluded' else None) for text in texts]
        self.table.fill(heads, self.report['frames'], cells)

    def row(self, ident):
        return next((r for r in self.report['frames'] if r['id'] == ident), None)

    def mark(self, ident):
        self.chart.ring(ident, self.chart.chosen)

    def _csv(self):
        target, _ = QFileDialog.getSaveFileName(self, 'Изнеси', self.path.with_suffix('.csv').name, '*.csv')
        if target:
            saved.write_csv(self.report, target)

    def _png(self):
        target, _ = QFileDialog.getSaveFileName(self, 'Изнеси диаграмата', self.path.with_suffix('.png').name, '*.png')
        if target:
            self.chart.grab().save(target, 'PNG')
