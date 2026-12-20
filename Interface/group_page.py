"""One group, opened inside the right-hand panel (chosen variant 2): "← Групи", its name and a "⋯"
menu, and the tabs of Beta 1.4's plans: Преглед, Файлове, Подгрупи, Пренасяне.

- Преглед: goals per filter with progress, tasks (add, tick, remove), totals, last nights, the
  materials marked as shown.
- Файлове: search and kind filter, the list (double click opens a frame), add files, put into a
  subgroup, remove from the group, show in the overview.
- Подгрупи: manual or "by filter" (kind, filter, nights from–to, text), open, delete.
- Пренасяне: the whole group, a subgroup or the chosen files, copied to a folder (with a CSV list,
  materials in "Материали") or into a program's working folder.
Groups never move or delete archive files.
"""
from __future__ import annotations
import uuid
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMenu, QMessageBox, QProgressBar, QPushButton,
                               QRadioButton, QScrollArea, QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)
from Interface.worker import background

KINDS = [('', 'Всички'), ('frame', 'Кадри'), ('stack', 'Стакове'), ('photo', 'Снимки'), ('calibration', 'Калибрации'),
         ('video', 'Видео'), ('raw', 'RAW'), ('xisf', 'XISF'), ('spectra', 'Спектри'), ('data', 'Данни'), ('chart', 'Графики')]


FRAME_POLICIES = [('usable','Одобрени и без оценка'),('approved','Само одобрени'),
                  ('review','Включи и чакащите преглед')]


def goal_text(goal):
    if 'frames' in goal:
        value = f"{goal['doneFrames']} / {goal['frames']} кадъра"
        left = f"{int(goal['remaining'])} кадъра"
    else:
        value = f"{goal['doneHours']:.2f} / {goal['hours']:g} ч".replace('.',',')
        left = f"{goal['remaining']/60:.1f} мин".replace('.',',')
    return value + (' · изпълнена' if goal['complete'] else f" · {goal['percent']}% · остават {left}")


def hours(seconds):
    return f'{(seconds or 0) / 3600:.1f} ч'.replace('.', ',')


def muted(text):
    label = QLabel(text)
    label.setObjectName('muted')
    label.setWordWrap(True)
    return label


def heading(text):
    label = QLabel(text)
    label.setStyleSheet('font-weight:600;color:#cccccc;margin-top:6px')
    return label


def scrolled(widget):
    widget.setObjectName('grouppage')
    widget.setAttribute(Qt.WA_StyledBackground)
    widget.setStyleSheet('QWidget#grouppage{background:#252525}')  # the panel's own dark ground (a bare rule would paint every child)
    scroll = QScrollArea()
    scroll.setWidget(widget)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    return scroll


