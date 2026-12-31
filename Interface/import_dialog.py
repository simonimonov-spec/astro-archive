"""Import files into an archive (chosen variants 1 + 3).

1. A window with a preview: pick a folder or files, see every file and where it will go, choose
   copy or move (the engine remembers the choice per archive), then import. A file that lacks a
   value the archive's tree needs is marked "!" and you say where it goes.
3. Watched folders: the program notices new files itself (for example from the telescope) and
   offers them in a card above the archive list; this module also holds the window that manages them.
"""
from __future__ import annotations
from collections import deque
import math
import time
from pathlib import Path
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QDrag
from PySide6.QtWidgets import (QAbstractItemView, QDialogButtonBox, QFormLayout, QLineEdit, QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QMenu, QMessageBox,
                               QProgressBar, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)
from Backend.Archive import calibration, kinds
from Backend.Archive.foreign import is_foreign
from Backend.Archive.structure import FIELDS, MANUAL_LIMIT, destination, fields, missing, render, schema
from Backend.Fits.images import component
from Interface import archive_signs as signs, calibration_view, icons
from Interface.archive_create import segment
from Interface.archive_panel import line
from Interface.worker import background

OK, MISSING = '#5fd39a', '#f0b35a'


TAGS = [('Без етикет', None), ('Астрофотография', dict(kind='astro')),
        ('Фотометрия', dict(kind='photometry')), ('Променлива звезда', dict(kind='photometry', type='variable')),
        ('Екзопланета', dict(kind='photometry', type='exoplanet')), ('Друга фотометрия', dict(kind='photometry', type='other'))]


def archives_with_path(app):
    return [a for a in app.settings.value.get('archives', []) if (a.get('path') or a.get('storage') == 'reference') and not a.get('hidden')
            and (a.get('writable') or not is_foreign(a['id']))]


def accept_frame_drop(event):
    """Only request a copy from Explorer. Moving is handled after import verification."""
    paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
    if not paths or not event.possibleActions() & Qt.CopyAction:
        event.ignore()
        return []
    event.setDropAction(Qt.CopyAction)
    event.accept()
    return paths


class FrameTree(QTreeWidget):
    """Keep the original preview indices. Qt must never insert or delete rows on drop."""
    def __init__(self, dialog):
        super().__init__(dialog)
        self.dialog = dialog
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.DragDrop)
        self.setDragDropOverwriteMode(True)
        self.setAutoExpandDelay(550)
        self.setUniformRowHeights(True)
        self.setIndentation(22)
        self.setStyleSheet('QTreeView::item { min-height: 28px; }')
        self.setHeaderLabels(['Папки и кадри', 'Състояние', 'Етикет'])
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.setColumnWidth(1, 200)
        self.setColumnWidth(2, 185)

    def selected_frames(self):
        return [item for item in self.selectedItems() if item.data(0, Qt.UserRole) is not None]

    def _can_drop(self, event, target):
        if event.source() is not self or not target or not target.flags() & Qt.ItemIsDropEnabled:
            return False
        items = self.selectedItems()
        if not items:
            return False
        # Folders keep their level in the archive schema. Never nest a folder in itself.
        folders = [item for item in items if item.data(0, Qt.UserRole) is None]
        return not folders or (len(folders) == len(items) and self.dialog.can_move_folders(folders, target))

    def startDrag(self, actions):
        items = self.selectedItems()
        if not items or not self.dialog.levels:
            return
        drag = QDrag(self)
        drag.setMimeData(self.mimeData(items))
        drag.setPixmap(items[0].icon(0).pixmap(24, 24))
        drag.exec(Qt.MoveAction)
        self.setState(QAbstractItemView.NoState)
        self.viewport().update()
        drag.deleteLater()

    def dragEnterEvent(self, event):
        if event.source() is self:
            event.acceptProposedAction()
        else:
            event.ignore()  # External files are handled by ImportDialog.

    def dragMoveEvent(self, event):
        super().dragMoveEvent(event)  # scrolling, hover expansion and drop indicator
        target = self.itemAt(event.position().toPoint())
        if self._can_drop(event, target):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        target = self.itemAt(event.position().toPoint())
        if self._can_drop(event, target):
            items = self.selectedItems()
            move = self.dialog.move_folders if items[0].data(0, Qt.UserRole) is None else self.dialog.move_frames
            if move(items, target):
                event.acceptProposedAction()
                return
        event.ignore()


