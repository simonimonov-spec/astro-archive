"""The "Пусни програма" tool (chosen variant 1): one narrow column with the user's programs.

It keeps every function of the Beta 1.4 tool:
- the programs the user added (.exe); a click starts one with the files chosen in the archive,
  where they are (nothing is copied);
- the + beside the title of the list picks an .exe;
- a right click: rename (up to 80 characters), "Само стакове" (only the stacks of the choice
  are passed), remove;
- too many files for one command line, a missing .exe or no stack are told in a small window.
The same list is used by the "Пусни програма" block of the automations.
"""
from __future__ import annotations
from PySide6.QtCore import QFileInfo, QSize, Qt, Signal
from PySide6.QtWidgets import (QFileDialog, QFileIconProvider, QInputDialog, QLabel, QListWidget, QListWidgetItem, QMenu,
                               QMessageBox, QVBoxLayout, QWidget)
from Interface.fields import Fields, headed
from Interface.frame import ToolHeader
from Interface.rail import button, plain


class ProgramTool(QWidget):
    status = Signal(str)

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.setObjectName('qualitytool')
        self.setAttribute(Qt.WA_StyledBackground)
        self.app, self.ids = app, []
        self.icons = QFileIconProvider()
        app.tool_programs.choose = self._choose  # the engine asks for the .exe through the program's own dialog
        self.setStyleSheet('QListWidget{background:transparent;border:none} QListWidget::item{padding:4px;border-radius:4px}'
                           'QListWidget::item:hover,QListWidget::item:selected{background:#2f2f2f}')
        self.header, page = ToolHeader('Пусни програма'), Fields()
        self.files, self.list = QLabel(), QListWidget()
        page.section('Файлове').note(self.files)
        self.list.setIconSize(QSize(24, 24))
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.setMinimumHeight(60)
        self.empty = QLabel('Още няма програми. Добави .exe, например Siril или PixInsight.')
        self.b_add = button(plain, 'plus', tip='Добави програма: избери изпълним .exe файл', run=self.add, side=24)
        self.section = page.section('Програми').beside(self.b_add).note(self.empty).put(self.list, fills=True)
        self.section.note('Клик пуска програмата с избраните файлове · десен клик я настройва')
        self.section.rows.addStretch(0)  # takes the free room only while the list is hidden
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.addWidget(headed(self.header, page))
        self.setMinimumWidth(250)
        self.list.itemClicked.connect(self.run)
        self.list.customContextMenuRequested.connect(self._menu)
        self.draw()
        self.set_files([])

    def _choose(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Избери програма', '', 'Програми (*.exe)')
        return path

    def set_files(self, ids):
        self.ids = list(ids)
        self.files.setText(f'{len(self.ids)} файла от архива' if self.ids else 'Избери файлове в архива. Без избор програмата се пуска празна.')

    def draw(self, listing=None):
        listing = listing or self.app.tool_programs.list()
        executables = {p['id']: p.get('executable', '') for p in self.app.settings.value.get('programs', [])}
        self.list.clear()
        for p in listing['programs']:
            item = QListWidgetItem(f"{p['name']}\n{'само стакове' if p['stacksOnly'] else 'отваря файловете'}")
            item.setIcon(self.icons.icon(QFileInfo(executables.get(p['id'], ''))))
            item.setData(Qt.UserRole, p)
            item.setToolTip(executables.get(p['id'], ''))
            self.list.addItem(item)
        self.empty.setVisible(not listing['programs'])
        self.list.setVisible(bool(listing['programs']))  # empty: the note and the button stay at the top
        self.section.rows.setStretch(self.section.rows.count() - 1, 0 if listing['programs'] else 1)

    def _try(self, work):
        try:
            return work()
        except Exception as error:
            QMessageBox.warning(self, 'Пусни програма', str(error))
            return None

    def run(self, item):
        program = item.data(Qt.UserRole)
        result = self._try(lambda: self.app.tool_programs.run(program['id'], self.ids))
        if result:
            self.status.emit(f"{program['name']} е пусната с {result['files']} файла.")

    def add(self):
        result = self._try(self.app.tool_programs.add)
        if result and not result.get('cancelled'):
            self.draw(result)

    def _menu(self, pos):
        item = self.list.itemAt(pos)
        if item is None:
            return
        program = item.data(Qt.UserRole)
        menu = QMenu(self)
        rename = menu.addAction('Преименувай…')
        stacks = menu.addAction('Само стакове')
        stacks.setCheckable(True)
        stacks.setChecked(program['stacksOnly'])
        menu.addSeparator()
        remove = menu.addAction('Премахни')
        chosen = menu.exec(self.list.viewport().mapToGlobal(pos))
        programs = self.app.tool_programs
        if chosen is rename:
            name, ok = QInputDialog.getText(self, 'Преименувай', 'Име (до 80 знака):', text=program['name'])
            if ok:
                self.draw(self._try(lambda: programs.update(program['id'], name=name)))
        elif chosen is stacks:
            self.draw(self._try(lambda: programs.update(program['id'], stacks_only=stacks.isChecked())))
        elif chosen is remove:
            if QMessageBox.question(self, 'Премахни', f"Да се махне ли „{program['name']}“ от списъка?\nСамата програма остава на компютъра.") == QMessageBox.Yes:
                self.draw(self._try(lambda: programs.remove(program['id'])))
