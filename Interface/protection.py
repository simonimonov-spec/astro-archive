"""Settings page for independent, versioned copies of local archives."""
from __future__ import annotations

import datetime as dt
from pathlib import Path
import time
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QProgressBar, QPushButton, QVBoxLayout, QWidget)
from Interface.worker import background
from Backend.Foundation.protection import Vault
from Backend.Foundation.protection_manager import Manager


def when(stamp):
    return dt.datetime.fromtimestamp(stamp).strftime('%d.%m.%Y %H:%M') if stamp else '—'


def status(manager):
    # No disk access on the GUI thread. Timestamps refer to completed operations only.
    cfg = manager.config
    targets = cfg['targets']
    if manager.problem:
        return 'Защита · грешка', manager.problem
    if not targets:
        return 'Защита · настрой', 'Няма настроено резервно копие на кадрите.'
    if manager.lock.locked():
        return 'Защита · работи', 'Отвори, за да видиш напредъка.'
    for target in targets:
        error = target.get('backupError') or target.get('verifyError')
        if error:
            return 'Защита · грешка', error
    if any(not t.get('backup') for t in targets):
        return 'Защита · липсва запис', 'Първото копиране още не е завършено.'
    now = time.time()
    oldest = min(t['backup'] for t in targets)
    if now - oldest > cfg['hours'] * 3600 + 900:
        return 'Защита · закъснение', 'Последен запис на най-старото копие · ' + when(oldest)
    if any(now - t.get('verified', 0) > 86400 + 900 for t in targets):
        return 'Защита · провери', 'Нужна е пълна проверка на версиите.'
    return f'Папки с копия · {len(targets)} от 2', 'Последен запис на най-старото копие · ' + when(oldest)


def label(text='', muted=False):
    item = QLabel(text)
    item.setTextFormat(Qt.PlainText)
    item.setWordWrap(True)
    if muted:
        item.setObjectName('muted')
    return item