class TransferMeter:
    """Live throughput over recent completed files and an estimate for the entire import."""
    def __init__(self, sizes, moving):
        self.size = sum(sizes) if all(sizes) else 0
        self.moving = moving
        self.samples = deque()
        self.paused_at = None
        self.paused = 0
        self.verify_pause = None
        self.last_step = None
        self.finish = None

    def text(self, task, now):
        data = task.get('transfer')
        if not data:
            return 'Изчисляване…'
        if task.get('paused'):
            if self.paused_at is None:
                self.paused_at = now
            return 'На пауза'
        if self.paused_at is not None:
            self.paused += now - self.paused_at
            self.paused_at = None
        elapsed = max(0, now - data['started'] - self.paused)
        copied, done, total = data['copied'], data['done'], data['total']
        verifying = data.get('verifying')
        remaining = None
        if verifying is not None:
            if self.verify_pause is None:
                self.verify_pause = self.paused
            copy_time = max(0, verifying - data['started'] - self.verify_pause)
            duration = elapsed - copy_time
            speed = f'Средна скорост {copied / copy_time / 1e6:.2f} MB/s' if copy_time else 'Изчисляване…'
            if done and duration > 0:
                speed += f' · Проверка {done / duration:.1f} кадъра/с'
                remaining = duration * (total - done) / done
            elif copy_time:
                remaining = copy_time
        else:
            if not self.samples:
                self.samples.append((0, 0))
            self.samples.append((elapsed, copied))
            while len(self.samples) > 2 and self.samples[1][0] <= elapsed - 6:
                self.samples.popleft()
            start, previous = self.samples[0]
            speed = 'Изчисляване…'
            if done and elapsed > start:
                if copied:
                    speed = f'Скорост {(copied - previous) / (elapsed - start) / 1e6:.2f} MB/s'
                else:
                    speed = f'Обработка {done / elapsed:.1f} кадъра/с'
                processed = data['processed']
                fraction = processed / self.size if self.size and processed else done / total
                remaining = elapsed * max(0, 1 / fraction - 1)
                # Until the first verification sample, budget a second pass for copied bytes only.
                if self.moving and processed:
                    remaining += elapsed / fraction * copied / processed
        step = (verifying, done)
        if step != self.last_step:
            self.last_step = step
            self.finish = elapsed + remaining if remaining else None
        eta = 'Оставащо време — изчисляване…'
        if self.finish is not None and self.finish > elapsed:
            minutes, seconds = divmod(math.ceil(self.finish - elapsed), 60)
            hours, minutes = divmod(minutes, 60)
            eta = f'Оставащо време ≈ {hours:02d}:{minutes:02d}:{seconds:02d}'
        elif not verifying and done == total and not self.moving:
            eta = 'Завършване…'
        return speed + ' · ' + eta


def ask_alone(parent, title, text, safe, anyway):
    """The originals are about to go while the frames have no backup: True for the `safe` way (proposed),
    False for `anyway`, None to stop."""
    box = QMessageBox(QMessageBox.Warning, title, 'Няма резервно копие на кадрите', parent=parent)
    box.setInformativeText(text)
    keep = box.addButton(safe, QMessageBox.AcceptRole)
    go = box.addButton(anyway, QMessageBox.DestructiveRole)
    box.addButton('Отказ', QMessageBox.RejectRole)
    box.setDefaultButton(keep)
    box.exec()
    return {keep: True, go: False}.get(box.clickedButton())


