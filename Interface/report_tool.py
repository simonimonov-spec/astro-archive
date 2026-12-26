"""The tool „Отчет за обект“: how much light there is for an object, by night and filter, and the text for AstroBin."""
from __future__ import annotations
from pathlib import Path
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication, QIntValidator, QPixmap
from PySide6.QtWidgets import (QComboBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPlainTextEdit,
                               QPushButton, QScrollArea, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)
from Backend.Analysis import object_report
from Interface.quality_tool import flow, number, small
from Interface.side_tool import BAR, SideTool, hours, muted
from Interface.worker import background

SAVED = 'astrobinFilters'  # in the profile: {telescope|filter: number}


class ReportTool(SideTool):
    NAME = 'Отчет за обект'

    def build(self):
        self.made, self.wanted, self.touched, self.fields, self.ticket = None, None, False, {}, None
        lay = self.block('Обект')
        form = QFormLayout()
        form.setSpacing(3)
        self.object, self.night, self.which = QComboBox(), QComboBox(), QComboBox()
        self.object.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.which.addItem('Без отхвърлените', True)
        self.which.addItem('Всички', False)
        for name, box in (('Обект', self.object), ('Нощи', self.night), ('Кадри', self.which)):
            form.addRow(name, box)
        lay.addLayout(form)

        lay = self.block('AstroBin')
        self.hint = muted('AstroBin иска номера на филтъра от своя списък, не името. Въвежда се веднъж.', True)
        self.hint.setToolTip('Отвори филтъра в „Equipment“ на astrobin.com: номерът е в адреса на страницата')
        lay.addWidget(self.hint)
        self.filters = QFormLayout()
        self.filters.setSpacing(3)
        lay.addLayout(self.filters)
        self.b_copy = QPushButton('Копирай за AstroBin')
        self.b_copy.setObjectName('accent')
        lay.addWidget(self.b_copy)

        lay = self.block('Запазване')
        self.b_csv, self.b_png = small('Таблица CSV…'), small('Снимка PNG…')
        lay.addLayout(flow(self.b_csv, self.b_png))

        self.page = QWidget()
        self.page.setObjectName('sidetool')
        self.page.setAttribute(Qt.WA_StyledBackground)
        self.sheet = QVBoxLayout(self.page)
        self.sheet.setContentsMargins(22, 16, 22, 16)
        self.sheet.setSpacing(12)
        scroll = QScrollArea()
        scroll.setWidget(self.page)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.verticalScrollBar().setStyleSheet(BAR)
        self.right.addWidget(scroll, 1)

        self.object.currentIndexChanged.connect(lambda _: self._object())
        self.night.currentIndexChanged.connect(lambda _: self.read())
        self.which.currentIndexChanged.connect(lambda _: self.read())
        self.b_copy.clicked.connect(self.copy)
        self.b_csv.clicked.connect(self.save_csv)
        self.b_png.clicked.connect(self.save_png)
        from Interface.plugin_ui import events
        self.later = QTimer(self, singleShot=True, interval=800, timeout=self._objects)
        events(self.app).archive_changed.connect(self.later.start)
        self.saving = QTimer(self, singleShot=True, interval=700, timeout=self._keep)
        self.render()
        self._objects()

    def set_files(self, ids):
        """The object of the frames chosen in the archive, until one is chosen here by hand."""
        if self.touched or not ids:
            return
        try:
            self.wanted = self.app.catalog.record(ids[0])['meta'].get('object')
        except (OSError, ValueError):
            return
        at = self.object.findData(self.wanted)
        if at >= 0:
            self.object.blockSignals(True)
            self.object.setCurrentIndex(at)
            self.object.blockSignals(False)
            self._object(False)

    def came_back(self):
        self.later.start()

    def _background(self, work, done):
        self.ticket = ticket = object()
        self.waiting(True)
        def answer(value, error=''):
            try:
                if ticket is self.ticket:
                    self.waiting(False)
                    done(value) if not error else self.warn(error)
            except RuntimeError as problem:  # the window was closed meanwhile
                if 'already deleted' not in str(problem):
                    raise
        background(work, answer, lambda error: answer(None, error))

    def _objects(self):
        def done(rows):
            current = self.wanted or self.object.currentData()
            self.object.blockSignals(True)
            self.object.clear()
            for name, frames, stacks in rows:
                self.object.addItem(name, name)
            self.object.setCurrentIndex(max(0, self.object.findData(current)))
            self.object.blockSignals(False)
            self._object(False)
        self._background(lambda: object_report.objects(self.app.store), done)

    def _object(self, by_hand=True):
        if by_hand:
            self.touched = True
        self.wanted = self.object.currentData()
        self.night.blockSignals(True)
        self.night.clear()
        self.night.blockSignals(False)
        self.read()

    def read(self):
        name, night, skip = self.object.currentData(), self.night.currentData() or None, self.which.currentData()
        if not name:
            self.made = None
            self.render()
            return
        def done(made):
            self.made = made
            self.night.blockSignals(True)
            self.night.clear()
            self.night.addItem(f"Всички ({len(made['nights'])})", '')
            for n in made['nights']:
                self.night.addItem(n, n)
            self.night.setCurrentIndex(max(0, self.night.findData(night or '')))
            self.night.blockSignals(False)
            self._fields()
            self.render()
        self._background(lambda: object_report.report(self.app.store, name, night, skip), done)

    # The filters' numbers
    def _fields(self):
        while self.filters.rowCount():
            self.filters.removeRow(0)
        self.fields = {}
        saved = self.app.settings.value.get(SAVED) or {}
        several = len(self.made['telescopes']) > 1
        for r in self.made['rows']:
            key = object_report.filter_key(r)
            if key in self.fields:
                continue
            field = QLineEdit(str(saved.get(key) or ''))
            field.setPlaceholderText('номер')
            field.setValidator(QIntValidator(1, 99_999_999, field))
            field.textChanged.connect(self._typed)
            self.fields[key] = field
            name = r['filter'] or 'Без филтър'
            self.filters.addRow(f"{name} · {r['telescope']}" if several else name, field)

    def numbers(self):
        return {key: int(field.text()) for key, field in self.fields.items() if field.text().isdigit() and int(field.text())}

    def _typed(self):
        self.text.setPlainText(object_report.astrobin(self.made, self.numbers()))
        self.saving.start()

    def _keep(self):
        settings = self.app.settings
        with settings.lock:
            saved = dict(settings.value.get(SAVED) or {})
            for key in self.fields:
                saved.pop(key, None)
            settings.value[SAVED] = saved | self.numbers()
            settings.save()

    # The page
    def render(self):
        def empty(lay):
            while lay.count():
                item = lay.takeAt(0)
                widget = item.widget()
                if widget:
                    widget.setParent(None)
                    widget.deleteLater()
                elif item.layout():
                    empty(item.layout())
        empty(self.sheet)
        made = self.made
        some = bool(made and made['rows'])
        for b in (self.b_copy, self.b_csv, self.b_png):
            b.setEnabled(some)
        if not some:
            self.sheet.addWidget(muted('Няма кадри за този избор.' if made else 'Избери обект.'))
            self.sheet.addStretch(1)
            return
        title = QLabel(made['object'])
        title.setTextFormat(Qt.PlainText)
        title.setStyleSheet('font-size:17pt;font-weight:600')
        self.sheet.addWidget(title)
        cards = QHBoxLayout()
        cards.setSpacing(26)
        sharp = (f"{number(made['fwhm'], 1)}″" if made['fwhm'] else f"{number(made['fwhmPixels'], 1)} px") if made['fwhmPixels'] else None
        nights = made['shown']
        for big, under in ((hours(made['seconds']), 'общо време'), (str(made['number']), 'кадър' if made['number'] == 1 else 'кадъра'),
                           (str(nights), 'нощ' if nights == 1 else 'нощи')) + (((sharp, 'FWHM, медиана'),) if sharp else ()):
            card = QVBoxLayout()
            card.setSpacing(2)
            label = QLabel(big)
            label.setFixedHeight(28)
            label.setStyleSheet('font-size:14pt')
            card.addWidget(label)
            card.addWidget(muted(under))
            cards.addLayout(card)
        cards.addStretch(1)
        self.sheet.addLayout(cards)
        notes = []
        if made['stacks']:
            notes.append('Отделните кадри не са в архива: числата са от стаковете.')
        if made['leftOut']:
            notes.append(f"Без {made['leftOut']} отхвърлени.")
        if notes:
            self.sheet.addWidget(muted(' '.join(notes), True))
        several = len(made['telescopes']) > 1
        head = ['Нощ'] + (['Телескоп'] if several else []) + ['Филтър', 'Кадри', 'Експозиция', 'Общо', 'Gain', 'FWHM']
        rows = [[r['night'] or '—'] + ([r['telescope']] if several else []) + [r['filter'] or '—', str(r['number']), f"{r['exposure']:g} s".replace('.', ','),
                hours(r['seconds']), '—' if r['gain'] is None else f"{r['gain']:g}".replace('.', ','), f"{number(r['fwhm'], 1)}″" if r['fwhm'] else '—'] for r in made['rows']]
        rows.append(['Общо'] + [''] * (several + 1) + [str(made['number']), '', hours(made['seconds']), '', ''])
        self.sheet.addWidget(self._heading('По филтри и нощи'))
        self.sheet.addWidget(self._table(head, rows, True))
        self.sheet.addWidget(self._heading('Калибрация'))
        c = made['calibration']
        self.sheet.addWidget(self._table(['Dark', 'Flat', 'Bias'], [[str(c[k]) if c[k] else 'няма в архива' for k in ('darks', 'flats', 'bias')]]))
        self.sheet.addWidget(self._heading('Ще се копира в AstroBin'))
        self.text = QPlainTextEdit(object_report.astrobin(made, self.numbers()))
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.text.setStyleSheet('font-family:Consolas')
        self.text.setFixedHeight(min(240, 34 + self.text.fontMetrics().lineSpacing() * (len(made['rows']) + 2)))
        self.sheet.addWidget(self.text)
        self.sheet.addStretch(1)

    @staticmethod
    def _heading(text):
        label = QLabel(text)
        label.setStyleSheet('font-weight:600;color:#cccccc')
        return label

    @staticmethod
    def _table(head, rows, total=False):
        table = QTableWidget(len(rows), len(head))
        table.setHorizontalHeaderLabels(head)
        table.verticalHeader().hide()
        table.setShowGrid(False)
        table.setAlternatingRowColors(True)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setSelectionMode(QTableWidget.NoSelection)
        table.setFocusPolicy(Qt.NoFocus)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        table.verticalHeader().setDefaultSectionSize(24)
        table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        for i, row in enumerate(rows):
            for j, value in enumerate(row):
                item = QTableWidgetItem(value)
                if total and i == len(rows) - 1:
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                table.setItem(i, j, item)
        table.setFixedHeight(24 * len(rows) + table.horizontalHeader().sizeHint().height() + 6)  # the page scrolls, not the table
        return table

    # Out of the program
    def copy(self):
        QGuiApplication.clipboard().setText(self.text.toPlainText())
        missing = any(not f.text() for f in self.fields.values())
        self.status.emit('Копирано. В AstroBin: „Import CSV“ при данните за заснемането.' if not missing
                         else 'Копирано без номер на филтър: в AstroBin филтърът ще трябва да се избере на ръка.')

    def _target(self, title, suffix):
        name = ''.join('_' if c in '<>:"/\\|?*' else c for c in self.made['object']) + f' · отчет{suffix}'
        return QFileDialog.getSaveFileName(self, title, name, '*' + suffix)[0]

    def save_csv(self):
        target = self._target('Таблица CSV', '.csv')
        if target:
            try:
                Path(target).write_text(object_report.table(self.made), encoding='utf-8-sig', newline='')
            except OSError as error:
                self.warn(str(error))
            else:
                self.status.emit(f'Записано: {Path(target).name}')

    def save_png(self):
        target = self._target('Снимка PNG', '.png')
        if target:
            picture = QPixmap(self.page.size() * 2)
            picture.setDevicePixelRatio(2)
            self.page.render(picture)
            if picture.save(target, 'PNG'):
                self.status.emit(f'Записано: {Path(target).name}')
            else:
                self.warn('Снимката не се записа. Провери папката.')

    def closeEvent(self, event):
        if self.saving.isActive():  # a number typed a moment ago
            self.saving.stop()
            self._keep()
        super().closeEvent(event)
