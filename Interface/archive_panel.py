"""The archive as a Windows Explorer, in the right-hand panel.

Tabs, the way back and the path, then the command bar of quiet signs: create, import | cut, copy, paste, rename,
to group, trash | sort (with groups), view (columns, list, rows with a picture, album, tree and preview pane).
The folder levels come from the archive structure (Backend/Archive/structure.py), as in Beta 1.x; what each kind
of folder shows is in LEVELS, and what a file, an object or a night is, in Backend/Archive/kinds.py.
"""
from __future__ import annotations
import base64
import datetime as dt
import threading
import uuid
from pathlib import Path
from PySide6.QtCore import QEvent, QItemSelection, QItemSelectionModel, QMimeData, QPoint, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QCursor, QDrag, QGuiApplication, QIcon, QImage, QPalette, QPixmap, QShortcut, QTransform
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QSizePolicy, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu,
                               QMessageBox, QProgressBar, QSplitter, QStackedWidget, QTabBar, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)
from Interface import archive_signs as signs, calibration_view, icons, theme
from Interface.archive_list import (ALBUM, ASKED, COLUMNS, EXTRA, LEVELS, NUMBERS, PICTURE, PLACE, SIZES, TITLES, VIEWS, WORDS, Preview, Rows, drag_picture,
                                    exposure_text, modified, natural, shown, size_text, toggled)
from Interface.archive_path import Path as Crumbs
from Interface.rail import plain, quiet
from Interface.startup import Bars
from Interface.translate import tr
from Interface.worker import background, frame_path, settle
from Backend.Archive import calibration, kinds
from Backend.Archive.foreign import is_foreign

CLIP = 'application/x-astro-archive-clip'  # marks what was copied here on the Windows clipboard
KEYS = dict(huge=1, large=2, medium=3, list=5, details=6, rows=8)  # Ctrl+Shift+number, as in Explorer
GROUPS = ('name', 'type', 'night', 'where', 'filter', 'exposure', 'judged', 'size', 'modified')
FOUND_LIMIT = 200  # rows shown from a search in the whole archive (the footer says how many there are)


def flat(icon, tip, text=''):
    """A command of the bar: a sign, for the two that open a menu of actions with its word."""
    b = quiet(QToolButton(), icon, text) if text else plain(QToolButton(), icon)
    b.setToolTip(tip)
    return b


def line(vertical=False, stretch=False):
    """A thin divider, as Explorer draws between its parts (upright ones 20 px, or full height)."""
    f = QFrame()
    f.setObjectName('divider')
    if vertical:
        f.setFixedWidth(1)
        if not stretch:
            f.setFixedHeight(20)
    else:
        f.setFixedHeight(1)
    return f


ASSETS = Path(__file__).with_name('assets').as_posix()


def compact_tree(tree):
    """Compact tree with thin guide lines per level (chosen variant 3): indent 10, rows 20, icons 14."""
    tree.setIndentation(10)
    tree.setIconSize(QSize(14, 14))
    tree.setStyleSheet(f"""
        QTreeView::item {{ height: 20px; padding: 0; }}
        QTreeView::branch {{ background: transparent; border-image: none; image: none; }}
        QTreeView::branch:has-siblings:!adjoins-item {{ border-image: url({ASSETS}/tree-vline.svg) 0; }}
        QTreeView::branch:has-siblings:adjoins-item:!has-children {{ border-image: url({ASSETS}/tree-vline.svg) 0; }}
        QTreeView::branch:!has-siblings:adjoins-item:!has-children {{ border-image: url({ASSETS}/tree-end.svg) 0; }}
        QTreeView::branch:has-children:closed {{ image: url({ASSETS}/tree-closed.svg); }}
        QTreeView::branch:has-children:open {{ image: url({ASSETS}/tree-open.svg); }}
    """)


