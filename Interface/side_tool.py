"""What the tools „Памет“, „Бърз преглед“ and „Отчет за обект“ have in common: the slim top row, a column of
sections at the left and the picture at the right."""
from __future__ import annotations
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QLabel, QMessageBox, QProgressBar, QScrollArea, QVBoxLayout, QWidget)
from Interface.frame import NoWheel, ToolHeader
from Interface.quality_tool import section
from Interface.worker import background

STYLE = ('QWidget#toolheader{background:#2d2d2d;border-bottom:1px solid #3a3a3a} QWidget#sidetool{background:#1e1e1e}'
         'QWidget#qleft{background:#252525} QScrollArea{background:#252525;border:none} QFrame#qsection{border-bottom:1px solid #3a3a3a}'
         'QLabel#qhead{font-weight:600;color:#cccccc} QLabel#muted{color:#9a9a9a}'
         'QComboBox,QSpinBox,QLineEdit{background:#2a2a2a;border:1px solid #3a3a3a;border-radius:4px;padding:1px 4px}'
         'QFrame#line{border-radius:4px} QFrame#line[can="true"]:hover{background:#333333} QFrame#line[on="true"]{background:#28456b}')
BAR = ('QScrollBar:vertical{background:#252525;width:8px;border:none} QScrollBar::handle:vertical{background:#4a4a4a;border-radius:4px;min-height:24px}'
       'QScrollBar::add-page,QScrollBar::sub-page{background:#252525} QScrollBar::add-line,QScrollBar::sub-line{height:0}')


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
        row = QHBoxLayout(self)
        row.setContentsMargins(5, 2, 5, 2)
        row.setSpacing(6)
        if colour:
            spot = QLabel()
            spot.setFixedSize(11, 11)
            spot.setStyleSheet(f'background:{colour};border-radius:2px')
            row.addWidget(spot)
        self.name, self.value = QLabel(text), muted(value)
        row.addWidget(self.name)
        row.addStretch(1)
        row.addWidget(self.value)
        self.setToolTip(tip)
        self.set_can(can)

    def set_can(self, can):
        self.can = can
        self.setProperty('can', can)
        self.setCursor(Qt.PointingHandCursor if can else Qt.ArrowCursor)
        self._restyle()

    def set_on(self, on):
        self.setProperty('on', on)
        self._restyle()

    def _restyle(self):
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event):
        if self.can and event.button() == Qt.LeftButton:
            self.clicked.emit()


class SideTool(QWidget):
    status = Signal(str)
    NAME, WIDTH = '', 1080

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
        left = QWidget()
        left.setObjectName('qleft')
        self.left = QVBoxLayout(left)
        self.left.setContentsMargins(0, 0, 0, 0)
        self.left.setSpacing(0)
        scroll = QScrollArea()
        scroll.setWidget(left)
        scroll.setWidgetResizable(True)
        scroll.setFixedWidth(270)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.verticalScrollBar().setStyleSheet(BAR)
        body.addWidget(scroll)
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
        self.left.addStretch(1)
        self._no_wheel = NoWheel(self)
        for box in left.findChildren(QComboBox):
            box.setFocusPolicy(Qt.StrongFocus)
            box.installEventFilter(self._no_wheel)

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

    def block(self, title):
        box, lay = section(title)
        self.left.addWidget(box)
        lay.box = box
        return lay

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
