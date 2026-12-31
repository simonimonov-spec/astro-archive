"""A plugin's table of archive frames (the element "frames"), drawn as „Качество на кадрите“: the groups to choose from,
the chart and under it every frame. It is one of the tools that can be linked with the quick view (Interface/blink_tool.py).

The plugin gives the values; the choice (approved, excluded) is the program's own and is read here."""
from __future__ import annotations
import time
from PySide6.QtCore import QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QButtonGroup, QPushButton, QSplitter, QVBoxLayout, QWidget
from Interface.quality_chart import QualityChart
from Interface.quality_tool import DECISION, QualityTable, QualityTool, number
from Interface.translate import tr

OUT = '#e07070'


def shown(value, form):
    if value is None:
        return '—'
    if form == 'time':
        return time.strftime('%H:%M:%S', time.localtime(value))
    if form == 'exposure':
        from Interface.plugin_ui import exposure
        return exposure(value)
    return number(value, 2) if form == 'number' else str(value)


class Chips(QWidget):
    """The buttons of the groups, in as many rows as the width needs."""
    def fill(self, buttons):
        for b in self.findChildren(QPushButton, options=Qt.FindDirectChildrenOnly):
            b.setParent(None)
            b.deleteLater()
        self.buttons = buttons
        for b in buttons:
            b.setParent(self)
            b.show()
        self._place()

    def _place(self):
        x, y, height = 0, 0, 24
        for b in getattr(self, 'buttons', ()):
            width = b.sizeHint().width()
            if x and x + width > self.width():
                x, y = 0, y + height + 4
            b.setGeometry(QRect(x, y, width, height))
            x += width + 5
        self.setFixedHeight(y + height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place()


class FramesView(QWidget):
    picked, changed = Signal(str), Signal()  # a frame was chosen by the user; other rows, colours or a filter
    asked = Signal(str)                      # the plugin has to say more about this frame
    title, decide = '', QualityTool.decide

    def __init__(self, app):
        super().__init__()
        from Interface.plugin_ui import events
        self.setObjectName('framesview')
        self.app, self.e, self.group, self.by_id = app, {}, '', {}
        self.told, self.waiting = None, []  # the frame the plugin speaks of; those it was asked for and has not answered yet
        self.chips, self.names = Chips(), None
        self.chart, self.table = QualityChart(), QualityTable()
        self.chart.sorted = self.chart.warnings = False
        self.table.setSelectionMode(QualityTable.SingleSelection)
        split = QSplitter(Qt.Vertical)
        split.addWidget(self.chart)
        split.addWidget(self.table)
        split.setSizes([260, 260])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(self.chips)
        lay.addWidget(split, 1)
        self.setMinimumHeight(360)
        self.later = QTimer(self, singleShot=True, timeout=self._ask)
        self.chart.clicked.connect(self._pick)
        self.table.picked.connect(lambda ids: ids and self._pick(ids[0]))
        self.chart.opened.connect(self._open)
        self.table.cellDoubleClicked.connect(lambda row, _: self._open(self.table.item(row, 0).data(Qt.UserRole)))
        events(app).decided.connect(self._decided)

    # What the plugin says
    def take(self, e):
        old, self.e = self.e, e
        rows = e.get('rows', [])
        if rows != old.get('rows') or e.get('groups') != old.get('groups') or e.get('columns') != old.get('columns'):
            self.by_id = {r['id']: dict(r, frameIndex=i) for i, r in enumerate(rows, 1)}
            decisions = self.app.catalog.decisions(list(self.by_id))
            for ident, r in self.by_id.items():
                r['decision'] = decisions.get(ident)
            self._chips()
            self.render()
        elif any(e.get(k) != old.get(k) for k in ('x', 'y')):
            self.render(False)
        value = e.get('value')
        if value in self.waiting:  # the answer to a click here; another frame may have been chosen since
            del self.waiting[:self.waiting.index(value) + 1]
        elif value and value != old.get('value'):
            if value != self.chart.current:
                self.told = value
                self.mark(value)
                self.picked.emit(value)

    def _chips(self):
        """„Всички“ and each group that has frames."""
        count = {}
        for r in self.by_id.values():
            count[r.get('group')] = count.get(r.get('group'), 0) + 1
        groups = [g for g in self.e.get('groups', []) if count.get(g['id'])]
        if self.group not in count:
            self.group = ''
        self.names, buttons = QButtonGroup(self), []
        for ident, label, colour in [('', f'Всички {len(self.by_id)}', '#e4e4e4'), *((g['id'], f"{tr(g['label'])} {count[g['id']]}", g['color']) for g in groups)]:
            b = QPushButton(label)
            b.setCheckable(True)
            b.setChecked(ident == self.group)
            b.setFocusPolicy(Qt.NoFocus)
            b.setStyleSheet(f'QPushButton{{border:1px solid #3a3a3a;border-radius:11px;padding:2px 10px;background:#262626;color:{colour}}}'
                            f'QPushButton:hover{{background:#333333}}QPushButton:checked{{border-color:{colour};background:#363636}}')
            b.toggled.connect(lambda on, ident=ident: on and self._only(ident))
            self.names.addButton(b)
            buttons.append(b)
        self.chips.fill(buttons)

    def _only(self, group):
        self.group = group
        self.render()

    def shown_rows(self):
        return [r for r in self.by_id.values() if not self.group or r.get('group') == self.group]

    def render(self, table=True):
        c, x, y = self.chart, self.e.get('x') or {}, self.e.get('y') or {}
        colours = {g['id']: g['color'] for g in self.e.get('groups', [])}
        plain = {g['id'] for g in self.e.get('groups', []) if g.get('plain')}
        c.x, c.y = (lambda r: r.get(x.get('key'))), (lambda r: r.get(y.get('key')))
        c.x_label, c.y_label, c.x_time = x.get('label', ''), y.get('label', ''), x.get('format') == 'time'
        c.colour = lambda r: QColor(r.get('color') or colours.get(r.get('group'), '#8aa0b8'))
        c.set_rows(self.shown_rows())
        if table:
            columns = self.e.get('columns', [])
            def cells(r):
                out = OUT if r['decision'] == 'excluded' else None
                own = out or (None if r.get('group') in plain else colours.get(r.get('group')))
                return [('✕' if out else '✓', out), (str(r['frameIndex']), out), (r['name'], out),
                        *((shown(r.get(k['key']), k.get('format', 'text')), own if k.get('tint') else out) for k in columns),
                        (DECISION.get(r['decision'], '—'), out)]
            self.table.fill(['', '№', 'Кадър', *(k['label'] for k in columns), 'Подбор'], self.shown_rows(), cells)
            self.table.choose([c.current] if c.current else [])
        self.changed.emit()

    # Choosing
    def _pick(self, ident):
        self.mark(ident)
        self.later.start(0)
        self.picked.emit(ident)

    def _ask(self):
        ident = self.chart.current
        if ident and ident != self.told:
            self.told = ident
            self.waiting.append(ident)
            self.asked.emit(ident)

    def flush(self):
        """The plugin hears now which frame is chosen."""
        if self.later.isActive():
            self.later.stop()
            self._ask()

    def _open(self, ident):
        self._pick(ident)
        window = self.window()
        if hasattr(window, 'open_frames'):
            window.open_frames(self, self.frame_ids()[1], ident, self.title)

    @property
    def history(self):
        return self.window().history

    def _decided(self, ids, decision):
        try:
            rows = [self.by_id[i] for i in ids if i in self.by_id]
            for r in rows:
                r['decision'] = decision
            if rows:
                self.table.redraw(rows)
                self.chart.update()
                self.changed.emit()
                self.told = None  # what the plugin said of the frame may be about its old choice
                self.later.start(0)
        except RuntimeError:  # the tool was closed
            pass

    # For the quick view that is linked, and for the window of one frame
    def mark(self, ident):
        """The frame that is shown elsewhere, or was chosen here."""
        if not ident or ident not in self.by_id:
            return
        self.chart.ring(ident, {ident})
        self.table.point(ident)
        self.table.choose([ident])
        self.later.start(300)  # not for each frame of a film

    def frame_ids(self):
        return list(self.by_id), [r['id'] for r in self.shown_rows()]

    def current_frame(self):
        return self.chart.current

    def bar_word(self):
        return self.chart.y_label

    def frame_bar(self, ident):
        r = self.by_id.get(ident)
        return (self.chart.y(r), self.chart.colour(r)) if r else (None, '#5d6b7a')

    def frame_note(self, ident):
        """The tinted columns: what the plugin found."""
        r = self.by_id.get(ident) or {}
        words = [shown(r.get(k['key']), k.get('format', 'text')) for k in self.e.get('columns', []) if k.get('tint') and r.get(k['key']) not in (None, '', '—')]
        return ' · '.join(words)

    def row(self, ident):
        return self.by_id.get(ident)
