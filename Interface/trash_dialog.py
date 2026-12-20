"""Кошче за локалните групи и архивни оригинали."""
from datetime import datetime
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog,QHBoxLayout,QLabel,QLineEdit,QMessageBox,
                               QPushButton,QTreeWidget,QTreeWidgetItem,QVBoxLayout)
from Interface.worker import background


def confirm(parent,title,message):
    return QMessageBox.question(parent,title,message,QMessageBox.Yes|QMessageBox.No,
                                QMessageBox.No)==QMessageBox.Yes


def file_actions(menu,panel,ids):
    if not ids:
        return
    catalog = panel.app.catalog
    locked = catalog.locked_files(ids)
    def change(value):
        if not value and not confirm(panel,'Защита',f'Да отключа ли {len(locked)} кадъра?'):
            return
        try:
            catalog.set_file_lock(ids if value else locked,value,confirmed=True)
        except Exception as error:
            QMessageBox.warning(panel,'Защита',str(error))
    if len(locked)<len(ids):
        menu.addAction('Заключи кадрите',lambda:change(True))
    if locked:
        menu.addAction(f'Отключи кадрите ({len(locked)})…',lambda:change(False))


class TrashDialog(QDialog):
    def __init__(self,parent):
        super().__init__(parent)
        self.app = parent.app
        self.setWindowTitle('Кошче на Astro Archive')
        self.resize(820,470)
        layout = QVBoxLayout(self)
        search = QLineEdit()
        search.setPlaceholderText('Търси име, група или път')
        search.setClearButtonEnabled(True)
        self.search = search
        layout.addWidget(search)
        self.table = QTreeWidget()
        self.table.setSelectionMode(QTreeWidget.SingleSelection)
        self.table.setRootIsDecorated(False)
        self.table.setHeaderLabels(['Име','Вид','Преместено на','Местоположение'])
        for i,width in enumerate((255,120,160)):
            self.table.setColumnWidth(i,width)
        layout.addWidget(self.table)
        line = QHBoxLayout()
        self.info = QLabel()
        self.restore = QPushButton('Възстанови')
        self.remove = QPushButton('Изтрий окончателно…')
        line.addWidget(self.info,1)
        line.addWidget(self.restore)
        line.addWidget(self.remove)
        layout.addLayout(line)
        self.restore.clicked.connect(lambda:self.apply(False))
        self.remove.clicked.connect(lambda:self.apply(True))
        self.table.itemSelectionChanged.connect(self.buttons)
        search.textChanged.connect(self.filter)
        self.busy = False
        self.load()

    def reject(self):
        if not self.busy:
            super().reject()

    def buttons(self):
        item = self.table.currentItem()
        enabled = bool(item and item.isSelected() and not item.isHidden() and not self.busy)
        self.restore.setEnabled(enabled)
        self.remove.setEnabled(enabled and item.data(0,Qt.UserRole)[2]=='trashed')

    def filter(self):
        text = self.search.text().casefold().strip()
        count = 0
        for i in range(self.table.topLevelItemCount()):
            item = self.table.topLevelItem(i)
            visible = any(text in item.text(k).casefold() for k in range(4))
            item.setHidden(not visible)
            count += visible
        self.info.setText(f'{count} записа')
        self.buttons()

    def load(self):
        self.table.clear()
        rows = [(r['created'],r['title'],'Подгрупа' if r['grp'] else 'Група','',
                 ('plan',r['entry'],'trashed')) for r in self.app.plans.trash_list()]
        for r in self.app.catalog.trash_summary():
            kind = 'Източник' if r.get('kind')=='source' else 'Кадър'
            if r['state']!='trashed':
                kind += ' · непълен'
            rows.append((r['created'],r['name'],kind,r['path'],('file',r['id'],r['state'])))
        for created,title,kind,path,data in sorted(rows,reverse=True):
            item = QTreeWidgetItem([title,kind,datetime.fromtimestamp(created).strftime('%d.%m.%Y %H:%M'),path])
            item.setData(0,Qt.UserRole,data)
            item.setToolTip(3,path)
            self.table.addTopLevelItem(item)
        self.filter()

    def apply(self,purge):
        item = self.table.currentItem()
        if self.busy or not item or not item.isSelected() or item.isHidden():
            return
        kind,entry,state = item.data(0,Qt.UserRole)
        if purge and (state!='trashed' or not confirm(self,'Окончателно изтриване',
                    f'Да премахна ли „{item.text(0)}“ от кошчето завинаги? Това действие е необратимо.')):
            return
        self.busy = True
        self.buttons()
        self.info.setText('Изтриване…' if purge else 'Възстановяване…')
        def work():
            if kind=='plan':
                return self.app.plans.purge(entry,True) if purge else self.app.plans.restore(entry)
            return self.app.catalog.empty_trash(True,entry) if purge else self.app.catalog.restore(entry)
        def finish(error=None):
            self.busy = False
            self.load()
            if error:
                QMessageBox.warning(self,'Кошче',error)
        background(work,lambda _:finish(),finish)


def show_trash(panel):
    dialog = TrashDialog(panel)
    dialog.exec()
    dialog.deleteLater()
    panel.refresh()
