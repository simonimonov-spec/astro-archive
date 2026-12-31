"""The top bar, laid out as in Siril.

Left: back and forward (at least 10 steps), refresh the archive, Tools, Plugins,
Automations (where Siril has Scripts). Middle: name, version and the archive path.
Right: disk, memory and connection (as the Beta 1.x archive showed them), Archive (shows
or hides the right-hand panel), full / reduced mode, and ☰ for the settings.
"""
from __future__ import annotations
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QToolButton, QVBoxLayout, QWidget
from Backend.Foundation.branding import APP_NAME, APP_VERSION
from Interface import icons
from Interface.rail import plain, rule, sign
from Interface.worker import background

# The tools: name → module, class and the height the window opens with (it opens narrow; its right part comes with results).
# In the menu a line stands between the kinds: the frames, the sky, what is made for others, the computer.
TOOL_GROUPS = ({'Качество на кадрите': ('quality_tool', 'QualityTool', 600), 'Бърз преглед': ('blink_tool', 'BlinkTool', 640), 'Покритие': ('coverage_tool', 'CoverageTool', 520)},
               {'Plate solver': ('solver_tool', 'SolverTool', 560)},
               {'Създаване на GIF': ('gif_tool', 'GifTool', 560), 'Отчет за обект': ('report_tool', 'ReportTool', 620)},
               {'Памет': ('memory_tool', 'MemoryTool', 660), 'Пусни програма': ('program_tool', 'ProgramTool', 420)})
TOOLS = {name: made for group in TOOL_GROUPS for name, made in group.items()}
ARROW = 18  # the width of the arrow with its line (theme.PICTURES)


def button(text, tip=''):
    b = QToolButton()
    b.setText(text)
    b.setToolTip(tip or text)
    b.setFocusPolicy(Qt.NoFocus)
    return b


def signed(icon, tip, checkable=False):
    """Only a sign, without a box."""
    b = plain(button('', tip), icon)
    b.setCheckable(checkable)
    return b


def opening(icon, text, kind='opens'):
    """A box with a sign, a word and an arrow: it opens a menu. ``suggested``: the blue one."""
    b = button(' ' + text, text)
    b.setObjectName(kind)
    b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
    sign(b, icon, icons.WHITE if kind == 'suggested' else '#e4e4e4', 16)
    b.setPopupMode(QToolButton.InstantPopup)
    b.setFixedWidth(16 + b.fontMetrics().horizontalAdvance(b.text()) + ARROW + 30)
    return b


def signs(menu, made):
    """A menu whose rows have signs, drawn when it opens (in the colours of the theme). ``made``: [(action, () → icon)]."""
    menu.setObjectName('signs')
    menu.aboutToShow.connect(lambda: [action.setIcon(icon()) for action, icon in made])
    return menu


def gib(n):
    return f'{n / 1024 ** 3:.1f} GiB'.replace('.', ',')


