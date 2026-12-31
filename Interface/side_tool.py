"""What the tools „Памет“, „Бърз преглед“ and „Отчет за обект“ have in common: the slim top row, a rail with what
can be done, a column of settings and the picture at the right."""
from __future__ import annotations
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMessageBox, QProgressBar, QVBoxLayout, QWidget
from Interface import theme
from Interface.fields import Fields, scrolled
from Interface.frame import ToolHeader
from Interface.rail import Rail
from Interface.worker import background

STYLE = ('QWidget#sidetool{background:#1e1e1e} QFrame#line{border-radius:4px} QFrame#line[can="true"]:hover{background:#333333}'
         f'QLabel#name{{color:#d6d6d6}} QLabel#value{{color:{theme.TEXT}}} QLabel#name[none="true"]{{color:#7a7a7a}} QLabel#value[none="true"]{{color:#6a6a6a}}')


def gib(n):
    """The program's unit, as in the top bar."""
    return (f'{n / 2 ** 30:.1f} GiB' if n >= 2 ** 30 else f'{n / 2 ** 20:.0f} MiB' if n >= 2 ** 20 else f'{n / 1024:.0f} KiB' if n else '0').replace('.', ',')


def muted(text='', wrap=False):
    label = QLabel(text)
    label.setObjectName('muted')
    label.setWordWrap(wrap)
    return label


def hours(seconds):
    seconds = round(seconds)
    if seconds < 60:
        return f'{seconds} с'
    return f'{seconds // 3600} ч {seconds % 3600 // 60:02d} мин' if seconds >= 3600 else f'{seconds // 60} мин'


class Line(QFrame):
    """A row of the column: a colour, a name and a value. One with something behind it can be clicked."""
    clicked = Signal()

    def __init__(self, text, value='', colour=None, can=False, tip=''):
        super().__init__()
        self.setObjectName('line')
        self.setFixedHeight(24)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        if colour:
            spot = QLabel()
            spot.setFixedSize(9, 9)
            spot.setStyleSheet(f'background:{colour};border-radius:4px')  # round: a square one looks like a box to tick
            row.addWidget(spot)
        self.name, self.value = QLabel(text), QLabel()
        self.name.setObjectName('name')
        self.value.setObjectName('value')
        row.addWidget(self.name)
        row.addStretch(1)
        row.addWidget(self.value)
        self.setToolTip(tip)
        self.say(value)
        self.set_can(can)

    def say(self, value):
        """The number; a row with nothing in it is dim."""
        self.value.setText(value)
        for label in (self.name, self.value):
            label.setProperty('none', value in ('0', ''))
            label.style().polish(label)

    def set_can(self, can):
        self.can = can
        self.setProperty('can', can)
        self.setCursor(Qt.PointingHandCursor if can else Qt.ArrowCursor)
        self.style().polish(self)

    def mousePressEvent(self, event):
        if self.can and event.button() == Qt.LeftButton:
            self.clicked.emit()


class SideTool(QWidget):
    status = Signal(str)
    NAME, WIDTH, NAMES = '', 1080, 60  # NAMES: how wide the names before the fields are

    def __init__(self, app, history):
        super().__init__()
        self.app, self.history, self.host = app, history, None  # host: the main window, set by open_tool
        self.watching = False
        self.setObjectName('sidetool')
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet(STYLE)
        self.header = ToolHeader(self.NAME, self.NAME)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self.header)
        body = QHBoxLayout()
        body.setSpacing(0)
        outer.addLayout(body, 1)
        self.rail, self.left = Rail(), Fields(self.NAMES)
        body.addWidget(self.rail)
        self.right = QVBoxLayout()
        self.right.setContentsMargins(0, 0, 0, 0)
        self.right.setSpacing(0)
        body.addLayout(self.right, 1)
        self.busy_bar = QProgressBar()
        self.busy_bar.setTextVisible(False)
        self.busy_bar.setFixedHeight(4)
        self.busy_bar.hide()
        outer.addWidget(self.busy_bar)
        self.build()
        self.rail.setVisible(bool(self.rail.entries))
        self.column = scrolled(self.left, 270)
        body.insertWidget(1, self.column)

    def build(self):
        raise NotImplementedError

    def set_files(self, ids):
        """What is chosen in the archive now."""

    def came_back(self):
        """The window is in front again: another tool may have changed the decisions meanwhile."""

    def showEvent(self, event):
        super().showEvent(event)
        if self.host and not self.watching:
            self.watching = True
            self.host.workspace.subWindowActivated.connect(self._activated)

    def _activated(self, window):
        if window and window.widget() is self:
            self.came_back()

    def waiting(self, on):
        self.busy_bar.setRange(0, 0 if on else 1)
        self.busy_bar.setVisible(on)

    def work(self, title, job, done=None):
        """An archive task off the interface thread: seen in the row of tasks, where it can be stopped.
        ``job(cancel, progress)``; ``done(answer, error)`` comes back on the interface thread."""
        self.waiting(True)
        def finish(answer, error=None):
            try:
                self.waiting(False)
            except RuntimeError:  # the window was closed meanwhile
                pass
            if done:
                done(answer, error)
        background(lambda: self.app.wait_task(self.app.task('archive', title, job, 'important')), finish, lambda error: finish(None, error))

    def warn(self, text):
        QMessageBox.warning(self, self.NAME, text)
