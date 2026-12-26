"""Кошче за локалните групи и архивни оригинали."""
from datetime import datetime
from Backend.Foundation.protection_manager import MASS
from PySide6.QtCore import Qt
from PySide6.QtGui import QShortcut
from PySide6.QtWidgets import (QDialog,QHBoxLayout,QLabel,QLineEdit,QMessageBox,
                               QPushButton,QTreeWidget,QTreeWidgetItem,QVBoxLayout)
from Interface.archive_panel import size_text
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


class Row(QTreeWidgetItem):
    def __lt__(self,other):  # dates and sizes by their value, names without regard to case
        column = self.treeWidget().sortColumn()
        if column in (2,3):
            return (self.data(column,Qt.UserRole) or 0)<(other.data(column,Qt.UserRole) or 0)
        return self.text(column).casefold()<other.text(column).casefold()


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
        self.table.setSelectionMode(QTreeWidget.ExtendedSelection)
        self.table.setSortingEnabled(True)
        self.table.setRootIsDecorated(False)
        self.table.setHeaderLabels(['Име','Вид','Преместено на','Размер','Местоположение'])
        for i,width in enumerate((235,90,125,80)):
            self.table.setColumnWidth(i,width)
        layout.addWidget(self.table)
        line = QHBoxLayout()
        self.info = QLabel()
        self.restore = QPushButton('Възстанови')
        self.remove = QPushButton('Изтрий окончателно…')
        line.addWidget(self.info,1)
        self.empty = QPushButton('Изпразни кошчето…')
        for button in (self.restore,self.remove,self.empty):
            line.addWidget(button)
        layout.addLayout(line)
        self.restore.clicked.connect(lambda:self.apply(False))
        self.remove.clicked.connect(lambda:self.apply(True))
        self.empty.clicked.connect(lambda:self.apply(True,self.rows()))
        QShortcut('Del',self.table,activated=self.remove.click)
        self.table.itemSelectionChanged.connect(self.buttons)
        search.textChanged.connect(self.filter)
        self.busy = False
        self.table.sortByColumn(2,Qt.DescendingOrder)
        self.load()

    def reject(self):
        if not self.busy:
            super().reject()

    def rows(self,chosen=False):
        items = self.table.selectedItems() if chosen else [self.table.topLevelItem(i) for i in range(self.table.topLevelItemCount())]
        return [item for item in items if not item.isHidden()]

    def buttons(self):
        chosen = self.rows(True)
        self.restore.setEnabled(bool(chosen) and not self.busy)
        self.remove.setEnabled(any(self.purgeable(item) for item in chosen) and not self.busy)
        self.empty.setEnabled(any(self.purgeable(item) for item in self.rows()) and not self.busy)
        if not self.busy:
            shown = chosen or self.rows()
            size = size_text(sum(item.data(3,Qt.UserRole) or 0 for item in shown))
            self.info.setText(f'Избрани: {len(shown)} · {size}' if chosen else f'{len(shown)} записа · {size}')

    @staticmethod
    def purgeable(item):
        return item.data(0,Qt.UserRole)[2] in ('trashed','purging')

    def filter(self):
        text = self.search.text().casefold().strip()
        for i in range(self.table.topLevelItemCount()):
            item = self.table.topLevelItem(i)
            item.setHidden(not any(text in item.text(k).casefold() for k in range(5)))
        self.buttons()

    def load(self):
        self.table.clear()
        rows = [(r['created'],r['title'],'Подгрупа' if r['grp'] else 'Група',None,'',
                 ('plan',r['entry'],'trashed')) for r in self.app.plans.trash_list()]
        for r in self.app.catalog.trash_summary():
            kind = {'source':'Източник','material':'Файл'}.get(r.get('kind'),'Кадър')
            if r['state']=='purging':
                kind += ' · изтрива се'
            elif r['state']!='trashed':
                kind += ' · непълен'
            rows.append((r['created'],r['name'],kind,r['size'],r['path'],('file',r['id'],r['state'],r.get('itemCount',1))))
        for created,title,kind,size,path,data in rows:
            item = Row([title,kind,datetime.fromtimestamp(created).strftime('%d.%m.%Y %H:%M'),size_text(size),path])
            item.setData(0,Qt.UserRole,data)
            item.setData(2,Qt.UserRole,created)
            item.setData(3,Qt.UserRole,size)
            item.setToolTip(4,path)
            self.table.addTopLevelItem(item)
        self.filter()

    def apply(self,purge,items=None):
        """Restore or delete for good the chosen records (or `items`), one after another; one that fails stops none."""
        items = [item for item in items or self.rows(True) if not purge or self.purgeable(item)]
        if self.busy or not items:
            return
        what = f'„{items[0].text(0)}“' if len(items)==1 else f'{len(items)} записа ({size_text(sum(item.data(3,Qt.UserRole) or 0 for item in items))})'
        if purge and not confirm(self,'Окончателно изтриване',f'Да премахна ли {what} от кошчето завинаги? Това действие е необратимо.'):
            return
        total = sum(data[3] if len(data) > 3 else 1 for data in (i.data(0,Qt.UserRole) for i in items))
        if purge and total >= MASS:
            from PySide6.QtWidgets import QInputDialog
            count, accepted = QInputDialog.getText(self, 'Защита от масово изтриване',
                                                    f'За окончателно изтриване въведи общия брой елементи ({total}).')
            if not accepted or count.strip() != str(total):
                return
        chosen,(plans,catalog) = [item.data(0,Qt.UserRole)[:2] for item in items],(self.app.plans,self.app.catalog)
        self.busy = True
        self.buttons()
        self.info.setText('Изтриване…' if purge else 'Възстановяване…')
        def work():
            problems = []
            if purge:
                entries = [entry for kind,entry in chosen if kind == 'file']
                if entries:
                    catalog.empty_trash(True, entries)
            for kind,entry in chosen:
                try:
                    if kind=='plan':
                        plans.purge(entry,True) if purge else plans.restore(entry)
                    elif not purge:
                        catalog.restore(entry)
                except Exception as error:  # a damaged ZIP too
                    problems.append(str(error))
            if problems:
                raise ValueError('\n'.join(problems[:8]))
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
