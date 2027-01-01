"""Plugin interfaces, drawn with the program's own controls (in the chosen theme).

A plugin never draws: it describes its fields (text, metric, input, textarea, number, checkbox,
select, button, group, table, list, chart, console, image) and the program shows them. A command
runs the plugin in the background with the current values; its answer can ask for a message, a
copy, opening an archive folder, the settings, another of its fields, or a refresh.

- `PluginForm` draws a list of fields one under another; `PluginColumn` draws them as the settings of
  the program's own tools (Interface/fields.py).
- `PluginTool` is a plugin's tool in the work area: what it does in the rail, the settings beside it,
  the tables, lists, charts, consoles and pictures on the right; its "unfinished work" (tool-activity)
  is a section of the same window.
- `PluginEvents` brings the plugins' updates (new fields, messages) to the Qt thread.
"""
from __future__ import annotations
import math
from PySide6.QtCore import QObject, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout, QLayout,
                               QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy,
                               QTableWidget, QTableWidgetItem, QHeaderView, QToolTip, QVBoxLayout, QWidget)
from Interface import icons, translate
from Interface.fields import Fields, Section, headed
from Interface.frame import NoWheel, ToolHeader, held
from Interface.rail import Rail, main, quiet
from Interface.worker import background

TONES = {'primary': '#3584e4', 'success': '#5fd39a', 'warning': '#e0b050', 'error': '#e07070'}
HEAVY = {'frames', 'table', 'list', 'chart', 'console', 'image'}  # shown on the right of a plugin tool
SIGNS = {'success': icons.GREEN, 'warning': TONES['warning'], 'error': icons.RED}


def heavy(element):
    return element['type'] in HEAVY or element['type'] == 'group' and any(heavy(c) for c in element.get('children', []))


class PluginEvents(QObject):
    """The engine's events, read on the Qt thread a few times a second."""
    event = Signal(dict)
    activity = Signal()
    notices = Signal()
    archive_changed = Signal()
    decided = Signal(list, object)  # frames and their new decision, whoever made it: every open tool shows the same

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app = app
        with app.events.lock:
            self.seen = app.events.sequence
            self.notice_revision = app.events.revision
        self.timer = QTimer(self, interval=250, timeout=self.poll)
        self.timer.start()

    def poll(self):
        changed = False
        archive_changed = False
        for item in self.app.events.since(self.seen):
            self.seen = item['sequence']
            if item.get('name') == 'activity.changed':
                changed = True
            if item.get('name') == 'decisions.changed':
                self.decided.emit(item['ids'], item['decision'])
            if item.get('name') in ('archive.changed','source.imported'):
                archive_changed = True
            if item.get('name', '').startswith(('plugin', 'plugins')):
                self.event.emit(item)
        if changed:
            self.activity.emit()
        if archive_changed:
            self.archive_changed.emit()
        if self.notice_revision != self.app.events.revision:
            self.notice_revision = self.app.events.revision
            self.notices.emit()


def events(app):
    """One event pump per program."""
    if getattr(app, 'qt_plugin_events', None) is None:
        app.qt_plugin_events = PluginEvents(app, QGuiApplication.instance())
    return app.qt_plugin_events


def exposure(seconds):
    if not isinstance(seconds, (int, float)):
        return str(seconds or '')
    return f'{seconds / 3600:.1f} ч'.replace('.', ',') if seconds >= 3600 else f'{seconds / 60:.0f} мин' if seconds >= 60 else f'{seconds:g} с'


class Chart(QWidget):
    """A plugin chart: lines, points or bars of up to 12 series."""
    def __init__(self, element):
        super().__init__()
        self.e, self.spots = element, []
        self.setMinimumHeight(170)
        self.setMouseTracking(True)

    def plot_rect(self):
        return QRectF(44, 22, self.width() - 56, self.height() - 56)

    def mouseMoveEvent(self, event):
        """The name of the point under the mouse."""
        at = event.position()
        near = min(self.spots, key=lambda s: (s[0] - at.x()) ** 2 + (s[1] - at.y()) ** 2, default=None)
        text = near[2] if near and (near[0] - at.x()) ** 2 + (near[1] - at.y()) ** 2 <= 64 else ''
        QToolTip.showText(event.globalPosition().toPoint(), text, self)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor('#191919'))
        series = [s for s in self.e.get('series', []) if s.get('points')]
        points = [q for s in series for q in s['points'] if isinstance(q.get('x'), (int, float)) and isinstance(q.get('y'), (int, float))]
        plot = self.plot_rect()
        p.setPen(QColor('#9a9a9a'))
        if self.e.get('label'):
            p.drawText(QRectF(plot.left(), 2, plot.width(), 18), Qt.AlignLeft | Qt.AlignVCenter, self.e['label'])
        if not points:
            p.drawText(self.rect(), Qt.AlignCenter, 'Няма данни')
            p.end()
            return
        xs, ys = [q['x'] for q in points], [q['y'] for q in points]
        x0, x1 = min(xs), max(xs)
        y0, y1 = min(0, min(ys)) if self.e.get('chartType') == 'bar' else min(ys), max(ys)
        x1, y1 = (x1 if x1 > x0 else x0 + 1), (y1 if y1 > y0 else y0 + 1)
        px = lambda x: plot.left() + plot.width() * (x - x0) / (x1 - x0)
        py = lambda y: plot.bottom() - plot.height() * (y - y0) / (y1 - y0)
        p.setPen(QPen(QColor('#333333'), 1))
        for i in range(5):
            y = plot.top() + plot.height() * i / 4
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
        p.setPen(QColor('#9a9a9a'))
        for i in range(5):
            v = y1 - (y1 - y0) * i / 4
            p.drawText(QRectF(0, plot.top() + plot.height() * i / 4 - 8, 40, 16), Qt.AlignRight | Qt.AlignVCenter, f'{v:.3g}'.replace('.', ','))
        p.drawText(QRectF(plot.left(), plot.bottom() + 16, plot.width(), 16), Qt.AlignCenter, self.e.get('xLabel', ''))
        kind = self.e.get('chartType', 'line')
        if kind == 'bar':  # bars stand in even slots, one per x value, side by side per series
            slots = sorted({q['x'] for q in points})
            slot = plot.width() / len(slots)
            px = lambda x: plot.left() + slot * (slots.index(x) + .5)
            width = min(60, slot * .7)
            p.setPen(QColor('#9a9a9a'))
            for x in slots:
                label = next((q.get('label') for q in points if q['x'] == x and q.get('label')), None) or f'{x:g}'
                p.drawText(QRectF(px(x) - slot / 2, plot.bottom() + 2, slot, 14), Qt.AlignCenter, str(label))
        self.spots, right = [], plot.right()
        for index, s in enumerate(series):
            colour = QColor(s.get('color') or ['#70bfff', '#f0b35a', '#5fd39a', '#c77dff', '#ff7a7a'][index % 5])
            if len(series) > 1 and s.get('name'):  # the names of the series, from the right
                name = translate.tr(s['name'])  # the place is measured by the text that is drawn
                width_ = p.fontMetrics().horizontalAdvance(name)
                p.setPen(colour)
                p.drawText(QRectF(right - width_, 2, width_ + 1, 18), Qt.AlignLeft | Qt.AlignVCenter, name)
                right -= width_ + 14
            ordered = sorted((q for q in s['points'] if isinstance(q.get('x'), (int, float)) and isinstance(q.get('y'), (int, float))), key=lambda q: q['x'])
            if kind == 'bar':
                share = width / len(series)
                for q in ordered:
                    p.fillRect(QRectF(px(q['x']) - width / 2 + index * share, py(q['y']), share, py(y0) - py(q['y'])), colour)
                continue
            if kind == 'line' and len(ordered) > 1:
                path = QPainterPath()
                for i, q in enumerate(ordered):
                    path.moveTo(px(q['x']), py(q['y'])) if i == 0 else path.lineTo(px(q['x']), py(q['y']))
                p.setPen(QPen(colour, 1.4))
                p.setBrush(Qt.NoBrush)  # the brush of the series before would fill the shape under the line
                p.drawPath(path)
            p.setPen(Qt.NoPen)
            p.setBrush(colour)
            for q in ordered:
                p.drawEllipse(QPointF(px(q['x']), py(q['y'])), 3, 3)
                if q.get('label'):
                    self.spots.append((px(q['x']), py(q['y']), str(q['label'])))
        p.end()


