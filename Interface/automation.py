"""Automations: the menu in the top bar and the manager window.

The menu lists every automation with an on/off switch and its state, then "New…" and
"Manager…". The manager is a separate window (it can be docked like a tool) with three
views of the same scheme: blocks and arrows, a list of steps, and a wizard.
Schemes are checked by Backend/Plans/flow.py; running them is Backend/Plans/automation.py.
"""
from __future__ import annotations
from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QPainterPath, QPen
from PySide6.QtWidgets import (QCheckBox, QGraphicsItem, QGraphicsPathItem, QGraphicsRectItem, QGraphicsScene, QGraphicsSimpleTextItem,
                               QGraphicsView, QHBoxLayout, QInputDialog, QLabel, QListWidget, QListWidgetItem, QMenu, QMessageBox,
                               QPushButton, QStackedWidget, QToolButton, QVBoxLayout, QWidget, QWidgetAction)
from Backend.Plans import flow as flows
from Interface import icons, theme
from Interface.rail import button, main, quiet

STATUS = {'off': ('#777777', 'изключена'), 'waiting': ('#5fd39a', 'чака'), 'running': ('#f0b35a', 'работи'), 'working': ('#f0b35a', 'работи'),
          'checkpoint': ('#f0b35a', 'готова за продължаване'), 'suspended': ('#777777', 'на пауза'),
          'pluginPaused': ('#777777', 'плъгин на пауза'), 'programPaused': ('#777777', 'програма на пауза'),
          'confirm': ('#3584e4', 'пита те'), 'review': ('#3584e4', 'чака преглед'), 'done': ('#5fd39a', 'готово'), 'error': ('#e05d5d', 'грешка')}
GROUP_COLOUR = {'input': '#5fd39a', 'process': '#3584e4', 'logic': '#b39cff', 'notify': '#9a9a9a', 'output': '#f0b35a'}
LABEL = {'import': 'Внасяне', 'use': 'Използвай група', 'wait': 'Изчакай края на нощта', 'quality': 'Оценка', 'tool': 'Пусни програма',
         'plugin': 'От плъгин', 'if': 'Ако … иначе', 'confirm': 'Попитай', 'filter': 'Филтър', 'log': 'Дневник', 'notify': 'Уведоми ме', 'output': 'Резултат'}


def automated(app):
    """Groups that have an automation: [(plan, settings, state)]."""
    states = app.automation.states()
    result = []
    for plan in app.plans.list()['plans']:
        if plan['id'] in states or plan.get('type') == 'auto':
            data = app.automation.get(plan['id'])
            result.append((plan, data['settings'], data['state']))
    return result


def block_name(block, offers=()):
    if block['type'] == 'plugin':
        key = block['settings'].get('block', '')
        offer = next((o for o in offers if (o['role'] == key[5:] if key.startswith('role:') else o['id'] == key)), None)
        return block.get('name') or (offer['name'] if offer else 'От плъгин (не е включен)')
    return block.get('name') or LABEL.get(block['type'], block['type'])


class AutomationMenu(QMenu):
    openManager = Signal(str)  # plan id or ''

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app = app
        self.setObjectName('signs')
        self.aboutToShow.connect(self.fill)

    def fill(self):
        self.clear()
        try:
            items = automated(self.app)
        except Exception as error:
            self.addAction(str(error)).setEnabled(False)
            items = []
        for plan, settings, state in items:
            row = QWidget()
            lay = QHBoxLayout(row)
            lay.setContentsMargins(10, 3, 10, 3)
            colour, text = STATUS.get(state.get('status', 'off'), STATUS['off'])
            dot = QLabel('●')
            dot.setStyleSheet(f'color:{colour}')
            name = QPushButton(plan['name'])
            name.setStyleSheet('background:transparent;text-align:left;padding:2px')
            name.clicked.connect(lambda _=False, i=plan['id']: (self.close(), self.openManager.emit(i)))
            status = QLabel(text)
            status.setObjectName('muted')
            switch = QCheckBox()
            switch.setChecked(settings['enabled'])
            switch.toggled.connect(lambda on, i=plan['id'], s=settings: self._switch(i, s, on))
            for w in (dot, name):
                lay.addWidget(w)
            lay.addStretch(1)
            lay.addWidget(status)
            lay.addWidget(switch)
            action = QWidgetAction(self)
            action.setDefaultWidget(row)
            self.addAction(action)
        if not items:
            self.addAction('Още няма автоматизации').setEnabled(False)
        self.addSeparator()
        self.addAction(icons.glyph('plus'), 'Нова автоматизация…', lambda: self.openManager.emit('new'))
        self.addAction(icons.glyph('menu'), 'Мениджър…', lambda: self.openManager.emit(''))

    def _switch(self, plan, settings, on):
        try:
            self.app.automation.save(plan, dict(settings, enabled=on))
        except Exception as error:
            QMessageBox.warning(self, 'Автоматизация', str(error))


