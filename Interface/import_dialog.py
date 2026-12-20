"""Import files into an archive (chosen variants 1 + 3).

1. A window with a preview: pick a folder or files, see every file and where it will go, choose
   copy or move (the engine remembers the choice per archive), then import. A file that lacks a
   value the archive's tree needs is marked "!" and you say where it goes.
3. Watched folders: the program notices new files itself (for example from the telescope) and
   offers them in a card above the archive list; this module also holds the window that manages them.
"""
from __future__ import annotations
from pathlib import Path
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QMessageBox,
                               QProgressBar, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)
from Backend.Archive.structure import FIELDS
from Interface import icons
from Interface.archive_create import segment
from Interface.archive_panel import line
from Interface.worker import background

OK, MISSING = '#5fd39a', '#f0b35a'


def archives_with_path(app):
    return [a for a in app.settings.value.get('archives', []) if a.get('path') and not a.get('hidden')]


class ImportDialog(QDialog):
    def __init__(self, app, archive_id=None, paths=None, parent=None):
        super().__init__(parent)
        self.app, self.token, self.groups, self.placements, self.task, self.result = app, None, [], {}, None, ''
        self.setWindowTitle('Внеси файлове')
        self.resize(760, 520)
        head = QHBoxLayout()
        head.setContentsMargins(12, 8, 12, 8)
        title = QLabel('Внеси файлове')
        title.setObjectName('title')
        self.archive = QComboBox()
        for a in archives_with_path(app):
            self.archive.addItem(icons.archive_icon(icons.archive_role(a, '', 'archive')), a['name'], a['id'])
        if archive_id is not None and self.archive.findData(archive_id) >= 0:
            self.archive.setCurrentIndex(self.archive.findData(archive_id))
        folder, files = QPushButton('Папка…'), QPushButton('Файлове…')
        folder.clicked.connect(self._folder)
        files.clicked.connect(self._files)
        head.setSpacing(8)
        for w in (title, QLabel('в'), self.archive):
            head.addWidget(w)
        head.addStretch(1)
        head.addWidget(folder)
        head.addWidget(files)
        self.summary = QLabel('Избери папка или файлове.')
        self.summary.setObjectName('muted')
        self.summary.setContentsMargins(12, 6, 12, 6)
        self.table = QTreeWidget()
        self.table.setRootIsDecorated(False)
        self.table.setHeaderLabels(['', 'Име', 'Къде ще отиде', ''])
        self.table.header().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.setColumnWidth(0, 26)
        self.table.setColumnWidth(1, 220)
        self.table.itemDoubleClicked.connect(lambda item, _: self._place(item))
        mode_row, self.mode = segment(['Копирай', 'Премести'])
        self.mode.button(0).setToolTip('Оригиналите остават където са.')
        self.mode.button(1).setToolTip('Копира, проверява копието и праща оригинала в кошчето.')
        self.progress = QProgressBar()
        self.progress.hide()
        self.ok = QPushButton('Внеси')
        self.ok.setObjectName('accent')
        self.ok.setEnabled(False)
        self.ok.clicked.connect(self._import)
        cancel = QPushButton('Отказ')
        cancel.clicked.connect(self.reject)
        foot = QHBoxLayout()
        foot.setContentsMargins(12, 8, 12, 10)
        foot.addLayout(mode_row)
        remembered = QLabel('помни се за следващия път')
        remembered.setObjectName('muted')
        foot.addWidget(remembered)
        foot.addWidget(self.progress, 1)
        foot.addStretch(0)
        foot.addWidget(cancel)
        foot.addWidget(self.ok)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addLayout(head)
        lay.addWidget(line())
        lay.addWidget(self.summary)
        lay.addWidget(line())
        lay.addWidget(self.table, 1)
        lay.addWidget(line())
        lay.addLayout(foot)
        self.sources = []
        self._archive_changed()
        self.archive.currentIndexChanged.connect(self._archive_changed)
        if paths:
            self.preview(paths)

    def archive_id(self):
        return self.archive.currentData()

    def _archive_changed(self):
        row = next((a for a in archives_with_path(self.app) if a['id'] == self.archive_id()), {})
        self.mode.button(1 if row.get('importDefault') == 'move' else 0).setChecked(True)
        if self.sources:
            self.preview(self.sources)  # the tree differs per archive

    def _folder(self):
        folder = QFileDialog.getExistingDirectory(self, 'Папка с кадри (и подпапките ѝ)')
        if folder:
            self.preview([folder])

    def _files(self):
        files, _ = QFileDialog.getOpenFileNames(self, 'Кадри за внасяне')
        if files:
            self.preview(files)

    # Preview --------------------------------------------------------------------------------
    def preview(self, paths):
        self.sources, self.placements = list(paths), {}
        self.ok.setEnabled(False)
        self.table.clear()
        self.summary.setText('Преглед на файловете…')
        archive = self.archive_id()
        work = lambda: self.app.wait_task(self.app.call('archive.import.preview', dict(paths=self.sources, archiveId=archive)))
        background(work, self._show, lambda error: self.summary.setText(error))

    def _show(self, result):
        self.token, self.groups = result['token'], result['groups']
        self.table.clear()
        for g in self.groups:
            where = ' › '.join(x for x in (g['telescope'], g['object'], g['night']) if x)
            for f in g['files']:
                item = QTreeWidgetItem(['', f['name'], where, ''])
                item.setData(0, Qt.UserRole, f)
                self.table.addTopLevelItem(item)
                self._mark(item)
        self._count()

    def _mark(self, item):
        f = item.data(0, Qt.UserRole)
        open_fields = [m for m in f.get('missing') or [] if m not in self.placements.get(f['index'], {})]
        item.setText(0, '!' if open_fields else '✓')
        item.setForeground(0, QColor(MISSING if open_fields else OK))
        item.setForeground(2, QColor(MISSING if open_fields else '#e4e4e4'))
        item.setText(3, 'Избери…' if open_fields else '')
        item.setToolTip(2, ('Липсва: ' + ', '.join(FIELDS.get(m, m) for m in open_fields) + '. Двоен клик, за да избереш.') if open_fields else '')

    def _count(self):
        files = [self.table.topLevelItem(i).data(0, Qt.UserRole) for i in range(self.table.topLevelItemCount())]
        waiting = sum(1 for f in files if [m for m in f.get('missing') or [] if m not in self.placements.get(f['index'], {})])
        ready = len(files) - waiting
        self.summary.setText(f'{len(files)} файла · {ready} готови' + (f' · {waiting} чакат да избереш място (двоен клик)' if waiting else ''))
        self.ok.setText(f'Внеси {ready}' if waiting else 'Внеси')
        self.ok.setEnabled(bool(files))

    def _place(self, item):
        """Where a file without its own value goes: one question per missing field."""
        f = item.data(0, Qt.UserRole)
        values = dict(self.placements.get(f['index'], {}))
        for field in f.get('missing') or []:
            text, ok = QInputDialog.getText(self, f['name'], f'{FIELDS.get(field, field)}:', text=values.get(field, ''))
            if not ok:
                return
            if text.strip():
                values[field] = text.strip()
        self.placements[f['index']] = values
        self._mark(item)
        self._count()

    # Import ---------------------------------------------------------------------------------
    def _import(self):
        files = [self.table.topLevelItem(i).data(0, Qt.UserRole) for i in range(self.table.topLevelItemCount())]
        skipped = [f for f in files if [m for m in f.get('missing') or [] if m not in self.placements.get(f['index'], {})]]
        if skipped and QMessageBox.question(self, 'Внеси файлове', f'{len(skipped)} файла нямат място и ще отидат в „Неизвестен…“. Да продължа ли?') != QMessageBox.Yes:
            return
        mode = 'move' if self.mode.checkedId() == 1 else 'copy'
        try:
            started = self.app.call('archive.import', dict(token=self.token, mode=mode, placements={str(i): v for i, v in self.placements.items()}))
        except Exception as error:
            QMessageBox.warning(self, 'Внеси файлове', str(error))
            return
        self.task = started['taskId']
        self.ok.setEnabled(False)
        self.progress.show()
        self.timer = QTimer(self, interval=200, timeout=self._poll)
        self.timer.start()

    def _poll(self):
        with self.app.jobs.lock:
            task = dict(self.app.jobs.tasks[self.task])
        self.progress.setValue(int(task.get('progress', 0) * 100))
        self.summary.setText(task.get('phase', ''))
        if task['state'] == 'running':
            return
        self.timer.stop()
        if task['state'] == 'completed':
            r = task['result']
            self.result = f"Внесени: {len(r['imported'])}" + (f" · вече в архива: {len(r['duplicates'])}" if r['duplicates'] else '')                 + (f" · с грешка: {len(r['errors'])}" if r['errors'] else '')
            self.accept()
        else:
            QMessageBox.warning(self, 'Внеси файлове', task.get('problem') or 'Внасянето спря.')
            self.ok.setEnabled(True)