class TopBar(QWidget):
    back = Signal()
    forward = Signal()
    navigate = Signal(int)
    action_step = Signal(int)
    refresh = Signal()
    tool = Signal(str)
    panel = Signal()  # show or hide the right-hand panel
    mode = Signal()   # full ↔ reduced mode
    settings = Signal(str)
    plugin_tool = Signal(str, str)  # plugin id, contribution id
    minimize = Signal()
    maximize = Signal()
    close_window = Signal()

    def __init__(self, app, automation_menu, parent=None):
        super().__init__(parent)
        self.app = app
        self.setObjectName('topbar')
        self.setAttribute(Qt.WA_StyledBackground)
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 6, 8, 6)
        row.setSpacing(4)
        self.b_back, self.b_forward, self.b_refresh = signed('undo', 'Назад'), signed('redo', 'Напред'), signed('refresh', 'Обнови архива')
        self.b_tools, self.b_plugins = opening('tools', 'Инструменти'), opening('plugin', 'Плъгини')
        self.b_auto = opening('auto', 'Автоматизации', 'suggested')  # Siril's blue 'suggested action' button
        tools, made = QMenu(self), []
        for group in TOOL_GROUPS:
            if made:
                tools.addSeparator()
            for name in group:
                made.append((tools.addAction(name, lambda n=name: self.tool.emit(n)), lambda n=name: icons.tool_icon(n)))
        self.b_tools.setMenu(signs(tools, made))
        self.plugins_menu = signs(QMenu(self), ())
        self.plugins_menu.aboutToShow.connect(self._plugins)
        self.b_plugins.setMenu(self.plugins_menu)
        self.b_auto.setMenu(automation_menu)
        for b in (self.b_back, self.b_forward, self.b_refresh, rule(), self.b_tools, self.b_plugins, self.b_auto):
            row.addWidget(b)

        middle = QVBoxLayout()
        middle.setSpacing(0)
        self.title = QLabel(f'{APP_NAME} · {APP_VERSION}')
        self.title.setObjectName('title')
        self.path = QLabel('')
        self.path.setObjectName('muted')
        for w in (self.title, self.path):
            w.setAlignment(Qt.AlignCenter)
            middle.addWidget(w)
        row.addStretch(1)
        row.addLayout(middle)
        row.addStretch(1)

        self.info = QLabel()
        self.info.setObjectName('muted')
        self.info.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.info.setStyleSheet('font-size:8pt')
        self.b_archive, self.b_mode, self.b_menu = signed('panel', 'Покажи или скрий архива', True), signed('shrink', ''), signed('menu', 'Настройки')
        self.set_mode(False)
        menu, made = QMenu(self), []
        from Interface.settings_window import SECTIONS
        for n, group in enumerate(SECTIONS + ((('import', 'Наблюдавани папки…', 'eye'),),)):  # each opens the settings window at its section
            if n:
                menu.addSeparator()
            for key, label, icon in group:
                made.append((menu.addAction(label, lambda k=key: self.settings.emit(k)), lambda i=icon: icons.glyph(i)))
        self.b_menu.setMenu(signs(menu, made))
        self.b_menu.setPopupMode(QToolButton.InstantPopup)
        self.plugin_row = QHBoxLayout()  # the plugins' short states (their header fields)
        self.plugin_row.setSpacing(4)
        row.addLayout(self.plugin_row)
        for w in (self.info, rule(), self.b_archive, self.b_mode, self.b_menu):
            row.addWidget(w)
        row.addSpacing(6)
        for text, tip, signal in (('─', 'Смали', self.minimize), ('☐', 'Цял екран', self.maximize), ('✕', 'Затвори', self.close_window)):
            b = button(text, tip)
            b.setObjectName('window')
            b.clicked.connect(signal)
            row.addWidget(b)

        self.b_back.clicked.connect(self.back)
        self.b_forward.clicked.connect(self.forward)
        self.b_refresh.clicked.connect(self.refresh)
        self.folder_mode = False
        self.b_refresh.setToolTip('Обнови архива · десен бутон за история')
        for control in (self.b_back,self.b_forward,self.b_refresh):
            control.setContextMenuPolicy(Qt.CustomContextMenu)
            control.customContextMenuRequested.connect(
                lambda point, button=control: self._history_menu(button.mapToGlobal(point)))
        self.b_archive.clicked.connect(lambda: self.panel.emit())
        self.b_mode.clicked.connect(lambda: self.mode.emit())
        self._reading = False
        self.timer = QTimer(self, interval=5000, timeout=self.update_info)
        self.timer.start()
        self.update_info()

    # The bar is the title bar: drag moves the window, double click fills the screen.
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.window().windowHandle():
            self.window().windowHandle().startSystemMove()

    def mouseDoubleClickEvent(self, event):
        self.maximize.emit()

    def set_history(self, state):
        self._history = state
        keys = ('previous','following') if self.folder_mode else ('back','forward')
        labels = ('Предишна папка','Следваща папка') if self.folder_mode else ('Отмени','Повтори')
        for button,key,label in zip((self.b_back,self.b_forward),keys,labels):
            steps = state[key]
            button.setEnabled(bool(steps))
            button.setToolTip(label + (f': {steps[-1]}' if steps else '') + '\nДесен бутон за история')

    def _history_menu(self, point):
        menu = QMenu(self)
        mode = menu.addAction('Стрелките преминават между папки')
        mode.setCheckable(True)
        mode.setChecked(self.folder_mode)
        for key,title,direction in (('previous','Назад по папки',-1),('following','Напред по папки',1),
                                    ('back','Отмени',-1),('forward','Повтори',1)):
            entries = self._history[key]
            if not entries:
                continue
            group = menu.addMenu(f'{title} ({len(entries)})')
            for n,label in enumerate(reversed(entries),1):
                item = group.addAction(f"{n}. {label}".replace('&','&&'))
                if key in ('previous','following'):
                    item.triggered.connect(lambda _,d=n*direction: self.navigate.emit(d))
                else:
                    item.setEnabled(n == 1)
                    if n == 1:
                        item.triggered.connect(lambda _,d=direction: self.action_step.emit(d))
        if menu.exec(point) == mode:
            self.folder_mode = mode.isChecked()
            self.set_history(self._history)
        menu.deleteLater()

    def set_mode(self, compact):
        sign(self.b_mode, 'grow' if compact else 'shrink')
        self.b_mode.setToolTip('Цял режим: архивът с работното поле и инструментите' if compact else 'Умален режим: само архивът, като Explorer')

    def set_panel(self, key):
        self.b_archive.setChecked(bool(key))

    def update_info(self, archive=None):
        """Disk and memory, read off the interface thread (a sleeping disk can take seconds to answer)."""
        def work():
            lines = []
            try:
                first = archive or next((a['id'] for a in self.app.settings.value.get('archives', []) if a.get('path')), None)
                disk = self.app.disk(first) if first else None
                if disk:
                    lines.append(f"Диск: {gib(disk['freeBytes'])} свободни")
            except Exception:
                pass
            try:
                used = self.app.resources().get('privateWorkingSetBytes')
                if used:
                    lines.append(f'Памет: {used / 1024 ** 2:.0f} MiB')
            except Exception:
                pass
            return '\n'.join(lines)
        if not self._reading:  # one reading at a time, even if the disk is slow
            self._reading = True
            background(work, self._show_info, lambda _: setattr(self, '_reading', False))

    def _show_info(self, text):
        self._reading = False
        self.info.setText(text)

    def _plugins(self):
        self.plugins_menu.clear()
        try:
            plugins = [p for p in self.app.plugins.list() if p.get('enabled')]
        except Exception:
            plugins = []
        for p in plugins:
            for c in p.get('contributions', []):
                if c.get('slot') == 'tool':
                    self.plugins_menu.addAction(icons.plugin_icon(p), c.get('title', p['name']), lambda i=p['id'], k=c['id']: self.plugin_tool.emit(i, k))
        if not plugins:
            self.plugins_menu.addAction('Няма включени плъгини').setEnabled(False)
        self.plugins_menu.addSeparator()
        self.plugins_menu.addAction(icons.glyph('menu'), 'Управление на плъгините…', lambda: self.settings.emit('plugins'))
