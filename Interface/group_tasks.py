"""Работни задачи и подзадачи в наблюдателния план."""
from html import escape
from PySide6.QtCore import Qt, QDateTime
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDateTimeEdit, QDialog, QDialogButtonBox,
    QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMessageBox, QPushButton, QSpinBox)

PRIORITIES = {'urgent':'Спешна','high':'Висока','normal':'Нормална','low':'Ниска'}
STAMP = "yyyy-MM-dd'T'HH:mm"


def edit_task(page, task=None, parent_id=''):
    task = task or {}
    tasks = page.plan.get('tasks',[])
    dialog = QDialog(page)
    dialog.setWindowTitle('Редактиране на задача' if task else 'Нова задача')
    dialog.setMinimumWidth(440)
    form = QFormLayout(dialog)
    title = QLineEdit(task.get('text',''))
    title.setMaxLength(200)
    form.addRow('Задача',title)
    priority = QComboBox()
    for key,label in PRIORITIES.items():
        priority.addItem(label,key)
    priority.setCurrentIndex(priority.findData(task.get('priority','normal')))
    form.addRow('Приоритет',priority)
    parent = QComboBox()
    parent.addItem('Самостоятелна','')
    deps = QListWidget()
    deps.setMaximumHeight(110)
    for other in tasks:
        if other['id']==task.get('id'):
            continue
        parent.addItem(other['text'],other['id'])
        item = QListWidgetItem(other['text'],deps)
        item.setData(Qt.UserRole,other['id'])
        item.setCheckState(Qt.Checked if other['id'] in task.get('depends',[]) else Qt.Unchecked)
    parent.setCurrentIndex(parent.findData(task.get('parent',parent_id)))
    form.addRow('Подзадача на',parent)
    if deps.count():
        form.addRow('Изчаква',deps)

    def moment(label,key):
        check = QCheckBox(label)
        value = task.get(key)
        dt = QDateTimeEdit(QDateTime.fromString(value,STAMP) if value else QDateTime.currentDateTime().addSecs(3600))
        dt.setDisplayFormat('dd.MM.yyyy HH:mm')
        dt.setCalendarPopup(True)
        check.toggled.connect(dt.setEnabled)
        check.setChecked(bool(value))
        dt.setEnabled(bool(value))
        form.addRow(check,dt)
        return lambda:dt.dateTime().toString(STAMP) if check.isChecked() else ''
    due = moment('Срок','due')
    remind = moment('Напомни','remind')
    mode = QComboBox()
    for label,key in [('Ръчно','manual'),('Всички цели на групата','goals'),
                      ('Брой зачетени кадри','frames'),('Часове експозиция','hours')]:
        mode.addItem(label,key)
    rule = task.get('rule') or {}
    mode.setCurrentIndex(mode.findData(next((k for k in ('frames','hours','goals') if k in rule),'manual')))
    form.addRow('Изпълнение',mode)
    if task and any(t.get('parent')==task['id'] for t in tasks):
        mode.setItemText(0,'Всички подзадачи')
        mode.setEnabled(False)
    frames = QSpinBox()
    frames.setRange(1,10000000)
    frames.setValue(rule.get('frames',1))
    hours = QDoubleSpinBox()
    hours.setDecimals(6)
    hours.setRange(.000001,10000)
    hours.setValue(rule.get('hours',1))
    band = QLineEdit(rule.get('filter',''))
    band.setMaxLength(24)
    band.setPlaceholderText('Всички филтри')
    form.addRow('Кадри',frames)
    form.addRow('Часове',hours)
    form.addRow('Филтър',band)
    def refresh():
        key = mode.currentData()
        form.setRowVisible(frames,key=='frames')
        form.setRowVisible(hours,key=='hours')
        form.setRowVisible(band,key in ('hours','frames'))
    mode.currentIndexChanged.connect(refresh)
    refresh()
    buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
    buttons.button(QDialogButtonBox.Save).setText('Запази')
    buttons.button(QDialogButtonBox.Cancel).setText('Отказ')
    def save():
        key = mode.currentData()
        rule = None
        if key=='goals':
            if not page.plan.get('goals'):
                QMessageBox.warning(dialog,'Задачи','Първо задай цел на групата.')
                return
            rule = dict(goals=True)
        elif key in ('frames','hours'):
            rule = {'filter':band.text().strip(),key:frames.value() if key=='frames' else hours.value()}
        selected = [deps.item(i).data(Qt.UserRole) for i in range(deps.count())
                    if deps.item(i).checkState()==Qt.Checked]
        updated = dict(task,text=title.text(),priority=priority.currentData(),parent=parent.currentData(),
                       due=due(),remind=remind(),depends=selected,rule=rule)
        result = [updated if t['id']==task['id'] else t for t in tasks] if task else tasks+[updated]
        if page._save(tasks=result,expectedTasks=tasks):
            dialog.accept()
    buttons.accepted.connect(save)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    dialog.exec()
    dialog.deleteLater()