class GroupPage(QWidget):
    back = Signal()
    openFiles = Signal(list)  # archive ids
    changed = Signal()

    def __init__(self, app, history, parent=None):
        super().__init__(parent)
        self.app, self.history, self.plan, self.ident = app, history, None, None
        top = QHBoxLayout()
        top.setContentsMargins(6, 6, 6, 2)
        b_back = QPushButton('← Групи')
        b_back.clicked.connect(self.back)
        self.title = QLabel()
        self.title.setStyleSheet('font-weight:600')
        self.title.setMinimumWidth(0)
        self.b_more = QPushButton('⋯')
        self.b_more.setToolTip('Още за групата')
        self.b_more.setFixedWidth(34)
        self.b_more.clicked.connect(self._more)
        top.addWidget(b_back)
        top.addWidget(self.title, 1)
        top.addWidget(self.b_more)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.overview, self.files, self.subgroups, self.transfer = QWidget(), QWidget(), QWidget(), QWidget()
        self._build_files()
        self._build_subgroups()
        self._build_transfer()
        for widget, label in ((self.overview, 'Преглед'), (self.files, 'Файлове'), (self.subgroups, 'Подгрупи'), (self.transfer, 'Пренасяне')):
            self.tabs.addTab(scrolled(widget) if widget is self.overview else widget, label)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(top)
        lay.addWidget(self.tabs, 1)
        self.over_lay = QVBoxLayout(self.overview)
        self.over_lay.setContentsMargins(10, 6, 10, 10)

    # Opening -----------------------------------------------------------------------------------
    def open(self, ident, subgroup=None):
        self.ident = ident
        self.reload()
        if subgroup:
            self.tabs.setCurrentWidget(self.files)
            self.scope.setCurrentIndex(max(0, self.scope.findData(subgroup)))

    def reload(self):
        try:
            self.plan = self.app.plans.get(self.ident)
        except Exception as error:
            QMessageBox.warning(self, 'Група', str(error))
            self.back.emit()
            return
        self.title.setText(self.title.fontMetrics().elidedText(self.plan['name'], Qt.ElideRight, 260))
        self.title.setToolTip(self.plan['name'])
        self._fill_overview()
        self._fill_scopes()
        self._fill_files()
        self._fill_subgroups()

    def _save(self, **changes):
        if 'tasks' in changes:
            changes.setdefault('expectedTasks',self.plan.get('tasks',[]))
        try:
            self.app.plans.save(dict(changes,id=self.ident))
        except Exception as error:
            QMessageBox.warning(self, 'Група', str(error))
            return False
        self.reload()
        self.changed.emit()
        return True

    # ⋯ -------------------------------------------------------------------------------------------
    def _more(self):
        m = QMenu(self)
        m.addAction('Отключи групата…' if self.plan.get('locked') else 'Заключи групата…',self._toggle_lock)
        if self.plan.get('locked'):
            m.addAction('Наблюдателен дневник…',lambda:self._journal())
            m.exec(self.b_more.mapToGlobal(self.b_more.rect().bottomLeft()))
            return
        m.addSeparator()
        m.addAction('Редактирай…', self._edit)
        m.addAction('Преименувай…', self._rename)
        m.addAction('Обекти…', self._targets)
        m.addAction('Постоянни изключения за групата…',lambda: self._exceptions(''))
        if self._subgroup():
            m.addAction('Изключения за избраната подгрупа…',lambda: self._exceptions(self._subgroup()))
        status = m.addMenu('Състояние')
        current = self.plan['status']
        if current=='done':
            status.addAction('Отвори отново…',lambda: self._lifecycle(status='active'))
        else:
            if current=='paused':
                status.addAction('Продължи',lambda: self._lifecycle(status='active'))
            else:
                status.addAction('Пауза',lambda: self._lifecycle(status='paused'))
            status.addAction('Приключи групата…',lambda: self._lifecycle(status='done'))
        fixed = self.plan.get('fixed',False)
        status.addAction('Освободи съдържанието' if fixed else 'Фиксирай съдържанието',
                         lambda: self._lifecycle(fixed=not fixed)).setEnabled(current=='active')
        m.addAction('Бележки…', self._notes)
        m.addAction('Наблюдателен дневник…', lambda:self._journal())
        m.addSeparator()
        m.addAction('Постави файловете от архива', self._paste).setEnabled(bool(self._clip()))
        m.addSeparator()
        m.addAction('В кошчето…', self._delete).setEnabled(not self.plan.get('locked'))
        m.exec(self.b_more.mapToGlobal(self.b_more.rect().bottomLeft()))

    def _edit(self):
        d = GroupDialog(self.app, self.plan, self)
        if d.exec() == QDialog.Accepted:
            self.reload()
            self.changed.emit()

    def _lifecycle(self,**change):
        if change.get('status')=='done':
            message = 'Да приключа ли групата и да запазя текущия състав на всички подгрупи?'
        elif self.plan['status']=='done':
            message = 'Да отворя ли групата отново? Старото условие за автоматичен край ще бъде изключено.'
        else:
            message = ''
        if message and QMessageBox.question(self,'Състояние',message,QMessageBox.Yes|QMessageBox.No,
                                           QMessageBox.No)!=QMessageBox.Yes:
            return
        ident = self.ident
        self.b_more.setEnabled(False)
        def finish(error=None):
            self.b_more.setEnabled(True)
            if error:
                QMessageBox.warning(self,'Състояние',str(error))
            if self.ident==ident:
                self.reload()
            self.changed.emit()
        background(lambda:self.app.plans.save(dict(change,id=ident)),lambda _:finish(),finish)

    def _rename(self):
        name, ok = QInputDialog.getText(self, 'Преименувай', 'Име на групата', text=self.plan['name'])
        if ok and name.strip():
            self._save(name=name.strip())

    def _targets(self):
        text, ok = QInputDialog.getText(self, 'Обекти', 'Обекти, разделени със запетая (напр. M31, NGC 7000).\n'
                                        'Всичко в архива за тях влиза в групата само по себе си.', text=', '.join(self.plan.get('targets') or []))
        if ok:
            self._save(targets=[t.strip() for t in text.split(',') if t.strip()])

    def _journal(self,rows=()):
        from Interface.group_journal import journal
        journal(self,rows)

    def _notes(self):
        from PySide6.QtWidgets import QPlainTextEdit
        dialog = QDialog(self)
        dialog.setWindowTitle('Бележки · '+self.plan['name'])
        dialog.resize(520,360)
        layout = QVBoxLayout(dialog)
        editor = QPlainTextEdit()
        editor.setPlainText(self.plan.get('notes',''))
        layout.addWidget(editor)
        counter = QLabel()
        layout.addWidget(counter)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        save = buttons.button(QDialogButtonBox.Save)
        save.setText('Запази')
        buttons.button(QDialogButtonBox.Cancel).setText('Отказ')
        def update():
            length = len(editor.toPlainText())
            counter.setText(f'{length} / 4 000 знака')
            save.setEnabled(length<=4000)
        editor.textChanged.connect(update)
        update()
        buttons.accepted.connect(lambda:self._save(notes=editor.toPlainText()) and dialog.accept())
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()
        dialog.deleteLater()

    def _toggle_lock(self):
        from Interface.trash_dialog import confirm
        lock = not self.plan.get('locked')
        message = ('Да заключа ли групата за редактиране и изтриване? Архивните кадри се заключват отделно.'
                   if lock else 'Да разреша ли отново промените в групата?')
        if confirm(self,'Защита',message):
            try:
                self.app.plans.set_lock(self.ident,lock,confirmed=True)
            except ValueError as error:
                QMessageBox.warning(self,'Защита',str(error))
                return
            self.reload()
            self.changed.emit()

    def _delete(self):
        from Interface.trash_dialog import confirm
        if not confirm(self,'В кошчето',f"Да преместя ли „{self.plan['name']}“ с подгрупите и дневника в кошчето? Архивните файлове остават."):
            return
        try:
            self.app.call('plans.delete', dict(id=self.ident, confirmed=True))
        except Exception as error:
            QMessageBox.warning(self, 'Изтрий', str(error))
            return
        self.changed.emit()
        self.back.emit()

    def _clip(self):
        archive = getattr(self.window(), 'archive', None)
        return getattr(archive, 'clip', None)

    def _paste(self):
        clip = self._clip()
        if not clip:
            return
        _kind, archive, relatives = clip
        try:
            result = self.app.plans.paste(self.ident, self._subgroup() or '', archive, relatives)
        except Exception as error:
            QMessageBox.warning(self, 'Постави', str(error))
            return
        self.reload()
        self.changed.emit()
        self._note(f"В групата са добавени {result.get('pasted', len(relatives))} файла (без копиране).")

    def _note(self, text):
        status = getattr(self.window(), 'status', None)
        if hasattr(status, 'showMessage'):
            status.showMessage(text, 8000)

    # Преглед -------------------------------------------------------------------------------------
    def _fill_overview(self):
        lay = self.over_lay
        while lay.count():
            item = lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                while item.layout().count():
                    child = item.layout().takeAt(0)
                    if child.widget():
                        child.widget().deleteLater()
        o = self.plan['overview']
        status = {'active': 'Активна', 'paused': 'На пауза', 'done': 'Завършена'}.get(self.plan.get('status'), '')
        if self.plan.get('locked'):
            status += ' · Заключена'
        if self.plan.get('snapshotAt'):
            status += ' · фиксирано съдържание'
        lay.addWidget(muted(f"{', '.join(self.plan.get('targets') or []) or 'Без обекти'} · {status}"
                            + (f"\n{self.plan['description']}" if self.plan.get('description') else '')))
        tiles = QHBoxLayout()
        for label, value in (('Файлове', str(o['files'])), ('Експозиция', hours(o['exposure'])), ('Размер', f"{(o['bytes'] or 0) / 1073741824:.1f} GB".replace('.', ',')),
                             ('Напредък', f"{o['progress']} %" if o.get('progress') is not None else '—')):
            tile = QFrame()
            tile.setObjectName('tile')
            tile.setStyleSheet('QFrame#tile{background:#2a2a2a;border:1px solid #3a3a3a;border-radius:6px}')
            col = QVBoxLayout(tile)
            col.setContentsMargins(6, 4, 6, 4)
            col.addWidget(muted(label))
            big = QLabel(value)
            big.setStyleSheet('font-size:12pt;font-weight:600')
            col.addWidget(big)
            tiles.addWidget(tile)
        lay.addLayout(tiles)
        lay.addWidget(muted(f"Зачетени кадри: {o['frameCount']} · Нощи: {o['nightCount']} · Филтри: {o['filterCount']}"))
        if o['missingExposure']:
            lay.addWidget(muted(f"Без положителна експозиция: {o['missingExposure']}. Участват само в броя кадри."))
        policy = QComboBox()
        for key,label in FRAME_POLICIES:
            policy.addItem(label,key)
        policy.setCurrentIndex(policy.findData(self.plan.get('framePolicy','usable')))
        policy.setToolTip('Кадри за целите, статистиката и автоматичния край. Отхвърлените кадри не участват.')
        policy.activated.connect(lambda _: self._save(framePolicy=policy.currentData()))
        lay.addWidget(policy)
        details = QPushButton('Подробна статистика…')
        details.clicked.connect(lambda:self._statistics())
        lay.addWidget(details,0,Qt.AlignLeft)
        # Goals per filter
        lay.addWidget(heading(f"Цели по филтри · {o['goalsCompleted']} от {len(o['goals'])}"))
        if not o['goals']:
            lay.addWidget(muted('Няма цели. Добави цел: часове общо или за един филтър.'))
        for index, goal in enumerate(o['goals']):
            row = QHBoxLayout()
            row.addWidget(QLabel(goal['filter'] or 'Общо'), 1)
            row.addWidget(muted(goal_text(goal)))
            remove = QPushButton('×')
            remove.setFixedWidth(26)
            remove.setToolTip('Махни целта')
            remove.clicked.connect(lambda _=False, i=index: self._save(goals=[g for j, g in enumerate(self.plan['goals']) if j != i]))
            row.addWidget(remove)
            lay.addLayout(row)
            bar = QProgressBar()
            bar.setValue(goal['percent'])
            bar.setTextVisible(False)
            bar.setFixedHeight(6)
            lay.addWidget(bar)
        add_goal = QPushButton('+ Цел')
        add_goal.clicked.connect(self._add_goal)
        lay.addWidget(add_goal, 0, Qt.AlignLeft)
        # Tasks
        lay.addWidget(heading('Задачи' + (f" · {o['taskProgress']}% · остават {o['tasksLeft']}" if o['taskProgress'] is not None else '')))
        from Interface.group_tasks import task_rows,edit_task
        task_rows(self,lay,o['taskStates'])
        new_task = QLineEdit()
        new_task.setPlaceholderText('Нова задача… (Enter)')
        new_task.returnPressed.connect(lambda: new_task.text().strip() and self._save(
            tasks=list(self.plan.get('tasks') or []) + [dict(id='task-' + uuid.uuid4().hex, text=new_task.text().strip(), done=False)]))
        task_bar = QHBoxLayout()
        task_bar.addWidget(new_task,1)
        detailed = QPushButton('+ Планирай задача…')
        detailed.clicked.connect(lambda:edit_task(self))
        task_bar.addWidget(detailed)
        lay.addLayout(task_bar)
        # Nights and filters
        if o['filters']:
            lay.addWidget(heading('По филтри'))
            for g in o['filters'][:12]:
                lay.addWidget(muted(f"{g['value'] or 'без филтър'} · {g['count']} кадъра · {hours(g['exposure'])} · нощи: {g['nights']}"))
        if o['nights']:
            lay.addWidget(heading('Последни нощи'))
            for g in o['nights'][:8]:
                lay.addWidget(muted(f"{g['value']} · {g['count']} файла · {hours(g['exposure'])}"))
        # Charts (a work or automated group)
        if self.plan.get('type') != 'simple':
            from Interface.group_charts import GroupChart
            lay.addWidget(heading('Диаграми'))
            if not o['charts']:
                lay.addWidget(muted('Няма диаграми. Избери готова или направи нова.'))
            for chart in o['charts']:
                split = dict(SPLITS).get(chart['split'], chart['split'])
                metric = dict(METRICS).get(chart['metric'], chart['metric'])
                view = GroupChart(chart, metric, split)
                view.selected.connect(lambda key,c=chart:self._statistics(c,key))
                row = QHBoxLayout()
                row.addWidget(view, 1)
                options = QPushButton('⋯')
                options.setFixedWidth(36)
                options.setToolTip('Настройки и износ · Ctrl + колелце за мащаб · стрелки за преглед')
                options.clicked.connect(lambda _,c=chart,v=view,b=options:self._chart_menu(c,v,b))
                row.addWidget(options, 0, Qt.AlignTop)
                lay.addLayout(row)
            row = QHBoxLayout()
            new_chart = QPushButton('+ Диаграма…')
            new_chart.clicked.connect(lambda:self._new_chart())
            row.addWidget(new_chart)
            for title, metric, split, kind in PRESETS:
                b = QPushButton(title)
                b.setToolTip('Готова диаграма')
                b.clicked.connect(lambda _=False, t=title, m=metric, sp=split, k=kind: self._add_chart(t, m, sp, k))
                row.addWidget(b)
            row.addStretch(1)
            lay.addLayout(row)
        row = QHBoxLayout()
        notes = QPushButton('Бележки…')
        notes.clicked.connect(self._notes)
        diary = QPushButton('Наблюдателен дневник…')
        diary.clicked.connect(lambda:self._journal())
        row.addWidget(notes)
        row.addWidget(diary)
        row.addStretch()
        lay.addLayout(row)
        if self.plan.get('notes'):
            preview = muted(self.plan['notes'][:400] + ('…' if len(self.plan['notes'])>400 else ''))
            preview.setTextFormat(Qt.PlainText)
            preview.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lay.addWidget(preview)
        lay.addWidget(heading('Галерия на крайните резултати'))
        if not o['gallery']:
            lay.addWidget(muted('Отбележи във „Файлове“ кои снимки и графики да се виждат тук.'))
        else:
            from Interface.group_journal import Gallery
            lay.addWidget(Gallery(self,o['gallery']))
        lay.addStretch(1)

    def _add_chart(self, title, metric, split, kind):
        self._save(charts=list(self.plan.get('charts') or []) + [dict(title=title, metric=metric, split=split, kind=kind)])

    def _chart_menu(self, chart, view, button):
        charts = list(self.plan['charts'])
        index = next(i for i,c in enumerate(charts) if c['id']==chart['id'])
        menu = QMenu(self)
        edit = menu.addAction('Редактирай…')
        up = menu.addAction('Нагоре')
        down = menu.addAction('Надолу')
        up.setEnabled(index>0)
        down.setEnabled(index+1<len(charts))
        menu.addSeparator()
        menu.addAction('Увеличи', lambda:view.zoom(True))
        menu.addAction('Намали', lambda:view.zoom(False))
        menu.addAction('Цялата диаграма', view.reset_view)
        menu.addSeparator()
        menu.addAction('Копирай изгледа', lambda:view.image(True))
        menu.addAction('Запази изгледа като PNG…', lambda:view.image())
        remove = menu.addAction('Премахни диаграмата…')
        action = menu.exec(button.mapToGlobal(button.rect().bottomLeft()))
        menu.deleteLater()
        if action == edit:
            self._new_chart(charts[index])
        elif action in (up,down):
            charts.insert(index+(-1 if action==up else 1),charts.pop(index))
            self._save(charts=charts)
        elif action == remove and QMessageBox.question(self,'Диаграми','Да премахна ли диаграмата?') == QMessageBox.Yes:
            charts.pop(index)
            self._save(charts=charts)

    def _new_chart(self, chart=None):
        from PySide6.QtWidgets import QSpinBox, QColorDialog
        d = QDialog(self)
        d.setWindowTitle('Редактиране на диаграма' if chart else 'Нова диаграма')
        chart = chart or {}
        form = QFormLayout(d)
        title, metric, split, kind = QLineEdit(), QComboBox(), QComboBox(), QComboBox()
        for key, label in METRICS:
            metric.addItem(label, key)
        for key, label in SPLITS:
            split.addItem(label, key)
        kind.addItem('Стълбове', 'bar')
        kind.addItem('Линия', 'line')
        title.setText(chart.get('title',''))
        title.setMaxLength(60)
        for box,key in ((metric,'metric'),(split,'split'),(kind,'kind')):
            if key in chart:
                box.setCurrentIndex(box.findData(chart[key]))
        for label, w in (('Заглавие', title), ('Показател', metric), ('Разделяне', split), ('Вид', kind)):
            form.addRow(label, w)
        limit = QSpinBox()
        limit.setRange(1,240)
        limit.setValue(chart.get('limit',60))
        form.addRow('Максимум точки',limit)
        color = QPushButton(chart.get('color','#70bfff'))
        def choose_color():
            from PySide6.QtGui import QColor
            selected = QColorDialog.getColor(QColor(color.text()),d,'Цвят')
            if selected.isValid():
                color.setText(selected.name())
        color.clicked.connect(choose_color)
        form.addRow('Цвят',color)
        cumulative = QCheckBox('Натрупване по нощи')
        cumulative.setChecked(chart.get('cumulative',False))
        cumulative.setEnabled(split.currentData()=='night')
        split.currentIndexChanged.connect(lambda:cumulative.setEnabled(split.currentData()=='night'))
        form.addRow(cumulative)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText('Запази' if chart else 'Добави')
        buttons.button(QDialogButtonBox.Cancel).setText('Отказ')
        buttons.accepted.connect(d.accept)
        buttons.rejected.connect(d.reject)
        form.addRow(buttons)
        if d.exec() == QDialog.Accepted:
            updated = dict(title=title.text().strip(),metric=metric.currentData(),split=split.currentData(),
                           kind=kind.currentData(),limit=limit.value(),color=color.text(),
                           cumulative=cumulative.isEnabled() and cumulative.isChecked())
            charts = list(self.plan['charts'])
            if chart:
                updated['id'] = chart['id']
                charts[charts.index(chart)] = updated
            else:
                charts.append(updated)
            self._save(charts=charts)
        d.deleteLater()

    def _statistics(self, chart=None, bucket=''):
        ident = self.ident
        dialog = QDialog(self)
        dialog.setWindowTitle('Статистика · '+self.plan['name'])
        dialog.resize(780,450)
        layout = QVBoxLayout(dialog)
        selectors = QHBoxLayout()
        scope, split = QComboBox(),QComboBox()
        scope.addItem('Цялата група',None)
        for g in self.plan['groups']:
            scope.addItem(g['path'],g['id'])
        for key,label in SPLITS:
            if key!='category':
                split.addItem(label,key)
        if chart:
            dialog.setWindowTitle(f"Файлове · {dict(SPLITS)[chart['split']]} · {bucket or '—'}")
        else:
            selectors.addWidget(scope,1)
            selectors.addWidget(split)
            export = QPushButton('Изнеси всички редове…')
            export.clicked.connect(lambda:self._export_stats(dialog,ident,split.currentData(),scope.currentData()))
            selectors.addWidget(export)
        layout.addLayout(selectors)
        table = QTreeWidget()
        table.setRootIsDecorated(False)
        if chart:
            def open_item(item,column):
                if item.data(0,Qt.UserRole)['source']=='files':
                    dialog.accept()
                    self._open([item])
            table.itemDoubleClicked.connect(open_item)
        layout.addWidget(table)
        footer = QHBoxLayout()
        prev,info,nxt = QPushButton('Назад'),QLabel(),QPushButton('Напред')
        footer.addWidget(prev)
        footer.addWidget(info,1)
        footer.addWidget(nxt)
        layout.addLayout(footer)
        offset, ticket = 0,None
        def load(start):
            nonlocal offset,ticket
            offset = start
            ticket = current = object()
            key,group = split.currentData(),scope.currentData()
            table.clear()
            table.setHeaderLabels(['Файл','Нощ','Филтър','Експозиция (s)'] if chart else
                                  [split.currentText(),'Кадри','Нощи','Общо (ч)','Средно (s)','Без експозиция','Размер (MiB)'])
            prev.setEnabled(False)
            nxt.setEnabled(False)
            info.setText('Изчисляване…')
            def show(page):
                if current is not ticket:
                    return
                for row in page['rows']:
                    if chart:
                        item = QTreeWidgetItem([str(row.get(k) or '—') for k in ('name','night','filter','exposure')])
                        item.setData(0,Qt.UserRole,row)
                        table.addTopLevelItem(item)
                        continue
                    valid = row['count']-row['missing']
                    mean = f"{row['exposure']/valid:.2f}" if valid else '—'
                    table.addTopLevelItem(QTreeWidgetItem([row['value'] or '—',str(row['count']),str(row['nights']),
                        f"{row['exposure']/3600:.3f}".replace('.',','),mean.replace('.',','),str(row['missing']),
                        f"{row['bytes']/1048576:.1f}".replace('.',',')]))
                if chart:
                    table.setColumnWidth(0,350)
                end = start+len(page['rows'])
                info.setText(f"{start+1}–{end} от {page['total']}" if page['rows'] else 'Няма зачетени кадри')
                prev.setEnabled(start>0)
                nxt.setEnabled(end<page['total'])
            def failed(error):
                if current is ticket:
                    info.setText(str(error))
                    prev.setEnabled(start>0)
            if chart:
                background(lambda:self.app.plans.chart_files(ident,chart['id'],bucket,start),show,failed)
            else:
                background(lambda:self.app.plans.statistics(ident,key,start,group),show,failed)
        scope.currentIndexChanged.connect(lambda _:load(0))
        split.currentIndexChanged.connect(lambda _:load(0))
        prev.clicked.connect(lambda:load(max(0,offset-100)))
        nxt.clicked.connect(lambda:load(offset+100))
        load(0)
        dialog.exec()
        ticket = None
        dialog.deleteLater()

    def _export_stats(self,dialog,ident,split,group):
        path,fmt = QFileDialog.getSaveFileName(dialog,'Изнеси статистиката','statistics','CSV (*.csv);;JSON (*.json)')
        if not path:
            return
        from pathlib import Path
        if not Path(path).suffix:
            path += '.json' if 'json' in fmt else '.csv'
            if Path(path).exists() and QMessageBox.question(dialog,'Износ','Да заменя ли файла?') != QMessageBox.Yes:
                return
        background(lambda:self.app.plans.export_statistics(ident,path,split,group),
                   lambda n:self._note(f'Изнесени редове · {n} · {path}'),
                   lambda error:QMessageBox.warning(self,'Износ на статистика',str(error)))

    def _add_goal(self):
        filters = [''] + [g['value'] for g in self.plan['overview']['filters'] if g['value']]
        choice, ok = QInputDialog.getItem(self, 'Нова цел', 'Филтър (празно = общо за всички)', filters, 0, True)
        if not ok:
            return
        unit,ok = QInputDialog.getItem(self,'Нова цел','Измерване',['Часове експозиция','Брой кадри'],0,False)
        if not ok:
            return
        if unit=='Брой кадри':
            amount,ok = QInputDialog.getInt(self,'Нова цел',unit,100,1,10000000)
            goal = dict(filter=choice.strip(),frames=amount)
        else:
            amount,ok = QInputDialog.getDouble(self,'Нова цел',unit,10,0.01,10000,2)
            goal = dict(filter=choice.strip(),hours=amount)
        if ok:
            self._save(goals=list(self.plan.get('goals') or []) + [goal])

    # Файлове ---------------------------------------------------------------------------------------
    def _build_files(self):
        lay = QVBoxLayout(self.files)
        lay.setContentsMargins(8, 6, 8, 8)
        row = QHBoxLayout()
        self.scope = QComboBox()
        self.kind = QComboBox()
        for key, label in KINDS:
            self.kind.addItem(label, key)
        self.search = QLineEdit()
        self.search.setPlaceholderText('Търси в групата…')
        row.addWidget(self.scope, 1)
        row.addWidget(self.kind)
        lay.addLayout(row)
        lay.addWidget(self.search)
        self.list = QTreeWidget()
        self.list.setRootIsDecorated(False)
        self.list.setHeaderLabels(['Име', 'Нощ', 'Филтър', 'Експ.'])
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        lay.addWidget(self.list, 1)
        self.count = muted('')
        lay.addWidget(self.count)
        buttons = QHBoxLayout()
        add, to_group, remove = QPushButton('Добави файлове…'), QPushButton('Към подгрупа…'), QPushButton('Махни от групата')
        add.setToolTip('Внасят се в архива с обекта на групата')
        remove.setToolTip('Само ръчно добавените излизат; архивът не се пипа')
        for b in (add, to_group, remove):
            buttons.addWidget(b)
        lay.addLayout(buttons)
        add.clicked.connect(self._add_files)
        to_group.clicked.connect(self._to_subgroup)
        remove.clicked.connect(self._remove_files)
        self.scope.currentIndexChanged.connect(self._fill_files)
        self.kind.currentIndexChanged.connect(self._fill_files)
        self.search.returnPressed.connect(self._fill_files)
        self.list.itemDoubleClicked.connect(lambda item, _: self._open([item]))
        self.list.customContextMenuRequested.connect(self._files_menu)

    def _fill_scopes(self):
        current = self.scope.currentData()
        self.scope.blockSignals(True)
        self.scope.clear()
        self.scope.addItem('Цялата група', '')
        for g in self.plan.get('groups') or []:
            self.scope.addItem(f"Подгрупа: {g['path']}", g['id'])
        self.scope.setCurrentIndex(max(0, self.scope.findData(current)))
        self.scope.blockSignals(False)

    def _subgroup(self):
        return self.scope.currentData() or None

    def _file_filters(self):
        return {k:v for k,v in (('category',[self.kind.currentData()] if self.kind.currentData() else None),
                                 ('text',self.search.text().strip())) if v}

    def refresh_archive(self):
        if not self.ident:
            return
        ident, group, filters = self.ident,self._subgroup(),self._file_filters()
        self._listing = ticket = object()
        def work():
            return self.app.plans.get(ident),self.app.plans.files(ident,group,filters,limit=500)
        def done(result):
            if self._listing is not ticket or self.ident!=ident:
                return
            self.plan, page = result
            self._fill_overview()
            self._fill_subgroups()
            self._show_files(page,preserve=True)
        def failed(message):
            if self._listing is ticket:
                self.count.setText(str(message))
        background(work,done,failed)

    def _fill_files(self, *_):
        self._listing = object()
        if not self.ident:
            return
        try:
            page = self.app.plans.files(self.ident, self._subgroup(), self._file_filters(), limit=500)
        except Exception as error:
            self.count.setText(str(error))
            return
        self._show_files(page)

    def _show_files(self,page,preserve=False):
        selected = {(r['source'],r['id']) for r in self._chosen()} if preserve else set()
        scroll = self.list.verticalScrollBar().value()
        self.list.clear()
        shown = {(s['source'],s['id']) for s in self.plan.get('shown') or []}
        for r in page['rows']:
            item = QTreeWidgetItem([('👁 ' if (r['source'],r['id']) in shown else '') + (r['name'] or ''), r.get('night') or '', r.get('filter') or '',
                                    f"{r['exposure']:g} s" if isinstance(r.get('exposure'), (int, float)) else ''])
            item.setData(0, Qt.UserRole, r)
            self.list.addTopLevelItem(item)
            if (r['source'],r['id']) in selected:
                item.setSelected(True)
        if preserve:
            self.list.verticalScrollBar().setValue(scroll)
        self.list.resizeColumnToContents(1)
        self.count.setText(f"{len(page['rows'])} от {page['total']} файла" if page['total'] > len(page['rows']) else f"{page['total']} файла")

    def _chosen(self):
        return [i.data(0, Qt.UserRole) for i in self.list.selectedItems()]

    def _refs(self, rows):
        return [dict(source=r['source'], id=r['id']) for r in rows]

    def _open(self, items):
        ids = [i.data(0, Qt.UserRole)['id'] for i in items if i.data(0, Qt.UserRole)['source'] == 'files']
        if ids:
            self.openFiles.emit(ids[:12])

    def _files_menu(self, pos):
        rows = self._chosen()
        if not rows:
            return
        m = QMenu(self)
        m.addAction('Отвори в работното поле', lambda: self._open(self.list.selectedItems()))
        m.addAction('Към подгрупа…', self._to_subgroup)
        m.addAction('Прикачи към дневника…', lambda:self._journal(rows))
        from Interface.trash_dialog import file_actions
        file_actions(m,self,[r['id'] for r in rows if r['source']=='files'])
        m.addAction('Раздели на избрани и останали…',
                    lambda:self.sub_list.combine(True,self._refs(rows),(self.ident,self._subgroup() or '')))
        shown = self.plan.get('shown') or []
        refs = self._refs(rows)
        if all(r in shown for r in refs):
            m.addAction('Не показвай в прегледа', lambda:self._save(shown=[s for s in shown if s not in refs]))
        else:
            m.addAction('Покажи в прегледа', lambda:self._save(shown=shown+[x for x in refs if x not in shown]))
        m.addAction('Пренеси избраните…', lambda: (self.tabs.setCurrentWidget(self.transfer), self.t_chosen.setChecked(True)))
        m.addSeparator()
        m.addAction('Махни от групата', self._remove_files)
        if self._subgroup():
            m.addAction('Изключи само от подгрупата',lambda: self._exclude(self._subgroup()))
        m.addAction('Изключи от цялата група',lambda: self._exclude(''))
        m.exec(self.list.viewport().mapToGlobal(pos))

    def _exclude(self,group):
        refs = self._refs(self._chosen())
        if not refs:
            return
        scope = 'тази подгрупа' if group else 'групата и всички нейни подгрупи'
        if QMessageBox.question(self,'Постоянно изключване',
                f'Да изключа ли {len(refs)} файла от {scope}? Оригиналите остават в архива. '
                'Можеш да ги върнеш от меню „⋯“.',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
            return
        try:
            self.app.plans.set_excluded(self.ident,refs,group)
        except ValueError as error:
            QMessageBox.warning(self,'Изключване',str(error))
            return
        self.reload()
        self.changed.emit()

    def _exceptions(self,group):
        rows = self.app.plans.exclusions(self.ident,group)
        if not rows:
            QMessageBox.information(self,'Изключения','Няма постоянни изключения на това ниво.')
            return
        dialog = QDialog(self)
        dialog.setWindowTitle('Изключения за подгрупата' if group else 'Изключения за цялата група')
        dialog.resize(540,370)
        layout = QVBoxLayout(dialog)
        listing = QTreeWidget()
        listing.setHeaderLabels(['Файл в архива'])
        listing.setSelectionMode(QAbstractItemView.ExtendedSelection)
        listing.setRootIsDecorated(False)
        for row in rows:
            item = QTreeWidgetItem([row['relative']])
            item.setData(0,Qt.UserRole,row)
            listing.addTopLevelItem(item)
        layout.addWidget(listing)
        restore = QPushButton('Премахни избраните изключения')
        restore.clicked.connect(dialog.accept)
        layout.addWidget(restore)
        if dialog.exec()==QDialog.Accepted and listing.selectedItems():
            refs = self._refs([item.data(0,Qt.UserRole) for item in listing.selectedItems()])
            try:
                self.app.plans.set_excluded(self.ident,refs,group,False)
            except ValueError as error:
                QMessageBox.warning(self,'Изключения',str(error))
                dialog.deleteLater()
                return
            self.reload()
            self.changed.emit()
        dialog.deleteLater()

    def _add_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, 'Добави файлове към групата')
        if not paths:
            return
        target = (self.plan.get('targets') or [''])[0]
        group = self._subgroup() or ''
        plan_id = self.ident
        def work():
            return self.app.wait_task(self.app.task('archive', 'Внасяне в групата',
                                                    lambda c, r: self.app.plans.import_files(plan_id, paths, target, c, r, group), 'important'))
        def done(report):
            self.reload()
            self.changed.emit()
            self._note(f"Внесени: {report['imported']} · вече ги има: {report['duplicates']} · грешки: {len(report['errors'])}")
        background(work, done, lambda e: QMessageBox.warning(self, 'Добави файлове', e))

    def _to_subgroup(self):
        rows = self._chosen()
        manual = [g for g in self.plan.get('groups') or [] if g['kind'] == 'manual']
        if not rows:
            QMessageBox.information(self, 'Към подгрупа', 'Избери файлове в списъка.')
            return
        names = [f"{i}. {g['path']}" for i,g in enumerate(manual,1)] + ['+ Нова ръчна подгрупа…']
        name, ok = QInputDialog.getItem(self, 'Към подгрупа', 'Подгрупа', names, 0, False)
        if not ok:
            return
        if name == names[-1]:
            new, ok = QInputDialog.getText(self, 'Нова подгрупа', 'Име на подгрупата')
            if not ok or not new.strip():
                return
            try:
                group = self.app.plans.save_group(self.ident, dict(name=new.strip(), kind='manual'))['id']
            except ValueError as error:
                QMessageBox.warning(self,'Подгрупа',str(error))
                return
        else:
            group = manual[names.index(name)]['id']
        plan, refs = self.ident, []
        try:
            self.app.plans.add_items(plan, self._refs(rows), group, changes=refs)
        except ValueError as error:
            QMessageBox.warning(self,'Подгрупа',str(error))
            self.reload()
            return
        if refs:
            self.history.record('към подгрупа', lambda: self.app.plans.remove_items(plan, refs, group), lambda: self.app.plans.add_items(plan, refs, group))
        self.reload()

    def _remove_files(self):
        rows = self._chosen()
        if not rows:
            return
        plan, refs, group = self.ident, [], self._subgroup() or ''
        try:
            self.app.plans.remove_items(plan, self._refs(rows), group, changes=refs)
        except ValueError as error:
            QMessageBox.warning(self,'Подгрупа',str(error))
            return
        if refs:
            self.history.record('махни от групата', lambda: self.app.plans.add_items(plan, refs, group), lambda: self.app.plans.remove_items(plan, refs, group))
        self.reload()
        self._note('Махнати са само ръчно добавените; файловете на обектите на групата остават в нея, архивът не е пипан.')

    # Подгрупи --------------------------------------------------------------------------------------
    def _build_subgroups(self):
        lay = QVBoxLayout(self.subgroups)
        lay.setContentsMargins(8, 6, 8, 8)
        from Interface.group_tree import GroupTree
        self.sub_list = GroupTree(self,local=True)
        self.sub_list.setRootIsDecorated(True)
        self.sub_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.sub_list.customContextMenuRequested.connect(self._subgroup_menu)
        self.sub_list.setHeaderLabels(['Подгрупа', 'Вид', 'Файлове'])
        lay.addWidget(self.sub_list, 1)
        row = QHBoxLayout()
        manual, query, open_, delete = QPushButton('+ Ръчна'), QPushButton('+ По филтър'), QPushButton('Отвори'), QPushButton('Изтрий')
        for b in (manual, query, open_, delete):
            row.addWidget(b)
        lay.addLayout(row)
        manual.clicked.connect(lambda: self._new_manual())
        query.clicked.connect(lambda: self._query_dialog())
        open_.clicked.connect(self._open_subgroup)
        delete.clicked.connect(self._delete_subgroup)
        self.sub_list.itemDoubleClicked.connect(lambda *_: self._open_subgroup())

    def _fill_subgroups(self):
        current = self.sub_list.currentItem()
        selected = current.data(0,Qt.UserRole)['id'] if current else None
        self.sub_list.clear()
        nodes = {'':self.sub_list.invisibleRootItem()}
        for g in self.plan.get('groups') or []:
            item = QTreeWidgetItem([g['name'], 'ръчна' if g['kind'] == 'manual' else 'по филтър', str(g.get('count', '')) if g['kind'] == 'manual' else ''])
            item.setData(0, Qt.UserRole, g)
            nodes[g['parent']].addChild(item)
            nodes[g['id']] = item
            item.setToolTip(0,g['path'])
            if g['id']==self.plan.get('materials'):
                item.setText(1,'ръчна · материали')
        self.sub_list.expandAll()
        if selected in nodes:
            self.sub_list.setCurrentItem(nodes[selected])
        self.sub_list.resizeColumnToContents(1)

    def _subgroup_menu(self, point):
        item = self.sub_list.itemAt(point)
        if item is None or len(self.sub_list.selectedItems())>1:
            self.sub_list.menu(point)
            return
        self.sub_list.setCurrentItem(item)
        g = item.data(0,Qt.UserRole)
        menu = QMenu(self)
        self.sub_list.actions_for(menu,item)
        menu.addAction('Нова ръчна подгрупа тук',lambda: self._new_manual(g['id']))
        menu.addAction('Нова подгрупа по филтър тук',lambda: self._query_dialog(parent=g['id']))
        menu.addSeparator()
        menu.addAction('Преименувай…',lambda: self._rename_subgroup(g))
        if g['kind']=='manual':
            active = self.plan.get('materials')==g['id']
            menu.addAction('Спри приема на материали тук' if active else 'Приемай внесените материали тук',
                           lambda: self._save(materials='' if active else g['id']))
        if g['kind']=='query':
            menu.addAction('Промени условията…',lambda: self._query_dialog(g))
        menu.addAction('Премести в…',lambda: self._move_subgroup(g))
        menu.addAction('Постоянни изключения…',lambda: self._exceptions(g['id']))
        menu.addAction('Нагоре',lambda: self._change_subgroup(g,shift=-1))
        menu.addAction('Надолу',lambda: self._change_subgroup(g,shift=1))
        menu.exec(self.sub_list.viewport().mapToGlobal(point))
        menu.deleteLater()

    def _change_subgroup(self,g,**changes):
        try:
            self.app.plans.save_group(self.ident,dict(id=g['id'],**changes))
        except ValueError as error:
            QMessageBox.warning(self,'Подгрупа',str(error))
            return
        self.reload()

    def _rename_subgroup(self,g):
        name,ok = QInputDialog.getText(self,'Преименувай подгрупа','Име',text=g['name'])
        if ok and name.strip():
            self._change_subgroup(g,name=name.strip())

    def _move_subgroup(self,g):
        excluded = {g['id']}
        choices = [('','Основно ниво')]
        for node in self.plan['groups']:
            if node['parent'] in excluded:
                excluded.add(node['id'])
            if node['id'] not in excluded:
                choices.append((node['id'],node['path']))
        labels = [f'{n}. {label}' for n,(_,label) in enumerate(choices,1)]
        selected = next(i for i,(ident,_) in enumerate(choices) if ident==g['parent'])
        label,ok = QInputDialog.getItem(self,'Премести подгрупата','Ново място',labels,selected,False)
        if ok:
            self._change_subgroup(g,parent=choices[labels.index(label)][0])

    def _new_manual(self,parent=''):
        name, ok = QInputDialog.getText(self, 'Нова ръчна подгрупа', 'Име')
        if ok and name.strip():
            try:
                self.app.plans.save_group(self.ident, dict(name=name.strip(), kind='manual',parent=parent))
            except Exception as error:
                QMessageBox.warning(self, 'Подгрупа', str(error))
            self.reload()

    def _query_dialog(self, group=None, parent=''):
        d = QDialog(self)
        d.setWindowTitle('Подгрупа по филтър')
        form = QFormLayout(d)
        name, kind, filt, start, end, text = QLineEdit(), QComboBox(), QComboBox(), QLineEdit(), QLineEdit(), QLineEdit()
        for key, label in KINDS:
            kind.addItem(label, key)
        filt.setEditable(True)
        filt.addItems([''] + [g['value'] for g in self.plan['overview']['filters'] if g['value']])
        previous = group['filters'] if group else {}
        mode = QComboBox()
        mode.addItem('Всички условия','all')
        mode.addItem('Поне едно условие','any')
        mode.setCurrentIndex(1 if group and group.get('match')=='any' else 0)
        telescope = QLineEdit(previous.get('telescope',''))
        minimum = QLineEdit(str(previous.get('exposureMin','')))
        maximum = QLineEdit(str(previous.get('exposureMax','')))
        if group:
            name.setText(group['name'])
            categories = previous.get('category') or []
            if isinstance(categories,str):
                categories = [categories]
            if categories:
                kind.setCurrentIndex(max(0,kind.findData(categories[0])))
            filt.setCurrentText(previous.get('filter',''))
            start.setText(previous.get('nightFrom',''))
            end.setText(previous.get('nightTo',''))
            text.setText(previous.get('text',''))
        start.setPlaceholderText('2026-10-01')
        end.setPlaceholderText('2026-12-31')
        for label, w in (('Име',name),('Съвпадение',mode),('Вид файл',kind),('Филтър',filt),
                         ('Телескоп',telescope),('От нощ',start),('До нощ',end),
                         ('Експозиция от (s)',minimum),('Експозиция до (s)',maximum),('Съдържа текст',text)):
            form.addRow(label, w)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText('Запази')
        buttons.button(QDialogButtonBox.Cancel).setText('Отказ')
        buttons.accepted.connect(d.accept)
        buttons.rejected.connect(d.reject)
        form.addRow(buttons)
        if d.exec() != QDialog.Accepted:
            return
        filters = dict(category=[kind.currentData()] if kind.currentData() else None, filter=filt.currentText().strip() or None,  # one filter (the engine matches one value)
                       nightFrom=start.text().strip() or None, nightTo=end.text().strip() or None, text=text.text().strip() or None,
                       telescope=telescope.text().strip(),exposureMin=minimum.text().strip().replace(',','.'),
                       exposureMax=maximum.text().strip().replace(',','.'))
        try:
            if group:
                if kind.currentData()==(categories[0] if categories else ''):
                    filters['category']=categories
                self.app.plans.save_group(self.ident,dict(id=group['id'],name=name.text().strip(),
                                                        match=mode.currentData(),filters=dict(previous,**filters)))
            else:
                self.app.plans.save_group(self.ident,dict(name=name.text().strip() or 'По филтър',
                                                        kind='query',filters=filters,parent=parent,match=mode.currentData()))
        except Exception as error:
            QMessageBox.warning(self, 'Подгрупа', str(error))
        self.reload()

    def _open_subgroup(self):
        item = self.sub_list.currentItem()
        if item is not None:
            self.tabs.setCurrentWidget(self.files)
            self.scope.setCurrentIndex(max(0, self.scope.findData(item.data(0, Qt.UserRole)['id'])))

    def _delete_subgroup(self):
        item = self.sub_list.currentItem()
        if item is None:
            return
        g = item.data(0, Qt.UserRole)
        from Interface.trash_dialog import confirm
        if confirm(self,'В кошчето',f"Да преместя ли подгрупата „{g['name']}“ в кошчето? Файловете в архива остават."):
            try:
                self.app.plans.delete_group(self.ident, g['id'])
            except ValueError as error:
                QMessageBox.warning(self,'Подгрупа',str(error))
                return
            self.reload()

    # Пренасяне -------------------------------------------------------------------------------------
    def _build_transfer(self):
        lay = QVBoxLayout(self.transfer)
        lay.setContentsMargins(10, 8, 10, 10)
        lay.addWidget(heading('Какво да се пренесе?'))
        self.t_all, self.t_sub, self.t_chosen = QRadioButton('Цялата група'), QRadioButton('Подгрупата, избрана във „Файлове“'), QRadioButton('Избраните файлове')
        self.t_all.setChecked(True)
        self.transfer_scope = QButtonGroup(self)
        for r in (self.t_all, self.t_sub, self.t_chosen):
            self.transfer_scope.addButton(r)
            lay.addWidget(r)
        lay.addWidget(heading('Къде'))
        self.t_folder, self.t_program = QRadioButton('Копирай в папка'), QRadioButton('Изпрати към програма')
        self.t_folder.setChecked(True)
        lay.addWidget(self.t_folder)
        lay.addWidget(muted('Копира файловете и списък с данните им (CSV) в избрана папка. Материалите отиват в подпапка „Материали“.'))
        lay.addWidget(self.t_program)
        self.programs = QComboBox()
        lay.addWidget(self.programs)
        lay.addWidget(muted('Копира файловете в работната папка на програмата (подпапка с името на групата) и я отваря.'))
        self.t_project = QRadioButton('Преносим проект (.aaproj)')
        self.include_originals = QCheckBox('Включи копия на оригиналите')
        self.include_originals.setEnabled(False)
        self.t_project.toggled.connect(self.include_originals.setEnabled)
        lay.addWidget(self.t_project)
        lay.addWidget(self.include_originals)
        lay.addWidget(muted('Включва настройките на групата, бележките и дневника. Изборът ограничава само файловете.'))
        from Interface.group_projects import reconnect
        find = QPushButton('Потърси оригинали…')
        find.clicked.connect(lambda:reconnect(self))
        go = QPushButton('Пренеси')
        go.setObjectName('accent')
        go.clicked.connect(self._transfer)
        actions = QHBoxLayout()
        actions.addWidget(go)
        actions.addWidget(find)
        actions.addStretch()
        lay.addLayout(actions)
        self.t_result = muted('')
        lay.addWidget(self.t_result)
        lay.addStretch(1)

    def showEvent(self, event):
        super().showEvent(event)
        self.programs.clear()
        for p in self.app.settings.value.get('programs', []):
            self.programs.addItem(p.get('name') or p['id'], p['id'])
        if not self.programs.count():
            self.programs.addItem('Няма запазени програми (добави от „Пусни програма“)', '')
        self.t_program.setEnabled(bool(self.programs.currentData()))

    def _transfer(self):
        items = self._refs(self._chosen()) if self.t_chosen.isChecked() else None
        if self.t_chosen.isChecked() and not items:
            self.t_result.setText('Избери файлове във „Файлове“.')
            return
        group = self._subgroup() if self.t_sub.isChecked() or self.t_chosen.isChecked() else None
        if self.t_project.isChecked():
            from Interface.group_projects import export_project
            if self.t_sub.isChecked() and not group:
                self.t_result.setText('Първо избери подгрупа във „Файлове“.')
                return
            export_project(self,items,group)
            return
        params = dict(id=self.ident, items=items, groupId=group)
        if self.t_program.isChecked():
            params['programId'] = self.programs.currentData()
        else:
            folder = QFileDialog.getExistingDirectory(self, 'Избери папка за пренасяне')
            if not folder:
                return
            params['folder'] = folder
        self.t_result.setText('Пренасям…')
        def work():
            return self.app.wait_task(self.app.call('plans.export', params))
        def done(result):
            self.t_result.setText(f"Пренесени са {len(result.get('files') or [])} файла в {result.get('folder', '')}." + (f" Отворена: {result['program']}." if result.get('program') else ''))
        background(work, done, lambda e: self.t_result.setText(f'Не се пренесе: {e}'))