class Picture(QLabel):
    """A plugin's picture: as wide as its place allows, never enlarged."""
    def __init__(self, most):
        super().__init__('Преглед…')
        self.most, self.image = most, QPixmap()
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumHeight(120)
        policy = self.sizePolicy()
        policy.setHorizontalPolicy(QSizePolicy.Ignored)
        self.setSizePolicy(policy)

    def show_image(self, image):
        self.image = QPixmap.fromImage(image)
        self.setText('' if not image.isNull() else 'Прегледът не е наличен.')
        self.fit()

    def fit(self):
        if self.image.isNull():
            return
        size = self.image.size().scaled(min(self.width(), self.most.width(), self.image.width()), min(self.most.height(), self.image.height()), Qt.KeepAspectRatio)
        if self.pixmap().size() != size:
            self.setPixmap(self.image.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            self.setFixedHeight(max(1, size.height()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()


def icon_of(button):
    return button['icon'] if button.get('icon') in icons.GLYPHS else 'more'  # a name of a newer program


def in_rail(element):
    return element['type'] == 'group' and element.get('presentation') == 'rail'


def theme_css(theme):
    """A plugin's own colours (tokens only, never style text from the plugin), for its fields alone."""
    t = (theme or {}).get('tokens') or {}
    if not t or (theme or {}).get('scope') != 'plugin':
        return ''
    rules = []
    if t.get('background'):
        rules.append(f"QWidget#pluginform{{background:{t['background']}}}")
    if t.get('text'):
        rules.append(f"QWidget#pluginform QLabel, QWidget#pluginform QCheckBox{{color:{t['text']}}}")
    if t.get('muted'):
        rules.append(f"QWidget#pluginform QLabel#muted{{color:{t['muted']}}}")
    surface, border = t.get('surface-raised') or t.get('surface'), t.get('border')
    if surface:
        rules.append(f"QWidget#pluginform QPushButton, QWidget#pluginform QLineEdit, QWidget#pluginform QComboBox, QWidget#pluginform QDoubleSpinBox, "
                     f"QWidget#pluginform QPlainTextEdit{{background:{surface}{(';border:1px solid ' + border) if border else ''}}}")
    if t.get('surface-hover'):
        rules.append(f"QWidget#pluginform QPushButton:hover{{background:{t['surface-hover']}}}")
    if t.get('accent'):
        rules.append(f"QWidget#pluginform QPushButton#accent, QWidget#pluginform QPushButton:checked{{background:{t['accent']};color:{t.get('on-accent', '#ffffff')}}}"
                     f" QWidget#pluginform QCheckBox::indicator:checked{{background:{t['accent']};border-color:{t['accent']}}}")
    if 'radius' in t:
        rules.append(f"QWidget#pluginform QPushButton, QWidget#pluginform QLineEdit{{border-radius:{t['radius']}px}}")
    return ' '.join(rules)


class PluginForm(QWidget):
    """Draws plugin fields in one column and sends their commands."""
    narrow = False

    def __init__(self, app, plugin_id, contribution_id, context=None, on_response=None, parent=None):
        super().__init__(parent)
        self.app, self.plugin_id, self.contribution_id = app, plugin_id, contribution_id
        self.context = context or (lambda: {})
        self.on_response = on_response
        self.fields, self.shown, self.busy = {}, [], False
        self.waiting = []  # what was pressed while a command was under way
        self.began = {}  # the values each element was drawn with
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(0 if self.narrow else 5)
        self.lay.setSizeConstraint(QLayout.SetMinimumSize)  # in a scroll area: scroll, never squeeze the fields
        self.no_wheel = NoWheel(self)
        self.setObjectName('pluginform')
        self.setAttribute(Qt.WA_StyledBackground)
        try:  # the plugin's own colours, if it set any
            self.setStyleSheet(theme_css(next((p.get('theme') for p in app.plugins.list() if p['id'] == plugin_id), None)))
        except Exception:
            pass
        events(app).event.connect(self._theme)

    def _theme(self, item):
        try:
            if item.get('name') == 'plugin.theme.changed' and item.get('plugin') == self.plugin_id:
                self.setStyleSheet(theme_css(item.get('theme')))
        except RuntimeError:
            pass

    def render(self, elements):
        """The fields again. Those of which the plugin says the same stay as they are, unless another value was
        entered in them: nothing blinks each time a job reports its progress."""
        old, fields, began = {e['id']: (e, w) for e, w in self.shown if w is not None}, self.fields, {}
        self.shown, self.fields = [], {}
        still = lambda i: all(name in fields and fields[name]() == value for name, value in self.began.get(i, {}).items())
        kept = {i: w for i, (e, w) in old.items() if any(e == new for new in elements) and still(i)}
        for e in elements:  # a table of frames stays, with the place it was scrolled to; it takes what is new by itself
            if e['type'] == 'frames' and old.get(e['id'], ({},))[0].get('type') == 'frames' and e.get('visible') is not False:
                kept[e['id']] = old[e['id']][1]
                kept[e['id']].take(e)
        while self.lay.count():
            widget = self.lay.takeAt(0).widget()
            if widget is not None and widget not in kept.values():
                widget.deleteLater()
        for e in elements:
            before = set(self.fields)
            widget = kept.get(e['id'])
            if widget is None:
                widget = self._element(e)
                began[e['id']] = {name: self.fields[name]() for name in self.fields if name not in before}
            else:
                began[e['id']] = self.began.get(e['id'], {})
                self.fields.update((name, fields[name]) for name in began[e['id']])
            if widget is not None:
                self.lay.addWidget(widget, 1 if e['type'] == 'frames' else 0)
            self.shown.append((e, widget))
        self.began = began
        if not elements:
            self.lay.addWidget(self._muted('Плъгинът още не е показал полета.'))

    # Elements ------------------------------------------------------------------------------
    @staticmethod
    def _muted(text):
        label = QLabel(text)
        label.setObjectName('muted')
        label.setWordWrap(True)
        return label

    def _labelled(self, e, control, beside=False):
        box = QWidget()
        lay = (QHBoxLayout if beside else QVBoxLayout)(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3 if not beside else 6)
        if e.get('label'):
            label = QLabel(e['label'])
            label.setWordWrap(True)
            lay.addWidget(label, 1 if beside else 0)
        if beside:
            control.setFixedWidth(84)  # the name takes the rest of the row and wraps, never cut
        lay.addWidget(control, 0 if beside else 1)
        if e.get('help'):
            box.setToolTip(e['help'])
            control.setToolTip(e['help'])
        return box

    def _element(self, e):
        if e.get('visible') is False:
            return None
        kind = e['type']
        widget = getattr(self, '_' + kind)(e)
        widget.setEnabled(not e.get('disabled'))
        if self.narrow:  # in the tool's column (also its unfinished-work lists): long texts wrap or are cut, never widen it
            for w in [widget] + widget.findChildren(QWidget):
                if isinstance(w, QPushButton):
                    w.setMinimumWidth(1)  # a long name is cut, the button keeps its look
                    if not w.toolTip():
                        w.setToolTip(w.text())
                elif isinstance(w, (QLabel, QCheckBox, QLineEdit)) and w.objectName() != 'fieldhead' and w.minimumWidth() < w.maximumWidth():
                    w.setMinimumWidth(1)  # (0 would fall back to the text's own width)
                    policy = w.sizePolicy()
                    policy.setHorizontalPolicy(QSizePolicy.Ignored)
                    w.setSizePolicy(policy)
                    if isinstance(w, (QCheckBox, QPushButton)) and not w.toolTip():
                        w.setToolTip(w.text())
        if e.get('help') and not widget.toolTip():
            widget.setToolTip(e['help'])
        return widget

    def _text(self, e):
        label = QLabel(('' if e.get('label') is None else e['label'] + ': ') + str('' if e.get('value') is None else e.get('value')))
        if not e.get('label'):
            label.setText(str('' if e.get('value') is None else e.get('value')))
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        if e.get('tone') in TONES:
            label.setStyleSheet(f"color:{TONES[e['tone']]}")
        elif e.get('tone') == 'muted':  # said by the program itself
            label.setObjectName('fieldnote')
        return label

    def _metric(self, e):
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        if e.get('label'):
            lay.addWidget(self._muted(e['label']))
        value = QLabel(f"{'' if e.get('value') is None else e['value']}{(' ' + e['unit']) if e.get('unit') else ''}")
        value.setStyleSheet('font-size:13pt;font-weight:600' + (f";color:{TONES[e['tone']]}" if e.get('tone') in TONES else ''))
        lay.addWidget(value)
        return box

    def _input(self, e):
        field = QLineEdit(e.get('value', ''))
        field.setPlaceholderText(e.get('placeholder', ''))
        field.setMaxLength(e.get('maxLength', 4000))
        field.setCursorPosition(0)  # a long text is seen from its beginning
        self.fields[e['id']] = lambda: field.text()
        if e.get('command'):
            field.editingFinished.connect(lambda e=e: self.send(e))
        return self._labelled(e, field)

    def _textarea(self, e):
        field = QPlainTextEdit(e.get('value', ''))
        field.setPlaceholderText(e.get('placeholder', ''))
        field.setMinimumHeight(70)
        self.fields[e['id']] = lambda: field.toPlainText()[:e.get('maxLength', 4000)]
        return self._labelled(e, field)

    def _number(self, e):
        field = QDoubleSpinBox()
        step = e.get('step', 1)
        decimals = 0 if float(step).is_integer() and float(e.get('value', 0)).is_integer() else max(1, min(6, -int(math.floor(math.log10(step))) if step < 1 else 2))
        field.setDecimals(decimals)
        field.setRange(e.get('min', -1e9), e.get('max', 1e9))
        field.setSingleStep(step)
        field.setValue(e.get('value', 0))
        field.setButtonSymbols(QDoubleSpinBox.NoButtons)
        field.setFocusPolicy(Qt.StrongFocus)
        field.installEventFilter(self.no_wheel)
        whole = decimals == 0
        self.fields[e['id']] = lambda: int(field.value()) if whole else field.value()
        if e.get('command'):
            field.editingFinished.connect(lambda e=e: self.send(e))
        return self._labelled(e, field, beside=len(e.get('label', '')) <= 40)  # a long name goes above

    def _checkbox(self, e):
        box = QCheckBox(e.get('label', ''))
        box.setChecked(bool(e.get('value')))
        self.fields[e['id']] = lambda: box.isChecked()
        if e.get('command'):
            box.toggled.connect(lambda *_, e=e: self.send(e))
        return box

    def _select(self, e):
        options = e.get('options', [])
        if e.get('presentation') == 'segments':
            bar = QWidget()
            row = QHBoxLayout(bar)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(3)
            group = QButtonGroup(bar)
            for o in options:
                b = QPushButton(o['label'])
                b.setObjectName('segment')
                b.setCheckable(True)
                b.setChecked(o['value'] == e.get('value'))
                b.setProperty('value', o['value'])
                group.addButton(b)
                row.addWidget(b)
            row.addStretch(1)
            self.fields[e['id']] = lambda: group.checkedButton().property('value') if group.checkedButton() else e.get('value', options[0]['value'] if options else '')
            if e.get('command'):
                group.buttonToggled.connect(lambda b, on, e=e: on and self.send(e))
            return self._labelled(e, bar)
        combo = QComboBox()
        for o in options:
            combo.addItem(o['label'], o['value'])
        combo.setCurrentIndex(max(0, combo.findData(e.get('value'))))
        combo.setFocusPolicy(Qt.StrongFocus)
        combo.installEventFilter(self.no_wheel)
        self.fields[e['id']] = lambda: combo.currentData()
        if e.get('command'):
            combo.currentIndexChanged.connect(lambda *_, e=e: self.send(e))
        box = self._labelled(e, combo, beside=e.get('presentation') == 'beside')
        if e.get('presentation') == 'beside' and not self.narrow:
            combo.setFixedWidth(190)
        return box

    def _button(self, e):
        b = QPushButton(e.get('label') or 'Изпълни')
        if e.get('tone') == 'primary':
            b.setObjectName('accent')
        elif e.get('tone') in TONES:
            b.setStyleSheet(f"color:{TONES[e['tone']]}")
        if e.get('icon'):
            main(b, icon_of(e)) if e.get('tone') == 'primary' else quiet(b, icon_of(e), colour=SIGNS.get(e.get('tone'), icons.GREY))
        if e.get('action') == 'quick-view':
            b.setIcon(icons.tool_icon('Бърз преглед', 18))
            b.setIconSize(QSize(18, 18))
        b.clicked.connect(lambda *_: self.press(e))
        return b

    def press(self, e):
        if e.get('command'):
            self.send(e)
        elif e.get('action') == 'quick-view':  # the program does it by itself
            self._quick_view()

    def _quick_view(self):
        tool = self.parentWidget()
        while tool is not None and not isinstance(tool, PluginTool):
            tool = tool.parentWidget()
        view = tool and tool.right.findChild(QWidget, 'framesview')
        if view and hasattr(self.window(), 'quick_view'):
            self.window().quick_view(view)

    def _frames(self, e):
        from Interface.frames_view import FramesView
        view = FramesView(self.app)
        view.take(e)
        if e.get('command'):
            view.asked.connect(lambda ident: self.send(e, item_id=ident))
        return view

    def _group(self, e):
        box = QFrame()
        box.setObjectName('plugingroup')
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 4, 0, 4)
        lay.setSpacing(5)
        lay.setSizeConstraint(QLayout.SetMinimumSize)
        if e.get('label'):
            head = QLabel(e['label'])
            head.setObjectName('fieldhead')
            lay.addWidget(head)
        self._children(lay, e)
        return box

    def _children(self, lay, e):
        if e.get('presentation') in ('row', 'rail'):  # one beside the other, no wider than they need
            row = QHBoxLayout()
            row.setSpacing(6)
            lay.addLayout(row)
            for child in e.get('children', []):
                widget = self._element(child)
                if widget is not None:
                    row.addWidget(widget)
                    for label in widget.findChildren(QLabel):
                        label.setWordWrap(False)
            row.addStretch(1)
            return
        row, halves, grid = None, False, None
        rows = [c.get('type') == 'group' and c.get('presentation') == 'row' and not c.get('label') for c in e.get('children', [])]
        buttons = [c for c in e.get('children', []) if c.get('type') == 'button' and c.get('visible') is not False]
        side_by_side = len(buttons) > 1 and sum(len(c.get('label') or '') for c in buttons) <= (26 if self.narrow else 110)  # long names would be cut
        for at, child in enumerate(e.get('children', [])):
            if rows[at] and (grid or rows[at + 1:at + 2] == [True]):  # rows one under another: a table, its first column takes the rest
                if grid is None:
                    grid = QGridLayout(horizontalSpacing=10, verticalSpacing=4)
                    grid.setColumnStretch(0, 1)
                    lay.addLayout(grid)
                line = grid.rowCount()
                for column, part in enumerate(child.get('children', [])):
                    widget = self._element(part)
                    if widget is not None:
                        grid.addWidget(widget, line, column)
                        for label in [widget] * (column > 0 and isinstance(widget, QLabel)):
                            label.setWordWrap(False)
                        for combo in widget.findChildren(QComboBox):  # the longest choice is never cut
                            combo.setMinimumWidth(max((combo.fontMetrics().horizontalAdvance(combo.itemText(i)) for i in range(combo.count())), default=0) + 46)
                row = None
                continue
            grid = None
            widget = self._element(child)
            if widget is None:
                continue
            # The buttons of a group stand side by side; in a wide place also the fields that ask for half of it (span 1).
            half = child.get('span') == 1 and not self.narrow
            if half or child.get('type') == 'button' and side_by_side:
                if row is None or halves != half or half and row.count() == 2:
                    row, halves = QHBoxLayout(), half
                    row.setSpacing(14 if half else 4)
                    lay.addLayout(row)
                row.addWidget(widget, 3 if child.get('type') == 'image' else 2, Qt.Alignment() if child.get('type') in ('button', 'image') else Qt.AlignTop)
            else:
                row = None
                lay.addWidget(widget)

    def _table(self, e):
        columns = e.get('columns', [])
        table = QTableWidget(len(e.get('rows', [])), len(columns))
        table.setHorizontalHeaderLabels([c['label'] for c in columns])
        table.verticalHeader().hide()
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        table.verticalHeader().setDefaultSectionSize(24)
        table.horizontalHeader().setFixedHeight(28)
        for r, row in enumerate(e.get('rows', [])):
            for c, column in enumerate(columns):
                value = row.get(column['key'], '')
                text = exposure(value) if column.get('format') == 'exposure' else (f'{value:g}'.replace('.', ',') if isinstance(value, float) else str('' if value is None else value))
                item = QTableWidgetItem(text)
                if column.get('format') in ('number', 'exposure'):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                table.setItem(r, c, item)
        # The column with the longest text takes the free width; a short table is as tall as its rows.
        longest = max(range(len(columns)), key=lambda c: max((len(table.item(r, c).text()) for r in range(table.rowCount())), default=0), default=None)
        if longest is not None:
            table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
            table.horizontalHeader().setSectionResizeMode(longest, QHeaderView.Stretch)
            for r in range(table.rowCount()):
                table.item(r, longest).setToolTip(table.item(r, longest).text())
        if table.rowCount() <= 12:
            table.setFixedHeight(28 + 24 * max(1, table.rowCount()) + 4)
        else:
            table.setMinimumHeight(320)
        if e.get('command'):
            table.cellClicked.connect(lambda r, _c, e=e: self.send(e, row=r))
        return self._labelled(e, table)

    def _list(self, e):
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        if e.get('label'):
            lay.addWidget(QLabel(e['label']))
        for item in e.get('items', []):
            line = QFrame()
            line.setObjectName('pluginrow')
            row = QHBoxLayout(line)
            row.setContentsMargins(6, 3, 4, 3)
            text = QLabel(item.get('label', '') + (f"\n{item['description']}" if item.get('description') else ''))
            text.setWordWrap(True)
            if item.get('tone') in TONES:
                text.setStyleSheet(f"color:{TONES[item['tone']]}")
            row.addWidget(text, 1)
            if item.get('status'):
                status = self._muted(item['status'])
                status.setWordWrap(False)
                row.addWidget(status)
            if e.get('command'):
                action = QPushButton(e.get('actionLabel') or 'Избери')
                action.setEnabled(not item.get('disabled'))
                action.clicked.connect(lambda *_, e=e, i=item['id']: self.send(e, item_id=i))
                row.addWidget(action)
            lay.addWidget(line)
        if not e.get('items'):
            lay.addWidget(self._muted('Няма редове.'))
        return box

    def _chart(self, e):
        return Chart(e)

    def _console(self, e):
        view = QPlainTextEdit(e.get('value', ''))
        view.setReadOnly(True)
        view.setObjectName('pluginconsole')
        view.setStyleSheet('QPlainTextEdit#pluginconsole{background:#141414;color:#b9d8b6;font-family:Consolas;font-size:8.5pt;border:1px solid #333}')
        view.setMinimumHeight(110)
        view.verticalScrollBar().setValue(view.verticalScrollBar().maximum())
        return self._labelled(e, view)

    def _image(self, e):
        label = Picture(QSize(420, 320) if self.narrow else QSize(1000, 460))
        def work():
            return self.app.plugins.image_asset(self.plugin_id, e['assetId']) if e.get('assetId') else None
        def done(data):
            try:
                label.show_image(QImage.fromData(data) if data else QImage())
            except RuntimeError:
                pass
        background(work, done, lambda error: label.setText(str(error)))
        return self._labelled(e, label)

    # Commands ------------------------------------------------------------------------------
    def values(self):
        out = {}
        for key, read in self.fields.items():
            try:
                out[key] = read()
            except RuntimeError:  # a field drawn again meanwhile
                pass
        return out

    def send(self, e, row=None, item_id=None):
        if e['type'] != 'frames':  # a button is about the frame that is chosen now: the plugin hears of it first
            for shown, view in self.shown:
                if shown['type'] == 'frames' and view is not None:
                    view.flush()
        if self.busy:  # done after it, in the order they were pressed; of several frames only the last
            if self.waiting and self.waiting[-1][0]['id'] == e['id'] and e['type'] == 'frames':
                self.waiting.pop()
            self.waiting.append((e, row, item_id))
            return
        self.busy = True
        values, context = self.values(), self.context()
        def work():
            return self.app.plugins.input(self.plugin_id, self.contribution_id, e['id'], values, row, context, item_id)
        def done(response):
            self.busy = False
            respond(self, self.app, self.plugin_id, response)
            if self.on_response:
                self.on_response(response)
            following()
        def failed(error):
            self.busy, self.waiting = False, []
            QMessageBox.warning(self, 'Плъгин', str(error))
        def following():
            if self.waiting:
                events(self.app).poll()  # the fields as the first command left them
                self.send(*self.waiting.pop(0))
        background(work, done, failed)


class PluginColumn(PluginForm):
    """The settings in the column of a tool, as the program draws its own: a group is a section with its title,
    a field stands beside its name. A name that has no room there stands above its field."""
    narrow = True
    LEAST, MOST = 60, 92  # how wide the names before the lists may be
    ROOM = 146  # for the name before a number

    def __init__(self, *args, **more):
        self.names, self.field, self.first = self.LEAST, 0, None  # what a Section asks its column
        super().__init__(*args, **more)

    def _wide(self, text):
        return self.fontMetrics().horizontalAdvance(translate.tr(text)) + 2

    def render(self, elements):
        def lists(items):
            for e in items:
                if e['type'] == 'select' and e.get('presentation') != 'segments' and e.get('label'):
                    yield self._wide(e['label'])
                yield from lists(e.get('children', []))
        names = max([self.LEAST, *(w for w in lists(elements) if w <= self.MOST)])
        first = next((e['id'] for e in elements if e.get('visible') is not False), None)
        if (names, first) != (self.names, self.first):  # every row is laid out again
            self.names, self.first = names, first
            for _, widget in self.shown:
                if widget is not None:
                    widget.deleteLater()
            self.shown = []
        super().render(elements)

    def _labelled(self, e, control, beside=False):
        box, name = Section(self, '', False, None), e.get('label') or ''
        alone = name and not isinstance(control, QLineEdit) and self._wide(name) > (self.ROOM if isinstance(control, QDoubleSpinBox) else self.names if isinstance(control, QComboBox) else 0)
        if alone:
            label = QLabel(name)
            label.setObjectName('fieldname')
            label.setWordWrap(True)
            box.put(label)
            name = ''
        if isinstance(control, QComboBox):
            box.pick(name, control)
        elif isinstance(control, QDoubleSpinBox):
            box.num(name, control)
        elif isinstance(control, QLineEdit):
            box.text(name, control, below=bool(name))
        else:
            box.put(control)
        if e.get('help'):
            box.setToolTip(e['help'])
            control.setToolTip(e['help'])
        return box

    def _text(self, e):
        label = super()._text(e)
        label.setContentsMargins(0, 1, 0, 2)
        return label

    def _checkbox(self, e):
        return Section(self, '', False, None).tick(super()._checkbox(e), tip=e.get('help') or e.get('label', ''))

    def _group(self, e):
        box = Section(self, e.get('label') or '', bool(e.get('label')) and e['id'] != self.first, None)
        self._children(box.rows, e)
        return box


def respond(widget, app, plugin_id, response, quiet=False):
    """What a plugin's answer asks the program to do. `quiet`: a message goes to the status bar
    (the answer to opening a tool), not into a window."""
    if not isinstance(response, dict):
        return
    window = widget.window()
    status = getattr(window, 'status', None)
    def tell(text):  # a short notice at the bottom, as in Beta 1.4 (no window to close)
        if hasattr(status, 'showMessage'):
            status.showMessage(text, 10000)
        elif not quiet:
            QMessageBox.information(widget, 'Плъгин', text)
    if isinstance(response.get('message'), str):
        tell(response['message'])
    for action in response.get('uiActions') or []:
        kind = action.get('type')
        if kind == 'message':
            tell(action['text'])
        elif kind == 'copy':
            QGuiApplication.clipboard().setText(action['text'])
            if hasattr(status, 'showMessage'):
                status.showMessage('Копирано.', 4000)
        elif kind == 'open-archive' and hasattr(window, 'archive'):
            window.side.show_tab('archive') if hasattr(window, 'side') else None
            window.archive.go(action['archiveId'], action.get('relativePath', ''))
        elif kind == 'open-settings' and hasattr(window, 'settings'):
            window.settings({'appearance': 'look', 'customization': 'view', 'plugins': 'plugins', 'language': 'language', 'diagnostics': 'about'}.get(action.get('tab'), 'plugins'))
        elif kind == 'open-contribution' and hasattr(window, 'open_plugin_tool'):
            window.open_plugin_tool(plugin_id, action['contributionId'])
        elif kind == 'refresh' and action.get('target') == 'archive' and hasattr(window, 'archive'):
            window.archive.refresh()
        elif kind == 'create-archive' and hasattr(window, 'archive'):
            from Interface.archive_create import ArchiveCreateDialog
            dialog = ArchiveCreateDialog(app, window)
            dialog.new.start_with(action['template'])
            if dialog.exec():
                window.archive.load()
                tool = widget
                while tool is not None and not isinstance(tool, PluginTool):
                    tool = tool.parentWidget()
                if tool is not None:
                    tool.activate()  # the plugin sees the new archive
        elif kind == 'open-work' and hasattr(window, 'open_image'):
            from Backend.Foundation.runtime import within
            window.open_image(str(within(app.exchange.session(plugin_id, action['session'])[0], action['relative'])), action['title'], deletable=False)
        elif kind == 'navigate' and hasattr(window, 'side'):
            window.side.show_tab({'plans': 'groups'}.get(action.get('route'), 'archive'))


def contribution(app, plugin_id, contribution_id):
    """(plugin, contribution) as the engine lists them, with the published fields."""
    for p in app.plugins.list():
        if p['id'] == plugin_id:
            for c in p['contributions']:
                if c['id'] == contribution_id:
                    return p, c
    raise ValueError('Полето на плъгина вече не е налично. Включи плъгина отново от Настройки › Плъгини.')


class PluginTool(QWidget):
    """A plugin's tool in the work area: what it does in the rail, its settings beside it, results right."""
    status = Signal(str)

    def __init__(self, app, plugin_id, contribution_id, parent=None):
        super().__init__(parent)
        from Interface.quality_tool import STYLE
        self.setObjectName('qualitytool')
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet(STYLE)
        self.app, self.plugin_id, self.contribution_id, self.ids = app, plugin_id, contribution_id, []
        plugin, entry = contribution(app, plugin_id, contribution_id)
        self.title = entry.get('title') or plugin['name']
        self.header = ToolHeader(self.title, icon=icons.plugin_icon(plugin))
        tag = QLabel()
        tag.setObjectName('muted')
        tag.setText(tag.fontMetrics().elidedText(self.title, Qt.ElideRight, 150))
        tag.setToolTip('\n'.join(filter(None, (self.title, entry.get('description'), f"Плъгин · {plugin['name']} {plugin['version']}"))))
        tag.setStyleSheet('border:1px solid #444;border-radius:8px;padding:0 6px;font-size:8pt')
        self.header.layout().insertWidget(1, tag)
        context = lambda: dict(ids=list(self.ids)) if self.ids else {}
        self.left = PluginColumn(app, plugin_id, contribution_id, context)
        self.right = PluginForm(app, plugin_id, contribution_id, context)
        self.right.fields = self.left.fields  # one set of values: a command on the right sends the settings on the left
        self.activity = None
        activity_entry = next((c for c in plugin['contributions'] if c['slot'] == 'tool-activity'), None)

        self.body = Fields()
        self.body.lay.addWidget(self.left)
        if activity_entry is not None:
            self.activity = PluginColumn(app, plugin_id, activity_entry['id'], context)
            self.activity_id = activity_entry['id']
            self.body.section(activity_entry.get('title') or 'Незавършена работа').put(self.activity)
        self.rail, self.acts = Rail(self.header.icon), []

        self.right_part = QWidget()
        right = QHBoxLayout(self.right_part)
        right.setContentsMargins(0, 0, 0, 0)
        line = QFrame()
        line.setObjectName('divider')
        line.setFixedWidth(1)
        right.addWidget(line)
        right_scroll = QScrollArea()
        holder = QWidget()
        holder.setObjectName('pluginright')
        holder.setAttribute(Qt.WA_StyledBackground)
        holder.setStyleSheet('QWidget#pluginright{background:#1e1e1e}')
        holder_lay = QVBoxLayout(holder)
        holder_lay.setContentsMargins(8, 8, 8, 8)
        holder_lay.addWidget(self.right, 1)
        self.spare = QWidget()  # the free height under the fields, unless a table of frames takes it
        self.spare.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        holder_lay.addWidget(self.spare, 1000)
        right_scroll.setWidget(holder)
        right_scroll.setWidgetResizable(True)
        right_scroll.setFrameShape(QFrame.NoFrame)
        right.addWidget(right_scroll, 1)
        self.right_part.hide()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self.rail)
        row.addWidget(headed(self.header, self.body))
        row.addWidget(self.right_part, 1)
        self.wide, self.grown = 962, None
        events(app).event.connect(self._event)
        self.elements = self.first = entry.get('elements', [])  # drawn when shown: only then the window can open to the right
        self._acts(self.first)
        if activity_entry is not None:
            self.activity.render(activity_entry.get('elements', []))

    def showEvent(self, event):
        super().showEvent(event)
        if self.first is not None:
            QTimer.singleShot(0, self, lambda: self.first is not None and self.draw(self.first))

    from Interface.quality_tool import QualityTool as _Q
    _holder, _open_chart, _fit_in_area = _Q._holder, _Q._open_chart, _Q._fit_in_area
    del _Q

    def _acts(self, elements):
        """The rail again, when something in it is new. A plugin without one has its buttons in the column."""
        acts = [e for e in elements if in_rail(e)]
        if acts != self.acts or not hasattr(self, 'NARROW'):
            self.acts = acts
            self.rail.clear()
            for group in acts:
                self.rail.line()
                for e in group.get('children', []):
                    if e.get('visible') is not False:
                        sign = icon_of(e) if e.get('icon') else icons.tool_icon('Бърз преглед', 20)
                        b = self.rail.add(sign, e['label'], e.get('help') or e['label'], lambda e=e: self.left.press(e), SIGNS.get(e.get('tone'), icons.GREY), blue=e.get('tone') == 'primary')
                        b.setEnabled(not e.get('disabled'))
            self.rail.setVisible(bool(acts))
            self.header.picture.setVisible(not acts)
            before, self.NARROW = getattr(self, 'NARROW', None), 250 + (Rail.WIDTH if acts else 0)
            holder = self._holder()
            if before and holder is not None:
                if own := held(holder):
                    own.setWidth(own.width() + self.NARROW - before)
                else:
                    holder.resize(holder.width() + self.NARROW - before, holder.height())

    def _with_files(self, elements):
        """The column says first how many files are chosen in the archive: in the plugin's own „Кадри“, or before all."""
        if not self.ids:
            return elements
        note = dict(type='text', id='0', value=f'{len(self.ids)} файла от архива', tone='muted')  # no field of a plugin has this name
        own = next((e for e in elements if e['type'] == 'group' and e.get('label') == 'Кадри'), None)
        if own:
            return [dict(own, children=[note, *own.get('children', [])]), *(e for e in elements if e is not own)]
        loose = next((n for n, e in enumerate(elements) if e['type'] == 'group'), len(elements))
        return [dict(type='group', id='00', label='Избрано', children=[note, *elements[:loose]]), *elements[loose:]]

    def _settings(self):
        self.left.render(self._with_files([e for e in self.elements if not heavy(e) and not in_rail(e)]))
        self.right.fields = self.left.fields = {**self.right.fields, **self.left.fields}

    def draw(self, elements):
        self.elements, self.first = elements, None
        self._acts(elements)
        heavy_ones = [e for e in elements if heavy(e)]
        self.right.render(heavy_ones)
        for view in self.right.findChildren(QWidget, 'framesview'):
            view.title = self.title
        self.spare.setVisible(not any(e['type'] == 'frames' for e in heavy_ones))
        self._settings()
        if bool(heavy_ones) == self.right_part.isHidden():
            self.grown = None  # the window itself changes its size
        self._open_chart(bool(heavy_ones))
        QTimer.singleShot(300, self, self._grow)

    def _grow(self):
        """As tall as its settings, within the work area, until the user sets another height or snaps it."""
        holder = self._holder()
        area = holder.parentWidget() if holder is not None else None
        if area is None or held(holder):
            return
        opening = getattr(self, 'opening', None)
        if opening is not None and opening.state() == opening.State.Running:
            return QTimer.singleShot(100, self, self._grow)
        if self.grown is None:
            self._fit_in_area()
        elif self.grown != holder.height():
            return
        needed = max(self.header.height() + self.body.sizeHint().height(), self.rail.sizeHint().height() if self.acts else 0)
        tall = min(area.height(), max(holder.height(), needed + holder.height() - self.height()))
        if tall > holder.height():
            holder.move(holder.x(), max(0, min(holder.y(), area.height() - tall)))  # up, when there is no room below
            holder.resize(holder.width(), tall)
        self.grown = holder.height()

    def _event(self, item):
        try:
            if item.get('plugin') != self.plugin_id:
                return
            if item.get('name') == 'plugin.ui.changed':
                if item.get('contribution') == self.contribution_id:
                    self.draw(item.get('elements') or [])
                elif self.activity is not None and item.get('contribution') == self.activity_id:
                    self.activity.render(item.get('elements') or [])
            elif item.get('name') == 'plugin.message':
                self.status.emit(item.get('message', ''))
        except RuntimeError:  # the window was closed
            pass

    def set_files(self, ids):
        """The archive choice goes to the plugin (as when it was opened from the tools)."""
        self.ids = list(ids)
        if self.first is None:
            self._settings()
        if not hasattr(self, 'later'):
            self.later = QTimer(self, singleShot=True, interval=400, timeout=self.activate)
        self.later.start()

    def activate(self):
        context = dict(ids=list(self.ids)) if self.ids else {}
        def work():
            return self.app.plugins.activate(self.plugin_id, self.contribution_id, context)
        def done(response):
            try:
                respond(self, self.app, self.plugin_id, response, quiet=True)
            except RuntimeError:
                pass
        background(work, done, lambda error: self.status.emit(f'{self.title}: {error}'))


# Stage 2: the other places where plugins show their fields ------------------------------------
def approved(app, slot):
    """(plugin, contribution) of the enabled plugins allowed to show an interface, for one place."""
    try:
        plugins = app.plugins.list()
    except Exception:
        return []
    return [(p, c) for p in plugins if p.get('enabled') and p.get('uiAllowed') for c in p.get('contributions', []) if c.get('slot') == slot]


def context_for(plugin, archive_id=None, ids=()):
    """What a plugin is told about the choice; the files only when it may read the archive."""
    value = {}
    if archive_id:
        value['archiveId'] = archive_id
    if ids and any(r.get('id') == 'archive.read' for r in plugin.get('permissions', [])):
        value['ids'] = list(ids)[:50000]
    return value


class PluginPanel(QScrollArea):
    """One plugin field set in a scrolling page (an archive tab, a picture's side panel, a settings box)."""
    def __init__(self, app, plugin, entry, context=None, parent=None):
        super().__init__(parent)
        self.app, self.plugin, self.entry = app, plugin, entry
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName('pluginpanel')
        body.setAttribute(Qt.WA_StyledBackground)
        body.setStyleSheet('QWidget#pluginpanel{background:#252525}')
        lay = QVBoxLayout(body)
        lay.setContentsMargins(10, 8, 10, 10)
        lay.setSizeConstraint(QLayout.SetMinimumSize)
        head = QLabel(entry.get('title') or plugin['name'])
        head.setObjectName('fieldhead')
        head.setToolTip(f"Плъгин · {plugin['name']} {plugin['version']}")
        lay.addWidget(head)
        if entry.get('description'):
            text = QLabel(entry['description'])
            text.setObjectName('muted')
            text.setWordWrap(True)
            lay.addWidget(text)
        self.form = PluginForm(app, plugin['id'], entry['id'], context or (lambda: {}))
        self.form.render(entry.get('elements', []))
        lay.addWidget(self.form)
        lay.addStretch(1)
        self.setWidget(body)
        events(app).event.connect(self._event)

    def _event(self, item):
        try:
            if item.get('name') == 'plugin.ui.changed' and item.get('plugin') == self.plugin['id'] and item.get('contribution') == self.entry['id']:
                self.form.render(item.get('elements') or [])
        except RuntimeError:
            pass

    def activate(self, context):
        plugin, entry = self.plugin['id'], self.entry['id']
        def work():
            return self.app.plugins.activate(plugin, entry, context)
        def done(response):
            try:
                respond(self, self.app, plugin, response, quiet=True)
            except RuntimeError:
                pass
        background(work, done, lambda error: None)


class HeaderChip(QPushButton):
    """A plugin's short state in the top bar (its text and metric fields); a click opens its settings."""
    def __init__(self, app, plugin, entry, open_settings):
        super().__init__()
        self.app, self.plugin, self.entry = app, plugin, entry
        self.setObjectName('pluginchip')
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet('QPushButton#pluginchip{background:transparent;border:1px solid #3a3a3a;border-radius:9px;padding:1px 8px;font-size:8pt;color:#cfcfcf}'
                           'QPushButton#pluginchip:hover{border-color:#555}')
        self.clicked.connect(lambda: open_settings(plugin['id']))
        self.draw(entry.get('elements', []))
        events(app).event.connect(self._event)

    def draw(self, elements):
        parts, tips, tone = [], [], None
        def visit(items):
            nonlocal tone
            for e in items:
                if e.get('visible') is False:
                    continue
                if e['type'] == 'group':
                    visit(e.get('children', []))
                elif e['type'] in ('text', 'metric') and e.get('value') not in (None, ''):
                    parts.append(f"{e['value']}{(' ' + e['unit']) if e.get('unit') else ''}")
                    tips.append(f"{e.get('label') or ''} {e['value']}".strip())
                    tone = e.get('tone') if e.get('tone') in TONES else tone
        visit(elements)
        name = self.entry.get('title') or self.plugin['name']
        parts = [x for x in parts if x != name]  # the name is said once
        text = name + ((' · ' + ' · '.join(parts)) if parts else '')
        self.setText(self.fontMetrics().elidedText(text, Qt.ElideRight, 220))
        self.setToolTip(name + ('\n' + '\n'.join(tips) if tips else '') + '\nКлик: настройките на плъгина')
        if tone:
            self.setStyleSheet(self.styleSheet() + f'QPushButton#pluginchip{{color:{TONES[tone]}}}')

    def _event(self, item):
        try:
            if item.get('name') == 'plugin.ui.changed' and item.get('plugin') == self.plugin['id'] and item.get('contribution') == self.entry['id']:
                self.draw(item.get('elements') or [])
        except RuntimeError:
            pass


class PluginPlaces(QObject):
    """Keeps the plugins' places in the main window in step with the enabled plugins:
    archive tabs in the right panel, chips in the top bar, the strip under the archive address,
    the quality tool's plugin section and the buttons beside pictures."""
    def __init__(self, window):
        super().__init__(window)
        self.window, self.app = window, window.app
        self.tabs, self.chips, self.anchors = {}, [], []
        events(self.app).event.connect(self._event)
        self.later = QTimer(self, singleShot=True, interval=500, timeout=self._activate_archive)
        window.archive.selectionChanged.connect(lambda *_: self.later.start())
        self.sync()

    def _event(self, item):
        if item.get('name') in ('plugins.changed', 'plugin.ui.removed'):
            QTimer.singleShot(0, self.sync)

    def _archive_context(self, plugin):
        archive = self.window.archive
        return context_for(plugin, getattr(archive, 'archive', None), archive.chosen_ids())

    def sync(self):
        w = self.window
        translate.learn(self.app.plugins.records.values())
        # Archive tabs
        wanted = {f"plugin:{p['id']}:{c['id']}": (p, c) for p, c in approved(self.app, 'archive')}
        for key in [k for k in self.tabs if k not in wanted]:
            w.side.remove_panel(key)
            self.tabs.pop(key)
        for key, (p, c) in wanted.items():
            if key not in self.tabs:
                panel = PluginPanel(self.app, p, c, lambda p=p: self._archive_context(p))
                self.tabs[key] = panel
                w.side.add_panel(key, c.get('title') or p['name'], panel)
        # Chips in the top bar
        for chip in self.chips:
            chip.deleteLater()
        self.chips = []
        for p, c in approved(self.app, 'header'):
            chip = HeaderChip(self.app, p, c, self.open_settings)
            w.top.plugin_row.addWidget(chip)
            self.chips.append(chip)
        # The strip under the archive address
        for strip in self.anchors:
            strip.deleteLater()
        self.anchors = []
        for p, c in approved(self.app, 'anchor'):
            if c.get('anchor') == 'archive.location':
                form = PluginForm(self.app, p['id'], c['id'], lambda p=p: self._archive_context(p))
                form.render(c.get('elements', []))
                strip = QFrame()
                strip.setObjectName('pluginstrip')
                strip.setStyleSheet('QFrame#pluginstrip{border-bottom:1px solid #3a3a3a}')
                lay = QVBoxLayout(strip)
                lay.setContentsMargins(8, 4, 8, 4)
                lay.addWidget(form)
                events(self.app).event.connect(lambda item, form=form, p=p, c=c: self._redraw(form, item, p, c))
                w.archive.anchor_host.addWidget(strip)
                self.anchors.append(strip)
        if 'Качество на кадрите' in w.tools:
            w.tools['Качество на кадрите']._plugins()
        self._activate_archive()

    @staticmethod
    def _redraw(form, item, plugin, entry):
        try:
            if item.get('name') == 'plugin.ui.changed' and item.get('plugin') == plugin['id'] and item.get('contribution') == entry['id']:
                form.render(item.get('elements') or [])
        except RuntimeError:
            pass

    def _activate_archive(self):
        for panel in self.tabs.values():
            try:
                panel.activate(self._archive_context(panel.plugin))
            except RuntimeError:
                pass

    def open_settings(self, plugin_id):
        self.window.settings('plugins')
        page = next((c for p, c in approved(self.app, 'settings') if p['id'] == plugin_id), None)
        if page is not None:
            self.window.settings_window.open_plugin_page(plugin_id, page['id'])

    def decorate(self, image_window, ids=()):
        """The picture-tools of plugins (viewer-tools) as buttons in the picture's side strip."""
        for p, c in approved(self.app, 'viewer-tools'):
            image_window.add_plugin(p, c, lambda p=p: context_for(p, None, ids))
