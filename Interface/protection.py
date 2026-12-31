"""Settings page for independent, versioned copies of local archives."""
from __future__ import annotations

import datetime as dt
from pathlib import Path
import time
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QCheckBox, QComboBox, QFileDialog, QLabel, QLineEdit, QMessageBox, QProgressBar
from Interface.fields import Fields
from Interface.icons import GREEN, RED
from Interface.rail import button, main, plain, quiet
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


def label(text=''):
    item = QLabel(text)
    item.setTextFormat(Qt.PlainText)
    return item


class ProtectionPanel(Fields):
    def __init__(self, manager: Manager):
        super().__init__(140, 206)
        self.manager = manager
        self.controls = []
        self.pending = False
        self.vault = None
        cfg = manager.config
        copies = self.section('Резервни копия').beside(self.button(quiet, 'task', 'Провери всички версии', lambda: self.run('verify'))).beside(
            self.button(main, 'copy', 'Копирай сега', lambda: self.run('backup'), height=28))
        self.fields, self.info = [], []
        for i, name in enumerate(('Първо копие', 'Второ копие, извън дома')):
            field = QLineEdit(cfg['targets'][i]['path'] if i < len(cfg['targets']) else '')
            field.setPlaceholderText('Папка на друг диск' if i == 0 else 'Втора папка по избор')
            field.setCursorPosition(0)
            field.setFixedHeight(26)
            self.fields.append(field)
            self.controls.append(field)
            copies.line((field, 1), self.button(plain, 'open', 'Избери папка…', lambda f=field: self.choose(f)), name=name)
            dot, status = QLabel(), label()
            dot.setFixedSize(8, 8)
            status.setObjectName('fieldnote')
            status.setWordWrap(True)
            copies.line(dot, (status, 1), name='', height=0)
            self.info.append((copies.row, dot, status))
        copies.note('Избери празни папки на отделни дискове. Пази едното копие извън дома.')
        self.auto = QCheckBox('Автоматично')
        self.auto.setChecked(cfg.get('automatic', True) if cfg['targets'] else True)
        self.period = QComboBox()
        for hrs, text in [(1,'Всеки час'), (6,'На 6 часа'), (12,'На 12 часа'), (24,'Всеки ден'), (168,'Всяка седмица')]:
            self.period.addItem(text, hrs)
        self.period.setCurrentIndex(self.period.findData(cfg['hours']))
        self.period.setFixedSize(130, 26)
        self.controls.extend((self.period, self.auto))
        copies.line(self.auto, self.period, self.button(quiet, 'tick', 'Приложи', self.configure), None, name='График')
        copies.note('Автоматичните копия и дневната проверка вървят само докато програмата е отворена.')
        self.warning = label()
        copies.note(self.warning)
        self.warning.setObjectName('fieldwarn')
        self.progress = QProgressBar()
        self.progress.setFixedHeight(12)
        self.progress.setTextVisible(False)
        self.stop = button(quiet, 'close', 'Спри', run=manager.cancel.set)
        copies.line((self.progress, 1), self.stop)
        self.working = copies.row
        self.result = label()
        self.result.setTextInteractionFlags(Qt.TextSelectableByMouse)
        copies.note(self.result)
        self.result.setObjectName('')
        self.say('')
        back = self.section('Възстановяване')
        self.locations, self.versions, self.file = QComboBox(), QComboBox(), QComboBox()
        self.versions.setPlaceholderText('Прочети версиите')
        self.file.setEditable(True)
        self.file.setInsertPolicy(QComboBox.NoInsert)
        self.file.lineEdit().setPlaceholderText('Избери файл')
        for box in (self.locations, self.versions, self.file):
            box.setMinimumWidth(0)
            box.setMinimumContentsLength(4)
            box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            box.setFixedHeight(26)
            self.controls.append(box)
        back.line((self.locations, 1), self.wide('open', 'Отвори друго копие…', self.external), name='От копие')
        back.line((self.versions, 1), self.button(plain, 'refresh', 'Прочети версиите', self.history), self.wide('restore', 'Всичко в нова папка…', self.restore), name='Версия')
        back.line((self.file, 1), self.button(plain, 'refresh', 'Прочети файловете', self.files), self.wide('bring', 'Извлечи файла…', self.extract), name='Един файл')
        back.note('Файловете и предишните версии остават непокътнати. При възстановяване автоматизациите се изключват.')
        self.locations.currentIndexChanged.connect(self.clear_versions)
        self.versions.currentIndexChanged.connect(self.file.clear)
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

    def button(self, kind, icon, text, run, **more):
        """One that rests while the copies work."""
        b = button(kind, icon, text, run=run, **more)
        b.setAutoDefault(False)
        self.controls.append(b)
        return b

    def wide(self, icon, text, run):
        b = self.button(quiet, icon, text, run)
        b.setMinimumWidth(164)
        return b

    def say(self, text):
        self.result.setText(text)
        self.result.setVisible(bool(text))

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
        self.working.setVisible(busy)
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
        for i, (row, dot, status) in enumerate(self.info):
            row.setVisible(i < len(targets))
            if i >= len(targets):
                continue
            t = targets[i]
            problem = t.get('backupError') or t.get('verifyError')
            dot.setStyleSheet(f"background:{RED if problem else GREEN if t.get('backup') else '#e8bc78'};border-radius:4px")
            if t.get('withoutBaseline') and not problem:
                status.setToolTip(f"Без предишна контролна сума · {t['withoutBaseline']}")
            else:
                status.setToolTip('')
            status.setText(problem or f"Запис · {when(t.get('backup'))}    Проверка · {when(t.get('verified'))}"
                           + (f"    Записи · {t['records']}" if 'records' in t else ''))
        self.locations.setPlaceholderText('Още няма копие')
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
        self.say(text)
        self.pending = True
        self.refresh()

        def complete(value, ok):
            self.pending = False
            self.refresh()
            if ok:
                done(value)
            else:
                self.say('Проблем · ' + str(value))
        background(work, lambda value: complete(value, True), lambda error: complete(error, False))

    def configure(self):
        paths = [f.text().strip() for f in self.fields if f.text().strip()]
        if not paths:
            self.say('Избери поне една папка.')
            return
        period, auto = self.period.currentData(), self.auto.isChecked()
        self.start('Проверка на папките…', lambda: self.manager.configure(paths, period, auto),
                   lambda _: self.say('Графикът е записан.' if auto else 'Избрано е ръчно копиране.'))

    def run(self, action):
        def done(report):
            if not report['ok']:
                if any(r.get('partial') for r in report['results']):
                    self.clear_versions()
                    self.say('Непълно копие. Прочети версиите за спасените файлове.')
                    return
                self.say('Има грешки. Провери реда на всяко копие.')
                return
            result = report['results'][0]
            text = 'Копията са записани и проверени.' if action == 'backup' else 'Всички версии са проверени.'
            if result.get('withoutBaseline'):
                text += f" Без предишен отпечатък в каталога · {result['withoutBaseline']}"
            self.say(text)
            self.clear_versions()
        self.start('Копиране…' if action == 'backup' else 'Проверка…', lambda: self.manager.run(action), done)

    def history(self, folder=None):
        self.clear_versions()
        index = self.locations.currentIndex()
        if folder is None and index < 0:
            self.say('Избери хранилище.')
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
            self.say(f'Версии · {len(versions)}   {self.vault.path}')
        self.start('Зареждане…', read, done)

    def external(self):
        folder = QFileDialog.getExistingDirectory(self, 'Отвори резервно копие')
        if folder:
            self.history(folder=Path(folder))

    def selected(self):
        if not self.vault or not self.versions.currentData():
            self.say('Първо избери версия.')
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
            self.say(f'Файлове · {len(names)}')
        self.start('Прочитане…', lambda: sorted(vault.manifest(version)['files']), done)

    def extract(self):
        vault, version = self.selected()
        name = self.file.currentText()
        if not vault or not name:
            return
        path, _ = QFileDialog.getSaveFileName(self, 'Извлечи в нов файл', Path(name).name)
        if path:
            self.start('Извличане…', lambda: self.manager.extract(vault, version, name, Path(path)),
                       lambda out: self.say('Проверен файл · ' + str(out)))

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
            question = f'Аварийното копие съдържа само проверени файлове без каталог. Да ги извлека ли?\n{target}'
        if QMessageBox.question(self, 'Възстановяване', question, QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No) != QMessageBox.Yes:
            return
        self.start('Възстановяване…', lambda: self.manager.restore(vault, version, target),
                   lambda r: self.say(f"Възстановени · {r['restored']}   {r['path']}"))