# Stage 2: a new group (template, options), the full editor, charts ---------------------------------
METRICS = [('exposure', 'Часове експозиция'), ('frames', 'Брой кадри'), ('files', 'Брой файлове')]
SPLITS = [('filter', 'Филтър'), ('night', 'Нощ'), ('telescope', 'Телескоп'), ('category', 'Вид файл'), ('object', 'Обект'), ('archive','Архив')]
PRESETS = [('Часове по филтри', 'exposure', 'filter', 'bar'), ('Кадри по нощи', 'frames', 'night', 'line'), ('Файлове по вид', 'files', 'category', 'bar')]
ENDS = [('never', 'Безкраен'), ('goals', 'При постигнати цели'), ('date', 'На дата'), ('frames', 'След брой кадри'), ('hours', 'След часове експозиция')]


class GroupDialog(QDialog):
    """A new group (with a starting template and its options) or the whole editor of one."""
    def __init__(self, app, plan=None, parent=None):
        super().__init__(parent)
        from PySide6.QtWidgets import QDoubleSpinBox, QPlainTextEdit, QTableWidget, QHeaderView
        self.app, self.plan = app, plan
        self.setWindowTitle('Редактиране на групата' if plan else 'Нова група')
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.template = QComboBox()
        self.template.addItem('Празна група', '')
        self.template.addItem('Стакване с проверка', 'stacking')
        self.template.setToolTip('Стакване с проверка: телескоп → край на нощта → оценка → махни лошите → Siril → одобрение → архив')
        if not plan:
            form.addRow('Започни от', self.template)
        self.name, self.description, self.targets = QLineEdit(), QLineEdit(), QLineEdit()
        self.targets.setPlaceholderText('M31, NGC 7000')
        form.addRow('Име', self.name)
        form.addRow('Описание', self.description)
        form.addRow('Обекти', self.targets)
        self.work, self.auto = QCheckBox('Работен план: цели, задачи, напредък и диаграми'), QCheckBox('Автоматизация: план от блокове, който програмата следва')
        options = QVBoxLayout()
        options.addWidget(self.work)
        options.addWidget(self.auto)
        form.addRow('Опции', options)
        self.materials = QLineEdit()
        self.materials.setPlaceholderText('Материали (по желание)')
        self.materials.setToolTip('Ръчна подгрупа, в която влиза всичко, внесено в групата отвън')
        if not plan:
            form.addRow('Група материали', self.materials)
        self.status = QComboBox()
        for key, label in (('active', 'Активна'), ('paused', 'На пауза'), ('done', 'Завършена')):
            self.status.addItem(label, key)
        form.addRow('Състояние', self.status)
        self.intake = QComboBox()
        self.intake.addItem('Всички налични и бъдещи кадри на обектите', 'auto')
        self.intake.addItem('Само кадри на обектите, добавени отсега нататък', 'new')
        self.intake.addItem('Ръчно: избирам групата при внасяне', 'manual')
        form.addRow('Внасяне', self.intake)
        end_row = QHBoxLayout()
        self.end = QComboBox()
        for key, label in ENDS:
            self.end.addItem(label, key)
        self.end_value = QLineEdit()
        self.end_value.setPlaceholderText('стойност')
        end_row.addWidget(self.end, 1)
        end_row.addWidget(self.end_value)
        form.addRow('Край', end_row)
        lay.addLayout(form)
        lay.addWidget(QLabel('Цели (остави филтъра празен за обща цел)'))
        self.goals = QTableWidget(0, 3)
        self.goals.setHorizontalHeaderLabels(['Филтър', 'Цел', 'Мярка'])
        self.goals.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.goals.verticalHeader().hide()
        self.goals.setMaximumHeight(120)
        lay.addWidget(self.goals)
        row = QHBoxLayout()
        add, remove = QPushButton('+ Цел'), QPushButton('Махни целта')
        add.clicked.connect(lambda: self._goal('', ''))
        remove.clicked.connect(lambda: self.goals.removeRow(self.goals.currentRow()) if self.goals.currentRow() >= 0 else None)
        row.addWidget(add)
        row.addWidget(remove)
        row.addStretch(1)
        lay.addLayout(row)
        self.notes = QPlainTextEdit()
        self.notes.setPlaceholderText('Бележки')
        self.notes.setMaximumHeight(70)
        lay.addWidget(self.notes)
        self.problem = QLabel('')
        self.problem.setStyleSheet('color:#e07070')
        self.problem.setWordWrap(True)
        lay.addWidget(self.problem)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText('Запази' if plan else 'Създай')
        buttons.button(QDialogButtonBox.Cancel).setText('Отказ')
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self.auto.toggled.connect(self._shown)
        self.template.currentIndexChanged.connect(lambda *_: self.template.currentData() and self.auto.setChecked(True))
        self._fill()
        self._shown()
        self.resize(520, 560)

    def _goal(self, filt, hours_, unit='hours'):
        from PySide6.QtWidgets import QTableWidgetItem
        r = self.goals.rowCount()
        self.goals.insertRow(r)
        self.goals.setItem(r, 0, QTableWidgetItem(str(filt)))
        self.goals.setItem(r, 1, QTableWidgetItem(str(hours_)))
        units = QComboBox()
        units.addItem('Часове','hours')
        units.addItem('Кадри','frames')
        units.setCurrentIndex(units.findData(unit))
        self.goals.setCellWidget(r,2,units)

    def _fill(self):
        p = self.plan or dict(type='work', status='active', intake='auto', end=dict(kind='never', value=''))
        self.name.setText(p.get('name', ''))
        self.description.setText(p.get('description', ''))
        self.targets.setText(', '.join(p.get('targets') or []))
        self.work.setChecked(p.get('type') in ('work', 'auto'))
        self.auto.setChecked(p.get('type') == 'auto')
        self.status.setCurrentIndex(max(0, self.status.findData(p.get('status', 'active'))))
        self.intake.setCurrentIndex(max(0, self.intake.findData(p.get('intake', 'auto'))))
        end = p.get('end') or {}
        self.end.setCurrentIndex(max(0, self.end.findData(end.get('kind', 'never'))))
        self.end_value.setText('' if end.get('value') in (None, '') else f"{end['value']:g}" if isinstance(end.get('value'), float) else str(end.get('value')))
        for g in p.get('goals') or []:
            unit = 'frames' if 'frames' in g else 'hours'
            self._goal(g['filter'],str(g[unit]),unit)
        self.notes.setPlainText(p.get('notes', ''))

    def _shown(self, *_):
        on = self.auto.isChecked()
        for w in (self.end, self.end_value):
            w.setEnabled(on)

    def document(self):
        goals = []
        for r in range(self.goals.rowCount()):
            filt = (self.goals.item(r, 0).text() if self.goals.item(r, 0) else '').strip()
            value = (self.goals.item(r, 1).text() if self.goals.item(r, 1) else '').strip().replace(',', '.')
            if value:
                unit = self.goals.cellWidget(r,2).currentData()
                goals.append({'filter':filt,unit:int(value) if unit=='frames' else float(value)})
        kind = 'auto' if self.auto.isChecked() else 'work' if self.work.isChecked() else 'simple'
        end_kind = self.end.currentData() if kind == 'auto' else 'never'
        end_value = self.end_value.text().strip().replace(',', '.')
        document = dict(name=self.name.text().strip(), description=self.description.text().strip(),
                        targets=[t.strip() for t in self.targets.text().split(',') if t.strip()], type=kind, status=self.status.currentData(),
                        intake=self.intake.currentData(), goals=goals, notes=self.notes.toPlainText(),
                        end=dict(kind=end_kind, value=end_value if end_kind == 'date' else (float(end_value) if end_value and end_kind != 'never' else '')))
        if self.plan:
            document['id'] = self.plan['id']
        return document

    def _accept(self):
        try:
            document = self.document()
        except ValueError:
            self.problem.setText('Часовете и краят трябва да са числа.')
            return
        try:
            if self.plan:
                self.result_plan = self.app.plans.save(document)
            elif self.template.currentData():
                made = self.app.plan_from_template(dict(template=self.template.currentData(), name=document['name'],
                                                        description=document['description'], materials=self.materials.text().strip()))
                self.result_plan = self.app.plans.save(dict(document, id=made['id']))
            else:
                plan = self.app.plans.save(document)
                if self.materials.text().strip():
                    group = self.app.plans.save_group(plan['id'], dict(name=self.materials.text().strip(), kind='manual'))
                    plan = self.app.plans.save(dict(id=plan['id'], materials=group['id']))
                self.result_plan = plan
        except Exception as error:
            self.problem.setText(str(error))
            return
        self.accept()
