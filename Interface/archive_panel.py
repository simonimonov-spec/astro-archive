"""The archive as a Windows Explorer, in the right-hand panel.

Command bar (borderless, no dividers): Create ▾ | cut, copy, paste, rename, to group,
trash | Sort ▾ | View ▾ (details, thumbnails, tree and preview). The folder levels come
from the archive structure (Backend/Archive/structure.py), as in Beta 1.x.
"""
from __future__ import annotations
import base64
from pathlib import Path
from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QSizePolicy, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu,
                               QMessageBox, QSplitter, QStackedWidget, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)
from Interface import icons
from Interface.worker import background

SORTS = [('name', 'Име'), ('night', 'Нощ'), ('exposure', 'Експозиция'), ('filter', 'Филтър'), ('size', 'Размер')]
VIEWS = [('details', 'Подробности'), ('thumbs', 'Миниатюри'), ('preview', 'Дърво и преглед')]
DECISIONS = {'approved': ('●', '#5fd39a', 'одобрен'), 'excluded': ('●', '#888888', 'изключен'), 'review': ('●', '#f0b35a', 'за преглед')}


def flat(text, tip='', icon=None):
    """A borderless command-bar button with Explorer's own icon."""
    b = QToolButton()
    b.setObjectName('flat')
    b.setText(text)
    b.setToolTip(tip or text)
    if icon:
        b.setIcon(icons.explorer(icon))
        b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon if text else Qt.ToolButtonIconOnly)
    b.setAutoRaise(True)
    b.full_min = b.sizeHint().width() + 14  # never shortened to "Со…не": below this it shows only its icon
    if text and icon:
        b.setToolButtonStyle(Qt.ToolButtonIconOnly)
        b.icon_min = b.sizeHint().width() + 14
        b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
    b.setMinimumWidth(getattr(b, 'icon_min', b.full_min))  # labelled ones may shrink to their icon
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


def exposure_text(value):
    try:
        return f'{float(value):g} s' if value not in (None, '') else ''
    except ValueError:
        return str(value)


def size_text(n):
    if n is None:
        return ''
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or unit == 'GB':
            return f'{n:.0f} {unit}' if unit == 'B' else f'{n:.1f} {unit}'.replace('.', ',')
        n /= 1024