class ProtectionPanel(QWidget):
    def __init__(self, manager: Manager):
        super().__init__()
        self.manager = manager
        self.setObjectName('protection')
        self.box = box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(7)
        self.controls = []
        self.pending = False
        self.vault = None
        self.heading('Резервни копия')
        box.addWidget(label('Избери празни папки на отделни носители. Пази едното копие извън дома. '
                            'Настройките тук се прилагат с „Приложи“.', True))
        cfg = manager.config
        self.fields, self.info = [], []
        for i in range(2):
            line = self.row()
            line.addWidget(label(str(i + 1)))
            field = QLineEdit()
            field.setPlaceholderText('Папка на друг диск' if i == 0 else 'Втора папка по избор')
            if i < len(cfg['targets']):
                field.setText(cfg['targets'][i]['path'])
            field.setCursorPosition(0)
            line.addWidget(field, 1)
            self.fields.append(field)
            self.controls.append(field)
            self.button(line, 'Избери…', lambda _, f=field: self.choose(f))
            status = label('', True)
            self.info.append(status)
            box.addWidget(status)
        line = self.row()
        self.auto = QCheckBox('Автоматично')
        self.auto.setChecked(cfg.get('automatic', True) if cfg['targets'] else True)
        line.addWidget(self.auto)
        self.period = QComboBox()
        for hrs, text in [(1,'Всеки час'), (6,'На 6 часа'), (12,'На 12 часа'), (24,'Всеки ден'), (168,'Всяка седмица')]:
            self.period.addItem(text, hrs)
        self.period.setCurrentIndex(self.period.findData(cfg['hours']))
        self.controls.extend((self.period, self.auto))
        line.addWidget(self.period)
        line.addStretch()
        self.button(line, 'Приложи', self.configure)
        self.warning = label()
        self.warning.setStyleSheet('color:#e8bc78')
        box.addWidget(self.warning)
        box.addWidget(label('Автоматичните копия и дневната проверка работят при включен график и отворена програма.', True))
        line = self.row()
        self.button(line, 'Копирай сега', lambda: self.run('backup')).setObjectName('accent')
        self.button(line, 'Провери всички версии', lambda: self.run('verify'))
        line.addStretch()
        self.stop = QPushButton('Спри')
        self.stop.clicked.connect(manager.cancel.set)
        line.addWidget(self.stop)
        self.progress = QProgressBar()
        self.progress.setFixedHeight(12)
        self.progress.setTextVisible(False)
        box.addWidget(self.progress)
        self.result = label()
        self.result.setTextInteractionFlags(Qt.TextSelectableByMouse)
        box.addWidget(self.result)
        self.heading('Възстановяване')
        line = self.row()
        self.locations = QComboBox()
        line.addWidget(self.locations, 1)
        self.controls.append(self.locations)
        self.button(line, 'Версии', self.history)
        self.button(line, 'Отвори друго копие…', self.external)
        line = self.row()
        self.versions = QComboBox()
        self.versions.setPlaceholderText('Избери „Версии“')
        self.versions.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        line.addWidget(self.versions, 1)
        self.controls.append(self.versions)
        self.button(line, 'В нова папка…', self.restore)
        self.locations.currentIndexChanged.connect(self.clear_versions)
        self.file = QComboBox()
        self.file.setEditable(True)
        self.file.setInsertPolicy(QComboBox.NoInsert)
        self.file.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.file.lineEdit().setPlaceholderText('Избери файл от версията')
        self.controls.append(self.file)
        self.versions.currentIndexChanged.connect(self.file.clear)
        line = self.row()
        self.button(line, 'Файлове', self.files)
        line.addWidget(self.file, 1)
        self.button(line, 'Извлечи…', self.extract)
        box.addWidget(label('Файловете и предишните версии остават непокътнати. '
                            'При възстановяване автоматизациите се изключват.', True))
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.seen = None
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self.timer.start(700)

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def heading(self, text):
        title = label(text)
        title.setStyleSheet('font-size:15px;font-weight:600;margin-top:3px')
        self.box.addWidget(title)

    def row(self):
        row = QHBoxLayout()
        self.box.addLayout(row)
        return row

    def button(self, row, text, slot):
        button = QPushButton(text)
        button.setAutoDefault(False)
        button.clicked.connect(slot)
        self.controls.append(button)
        row.addWidget(button)
        return button

    def choose(self, field):
        path = QFileDialog.getExistingDirectory(self, 'Празна папка за резервни копия')
        if path:
            field.setText(path)

    def clear_versions(self):
        self.vault = None
        self.versions.clear()
        self.file.clear()

    def refresh(self):
        busy = self.manager.lock.locked() or self.pending
        for widget in self.controls:
            widget.setEnabled(not busy)
        self.stop.setEnabled(busy)
        self.progress.setVisible(busy)
        n, count = self.manager.progress or (0, 0)
        self.progress.setRange(0, count)
        self.progress.setValue(n)
        cfg = self.manager.config
        if self.seen is cfg:
            return
        self.seen = cfg
        targets = cfg['targets']
        paths = [t['path'] for t in targets]
        if paths != [self.locations.itemData(i) for i in range(self.locations.count())]:
            self.locations.clear()
            self.locations.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            for n, path in enumerate(paths, 1):
                self.locations.addItem(f'Копие {n} · {path}', path)
        for i, status in enumerate(self.info):
            status.setVisible(i < len(targets))
            if i >= len(targets):
                continue
            t = targets[i]
            problem = t.get('backupError') or t.get('verifyError')
            if t.get('withoutBaseline') and not problem:
                status.setToolTip(f"Без предишна контролна сума · {t['withoutBaseline']}")
            else:
                status.setToolTip('')
            status.setText(problem or f"Запис · {when(t.get('backup'))}    Проверка · {when(t.get('verified'))}"
                           + (f"    Записи · {t['records']}" if 'records' in t else ''))
        self.warning.setText(self.manager.problem or ('Липсва независимо резервно копие.' if not targets
                             else 'Провери дали папките са на отделни физически дискове.'))
        if targets:
            def topology(ok):
                if self.seen is cfg and not self.manager.problem:
                    self.warning.setText('Копията са на отделни дискове. Провери лично дали едното е извън обекта.'
                                         if ok else 'Няма потвърдени два отделни носителя извън основния диск.')
            background(self.manager.independent, topology)

    def start(self, text, work, done):
        if self.pending:
            return
        self.result.setText(text)
        self.pending = True
        self.refresh()

        def complete(value, ok):
            self.pending = False
            self.refresh()
            if ok:
                done(value)
            else:
                self.result.setText('Проблем · ' + str(value))
        background(work, lambda value: complete(value, True), lambda error: complete(error, False))

    def configure(self):
        paths = [f.text().strip() for f in self.fields if f.text().strip()]
        if not paths:
            self.result.setText('Избери поне една папка.')
            return
        period, auto = self.period.currentData(), self.auto.isChecked()
        self.start('Проверка на папките…', lambda: self.manager.configure(paths, period, auto),
                   lambda _: self.result.setText('Графикът е записан.' if auto else 'Избрано е ръчно копиране.'))

    def run(self, action):
        def done(report):
            if not report['ok']:
                if any(r.get('partial') for r in report['results']):
                    self.clear_versions()
                    self.result.setText('Непълно копие. Отвори „Версии“ за спасените файлове.')
                    return
                self.result.setText('Има грешки. Провери реда на всяко копие.')
                return
            result = report['results'][0]
            text = 'Копията са записани и проверени.' if action == 'backup' else 'Всички версии са проверени.'
            if result.get('withoutBaseline'):
                text += f" Без предишен отпечатък в каталога · {result['withoutBaseline']}"
            self.result.setText(text)
            self.clear_versions()
        self.start('Копиране…' if action == 'backup' else 'Проверка…', lambda: self.manager.run(action), done)

    def history(self, checked=False, folder=None):
        self.clear_versions()
        index = self.locations.currentIndex()
        if folder is None and index < 0:
            self.result.setText('Избери хранилище.')
            return
        def read():
            vault = Vault.open(folder) if folder else self.manager._vault(self.manager.config['targets'][index])
            return vault, vault.history()
        def done(pair):
            self.vault, versions = pair
            for name in versions:
                prefix = 'Аварийно · само файлове · ' if name.endswith('.partial.json') else ''
                self.versions.addItem(prefix + when(int(name[:20]) / 1e9) + ' · ' + name[21:29], name)
            if versions:
                self.versions.setCurrentIndex(0)
            self.result.setText(f'Версии · {len(versions)}   {self.vault.path}')
        self.start('Зареждане…', read, done)

    def external(self):
        folder = QFileDialog.getExistingDirectory(self, 'Отвори резервно копие')
        if folder:
            self.history(folder=Path(folder))

    def selected(self):
        if not self.vault or not self.versions.currentData():
            self.result.setText('Първо избери версия.')
            return None, None
        return self.vault, self.versions.currentData()

    def files(self):
        vault, version = self.selected()
        if not vault:
            return
        def done(names):
            self.file.clear()
            self.file.addItems(names)
            self.file.setCurrentIndex(0)
            self.file.completer().setFilterMode(Qt.MatchContains)
            self.result.setText(f'Файлове · {len(names)}')
        self.start('Прочитане…', lambda: sorted(vault.manifest(version)['files']), done)

    def extract(self):
        vault, version = self.selected()
        name = self.file.currentText()
        if not vault or not name:
            return
        path, _ = QFileDialog.getSaveFileName(self, 'Извлечи в нов файл', Path(name).name)
        if path:
            self.start('Извличане…', lambda: self.manager.extract(vault, version, name, Path(path)),
                       lambda out: self.result.setText('Проверен файл · ' + str(out)))

    def restore(self):
        vault, version = self.selected()
        if not vault:
            return
        parent = QFileDialog.getExistingDirectory(self, 'Къде да се създаде нова папка?')
        if not parent:
            return
        target = Path(parent) / ('AstroArchive-' + dt.datetime.now().strftime('%Y%m%d-%H%M%S'))
        question = f'Да възстановя ли цялата версия от {self.versions.currentText()} в нова папка?\n{target}'
        if version.endswith('.partial.json'):
            question = f'Аварийното копие съдържа само проверени файлове без каталог. Да ги извлека ли?\\n{target}'
        if QMessageBox.question(self, 'Възстановяване', question, QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No) != QMessageBox.Yes:
            return
        self.start('Възстановяване…', lambda: self.manager.restore(vault, version, target),
                   lambda r: self.result.setText(f"Възстановени · {r['restored']}   {r['path']}"))