class ArchivePanel(QWidget):
    openFrame = Signal(str, str)       # id, title
    openAnalysis = Signal(str)         # a saved quality analysis (.json)
    openLink = Signal(str)             # a link to a frame inside a saved analysis
    selectionChanged = Signal(list)    # archive file ids of the chosen files
    working = Signal()                 # a task of the archive has begun (told from its own thread)
    toolRequested = Signal(str)        # a tool asked for from the right-click menu (it gets the chosen files)

    def __init__(self, app, history, parent=None):
        super().__init__(parent)
        self.app, self.history = app, history
        self.archive, self.relative = None, ''
        self.joint, self.joined, self.computers = app.catalog.joint, False, {}  # archives shown as one (Backend/Archive/joint.py); whether the open one is; whose each is
        self.parts = []  # those of them the list was read from
        self.entries, self.decisions = [], {}
        self.rows = []  # the entries shown, in their order; an item holds its number here (Qt copies a whole dict at every read)
        self.found, self.found_total, self._looking = [], 0, None  # what the search found in the whole archive
        self.sort, self.ascending, self.view, self.tree_on = 'name', True, 'details', True
        self.group, self.closed = None, set()  # grouped by; the closed groups
        self.here, self.level = 'files', None  # what the open folder holds, and what the list has columns for (a key of LEVELS)
        self.sums, self.facts, self.stacks = {}, {}, {}  # the totals of the open folder, what is known of its folders, the last stack of each object
        self.inside = None  # {night's folder: its frames}, for the album of an object
        self.needed = None  # the folder the row of the calibration frames was asked for
        self.widths, self.fitting = {}, False  # the columns' widths the user gave, by level; the panel itself changes them now
        self.pictures, self.followed = {}, None  # the small pictures made already; the folder the tree was opened to
        self.note = ''  # said in the footer until the next choice or folder, also when the list is read again meanwhile
        self.tasks, self.stopped = {}, False  # the running archive tasks (whether each can be stopped), for their progress and "Спри"
        self.clip = None  # ('cut'|'copy', archive, [relative])
        self.clip_mark, self.can_paste = b'', False  # the clip counts only while its mark is on the Windows clipboard
        self._ticket, self.revision, self.filled = None, None, None  # the listing under way; what the list was read from; the folder it shows
        self.dragged = []  # the entries being dragged, only while the mouse holds them
        self.opened = set()  # the branches load() opens again in the tree
        self.awaited, self.more = set(), False  # the archives of other computers whose records are being read; some have come and are not shown yet
        self._build()
        self.load()

    # Layout -----------------------------------------------------------------------------
    def _build(self):
        top = QHBoxLayout()
        top.setContentsMargins(6, 6, 6, 4)
        top.setSpacing(1)
        self.b_back, self.b_forward, self.b_up = (plain(QToolButton(), sign, tip, side=26) for sign, tip in (('goback', 'Назад · Alt+←'), ('goforth', 'Напред · Alt+→'), ('up', 'Нагоре · Alt+↑')))
        self.crumbs = Crumbs(self.go)
        self.address_text = ''
        self.search = QLineEdit()
        self.search.setPlaceholderText('Търси в архива')
        self.search.setToolTip('Търси в целия архив по име, обект, нощ, филтър и телескоп')
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(130)
        self.typing = QTimer(self, singleShot=True, interval=250)  # the archive is asked once the typing pauses
        for w in (self.b_back, self.b_forward, self.b_up):
            top.addWidget(w)
        top.addWidget(self.crumbs, 1)
        top.addWidget(self.search)

        bar = QHBoxLayout()
        bar.setContentsMargins(6, 0, 6, 4)
        bar.setSpacing(2)
        self.b_new = flat('plus', 'Създай', 'Създай')
        new_menu = QMenu(self)
        new_menu.addAction('Нова папка', self.new_folder)
        new_menu.addSeparator()
        new_menu.addAction('Нов архив…', self.create_archive)
        new_menu.addAction('Свържи съществуващ архив…', lambda: self.create_archive(True))
        new_menu.addSeparator()
        new_menu.addAction('Добави кадри…', lambda: self.import_files())
        self.b_new.setMenu(new_menu)
        self.b_new.setPopupMode(QToolButton.InstantPopup)
        self.b_import = flat('bring', 'Внеси файлове', 'Внеси')
        import_menu = QMenu(self)
        import_menu.addAction('Файлове или папка…', self.import_files)
        from Interface import source_import
        import_menu.addAction('От телескоп или програма…', lambda: source_import.start(self))  # Seestar, Dwarf, ASIAIR, N.I.N.A., Siril…
        import_menu.addAction('История…', lambda: source_import.history(self))
        import_menu.addSeparator()
        import_menu.addAction('Наблюдавани папки…', self.watch_folders)
        import_menu.addAction('Премести калибрационните кадри…', self.gather_calibration)
        self.b_import.setMenu(import_menu)
        self.b_import.setPopupMode(QToolButton.InstantPopup)
        self.b_cut, self.b_copy, self.b_paste = flat('cut', 'Изрежи'), flat('copy', 'Копирай'), flat('paste', 'Постави')
        self.b_rename, self.b_group, self.b_trash = flat('rename', 'Преименувай'), flat('togroup', 'Добави към група'), flat('trash', 'В кошчето')
        self.b_sort, self.b_view = flat('sort', 'Сортиране'), flat('view', 'Преглед')
        for b in (self.b_sort, self.b_view):
            b.setPopupMode(QToolButton.InstantPopup)
        # What is done stands at the left, how the files are shown at the right.
        for w in (self.b_new, self.b_import, line(vertical=True), self.b_cut, self.b_copy, self.b_paste, self.b_rename, self.b_group, self.b_trash):
            bar.addWidget(w)
        bar.addStretch(1)
        for w in (self.b_sort, self.b_view):
            bar.addWidget(w)
        self.bar, self.words = bar, bar.sizeHint().width()  # with the names of „Създай“ and „Внеси“

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        compact_tree(self.tree)
        self.tree.setMinimumWidth(120)
        self.details = QTreeWidget()
        self.details.setRootIsDecorated(False)
        self.details.setColumnCount(len(COLUMNS) + 1)  # the last: the folder of a found file
        self.details.setUniformRowHeights(True)
        self.details.setTextElideMode(Qt.ElideMiddle)
        self.details.setIconSize(QSize(20, 20))
        self.details.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.details.setAlternatingRowColors(True)
        self.details.header().setSectionsClickable(True)
        self.details.header().setSortIndicatorShown(True)
        self.details.header().setStretchLastSection(False)
        self.details.header().setContextMenuPolicy(Qt.CustomContextMenu)
        self.details.header().customContextMenuRequested.connect(self._columns_menu)
        self.details.header().setMinimumSectionSize(24)
        self.details.header().sectionResized.connect(self._column_moved)
        self.loading = Bars(self.details.viewport(), visible=False)  # while another archive is read, if that takes long enough to be seen
        self.slow = QTimer(self, singleShot=True, interval=200, timeout=self.loading.show)
        over = QVBoxLayout(self.details.viewport())
        over.setContentsMargins(0, 0, 0, 0)
        over.addWidget(self.loading)
        self.thumbs = QListWidget()
        self.thumbs.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.refit = QTimer(self, singleShot=True, interval=0, timeout=self._fit_name)  # goes with the panel, unlike QTimer.singleShot
        self.scrolled = QTimer(self, singleShot=True, interval=100, timeout=self._thumbnails)
        self.thumbs.verticalScrollBar().valueChanged.connect(lambda _: self.scrolled.start())
        self.thumbs.verticalScrollBar().rangeChanged.connect(lambda *_: self.scrolled.start())
        self.stack = QStackedWidget()
        self.stack.addWidget(self.details)
        self.stack.addWidget(self.thumbs)
        self.preview = Preview()
        self.preview.hide()
        self.pictured = QTimer(self, singleShot=True, interval=120, timeout=self._picture)  # not for every row the arrows pass
        self.split = QSplitter()
        self.split.addWidget(self.tree)
        self.split.addWidget(self.stack)
        self.split.addWidget(self.preview)
        self.split.setStretchFactor(1, 1)
        self.split.setHandleWidth(1)  # a 1 px line between the tree, the list and the preview
        self.split.setSizes([150, 450, 220])
        self.footer = QLabel()
        self.footer.setObjectName('muted')
        self.footer.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.bar_done, self.b_stop = QProgressBar(textVisible=False), QToolButton(text=tr('Спри'))
        self.bar_done.setFixedWidth(160)
        self.b_stop.clicked.connect(self.stop)
        below = QHBoxLayout()
        below.setContentsMargins(8, 2, 8, 4)
        below.setSpacing(8)
        for part in (self.footer, self.bar_done, self.b_stop):
            below.addWidget(part)
        self.watching = QTimer(self, interval=150, timeout=self._progress)
        self.working.connect(self.watching.start)
        self._progress()

        # Tabs, seen when there are two or more; files held over one open it, so they can be dropped inside.
        self.tabs = QTabBar(tabsClosable=True, movable=True, expanding=False, drawBase=False, acceptDrops=True)
        self.over_tab = QTimer(self, singleShot=True, interval=500, timeout=lambda: self.tabs.setCurrentIndex(self.hovered))
        self.tabs.installEventFilter(self)
        self.tabs.setTabData(self.tabs.addTab(''), 0)
        self.places = {0: dict(folders=self.history.folders)}  # what each tab shows, and the folders visited in it
        self.tabs.currentChanged.connect(self._tab_shown)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        b_plus = flat('plus', 'Нов раздел · Ctrl+T')
        b_plus.clicked.connect(lambda: self.new_tab())
        self.tab_row = QWidget(visible=False)
        row = QHBoxLayout(self.tab_row)
        row.setContentsMargins(4, 2, 4, 0)
        row.addWidget(self.tabs)
        row.addWidget(b_plus)
        row.addStretch(1)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.tab_row)
        lay.addLayout(top)
        self.anchor_host = QVBoxLayout()  # plugins' strips beside the archive's location (e.g. a shared archive)
        self.anchor_host.setSpacing(0)
        self.needs = calibration_view.Needs(lambda archive, relative: self.go(archive, relative.rpartition('/')[0]))
        lay.addWidget(self.needs)
        lay.addLayout(self.anchor_host)
        lay.addWidget(line())
        lay.addLayout(bar)
        lay.addWidget(line())
        from Interface.import_dialog import InboxCard
        self.inbox = InboxCard(self.app, self.review_watched, self)
        inbox_row = QHBoxLayout()
        inbox_row.setContentsMargins(6, 6, 6, 0)
        inbox_row.addWidget(self.inbox)
        lay.addLayout(inbox_row)
        lay.addWidget(self.split, 1)
        lay.addWidget(line())
        lay.addLayout(below)

        self.b_back.clicked.connect(lambda: self.navigate(-1))
        self.b_forward.clicked.connect(lambda: self.navigate(1))
        self.b_up.clicked.connect(self.up)
        self.search.textChanged.connect(self._typed)
        self.search.returnPressed.connect(lambda: self.stack.currentWidget().setFocus())
        self.typing.timeout.connect(self.look)
        self.b_cut.clicked.connect(lambda: self.remember('cut'))
        self.b_copy.clicked.connect(lambda: self.remember('copy'))
        self.b_paste.clicked.connect(self.paste)
        self.b_rename.clicked.connect(self.rename)
        self.b_trash.clicked.connect(self.trash)
        self.b_group.clicked.connect(self.to_group)
        self.details.itemDoubleClicked.connect(lambda item, _: self.activate(self.rows[item.data(0, Qt.UserRole)]))
        self.thumbs.itemDoubleClicked.connect(lambda item: self.activate(self.rows[item.data(Qt.UserRole)]))
        self.choosing = QTimer(self, singleShot=True, interval=25, timeout=self._selection)  # not for every row the mouse marks
        for view in (self.details, self.thumbs):
            view.itemSelectionChanged.connect(self._choice_changed)
        self.details.header().sectionClicked.connect(self._header_sort)
        self.details.itemClicked.connect(lambda item, _: self._group_clicked(self.rows[item.data(0, Qt.UserRole)]))
        self.thumbs.itemClicked.connect(lambda item: self._group_clicked(self.rows[item.data(Qt.UserRole)]))
        self.tree.itemClicked.connect(lambda item, _: self.go(*item.data(0, Qt.UserRole)))
        self.tree.itemExpanded.connect(self._expand)
        for view in (self.details, self.thumbs):
            view.startDrag = lambda actions, v=view: self._start_drag(v)
            view.setItemDelegate(Rows(self, view))
            view.setEditTriggers(QAbstractItemView.SelectedClicked)  # a slow second click renames, as in Explorer
        for view in (self.details, self.thumbs, self.tree):
            view.viewport().setAcceptDrops(True)
            view.viewport().installEventFilter(self)
        from Interface.plugin_ui import events
        self.changed = QTimer(self, singleShot=True, interval=400, timeout=self._catch_up)
        self.near, self.passed = QTimer(self, singleShot=True, interval=120, timeout=self._look_ahead), threading.Event()  # not for every row the arrows pass
        events(self.app).archive_changed.connect(self.changed.start)
        QGuiApplication.clipboard().dataChanged.connect(self._clipboard)
        self._clipboard()
        for view in (self.details, self.thumbs):
            view.installEventFilter(self)
            view.setContextMenuPolicy(Qt.CustomContextMenu)
            view.customContextMenuRequested.connect(lambda pos, v=view: self._context(v, pos))
        # Explorer's keys. Through the buttons, so a key does nothing when its button is dimmed.
        for owner, keys, action in ((self.stack, ('Return', 'Enter'), self.open_chosen), (self.stack, ('Alt+Return', 'Alt+Enter'), self.show_information),
                                    (self.stack, ('Del',), self.b_trash.click), (self.stack, ('F2',), self.b_rename.click),
                                    (self.stack, ('Ctrl+C',), self.b_copy.click), (self.stack, ('Ctrl+X',), self.b_cut.click),
                                    (self, ('Ctrl+V',), self.b_paste.click), (self, ('Ctrl+Shift+N',), self.new_folder),
                                    (self, ('Backspace', 'Alt+Up'), self.up), (self, ('Ctrl+F', 'F3'), self.find), (self, ('Esc',), self.search.clear),
                                    (self, ('Alt+P',), self.toggle_preview), (self, ('Ctrl+T',), self.new_tab), (self, ('Ctrl+W',), self.close_tab),
                                    (self, ('Ctrl+Tab',), self.next_tab), (self, ('Ctrl+Shift+Tab',), lambda: self.next_tab(-1)), *((self, (f'Ctrl+Shift+{n}',), lambda v=v: self.set_view(v)) for v, n in KEYS.items())):
            self.shortcut(owner, keys, action)
        self._menus()
        self.set_view('details')

    def shortcut(self, owner, keys, action):
        """Keys that work only while `owner` (the list, or the whole archive) has the focus."""
        for key in keys:
            QShortcut(key, owner, activated=action, context=Qt.WidgetWithChildrenShortcut)

    def eventFilter(self, view, event):
        middle = event.type() == QEvent.MouseButtonRelease and event.button() == Qt.MiddleButton  # closes a tab, opens a folder in one
        held = self.dragged and event.type() in (QEvent.DragEnter, QEvent.DragMove, QEvent.DragLeave, QEvent.Drop)
        if view is self.tabs:
            if middle:
                self.close_tab(view.tabAt(event.position().toPoint()))
            elif held:
                self._over_tab(event)
            return bool(middle or held)
        if middle:
            e = view.parent() is not self.tree and self._entry_at(view.parent(), event.position().toPoint())
            if e and e['kind'] == 'folder':
                self.new_tab(self.of(e), e['relativePath'])
            return True
        if held:
            return self._drag_over(view.parent(), event)
        if event.type() == QEvent.Resize and event.size().width() != event.oldSize().width() and view.parent() is not self.tree:
            self.thumbs.scheduleDelayedItemsLayout() if view.parent() is self.thumbs else self.refit.start()
        if event.type() == QEvent.Wheel and event.modifiers() & Qt.ControlModifier and view.parent() is not self.tree:  # larger or smaller, as in Explorer
            views = [key for key, *_ in VIEWS]
            self.set_view(views[max(0, min(len(views) - 1, views.index(self.view) + (1 if event.angleDelta().y() > 0 else -1)))])
            return True
        if event.type() == QEvent.MouseButtonPress and view.parent() in (self.details, self.thumbs):  # the first hold marks; only what is marked already moves
            item = view.parent().itemAt(event.position().toPoint())
            view.parent().setDragEnabled(bool(item and item.isSelected()))
            self.alone = len(view.parent().selectedItems()) == 1
        return event.type() == QEvent.KeyPress and event.key() in (Qt.Key_Down, Qt.Key_Up) and view in (self.details, self.thumbs) and self._arrow(view, event)

    def _arrow(self, view, event):
        """The first arrow in a newly opened folder chooses its first row, and arrows pass over the groups' headers; Qt alone does neither."""
        header = lambda: self.rows[view.currentIndex().row()]['kind'] == 'group'
        start = view.currentItem()
        if view.selectedItems():
            at = None
            while at != view.currentIndex() and (at is None or header()):
                at = view.currentIndex()
                view.keyPressEvent(event)
        elif not start or header():
            start = next((view.topLevelItem(i) if view is self.details else view.item(i) for i, e in enumerate(self.rows) if e['kind'] != 'group'), None)
        if start and not view.selectedItems():
            view.setCurrentItem(start)
        return True

    def find(self):
        self.search.setFocus()
        self.search.selectAll()

    def _menus(self):
        def choices(menu, rows, act):
            for key, label in rows:
                a = menu.addAction(label, lambda k=key: act(k))
                a.setCheckable(True)
                a.setData(key)
        sort = QMenu(self)
        choices(sort, COLUMNS, self.set_sort)
        sort.aboutToShow.connect(self._tick)
        sort.addSeparator()
        choices(sort, [(True, 'Възходящо'), (False, 'Низходящо')], lambda up: self.set_sort(self.sort, up))
        sort.addSeparator()
        self.group_menu = sort.addMenu('Групиране по')
        choices(self.group_menu, [('', 'Без групи'), *((key, dict(COLUMNS)[key]) for key in GROUPS)], self.set_group)
        self.b_sort.setMenu(sort)
        view = QMenu(self)
        choices(view, [(key, f'{label}\tCtrl+Shift+{KEYS[key]}') for key, label, _ in VIEWS], self.set_view)
        view.addSeparator()
        self.a_tree = view.addAction('Дърво', self.toggle_tree)
        self.a_preview = view.addAction('Панел за преглед\tAlt+P', self.toggle_preview)
        for a in (self.a_tree, self.a_preview):
            a.setCheckable(True)
        view.addSeparator()
        view.addAction('Възстанови прекъснати операции…', self.recover_edits)
        self.b_view.setMenu(view)
        self._tick()

    def _tick(self):
        for menu, on in ((self.b_sort.menu(), (self.sort, self.ascending)), (self.group_menu, (self.group or '',)), (self.b_view.menu(), (self.view,))):
            for a in menu.actions():
                if a.data() is not None:
                    a.setChecked(any(a.data() == value and type(a.data()) is type(value) for value in on))
        for a in self.b_sort.menu().actions():  # only what this kind of folder has
            if isinstance(a.data(), str):
                a.setVisible(a.data() in self.columns())
                a.setText(tr(TITLES.get((self.level, a.data()), dict(COLUMNS)[a.data()])))
        next(a for a in self.group_menu.actions() if a.data() == 'where').setVisible(self.joined)
        self.a_tree.setChecked(self.tree_on)
        self.a_preview.setChecked(not self.preview.isHidden())
        self.details.header().setSortIndicator(PLACE[self.sort], Qt.AscendingOrder if self.ascending else Qt.DescendingOrder)

    # Navigation -------------------------------------------------------------------------
    def archives(self):
        return self.joint.archives()

    def of(self, e):
        """The archive an entry is in. Of archives shown together the open folder may hold entries of each."""
        return e.get('archiveId') or self.archive

    def where(self, e):
        """The computers an entry is on; '' is this one."""
        return list(dict.fromkeys(self.computers.get(archive, '') for archive in (self.of(e), *e.get('also', ()))))

    def columns(self):
        """The columns of the open folder; „Къде“ only when archives are shown together."""
        return [key for key in LEVELS[self.level or 'files'] + EXTRA if key != 'where' or self.joined]

    def load(self):
        """The tree and the open folder anew. The records are counted off the interface thread: for a big archive it takes seconds."""
        if self.archive is None and self.archives():
            self.go(self.archives()[0]['id'], '')
        else:
            self.go(self.archive, self._nearest(self.archive, self.relative))
        opened = {i.data(0, Qt.UserRole)[0] for i in self.tree.findItems('', Qt.MatchContains | Qt.MatchRecursive) if i.isExpanded()}
        background(lambda: [self.app.catalog.browse.get(archive) for archive in opened], self._plant, self._plant)

    def _plant(self, _=None):
        """The tree; the open branches stay open."""
        items = self.tree.findItems('', Qt.MatchContains | Qt.MatchRecursive)
        self.opened = {tuple(i.data(0, Qt.UserRole)) for i in items if i.isExpanded()}
        scroll = self.tree.verticalScrollBar().value()
        self.tree.clear()
        for a, *_ in self.joint.groups():
            item = QTreeWidgetItem([a['name']])
            item.setIcon(0, icons.archive_icon(icons.archive_role(a, '', 'archive')))
            item.setData(0, Qt.UserRole, (a['id'], ''))
            item.addChild(QTreeWidgetItem(['…']))
            self.tree.addTopLevelItem(item)
            item.setExpanded((a['id'], '') in self.opened)
        self.tree.doItemsLayout()
        self.tree.verticalScrollBar().setValue(scroll)
        self._follow()

    def _follow(self):
        """The tree marks the open folder; when it is another one, the tree opens to it."""
        place, path, top = (self.archive, self.relative), '', self.joint.members(self.archive)[0]
        item = next((i for i in map(self.tree.topLevelItem, range(self.tree.topLevelItemCount())) if i.data(0, Qt.UserRole)[0] == top), None)
        if not item or not self.tree_on:
            return
        for part in [p for p in self.relative.split('/') if p]:
            if self.followed != place:
                item.setExpanded(True)
            path = f'{path}/{part}'.strip('/')
            child = next((c for c in map(item.child, range(item.childCount())) if (c.data(0, Qt.UserRole) or ('', ''))[1] == path), None)
            if not child or not item.isExpanded():  # closed by the user: the nearest folder in sight is marked
                break
            item = child
        else:
            if self.followed != place:
                item.setExpanded(True)
        self.followed = place
        self.tree.setCurrentItem(item)

    def _calm(self):
        """Windows marks a chosen row in its own colour (green, red…); here it is the theme's."""
        colour = QColor(theme.ink(theme.SELECT))
        for view in (self.tree, self.details, self.thumbs):
            if view.palette().color(QPalette.Accent) != colour:
                palette = view.palette()
                palette.setColor(QPalette.Accent, colour)
                view.setPalette(palette)

    def _nearest(self, archive, relative):
        """The folder, or the nearest one above it when it was moved, renamed or removed meanwhile."""
        catalog = self.app.catalog
        try:
            root = None if catalog.is_reference(archive) else catalog.root(archive)
        except Exception:  # not connected: the listing says so in the footer
            root = None
        while root and relative and not (root / relative).is_dir() and self.joint.having(archive, relative) == [archive]:  # nor in an archive shown with it
            relative = relative.rpartition('/')[0]
        return relative

    def _expand(self, item):
        if item.childCount() == 1 and item.child(0).text(0) == '…':
            item.takeChildren()
            archive, relative = item.data(0, Qt.UserRole)
            try:
                entries = self._list(self._ready(self.joint.having(archive, relative), self.app.catalog.browse.ready), relative, folders=True)
            except Exception:
                return
            for e in entries:
                if e['kind'] == 'folder':
                    child, place = QTreeWidgetItem([signs.shown_name(e)]), (self.of(e), e['relativePath'])
                    child.setIcon(0, signs.icon(signs.branch(self._settings(place[0]), e), 14, signs.night_of(e)))
                    child.setData(0, Qt.UserRole, place)
                    child.addChild(QTreeWidgetItem(['…']))
                    item.addChild(child)
                    child.setExpanded(place in self.opened)

    def _ready(self, archives, ready):
        """Of the archives shown together, those to show now: the first, and the others whose records are `ready`.
        To read a big one takes seconds; when it is read, the tree and the open folder are shown again with it."""
        browse = self.app.catalog.browse
        late = {a for a in archives[1:] if not ready(a)}
        if fresh := late - self.awaited:
            self.awaited |= fresh
            def read(_):
                self.awaited -= fresh
                self.more = True
                self.changed.start()
            background(lambda: ([browse.get(a) for a in fresh], self.joint.beneath(archives)), read, lambda _: self.awaited.difference_update(fresh))
        return [a for a in archives if a not in late]

    def _list(self, archives, relative, folders=False):
        """Everything in a folder of these archives, which are shown together."""
        lists, problem = [], None
        for member in archives:
            try:
                lists.append(self._pages(member, relative, folders))
            except Exception as error:  # the disk of one is not connected: the others are shown
                problem = problem or error
        if problem and not lists:
            raise problem
        entries = self.joint.merge(lists)
        return entries if len(lists) < 2 else sorted(entries, key=lambda e: (e['kind'] != 'folder', e['name'].casefold()))

    def _pages(self, archive, relative, folders):
        """The engine answers in pages. With `folders` it stops at the first file (folders come first),
        so opening a branch of the tree never reads thousands of frames."""
        entries, total = [], 1
        while len(entries) < total:
            page = self.app.call('archive.list', dict(archiveId=archive, relativePath=relative, offset=len(entries), limit=100 if folders else 100_000))
            entries += page['entries']
            total = page['total']
            if not page['entries'] or folders and entries[-1]['kind'] != 'folder':
                break
        return entries

    def _settings(self, archive):
        return next((a for a in self.app.settings.value.get('archives', []) if a['id'] == archive), {})

    def navigate(self, delta):
        destination = self.history.destination(delta)
        if destination:
            self.go(*destination[:2], history_delta=delta)

    def _catch_up(self):
        """The archive changed (an indexing ended, an import, a plugin…): the list is read again, but
        only when it is older than the records, so the program's own refresh is not done twice."""
        shown = [self.tree.topLevelItem(i).data(0, Qt.UserRole)[0] for i in range(self.tree.topLevelItemCount())]
        if shown != [group[0]['id'] for group in self.joint.groups()]:  # a plugin added or detached an archive
            return self.load()
        if not self.archive:
            return
        catalog, members = self.app.catalog, self.joint.members(self.archive)
        if self._ticket or self.dragged or self.stack.currentWidget().state() == QAbstractItemView.EditingState or any(catalog.index_status(a)['building'] for a in members):
            self.changed.start()  # not now: a listing, a drag, the typing of a name or the indexing itself is still going on
            return
        if self.more:
            self.more = False
            self.load()
        elif self.revision != {a: catalog.browse.shown(a) for a in members}:
            self.go(self.archive, self.relative, quiet=True)

    def go(self, archive, relative='', *, history_delta=0, quiet=False):
        if is_foreign(archive or '') and all(a['id'] != archive for a in self.archives()):  # its plugin was turned off
            archive, relative = next((a['id'] for a in self.archives()), None), ''
        if archive is None:
            self.archive, self.relative = None, ''
            self.entries = []
            self.fill()
            return
        having, members = self.joint.having(archive, relative), self.joint.members(archive)
        archive, self.computers = having[0], self.joint.names()
        if (archive, relative) != (self.archive, self.relative):  # another folder: the search is over
            self.search.blockSignals(True)
            self.search.clear()
            self.search.blockSignals(False)
            self._stop_looking()
        before, other = self.entries, self.archive not in members
        self.archive, self.relative = archive, relative
        if (archive, relative) != self.needed:
            self.needs.fill([])
        joined, self.joined = self.joined, len(members) > 1
        if other or joined != self.joined:  # at once: nothing of the old archive may be chosen while the new one is read
            self.entries, self.level = [], None
            self.fill()
            self.slow.start() if self.isVisible() else self.loading.show()
        name = self._settings(members[0]).get('name') or archive
        parts, path = [(name, members[0], '')], ''
        for part in [p for p in relative.split('/') if p]:
            path = f'{path}/{part}'.strip('/')
            level = icons.archive_role(self._settings(archive), path)
            parts.append((signs.shown_name(dict(kind='folder', name=part, displayName=part, icon=level)), archive, path))
        self.crumbs.show_path(parts)
        self.address_text = ' › '.join(part[0] for part in parts)
        self._address()
        # Listing a big archive sums up every folder (77 000 frames take seconds), so it runs off the
        # interface thread; the window shows at once and the list fills in when it is ready.
        self._ticket = ticket = object()
        if not quiet:
            self.note = ''
            self.footer.setText('Зареждане…')

        browse, album, missing = self.app.catalog.browse, self.view in ALBUM, len(having)
        having = self._ready(having, lambda a: a in browse.cache)  # one that only changed is waited for, off the interface thread
        missing -= len(having)

        def work():
            revision = {a: browse.shown(a) for a in members}  # before the listing: at worst it is read once more
            entries = self._list(having, relative)
            here = self._level_of(entries)
            inside = self._nights(entries) if album and here == 'nights' else None
            known = dict(here=here, sums=self.joint.group(having, relative), facts=self.joint.beneath(having, relative) if here != 'files' else {}, inside=inside,
                         stacks=browse.last_stacks({self._object(e) for e in entries if e['kind'] == 'folder'}) if here == 'objects' else {})
            files = entries + [e for night in (inside or {}).values() for e in night]
            return revision, entries, self.app.catalog.decisions([e['id'] for e in files if e.get('id')]), known

        def done(result):
            if self._ticket is ticket:  # a later click wins over an older, slower answer
                self._ticket = None
                self._arrived()
                self.revision, self.entries, self.decisions, known = result
                vars(self).update(known)
                if self.parts != having:  # the columns are fitted to the computers' names too
                    self.parts, self.level = having, None
                self.note = self.note or ('Кадрите от другия компютър се зареждат…' if missing else '')
                self.look()
                self.history.visited(archive,relative,self.address_text,history_delta)
                self._ways()
                self._follow()
                self._calibrate()
                if self.view in ALBUM and self.here == 'nights' and self.inside is None:  # the view was changed meanwhile
                    self.go(archive, relative, quiet=True)

        def failed(error):
            if self._ticket is ticket:
                self._ticket = None
                self._arrived()
                previous = self.history.destination()
                if history_delta and previous:
                    self.archive, self.relative, self.address_text = previous
                    self._address()
                    if other:
                        self.entries = before
                        self.fill()
                    self.footer.setText(str(error))
                    return
                self.entries = []
                self.fill()
                self.footer.setText(error)
        background(work, done, failed)

    def _level_of(self, entries):
        """What a folder holds, a key of LEVELS."""
        folders = [e for e in entries if e['kind'] == 'folder']
        archive = folders and self._settings(self.of(folders[0]))
        role = folders and icons.archive_role(archive, folders[0]['relativePath'])
        if role == 'conditions':
            role = signs.role(archive, folders[0]).replace('telescope', 'flat')
        return {'object': 'objects', 'day': 'nights', 'dark': 'dark', 'flat': 'flat', 'bias': 'bias'}.get(role, 'folders') if 2 * len(folders) >= len(entries) and folders else 'files'

    def _calibrate(self):
        """The row above a night: which dark, flat and bias frames there are for it."""
        self.needed = place = self.archive, self.relative
        archives = self.app.settings.value['archives']
        if self.here != 'files' or self.archive == calibration.home(archives) or self.archive not in {a['id'] for a in calibration.own(archives)}:
            return self.needs.fill([])
        background(lambda: calibration.needs(self.app.catalog, *place), lambda found: self.needed == place and self.needs.fill(found))

    def gather_calibration(self):
        """The dark, flat and bias frames under „Неизвестен обект“ go to „Калибрация“; Ctrl+Z brings them back."""
        archives = self.app.settings.value['archives']
        source = self.archive if self.archive in {a['id'] for a in calibration.own(archives)} - {calibration.home(archives)} else None
        count = len(calibration.waiting(self.app.catalog, source)) if source else 0
        if not count:
            return QMessageBox.information(self, 'Калибрация', 'В този архив няма dark, flat и bias под „Неизвестен обект“.')
        if QMessageBox.question(self, 'Калибрация', f'Калибрационни кадри под „Неизвестен обект“: {count}\n\nДа ги преместя ли в архива „Калибрация“? Може да се върне с Ctrl+Z.') != QMessageBox.Yes:
            return
        if not calibration.home(archives) and not calibration_view.make(self.app, self, source):
            return
        self.stopped = False
        self.footer.setText('Преместване…')
        def work():
            plan = self.wait(self.app.task('archive', 'Калибрация', lambda cancel, progress: self.app.archive_editor.gather_calibration(source, cancel, progress), 'important'), stoppable=True)
            return self.wait(self.app.call('archive.metadata.commit', dict(token=plan['token'], confirmed=True)), stoppable=True)
        def done(result):
            self.load()
            self.record_move(result, f'преместване: {count}')
        def failed(error):
            self.load()
            if not self.stopped:  # stopped: everything done so far was put back
                QMessageBox.warning(self, 'Калибрация', error)
        background(work, done, failed)

    def _nights(self, entries):
        """The frames in each of these folders, by the records alone."""
        catalog, folders = self.app.catalog, [e for e in entries if e['kind'] == 'folder']
        found = {e['relativePath']: {archive: [] for archive in self.joint.places(e)} for e in folders}
        for archive in {archive for lists in found.values() for archive in lists}:
            for relative in catalog.browse.get(archive)['files']:
                folder = relative
                while folder and archive not in found.get(folder, ()):
                    folder = folder.rpartition('/')[0]
                if folder:
                    found[folder][archive].append(catalog.entry(archive, relative))
        return {folder: self.joint.merge(lists.values()) for folder, lists in found.items()}

    @staticmethod
    def _object(e):
        """The object of a folder as the headers name it."""
        name = (e.get('info') or {}).get('object') or ''
        return name if name and ', ' not in name else e['name']

    def _ways(self):
        for button, delta in ((self.b_back, -1), (self.b_forward, 1)):
            button.setEnabled(self.history.destination(delta) is not None)

    def _arrived(self):
        self.slow.stop()
        self.loading.hide()

    def _address(self):
        """The open folder on its tab."""
        at = self.tabs.currentIndex()
        self.places[self.tabs.tabData(at)]['place'] = self.archive, self.relative
        self.tabs.setTabText(at, tr(self.address_text.rpartition(' › ')[2]).replace('&', '&&'))
        self.tabs.setTabToolTip(at, tr(self.address_text))

    def resizeEvent(self, event):
        """When the panel is too narrow for the names of „Създай“ and „Внеси“, they show only their signs."""
        super().resizeEvent(event)
        for b in (self.b_new, self.b_import):
            b.setToolButtonStyle(Qt.ToolButtonIconOnly if self.width() < self.words else Qt.ToolButtonTextBesideIcon)

    def import_files(self, paths=None, archive=None):
        from Interface.import_dialog import ImportDialog
        if not self.archives():
            self.create_archive()
            if not self.archives():
                return False
        dialog = ImportDialog(self.app, archive or self.archive, paths, self)
        done = dialog.exec()
        if done:
            self.go(dialog.archive_id())
            QTimer.singleShot(0, lambda result=dialog.result: self.footer.setText(result))  # after the new listing has filled in
        dialog.deleteLater()
        return done

    def watch_folders(self):
        from Interface.import_dialog import WatchFoldersDialog
        WatchFoldersDialog(self.app, self).exec()
        self.inbox.check()

    def review_watched(self, waiting):
        """'Прегледай' on the card: the found files open in the import window; once imported, the
        folder's offer is closed (recorded as handled, so they are not offered again)."""
        paths = list(self.app.source_watcher.waiting.get(waiting['id'], []))
        if paths and self.import_files(paths):
            self.app.source_watcher.answer(waiting['id'], False)
        self.inbox.check()

    def create_archive(self, connect=False):
        from Interface.archive_create import ArchiveCreateDialog
        if ArchiveCreateDialog(self.app, self, connect_first=connect).exec():
            self.load()

    def up(self):
        if self.archive and self.relative:
            self.go(self.archive, '/'.join(self.relative.split('/')[:-1]))

    def refresh(self):
        self.go(self.archive, self.relative)

    # Showing ----------------------------------------------------------------------------
    def role(self, e):
        """What it is, a key of signs.KINDS; found out once."""
        if 'role' not in e:
            e['role'] = signs.role(self._settings(self.of(e)), e)
        return e['role']

    def type_of(self, e):
        return signs.word(self.role(e), e['name'])

    def judged(self, e):
        """(approved, excluded, for review, all) of a folder's frames, or None."""
        known = self.facts.get(e['relativePath'])
        return known and (known['approved'], known['excluded'], known['review'], known['all'])

    @staticmethod
    def clock(e):
        """When a frame was taken, by the computer's clock."""
        observed = e['kind'] != 'folder' and (e.get('info') or {}).get('observed') or ''
        if 'T' not in observed:
            return ''
        try:
            taken = dt.datetime.fromisoformat(observed.replace('Z', '+00:00'))
            return f'{(taken if taken.tzinfo else taken.replace(tzinfo=dt.timezone.utc)).astimezone():%H:%M:%S}'
        except (ValueError, OSError, OverflowError):
            return ''

    def about(self, e, *keys):
        """What is known about a folder, in a line."""
        details, info, nights = e.get('details') or {}, e.get('info') or {}, self.facts.get(e['relativePath'], {}).get('nights')
        known = dict(nights=e.get('icon') == 'object' and nights and signs.count(nights, 'нощ', 'нощи'), frames=details.get('frames') and signs.count(details['frames'], 'кадър', 'кадъра'),
                     time=details.get('totalExposure') and signs.span(details['totalExposure']), filter=info.get('filter'), where=self.joined and self.text(e, PLACE['where']),
                     last=self.role(e) != 'night' and details.get('lastObservation') and f"{tr('последно')} {signs.night_name(details['lastObservation'])}")
        return ' · '.join(known[key] for key in keys if known[key])

    def _value(self, e, key):
        """What a column is sorted and grouped by."""
        info, details, folder = e.get('info') or {}, e.get('details') or {}, e['kind'] == 'folder'
        if key in ('night', 'last'):
            return info.get('night') or (details.get('lastObservation') or '')[:10]
        if key == 'exposure':
            try:
                return float(info.get('exposure') or 0)
            except ValueError:
                return 0
        if key == 'nights':
            return self.facts.get(e['relativePath'], {}).get('nights', 0)
        if key in ('frames', 'time'):
            return folder and details.get('frames' if key == 'frames' else 'totalExposure') or 0
        if key == 'moon':
            return (kinds.moon(signs.night_of(e)) or (0,))[0] if folder else 0
        if key == 'judged':
            good, out, ask, all_ = folder and self.judged(e) or (0, 0, 0, 1)
            return (good + out + ask) / max(1, all_) if folder else (*WORDS, None).index(self.decisions.get(e.get('id')))
        if key == 'clock':
            return info.get('observed') or ''
        if key == 'where':
            return tuple(name.casefold() for name in self.where(e))
        if key == 'size':
            return e.get('bytes') or 0
        if key in ('gain', 'offset', 'held'):
            return natural(calibration.read(e['name'])[key].replace('−', '-')) if folder else []
        return {'filter': lambda: info.get('filter', ''), 'modified': lambda: modified(e), 'type': lambda: self.type_of(e)}.get(key, lambda: natural(e.get('displayName', '')))()

    def name_of(self, e):
        return calibration_view.short(e['name']) if self.level == 'dark' and e['kind'] == 'folder' and self.view == 'details' else signs.shown_name(e)

    def text(self, e, at):
        """What stands in a column, by its number."""
        if at == len(COLUMNS):
            return ' › '.join(e['relativePath'].split('/')[:-1])
        key = COLUMNS[at][0]
        folder, info = e['kind'] == 'folder', e.get('info') or {}
        if key == 'name':
            return self.name_of(e)
        if key in ('gain', 'offset', 'held'):
            return calibration.read(e['name'])[key] if folder else ''
        if key == 'last' and self.level in ('dark', 'bias'):  # taken by day: no night to name
            return signs.day_name(self.facts.get(e['relativePath'], {}).get('taken'))
        if key in ('nights', 'frames'):
            return str(self._value(e, key) or '')
        if key == 'time':
            return signs.span(self._value(e, key)) if self._value(e, key) else ''
        if key == 'moon':
            return f'{self._value(e, key) * 100:.0f} %' if self.role(e) == 'night' else ''
        if key == 'judged':
            return '' if folder else tr(WORDS.get(self.decisions.get(e.get('id')), ''))
        if key == 'where':
            return ' + '.join(map(signs.computer, self.where(e)))
        if key == 'filter':
            return info.get('filter') or ('—' if folder and self.level == 'objects' else '')
        if key == 'size':
            return size_text(e.get('bytes') or (None if folder else 0))
        return {'clock': lambda: self.clock(e), 'exposure': lambda: '' if folder else exposure_text(info.get('exposure')), 'last': lambda: signs.night_name(self._value(e, key)),
                'night': lambda: signs.night_name(self._value(e, key)), 'modified': lambda: f'{modified(e):%d.%m.%Y %H:%M}', 'type': lambda: tr(self.type_of(e))}[key]()

    def _group_of(self, e):
        """(order, title) of the entry's group."""
        value = self._value(e, self.group)
        if self.group == 'size':
            return next((i, title) for i, (limit, title) in enumerate(SIZES) if value <= limit)
        if self.group == 'judged':
            decision = self.decisions.get(e.get('id'))
            return (*WORDS, None).index(decision), WORDS.get(decision, 'неоценен')
        title = {'where': lambda: self.text(e, PLACE['where']), 'name': lambda: signs.shown_name(e)[:1].upper(), 'modified': lambda: f'{value:%d.%m.%Y}', 'exposure': lambda: exposure_text(value or None), 'night': lambda: signs.night_name(value)}.get(self.group, lambda: value)()
        return (f'{value:%Y-%m-%d}' if self.group == 'modified' else value if self.group in ('exposure', 'night', 'where') else title), title or 'Без стойност'

    def _stop_looking(self):
        self.typing.stop()
        self.found, self._looking = [], None

    def _typed(self):
        """The open folder is filtered at once (a big one, slow to draw, when the typing pauses); the whole archive follows."""
        self._stop_looking()
        big = len(self.entries) > 3000
        if not big:
            self.fill()
        if big or self.search.text().strip():
            self.typing.start()

    def look(self):
        """Search the whole open archive, and those shown with it: the frames through the search index, the folders by name."""
        text, archive, catalog = self.search.text().strip(), self.archive, self.app.catalog
        if not text or not archive:
            self._stop_looking()
            self.fill()
            return
        self._looking = ticket = object()
        self.footer.setText('Търсене…')

        def work():
            lists, total = [], 0
            for member in self.joint.members(archive):
                result = self.app.call('archive.search', dict(filters=dict(archive=member, include='images', text=text, phrases=True),
                                                              sort=[['name', 'asc']], limit=FOUND_LIMIT))
                folders = sorted(r for r in catalog.browse.get(member)['groups'] if text.casefold() in r.rpartition('/')[2].casefold())
                files = [e for e in (catalog.entry(member, r['relative']) for r in result['rows']) if e.get('id')]
                lists.append([catalog.entry(member, r) for r in folders[:FOUND_LIMIT]] + files)
                total += len(folders) + result['total']
            found = self.joint.merge(lists)
            ids = [e['id'] for e in found if e.get('id')]
            decisions = {r['id']: r.get('decision') for r in catalog.query(dict(ids=ids), slim=True)} if ids else {}
            return found, total - sum(map(len, lists)) + len(found), decisions

        def done(result):
            if self._looking is ticket:
                self.found, self.found_total = result[:2]
                self.decisions.update(result[2])
                self.fill()

        def failed(error):
            if self._looking is ticket:
                self.found = []
                self.fill()
                self.footer.setText(error)
        background(work, done, failed)

    def visible(self):
        """The open folder's entries; with a search, what was found in the archive before them. Groups add a header each."""
        text = self.search.text().strip().casefold()
        places = {(self.of(e), e['relativePath']) for e in self.found}
        rows = self.found + [e for e in self.entries if (text in e['displayName'].casefold() or text in signs.shown_name(e).casefold()) and (self.of(e), e['relativePath']) not in places]
        nights = self.inside if self.view in ALBUM and self.here == 'nights' and not text else None
        order = lambda e: self._value(e, self.sort)
        if nights and self.group:  # all the frames, in the user's own groups
            rows = [frame for e in rows for frame in (nights.get(e['relativePath']) or [e])]
        rows.sort(key=order, reverse=not self.ascending)
        rows.sort(key=lambda e: e['kind'] != 'folder')  # folders stay first
        if nights and not self.group:  # one night under another, each with its frames
            shelf = []
            for e in rows:
                frames, title = nights.get(e['relativePath']), signs.shown_name(e)
                closed = title in self.closed
                shelf += [dict(kind='group', relativePath='', displayName=title, count=len(frames), members=frames, closed=closed, night=e)] if frames else [e]
                shelf += sorted(frames, key=lambda f: self._value(f, 'clock') or f['name']) if frames and not closed else []
            return shelf
        if not self.group:
            return rows
        groups = {}
        for e in rows:
            groups.setdefault(self._group_of(e), []).append(e)
        rows = []
        for (_, title), members in sorted(groups.items(), key=lambda g: g[0][0]):
            closed = title in self.closed
            rows += [dict(kind='group', relativePath='', displayName=title, count=len(members), members=members, closed=closed), *(members if not closed else ())]
        return rows

    def fill(self, chosen=None):
        self._calm()
        tiles = self.view != 'details'
        view = self.thumbs if tiles else self.details
        chosen, place = {(e.get('archiveId'), e['relativePath']) for e in (self.chosen() if chosen is None else chosen)}, (self.archive, self.relative)
        scroll = view.verticalScrollBar().value() if place == self.filled else None
        moved, self.filled = place != self.filled, place
        for w in (self.details, self.thumbs):
            w.blockSignals(True)
            w.clearSelection()  # at once: clear() alone reports the choice anew for every removed row
            w.clear()
        level = 'files' if self.found else self.here
        if level != self.level:
            self.level, moved = level, True
            if self.sort not in self.columns():
                self.sort = 'name'
            if self.group == 'where' and not self.joined:
                self.group = None
            self.apply_columns()
        items, rows = [], self.visible()
        self.rows = rows
        self.details.setColumnHidden(len(COLUMNS), not self.found)
        for i, e in enumerate(rows):  # an item has its number and its name; the rest is found by Rows for what is in sight
            name = e['displayName'] if e['kind'] == 'group' else self.name_of(e)
            item, at = (QListWidgetItem(name), ()) if tiles else (QTreeWidgetItem([name]), (0,))  # only the view in sight is filled; set_view() fills the other
            item.setData(*at, Qt.UserRole, i)
            if e['kind'] == 'group':
                item.setFlags(Qt.ItemIsEnabled)
            else:
                item.setFlags(item.flags() | Qt.ItemIsEditable)
            items.append(item)
        if tiles:
            self.thumbs.setUniformItemSizes(self.view != 'list' and len({e['kind'] if e['kind'] in ('folder', 'group') else 'file' for e in rows}) == 1)
            for item in items:
                self.thumbs.addItem(item)
        else:
            self.details.addTopLevelItems(items)
            for item, e in zip(items, rows):
                if e['kind'] == 'group':
                    item.setFirstColumnSpanned(True)
            if items and moved:
                self._fit_columns()
        self._count()
        self._choose(view, [i for i, e in enumerate(rows) if e['kind'] != 'group' and (e.get('archiveId'), e['relativePath']) in chosen])
        if scroll is not None:  # after the choice, which scrolls to its first row
            view.doItemsLayout()
            view.verticalScrollBar().setValue(scroll)
        for w in (self.details, self.thumbs):
            w.blockSignals(False)
        if chosen:
            self._selection()
        else:
            self._buttons()
        self.scrolled.start()

    @staticmethod
    def _choose(view, numbers):
        """Choose rows by number, runs of neighbours at once (one by one is slow for thousands)."""
        if not numbers:
            return
        model, choice, start = view.model(), QItemSelection(), numbers[0]
        for i, following in zip(numbers, [*numbers[1:], None]):
            if following != i + 1:
                choice.select(model.index(start, 0), model.index(i, 0))
                start = following
        view.selectionModel().setCurrentIndex(model.index(numbers[0], 0), QItemSelectionModel.NoUpdate)
        view.selectionModel().select(choice, QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)

    def _thumbnails(self):
        """Pictures only for what is in sight; the others get theirs when scrolled to."""
        if self.view in ('details', 'list'):
            return
        area, delegate = self.thumbs.viewport().rect(), self.thumbs.itemDelegate()
        for i in range(self.thumbs.count()):
            item, e = self.thumbs.item(i), self.rows[i]
            ident = e.get('id') or (self.stacks.get(self._object(e)) if e['kind'] == 'folder' else None)
            if not ident or item.data(ASKED) or not area.intersects(self.thumbs.visualItemRect(item)):
                continue
            if not self.app.catalog.here(ident):
                continue  # a look at a folder must not bring all of it from another computer
            item.setData(ASKED, True)
            wide = 68 if self.view == 'rows' else delegate.tile(e['kind'] != 'folder')[2]
            edge = int(wide * self.devicePixelRatio() * 1.8)  # an upright picture fills the width too
            def done(pixmap, item=item):
                if self.view == 'rows' and pixmap.height() > pixmap.width():  # so that nearly all of it is seen in the low row
                    pixmap = pixmap.transformed(QTransform().rotate(90))
                try:
                    item.setData(PICTURE, pixmap)
                except RuntimeError:
                    pass  # the list was redrawn meanwhile
            self._load_picture(dict(e, id=ident), edge, done)

    def set_sort(self, key, ascending=None):
        self.sort = key
        if ascending is not None:
            self.ascending = ascending
        self._tick()
        self.fill()

    def _header_sort(self, column):
        if column < len(COLUMNS):  # not the folder of a found file
            key = COLUMNS[column][0]
            self.set_sort(key, not self.ascending if key == self.sort else True)

    def set_view(self, key):
        chosen = self.chosen()
        self.view, album = key, key in ALBUM
        self.thumbs.setViewMode(QListWidget.IconMode if album else QListWidget.ListMode)  # resets the rest, so it is first
        self.thumbs.setFlow(QListWidget.LeftToRight if album else QListWidget.TopToBottom)
        self.thumbs.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded if key == 'list' else Qt.ScrollBarAlwaysOff)
        self.thumbs.setVerticalScrollMode(QAbstractItemView.ScrollPerItem if key == 'list' else QAbstractItemView.ScrollPerPixel)
        self.thumbs.setWrapping(key != 'rows')
        self.thumbs.setTextElideMode(Qt.ElideMiddle)
        self.thumbs.setResizeMode(QListWidget.Adjust)
        self.thumbs.setMovement(QListWidget.Static)
        self.thumbs.viewport().setAcceptDrops(True)  # Static turns it off
        self.thumbs.setIconSize(QSize(18, 18))
        self.stack.setCurrentWidget(self.details if key == 'details' else self.thumbs)
        self._tick()
        self.fill(chosen)
        if key == 'details':
            self._fit_columns()
        if album and self.here == 'nights' and self.inside is None and not self._ticket:
            self.go(self.archive, self.relative, quiet=True)  # the nights are shown with their frames

    def toggle_tree(self):
        self.tree_on = not self.tree_on
        self.tree.setVisible(self.tree_on)
        self._follow()
        self._tick()

    def apply_columns(self):
        """The columns of this kind of folder, without those the user hid, here or in Settings → Архиви (the name always stays)."""
        level, hidden, self.fitting = self.level or 'files', self._hidden_columns(), True
        self.details.setHeaderLabels([*(TITLES.get((level, key), title) for key, title in COLUMNS), 'Папка'])
        for at, (key, _) in enumerate(COLUMNS):
            self.details.headerItem().setTextAlignment(at, (Qt.AlignRight if key in NUMBERS else Qt.AlignLeft) | Qt.AlignVCenter)
            if at:
                self.details.setColumnHidden(at, not (key in self.columns() and shown(key, hidden)))
        self.fitting = False
        self._tick()

    # Selection and actions --------------------------------------------------------------
    def chosen(self):
        if self.view != 'details':
            return [self.rows[i.data(Qt.UserRole)] for i in self.thumbs.selectedItems()]
        return [self.rows[i.data(0, Qt.UserRole)] for i in self.details.selectedItems()]

    def chosen_ids(self):
        return [e['id'] for e in self.chosen() if e.get('id')]

    def chosen_files(self):
        """The chosen files, with a chosen folder (a night, an object…) standing for all files in it."""
        ids = []
        for e in self.chosen():
            if e.get('id'):
                ids.append(e['id'])
            elif e['kind'] == 'folder':
                try:
                    ids.extend(self.joint.ids_under(dict(e, archiveId=self.of(e))))
                except Exception:
                    pass
        return list(dict.fromkeys(ids))

    def _buttons(self):
        some = bool(self.stack.currentWidget().selectedItems())
        archives = {self.of(e) for e in self.chosen()} if some and self.joined else {self.archive or ''}
        own = not any(map(is_foreign, archives))  # nothing is changed on another computer
        for b in (self.b_cut, self.b_copy, self.b_rename, self.b_group, self.b_trash):
            b.setEnabled(some and (own or b is self.b_copy and len(archives) == 1))
        self.b_paste.setEnabled(self.can_paste)

    def _choice_changed(self):
        self.note = ''
        self._buttons()
        self.choosing.start()

    def _selection(self):
        self._buttons()
        self._count()
        self.selectionChanged.emit(self.chosen_files())
        if not self.preview.isHidden():
            self._describe()
        self.passed.set()
        self.near.start()

    def _look_ahead(self):
        """The small copies of the chosen frame of another computer and of those beside it, before it is opened."""
        chosen = self.chosen()
        if len(chosen) != 1 or not chosen[0].get('id') or not is_foreign(chosen[0]['archiveId']):
            return
        at, self.passed = next((i for i, e in enumerate(self.rows) if e is chosen[0]), 0), threading.Event()
        near = [self.rows[i] for i in (at, at + 1, at + 2, at - 1) if 0 <= i < len(self.rows)]
        idents, passed = [e['id'] for e in near if e.get('id') and is_foreign(e.get('archiveId', ''))], self.passed
        background(lambda: self.app.catalog.look_ahead(idents, passed))

    def activate(self, e, builtin=False):
        """Open an entry: a file with the program chosen for its type, and with this one when none is (or `builtin`)."""
        from Backend.Tools import open_with
        if e['kind'] == 'group':
            self.closed ^= {e['displayName']}
            self.fill()
        elif e['kind'] == 'folder':
            self.go(self.of(e), e['relativePath'])
        elif e['kind'] in ('analysis', 'link'):
            path = str(self.app.catalog.root(self.of(e)) / e['relativePath'])
            (self.openAnalysis if e['kind'] == 'analysis' else self.openLink).emit(path)
        else:
            exe = None if builtin else self._default_program(e)
            if e.get('id') and not exe:
                self.openFrame.emit(e['id'], e['displayName'])
                return
            try:
                path = self.file_path(e)
            except (OSError, ValueError) as error:  # gone, or the other computer does not answer
                QMessageBox.warning(self, e['displayName'], str(error))
                return
            if exe:
                try:
                    open_with.launch(dict(exe=exe, command=f'"{exe}" "%1"'), [path])
                except OSError as error:
                    QMessageBox.warning(self, 'Отвори с', f'Програмата не се пусна: {error}')
            else:  # a table, a video, notes…: with the program Windows opens it with
                open_with.start(path)

    def open_chosen(self):
        """Enter: one folder is entered; of several, the files are opened (up to 12, as from the menu)."""
        chosen = self.chosen()
        for e in chosen if len(chosen) == 1 else [e for e in chosen if e['kind'] != 'folder'][:12]:
            self.activate(e)

    def new_tab(self, archive=None, relative=''):
        """A tab for a folder; Ctrl+T: for the open one."""
        if self.archive is None:
            return
        key = max(self.places) + 1
        self.places[key] = dict(place=(archive, relative) if archive else (self.archive, self.relative), folders=self.history.new_folders())
        self.tab_row.show()
        self.tabs.blockSignals(True)  # shown once it has its number
        self.tabs.setTabData(at := self.tabs.addTab(''), key)
        self.tabs.blockSignals(False)
        self.tabs.setCurrentIndex(at)

    def _tab_shown(self, at):
        tab = self.places.get(self.tabs.tabData(at))
        if tab:
            archive, relative = tab['place']
            self.history.use_folders(tab['folders'])
            self._ways()
            self.go(archive, self._nearest(archive, relative))

    def _over_tab(self, event):
        """The dragged entries held over a tab open it, so that they can be let go inside."""
        if event.type() in (QEvent.DragEnter, QEvent.DragMove):
            at = self.tabs.tabAt(event.position().toPoint())
            if event.type() == QEvent.DragEnter or at != self.hovered:
                self.hovered = at
                self.over_tab.start()
            self.say('')
            event.setAccepted(event.type() == QEvent.DragEnter)  # entered, so that it hears where the mouse goes next
        else:
            self.over_tab.stop()

    def next_tab(self, step=1):
        self.tabs.setCurrentIndex((self.tabs.currentIndex() + step) % self.tabs.count())

    def close_tab(self, at=None):
        at = self.tabs.currentIndex() if at is None else at
        if self.tabs.count() > 1 and at >= 0:
            key = self.tabs.tabData(at)
            self.tabs.removeTab(at)
            del self.places[key]
            self.tab_row.setVisible(self.tabs.count() > 1)

    # The list as in Explorer --------------------------------------------------------------
    def set_group(self, key):
        self.group, self.closed = key or None, set()
        self._tick()
        self.fill()

    def _group_clicked(self, e):
        """A click on a group's header chooses its files; on its arrow it closes or opens it."""
        if e['kind'] != 'group':
            return
        view = self.stack.currentWidget()
        if view.viewport().mapFromGlobal(QCursor.pos()).x() < 22:
            self.activate(e)
        else:
            members = {id(member) for member in e['members']}
            self._choose(view, [i for i, row in enumerate(self.rows) if id(row) in members])

    def _hidden_columns(self):
        custom = (self.app.settings.value.get('preferences') or {}).get('customization') or {}
        return set(custom.get('hiddenColumns') or [])

    def _columns_menu(self, pos):
        """Right click on the header, as in Explorer: which columns are shown, and all fitted to their text."""
        menu, hidden, settings = QMenu(self), self._hidden_columns(), self.app.settings
        def toggle(key):
            custom = settings.value.setdefault('preferences', {}).setdefault('customization', {})
            custom['hiddenColumns'] = sorted(hidden ^ {toggled(key)})
            settings.save()
            self.apply_columns()
            self.fill()
            self._fit_columns()
        def fit():
            self.widths.pop(self.level, None)
            self._fit_columns()
        menu.addAction('Побери ширините', fit)
        menu.addSeparator()
        for key in self.columns():
            a = menu.addAction(TITLES.get((self.level, key), dict(COLUMNS)[key]), lambda k=key: toggle(k))
            a.setCheckable(True)
            a.setChecked(shown(key, hidden))
            a.setEnabled(key != 'name')
        menu.exec(self.details.header().mapToGlobal(pos))

    def _column_moved(self, at, _, width):
        if not self.fitting and width and at < len(COLUMNS):
            self.widths.setdefault(self.level, {})[COLUMNS[at][0]] = width
            self.refit.start()

    def _fit_columns(self):
        """Each column as wide as its text, or as the user made it; the name has the rest."""
        self.fitting, own = True, self.widths.get(self.level, {})
        cells, head = self.details.fontMetrics(), self.details.header().fontMetrics()
        for at in range(1, len(COLUMNS) + 1):
            if not self.details.isColumnHidden(at):
                key = COLUMNS[at][0] if at < len(COLUMNS) else ''
                title = head.horizontalAdvance(self.details.headerItem().text(at)) + (14 if key == self.sort else 0)
                wide = (lambda e: signs.computers_width(cells, self.where(e))) if key == 'where' else lambda e: cells.horizontalAdvance(self.text(e, at))
                text = max((wide(e) for e in self.rows[:200] if e['kind'] != 'group'), default=0)
                self.details.setColumnWidth(at, own.get(key) or max(title, text + (16 if key == 'judged' else 0), 58 if key == 'judged' else 0) + 14)  # the dot; the bar
        self.fitting = False
        self._fit_name()

    def _fit_name(self):
        """The name takes what the other columns leave (the folder of a found file may go out of sight)."""
        self.fitting = True
        others = sum(self.details.columnWidth(at) for at in range(1, len(COLUMNS)) if not self.details.isColumnHidden(at))
        need = max((self.details.fontMetrics().horizontalAdvance(self.text(e, 0)) for e in self.rows[:200] if e['kind'] != 'group'), default=0) + 40
        self.details.setColumnWidth(0, self.widths.get(self.level, {}).get('name') or max(min(need, 180), self.details.viewport().width() - others))
        self.fitting = False

    def _count(self):
        rows, chosen, files = [e for e in self.rows if e['kind'] != 'group'], self.chosen(), 0
        if self.found and self.found_total > len(self.found):
            text = f'Намерени: {self.found_total} · показани са първите {len(rows)}'
        elif self.search.text().strip():
            text = f"{len(rows)} елемента · {sum(e['kind'] != 'folder' for e in rows)} файла"
        else:
            sums, folders = self.sums or {}, sum(e['kind'] == 'folder' for e in self.entries)
            files = len(self.entries) - folders
            words = {'objects': ('обект', 'обекта'), 'nights': ('нощ', 'нощи'), 'dark': ('експозиция', 'експозиции')}.get(self.here, ('папка', 'папки'))
            good = self.here == 'files' and sum(self.decisions.get(e.get('id')) == 'approved' for e in self.entries)
            parts = [folders and signs.count(folders, *words), files != sums.get('frames') and files and signs.count(files, 'файл', 'файла'),
                     sums.get('frames') and signs.count(sums['frames'], 'кадър', 'кадъра'), sums.get('exposure') and self.here not in kinds.CALIBRATION and signs.span(sums['exposure']),
                     self.here in ('nights', 'files') and (sums.get('info') or {}).get('filter'), good and f"{tr('одобрени')} {good}"]
            text = ' · '.join(part for part in parts if part) or tr('Празна папка')
        if chosen:
            total = sum(float(self._value(e, 'time' if e['kind'] == 'folder' else 'exposure')) for e in chosen)
            text += f"   |   {tr('Избрани')}: " + ' · '.join(filter(None, (str(len(chosen)), total and signs.span(total), size_text(sum(e.get('bytes') or 0 for e in chosen)))))
        self.footer.setText(self.note or text)

    # The preview pane
    def toggle_preview(self):
        self.preview.setVisible(self.preview.isHidden())
        self._tick()
        if not self.preview.isHidden():
            self._describe()

    def _describe(self):
        chosen = self.chosen()
        if not chosen:
            return self.preview.show_rows('Избери кадър за бърз преглед.')
        size = size_text(sum(e.get('bytes') or 0 for e in chosen))
        if len(chosen) > 1:
            total = sum(self._value(e, 'exposure') for e in chosen if e.get('id'))
            return self.preview.show_rows(f'Избрани: {len(chosen)}', [('Размер', size), ('Експозиция', signs.span(total) if total else '')])
        e, info = chosen[0], chosen[0].get('info') or {}
        folder, details = e['kind'] == 'folder', e.get('details') or {}
        lit = self.role(e) == 'night' and kinds.moon(signs.night_of(e))
        rows = [('Тип', self.type_of(e)), ('Обект', info.get('object')), ('Нощ', '' if folder and not lit else signs.night_name(self._value(e, 'night'))), ('Час', self.clock(e)), ('Луна', f'{lit[0] * 100:.0f} %' if lit else ''),
                ('Кадри', details.get('frames') if folder else ''), ('Време', self.text(e, PLACE['time'])), ('Експ.', '' if folder else exposure_text(info.get('exposure'))), ('Къде', self.text(e, PLACE['where']) if self.joined else ''), ('Филтър', info.get('filter')), ('Телескоп', info.get('telescope')),
                ('Размер', size), ('Променен', f'{modified(e):%d.%m.%Y %H:%M}'), ('Подбор', WORDS.get(self.decisions.get(e.get('id'))))]
        title = signs.shown_name(e)
        self.preview.show_rows(title, [(name, tr(value) if name in ('Тип', 'Подбор') and value else value) for name, value in rows if value != title])
        self.preview.set_picture(signs.picture(self.role(e), 96, signs.night_of(e) if folder else ''))  # until its picture comes, or instead of one
        self.pictured.start()

    def _picture(self):
        chosen = self.chosen()
        ident = len(chosen) == 1 and (chosen[0].get('id') or self.stacks.get(self._object(chosen[0])))
        if ident:
            self._load_picture(dict(chosen[0], id=ident), 900, lambda pixmap: self.chosen() == chosen and self.preview.set_picture(pixmap))

    def _load_picture(self, e, edge, done):
        key = e['id'], e['modified'], edge
        if key in self.pictures:
            return done(self.pictures[key])

        def work():
            return base64.b64decode(self.app.viewer.preview_file(self.file_path(e), edge)['image'].split(',', 1)[1])

        def made(raw):
            if len(self.pictures) > 600:  # a few dozen MB of small pictures
                self.pictures.clear()
            pixmap = QPixmap.fromImage(QImage.fromData(raw))
            if edge < 900:
                self.pictures[key] = pixmap
            done(pixmap)
        background(work, made)

    # Long work: how far it is, and a button that stops it
    def wait(self, started, stoppable=False):
        """The answer of an archive task (called off the interface thread); meanwhile the footer shows its progress."""
        self.tasks[started['taskId']] = stoppable
        self.working.emit()
        try:
            return self.app.wait_task(started)
        finally:
            del self.tasks[started['taskId']]

    def stop(self):
        for task in [task for task, stoppable in self.tasks.items() if stoppable]:
            self.stopped = True
            self.app.jobs.cancel(task)

    def _progress(self):
        task = self.app.jobs.tasks.get(next(iter(self.tasks), None))  # the others wait for the first
        self.bar_done.setVisible(bool(task))
        self.b_stop.setVisible(any(self.tasks.values()))
        if task:
            self.bar_done.setValue(round(task['progress'] * 100))
            self.footer.setText(f"{task['phase']} · {task.get('done', 0)} / {task.get('total', 0)}")
        else:
            self.watching.stop()

    # Renaming in place
    renaming = alone = False

    def may_rename(self, e):
        """A slow second click renames only the one chosen entry; F2 also several."""
        return e['kind'] not in ('group', 'link', 'analysis') and (self.renaming or self.alone) and not is_foreign(self.of(e) or '')

    def rename_entries(self, chosen, name):
        """The typed name for these entries; several get "name (1)", "name (2)"… as in Explorer."""
        name, catalog = name.strip(), self.app.catalog
        if not name or not chosen or len(chosen) == 1 and name == chosen[0]['name']:
            return
        archive = chosen[0]['archiveId']
        kinds = {Path(e['name']).suffix.lower() for e in chosen if e['kind'] != 'folder'} - {''}
        stem = Path(name).stem if Path(name).suffix.lower() in kinds else name
        steps = []  # (folder, old name, new name, which file it is)
        def identity(folder, name):  # by size and time: a file that another undo put back is a new one on the disk
            path = catalog.root(archive) / folder / name
            stat = path.stat() if path.exists() else None
            return 'folder' if path.is_dir() else stat and (stat.st_size, stat.st_mtime_ns)
        def work():
            names, n = [], 0
            for e in chosen:
                (folder, _, old), new = e['relativePath'].rpartition('/'), name
                while len(chosen) > 1:  # the next number that is free
                    n += 1
                    new = f"{stem} ({n}){Path(old).suffix if e['kind'] != 'folder' else ''}"
                    if new.casefold() == old.casefold() or not (catalog.root(archive) / folder / new).exists():
                        break
                names.append((e['relativePath'], folder, old, new))
            for relative, folder, old, new in sorted(names, key=lambda n: n[0].count('/'), reverse=True):  # what is in a chosen folder goes before it
                if new != old:
                    new = catalog.rename(archive, relative, new)['name']
                    steps.append((folder, old, new, identity(folder, new)))
        def run(back):
            done = []
            def move(folder, here, there):
                catalog.rename(archive, f'{folder}/{here}' if folder else here, there)
            try:
                for folder, here, there, file in [(folder, new, old, file) for folder, old, new, file in reversed(steps)] if back else steps:
                    if identity(folder, here) != file:
                        raise ValueError('Файлът или папката е сменен. Преименуването е спряно.')
                    move(folder, here, there)
                    done.append((folder, there, here))
            except Exception:  # all or nothing
                for step in reversed(done):
                    move(*step)
                raise
        def finished(error=None):
            self.load()
            if steps:
                self.record(f"преименуване: {steps[0][1] if len(steps) == 1 else len(steps)}", lambda: run(True), lambda: run(False))
            if error:
                QMessageBox.warning(self, 'Преименувай', error)
        background(work, lambda _: finished(), finished)

    # The program that opens a type of file
    def _default_program(self, e):
        """The user's own choice for this type, or None: this program (Windows' one for files it cannot show)."""
        exe = (self.app.settings.value.get('openWith') or {}).get(Path(e['name']).suffix.lower())
        return exe if exe and Path(exe).is_file() else None

    def _set_default(self, suffix, exe):
        chosen = dict(self.app.settings.value.get('openWith') or {})
        chosen.pop(suffix, None)
        if exe:
            chosen[suffix] = exe
        self.app.settings.value['openWith'] = chosen
        self.app.settings.save()

    def _drag_icon(self, view):
        """The picture of the frame under the mouse, or its icon in the lists without pictures."""
        e, item = self.dragged[0], view.currentItem()
        if self.view not in ('details', 'list') and item and item.data(PICTURE):
            return QIcon(item.data(PICTURE))
        return signs.icon(self.role(e), 56, signs.night_of(e) if e['kind'] == 'folder' else '')

    def say(self, text):
        """What letting the dragged entries go here will do, under the mouse."""
        self.drag.setPixmap(drag_picture(self.dragged_icon, len(self.dragged), tr(text) if text else '', self.devicePixelRatio()))

    def show_information(self):
        chosen = self.chosen()
        if len(chosen) == 1 and chosen[0]['kind'] not in ('link', 'analysis'):
            from Interface import archive_menu
            archive_menu.information(self, chosen[0])

    def _context(self, view, pos):
        """The right-click menu (Interface/archive_menu.py): of the chosen, or of the open folder on empty space."""
        if not self.archive:
            return
        if view.itemAt(pos) is None:
            view.clearSelection()
        from Interface import archive_menu
        archive_menu.build(self, self.chosen()).exec(view.viewport().mapToGlobal(pos))

    def file_path(self, e):
        catalog = self.app.catalog
        if e.get('id'):
            return frame_path(catalog, e['id'])
        archive = self.of(e)
        return catalog.resolve(archive, e['relativePath']) if catalog.is_reference(archive) else catalog.root(archive) / e['relativePath']

    def _open_with(self, files, parent):
        """"Отвори с ▸" as in Explorer: this program and those Windows knows for the file type, then the user's own
        from "Пусни програма", then the Windows window. The ticked one opens the type from now on."""
        from PySide6.QtCore import QFileInfo
        from PySide6.QtWidgets import QFileDialog, QFileIconProvider
        from Backend.Tools import open_with
        menu, provider = QMenu('Отвори с', parent), QFileIconProvider()
        def paths():
            return [self.file_path(e) for e in files]  # only when a program is chosen: a foreign frame is brought then
        suffix = Path(files[0]['name']).suffix.lower()
        default, inside = self._default_program(files[0]), bool(files[0].get('id'))
        def guarded(work):
            try:
                work()
            except Exception as error:
                QMessageBox.warning(self, 'Отвори с', f'Програмата не се пусна: {error}')
        try:
            known = open_with.handlers(suffix)
        except Exception:
            known = []
        always = QMenu(f'Винаги отваряй {suffix} с', menu)
        def add(name, exe, run, icon):
            """One program: in the menu it opens the files now, in the lower menu it becomes the default."""
            a = menu.addAction(icon, name + ('  · по подразбиране' if exe == default else ''), lambda: guarded(run))
            a.setToolTip(exe or '')
            always.addAction(name, lambda: self._set_default(suffix, exe)).setCheckable(True)  # no icon: it would hide the tick
            always.actions()[-1].setChecked(exe == default)
        if inside:
            add('Astro Archive', None, lambda: [self.activate(e, builtin=True) for e in files[:12]], QIcon(ASSETS + '/logo.ico'))
        else:
            add('Програмата на Windows', None, lambda: open_with.start(paths()[0]), QIcon())
        if default and default.lower() not in {h['exe'].lower() for h in known}:
            known.append(dict(name=open_with.description(default), exe=default, command=f'"{default}" "%1"'))
        for h in known:
            add(h['name'], h['exe'], lambda h=h: open_with.launch(h, paths()), provider.icon(QFileInfo(h['exe'])))
        executables = {p['id']: p.get('executable', '') for p in self.app.settings.value.get('programs', [])}
        own = [p for p in self.app.tool_programs.list()['programs'] if executables.get(p['id'], '').lower() not in {h['exe'].lower() for h in known}]
        ids = [e['id'] for e in files if e.get('id')]
        for program in own:
            exe = executables.get(program['id'], '')
            add(program['name'] + ('  · само стакове' if program['stacksOnly'] else ''), exe, lambda i=program['id']: self.app.tool_programs.run(i, ids), provider.icon(QFileInfo(exe)))
        menu.addSeparator()
        other = menu.addAction('Избери друга програма…', lambda: guarded(lambda: open_with.choose_other(paths()[0])))
        other.setEnabled(len(files) == 1)  # the Windows window takes one file
        if len(files) > 1:
            other.setToolTip('Прозорецът на Windows приема един файл.')
        if suffix:
            always.addSeparator()
            def pick():
                exe, _ = QFileDialog.getOpenFileName(self, 'Програма', '', 'Програми (*.exe)')
                if exe:
                    self._set_default(suffix, str(Path(exe)))
            always.addAction('Друга програма…', pick)
            menu.addMenu(always)
        return menu

    def record(self, name, *steps, replaced=()):
        """A step for Ctrl+Z and Ctrl+Y (undo, redo): its work runs off the interface thread, then the archive is shown anew.
        Files that were `replaced` come back from the trash after the undo and go there again before the redo."""
        def both(first, second, reverse):
            def step():
                first()
                try:
                    second()
                except Exception:  # all or nothing
                    reverse()
                    raise
            return step
        if replaced:
            (undo, redo), (back, again) = steps, self._trash_steps(dict(entries=replaced))
            steps = both(undo, back, redo), both(again, redo, back)
        self.history.record(name, *(lambda step=step: (settle(step), self.load()) for step in steps))

    def decide(self, decision):
        ids = self.chosen_ids()
        if not ids:
            return
        before, after = {i: self.decisions.get(i) for i in ids}, dict.fromkeys(ids, decision)
        def apply(values):
            for value in set(values.values()):
                self.app.catalog.decide([i for i in ids if values[i] == value], value)
        apply(after)
        self.refresh()
        self.record(f'подбор: {WORDS[decision]}', lambda: apply(before), lambda: apply(after))

    def new_folder(self):
        if not self.archive:
            return
        if is_foreign(self.archive):
            return QMessageBox.information(self, 'Нова папка', 'Архивът е на друг компютър и е само за четене.')
        name, ok = QInputDialog.getText(self, 'Нова папка', 'Име на папката')
        if not ok or not name.strip():
            return
        place = dict(archiveId=self.archive, relativePath=self.relative, name=name.strip())
        create = lambda: self.app.call('archive.folder.create', place)
        try:
            folder = self.app.catalog.root(self.archive) / create()['relativePath']
        except Exception as error:
            QMessageBox.warning(self, 'Нова папка', str(error))
            return
        def remove():
            if folder.exists():  # moving back what was put in it removes it too
                if any(folder.iterdir()):
                    raise ValueError('Папката вече не е празна. Отмяната е спряна.')
                folder.rmdir()
        self.load()
        self.record(f'нова папка: {name.strip()}', remove, create)

    def rename(self):
        """F2: the name is edited in its place, as in Explorer."""
        view = self.stack.currentWidget()
        item = view.currentItem() if view.currentItem() in view.selectedItems() else next(iter(view.selectedItems()), None)
        if item:
            view.setCurrentItem(item, 0, QItemSelectionModel.NoUpdate) if view is self.details else view.setCurrentItem(item, QItemSelectionModel.NoUpdate)
            self.renaming = True
            try:
                view.editItem(item)
            finally:
                self.renaming = False

    def remember(self, kind):
        if not self.chosen():
            return
        self.clip = (kind, self.of(self.chosen()[0]), [e['relativePath'] for e in self.chosen()])
        # Windows gets the files too, always as a copy: nothing outside the archive may move an original.
        self.clip_mark = uuid.uuid4().hex.encode()
        data = self._files_data(self.chosen())
        data.setData(CLIP, self.clip_mark)
        QGuiApplication.clipboard().setMimeData(data)
        self.footer.setText(('Изрязани' if kind == 'cut' else 'Копирани') + f': {len(self.clip[2])}')

    def _files_data(self, entries):
        """The entries as files for other programs. A shared archive's files are on another computer: none."""
        data, catalog, archives = QMimeData(), self.app.catalog, {self.of(e) for e in entries}
        try:
            archive, *more = archives
            if more or is_foreign(archive) or self._settings(archive).get('sharedSource'):
                paths = []
            elif catalog.is_reference(archive):
                paths = [self.file_path(e) for e in entries if e['kind'] != 'folder']
            else:
                root = catalog.root(archive)
                paths = [root / e['relativePath'] for e in entries]
        except Exception as error:  # an original that is gone: inside the archive the clip still works
            paths = []
            self.footer.setText(str(error))
        if paths:
            data.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
        return data

    def _copied(self):
        """What is on the Windows clipboard (Qt answers None when it cannot be read)."""
        return QGuiApplication.clipboard().mimeData() or QMimeData()

    def _own_clip(self):
        return bool(self.clip) and self._copied().data(CLIP).data() == self.clip_mark

    def _clipboard(self):
        """Something was copied, here or in any other program."""
        self.can_paste = self._own_clip() or self._copied().hasUrls()
        self._buttons()

    def paste(self):
        """What was cut or copied here, or files copied in Explorer: those of an archive are copied
        inside it, all others go through the import window."""
        if not self.archive:
            return
        if self._own_clip():
            self._put(*self.clip, self.archive, self.relative)
            return
        paths = [Path(u.toLocalFile()) for u in self._copied().urls() if u.isLocalFile()]
        paths = [p for p in paths if p.exists()]
        if not paths:
            return
        from Interface.archive_menu import locate
        places = [locate(self, p) for p in paths]
        if None not in places and len({archive for archive, _ in places}) == 1:
            relatives = [(folder + '/' if folder else '') + p.name for (_, folder), p in zip(places, paths)]
            self._put('copy', places[0][0], relatives, self.archive, self.relative)
        else:
            self.import_files([str(p) for p in paths])

    def _start_drag(self, view):
        """Dragging out gives other programs a copy, never the original; inside the archive see _drag_over."""
        self.dragged = self.chosen()
        if not self.dragged:
            return
        self.drag = QDrag(view)
        self.drag.setMimeData(self._files_data(self.dragged))
        self.drag.setHotSpot(QPoint(12, 30))
        self.dragged_icon = self._drag_icon(view)
        self.say('')
        try:
            self.drag.exec(Qt.CopyAction)
        finally:
            self.dragged = []

    def _entry_at(self, view, pos):
        item = view.itemAt(pos)
        return self.rows[item.data(0, Qt.UserRole) if view is self.details else item.data(Qt.UserRole)] if item else None

    def _drop_place(self, view, pos):
        """(archive, folder) under the mouse, when the dragged entries may go there."""
        if view is self.tree:
            item = view.itemAt(pos)
            place = item and item.data(0, Qt.UserRole)
        else:  # a folder, or beside the folders: the open one
            e = self._entry_at(view, pos)
            place = (e['archiveId'], e['relativePath']) if e and e['kind'] == 'folder' else (self.archive, self.relative)
        origin = self.of(self.dragged[0])
        if any(self.of(e) != origin for e in self.dragged):
            return None  # from several computers: they only open beside the archive
        if place and place[0] in self.joint.members(origin):
            folder, sources = place[1], [e['relativePath'] for e in self.dragged]
            if not folder and place[0] == origin or any((folder + '/').startswith(s + '/') for s in sources) or all(s.rpartition('/')[0] == folder for s in sources):
                return None  # onto itself, or where they already are
        return place

    def _drag_over(self, view, event):
        """The dragged entries over the list or the tree: dropped on a folder they move there, with Ctrl they are copied."""
        if event.type() == QEvent.DragLeave:
            self.say('+ Копирай · оригиналът остава в архива')  # out of the program every drop is a copy
            return True
        pos = event.position().toPoint()
        place = self._drop_place(view, pos)
        if not place:
            self.say('')
            event.setAccepted(event.type() == QEvent.DragEnter)  # entered, so that it hears where the mouse goes next
            return True
        event.setDropAction(Qt.CopyAction)  # the only one offered, so that no other program moves an original
        event.accept()
        archive, folder = place
        kind = 'copy' if event.modifiers() & Qt.ControlModifier or is_foreign(self.dragged[0]['archiveId']) or is_foreign(archive) else 'cut'
        if event.type() == QEvent.Drop:
            origin, relatives = self.dragged[0]['archiveId'], [e['relativePath'] for e in self.dragged]
            QTimer.singleShot(0, self, lambda: self._put(kind, origin, relatives, archive, folder))  # once the mouse is free
        else:
            if item := view.itemAt(pos):
                view.scrollToItem(item)
            name = ' › '.join(folder.split('/')[-2:]) or next(a['name'] for a in self.archives() if a['id'] == archive)  # a night alone would not say whose it is
            self.say(f'+ Копирай в „{name}“' if kind == 'copy' else f'→ Премести в „{name}“ · с Ctrl копира')
        return True

    def _put(self, kind, archive, relatives, target, folder):
        """Move ('cut') or copy entries of one archive into a folder, with a step back for it. When the folder does
        not match the frames, the user says whether their information follows it; when names are taken, what happens to each."""
        if is_foreign(archive):
            return self._take(archive, relatives, target)
        if is_foreign(target):
            if self._settings(target).get('writable'):
                source = self.app.catalog.root(archive)
                return self.import_files([str(source / r) for r in relatives], target)
            return QMessageBox.information(self, 'Постави', 'Другият компютър не приема файлове в архива си.')
        from Interface import conflicts
        ask = dict(archiveId=archive, relativePaths=relatives, targetArchiveId=target, targetRelativePath=folder, copy=kind == 'copy')
        def plan(**answer):
            ask.update(answer)
            self.stopped = False
            self.footer.setText('Поставяне…')
            background(lambda: self.wait(self.app.task('archive', 'Поставяне', lambda cancel, progress: self.app.preview_archive_entries(ask, True, cancel, progress), 'important'), stoppable=True), planned, failed)
        def planned(plan_):
            changes, unplaced = plan_['changes'], plan_.get('unplaced')
            if 'keep' not in ask and (unplaced or changes and self.app.call('archive.paste.setting', {})['ask'] is not False):
                keep = self._ask_information(kind, changes, unplaced)
                return self.refresh() if keep is None else plan(keep=keep)
            taken = plan_.get('conflicts')
            if taken and 'choices' not in ask:
                choices = conflicts.ask(self, taken, folder.rpartition('/')[2])
                left_out = choices is not None and len(taken) == plan_['count'] and set(choices.values()) == {'skip'}
                return self.refresh() if choices is None or left_out else plan(choices=choices)
            background(lambda: self.wait(self.app.call('archive.metadata.commit', dict(token=plan_['token'], confirmed=True)), stoppable=True), done, failed)
        def done(result):
            if self.clip == ('cut', archive, relatives) and self._own_clip():  # moved: there is nothing left to paste
                self.clip = None
                QGuiApplication.clipboard().clear()
            self.load()
            if result.get('token'):  # not for an empty folder
                (self.record_move if kind == 'cut' else self._record_copy)(result, f"{'преместване' if kind == 'cut' else 'копиране'}: {len(relatives)}")
        def failed(error):
            if self.stopped:  # everything done so far was put back
                self.note = 'Спряно. Файловете са както преди.'
                return self._count()
            self.refresh()
            QMessageBox.warning(self, 'Постави', error)
        plan()

    def _take(self, archive, relatives, target):
        """Frames of another computer are copied into an own archive, which sorts them by its own structure."""
        def say(text):
            self.load()
            self.note = text
            self._count()
        def done(result):
            new, known, bad = (len(result[k]) for k in ('imported', 'duplicates', 'errors'))
            say(f'Изтеглени: {new}' + (f' · вече ги има: {known}' if known else '') + (f' · неуспешни: {bad}' if bad else ''))
            if bad:
                QMessageBox.warning(self, 'Постави', result['errors'][0]['problem'])
        def failed(error):
            say('Спряно. Изтегленото дотук е в архива.' if self.stopped else '')
            if not self.stopped:
                QMessageBox.warning(self, 'Постави', error)
        self.stopped = False
        self.footer.setText('Изтегляне от другия компютър…')
        started = self.app.take_frames(dict(archiveId=archive, relativePaths=relatives, targetArchiveId=target))
        background(lambda: self.wait(started, stoppable=True), done, failed)

    def _ask_information(self, kind, changes, unplaced=None):
        """The frames do not match the folder: True leaves the files as they are, False writes the folder's values in them, None stops.
        When it cannot be told from the folder what they should be (`unplaced` says why), they can only stay as they are."""
        verb = 'копирай' if kind == 'copy' else 'премести'
        box = QMessageBox(QMessageBox.Question, 'Постави', unplaced or 'Кадрите не съвпадат с тази папка.\n' + '\n'.join(changes[:8]), parent=self)
        box.setInformativeText(f'„Само {verb}“ не променя файловете.' + ('' if unplaced else ' Другият избор записва новите стойности и в самите файлове.'))
        keep = box.addButton(f'Само {verb}', QMessageBox.AcceptRole)
        change = None if unplaced else box.addButton(f'{verb.capitalize()} и смени', QMessageBox.AcceptRole)
        box.addButton('Отказ', QMessageBox.RejectRole)
        box.setDefaultButton(keep)
        box.exec()
        return {change: False, keep: True}.get(box.clickedButton())

    def record_move(self, result, name):
        """Ctrl+Z for a finished move or edit: the saved originals go back (ArchiveEditor.undo); undoing
        the undo does it again. Each step answers with the token of its own reverse."""
        if not result.get('token'):  # an empty folder, or an archive without files of its own
            return
        state = dict(archiveId=result['archiveId'], token=result['token'])
        def step():
            done = self.wait(self.app.call('archive.edit.undo', state))
            state.update(archiveId=done['archiveId'], token=done['token'])
        self.record(name, step, step, replaced=result.get('replaced'))

    def recover_edits(self):
        archive = self.archive
        editor = self.app.archive_editor
        if not archive or not editor.pending_edits(archive):
            QMessageBox.information(self,'Възстановяване','Няма прекъснати операции за този архив.')
            return
        from Interface.trash_dialog import confirm
        if not confirm(self,'Възстановяване','Да върна ли файловете от прекъснатите операции на първоначалните им места?'):
            return
        def work():
            return self.wait(self.app.task('archive','Възстановяване на архивни операции',
                lambda cancel,progress:editor.recover_edits(archive,cancel,progress),'important'))
        background(work,lambda _: self.load(),
                   lambda error:QMessageBox.warning(self,'Възстановяване',error))

    def trash(self):
        chosen = self.chosen()
        if not chosen:
            return
        shared = '\n\nФайловете на другия компютър остават.' if any(e.get('also') for e in chosen) else ''
        if QMessageBox.question(self, 'В кошчето', f'Да се преместят ли {len(chosen)} избрани в кошчето? Може да се върнат от кошчето.' + shared) != QMessageBox.Yes:
            return
        archive, places, done = chosen[0]['archiveId'], [e['relativePath'] for e in chosen], {}
        self.stopped = False
        def work():
            self.wait(self.app.task('archive', 'Преместване в кошчето', lambda cancel, progress: self.app.archive_editor.delete_selection(archive, places, cancel, progress, True, done), 'important'), stoppable=True)
        def finished(error=None):  # after an error or "Спри" too, what is in the trash can come back
            self.load()
            if any(done.values()):
                self.record(f"в кошчето: {len(done['trashed'] or done['folders'])}", *self._trash_steps(dict(archiveId=archive, entries=done['trashed'], folders=done['folders'])))
            if error and not self.stopped:
                QMessageBox.warning(self, 'В кошчето', error)
        background(work, lambda _: finished(), finished)

    def _record_copy(self, result, name):
        """Ctrl+Z for a paste as copy: the copies go to the trash, if unchanged since
        (ArchiveEditor.undo); redo brings them back from it, a second undo sends them again."""
        state = dict(token=result['token'])
        restore, again = self._trash_steps(state)
        def undo():
            if not state['token']:
                return again()
            done = self.wait(self.app.call('archive.edit.undo', dict(archiveId=result['archiveId'], token=state['token'])))
            state.update(token=None, archiveId=done['archiveId'], entries=done['trashed'], folders=done['folders'])
        self.record(name, undo, restore, replaced=result.get('replaced'))

    def _trash_steps(self, state):
        """(restore, again) for what is in the trash: `restore` brings back all of state['entries'] or nothing, `again` sends
        there once more the files that are in their places. state['folders'], removed with them, come and go too."""
        catalog = self.app.catalog
        def trash(places):
            with catalog.store.db() as db:  # by place: a restore records the file again
                ids = [r[0] for kind, *place in places if kind != 'material' for r in db.execute('SELECT id FROM files WHERE archive=? AND relative=? AND deleted=0', place)]
            materials, made = [tuple(place) for kind, *place in places if kind == 'material'], []
            if len(ids) + len(materials) != len(places):
                raise ValueError('Файл е преместен или изтрит след това. Повторението е спряно.')
            try:
                if places:
                    catalog.trash(ids, confirmed=True, materials=materials, result=made)
            except Exception:
                for entry in made:
                    catalog.restore(entry)
                raise
            return made
        def restore():
            places, entries = [], state['entries']
            try:
                for n, entry in enumerate(entries):
                    found = [(m.get('kind'), m['file']['archive'], m['file']['relative']) for m in catalog.trash_list(entry)]
                    catalog.restore(entry)
                    places += found
            except Exception:
                state['entries'] = trash(places) + entries[n:]
                raise
            catalog.make_folders(state.get('archiveId'), state.get('folders', []))
            state.update(entries=[], places=places)
        def again():
            state.update(entries=trash(state['places']), places=[])
            catalog.remove_empty(state.get('archiveId'), state.get('folders', []))
        return restore, again

    def to_group(self):
        ids = self.chosen_ids()
        plans = self.app.plans.list()['plans'] if ids else []
        if not plans:
            QMessageBox.information(self, 'Към група', 'Избери файлове и създай група от панела „Групи“.' if not ids else 'Още няма групи.')
            return
        names = [p['name'] for p in plans]
        name, ok = QInputDialog.getItem(self, 'Добави към група', 'Група', names, 0, False)
        if not ok:
            return
        plan = plans[names.index(name)]['id']
        refs = [dict(source='files', id=i) for i in ids]
        added = []
        try:
            self.app.plans.add_items(plan,refs,changes=added)
        except ValueError as error:
            QMessageBox.warning(self,'Към група',str(error))
            return
        if added:
            self.history.record(f'към група „{name}“', lambda: self.app.plans.remove_items(plan,added), lambda: self.app.plans.add_items(plan,added))
        self.footer.setText(f'Добавени към „{name}“: {len(added)}')
