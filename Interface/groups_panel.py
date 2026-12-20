"""Groups (the former "projects"), in the right-hand panel: cards, tree, or a dashboard."""
from __future__ import annotations
from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QInputDialog, QLabel, QMenu, QMessageBox, QProgressBar, QPushButton,
                               QScrollArea, QStackedWidget, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)
from Interface import theme
from Interface.archive_panel import flat
from Interface.worker import background

VIEWS = [('cards', 'Карти'), ('tree', 'Дърво'), ('board', 'Табло')]


def hours(seconds):
    return f'{(seconds or 0) / 3600:.1f} ч'.replace('.', ',')


class GroupsPanel(QWidget):
    openFiles = Signal(list)  # archive ids

    def __init__(self, app, history, parent=None):
        super().__init__(parent)
        self.app, self.history = app, history
        self.view, self.selected, self.plans, self.progress = 'cards', None, [], {}
        top = QHBoxLayout()
        top.setContentsMargins(8, 6, 8, 4)
        title = QLabel('Групи')
        title.setObjectName('title')
        self.b_view = flat('☰ Преглед ▾')
        self.b_view.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(self)
        for key, label in VIEWS:
            a = menu.addAction(label, lambda k=key: self.set_view(k))
            a.setCheckable(True)
            a.setData(key)
        self.b_view.setMenu(menu)
        new = QPushButton('+ Нова група')
        new.setObjectName('accent')
        new.clicked.connect(self.new_group)
        top.addWidget(title, 1)
        from Interface.group_projects import open_project,resume_project
        project = QToolButton()
        project.setText('Проекти ▾')
        project.setPopupMode(QToolButton.InstantPopup)
        project_menu = QMenu(project)
        project_menu.addAction('Внеси проект…',lambda:open_project(self))
        project_menu.addAction('Прекъснати проекти…',lambda:resume_project(self))
        project_menu.addAction('Откажи прекъснат проект…',lambda:resume_project(self,discard=True))
        project.setMenu(project_menu)
        top.addWidget(project)
        from Interface.trash_dialog import show_trash
        bin_button = QPushButton('Кошче')
        bin_button.clicked.connect(lambda:show_trash(self))
        top.addWidget(bin_button)
        top.addWidget(self.b_view)
        top.addWidget(new)

        self.cards = QWidget()
        self.cards.setObjectName('groupcards')
        self.cards.setAttribute(Qt.WA_StyledBackground)
        self.cards.setStyleSheet('QWidget#groupcards{background:#252525}')
        self.cards_layout = QVBoxLayout(self.cards)
        self.cards_layout.setContentsMargins(8, 4, 8, 8)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.cards)
        scroll.setFrameShape(QFrame.NoFrame)
        from Interface.group_tree import GroupTree
        self.tree = GroupTree(self)
        self.tree.setHeaderLabels(['Група', 'Файлове'])
        self.board = QWidget()
        self.board_layout = QVBoxLayout(self.board)
        self.board_layout.setContentsMargins(10, 6, 10, 10)
        self.stack = QStackedWidget()
        for w in (scroll, self.tree, self.board):
            self.stack.addWidget(w)
        from Interface.group_page import GroupPage
        self.page = GroupPage(app, history)  # one group, opened in place (← back to the list)
        self.page.back.connect(self.leave)
        self.page.openFiles.connect(self.openFiles)
        self.page.changed.connect(self.refresh)
        self.outer = QStackedWidget()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        list_page = QWidget()
        list_lay = QVBoxLayout(list_page)
        list_lay.setContentsMargins(0, 0, 0, 0)
        list_lay.addLayout(top)
        list_lay.addWidget(self.stack, 1)
        self.outer.addWidget(list_page)
        self.outer.addWidget(self.page)
        from Interface.plugin_ui import events
        self._dirty = False
        self._update = QTimer(self,interval=400,singleShot=True,timeout=self._update_archive)
        events(app).archive_changed.connect(self._archive_changed)
        lay.addWidget(self.outer, 1)
        self.tree.itemDoubleClicked.connect(self._open_tree_item)
        self.set_view('cards')

    def _archive_changed(self):
        self._dirty = True
        if self.isVisible():
            self._update.start()

    def showEvent(self,event):
        super().showEvent(event)
        if self._dirty:
            self._update.start()

    def _update_archive(self):
        if not self.isVisible():
            return
        self._dirty = False
        if self.outer.currentWidget() is self.page:
            self.page.refresh_archive()
        else:
            self.refresh()

    def set_view(self, key):
        self.view = key
        for a in self.b_view.menu().actions():
            a.setChecked(a.data() == key)
        self.stack.setCurrentIndex([k for k, _ in VIEWS].index(key))
        self.refresh()

    def refresh(self):
        """Groups and their progress are read off the interface thread: while the archive is being
        listed the database is busy, and the window must not wait for it."""
        self._ticket = ticket = object()

        def work():
            plans = self.app.plans.list()['plans']
            return plans, {p['id']: p.get('progress') for p in plans}

        def done(result):
            if self._ticket is ticket:
                self.plans, self.progress = result
                if self.selected not in [p['id'] for p in self.plans]:
                    self.selected = self.plans[0]['id'] if self.plans else None
                getattr(self, '_' + self.view)()
        background(work, done, lambda error: done(([], {})))

    def _cards(self):
        while self.cards_layout.count():
            w = self.cards_layout.takeAt(0).widget()
            if w:
                w.deleteLater()
        if not self.plans:
            empty = QLabel('Още няма групи. Създай група и добави файлове от архива.')
            empty.setObjectName('muted')
            empty.setWordWrap(True)
            self.cards_layout.addWidget(empty)
        for plan in self.plans:
            card = QFrame()
            on = plan['id'] == self.selected
            card.setStyleSheet(f"QFrame{{background:#2a2a2a;border:1px solid {theme.ACCENT if on else theme.LINE};border-radius:8px}} QLabel{{border:none;background:transparent}}")
            col = QVBoxLayout(card)
            row = QHBoxLayout()
            name = QLabel(('🔒 ' if plan.get('locked') else '')+plan['name'])
            count = QLabel(f"{plan.get('files', 0)} файла")
            count.setObjectName('muted')
            row.addWidget(name, 1)
            row.addWidget(count)
            col.addLayout(row)
            meta = QLabel(f"{', '.join(plan.get('targets') or []) or '—'} · {hours(plan.get('exposure'))}")
            meta.setObjectName('muted')
            col.addWidget(meta)
            progress = self.progress.get(plan['id'])
            if progress is not None:
                bar = QProgressBar()
                bar.setValue(progress)
                bar.setTextVisible(False)
                bar.setFixedHeight(5)
                col.addWidget(bar)
            if on:
                enter = QPushButton('Отвори групата →')
                enter.clicked.connect(lambda _=False, i=plan['id']: self._open_plan(i))
                col.addWidget(enter)
            card.setToolTip('Двоен клик отваря групата')
            card.mousePressEvent = lambda e, i=plan['id']: self._select(i)
            card.mouseDoubleClickEvent = lambda e, i=plan['id']: self._open_plan(i)
            self.cards_layout.addWidget(card)
        self.cards_layout.addStretch(1)

    def _select(self, ident):
        self.selected = ident
        self.refresh()

    def _tree(self):
        self.tree.clear()
        for plan in self.plans:
            top = QTreeWidgetItem([('🔒 ' if plan.get('locked') else '')+plan['name'], str(plan.get('files', 0))])
            top.setData(0, Qt.UserRole, (plan['id'], None))
            nodes = {'':top}
            for group in self.app.plans.groups(plan['id']):
                child = QTreeWidgetItem([group['name'], str(group.get('count', ''))])
                child.setData(0, Qt.UserRole, (plan['id'], group['id']))
                nodes[group['parent']].addChild(child)
                nodes[group['id']] = child
            self.tree.addTopLevelItem(top)
            top.setExpanded(plan['id'] == self.selected)
        self.tree.resizeColumnToContents(1)

    def _board(self):
        while self.board_layout.count():
            item = self.board_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        if not self.plans:
            self.board_layout.addWidget(QLabel('Още няма групи.'))
            return
        choose = QComboBox()
        for p in self.plans:
            choose.addItem(p['name'], p['id'])
        choose.setCurrentIndex([p['id'] for p in self.plans].index(self.selected))
        choose.currentIndexChanged.connect(lambda i: self._select(self.plans[i]['id']))
        self.board_layout.addWidget(choose)
        plan = next(p for p in self.plans if p['id'] == self.selected)
        try:
            overview = self.app.plans._overview(plan['id'])['overview']
        except Exception as error:
            self.board_layout.addWidget(QLabel(str(error)))
            return
        tiles = QHBoxLayout()
        for label, value in (('Експозиция', hours(overview['exposure'])), ('Файлове', str(overview['files']))):
            tile = QFrame()
            tile.setStyleSheet(f'QFrame{{background:#2a2a2a;border:1px solid {theme.LINE};border-radius:8px}} QLabel{{border:none}}')
            col = QVBoxLayout(tile)
            small = QLabel(label)
            small.setObjectName('muted')
            big = QLabel(value)
            big.setStyleSheet('font-size:14pt')
            col.addWidget(small)
            col.addWidget(big)
            tiles.addWidget(tile)
        self.board_layout.addLayout(tiles)
        if not overview['goals']:
            note = QLabel('Няма цели по филтри.')
            note.setObjectName('muted')
            self.board_layout.addWidget(note)
        from Interface.group_page import goal_text
        for goal in overview['goals']:
            row = QHBoxLayout()
            row.addWidget(QLabel(goal['filter'] or 'Всички'), 1)
            done = QLabel(goal_text(goal))
            done.setObjectName('muted')
            row.addWidget(done)
            self.board_layout.addLayout(row)
            bar = QProgressBar()
            bar.setValue(goal['percent'])
            bar.setTextVisible(False)
            bar.setFixedHeight(5)
            self.board_layout.addWidget(bar)
        self.board_layout.addStretch(1)

    def _open_plan(self, ident, group=None):
        """Into the group: its overview, files, subgroups and transfer, in this panel."""
        self.selected = ident
        self.page.open(ident, group)
        self.outer.setCurrentWidget(self.page)

    def leave(self):
        self.outer.setCurrentIndex(0)
        self.refresh()

    def _open_tree_item(self, item, _):
        plan, group = item.data(0, Qt.UserRole)
        self._open_plan(plan, group)

    def new_group(self):
        """A new group: a starting template, its options, objects and goals; it opens right away."""
        from PySide6.QtWidgets import QDialog
        from Interface.group_page import GroupDialog
        d = GroupDialog(self.app, None, self)
        if d.exec() != QDialog.Accepted:
            return
        self._open_plan(d.result_plan['id'])
        self.refresh()
