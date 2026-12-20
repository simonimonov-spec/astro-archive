"""Наблюдателен дневник и материали на групата."""
import base64
from PySide6.QtCore import QDate, QSize, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (QDateEdit, QDialog, QDialogButtonBox, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton,
    QVBoxLayout, QWidget)
from Interface.worker import background


def open_material(page, row):
    if row.get('missing'):
        QMessageBox.information(page, 'Материал', 'Файлът вече не е достъпен в тази група.')
    elif row['source'] == 'files':
        page.openFiles.emit([row['id']])
    else:
        # Документите и скриптовете не се изпълняват от програмата.
        def locate():
            path = page.app.catalog.resolve(row['archive'], row['relative'])
            if not path.is_file():
                raise FileNotFoundError(row['name'])
            return str(path.parent)
        background(locate, lambda folder: QDesktopServices.openUrl(QUrl.fromLocalFile(folder)),
                   lambda error: QMessageBox.warning(page, 'Материал', error))


def edit_entry(page, entry, selected):
    plans = page.app.plans
    ident = page.ident
    d = QDialog(page)
    d.setWindowTitle('Наблюдение')
    d.resize(580, 490)
    layout = QVBoxLayout(d)
    night = QDateEdit(QDate.fromString(entry['night'], Qt.ISODate) if entry else QDate.currentDate())
    night.setCalendarPopup(True)
    night.setDisplayFormat('dd.MM.yyyy')
    title = QLineEdit(entry.get('title',''))
    title.setMaxLength(120)
    title.setPlaceholderText('Заглавие на наблюдението')
    top = QHBoxLayout()
    top.addWidget(night)
    top.addWidget(title, 1)
    layout.addLayout(top)
    body = QPlainTextEdit()
    body.setPlainText(entry.get('body',''))
    body.setPlaceholderText('Обект, условия, техника, резултати…')
    layout.addWidget(body, 1)
    count = QLabel()
    def update_count():
        count.setText(f'{len(body.toPlainText())} / 16 000 знака')
    body.textChanged.connect(update_count)
    update_count()
    layout.addWidget(count)
    materials = QListWidget()
    materials.setMaximumHeight(120)
    layout.addWidget(materials)
    def append(rows):
        refs = [(r['source'], r['id']) for r in attached()]
        for row in rows:
            key = row['source'],row['id']
            if key not in refs:
                item = QListWidgetItem(row['name'], materials)
                item.setToolTip(row.get('relative',row['id']))
                item.setData(Qt.UserRole, row)
                refs.append(key)
    def attached():
        return [materials.item(i).data(Qt.UserRole) for i in range(materials.count())]
    append(plans.materials(page.plan,entry.get('attachments',[])))
    if not entry:
        append(selected)
    materials.itemDoubleClicked.connect(lambda item:open_material(page,item.data(Qt.UserRole)))
    actions = QHBoxLayout()
    add = QPushButton(f'Прикачи избраните от „Файлове“ ({len(selected)})')
    add.setEnabled(bool(selected))
    add.clicked.connect(lambda:append(selected))
    remove = QPushButton('Откачи')
    remove.clicked.connect(lambda:materials.takeItem(materials.currentRow()))
    actions.addWidget(add)
    actions.addWidget(remove)
    layout.addLayout(actions)
    buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
    buttons.button(QDialogButtonBox.Save).setText('Запази')
    buttons.button(QDialogButtonBox.Cancel).setText('Отказ')
    def save():
        try:
            plans.save_entry(ident,dict(entry,night=night.date().toString(Qt.ISODate),title=title.text(),
                                       body=body.toPlainText(),attachments=page._refs(attached())))
        except Exception as error:
            QMessageBox.warning(d,'Дневник',str(error))
            return
        d.accept()
    buttons.accepted.connect(save)
    buttons.rejected.connect(d.reject)
    layout.addWidget(buttons)
    accepted = d.exec() == QDialog.Accepted
    d.deleteLater()
    return accepted