class BlockItem(QGraphicsRectItem):
    def __init__(self, block, title, moved):
        super().__init__(0, 0, 150, 40)
        self.block, self.moved = block, moved
        self.setPos(block.get('x', 40), block.get('y', 30))
        colour = GROUP_COLOUR.get(flows.BLOCKS[block['type']][0], '#888888')
        self.setBrush(QColor('#2f2f2f'))
        self.setPen(QPen(QColor(colour), 1.5))
        self.setFlags(QGraphicsItem.ItemIsMovable | QGraphicsItem.ItemIsSelectable | QGraphicsItem.ItemSendsGeometryChanges)
        text = QGraphicsSimpleTextItem(title, self)
        text.setBrush(QColor(theme.TEXT))
        text.setPos(8, 4)
        sub = QGraphicsSimpleTextItem(flows.BLOCKS[block['type']][0], self)
        sub.setBrush(QColor(theme.MUTED))
        sub.setPos(8, 21)

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemPositionHasChanged:
            self.block['x'], self.block['y'] = int(self.pos().x()), int(self.pos().y())
            self.moved()
        return super().itemChange(change, value)


class FlowView(QGraphicsView):
    """Blocks and arrows. Drag a block to move it; drag from a block with the right button to join it to another."""
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setStyleSheet('background:#1e1e1e;border:none')
        self.flow, self.items, self.arrows, self._link = None, {}, [], None

    def show_flow(self, flow, offers):
        self.flow = flow
        self.scene().clear()
        self.items, self.arrows = {}, []
        for block in flow['blocks']:
            item = BlockItem(block, block_name(block, offers), self._redraw)
            self.scene().addItem(item)
            self.items[block['id']] = item
        self._redraw()

    def _redraw(self):
        for a in self.arrows:
            self.scene().removeItem(a)
        self.arrows = []
        if not self.flow:
            return
        for link in self.flow['links']:
            a, b = self.items.get(link['from']), self.items.get(link['to'])
            if not a or not b:
                continue
            start = a.pos() + QPointF(75, 40)
            end = b.pos() + QPointF(75, 0)
            path = QPainterPath(start)
            path.cubicTo(start + QPointF(0, 30), end - QPointF(0, 30), end)
            item = QGraphicsPathItem(path)
            item.setPen(QPen(QColor('#e05d5d' if link['port'] == 'no' else '#777777'), 1.4))
            item.setZValue(-1)
            self.scene().addItem(item)
            self.arrows.append(item)
        self.changed.emit()

    def mousePressEvent(self, event):
        item = self.itemAt(event.position().toPoint())
        while item and not isinstance(item, BlockItem):
            item = item.parentItem()
        if event.button() == Qt.RightButton and item:
            self._link = item
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if self._link is not None:
            target = self.itemAt(event.position().toPoint())
            while target and not isinstance(target, BlockItem):
                target = target.parentItem()
            source, self._link = self._link, None
            if target and target is not source:
                ports = flows.BLOCKS[source.block['type']][1]
                port = ports[0] if len(ports) == 1 else QInputDialog.getItem(self, 'Изход', 'Кой изход?', list(ports), 0, False)[0]
                self.flow['links'] = [l for l in self.flow['links'] if not (l['from'] == source.block['id'] and l['port'] == port)]
                self.flow['links'].append({'from': source.block['id'], 'port': port, 'to': target.block['id']})
                self._redraw()
            return
        super().mouseReleaseEvent(event)


