"""Tools open as small separate windows outside the program, one of each kind.

The pin docks a tool into the right-hand panel next to the archive (a tab appears);
"Undock" sends it back to its own window. Each tool shows how many archive files it gets.
The content of each tool comes in later rounds, after its design is approved.
"""
from __future__ import annotations
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget

TOOLS = ['Качество на кадрите', 'Покритие', 'Създаване на GIF', 'Plate solver', 'Пусни програма']


class ToolBody(QWidget):
    """What a tool shows; the same widget lives in its window or in the panel tab."""
    def __init__(self, name, parent=None):
        super().__init__(parent)
        self.name = name
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 10)
        self.files = QLabel()
        self.files.setStyleSheet('background:#3a3a3a;border-radius:4px;padding:2px 8px;color:#bbbbbb')
        note = QLabel(f'„{name}“ ще получи своя изглед в следващ кръг, след като одобриш макета му.')
        note.setObjectName('muted')
        note.setWordWrap(True)
        lay.addWidget(self.files, 0, Qt.AlignLeft)
        lay.addWidget(note)
        lay.addStretch(1)
        self.set_files([])

    def set_files(self, ids):
        self.files.setText(f'{len(ids)} файла от архива')


class ToolWindow(QWidget):
    pinRequested = Signal(str)

    def __init__(self, body, parent=None):
        super().__init__(parent, Qt.Tool)  # its own small window, above the program
        self.body = body
        self.setWindowTitle(body.name + ' · Astro Archive')
        self.resize(300, 200)
        head = QHBoxLayout()
        head.setContentsMargins(8, 4, 4, 0)
        label = QLabel('отделен прозорец')
        label.setObjectName('muted')
        pin = QToolButton()
        pin.setObjectName('flat')
        pin.setText('📌')
        pin.setToolTip('Закачи вдясно до архива')
        pin.clicked.connect(lambda: self.pinRequested.emit(body.name))
        head.addWidget(label, 1)
        head.addWidget(pin)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(head)
        lay.addWidget(body, 1)
        self.setStyleSheet('background:#262626')


class Tools:
    """One body per tool; it is either in its own window or docked in the side panel."""
    def __init__(self, side, parent):
        self.side, self.parent, self.bodies, self.windows, self.ids = side, parent, {}, {}, []
        side.undockRequested.connect(self.undock)

    def open(self, name):
        if name in self.side.docked:
            self.side.show_tab(name)
            return
        window = self.windows.get(name)
        if window is None:
            body = self.bodies.setdefault(name, ToolBody(name))
            body.set_files(self.ids)
            window = ToolWindow(body, self.parent)
            window.pinRequested.connect(self.dock)
            self.windows[name] = window
        window.show()
        window.raise_()
        window.activateWindow()

    def dock(self, name):
        window = self.windows.pop(name, None)
        self.side.dock(name, self.bodies[name])  # moves the body out of its window first
        if window:
            window.hide()
            window.deleteLater()

    def undock(self, name):
        self.open(name)

    def files(self, ids):
        self.ids = ids
        for body in self.bodies.values():
            body.set_files(ids)
