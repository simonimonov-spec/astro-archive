"""The right-hand panel: Archive, Groups and docked tools as tabs. It slides in from the
right and makes the work area narrower; it does not cover it."""
from __future__ import annotations
from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QSettings, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QTabBar, QToolButton, QStackedWidget, QVBoxLayout, QWidget
from Interface import theme

WIDTH = 600      # first width; the user changes it by dragging the line beside the panel
NARROWEST = 320


class SideDock(QWidget):
    undockRequested = Signal(str)
    shown = Signal(str)  # current tab key, '' when closed

    def __init__(self, archive, groups, parent=None):
        super().__init__(parent)
        self.setObjectName('side')
        self.setAttribute(Qt.WA_StyledBackground)  # paints its own solid background over the see-through window
        self.keys, self.docked = ['archive', 'groups'], {}
        self.tabs = QTabBar()
        self.tabs.setExpanding(False)
        self.tabs.addTab('Архив')
        self.tabs.addTab('Групи')
        self.undock = QToolButton()
        self.undock.setObjectName('flat')
        self.undock.setText('⇱')
        self.undock.setToolTip('Откачи инструмента в отделен прозорец')
        self.undock.hide()
        self.stack = QStackedWidget()
        self.stack.addWidget(archive)
        self.stack.addWidget(groups)
        head = QHBoxLayout()
        head.setContentsMargins(4, 2, 4, 0)
        head.addWidget(self.tabs, 1)
        head.addWidget(self.undock)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addLayout(head)
        lay.addWidget(self.stack, 1)
        self.tabs.currentChanged.connect(self._tab)
        self.undock.clicked.connect(self._undock)
        self.anim = QPropertyAnimation(self, b'maximumWidth', self)
        self.anim.setDuration(theme.duration(200))
        self.anim.setEasingCurve(QEasingCurve.OutCubic)
        self.setMaximumWidth(0)
        self.open_key = ''
        self.store = QSettings(QSettings.IniFormat, QSettings.UserScope, 'AstroArchive', 'Beta2')  # an .ini file, so tests can point it elsewhere
        self.open_width = int(self.store.value('sidePanelWidth', WIDTH))
        self.anim.finished.connect(lambda: self.open_key and self.setMinimumWidth(self.open_width))

    def _tab(self, index):
        if index < 0:
            return
        self.stack.setCurrentIndex(index)
        key = self.keys[index]
        self.undock.setVisible(key in self.docked)
        if self.open_key:
            self.open_key = key
            self.shown.emit(key)

    def toggle(self, key):
        """The Archive / Groups buttons: open on that tab, or close if it is already shown."""
        if self.open_key == key:
            self.slide(False)
            return
        self.show_tab(key)

    def show_tab(self, key):
        self.open_key = key
        self.tabs.setCurrentIndex(self.keys.index(key))
        self._tab(self.keys.index(key))
        self.slide(True)

    def slide(self, open_):
        if not open_:
            self.open_key = ''
            self.shown.emit('')
        self.anim.stop()
        self.anim.setStartValue(self.width() if self.maximumWidth() else 0)
        self.anim.setEndValue(self.open_width if open_ else 0)
        self.setMinimumWidth(0)
        self.anim.start()

    def set_width(self, width, widest):
        """Dragged by the user: kept between NARROWEST and `widest`, and remembered."""
        narrowest = max(NARROWEST, self.stack.currentWidget().minimumSizeHint().width())  # what the shown tab can still fit
        self.open_width = max(narrowest, min(int(width), widest))
        self.setMinimumWidth(self.open_width)
        self.setMaximumWidth(self.open_width)
        self.store.setValue('sidePanelWidth', self.open_width)

    def dock(self, name, body):
        body.setParent(None)
        self.docked[name] = body
        self.keys.append(name)
        self.stack.addWidget(body)
        self.tabs.addTab(name)
        self.show_tab(name)

    def add_panel(self, key, title, body):
        """A plugin's archive tab: a tab like Архив and Групи (it cannot be undocked)."""
        self.keys.append(key)
        self.stack.addWidget(body)
        self.tabs.addTab(title)

    def remove_panel(self, key):
        if key not in self.keys:
            return
        index = self.keys.index(key)
        if self.open_key == key:
            self.show_tab('archive')
        self.keys.pop(index)
        self.tabs.removeTab(index)
        body = self.stack.widget(index)
        self.stack.removeWidget(body)
        body.deleteLater()

    def _undock(self):
        name = self.keys[self.tabs.currentIndex()]
        index = self.keys.index(name)
        body = self.docked.pop(name)
        self.keys.pop(index)
        self.tabs.removeTab(index)
        self.stack.removeWidget(body)
        self.undockRequested.emit(name)