class AutomationManager(QWidget):
    """A separate window: automations on the left, the chosen one in one of three views."""
    def __init__(self, app, parent=None):
        super().__init__(parent, Qt.Tool)
        self.app, self.plan, self.document, self.offers = app, None, None, []
        self.setWindowTitle('Мениджър на автоматизациите · Astro Archive')
        self.resize(760, 460)
        self.setObjectName('automations')
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet('QWidget#automations{background:#262626}')  # only the window: a bare rule painted over the buttons too
        self.list = QListWidget()
        self.list.setFixedWidth(190)
        new = button(quiet, 'plus', 'Нова', 'Нова автоматизация', self.new)
        left = QVBoxLayout()
        left.addWidget(self.list, 1)
        left.addWidget(new)
        self.b_view = quiet(QToolButton(), 'view', 'Изглед')
        self.b_view.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(self)
        for key, label in (('flow', 'Схема с блокове'), ('steps', 'Стъпки'), ('wizard', 'Съветник')):
            menu.addAction(label, lambda k=key: self.set_view(k))
        self.b_view.setMenu(menu)
        self.enabled = QCheckBox('Включена')
        save = button(main, 'save', 'Запази', run=self.save)
        bar = QHBoxLayout()
        bar.addWidget(self.b_view)
        bar.addStretch(1)
        bar.addWidget(self.enabled)
        bar.addWidget(save)
        self.flow_view = FlowView()
        self.steps = QListWidget()
        self.steps.setDragDropMode(QListWidget.InternalMove)
        self.steps.model().rowsMoved.connect(lambda *_: self._from_steps())
        steps_box = QWidget()
        sl = QVBoxLayout(steps_box)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.addWidget(self.steps, 1)
        add = quiet(QToolButton(), 'plus', 'Добави стъпка')
        add.setPopupMode(QToolButton.InstantPopup)
        self.add_menu = QMenu(self)
        add.setMenu(self.add_menu)
        remove = button(quiet, 'out', 'Махни избраната', run=self._remove_step, colour=icons.RED)
        row = QHBoxLayout()
        row.addWidget(add)
        row.addWidget(remove)
        row.addStretch(1)
        sl.addLayout(row)
        self.wizard = QWidget()
        self.stack = QStackedWidget()
        for w in (self.flow_view, steps_box, self.wizard):
            self.stack.addWidget(w)
        right = QVBoxLayout()
        right.addLayout(bar)
        controls = QHBoxLayout()
        for label, action, icon, tip in (('Пусни сега', 'run', 'play', 'Стартира схема или продължава запазено изпълнение.'), ('Спри', 'stop', 'out', ''),
                                         ('Отговори…', 'answer', 'speech', '')):
            controls.addWidget(button(quiet, icon, label, tip, lambda key=action: self._control(key)))
        controls.addStretch()
        right.addLayout(controls)
        right.addWidget(self.stack, 1)
        lay = QHBoxLayout(self)
        lay.addLayout(left)
        lay.addLayout(right, 1)
        self.list.currentRowChanged.connect(self._pick)
        self._wizard()
        self.view = 'flow'

    # Data -------------------------------------------------------------------------------
    def reload(self, select=''):
        self.items = automated(self.app)
        self.offers = self.app.automation.steps()['blocks']
        self.list.clear()
        for plan, settings, state in self.items:
            colour, text = STATUS.get(state.get('status', 'off'), STATUS['off'])
            item = QListWidgetItem(f'● {plan["name"]}')
            item.setForeground(QColor(colour))
            item.setToolTip(text)
            self.list.addItem(item)
        self.add_menu.clear()
        for kind in flows.BLOCKS:
            if kind != 'plugin':
                self.add_menu.addAction(LABEL.get(kind, kind), lambda k=kind: self._add_step(k))
        for offer in self.offers:
            self.add_menu.addAction(offer['name'] + ' (плъгин)', lambda o=offer: self._add_step('plugin', dict(block=o['id'], values={s['key']: s['default'] for s in o['settings']})))
        ids = [p['id'] for p, _, _ in self.items]
        if select == 'new':
            self.set_view('wizard')
        elif ids:
            self.list.setCurrentRow(ids.index(select) if select in ids else 0)

    def _pick(self, row):
        if row < 0 or row >= len(self.items):
            return
        plan, settings, _ = self.items[row]
        self.plan, self.document = plan['id'], dict(settings)
        self.enabled.setChecked(settings['enabled'])
        self._show()

    def _show(self):
        if not self.document:
            return
        self.flow_view.show_flow(self.document['flow'], self.offers)
        self.steps.clear()
        for block in self._ordered():
            item = QListWidgetItem(block_name(block, self.offers))
            item.setData(Qt.UserRole, block['id'])
            self.steps.addItem(item)

    def _ordered(self):
        """Blocks in the order the run follows the "out"/"yes" arrows, then the rest."""
        flow = self.document['flow']
        start = flows.start(flow)
        seen, order = set(), []
        block = start
        while block and block['id'] not in seen:
            seen.add(block['id'])
            order.append(block)
            block = flows.following(flow, block['id'], 'out') or flows.following(flow, block['id'], 'yes')
        return order + [b for b in flow['blocks'] if b['id'] not in seen]

    def _from_steps(self):
        """The steps list is a straight chain; dragging steps reorders the chain."""
        flow = self.document['flow']
        order = [self.steps.item(i).data(Qt.UserRole) for i in range(self.steps.count())]
        by_id = {b['id']: b for b in flow['blocks']}
        flow['blocks'] = [by_id[i] for i in order]
        for i, block in enumerate(flow['blocks']):
            block['x'], block['y'] = 40, 30 + i * 70
        flow['links'] = [{'from': a, 'port': flows.BLOCKS[by_id[a]['type']][1][0], 'to': b} for a, b in zip(order, order[1:])]
        self._show()

    def _add_step(self, kind, settings=None):
        if not self.document:
            return
        flow = self.document['flow']
        ids = {b['id'] for b in flow['blocks']}
        n = len(ids) + 1
        while f'b{n}' in ids:
            n += 1
        flow['blocks'].append(dict(id=f'b{n}', type=kind, name='', x=40, y=30 + len(ids) * 70,
                                   settings=settings or flows.clean_settings(kind, {})))
        self._show()
        self._from_steps()

    def _remove_step(self):
        item = self.steps.currentItem()
        if not item or not self.document:
            return
        ident = item.data(Qt.UserRole)
        flow = self.document['flow']
        flow['blocks'] = [b for b in flow['blocks'] if b['id'] != ident]
        self._show()
        self._from_steps()

    def save(self):
        if not self.plan:
            return
        try:
            self.app.automation.save(self.plan, dict(self.document, enabled=self.enabled.isChecked()))
        except Exception as error:
            QMessageBox.warning(self, 'Автоматизация', str(error))
            return
        self.reload(self.plan)

    def _control(self,action):
        if not self.plan:
            return
        from Interface.worker import background
        from Interface.trash_dialog import confirm
        service,plan=self.app.automation,self.plan
        try:
            state=service.get(plan)['state']
        except ValueError as error:
            QMessageBox.warning(self,'Автоматизация',str(error))
            return
        if action=='run':
            recovery=state.get('recovery') or {}
            if recovery.get('invalid'):
                QMessageBox.warning(self,'Автоматизация','Контролната точка е повредена. Провери дневника.')
                return
            if recovery.get('uncertain'):
                box=QMessageBox(QMessageBox.Warning,'Автоматизация',state['message'],parent=self)
                repeat=box.addButton('Повтори стъпката',QMessageBox.ActionRole)
                done=box.addButton('Стъпката е завършена',QMessageBox.ActionRole) if recovery.get('markDone') else None
                cancel=box.addButton(QMessageBox.Cancel)
                box.setDefaultButton(cancel)
                box.setInformativeText('Повтори само ако си проверил, че стъпката не е изпълнена.')
                box.exec()
                choice=box.clickedButton()
                if choice is not repeat and (done is None or choice is not done):
                    return
                work=lambda:service.retry(plan,confirmed=True,mark_done=choice is done)
            elif state.get('run') and state.get('status') in ('error','checkpoint','suspended','pluginPaused','programPaused'):
                work=lambda:service.retry(plan)
            else:
                if not confirm(self,'Автоматизация','Да стартирам ли записаната схема?'):
                    return
                work=lambda:service.run_now(plan)
        elif action=='stop':
            pause=state.get('recoverable') or state.get('status') in ('program','programPaused')
            prompt=('Да спра ли схемата със запазване на контролната точка?' if pause else
                    'Да спра ли изпълнението и да премахна контролната му точка?')
            if state.get('run') and not confirm(self,'Автоматизация',prompt):
                return
            work=lambda:service.stop(plan)
        else:
            if state.get('status') not in ('confirm','program'):
                QMessageBox.information(self,'Автоматизация','Няма стъпка, която чака отговор.')
                return
            choice=QMessageBox.question(self,'Автоматизация',state.get('message') or 'Да продължа ли?',
                                       QMessageBox.Yes|QMessageBox.No|QMessageBox.Cancel,QMessageBox.Cancel)
            if choice==QMessageBox.Cancel:
                return
            work=lambda:service.answer(plan,choice==QMessageBox.Yes)
        background(work,lambda _:self.reload(plan),lambda e:QMessageBox.warning(self,'Автоматизация',e))

    def new(self):
        self.set_view('wizard')

    def set_view(self, key):
        self.view = key
        self.stack.setCurrentIndex(('flow', 'steps', 'wizard').index(key))

    # Wizard -----------------------------------------------------------------------------
    def _wizard(self):
        lay = QVBoxLayout(self.wizard)
        self.w_source, self.w_steps, self.w_target = {}, {}, {}
        def group(title, options, store, single):
            lay.addWidget(QLabel(f'<b>{title}</b>'))
            row = QHBoxLayout()
            for key, label in options:
                b = QPushButton(label)
                b.setCheckable(True)
                b.setAutoExclusive(single)
                store[key] = b
                row.addWidget(b)
            row.addStretch(1)
            lay.addLayout(row)
        group('1. Откъде идват файловете?', [('folder', 'Наблюдавана папка'), ('telescope', 'Телескоп'), ('use', 'Група')], self.w_source, True)
        group('2. Какво да се направи?', [('wait', 'Изчакай края на нощта'), ('plugins', 'Блоковете на плъгините'), ('tool', 'Пусни програма'), ('confirm', 'Попитай ме')], self.w_steps, False)
        group('3. Къде да отидат резултатите?', [('archive', 'Архив'), ('folder', 'Папка'), ('email', 'Имейл')], self.w_target, True)
        self.w_source['folder'].setChecked(True)
        self.w_steps['wait'].setChecked(True)
        self.w_target['archive'].setChecked(True)
        create = button(main, 'plus', 'Създай автоматизация', run=self._create)
        lay.addWidget(create, 0, Qt.AlignLeft)
        lay.addStretch(1)

    def _create(self):
        name, ok = QInputDialog.getText(self, 'Нова автоматизация', 'Име (група със същото име)')
        if not ok or not name.strip():
            return
        source = next(k for k, b in self.w_source.items() if b.isChecked())
        steps = [('use', {}) if source == 'use' else ('import', dict(source=source))]
        if self.w_steps['wait'].isChecked():
            steps.append(('wait', {}))
        if self.w_steps['plugins'].isChecked():
            steps += [('plugin', dict(block=o['id'], values={s['key']: s['default'] for s in o['settings']})) for o in self.offers]
        if self.w_steps['tool'].isChecked():
            steps.append(('tool', dict(tool='program')))
        if self.w_steps['confirm'].isChecked():
            steps.append(('confirm', dict(text='Продължи?')))
        steps.append(('output', dict(target=next(k for k, b in self.w_target.items() if b.isChecked()))))
        try:
            plan = self.app.plans.save(dict(name=name.strip(), type='auto'))
            self.app.automation.save(plan['id'], dict(enabled=False, flow=flows.chain(*steps)))
        except Exception as error:
            QMessageBox.warning(self, 'Нова автоматизация', str(error))
            return
        self.reload(plan['id'])
        self.set_view('flow')