class ImportDialog(QDialog):
    def __init__(self, app, archive_id=None, paths=None, parent=None):
        super().__init__(parent)
        self.app, self.token, self.task, self.result = app, None, None, ''
        self.setWindowTitle('Добави кадри')
        self.setAcceptDrops(True)
        self.resize(980, 620)
        head = QHBoxLayout()
        head.setContentsMargins(12, 8, 12, 8)
        title = QLabel('Добави кадри')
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
        self.summary = QLabel('Пусни кадри тук или избери файлове или папка.')
        self.summary.setObjectName('muted')
        self.summary.setContentsMargins(12, 6, 12, 6)
        self.table = FrameTree(self)
        self.table.itemDoubleClicked.connect(self._double_clicked)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._folder_menu)
        self.hint = QLabel('Плъзни кадър в папка или премести цяла папка върху друга от горното ниво. С десен бутон създай или преименувай папка.')
        self.hint.setContentsMargins(12, 6, 12, 6)
        self.hint.setObjectName('muted')
        self.expand_button = QPushButton('Разгъни всички')
        self.collapse_button = QPushButton('Свий всички')
        for button in (self.expand_button, self.collapse_button):
            button.setAutoDefault(False)
        self.expand_button.clicked.connect(self.table.expandAll)
        self.collapse_button.clicked.connect(self.table.collapseAll)
        self.history = deque(maxlen=20)
        self.redo_history = deque(maxlen=self.history.maxlen)
        self.undo_button = QPushButton('Отмени')
        self.undo_button.setShortcut('Ctrl+Z')
        self.undo_button.setToolTip('Върни последната промяна в прегледа (Ctrl+Z)')
        self.undo_button.setAutoDefault(False)
        self.undo_button.setEnabled(False)
        self.undo_button.clicked.connect(self._undo)
        self.redo_button = QPushButton('Повтори')
        self.redo_button.setShortcut('Ctrl+Y')
        self.redo_button.setToolTip('Повтори последната отменена промяна (Ctrl+Y)')
        self.redo_button.setAutoDefault(False)
        self.redo_button.setEnabled(False)
        self.redo_button.clicked.connect(self._redo)
        self.edit = QPushButton('Подреждане и етикети…')
        self.edit.clicked.connect(self._place)
        self.edit.setEnabled(False)
        self.table.itemSelectionChanged.connect(lambda: self.edit.setEnabled(bool(self.table.selected_frames() and self.layout_spec)))
        tools = QHBoxLayout()
        tools.setContentsMargins(12, 6, 12, 6)
        tools.setSpacing(6)
        tools.addWidget(self.summary, 1)
        tools.addWidget(self.expand_button)
        tools.addWidget(self.collapse_button)
        tools.addSpacing(6)
        tools.addWidget(self.undo_button)
        tools.addWidget(self.redo_button)
        tools.addWidget(self.edit)
        self.pickers = (folder, files, self.archive)
        mode_row, self.mode = segment(['Копирай', 'Премести'])
        self.mode.button(0).setToolTip('Оригиналите остават където са.')
        self.mode.button(1).setToolTip('Копира, проверява копието и праща оригинала в кошчето.')
        self.transfer_info = QLabel()
        self.transfer_info.setContentsMargins(12, 6, 12, 6)
        self.transfer_info.hide()
        self.progress = QProgressBar()
        self.progress.hide()
        self.ok = QPushButton('Внеси')
        self.ok.setObjectName('accent')
        self.ok.setEnabled(False)
        self.ok.clicked.connect(self._import)
        self.cancel = cancel = QPushButton('Отказ')
        cancel.clicked.connect(self.reject)
        foot = QHBoxLayout()
        foot.setContentsMargins(12, 8, 12, 10)
        foot.addLayout(mode_row)
        self.remembered = QLabel()
        self.remembered.setObjectName('muted')
        self.mode.idToggled.connect(self._mode_changed)
        self._mode_changed()
        foot.setSpacing(12)
        foot.addWidget(self.remembered)
        foot.addWidget(self.progress, 1)
        foot.addStretch(0)
        foot.addWidget(cancel)
        foot.addWidget(self.ok)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addLayout(head)
        lay.addWidget(line())
        lay.addLayout(tools)
        lay.addWidget(line())
        lay.addWidget(self.table, 1)
        lay.addWidget(self.hint)
        lay.addWidget(self.transfer_info)
        lay.addWidget(line())
        lay.addLayout(foot)
        self.source_params, self.library = {}, None  # the archive of the calibration frames, when it is another one
        self._archive_changed()
        self.archive.currentIndexChanged.connect(self._archive_changed)
        if paths:
            self.preview(paths)

    def dragEnterEvent(self, event):
        if self.task:
            event.ignore()
        else:
            accept_frame_drop(event)

    def dropEvent(self, event):
        if self.task:
            event.ignore()
        elif paths := accept_frame_drop(event):
            self.preview(paths)

    def archive_id(self):
        return self.archive.currentData()

    def _set_folder_buttons(self, enabled):
        self.expand_button.setEnabled(enabled)
        self.collapse_button.setEnabled(enabled)

    def _mode_changed(self, *_):
        """A move without a backup leaves each frame on one disk only: it is said beside the choice."""
        copied = self.app.protection.copied
        alone = self.mode.checkedId() == 1 and not copied
        self.remembered.setText('Няма резервно копие' if alone else 'Изборът се запомня' if copied else '')
        self.remembered.setStyleSheet(f'color:{MISSING}' if alone else '')

    def _ask_alone(self):
        """A move without a backup: 'copy', 'move', or None to stop."""
        return {True: 'copy', False: 'move'}.get(ask_alone(
            self, 'Премести', 'След преместването всеки кадър остава само в архива. Ако дискът се повреди, кадрите се губят.\n\n'
            'По-сигурно е сега да копираш, а източника да почистиш след резервно копие.', 'Копирай', 'Премести въпреки това'))

    def _archive_changed(self):
        self._set_folder_buttons(False)
        row = next((a for a in archives_with_path(self.app) if a['id'] == self.archive_id()), {})
        self.layout_spec = None if self.app.foreign_archive(self.archive_id()) else schema(self.app.settings, self.archive_id())
        layout = self.layout_spec or {}
        self.levels = layout.get('levels', []) if layout.get('style', 'tree') == 'tree' else []
        self.hint.setVisible(bool(self.levels))
        self.is_stack = row.get('type', self.archive_id()) == 'stacks'
        movable = bool(self.layout_spec and row.get('storage') != 'reference')
        self.mode.button(0).setText('Изпрати копие' if is_foreign(row.get('id', '')) else 'Само препратки' if row.get('storage') == 'reference' else 'Копирай')
        self.mode.button(1).setEnabled(movable)
        self.mode.button(1 if movable and row.get('importDefault') == 'move' and self.app.protection.copied else 0).setChecked(True)
        if self.token:
            # Rebuild the new layout from exactly the rows still in the preview.
            if not self.files:
                self._clear_undo()
                self.table.clear()
                self.folders.clear()
                self.source_params = {}
                self.token = None
                return
            self.source_params = dict(fromToken=self.token, indices=list(self.files))
        if self.source_params:
            self.preview()

    def _folder(self):
        folder = QFileDialog.getExistingDirectory(self, 'Папка с кадри (и подпапките ѝ)')
        if folder:
            self.preview([folder])

    def _files(self):
        files, _ = QFileDialog.getOpenFileNames(self, 'Кадри за внасяне')
        if files:
            self.preview(files)

    # Preview --------------------------------------------------------------------------------
    def preview(self, paths=None):
        self._set_folder_buttons(False)
        self._clear_undo()
        if paths is not None:
            self.source_params = dict(paths=list(paths))
        self.folders = {}
        self.placements, self.tags, self.files = {}, {}, {}
        self.token = None
        self.ok.setEnabled(False)
        self.table.clear()
        self.summary.setText('Преглед на файловете…')
        params = dict(self.source_params, archiveId=self.archive_id())
        self.ticket = ticket = object()

        def work():
            return self.app.wait_task(self.app.call('archive.import.preview', params))

        background(work, lambda r: self.ticket is ticket and self._show(r),
                   lambda error: self.ticket is ticket and self.summary.setText(error))

    def _show(self, result):
        self.token = result['token']
        self.files = {f['index']: dict(f) for group in result['groups'] for f in group['files']}
        library = calibration.home(self.app.settings.value['archives'])
        self.library = self.app.settings.archive(library) if library and library != self.archive_id() else None
        self._build_tree()
        if calibration_view.offer(self.app, self, self.archive_id(), sum(bool(f.get('calibration')) for f in self.files.values())):
            self.source_params = dict(fromToken=self.token, indices=list(self.files))
            self.preview()

    def _clear_undo(self):
        self.history.clear()
        self.redo_history.clear()
        self._update_history_buttons()

    def _update_history_buttons(self):
        self.undo_button.setEnabled(bool(self.history))
        self.redo_button.setEnabled(bool(self.redo_history))

    def _snapshot(self):
        # Keep only preview data, never Qt objects or copies of image/header data.
        folders = [(path, getattr(node, 'values', None), node.isExpanded())
                   for path, node in self.folders.items()]
        selected = {getattr(item, 'path_parts', item.data(0, Qt.UserRole))
                    for item in self.table.selectedItems()}
        return (self.files.copy(), self.placements.copy(), self.tags.copy(),
                folders, selected, self.table.verticalScrollBar().value())

    def _remember(self):
        self.history.append(self._snapshot())
        self.redo_history.clear()
        self._update_history_buttons()

    def _undo(self):
        self._restore_step(self.history, self.redo_history)

    def _redo(self):
        self._restore_step(self.redo_history, self.history)

    def _restore_step(self, source, destination):
        if self.task or not self.token or not source:
            return
        destination.append(self._snapshot())
        self.files, self.placements, self.tags, folders, selected, scroll = source.pop()
        self._build_tree(folders, selected)
        self.table.verticalScrollBar().setValue(scroll)
        self._update_history_buttons()
        self.table.setFocus()

    def _build_tree(self, folders=None, selected=frozenset()):
        self.table.setUpdatesEnabled(False)
        blocked = self.table.blockSignals(True)
        try:
            self.table.clear()
            self.folders = {}
            root = self.table.invisibleRootItem()
            if folders is not None:
                # Restore empty folders too, including those absorbed by a merge.
                for path, values, expanded in sorted(folders, key=lambda row: len(row[0])):
                    node = self._add_folder(self.folders.get(path[:-1], root), path, values)
                    node.setExpanded(expanded)
                    node.setSelected(path in selected)
            for index, f in self.files.items():
                item = QTreeWidgetItem([f['name']])
                item.setData(0, Qt.UserRole, index)
                item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled)
                kind = kinds.file_kind(f['name'], f['kind'] or '')  # known before the file is in the archive
                item.setIcon(0, signs.icon(kind, 16))
                item.setToolTip(0, signs.word(kind, f['name']))
                self._mark(item)
                if index in selected:
                    item.setSelected(True)
            self.table.sortItems(0, Qt.AscendingOrder)
            if folders is None:
                self.table.expandAll()
        finally:
            self.table.blockSignals(blocked)
            self.table.setUpdatesEnabled(True)
        self.edit.setEnabled(bool(self.table.selected_frames() and self.layout_spec))
        self._count()

    def _folder_menu(self, pos):
        if not self.token or self.task:
            return
        node = self.table.itemAt(pos)
        frame = node is not None and node.data(0, Qt.UserRole) is not None
        folder = node.parent() if frame else node
        if node is None and not self.levels:
            return
        menu = QMenu(self.table)
        if frame:
            items = self.table.selected_frames() if node.isSelected() else [node]
            remove = menu.addAction('Премахни от списъка')
            remove.triggered.connect(lambda: self._remove_frames(items))
            if self.levels:
                menu.addSeparator()
        elif folder is not None and self.layout_spec:
            expand = menu.addAction('Разгъни с подпапките', lambda: self._expand_branch(folder, True))
            collapse = menu.addAction('Свий с подпапките', lambda: self._expand_branch(folder, False))
            expand.setEnabled(folder.childCount() > 0)
            collapse.setEnabled(folder.childCount() > 0)
            menu.addSeparator()
            tag = menu.addAction('Етикет за всички кадри…')
            tag.setEnabled(folder.count > 0)
            tag.triggered.connect(lambda: self._tag_folder(folder))
            menu.addSeparator()
        if self.levels and (folder is None or hasattr(folder, 'values')):
            parent = folder
            if folder is not None and len(folder.path_parts) == len(self.levels):
                parent = folder.parent()
            menu.addAction('Нова папка', lambda: self._edit_folder(parent))
            if folder is not None:
                if parent is folder:
                    menu.addAction('Нова папка на същото ниво', lambda: self._edit_folder(folder.parent()))
                menu.addSeparator()
                menu.addAction('Преименувай…', lambda: self._edit_folder(folder.parent(), folder))
        if not frame and folder is not None:
            if self.levels:
                menu.addSeparator()
            action = menu.addAction('Премахни папката от списъка…' if folder.count else 'Изтрий празната папка')
            action.triggered.connect(lambda: self._remove_folder(folder))
        menu.exec(self.table.viewport().mapToGlobal(pos))
        menu.deleteLater()

    def _expand_branch(self, folder, expanded):
        # Match whole path components, including descendants hidden by collapsed parents.
        prefix = folder.path_parts
        self.table.setUpdatesEnabled(False)
        try:
            for path, node in self.folders.items():
                if path[:len(prefix)] == prefix:
                    node.setExpanded(expanded)
        finally:
            self.table.setUpdatesEnabled(True)

    def _folder_frames(self, folder):
        for i in range(folder.childCount()):
            child = folder.child(i)
            if child.data(0, Qt.UserRole) is None:
                yield from self._folder_frames(child)
            else:
                yield child

    def _remove_folder(self, folder):
        if self.task:
            return
        prefix = folder.path_parts
        if folder.count:
            prompt = (' › '.join(prefix) + '\n' +
                      f'Кадри в папката и подпапките: {folder.count}\n\n'
                      'Да премахна ли цялата папка от списъка за внасяне? Файловете ще останат на диска.')
            if QMessageBox.question(self, 'Премахни папката от списъка', prompt,
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
        self._remember()
        if folder.count:
            # Detach the branch once, including collapsed folders and empty descendants.
            for item in self._folder_frames(folder):
                self._forget_frame(item)
            self._adjust_counts(folder.parent(), -folder.count)
        self._detach_branch(folder)
        self._count()

    def _detach_branch(self, folder):
        prefix = folder.path_parts
        for path in list(self.folders):
            if path[:len(prefix)] == prefix:
                del self.folders[path]
        self._detach(folder)

    def _forget_frame(self, item):
        index = item.data(0, Qt.UserRole)
        del self.files[index]
        self.tags.pop(index, None)
        self.placements.pop(index, None)

    def _remove_frames(self, items):
        if self.task or not items:
            return
        self._remember()
        for item in items:
            index = item.data(0, Qt.UserRole)
            if index not in self.files:
                continue
            self._forget_frame(item)
            self._detach(item)
        self._count()

    def _detach(self, item):
        parent = item.parent()
        if parent is None:
            self.table.takeTopLevelItem(self.table.indexOfTopLevelItem(item))
        else:
            parent.removeChild(item)
            if item.data(0, Qt.UserRole) is not None:
                self._adjust_counts(parent, -1)

    @staticmethod
    def _adjust_counts(folder, delta, expand=False):
        while folder:
            folder.count += delta
            folder.setText(1, '1 кадър' if folder.count == 1 else f'{folder.count} кадъра')
            if expand:
                folder.setExpanded(True)
            folder = folder.parent()

    def _edit_folder(self, parent, folder=None):
        base = parent.path_parts if parent is not None else ()
        depth = len(base)
        level = self.levels[depth]
        key = level.get('field')
        title = 'Преименувай' if folder is not None else 'Нова папка'
        if key not in FIELDS or key == 'tag' or level['formula'].count('{') != 1 or '{' + key + '}' not in level['formula']:
            QMessageBox.information(self, title, 'Това ниво се определя от етикет или формула. Използвай „Подреждане и етикети“.')
            return
        current = folder.values[depth] if folder is not None else None
        prompt = ' › '.join((self.archive.currentText(), *base)) + '\n' + FIELDS[key]
        text, ok = QInputDialog.getText(self, title, prompt, text=str(current) if current is not None else '')
        if not ok:
            return
        value = text.strip()
        values = list(parent.values) if parent is not None else []
        values.append(value)
        name = render(level['formula'], dict(manual={key: value}), '', styled='style' in self.layout_spec)
        stem = name.split('.')[0]
        if not value or len(value) > MANUAL_LIMIT or component(name) != name or component(stem) != stem:
            QMessageBox.warning(self, title, 'Избери валидно име на папка до 110 знака.')
            return
        path = base + (name,)
        if folder is not None and path == folder.path_parts:
            return
        if any(other is not folder and parts[:-1] == base and parts[-1].casefold() == name.casefold()
               for parts, other in self.folders.items()):
            QMessageBox.warning(self, title, 'На това ниво вече има папка с това име.')
            return
        if folder is None:
            self._remember()
            container = parent if parent is not None else self.table.invisibleRootItem()
            folder = self._add_folder(container, path, values)
            self._set_folder_buttons(True)
        elif not self._rename_folder(folder, path, values, key):
            return
        if parent is not None:
            parent.setExpanded(True)
        self.table.sortItems(0, Qt.AscendingOrder)
        self.table.scrollToItem(folder)

    def _rename_folder(self, folder, path, values, key):
        old = folder.path_parts
        depth = len(old)
        branch = [(p, node) for p, node in self.folders.items() if p[:depth] == old]
        items, updates = [], {}
        # Check the whole subtree before changing any preview rows or import values.
        for parts, node in branch:
            for i in range(node.childCount()):
                item = node.child(i)
                index = item.data(0, Qt.UserRole)
                if index is None:
                    continue
                chosen = dict(self.placements.get(index, {}))
                chosen[key] = values[-1]
                f = self.files[index]
                meta = dict(f['metadata'], manual=chosen)
                if self.tags.get(index):
                    meta['tag'] = self.tags[index]
                if self._path(meta, f['name']).parts[:-1] != path + parts[depth:]:
                    QMessageBox.warning(self, 'Преименувай', 'Формулата на архива не позволява тази промяна.')
                    return False
                items.append(item)
                updates[index] = chosen
        self._remember()
        for parts, node in branch:
            del self.folders[parts]
            node.path_parts = path + parts[depth:]
            node.values = values + node.values[depth:]
            self.folders[node.path_parts] = node
        folder.setText(0, path[-1])
        self._sign(folder)
        self.placements.update(updates)
        self._refresh_items(items)
        return True

    def _add_folder(self, parent, prefix, values):
        folder = QTreeWidgetItem(parent, [prefix[-1]])
        folder.setFlags(Qt.ItemIsEnabled)
        folder.path_parts = prefix
        folder.count = 0
        folder.setText(1, '0 кадъра')
        if self.levels and values is not None:  # not in the branch of the calibration frames: it orders itself
            folder.values = values
            flags = Qt.ItemIsEnabled | Qt.ItemIsDropEnabled
            if len(prefix) > 1:
                flags |= Qt.ItemIsSelectable | Qt.ItemIsDragEnabled
            folder.setFlags(flags)
        self._sign(folder)
        self.folders[prefix] = folder
        return folder

    def _sign(self, folder):
        """A folder gets the sign of what it holds: a telescope, the kind of its object, the Moon of its night."""
        values = getattr(folder, 'values', None)
        if values is None and self.levels:
            depth = len(folder.path_parts) - 1
            e = dict(kind='folder' if depth else 'archive', name=folder.path_parts[-1], relativePath='/'.join(folder.path_parts[1:]))
            return folder.setIcon(0, signs.icon(signs.branch(self.library, e), 16, signs.night_of(e)))
        values = values or []
        field, value = (self.levels[len(values) - 1].get('field'), values[-1]) if 0 < len(values) <= len(self.levels) else ('', '')
        kind, night = 'folder', ''
        if field == 'object':
            kind = kinds.object_kind(value)
            folder.setToolTip(0, signs.word(kind))
        elif field in ('telescope', 'night'):
            kind, night = field, str(value or '') if field == 'night' else ''
        folder.setIcon(0, signs.icon(kind, 16, night))

    def _folder_for(self, parts, meta, name, gathered=False):
        parent = self.table.invisibleRootItem()
        values = None
        for depth in range(1, len(parts) + 1):
            prefix = parts[:depth]
            if prefix not in self.folders:
                # Use underlying values, not rendered labels such as "Наблюдателна нощ …".
                if self.levels and values is None and not gathered:
                    data = fields(meta, name, styled='style' in self.layout_spec,
                                  formula=''.join(level['formula'] for level in self.levels))
                    values = [data.get(level.get('field')) for level in self.levels]
                self._add_folder(parent, prefix, None if gathered else values[:depth] if values else [])
            parent = self.folders[prefix]
        return parent

    def _attach(self, item, parent):
        old = item.parent()
        if old is parent or (not old and item.treeWidget() and parent is self.table.invisibleRootItem()):
            return
        selected = item.isSelected()
        if item.treeWidget():
            self._detach(item)
        parent.addChild(item)
        self._adjust_counts(item.parent(), 1, selected)
        item.setSelected(selected)

    def _path(self, meta, name):
        return destination(self.app.settings, self.archive_id(), meta, name, self.layout_spec)

    def _mark(self, item):
        index = item.data(0, Qt.UserRole)
        f = self.files[index]
        meta = dict(f['metadata'], manual=self.placements.get(index, {}))
        tag = self.tags.get(index)
        if tag:
            meta['tag'] = tag
        label = next((name for name, value in TAGS if value == tag), 'Без етикет')
        if tag and tag.get('label'):
            label = tag['label']
        item.setText(2, label)
        item.setToolTip(2, label)
        # A dark, flat or bias goes to its own archive, until it is given another place here.
        layout, gathered = self.layout_spec, bool(self.library and f.get('archiveId') == self.library['id'] and not meta['manual'])
        if gathered:
            layout = self.library['structure']
            path = Path(self.library['name']) / destination(self.app.settings, self.library['id'], meta, f['name'], layout)
        else:
            path = self._path(meta, f['name']) if layout else Path(f['name'])
        self._attach(item, self._folder_for(path.parts[:-1], meta, f['name'], gathered))
        item.setToolTip(0, str(path))
        if layout:
            f['missing'] = missing(dict(layout, style=layout.get('style', 'tree')), meta, f['name'])
        pending = f['missing']
        status = 'Липсва: ' + ', '.join(FIELDS[k] for k in pending) if pending else (
            'Ръчно подреден' if meta['manual'] else 'Готов')
        item.setText(1, status)
        item.setToolTip(1, status)
        item.setForeground(1, QColor(MISSING if pending else OK))

    def _plan_move(self, items, target, *, preserve_branch=False):
        prefix = target.path_parts
        updates = {}
        for item in items:
            index = item.data(0, Qt.UserRole)
            f = self.files[index]
            chosen = dict(self.placements.get(index, {}))
            meta = dict(f['metadata'], manual=chosen)
            if self.tags.get(index):
                meta['tag'] = self.tags[index]
            original = self._path(meta, f['name']).parts
            for depth, value in enumerate(target.values):
                if original[depth] == prefix[depth]:
                    continue
                key = self.levels[depth].get('field')
                if key in FIELDS and key != 'tag' and value is not None:
                    text = str(value).strip()
                    if 0 < len(text) <= MANUAL_LIMIT:
                        chosen[key] = text
            # A custom formula or tag may prevent this move. Never partially apply a batch.
            expected = prefix + original[len(prefix):-1] if preserve_branch else prefix
            if self._path(meta, f['name']).parts[:len(expected)] != expected:
                self.summary.setText('Папката зависи от други данни. Използвай „Подреждане и етикети“.')
                return None
            if chosen:
                updates[index] = chosen
        return updates

    def move_frames(self, items, target):
        if not items or self.task or not self.levels:
            return False
        updates = self._plan_move(items, target)
        if updates is None:
            return False
        if not any(self.placements.get(i) != value for i, value in updates.items()):
            return False
        self._remember()
        self.placements.update(updates)
        self._refresh_items(items)
        return True

    def _copy_folders(self, source, parent):
        # Reuse matching destinations, including their existing frames and subfolders.
        path = parent.path_parts + (source.path_parts[-1],)
        node = self.folders.get(path)
        if node is None:
            node = self._add_folder(parent, path, parent.values + [source.values[-1]])
            node.setExpanded(source.isExpanded())
        for i in range(source.childCount()):
            child = source.child(i)
            if child.data(0, Qt.UserRole) is None:
                self._copy_folders(child, node)
        return node

    def can_move_folders(self, folders, target):
        return bool(folders and self.levels and not self.task and all(
            len(item.path_parts) == len(target.path_parts) + 1 and item.parent() is not target
            for item in folders))

    def move_folders(self, folders, target):
        if not self.can_move_folders(folders, target):
            return False
        items = [frame for folder in folders for frame in self._folder_frames(folder)]
        updates = self._plan_move(items, target, preserve_branch=True)
        if updates is None:
            return False
        self._remember()
        self.table.setUpdatesEnabled(False)
        try:
            # Include empty descendants. Re-route the original rows, then retire the empty sources.
            destinations = [self._copy_folders(folder, target) for folder in folders]
            self.placements.update(updates)
            self._refresh_items(items, reveal=False)
            for folder in folders:
                self._detach_branch(folder)
            target.setExpanded(True)
            for node in destinations:
                node.setSelected(True)
            self.table.scrollToItem(destinations[0])
        finally:
            self.table.setUpdatesEnabled(True)
        return True

    def _refresh_items(self, items, *, reveal=True):
        for item in items:
            self._mark(item)
        self.table.sortItems(0, Qt.AscendingOrder)
        if reveal and items:
            self.table.scrollToItem(items[0])
        self._count()

    def _count(self):
        self._set_folder_buttons(bool(self.folders))
        waiting = sum(bool(f['missing']) for f in self.files.values())
        count = len(self.files)
        self.summary.setText(f'{count} файла · {count - waiting} готови' +
                             (f' · {waiting} с липсващи данни' if waiting else ''))
        if not count:
            self.summary.setText('Списъкът е празен. Оригиналите остават на диска.')
        self.ok.setText(f'Внеси {count}')
        self.ok.setEnabled(bool(count))

    def _double_clicked(self, item, column):
        if item.data(0, Qt.UserRole) is not None:
            self._place()

    def _tag_folder(self, folder):
        if self.task or not folder.count:
            return

        # Snapshot the subtree first. Applying a tag can change the destination folders.
        self._edit_frames(list(self._folder_frames(folder)), folder)

    def _place(self):
        self._edit_frames(self.table.selected_frames())

    def _edit_frames(self, items, folder=None):
        if not items or not self.layout_spec:
            return
        indices = [item.data(0, Qt.UserRole) for item in items]
        dialog = QDialog(self)
        form = QFormLayout(dialog)
        if folder is not None:
            dialog.setWindowTitle('Етикет за всички кадри')
            dialog.setMinimumWidth(420)
            path = QLabel()
            path.setTextFormat(Qt.PlainText)
            path.setWordWrap(True)
            path.setText(' › '.join(folder.path_parts))
            form.addRow(path)
            form.addRow(QLabel(f'Кадри в папката и подпапките: {len(items)}'))
        else:
            dialog.setWindowTitle('Подреждане и етикети')
            dialog.resize(440, 240)
            form.addRow(QLabel(items[0].text(0) if len(items) == 1 else f'Избрани кадри: {len(items)}'))
        tag = QComboBox()
        tag.addItem('Без промяна')
        stack = self.is_stack or any(self.files[i]['kind'] == 'stack' for i in indices)
        for name, value in TAGS:
            if not (stack and value and value.get('type')):
                tag.addItem(name, value)
        form.addRow('Етикет', tag)
        label = QLineEdit()
        label.setMaxLength(40)
        label.setPlaceholderText('Име на етикета')
        form.addRow('Друг вид', label)
        label.setEnabled(False)
        tag.currentIndexChanged.connect(lambda: label.setEnabled((tag.currentData() or {}).get('type') == 'other'))
        if len(indices) == 1 and (previous := self.tags.get(indices[0])):
            selected = {k: v for k, v in previous.items() if k != 'label'}
            tag.setCurrentIndex(next((i for i in range(tag.count()) if tag.itemData(i) == selected), 0))
            label.setText(previous.get('label', ''))
        inputs = {}
        levels = self.levels if folder is None else []
        for level in levels:
            key = level.get('field')
            if key not in FIELDS or key in inputs or key == 'tag':
                continue
            field = inputs[key] = QLineEdit()
            field.setMaxLength(MANUAL_LIMIT)
            field.setPlaceholderText('Без промяна')
            if len(items) == 1:
                f = self.files[indices[0]]
                current = fields(dict(f['metadata'], manual=self.placements.get(indices[0], {})), f['name'], styled=True)
                field.setPlaceholderText('Липсва стойност' if key in f['missing'] else str(current.get(key) or ''))
            form.addRow(FIELDS[key], field)
        reset = QCheckBox('Върни автоматичната подредба')
        if inputs:
            form.addRow(reset)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText('Приложи')
        buttons.button(QDialogButtonBox.Cancel).setText('Отказ')
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        dialog.finished.connect(dialog.deleteLater)
        if not dialog.exec() or (folder is not None and not tag.currentIndex()):
            return
        changes = {k: w.text().strip() for k, w in inputs.items() if w.text().strip()}
        value = tag.currentData()
        if value and value.get('type') == 'other' and label.text().strip():
            value = dict(value, label=label.text().strip())
        # Replace edited values instead of mutating the dictionaries in previous steps.
        placements = {}
        for index in indices:
            previous = self.placements.get(index, {})
            updated = {} if reset.isChecked() else previous.copy()
            updated.update(changes)
            if updated != previous:
                placements[index] = updated
        change_tag = tag.currentIndex() > 0 and any(self.tags.get(i) != value for i in indices)
        if not placements and not change_tag:
            return
        self._remember()
        for index, updated in placements.items():
            if updated:
                self.placements[index] = updated
            else:
                self.placements.pop(index, None)
        if change_tag:
            self.tags.update(dict.fromkeys(indices, value))
        self._refresh_items(items, reveal=folder is None)

    def reject(self):
        if not self.task:
            self.ticket = None
            super().reject()

    def _import(self):
        if self.task or not self.token or not self.files:
            return
        skipped = [f for f in self.files.values() if f['missing']]
        if skipped and QMessageBox.question(self, 'Внеси файлове', f'{len(skipped)} файла нямат място и ще отидат в „Неизвестен…“. Да продължа ли?') != QMessageBox.Yes:
            return
        mode = 'move' if self.mode.checkedId() == 1 else 'copy'
        if mode == 'move' and not self.app.protection.copied:
            mode = self._ask_alone()
            if not mode:
                return
            self.mode.button(1 if mode == 'move' else 0).setChecked(True)
        elif mode == 'move' and QMessageBox.question(
                self, 'Премести', 'След проверка на копията оригиналите ще отидат в кошчето. Да продължа ли?',
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            started = self.app.call('archive.import', dict(
                token=self.token, mode=mode, indices=list(self.files), tags={str(i): t for i, t in self.tags.items()},
                placements={str(i): v for i, v in self.placements.items()}))
        except Exception as error:
            QMessageBox.warning(self, 'Внеси файлове', str(error))
            return
        self._clear_undo()
        self.task = started['taskId']
        self._set_folder_buttons(False)
        self.ok.setEnabled(False)
        for control in (*self.pickers, self.table, self.edit, *self.mode.buttons(), self.cancel):
            control.setEnabled(False)
        sizes = [f['metadata'].get('size', 0) for f in self.files.values()]
        self.meter = TransferMeter(sizes, mode == 'move')
        self.hint.hide()
        self.transfer_info.setText('Изчисляване…')
        self.transfer_info.show()
        self.progress.show()
        self.timer = QTimer(self, interval=200, timeout=self._poll)
        self.timer.start()

    def _poll(self):
        with self.app.jobs.lock:
            task = dict(self.app.jobs.tasks[self.task])
        self.progress.setValue(int(task.get('progress', 0) * 100))
        self.summary.setText(task.get('phase', ''))
        self.transfer_info.setText(self.meter.text(task, time.monotonic()))
        if task['state'] not in ('completed', 'blocked', 'cancelled', 'failed'):
            return
        self.timer.stop()
        self.task = None
        if task['state'] == 'completed':
            r = task['result']
            self.result = f"Внесени: {len(r['imported'])}"
            if r['duplicates']:
                self.result += f" · вече в архива: {len(r['duplicates'])}"
            if r['errors']:
                self.result += f" · с грешка: {len(r['errors'])}"
                QMessageBox.warning(self, self.result, '\n'.join(str(e.get('problem') or e) for e in r['errors'][:5]))
            self.accept()
        else:
            QMessageBox.warning(self, 'Внеси файлове', task.get('problem') or 'Внасянето спря.')
            self.reject()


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