def task_rows(page,layout,states):
    tasks = page.plan.get('tasks',[])
    groups = {}
    for task in tasks:
        groups.setdefault(task.get('parent',''),[]).append(task)
    order = list(PRIORITIES)
    now = QDateTime.currentDateTime().toString(STAMP)
    def remove(task):
        if any(t.get('parent')==task['id'] or task['id'] in t.get('depends',[]) for t in tasks):
            QMessageBox.information(page,'Задачи','Първо премести подзадачите и премахни зависимостите към тази задача.')
        elif QMessageBox.question(page,'Задачи','Да премахна ли задачата?')==QMessageBox.Yes:
            page._save(tasks=[t for t in tasks if t['id']!=task['id']])
    def toggle(task,on):
        if not page._save(tasks=[dict(t,done=on) if t['id']==task['id'] else t for t in tasks]):
            page.reload()
    def add_rows(parent):
        siblings = groups.get(parent,[])
        siblings.sort(key=lambda t:(order.index(t.get('priority','normal')),t.get('due') or 'z'))
        for t in siblings:
            state = states[t['id']]
            row = QHBoxLayout()
            row.setContentsMargins(14*state['depth'],0,0,0)
            box = QCheckBox(t['text'].replace('&','&&'))
            box.setChecked(state['done'])
            box.setEnabled(not state['automatic'] and not state['blocked'])
            box.toggled.connect(lambda on,x=t:toggle(x,on))
            row.addWidget(box,1)
            labels = []
            if state['blocked']:
                labels.append('Изчаква')
            if state['automatic']:
                labels.append('Подзадачи' if state['parent'] else 'Автоматично')
            if t.get('priority','normal')!='normal':
                labels.append(PRIORITIES[t['priority']])
            if t.get('due'):
                if not state['done'] and t['due']<now:
                    labels.append('Просрочена')
                labels.append(t['due'].replace('T',' '))
            if t.get('remind') and not state['done']:
                labels.append('⏰')
            info = QLabel(' · '.join(labels))
            details = [x['text'] for x in tasks if x['id'] in t.get('depends',[])]
            hint = [t['text']]
            if details:
                hint.append('Изчаква · '+', '.join(details))
            if t.get('remind'):
                hint.append('Напомняне · '+t['remind'].replace('T',' '))
            rule = t.get('rule')
            if rule:
                if rule.get('goals'):
                    hint.append('Всички цели на групата')
                else:
                    value = f"{rule['frames']} кадъра" if 'frames' in rule else f"{rule['hours']:g} ч"
                    hint.append(f"{rule.get('filter') or 'Всички филтри'} · {value}")
            info.setToolTip('<br>'.join(map(escape,hint)))
            box.setToolTip(info.toolTip())
            row.addWidget(info)
            for label,tip,action in [
                    ('+','Подзадача',lambda _,x=t:edit_task(page,parent_id=x['id'])),
                    ('⋯','Редактирай',lambda _,x=t:edit_task(page,x)),
                    ('×','Премахни',lambda _,x=t:remove(x))]:
                b = QPushButton(label)
                b.setFixedWidth(30)
                b.setToolTip(tip)
                b.clicked.connect(action)
                if label=='+':
                    b.setEnabled(not t.get('rule') and state['depth']<7)
                row.addWidget(b)
            layout.addLayout(row)
            add_rows(t['id'])
    add_rows('')
