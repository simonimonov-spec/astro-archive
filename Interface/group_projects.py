"""Преносими проекти в панела на групите."""
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox,QDialog,QDialogButtonBox,QFileDialog,
    QInputDialog,QLabel,QMessageBox,QTreeWidget,QTreeWidgetItem,QVBoxLayout)
from Interface.worker import background


def _run(owner,title,work,done):
    app = owner.app
    background(lambda:app.wait_task(app.task('archive',title,work,'important')),done,
               lambda error:QMessageBox.warning(owner,title,error))


def export_project(page,refs,group):
    path,_ = QFileDialog.getSaveFileName(page,'Преносим проект','project.aaproj','Astro Archive (*.aaproj)')
    if not path:
        return
    if not Path(path).suffix:
        path += '.aaproj'
    ident,include = page.ident,page.include_originals.isChecked()
    def work(cancel,progress):
        count = page.app.plans.projects.export(ident,path,cancel,progress,include,refs,group)
        return dict(count=count)
    def done(report):
        if page.ident==ident:
            page.t_result.setText(f"Запазен проект · {report['count']} файла · {path}")
    _run(page,'Запис на преносим проект',work,done)


def open_project(panel):
    path,_ = QFileDialog.getOpenFileName(panel,'Внеси проект','','Astro Archive (*.aaproj)')
    if not path:
        return
    projects = panel.app.plans.projects
    def preview(info):
        d = QDialog(panel)
        d.setWindowTitle('Внасяне на преносим проект')
        layout = QVBoxLayout(d)
        title = QLabel()
        title.setTextFormat(Qt.PlainText)
        title.setText(f"{info['name']} · {info['count']} файла")
        layout.addWidget(title)
        layout.addWidget(QLabel('Ще се създаде отделна ръчна група без автоматизация и напомняния.'))
        archive = QComboBox(d)
        archive.addItem('Само връзки към налични оригинали',None)
        if info['embedded']:
            layout.addWidget(QLabel(f"Включени копия · {info['size']/1048576:.1f} MiB. Внасяй само от доверени проекти."))
            for a in panel.app.settings.value['archives']:
                if not a.get('sharedSource') and not a.get('ownerPlugin') and a.get('storage')!='reference' and (a.get('path') or a.get('storage')=='program'):
                    archive.addItem('Копирай липсващите в '+(a.get('name') or a['id']),a['id'])
        layout.addWidget(archive)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText('Внеси')
        buttons.button(QDialogButtonBox.Cancel).setText('Отказ')
        buttons.accepted.connect(d.accept)
        buttons.rejected.connect(d.reject)
        layout.addWidget(buttons)
        accepted = d.exec()==QDialog.Accepted
        target = archive.currentData()
        d.deleteLater()
        if not accepted:
            return
        def done(report):
            panel.refresh()
            panel._open_plan(report['id'])
            message = f"Свързани оригинали · {report['linked']} от {report['total']}"
            if report['linked']<report['total']:
                panel.page.tabs.setCurrentWidget(panel.page.transfer)
                message += ' · Избери „Потърси оригинали“ след внасяне на файловете в архива.'
            panel.page.t_result.setText(message)
            panel.page._note(message)
        _run(panel,'Внасяне на проект',lambda c,r:projects.load(path,c,r,target),done)
    background(lambda:projects.inspect(path),preview,lambda error:QMessageBox.warning(panel,'Преносим проект',error))


def resume_project(panel,discard=False):
    projects = panel.app.plans.projects
    pending = projects.pending()
    if not pending:
        QMessageBox.information(panel,'Преносими проекти','Няма прекъснати операции.')
        return
    labels = [f"{'Внос' if row['direction']=='import' else 'Износ'} · {row['path']}" for row in pending]
    prompt = 'Коя операция да бъде отказана?' if discard else 'Коя операция да продължи?'
    choice,ok = QInputDialog.getItem(panel,'Прекъснати проекти',prompt,labels,0,False)
    if not ok:
        return
    row = pending[labels.index(choice)]
    if discard:
        from Interface.trash_dialog import confirm
        if confirm(panel,'Отказ на пренос','Да изтрия ли временните копия и записа за възобновяване? Готовите файлове се запазват.'):
            background(lambda:projects.discard(row['id']),failed=lambda e:QMessageBox.warning(panel,'Преносими проекти',e))
        return
    def done(report):
        if row['direction']=='import':
            panel.refresh()
            panel._open_plan(report['id'])
            panel.page._note(f"Свързани оригинали · {report['linked']} от {report['total']}")
        else:
            QMessageBox.information(panel,'Преносими проекти',f"Запазен проект · {report['path']}")
    _run(panel,'Възобновяване на преносим проект',lambda c,r:projects.resume(row['id'],c,r),done)


def reconnect(page):
    ident = page.ident
    projects = page.app.plans.projects
    def preview(report):
        if page.ident!=ident:
            return
        rows = report['rows']
        if not rows:
            QMessageBox.information(page,'Оригинали','Няма връзки от преносим проект в тази група.')
            return
        d = QDialog(page)
        d.setWindowTitle('Свързване с архивните оригинали')
        d.resize(790,480)
        layout = QVBoxLayout(d)
        table = QTreeWidget()
        table.setRootIsDecorated(False)
        table.setHeaderLabels(['Файл','Състояние','Оригинал в архива'])
        table.setColumnWidth(0,230)
        table.setColumnWidth(1,140)
        choices = {}
        selectors = []
        counts = dict(current=0,missing=0,ambiguous=0,linked=0)
        for row in rows:
            old = row['source'],row['ref']
            key = 'current' if row['ref']==row['link'] else row['status']
            counts[key] += 1
            if key=='current':
                continue
            label = {'linked':'Намерен','missing':'Липсва','ambiguous':'Избери'}[key]
            item = QTreeWidgetItem([row['name'],label,''])
            item.setToolTip(0,row['sha256'])
            table.addTopLevelItem(item)
            if key=='linked':
                item.setText(2,row['choices'][row['link']])
                choices[old] = row['link']
            elif key=='ambiguous':
                box = QComboBox()
                box.addItem('Без промяна',None)
                for k,v in row['choices'].items():
                    box.addItem(v,k)
                table.setItemWidget(item,2,box)
                selectors.append((old,box))
        layout.addWidget(QLabel('Свързани · {current}    Нови · {linked}    За избор · {ambiguous}    Липсват · {missing}'.format(**counts)))
        layout.addWidget(table)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText('Свържи')
        buttons.button(QDialogButtonBox.Ok).setEnabled(bool(choices or selectors))
        buttons.button(QDialogButtonBox.Cancel).setText('Затвори')
        buttons.accepted.connect(d.accept)
        buttons.rejected.connect(d.reject)
        layout.addWidget(buttons)
        accepted = d.exec()==QDialog.Accepted
        choices.update((old,b.currentData()) for old,b in selectors if b.currentData())
        d.deleteLater()
        if not accepted or not choices:
            return
        def done(result):
            if page.ident==ident:
                page.reload()
                page.changed.emit()
                page.t_result.setText(f"Възстановени връзки · {result['count']}")
        _run(page,'Свързване с архивните оригинали',
             lambda c,r:dict(count=projects.reconnect(ident,choices,c,r)),done)
    _run(page,'Търсене на оригиналите',lambda c,r:dict(rows=projects.scan(ident,c,r)),preview)
