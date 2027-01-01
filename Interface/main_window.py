"""The main window of Astro Archive Beta 2: top bar, work area, right-hand panel, status."""
from __future__ import annotations
import importlib
import threading
from pathlib import Path
from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QThreadPool, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter
from PySide6.QtWidgets import QHBoxLayout, QMainWindow, QMessageBox, QStatusBar, QVBoxLayout, QWidget
from Backend.Foundation.branding import APP_NAME, APP_VERSION
from Interface import theme
from Interface.archive_list import DropSign, files_text
from Interface.archive_panel import ArchivePanel
from Interface.automation import AutomationManager, AutomationMenu
from Interface.rail import status_button
from Interface.side_dock import SideDock
from Interface.startup import GRIP, PLACES, Later, fitted, last_place
from Interface.top_bar import TOOLS, TopBar
from Interface.worker import background, frame_path, glance
from Interface.workspace import Shelf, Workspace

ASSETS = Path(__file__).with_name('assets')


class DragLine(QWidget):
    """The 1 px line between the work area and the right-hand panel. Dragging it sets how wide
    the panel is; it is 5 px wide so the mouse can catch it, but only the middle line shows."""
    def __init__(self, side):
        super().__init__()
        self.side, self.start = side, None
        self.setFixedWidth(5)
        self.setCursor(Qt.SplitHCursor)
        self.setToolTip('Влачи, за да смениш ширината на панела')

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(0, 0, 2, self.height(), theme.work())
        p.fillRect(3, 0, 2, self.height(), QColor(theme.PANEL))
        p.fillRect(2, 0, 1, self.height(), QColor(theme.DIVIDER))

    def mousePressEvent(self, event):
        if self.side.open_key:
            self.start = (event.globalPosition().x(), self.side.width())

    def mouseMoveEvent(self, event):
        if self.start:
            x, width = self.start
            self.side.set_width(width + x - event.globalPosition().x(), self.window().width() - 320)

    def mouseReleaseEvent(self, event):
        self.start = None