def journal(page, selected=()):
    plans, ident = page.app.plans, page.ident
    d = QDialog(page)
    d.setWindowTitle('Наблюдателен дневник · '+page.plan['name'])
    d.resize(620, 480)
    layout = QVBoxLayout(d)
    search = QLineEdit()
    search.setPlaceholderText('Търси по дата, заглавие или текст с Enter')
    search.setClearButtonEnabled(True)
    layout.addWidget(search)
    entries = QListWidget()
    layout.addWidget(entries)
    controls = QHBoxLayout()
    prev, nxt, new, edit, delete = [QPushButton(s) for s in ('Назад','Напред','+ Запис','Отвори','Изтрий')]
    for b in (prev,nxt,new,edit,delete):
        controls.addWidget(b)
    layout.addLayout(controls)
    if selected:
        layout.addWidget(QLabel(f'Избрани материали за прикачване · {len(selected)}'))
    offset = 0
    def load(start):
        nonlocal offset
        data = plans.journal(ident,search.text(),start)
        if not data['rows'] and start:
            return load(0)
        offset = start
        entries.clear()
        for r in data['rows']:
            item = QListWidgetItem(f"{r['night']}   {r['title']}   ·   {r['count']} материала",entries)
            item.setData(Qt.UserRole,r)
        entries.setCurrentRow(0)
        prev.setEnabled(start>0)
        nxt.setEnabled(data['more'])
        edit.setEnabled(bool(data['rows']))
        delete.setEnabled(bool(data['rows']))
    def change(action):
        try:
            row = entries.currentItem()
            if action != 'new' and not row:
                return
            ref = row.data(Qt.UserRole) if row else {}
            if action == 'delete':
                if QMessageBox.question(d,'Дневник','Да изтрия ли записа? Материалите остават в архива.') != QMessageBox.Yes:
                    return
                plans.delete_entry(ident,ref['id'],ref['revision'])
            else:
                entry = {} if action=='new' else plans.journal_entry(ident,ref['id'])
                if not edit_entry(page,entry,selected):
                    return
            load(0 if action=='new' else offset)
            page.changed.emit()
        except Exception as error:
            QMessageBox.warning(d,'Дневник',str(error))
    prev.clicked.connect(lambda:load(offset-50))
    nxt.clicked.connect(lambda:load(offset+50))
    new.clicked.connect(lambda:change('new'))
    edit.clicked.connect(lambda:change('edit'))
    delete.clicked.connect(lambda:change('delete'))
    entries.itemDoubleClicked.connect(lambda:change('edit'))
    search.returnPressed.connect(lambda:load(0))
    search.textChanged.connect(lambda text:None if text else load(0))
    for button in (prev,nxt,new,edit,delete):
        button.setAutoDefault(False)
    load(0)
    d.exec()
    d.deleteLater()


class Gallery(QWidget):
    def __init__(self,page,rows):
        super().__init__()
        self.page, self.rows = page,rows
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0,0,0,0)
        self.list = QListWidget()
        self.list.setViewMode(QListWidget.IconMode)
        self.list.setMovement(QListWidget.Static)
        self.list.setResizeMode(QListWidget.Adjust)
        self.list.setGridSize(QSize(150,120))
        self.list.setIconSize(QSize(132,86))
        self.list.setFixedHeight(150 if len(rows)<=3 else 265)
        self.list.itemDoubleClicked.connect(lambda item:open_material(page,item.data(Qt.UserRole)))
        layout.addWidget(self.list)
        controls = QHBoxLayout()
        self.prev, self.nxt = QPushButton('Назад'), QPushButton('Напред')
        self.info = QLabel()
        self.prev.clicked.connect(lambda:self.load(self.start-12))
        self.nxt.clicked.connect(lambda:self.load(self.start+12))
        controls.addWidget(self.prev)
        controls.addWidget(self.info,1)
        controls.addWidget(self.nxt)
        for label,action in [('На първо място','first'),('Скрий','hide')]:
            button = QPushButton(label)
            button.clicked.connect(lambda _,a=action:self.change(a))
            controls.addWidget(button)
        layout.addLayout(controls)
        self.load(0)

    def change(self,action):
        item = self.list.currentItem()
        if not item:
            return
        ref = self.page._refs([item.data(Qt.UserRole)])[0]
        rest = [r for r in self.page.plan['shown'] if r!=ref]
        self.page._save(shown=[ref]+rest if action=='first' else rest)

    def load(self,start):
        self.start = start
        self.list.clear()
        batch = self.rows[start:start+12]
        self.info.setText(f'{start+1}–{start+len(batch)} от {len(self.rows)}')
        self.prev.setEnabled(start>0)
        self.nxt.setEnabled(start+12<len(self.rows))
        pending = []
        for row in batch:
            item = QListWidgetItem(row['name'],self.list)
            item.setToolTip(row.get('relative',row['id']))
            item.setData(Qt.UserRole,row)
            if row.get('missing') or row['source']!='files':
                continue
            pending.append((item,row['id']))
        self.list.setCurrentRow(0)
        # Само един декодиран кадър наведнъж. Не продължавай след смяна на страницата.
        self.pending = pending
        def advance():
            from shiboken6 import isValid
            if not pending or pending is not self.pending or not isValid(self.list):
                return
            item,ident = pending.pop(0)
            def show(result):
                if pending is not self.pending or not isValid(item):
                    return
                try:
                    raw = base64.b64decode(result['image'].split(',',1)[1])
                    item.setIcon(QIcon(QPixmap.fromImage(QImage.fromData(raw))))
                except (ValueError,IndexError,KeyError):
                    pass
                advance()
            background(lambda:self.page.app.viewer.thumbnail(ident),show,lambda _:advance())
        advance()