class WatchFoldersDialog(QDialog):
    """Folders the program watches for new files (up to 12), each into a chosen archive."""
    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app = app
        self.setWindowTitle('Наблюдавани папки')
        self.resize(620, 360)
        self.list = QTreeWidget()
        self.list.setRootIsDecorated(False)
        self.list.setHeaderLabels(['Папка', 'Архив', 'Пита преди внасяне'])
        self.list.header().setSectionResizeMode(0, QHeaderView.Stretch)
        add, remove, close = QPushButton('+ Папка'), QPushButton('Махни'), QPushButton('Готово')
        close.setObjectName('accent')
        add.clicked.connect(self._add)
        remove.clicked.connect(self._remove)
        close.clicked.connect(self.accept)
        note = QLabel('Новите файлове в тези папки се предлагат за внасяне над списъка на архива.')
        note.setObjectName('muted')
        note.setWordWrap(True)
        row = QHBoxLayout()
        row.addWidget(add)
        row.addWidget(remove)
        row.addStretch(1)
        row.addWidget(close)
        lay = QVBoxLayout(self)
        lay.addWidget(note)
        lay.addWidget(self.list, 1)
        lay.addLayout(row)
        self.fill()

    def watched(self):
        return [dict(w) for w in self.app.settings.value.get('watchFolders', [])]

    def fill(self):
        self.list.clear()
        names = {a['id']: a['name'] for a in archives_with_path(self.app)}
        for w in self.watched():
            item = QTreeWidgetItem([w['path'], names.get(w.get('archiveId'), 'по вида на файла'), ''])
            item.setData(0, Qt.UserRole, w['id'])
            item.setCheckState(0, Qt.Checked if w.get('enabled') else Qt.Unchecked)
            item.setCheckState(2, Qt.Checked if w.get('ask') else Qt.Unchecked)
            self.list.addTopLevelItem(item)
        self.list.itemChanged.connect(self._changed)

    def save(self, watched):
        try:
            self.app.source_settings(dict(watchFolders=watched))
        except Exception as error:
            QMessageBox.warning(self, 'Наблюдавани папки', str(error))
        self.list.itemChanged.disconnect(self._changed)
        self.fill()

    def _add(self):
        folder = QFileDialog.getExistingDirectory(self, 'Папка за наблюдение')
        if not folder:
            return
        archives = archives_with_path(self.app)
        names = [a['name'] for a in archives]
        name, ok = QInputDialog.getItem(self, 'Наблюдавани папки', 'В кой архив:', names, 0, False)
        if not ok:
            return
        archive = archives[names.index(name)]['id']
        self.save(self.watched() + [dict(path=folder, kind='folder', enabled=True, archiveId=archive, ask=True)])

    def _remove(self):
        item = self.list.currentItem()
        if item:
            self.save([w for w in self.watched() if w['id'] != item.data(0, Qt.UserRole)])

    def _changed(self, item, column):
        watched = self.watched()
        for w in watched:
            if w['id'] == item.data(0, Qt.UserRole):
                w['enabled'] = item.checkState(0) == Qt.Checked
                w['ask'] = item.checkState(2) == Qt.Checked
        self.save(watched)