class ArchivePanel(QWidget):
    openImage = Signal(str, str)       # path, title
    openAnalysis = Signal(str)         # a saved quality analysis (.json)
    openLink = Signal(str)             # a link to a frame inside a saved analysis
    selectionChanged = Signal(list)    # archive file ids of the chosen files
    toolRequested = Signal(str)        # a tool asked for from the right-click menu (it gets the chosen files)

    def __init__(self, app, history, parent=None):
        super().__init__(parent)
        self.app, self.history = app, history
        self.archive, self.relative = None, ''
        self.entries, self.decisions = [], {}
        self.sort, self.ascending, self.view, self.tree_on = 'name', True, 'details', True
        self.clip = None  # ('cut'|'copy', archive, [relative])
        self._build()
        self.load()

    # Layout -----------------------------------------------------------------------------
    def _build(self):
        top = QHBoxLayout()
        top.setContentsMargins(6, 6, 6, 4)
        self.b_tree = flat('', 'Скрий или покажи дървото', 'pane')
        self.b_up = flat('', 'Нагоре', 'up')
        self.address = QLabel()
        self.address.setObjectName('muted')
        self.address.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)  # never pushes the search box away
        self.address_text = ''
        self.search = QLineEdit()
        self.search.setPlaceholderText('Търси')
        self.search.setFixedWidth(130)
        for w in (self.b_tree, self.b_up):
            top.addWidget(w)
        top.addWidget(self.address, 1)
        top.addWidget(self.search)

        bar = QHBoxLayout()
        bar.setContentsMargins(6, 0, 6, 4)
        bar.setSpacing(2)
        self.b_new = flat('Създай ▾', 'Създай', 'new')
        new_menu = QMenu(self)
        new_menu.addAction('Нова папка', self.new_folder)
        new_menu.addSeparator()
        new_menu.addAction('Нов архив…', self.create_archive)
        new_menu.addAction('Свържи съществуващ архив…', lambda: self.create_archive(True))
        new_menu.addSeparator()
        new_menu.addAction('Добави кадри…', lambda: self.import_files())
        self.b_new.setMenu(new_menu)
        self.b_new.setPopupMode(QToolButton.InstantPopup)
        self.b_import = flat('Внеси ▾', 'Внеси файлове', 'download')
        import_menu = QMenu(self)
        import_menu.addAction('Файлове или папка…', self.import_files)
        from Interface import source_import
        import_menu.addAction('От телескоп или програма…', lambda: source_import.start(self))  # Seestar, Dwarf, ASIAIR, N.I.N.A., Siril…
        import_menu.addAction('История…', lambda: source_import.history(self))
        import_menu.addSeparator()
        import_menu.addAction('Наблюдавани папки…', self.watch_folders)
        self.b_import.setMenu(import_menu)
        self.b_import.setPopupMode(QToolButton.InstantPopup)
        self.b_cut, self.b_copy, self.b_paste = flat('', 'Изрежи', 'cut'), flat('', 'Копирай', 'copy'), flat('', 'Постави', 'paste')
        self.b_rename, self.b_group, self.b_trash = flat('', 'Преименувай', 'rename'), flat('', 'Добави към група', 'group'), flat('', 'В кошчето', 'trash')
        self.b_sort = flat('Сортиране ▾', 'Сортиране', 'sort')
        self.b_sort.setPopupMode(QToolButton.InstantPopup)
        self.b_view = flat('Преглед ▾', 'Преглед', 'view')
        self.b_view.setPopupMode(QToolButton.InstantPopup)
        # Explorer's groups, with a thin upright line between them.
        for group in ((self.b_new, self.b_import), (self.b_cut, self.b_copy, self.b_paste, self.b_rename, self.b_group, self.b_trash), (self.b_sort,), (self.b_view,)):
            if bar.count():
                bar.addWidget(line(vertical=True))
            for w in group:
                bar.addWidget(w)
        bar.addStretch(1)
        self.bar, self.labelled = bar, (self.b_new, self.b_import, self.b_sort, self.b_view)

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        compact_tree(self.tree)
        self.tree.setMinimumWidth(120)
        self.details = QTreeWidget()
        self.details.setRootIsDecorated(False)
        self.details.setHeaderLabels(['Име', 'Нощ', 'Експ.', 'Филтър', 'Размер'])
        self.details.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.details.setAlternatingRowColors(True)
        self.details.header().setSectionsClickable(True)
        self.apply_columns()
        self.thumbs = QListWidget()
        self.thumbs.setViewMode(QListWidget.IconMode)
        self.thumbs.setIconSize(QSize(96, 72))
        self.thumbs.setGridSize(QSize(118, 108))
        self.thumbs.setResizeMode(QListWidget.Adjust)
        self.thumbs.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.thumbs.setMovement(QListWidget.Static)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.details)
        self.stack.addWidget(self.thumbs)
        self.preview = QLabel('Избери кадър за бърз преглед.')
        self.preview.setObjectName('muted')
        self.preview.setAlignment(Qt.AlignTop)
        self.preview.setWordWrap(True)
        self.preview.setMinimumWidth(150)
        self.split = QSplitter()
        self.split.addWidget(self.tree)
        self.split.addWidget(self.stack)
        self.split.addWidget(self.preview)
        self.split.setStretchFactor(1, 1)
        self.split.setHandleWidth(1)  # a 1 px line between the tree, the list and the preview
        self.split.setSizes([150, 450, 170])
        self.footer = QLabel()
        self.footer.setObjectName('muted')
        self.footer.setContentsMargins(8, 2, 8, 4)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addLayout(top)
        self.anchor_host = QVBoxLayout()  # plugins' strips beside the archive's location (e.g. a shared archive)
        self.anchor_host.setSpacing(0)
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
        lay.addWidget(self.footer)

        self.b_tree.clicked.connect(self.toggle_tree)
        self.b_up.clicked.connect(self.up)
        self.search.textChanged.connect(lambda _: self.fill())
        self.b_cut.clicked.connect(lambda: self.remember('cut'))
        self.b_copy.clicked.connect(lambda: self.remember('copy'))
        self.b_paste.clicked.connect(self.paste)
        self.b_rename.clicked.connect(self.rename)
        self.b_trash.clicked.connect(self.trash)
        self.b_group.clicked.connect(self.to_group)
        self.details.itemDoubleClicked.connect(lambda item, _: self.activate(item.data(0, Qt.UserRole)))
        self.thumbs.itemDoubleClicked.connect(lambda item: self.activate(item.data(Qt.UserRole)))
        self.details.itemSelectionChanged.connect(self._selection)
        self.thumbs.itemSelectionChanged.connect(self._selection)
        self.details.header().sectionClicked.connect(self._header_sort)
        self.tree.itemClicked.connect(lambda item, _: self.go(*item.data(0, Qt.UserRole)))
        self.tree.itemExpanded.connect(self._expand)
        for view in (self.details, self.thumbs):
            view.setContextMenuPolicy(Qt.CustomContextMenu)
            view.customContextMenuRequested.connect(lambda pos, v=view: self._context(v, pos))
        self._menus()
        self.set_view('details')

    def _menus(self):
        sort = QMenu(self)
        for key, label in SORTS:
            a = sort.addAction(label, lambda k=key: self.set_sort(k))
            a.setCheckable(True)
            a.setData(key)
        sort.addSeparator()
        for up, label in ((True, 'Възходящо'), (False, 'Низходящо')):
            a = sort.addAction(label, lambda u=up: self.set_sort(self.sort, u))
            a.setCheckable(True)
            a.setData(up)
        self.b_sort.setMenu(sort)
        view = QMenu(self)
        for key, label in VIEWS:
            a = view.addAction(label, lambda k=key: self.set_view(k))
            a.setCheckable(True)
            a.setData(key)
        view.addSeparator()
        view.addAction('Възстанови прекъснати операции…', self.recover_edits)
        self.b_view.setMenu(view)
        self._tick()

    def _tick(self):
        for a in self.b_sort.menu().actions():
            if a.data() is not None:
                a.setChecked(a.data() == self.sort or a.data() is self.ascending)
        for a in self.b_view.menu().actions():
            a.setChecked(a.data() == self.view)

    # Navigation -------------------------------------------------------------------------
    def archives(self):
        return [a for a in self.app.settings.value.get('archives', []) if (a.get('path') or a.get('storage') == 'reference') and not a.get('hidden')]

    def load(self):
        self.tree.clear()
        for a in self.archives():
            item = QTreeWidgetItem([a['name']])
            item.setIcon(0, icons.archive_icon(icons.archive_role(a, '', 'archive')))
            item.setData(0, Qt.UserRole, (a['id'], ''))
            item.addChild(QTreeWidgetItem(['…']))
            self.tree.addTopLevelItem(item)
        if self.archive is None and self.archives():
            self.go(self.archives()[0]['id'], '')
        else:
            self.go(self.archive, self.relative)

    def _expand(self, item):
        if item.childCount() == 1 and item.child(0).text(0) == '…':
            item.takeChildren()
            archive, relative = item.data(0, Qt.UserRole)
            try:
                page = self.app.call('archive.list', dict(archiveId=archive, relativePath=relative))
            except Exception:
                return
            for e in page['entries']:
                if e['kind'] == 'folder':
                    child = QTreeWidgetItem([e['displayName']])
                    child.setIcon(0, icons.archive_icon(icons.archive_role(self._settings(archive), e['relativePath'])))
                    child.setData(0, Qt.UserRole, (archive, e['relativePath']))
                    child.addChild(QTreeWidgetItem(['…']))
                    item.addChild(child)

    def _settings(self, archive):
        return next((a for a in self.archives() if a['id'] == archive), {})

    def navigate(self, delta):
        destination = self.history.destination(delta)
        if destination:
            self.go(*destination[:2], history_delta=delta)

    def go(self, archive, relative='', *, history_delta=0):
        if archive is None:
            self.entries = []
            self.fill()
            return
        self.archive, self.relative = archive, relative
        name = next((a['name'] for a in self.archives() if a['id'] == archive), archive)
        self.address_text = ' › '.join([name, *[p for p in relative.split('/') if p]])
        self._address()
        # Listing a big archive sums up every folder (77 000 frames take seconds), so it runs off the
        # interface thread; the window shows at once and the list fills in when it is ready.
        self._ticket = ticket = object()
        self.footer.setText('Зареждане…')

        def work():
            entries = self.app.call('archive.list', dict(archiveId=archive, relativePath=relative))['entries']
            ids = [e['id'] for e in entries if e.get('id')]
            return entries, ({r['id']: r.get('decision') for r in self.app.catalog.query(dict(ids=ids), slim=True)} if ids else {})

        def done(result):
            if self._ticket is ticket:  # a later click wins over an older, slower answer
                self.entries, self.decisions = result
                self.fill()
                self.history.visited(archive,relative,self.address_text,history_delta)

        def failed(error):
            if self._ticket is ticket:
                previous = self.history.destination()
                if history_delta and previous:
                    self.archive, self.relative, self.address_text = previous
                    self._address()
                    self.footer.setText(str(error))
                    return
                self.entries = []
                self.fill()
                self.footer.setText(error)
        background(work, done, failed)

    def _address(self):
        """The path, cut from the left when it does not fit (the current folder stays visible)."""
        self.address.setText(self.address.fontMetrics().elidedText(self.address_text, Qt.ElideLeft, max(0, self.address.width())))
        self.address.setToolTip(self.address_text)

    def resizeEvent(self, event):
        """When the panel is too narrow for Create, Sort and View with their names, they show only icons."""
        super().resizeEvent(event)
        QTimer.singleShot(0, self._address)  # after the layout has given the label its new width
        buttons = [self.bar.itemAt(i).widget() for i in range(self.bar.count()) if isinstance(self.bar.itemAt(i).widget(), QToolButton)]
        needed = sum(b.full_min for b in buttons) + self.bar.spacing() * self.bar.count() + 12 + 3
        compact = self.width() < needed
        for b in self.labelled:
            b.setToolButtonStyle(Qt.ToolButtonIconOnly if compact else Qt.ToolButtonTextBesideIcon)

    def import_files(self, paths=None):
        from Interface.import_dialog import ImportDialog
        if not self.archives():
            self.create_archive()
            if not self.archives():
                return False
        dialog = ImportDialog(self.app, self.archive, paths, self)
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
    def _value(self, e, key):
        info = e.get('info') or {}
        if key == 'night':
            return info.get('night') or ((e.get('details') or {}).get('lastObservation') or '')[:10]
        if key == 'exposure':
            try:
                return float(info.get('exposure') or 0)
            except ValueError:
                return 0
        if key == 'filter':
            return info.get('filter', '')
        if key == 'size':
            return e.get('bytes') or 0
        return e.get('displayName', '').casefold()

    def visible(self):
        text = self.search.text().casefold()
        rows = [e for e in self.entries if text in e['displayName'].casefold()]
        rows.sort(key=lambda e: (e['kind'] != 'folder', self._value(e, self.sort)), reverse=not self.ascending)
        if not self.ascending:  # folders stay first
            rows.sort(key=lambda e: e['kind'] != 'folder')
        return rows

    def fill(self):
        rows = self.visible()
        self.details.clear()
        self.thumbs.clear()
        for e in rows:
            folder = e['kind'] == 'folder'
            info = e.get('info') or {}
            mark = DECISIONS.get(self.decisions.get(e.get('id')), ('', '', ''))
            icon = icons.archive_icon(icons.archive_role(self._settings(self.archive), e['relativePath'], e['kind']))
            item = QTreeWidgetItem([(f'{mark[0]} ' if mark[0] else '') + e['displayName'], self._value(e, 'night') if not folder else '',
                                    exposure_text(info.get('exposure')), info.get('filter', ''), size_text(e.get('bytes') or None if e['kind'] == 'folder' else e.get('bytes'))])
            if mark[1]:
                item.setForeground(0, Qt.white)
                item.setToolTip(0, mark[2])
            item.setIcon(0, icon)
            item.setData(0, Qt.UserRole, e)
            self.details.addTopLevelItem(item)
            tile = QListWidgetItem(icon, e['displayName'])
            tile.setData(Qt.UserRole, e)
            self.thumbs.addItem(tile)
        for c in range(1, 5):
            self.details.resizeColumnToContents(c)
        self.details.setColumnWidth(0, max(180, self.details.columnWidth(0)))
        files = sum(e['kind'] != 'folder' for e in rows)
        self.footer.setText(f'{len(rows)} елемента · {files} файла')
        self._buttons()
        if self.view == 'thumbs':
            self._thumbnails()

    def _thumbnails(self):
        for i in range(self.thumbs.count()):
            item = self.thumbs.item(i)
            e = item.data(Qt.UserRole)
            if e['kind'] == 'folder' or not e.get('id'):
                continue
            def done(result, item=item):
                try:
                    raw = base64.b64decode(result['image'].split(',', 1)[1])
                    item.setIcon(QIcon(QPixmap.fromImage(QImage.fromData(raw))))
                except (RuntimeError, KeyError, ValueError):
                    pass  # the list was redrawn meanwhile
            background(lambda ident=e['id']: self.app.viewer.thumbnail(ident), done)

    def set_sort(self, key, ascending=None):
        self.sort = key
        if ascending is not None:
            self.ascending = ascending
        self._tick()
        self.fill()

    def _header_sort(self, column):
        key = SORTS[column][0]
        self.set_sort(key, not self.ascending if key == self.sort else True)

    def set_view(self, key):
        self.view = key
        self.stack.setCurrentWidget(self.thumbs if key == 'thumbs' else self.details)
        self.preview.setVisible(key == 'preview')
        self.tree.setVisible(self.tree_on)
        self._tick()
        self.fill()

    def toggle_tree(self):
        self.tree_on = not self.tree_on
        self.tree.setVisible(self.tree_on)

    COLUMNS = {'night': 1, 'exposure': 2, 'filter': 3, 'size': 4}

    def apply_columns(self):
        """Settings → Изглед: the list columns the user hid (the name always stays)."""
        hidden = set(((self.app.settings.value.get('preferences') or {}).get('customization') or {}).get('hiddenColumns') or [])
        for key, column in self.COLUMNS.items():
            self.details.setColumnHidden(column, key in hidden)

    # Selection and actions --------------------------------------------------------------
    def chosen(self):
        if self.view == 'thumbs':
            return [i.data(Qt.UserRole) for i in self.thumbs.selectedItems()]
        return [i.data(0, Qt.UserRole) for i in self.details.selectedItems()]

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
                    ids.extend(self.app.catalog.ids_under(self.archive, e['relativePath']))
                except Exception:
                    pass
        return list(dict.fromkeys(ids))

    def _buttons(self):
        some = bool(self.chosen())
        for b in (self.b_cut, self.b_copy, self.b_rename, self.b_group, self.b_trash):
            b.setEnabled(some)
        self.b_rename.setEnabled(len(self.chosen()) == 1)
        self.b_paste.setEnabled(bool(self.clip))

    def _selection(self):
        self._buttons()
        self.selectionChanged.emit(self.chosen_files())
        if self.view == 'preview':
            files = [e for e in self.chosen() if e['kind'] != 'folder']
            if files:
                e, info = files[0], files[0].get('info') or {}
                mark = DECISIONS.get(self.decisions.get(e.get('id')), ('', '', '—'))
                self.preview.setText(f"<b>{e['displayName']}</b><br>Обект: {info.get('object', '—')}<br>Нощ: {self._value(e, 'night') or '—'}<br>"
                                     f"Експозиция: {info.get('exposure', '—')} s · {info.get('filter', '')}<br>Размер: {size_text(e.get('bytes'))}<br>Подбор: {mark[2]}")
            else:
                self.preview.setText('Избери кадър за бърз преглед.')

    def activate(self, e):
        if e['kind'] == 'folder':
            self.go(self.archive, e['relativePath'])
        elif e['kind'] in ('analysis', 'link'):
            path = str(self.app.catalog.root(self.archive) / e['relativePath'])
            (self.openAnalysis if e['kind'] == 'analysis' else self.openLink).emit(path)
        elif e.get('id'):
            self.openImage.emit(str(self.app.catalog.path(e['id'])), e['displayName'])

    def _context(self, view, pos):
        """The right-click menu (Interface/archive_menu.py): what works on several is open for several."""
        chosen = self.chosen()
        if not chosen:
            return
        from Interface import archive_menu
        archive_menu.build(self, chosen).exec(view.viewport().mapToGlobal(pos))

    def file_path(self, e):
        return self.app.catalog.path(e['id']) if e.get('id') else self.app.catalog.root(self.archive) / e['relativePath']

    def _open_with(self, files, parent):
        """"Отвори с ▸" as in Explorer: the programs Windows knows for this file type (its default
        first), then the user's own programs from "Пусни програма", then the Windows "Open with" window."""
        from PySide6.QtCore import QFileInfo
        from PySide6.QtWidgets import QFileIconProvider, QMessageBox
        from Backend.Tools import open_with
        menu, provider = QMenu('Отвори с', parent), QFileIconProvider()
        paths = [self.file_path(e) for e in files]
        def guarded(work):
            try:
                work()
            except Exception as error:
                QMessageBox.warning(self, 'Отвори с', f'Програмата не се пусна: {error}')
        try:
            known = open_with.handlers(Path(paths[0]).suffix)
        except Exception:
            known = []
        for h in known:
            a = menu.addAction(provider.icon(QFileInfo(h['exe'])), h['name'] + ('  · по подразбиране' if h['default'] else ''))
            a.setToolTip(h['exe'])
            a.triggered.connect(lambda _=False, h=h: guarded(lambda: open_with.launch(h, paths)))
        programs = self.app.tool_programs.list()['programs']
        executables = {p['id']: p.get('executable', '') for p in self.app.settings.value.get('programs', [])}
        known_exes = {str(Path(h['exe'])).lower() for h in known}
        own = [p for p in programs if str(Path(executables.get(p['id'], ''))).lower() not in known_exes]
        if own:
            menu.addSeparator()
        ids = [e['id'] for e in files if e.get('id')]
        for program in own:
            a = menu.addAction(provider.icon(QFileInfo(executables.get(program['id'], ''))),
                               program['name'] + ('  · само стакове' if program['stacksOnly'] else ''))
            a.triggered.connect(lambda _=False, i=program['id']: guarded(lambda: self.app.tool_programs.run(i, ids)))
        if known or own:
            menu.addSeparator()
        other = menu.addAction('Избери друга програма…', lambda: guarded(lambda: open_with.choose_other(paths[0])))
        other.setEnabled(len(paths) == 1)  # the Windows window takes one file
        if len(paths) > 1:
            other.setToolTip('Прозорецът на Windows приема един файл.')
        return menu

    def decide(self, decision):
        ids = self.chosen_ids()
        if not ids:
            return
        before = {i: self.decisions.get(i) for i in ids}
        def apply(value_for):
            groups = {}
            for i in ids:
                groups.setdefault(value_for(i) or 'approved', []).append(i)
            for value, part in groups.items():
                self.app.catalog.decide(part, value)
            self.refresh()
        apply(lambda i: decision)
        self.history.record(f'подбор: {DECISIONS[decision][2]}', lambda: apply(lambda i: before[i]), lambda: apply(lambda i: decision))

    def new_folder(self):
        if not self.archive:
            return
        name, ok = QInputDialog.getText(self, 'Нова папка', 'Име на папката')
        if ok and name.strip():
            try:
                self.app.call('archive.folder.create', dict(archiveId=self.archive, relativePath=self.relative, name=name.strip()))
            except Exception as error:
                QMessageBox.warning(self, 'Нова папка', str(error))
            self.refresh()
            self.load()

    def rename(self):
        chosen = self.chosen()
        if len(chosen) != 1:
            return
        e = chosen[0]
        old = e['name']
        archive = self.archive
        name, ok = QInputDialog.getText(self, 'Преименувай', 'Ново име', text=old)
        if not ok or not name.strip() or name.strip() == old:
            return
        parent = '/'.join(e['relativePath'].split('/')[:-1])
        def do(src, new):
            relative = (parent + '/' if parent else '') + src
            current = (self.app.catalog.root(archive) / relative).stat()
            if (current.st_dev,current.st_ino) != original:
                raise ValueError('Файлът или папката е сменен. Преименуването е спряно.')
            self.app.catalog.rename(archive, relative, new)
            if self.archive == archive:
                self.refresh()
        try:
            stat = (self.app.catalog.root(archive) / e['relativePath']).stat()
            original = (stat.st_dev,stat.st_ino)
            do(old, name.strip())
        except Exception as error:
            QMessageBox.warning(self, 'Преименувай', str(error))
            return
        self.history.record(f'преименуване: {old}', lambda: do(name.strip(), old), lambda: do(old, name.strip()))

    def remember(self, kind):
        self.clip = (kind, self.archive, [e['relativePath'] for e in self.chosen()])
        self._buttons()
        self.footer.setText(('Изрязани' if kind == 'cut' else 'Копирани') + f': {len(self.clip[2])}')

    def paste(self):
        if not self.clip or not self.archive:
            return
        kind, archive, relatives = self.clip
        def work():
            preview = self.app.call('archive.entries.movePreview', dict(archiveId=archive, relativePaths=relatives, targetArchiveId=self.archive,
                                                                        targetRelativePath=self.relative, copy=kind == 'copy'))
            return self.app.wait_task(self.app.call('archive.metadata.commit', dict(token=preview['token'], confirmed=True)))
        self.footer.setText('Поставяне…')
        background(work, lambda _: (self.refresh(), self.load()), lambda e: QMessageBox.warning(self, 'Постави', e))
        if kind == 'cut':
            self.clip = None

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
            return self.app.wait_task(self.app.task('archive','Възстановяване на архивни операции',
                lambda cancel,progress:editor.recover_edits(archive,cancel,progress),'important'))
        background(work,lambda _: (self.refresh(),self.load()),
                   lambda error:QMessageBox.warning(self,'Възстановяване',error))

    def trash(self):
        chosen = self.chosen()
        if not chosen:
            return
        if QMessageBox.question(self, 'В кошчето', f'Да се преместят ли {len(chosen)} избрани в кошчето? Може да се върнат от кошчето.') != QMessageBox.Yes:
            return
        archive = self.archive
        def work():
            ids = [e['id'] for e in chosen if e.get('id')]
            for e in chosen:
                if e['kind']=='folder':
                    ids.extend(self.app.catalog.ids_under(archive,e['relativePath']))
            self.app.catalog.require_unlocked(ids)
            for e in chosen:
                self.app.wait_task(self.app.call('archive.entries.delete', dict(archiveId=archive, relativePath=e['relativePath'], confirmed=True)))
        background(work, lambda _: (self.refresh(), self.load()), lambda e: QMessageBox.warning(self, 'В кошчето', e))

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