class MainWindow(QMainWindow):
    def __init__(self, app, history):
        super().__init__()
        self.app, self.history = app, history
        self.setWindowTitle(f'{APP_NAME} · {APP_VERSION}')
        self.setWindowIcon(QIcon(str(ASSETS / 'logo.ico')))
        # No system frame: the top bar is the title bar (as in Siril), and the work area can be
        # 90 % opaque so the desktop behind it shows faintly (Windows needs a frameless window for that).
        self.setWindowFlag(Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setContentsMargins(GRIP, GRIP, GRIP, GRIP)  # a thin border that is almost invisible but takes the mouse
        self.setMouseTracking(True)
        self.sync = None  # links the image windows; made with the first of them
        self.archive = ArchivePanel(app, history)
        self.setAcceptDrops(True)
        self.sign = DropSign(self)
        self.groups = Later(self._make_groups)  # built when its tab is first opened
        self.side = SideDock(self.archive, self.groups)
        self.workspace = Workspace()
        self.shelf = Shelf(self.workspace)
        self.automation_menu = AutomationMenu(app, self)
        self.top = TopBar(app, self.automation_menu)
        self.tools = {}  # name, or (plugin, contribution) → the tool in its window, one each
        self.manager = None
        self.compact = False  # reduced mode: only the archive, like Explorer
        self.was_maximized = False
        self._place()

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self.workspace, 1)
        self.drag_line = DragLine(self.side)
        body.addWidget(self.drag_line)
        body.addWidget(self.side)
        root = QWidget()
        root.setObjectName('root')
        lay = QVBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.top)
        lay.addLayout(body, 1)
        self.setCentralWidget(root)
        self.status = QStatusBar()
        self.setStatusBar(self.status)
        self.status.setStyleSheet('QStatusBar::item{border:none}')
        self.tasks = status_button('history')
        self.tasks.clicked.connect(self._task_menu)
        for inner in (root, self.status):  # the resize cursor is inherited, so it is cleared on the way in
            inner.installEventFilter(self)
        self.status.addPermanentWidget(self.shelf)
        self.protection_button = status_button('good')
        self.protection_button.clicked.connect(lambda: self.settings('protection'))
        self.status.addPermanentWidget(self.protection_button)
        self.protection_timer = QTimer(self)
        self.protection_timer.timeout.connect(self._protection_status)
        self.protection_timer.start(3000)
        self._protection_status()
        self.status.addPermanentWidget(self.tasks)
        from Interface.notifications import Notifications
        self.notifications = Notifications(self,app.events)
        self.status.addPermanentWidget(self.notifications.button)
        from Interface.plugin_ui import events
        events(app).activity.connect(self._task_status)
        events(app).notices.connect(self.notifications.refresh)
        self._task_status()

        self.top.back.connect(lambda: self._history_step(-1))
        self.top.forward.connect(lambda: self._history_step(1))
        self.top.navigate.connect(self.archive.navigate)
        self.top.action_step.connect(lambda d: self._step(self.history.undo if d<0 else self.history.redo))
        from PySide6.QtGui import QShortcut, QKeySequence
        QShortcut(QKeySequence('Alt+Left'), self, activated=lambda: self.archive.navigate(-1))
        QShortcut(QKeySequence('Alt+Right'), self, activated=lambda: self.archive.navigate(1))
        for key, action in (('F5', self.refresh_archive), ('Ctrl+Z', lambda: self._step(self.history.undo)), ('Ctrl+Y', lambda: self._step(self.history.redo))):
            self.archive.shortcut(self.archive, (key,), action)
        self.top.refresh.connect(self.refresh_archive)
        self.top.panel.connect(lambda: self.side.slide(False) if self.side.open_key else self.side.show_tab('archive'))
        self.top.mode.connect(lambda: self.set_compact(not self.compact))
        self.top.minimize.connect(self.showMinimized)
        self.top.maximize.connect(lambda: self.showNormal() if self.isMaximized() else self.showMaximized())
        self.top.close_window.connect(self.close)
        self.top.tool.connect(self.open_tool)
        self.top.plugin_tool.connect(self.open_plugin_tool)
        self.top.settings.connect(self.settings)
        self.side.shown.connect(self.top.set_panel)
        self.side.shown.connect(lambda key: self.set_compact(False) if key not in ('archive', '') else None)  # e.g. a plugin opens Groups
        self.history.listeners.append(self.top.set_history)
        self.top.set_history(self.history.state())
        self.archive.openFrame.connect(self.open_frame)
        self.arriving = QThreadPool(self, maxThreadCount=4)  # whole frames from another computer, apart from the quick work
        self.archive.selectionChanged.connect(self._tool_files)
        self.archive.openAnalysis.connect(self.open_analysis)
        self.archive.openLink.connect(self.open_link)
        self.archive.toolRequested.connect(self.open_tool)
        self.selected_ids = []
        self.archive.selectionChanged.connect(lambda ids: self.status.showMessage(f'Избрани: {len(ids)}'))
        self.automation_menu.openManager.connect(self.open_manager)
        self.side.show_tab('archive')  # the archive is always shown at start
        from Interface import updater
        QTimer.singleShot(5000, updater.check)  # a new version is offered after start
        from Interface.plugin_ui import PluginPlaces
        self.places = PluginPlaces(self)  # the plugins' tabs, chips, strips and picture buttons
        self.top.path.setText(self._archive_path())
        self.set_compact(self.side.store.value('compact', False, bool))  # the mode it was closed in

    def dragEnterEvent(self, event):
        """Files held over the window: accepted where they can go, with a frame round that place and words under the mouse."""
        self.dragMoveEvent(event)

    def dragMoveEvent(self, event):
        from Interface.import_dialog import accept_frame_drop
        archive, pos = self.archive, event.position().toPoint()
        work = self.workspace.isVisible() and QRect(self.workspace.mapTo(self, QPoint(0, 0)), self.workspace.size()).contains(pos)
        if archive.dragged:  # the archive's own files: opened in the work area, never imported again
            if work and any(e['kind'] != 'folder' for e in archive.dragged):
                event.setDropAction(Qt.CopyAction)
                event.accept()
                archive.say('↗ Отвори в работното поле')
                self.sign.over(self.workspace)
            else:
                archive.say('')
                self.sign.hide()
                event.setAccepted(event.type() == QEvent.DragEnter)
        else:
            if event.type() == QEvent.DragEnter:  # read once: there may be thousands
                self.coming = accept_frame_drop(event)
            if not self.coming:
                return event.ignore()
            event.setDropAction(Qt.CopyAction)
            event.accept()
            name = next((a['name'] for a in archive.archives() if a['id'] == archive.archive), '')
            self.sign.over(self.workspace if work else archive.stack, f'→ Внеси {files_text(self.coming)} в „{name}“', pos)

    def dragLeaveEvent(self, event):
        self.sign.hide()
        if self.archive.dragged:
            self.archive.say('+ Копирай · оригиналът остава в архива')

    def dropEvent(self, event):
        from Interface.import_dialog import accept_frame_drop
        self.sign.hide()
        if files := [e for e in self.archive.dragged if e['kind'] != 'folder'][:12]:
            event.accept()
            QTimer.singleShot(0, self, lambda: [self.archive.activate(e, builtin=True) for e in files])
        elif not self.archive.dragged and (paths := accept_frame_drop(event)):
            QTimer.singleShot(0, self, lambda: self.archive.import_files(paths))

    # Full and reduced mode: the same window and archive, with the other parts shown or hidden.
    def _place(self):
        """Put the window where this mode was last used, with the size it had there."""
        key, size = PLACES[self.compact]
        if self.isVisible() and self.side.store.value(key) is None:  # first time in this mode: the right edge stays, so the button remains under the mouse
            rect = fitted(QRect(QPoint(self.geometry().right() + 1 - size.width(), self.y()), size), self.screen())
        else:
            rect = last_place(self.side.store, self.compact, self.screen())
        self.setGeometry(rect)

    def _make_groups(self):
        from Interface.groups_panel import GroupsPanel
        panel = GroupsPanel(self.app, self.history)
        panel.openFiles.connect(self.open_files)
        return panel

    def _keep_mode(self):
        if self.isVisible():
            rect = self.normalGeometry() if self.isMaximized() or self.isMinimized() else self.geometry()
            self.side.store.setValue('compactRect' if self.compact else 'fullRect', rect)
            self.side.store.setValue('compact', self.compact)

    def set_compact(self, on):
        if on == self.compact:
            return
        self._keep_mode()
        maximized = self.isMaximized()
        if maximized:
            self.showNormal()
        if on:
            self.was_maximized = maximized
            self.side.show_tab('archive')
        self.compact = self.side.fills = on
        side, top = self.side, self.top
        side.anim.stop()
        side.setMinimumWidth(0 if on else side.open_width)
        side.setMaximumWidth(16777215 if on else side.open_width)  # Qt's "no limit"
        for part in (self.workspace, self.shelf, self.drag_line, side.tabs, top.b_tools, top.b_plugins, top.b_auto, top.b_archive):
            part.setVisible(not on)
        top.set_mode(on)
        top.path.setMinimumWidth(100 if on else 0)  # a long archive path must not keep the small window wide
        for layout in (top.layout(), side.layout(), self.centralWidget().layout(), self.layout()):
            layout.activate()  # forget the hidden parts' width, or the window could not become smaller
        self._place()
        if self.isVisible() and not on and self.was_maximized:
            self.showMaximized()

    def _task_status(self):
        state = self.app.jobs.snapshot()
        pending = len(self.app.jobs.pending)
        if state['state'] == 'idle':
            self.tasks.setText(f'Прекъснати задачи: {pending}' if pending else 'Задачи: няма')
            self.tasks.setToolTip('Натисни за преглед и възстановяване' if pending else '')
            return
        text = f"Активни: {state['active']} · Чакащи: {state['waiting']}"
        if pending:
            text += f' · Прекъснати: {pending}'
        if state['paused']:
            text += f" · На пауза: {state['paused']}"
        self.tasks.setText(text)
        self.tasks.setToolTip(f"Натисни за управление на задачите\nРазпределени нишки: {state['workers']}\nБюджет за памет: {state['memoryMb']} MiB")

    def _recover_task(self, ident, discard=False):
        import sqlite3
        try:
            if discard:
                if QMessageBox.question(self,'Премахване от списъка',
                        'Да премахна ли само записа за задачата? Файловете ще останат непроменени.',
                        QMessageBox.Yes | QMessageBox.No,QMessageBox.No) == QMessageBox.Yes:
                    self.app.jobs.forget(ident)
            else:
                self.app.recover_task(ident)
        except (ValueError,RuntimeError,OSError,sqlite3.Error) as error:
            QMessageBox.warning(self,'Възстановяване',str(error))
        self._task_status()

    def _task_menu(self):
        from PySide6.QtWidgets import QMenu
        jobs = self.app.jobs
        with jobs.lock:
            tasks = [t.copy() for t in jobs.tasks.values() if t['state'] == 'running']
            pending = list(jobs.pending.items())
        if not tasks and not pending:
            return
        menu = QMenu(self)
        for ident,(title,kind,data) in pending:
            detail = 'Ръчна проверка'
            if kind in (1,2):
                detail = ('Пълна проверка' if kind==2 else 'Индекс') + ' · ' + data['archive']
            elif kind==3:
                detail = f"Кадри: {len(data['ids'])}"
            menu.addSection(f'Прекъсната · {title} · {detail}'.replace('&','&&'))
            if kind:
                action = menu.addAction('Продължи със запазените резултати')
                action.triggered.connect(lambda _,i=ident:self._recover_task(i))
            action = menu.addAction('Премахни от списъка')
            action.triggered.connect(lambda _,i=ident:self._recover_task(i,True))
        for task in tasks:
            ident = task['id']
            requested = task['pauseRequested']
            state = 'На пауза' if task['paused'] else 'Изчаква пауза' if requested else task['phase']
            label = f"{task['title']} · {state}"
            if 'disk' in task:
                depth = task.get('diskQueue')
                label += f" · {task['disk']} · опашка {depth if depth is not None else 'недостъпна'}"
            menu.addSection(label.replace('&', '&&'))
            action = menu.addAction('Продължи' if requested else 'Пауза')
            action.triggered.connect(lambda _, i=ident, pause=not requested: jobs.pause(i, pause))
        menu.exec(self.tasks.mapToGlobal(self.tasks.rect().topLeft()))
        menu.deleteLater()

    # Resizing from the edges, since the window has no system frame.
    def _edges(self, pos):
        if self.isMaximized():
            return Qt.Edge(0)
        r, edges = self.rect(), Qt.Edge(0)
        if pos.x() < GRIP:
            edges |= Qt.LeftEdge
        elif pos.x() >= r.width() - GRIP:
            edges |= Qt.RightEdge
        if pos.y() < GRIP:
            edges |= Qt.TopEdge
        elif pos.y() >= r.height() - GRIP:
            edges |= Qt.BottomEdge
        return edges

    def mouseMoveEvent(self, event):
        e = self._edges(event.position().toPoint())
        side, end = bool(e & (Qt.LeftEdge | Qt.RightEdge)), bool(e & (Qt.TopEdge | Qt.BottomEdge))
        if side and end:
            main = bool(e & Qt.LeftEdge) == bool(e & Qt.TopEdge)
            self.setCursor(Qt.SizeFDiagCursor if main else Qt.SizeBDiagCursor)
        elif side or end:
            self.setCursor(Qt.SizeHorCursor if side else Qt.SizeVerCursor)
        else:
            self.unsetCursor()

    def mousePressEvent(self, event):
        e = self._edges(event.position().toPoint())
        if event.button() == Qt.LeftButton and e and self.windowHandle():
            self.windowHandle().startSystemResize(e)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Enter:
            self.unsetCursor()
        return super().eventFilter(watched, event)

    def paintEvent(self, event):
        # Windows lets clicks through fully clear pixels, so the border gets the faintest fill.
        QPainter(self).fillRect(self.rect(), QColor(0, 0, 0, 1))

    def changeEvent(self, event):
        if event.type() == QEvent.WindowStateChange:
            m = 0 if self.isMaximized() else GRIP
            self.setContentsMargins(m, m, m, m)
        super().changeEvent(event)

    def _archive_path(self):
        archive = next((a for a in self.app.settings.value.get('archives', []) if a['id'] == self.archive.archive), None)
        return archive.get('path', '') if archive else ''

    def _history_step(self, delta):
        if self.top.folder_mode:
            self.archive.navigate(delta)
        else:
            self._step(self.history.undo if delta < 0 else self.history.redo)

    def _step(self, action):
        try:
            name = action()
        except Exception as error:
            QMessageBox.warning(self, 'История', str(error))
            return
        if name:
            self.status.showMessage(name, 4000)

    def refresh_archive(self):
        self.status.showMessage('Обновяване на архива…')
        try:
            if self.archive.archive:
                self.app.call('archive.summary.refresh', dict(archiveId=self.archive.archive))
        except Exception:
            pass
        self.archive.load()
        if self.groups.part:
            self.groups.part.refresh()
        self.status.showMessage('Архивът е обновен.', 3000)

    def open_frame(self, ident, title, deletable=True, lines=()):
        """A frame of an archive in a window. Of one on another computer a small copy is shown first."""
        try:
            path, small = self._first(ident)
        except (OSError, ValueError) as error:  # gone, or the other computer does not answer
            QMessageBox.warning(self, title, str(error))
            return None
        shown, stop = [], threading.Event()
        if small:
            self._follow(ident, shown, stop)  # now: the line does not wait for the window to be made
        content = self.open_image(path, title, deletable, lines, small)
        if content is None:
            stop.set()
            return None
        shown.append(content)
        content.destroyed.connect(lambda *_: stop.set())
        return content

    def _first(self, ident):
        """What can be shown of a frame now: (its path, None), or (where it will be, its small copy) while it is on its way."""
        small = glance(self.app.catalog, ident)
        return (self.app.catalog.place(ident) if small else frame_path(self.app.catalog, ident)), small

    def _follow(self, ident, shown, stop, then=None):
        """Bring the file whose small copy is in the window ``shown`` holds, and show it there, unless ``stop`` is set."""
        def here(path):
            if stop.is_set() or not shown:
                return
            try:
                shown[0].come(path)
            except Exception as error:
                failed(f'Файлът не се отвори: {error}')
                return
            if then:
                then()
        def failed(error):
            if shown and not stop.is_set():
                shown[0].not_coming()
                QMessageBox.warning(self, shown[0].title, error)
        background(lambda: self.app.catalog.path(ident, stop), here, failed, self.arriving)

    def open_image(self, path, title, deletable=True, lines=(), glance=None):
        """An image in the work area. One from the archive can be sent to the trash from its rail."""
        from Interface.image_window import ImageSync, ImageWindow
        self.sync = self.sync or ImageSync()
        try:
            content = ImageWindow(path, title, self.sync, glance=glance)
        except Exception as error:
            QMessageBox.warning(self, title, f'Файлът не се отвори: {error}')
            return None
        if lines:
            content.set_lines(lines)
        if deletable:
            content.b_trash.show()
            content.deleteRequested.connect(lambda: self.delete_image(content))
        content.plugin_app = self.app
        try:  # the archive frame shown, when it was opened from the archive (the plugin is told which one)
            ids = [i for i in self.archive.chosen_ids() if str(self.app.catalog.place(i)) == str(path)][:1]
        except Exception:
            ids = []
        self.places.decorate(content, ids)  # the plugins' picture tools in its rail
        tall = content.header.sizeHint().height() + content.side.sizeHint().height() + 2  # all buttons with their words, when there is room
        self._add(content, title, 582, max(380, min(tall, self.workspace.viewport().height() - 20))).destroyed.connect(lambda *_: self.sync.forget(content))
        return content

    def _add(self, content, title, width, height):
        """A picture or a tool in its own window of the work area, with its own slim top row."""
        from Interface.frame import frameless
        self.set_compact(False)  # pictures and tools need the work area
        window = self.workspace.addSubWindow(content)
        window.setWindowTitle(title)
        window.setAttribute(Qt.WA_DeleteOnClose)
        window.resize(width, height)
        frameless(window, content.header)
        content.header.minimize.connect(self.shelf.refresh)
        window.destroyed.connect(lambda *_: QTimer.singleShot(0, self.shelf, self.shelf.refresh))
        self.workspace.setActiveSubWindow(window)
        return window

    def delete_image(self, content):
        """The image's file goes to the archive's trash; "Назад" brings it back."""
        archive = self.archive.archive
        try:
            relative = content.path.resolve().relative_to(self.app.catalog.root(archive).resolve()).as_posix()
        except Exception:
            QMessageBox.warning(self, 'Изтрий', 'Файлът не е в отворения архив; изтрий го от неговия архив.')
            return
        if QMessageBox.question(self, 'Изтрий', f'Да се премести ли „{content.path.name}“ в кошчето? Може да се върне с „Назад“.') != QMessageBox.Yes:
            return
        def trash():
            return self.app.wait_task(self.app.call('archive.entries.delete', dict(archiveId=archive, relativePath=relative, confirmed=True)))
        try:
            entries = trash().get('trashed', [])
        except Exception as error:
            QMessageBox.warning(self, 'Изтрий', str(error))
            return
        def identity():
            path = self.app.catalog.root(archive) / relative
            stat = path.stat()
            return (stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns)
        state = dict(entries=entries)
        def undo():
            while state['entries']:
                self.app.catalog.restore(state['entries'][-1])
                state['entries'].pop()
            state['restored'] = identity()
        def redo():
            if identity() != state['restored']:
                raise ValueError('Възстановеният файл е сменен или редактиран. Провери го преди изтриване.')
            state['entries'] = trash().get('trashed', [])
        if entries:
            self.archive.record(f'в кошчето: {content.path.name}', undo, redo)
        content.parentWidget().close()
        self.archive.load()
        self.status.showMessage(f'„{content.path.name}“ е в кошчето.', 4000)

    # The tools and their frames
    def open_tool(self, name):
        """Open (or bring forward) a tool in the work area."""
        def make():
            module, cls, height = TOOLS[name]
            cls = getattr(importlib.import_module('Interface.' + module), cls)
            from Interface.side_tool import SideTool
            if issubclass(cls, SideTool):
                tool = cls(self.app, self.history)
                tool.host = self
                return tool, name, height
            if name != 'Качество на кадрите':
                return cls(self.app), name, height
            tool = cls(self.app, self.history)
            tool.openFrames.connect(lambda ids, current, label: self.open_frames(tool, ids, current, label))
            return tool, name, height
        self._tool(name, make)

    def open_plugin_tool(self, plugin_id, contribution_id):
        """A plugin's tool as a window in the work area (variant 1)."""
        def make():
            from Interface.plugin_ui import PluginTool
            tool = PluginTool(self.app, plugin_id, contribution_id)
            return tool, tool.title, 560
        self._tool((plugin_id, contribution_id), make)

    def _tool(self, key, make):
        self.set_compact(False)
        if key not in self.tools:
            try:
                tool, title, height = make()
            except Exception as error:
                QMessageBox.warning(self, 'Инструмент', str(error))
                return
            tool.status.connect(lambda text: self.status.showMessage(text, 6000))
            width = getattr(tool, 'WIDTH', getattr(tool, 'NARROW', 250) + 12)  # 12: the window's border
            if hasattr(tool, 'WIDTH'):  # a wide tool opens as big as the work area allows
                room = self.workspace.viewport().size()
                width, height = max(600, min(width, room.width() - 24)), max(400, min(height, room.height() - 20))
            self._add(tool, title, width, height).destroyed.connect(lambda *_: self.tools.pop(key, None))
            self.tools[key] = tool
            tool.set_files(self.selected_ids)
        window, area = self.tools[key].parentWidget(), self.workspace.viewport()
        window.move(max(0, min(window.x(), area.width() - window.width())), max(0, min(window.y(), area.height() - window.height())))  # its buttons are never out of sight
        self.shelf.open(window)

    def _tool_files(self, ids):
        self.selected_ids = list(ids)
        for tool in self.tools.values():
            tool.set_files(ids)

    def quick_view(self, source):
        """The frames of a tool in the quick view; from now on a frame chosen in one is shown in the other.
        Opened by this, the two stand side by side."""
        name = 'Бърз преглед'
        fresh = name not in self.tools
        self.open_tool(name)
        tool, holder = self.tools.get(name), source
        if tool is None:
            return
        while holder not in self.tools.values() and holder.parentWidget() is not None:
            holder = holder.parentWidget()  # the table of a plugin's window
        def place():
            area = self.workspace.viewport().size()
            if area.width() < 900:
                return
            half = int(area.width() * .53)
            for content, left, width in ((holder, 0, half), (tool, half, area.width() - half)):
                window = content.parentWidget()
                window.filled = None
                window.setGeometry(left, 0, width, area.height())
        if fresh and self.workspace.viewport().width() < 1100 and self.side.open_key and not self.side.fills:
            self.side.anim.finished.connect(place, Qt.SingleShotConnection)  # the archive makes room; „Архив“ brings it back
            self.side.slide(False)
        elif fresh:
            place()
        tool.link(source)

    def _frame_path(self, source, ident):
        row = source.row(ident) or {}
        try:
            return *self._first(ident), row
        except Exception:
            return row.get('path') or '', None, row

    def open_frames(self, source, ids, current, label):
        """Frames from the quality tool (or a saved analysis) in one window that steps through them."""
        at = ids.index(current) if current in ids else 0
        shown, stop = [], threading.Event()
        def come(i, small):
            """The file of a small copy, and then the next frames of the other computer, while this one is looked at."""
            now = stop
            near = [ids[j] for j in (i + 1, i + 2, i - 1) if 0 <= j < len(ids)]
            background(lambda: self.app.catalog.look_ahead(near, now))  # a step shows one of them at once
            ahead = lambda: background(lambda: self.app.catalog.bring(ids[i + 1:i + 4], now))
            if small:
                self._follow(ids[i], shown, now, ahead)
            else:
                ahead()
        path, small, row = self._frame_path(source, ids[at])
        come(at, small)
        content = self.open_image(path, row.get('name') or Path(path).name, deletable=False, lines=self._lines(row), glance=small)
        if content is None:
            stop.set()
            return
        shown.append(content)
        from Interface.image_window import FrameBar
        decisions = hasattr(source, 'decide')
        bar = FrameBar(label, len(ids), decisions)
        bar.show_at(at)
        content.set_bar(bar)
        def show(i):
            nonlocal stop
            stop.set()  # the line is for the frame looked at now
            stop = threading.Event()
            p, small, r = self._frame_path(source, ids[i])
            try:
                content.show_file(p, r.get('name') or Path(p).name, self._lines(r), small)
            except Exception as error:
                QMessageBox.warning(self, 'Кадър', f'Файлът не се отвори: {error}')
                return
            source.mark(ids[i])
            come(i, small)
        def decide(decision):
            source.decide(decision, [ids[bar.at]])
            content.set_lines(self._lines(source.row(ids[bar.at]) or {}))
            if bar.at < len(ids) - 1:
                bar.go(bar.at + 1)
        bar.step.connect(show)
        bar.decide.connect(decide)
        source.mark(ids[at])
        def closed(*_):
            stop.set()
            try:
                source.mark(None)
            except RuntimeError:  # the tool was closed first
                pass
        content.parentWidget().destroyed.connect(closed)

    @staticmethod
    def _lines(row):
        from Interface.quality_tool import lines_for
        return lines_for(row) if row else []

    def open_analysis(self, path):
        from Backend.Analysis import saved
        coverage = saved.coverage_map(path)
        if coverage is not None:  # a saved coverage opens as its map
            if not coverage.is_file():
                QMessageBox.warning(self, 'Запазено покритие', 'Картата на покритието липсва в папка „Карти“.')
                return
            self.open_image(str(coverage), coverage.stem, deletable=False)
            return
        from Interface.quality_tool import SavedAnalysis
        try:
            view = SavedAnalysis(path)
        except Exception as error:
            QMessageBox.warning(self, 'Запазен анализ', str(error))
            return
        view.openFrames.connect(lambda ids, current, label: self.open_frames(view, ids, current, label))
        self._add(view, Path(path).stem, 860, 520)

    def open_link(self, path):
        """A frame inside a saved analysis: the original file, with its data from the analysis."""
        from Backend.Analysis import saved
        target, row, analysis = saved.for_link(path)
        if not target or not target.exists():
            QMessageBox.warning(self, 'Връзка', 'Оригиналният кадър не е намерен. Може да е преместен или изтрит.')
            return
        content = self.open_image(str(target), target.name, deletable=False, lines=self._lines(row))
        if content and analysis:
            from Interface.image_window import ButtonBar
            content.set_bar(ButtonBar('Покажи в диаграмата', 'Отвори анализа и отбележи кадъра на диаграмата', lambda: self._show_in_chart(path, row)))

    def _show_in_chart(self, link, row):
        from Backend.Analysis import saved
        from Interface.quality_tool import SavedAnalysis
        document = saved.analysis_for_link(link)  # Данни/<name>.json beside Кадри/<name>/
        if not document:
            QMessageBox.information(self, 'Връзка', 'Анализът на тази връзка не е намерен.')
            return
        self.open_analysis(str(document))
        view = self.workspace.activeSubWindow().widget() if self.workspace.activeSubWindow() else None
        if isinstance(view, SavedAnalysis) and row:
            view.mark(row['id'])

    def open_files(self, ids):
        for ident in ids[:8]:  # a group may hold many files; the first few open
            if self.open_frame(ident, Path(self.app.catalog.record(ident)['relative']).name) is None:
                return
        if len(ids) > 8:
            self.status.showMessage(f'Отворени са първите 8 от {len(ids)} файла.', 5000)

    def open_manager(self, plan):
        if self.manager is None:
            self.manager = AutomationManager(self.app, self)
        self.manager.reload(plan)
        self.manager.show()
        self.manager.raise_()

    def _protection_status(self):
        from Interface.protection import status
        text, tip = status(self.app.protection)
        button = self.protection_button
        if button.text() != text or button.toolTip() != tip:
            button.setText(text)
            button.setToolTip(tip)

    def settings(self, key):
        """☰: the settings window (one, outside the work area) at the chosen section."""
        if key == 'import':
            self.archive.watch_folders()
            return
        from Interface.settings_window import SettingsWindow
        if getattr(self, 'settings_window', None) is None:
            self.settings_window = SettingsWindow(self.app, self.archive, self)
            self.settings_window.saved.connect(self.apply_settings)
            self.settings_window.restart_requested.connect(self.request_restart)
            self.settings_window.finished.connect(lambda *_: setattr(self, 'settings_window', None))
        self.settings_window.show_section(key)
        self.settings_window.show()
        self.settings_window.raise_()
        self.settings_window.activateWindow()

    def apply_settings(self):
        """What the saved settings change at once in the open window (the themes come with their own step)."""
        self.archive.apply_columns()
        from Interface import themer
        preferences = self.app.settings.value.get('preferences') or {}
        themer.apply(preferences)
        self.workspace.set_background(self.app.settings.value.get('backgroundDataUrl'))
        self.top.path.setText(self._archive_path())
        self.archive.refresh() if hasattr(self.archive, 'refresh') else None

    prepare_exit = None
    _restarting = False
    _exiting = False

    def request_restart(self):
        self._restarting = True
        try:
            self.close()
        finally:
            self._restarting = False

    def closeEvent(self, event):
        if self.prepare_exit and not self._exiting:
            if self.app.protection.lock.locked():
                answer = QMessageBox.question(self, 'Защита на данните',
                    'Има незавършена задача за защита. Да я прекъсна ли и да затворя програмата?',
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                if answer != QMessageBox.Yes:
                    event.ignore()
                    return
            try:
                if self.prepare_exit(self._restarting) is False:
                    event.ignore()
                    return
            except (ValueError, RuntimeError) as error:
                event.ignore()
                QMessageBox.information(self, 'Astro Archive', str(error))
                return
            self._exiting = True
            from PySide6.QtWidgets import QApplication
            QApplication.instance().exit(0)
        self._keep_mode()
        super().closeEvent(event)