class InboxCard(QWidget):
    """'N new frames in <folder>' above the archive list, for watched folders that ask first."""
    def __init__(self, app, open_review, parent=None):
        super().__init__(parent)
        self.app, self.open_review, self.waiting = app, open_review, None
        self.setObjectName('inbox')
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet('QWidget#inbox{background:#1d2b22;border:1px solid #2f5d3e;border-radius:6px}')
        self.text = QLabel()
        self.text.setWordWrap(True)
        review, take = QPushButton('Прегледай'), QPushButton('Внеси всички')
        self.review, self.take = review, take
        take.setObjectName('accent')
        review.clicked.connect(self._review)
        take.clicked.connect(self._take)
        self.detected = None  # a telescope found on a drive or a network path: "Открит е …"
        self.panel = parent
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 6, 8, 6)
        row.addWidget(self.text, 1)
        row.addWidget(review)
        row.addWidget(take)
        self.hide()
        self.timer = QTimer(self, interval=4000, timeout=self.check)
        self.timer.start()

    def check(self):
        try:
            state = self.app.source_watcher.list()
        except Exception:
            state = {}
        waiting = state.get('waiting') or []
        self.waiting = waiting[0] if waiting else None
        found = [d for d in state.get('detected') or [] if not d.get('dismissed')]
        self.detected = found[0] if found and not self.waiting else None
        if self.waiting:
            self.text.setText(f"<b>{self.waiting['count']} нови файла</b> в {Path(self.waiting['path']).name}")
            self.text.setToolTip(self.waiting['path'])
            self.review.setText('Прегледай')
            self.take.setText('Внеси всички')
        elif self.detected:
            self.text.setText(f"<b>Открит е {self.detected.get('label') or 'телескоп'}</b> · {self.detected['path']}")
            self.text.setToolTip(self.detected['path'])
            self.review.setText('По-късно')
            self.take.setText('Внеси')
        self.setVisible(bool(self.waiting or self.detected))

    def _review(self):
        if self.waiting:
            self.open_review(self.waiting)
        elif self.detected:  # later: the notice goes until the telescope comes again
            self.app.source_watcher.dismiss(self.detected['path'])
            self.check()

    def _take(self):
        if self.waiting:
            self.app.source_watcher.answer(self.waiting['id'], True)
        elif self.detected and self.panel is not None:
            from Interface import source_import
            item = self.detected
            self.app.source_watcher.dismiss(item['path'])
            source_import.start(self.panel, item.get('kind') or 'auto', item['path'])
        self.check()
