"""The tool „Памет“: what takes the space of the archives, what was made of each frame, and what can go.

The map (Interface/memory_map.py) shows archive › object › night › frames. Everything that removes files
asks first, sends them to a trash and can be undone with Ctrl+Z.
"""
from __future__ import annotations
import datetime as dt
import html
from pathlib import Path
from PySide6.QtCore import QFile, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QMenu, QMessageBox, QSizePolicy, QVBoxLayout, QWidget)
from Backend.Archive import packing
from Backend.Archive.usage import Usage
from Interface.memory_map import MemoryMap
from Interface.quality_tool import bulgarian, flow, number, small
from Interface.side_tool import Line, SideTool, gib, hours, muted
from Interface.translate import tr
from Interface.worker import background

NONE = '#5d6b7a'
# FWHM against the median of the same telescope, object and filter (Backend/Archive/usage.py)
QUALITY = [(1.10, '#55db75', 'Обичайна или по-добра'), (1.25, '#b7cf55', 'С 10 – 25 % по-лоша'),
           (1.50, '#f0a644', 'С 25 – 50 % по-лоша'), (float('inf'), '#ef6262', 'Над 50 % по-лоша')]
USED = [('stack', '#5fd39a', 'В стак'), ('analysis', '#5aa9ff', 'Само в анализ'), ('excluded', '#7a7a7a', 'Отхвърлен'), ('free', '#46505c', 'Неизползван')]
FILTERS = {'L': '#d8d8d8', 'LUM': '#d8d8d8', 'R': '#ef6262', 'G': '#55db75', 'B': '#5aa9ff', 'HA': '#c8455a', 'H': '#c8455a',
           'OIII': '#3fc1b0', 'O': '#3fc1b0', 'SII': '#a0522d', 'S': '#a0522d', 'IRCUT': '#7fb2e5', 'LP': '#f0a644'}
MORE = ['#c77dff', '#b7cf55', '#e58fb1', '#8fd0c0', '#d0b070', '#9aa0ff']
AGES = [(30, '#a8d1ff', 'До 1 месец'), (182, '#6fa8e8', '1 – 6 месеца'), (365, '#3f78c0', '6 – 12 месеца'), (float('inf'), '#2f4f85', 'Над 1 година')]
MODES = [('quality', 'Качество (FWHM)'), ('used', 'Обработка'), ('filter', 'Филтър'), ('age', 'Възраст')]


def use_of(f):
    return 'excluded' if f.decision == 'excluded' else 'stack' if f.stacked else 'analysis' if f.analysed else 'free'


def bands(mode, frames):
    """[(key, colour, name)] and the key of a frame, for a way of colouring."""
    if mode == 'quality':
        rows = [(i, colour, name) for i, (_, colour, name) in enumerate(QUALITY)] + [(None, NONE, 'Без измерване')]
        return rows, lambda f: None if f.ratio is None else next(i for i, q in enumerate(QUALITY) if f.ratio <= q[0])
    if mode == 'used':
        return USED, use_of
    if mode == 'age':
        today = dt.date.today()
        def age(f):
            try:
                days = (today - dt.date.fromisoformat((f.night or f.observed)[:10])).days
            except ValueError:
                return None
            return next(i for i, a in enumerate(AGES) if days <= a[0])
        return [(i, colour, name) for i, (_, colour, name) in enumerate(AGES)] + [(None, NONE, 'Без дата')], age
    names, spare = sorted({f.filter for f in frames if f.filter}), iter(MORE * 50)
    return [(n, FILTERS.get(n.upper().replace('-', '')) or next(spare), n) for n in names] + [('', NONE, 'Без филтър')], lambda f: f.filter


class Links(QWidget):
    """What the chosen frames went into: frames → stack → picture, frames → analysis."""
    opened = Signal(object)

    def __init__(self):
        super().__init__()
        self.setFixedHeight(134)
        self.setMouseTracking(True)
        self.columns, self.joints, self.note, self.places = [], [], '', []

    def show_links(self, columns, joints, note=''):
        """columns: lists of (key, title, line, colour, data); joints: pairs of keys."""
        self.columns, self.joints, self.note = columns, joints, note
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor('#1b1b1b'))
        self.places = []
        if self.note:
            p.setPen(QColor('#9a9a9a'))
            p.drawText(QRectF(self.rect()).adjusted(12, 8, -12, -8), Qt.AlignLeft | Qt.AlignVCenter | Qt.TextWordWrap, self.note)
            return
        width = min(230, (self.width() - 20 - 46 * (len(self.columns) - 1)) / max(1, len(self.columns)))
        places = {}
        for i, column in enumerate(self.columns):
            step = min(44, (self.height() - 8) / max(1, len(column)))
            top = (self.height() - step * len(column)) / 2
            for j, (key, *_) in enumerate(column):
                places[key] = QRectF(10 + i * (width + 46), top + j * step + 2, width, step - 4)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor('#6a6a6a'), 1.4))
        for a, b in self.joints:
            if a in places and b in places:
                a, b = places[a], places[b]
                middle = (a.right() + b.left()) / 2
                path = QPainterPath(QPointF(a.right(), a.center().y()))
                path.cubicTo(middle, a.center().y(), middle, b.center().y(), b.left(), b.center().y())
                p.drawPath(path)
        lines = p.fontMetrics()
        for column in self.columns:
            for key, title, line, colour, data in column:
                r = places[key]
                p.setPen(QPen(QColor(colour), 1))
                p.setBrush(QColor('#2b2b2b'))
                p.drawRoundedRect(r, 5, 5)
                p.fillRect(QRectF(r.x() + 1, r.y() + 5, 3, r.height() - 10), QColor(colour))
                inner = r.adjusted(11, 2, -5, -2)
                p.setPen(QColor('#e4e4e4'))
                both = r.height() >= 2 * lines.height() + 2
                p.drawText(inner, Qt.AlignLeft | (Qt.AlignTop if both else Qt.AlignVCenter), lines.elidedText(tr(title), Qt.ElideMiddle, int(inner.width())))
                if both:
                    p.setPen(QColor('#9a9a9a'))
                    p.drawText(inner, Qt.AlignLeft | Qt.AlignBottom, lines.elidedText(tr(line), Qt.ElideRight, int(inner.width())))
                self.places.append((r, title + '\n' + line, data))

    def _at(self, event):
        return next(((text, data) for r, text, data in self.places if r.contains(event.position())), ('', None))

    def mouseMoveEvent(self, event):
        text, data = self._at(event)
        self.setToolTip(text)
        self.setCursor(Qt.PointingHandCursor if data else Qt.ArrowCursor)

    def mousePressEvent(self, event):
        data = self._at(event)[1]
        if data and event.button() == Qt.LeftButton:
            self.opened.emit(data)


class MemoryTool(SideTool):
    NAME = 'Памет'

    def build(self):
        self.usage, self.made, self.ids, self.chosen, self.path = Usage(self.app), None, {}, set(), ()
        self.reading, self.again, self.saving, self.estimating, self.estimate_again = False, False, None, False, False

        lay = self.block('Показва')
        form = QFormLayout()
        form.setSpacing(3)
        self.archive, self.colours = QComboBox(), QComboBox()
        for key, name in MODES:
            self.colours.addItem(name, key)
        form.addRow('Архив', self.archive)
        form.addRow('Цвят', self.colours)
        lay.addLayout(form)
        self.legend = QVBoxLayout()
        self.legend.setSpacing(1)
        lay.addLayout(self.legend)

        lay = self.block('Може да се освободи')
        self.free = {}
        for key, name, tip, act in (
                ('excluded', 'Отхвърлени кадри', 'Избира отхвърлените кадри; после „В кошчето…“', lambda: self.choose([f.id for f in self.made.frames if f.decision == 'excluded'])),
                ('pack', 'Компресия без загуба', 'Избира кадрите, които могат да се компресират; после „Компресирай…“', lambda: self.choose([f.id for f in self.usage.compressible(self.made)])),
                ('updates', 'Стари обновявания', 'Изтеглените пакети на програмата', self.clear_updates),
                ('reports', 'Отчети от анализи', 'Запазените анализи от „Качество на кадрите“', self.clear_reports),
                ('copies', 'Дубликати', 'Избира втория и следващите файлове с еднакво съдържание', lambda: self.choose(self.made.copies)),
                ('trash', 'Кошче', 'Отваря кошчето', self.open_trash)):
            self.free[key] = line = Line(name, '…', tip=tip)
            line.clicked.connect(act)
            lay.addWidget(line)

        lay = self.block('Избрани')
        self.info = muted('Избери от картата или от списъка горе.', True)
        lay.addWidget(self.info)
        self.b_open = small('Отвори', 'Отваря до 8 файла')
        self.b_show = small('Покажи в архива')
        self.b_blink = small('Бърз преглед', 'Кадрите един след друг, като филм')
        self.b_pack = small('Компресирай…', 'Без загуба на данни; Siril чете файловете направо')
        self.b_trash = small('В кошчето…')
        self.b_link = small('Свържи с кадрите…', 'Кажи от кои кадри е направен този стак')
        lay.addLayout(flow(self.b_open, self.b_show, self.b_blink, self.b_pack))
        lay.addWidget(self.b_trash)
        lay.addWidget(self.b_link)
        self.b_link.hide()

        top = QWidget()
        row = QHBoxLayout(top)
        row.setContentsMargins(8, 5, 8, 5)
        self.crumbs, self.disk = QLabel(), muted()
        self.crumbs.setTextFormat(Qt.RichText)
        self.crumbs.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.crumbs.linkActivated.connect(lambda n: self.enter(self.path[:int(n)]))
        row.addWidget(self.crumbs, 1)
        row.addWidget(self.disk)
        self.right.addWidget(top)
        self.map = MemoryMap(self.words, gib)
        self.map.names = self.name_of
        self.right.addWidget(self.map, 1)
        head = QLabel('  Връзки на избраното')
        head.setFixedHeight(22)
        head.setStyleSheet('background:#252525;color:#cccccc;font-weight:600')
        self.links = Links()
        self.right.addWidget(head)
        self.right.addWidget(self.links)

        self.archive.currentIndexChanged.connect(lambda _: self.enter((self.archive.currentData(),) if self.archive.currentData() else ()))
        self.colours.currentIndexChanged.connect(lambda _: self.render())
        self.map.picked.connect(self._picked)
        self.map.entered.connect(self.enter)
        self.map.opened.connect(lambda ident: self.host.open_files([ident]))
        self.map.program.connect(self._program)
        self.map.asked.connect(self._menu)
        self.links.opened.connect(self._open_link)
        self.b_open.clicked.connect(lambda: self.host.open_files(self.picked()))
        self.b_show.clicked.connect(self.show_in_archive)
        self.b_blink.clicked.connect(self.blink)
        self.b_pack.clicked.connect(self.pack)
        self.b_trash.clicked.connect(self.trash)
        self.b_link.clicked.connect(self.link)
        from Interface.plugin_ui import events
        self.later = QTimer(self, singleShot=True, interval=800, timeout=self.reload)
        events(self.app).archive_changed.connect(self.later.start)
        self.render()
        self.reload()

    # Data
    def came_back(self):
        self.later.start()

    def reload(self):
        if self.reading:  # the answer on its way is older than this change
            self.again = True
            return
        self.reading, self.again = True, False
        self.waiting(True)
        def done(made):
            self.reading = False
            self.waiting(False)
            self.made, self.ids = made, made.by_id()
            self.chosen &= self.ids.keys()
            self._fill_archives()
            if not any((f.archive, f.object, f.night)[:len(self.path)] == self.path for f in made.frames):
                self.path = ()
            self.render()
            self._estimate()
            if self.again:
                self.reload()
        def failed(error):
            self.reading = False
            self.waiting(False)
            self.links.show_links([], [], f'Паметта не се прочете: {error}')
        background(self.usage.read, self._alive(done), self._alive(failed))

    @staticmethod
    def _alive(answer):
        """The window can be closed before an answer comes."""
        def call(value):
            try:
                answer(value)
            except RuntimeError as error:
                if 'already deleted' not in str(error):
                    raise
        return call

    def _estimate(self):
        if self.estimating:  # what is asked for now is counted when the first one is ready
            self.estimate_again = True
            return
        self.estimating, self.estimate_again = True, False
        frames = self.usage.compressible(self.made)
        def show(saving):
            self.estimating = False
            if self.estimate_again:
                self._estimate()
                return
            self.saving = saving
            self.free['pack'].value.setText('≈ ' + gib(saving) if saving else '0')
            self.free['pack'].set_can(bool(saving))
        background(lambda: self.usage.estimate(frames), self._alive(show), self._alive(lambda error: show(0)))

    def _fill_archives(self):
        self.archive.blockSignals(True)
        self.archive.clear()
        self.archive.addItem('Всички архиви', '')
        for ident, name in self.made.archives.items():
            self.archive.addItem(name, ident)
        self.archive.setCurrentIndex(max(0, self.archive.findData(self.path[0] if self.path else '')))
        self.archive.blockSignals(False)

    def name_of(self, key):
        if len(key) == 1:
            return self.made.archives.get(key[0], key[0])
        return key[-1] or ('Без обект' if len(key) == 2 else 'Без дата')

    def words(self, f):
        parts = [f.name, gib(f.size)]
        if f.fwhm:
            parts.append(f'FWHM {number(f.fwhm)} px' + (f' · {number(f.ratio)} × обичайния' if f.ratio else ''))
        parts.append(next(name for key, _, name in USED if key == use_of(f)) + (' · заключен' if f.locked else ''))
        return '\n'.join(parts)

    def scoped(self):
        return [f for f in self.made.frames if (f.archive, f.object, f.night)[:len(self.path)] == self.path]

    def picked(self):
        """The chosen ids, in the order of the map."""
        return [f.id for f in self.made.frames if f.id in self.chosen] if self.made else []

    # Showing
    def enter(self, path):
        self.path = tuple(path)
        self.archive.blockSignals(True)
        self.archive.setCurrentIndex(max(0, self.archive.findData(self.path[0] if self.path else '')))
        self.archive.blockSignals(False)
        self.render()

    def render(self):
        while self.legend.count():
            widget = self.legend.takeAt(0).widget()
            widget.setParent(None)
            widget.deleteLater()
        if not self.made:
            self.crumbs.setText('Чета архивите…')
            self._selection()
            return
        frames, mode = self.scoped(), self.colours.currentData()
        rows, key_of = bands(mode, self.made.frames)
        colours = {key: colour for key, colour, _ in rows}
        self.colour = lambda f: colours[key_of(f)]
        sums = {}
        for f in frames:
            sums.setdefault(key_of(f), []).append(f)
        tip = 'Сравнено с обичайния FWHM (медианата) за същия телескоп, обект и филтър' if mode == 'quality' else 'Избира ги в картата'
        for key, colour, name in rows:
            if key not in sums:
                continue
            group = sums[key]
            line = Line(name, f'{len(group)} · {gib(sum(f.size for f in group))}', colour, True, tip)
            line.clicked.connect(lambda ids=[f.id for f in group]: self.choose(ids))
            self.legend.addWidget(line)
        groups = {}
        for f in self.made.frames:
            groups.setdefault((f.archive, f.object, f.night), []).append(f)
        extra = [(None, name, size) for name, size in self.made.program]
        extra += [((archive,), 'Други файлове', size) for archive, (_, size) in self.made.others.items() if size]
        self.map.show_frames(groups, self.path, extra, self.colour, self.chosen)
        parts = [html.escape(tr(t)) for t in ['Всичко'] + [self.name_of(self.path[:i + 1]) for i in range(len(self.path))]]
        self.crumbs.setText('  ›  '.join(f'<b>{t}</b>' if i == len(parts) - 1 else f'<a style="color:#7fb2e5;text-decoration:none" href="{i}">{t}</a>'
                                         for i, t in enumerate(parts)))
        self.disk.setText('   '.join((f'{name[:2]} ' if len(self.made.disks) > 1 else '') + f'Свободни {gib(free)} от {gib(total)}' for name, free, total in self.made.disks))
        made = self.made
        excluded = [f for f in made.frames if f.decision == 'excluded']
        size = lambda ids: sum(self.ids[i].size for i in ids)  # noqa: E731
        for key, count, text in (('excluded', len(excluded), f'{len(excluded)} · {gib(sum(f.size for f in excluded))}'),
                                 ('updates', len(made.updates), gib(sum(p.stat().st_size for p in made.updates if p.exists()))),
                                 ('reports', len(made.analyses), gib(sum(a['size'] for a in made.analyses if a.get('ident')))),
                                 ('copies', len(made.copies), f'{len(made.copies)} · {gib(size(made.copies))}'),
                                 ('trash', made.trash[0], f'{made.trash[0]} · {gib(made.trash[1])}')):
            self.free[key].value.setText(text if count else '0')
            self.free[key].set_can(bool(count))
        self._selection()

    def choose(self, ids):
        self.chosen = set(ids)
        if self.chosen and not any(f.id in self.chosen for f in self.scoped()):
            self.enter(())
            return
        self.map.recolour(self.colour, self.chosen)
        self._selection()

    def _picked(self, ids, more):
        if more:  # Ctrl: adds, or takes away when all of them are chosen already
            ids = self.chosen - set(ids) if ids and set(ids) <= self.chosen else self.chosen | set(ids)
        self.choose(ids)

    def _selection(self):
        frames = [self.ids[i] for i in self.picked()]
        self.info.setText(f'{len(frames)} · {gib(sum(f.size for f in frames))}' if frames else 'Избери от картата или от списъка горе.')
        packable = set()
        if frames:
            packable = {f.id for f in self.usage.compressible(self.made)} & self.chosen
        for b in (self.b_open, self.b_show, self.b_trash):
            b.setEnabled(bool(frames))
        self.b_blink.setEnabled(sum(f.kind == 'frame' for f in frames) > 1)
        self.b_pack.setEnabled(bool(packable))
        alone = frames[0] if len(frames) == 1 else None
        self.b_link.setVisible(bool(alone and alone.kind != 'frame' and alone.id not in self.made.made_from))
        self._links(frames)

    # Links
    def _node(self, ident):
        f = self.ids[ident]
        parts = self.made.made_from.get(ident, ())
        what = 'Стак' if f.kind == 'stack' else 'Снимка'
        seconds = sum(self.ids[i].exposure or 0 for i in parts)
        line = ' · '.join(t for t in (what, f.object, hours(seconds) if seconds else '') if t)
        return ident, f.name, line, '#f0b35a' if f.kind == 'stack' else '#c77dff', ('file', ident)

    def _links(self, frames):
        if not self.made:
            return self.links.show_links([], [])
        if not frames:
            return self.links.show_links([], [], 'Избери кадри, за да видиш в кои стакове и анализи са влезли, или стак, за да видиш от какво е направен.')
        chosen, made = {f.id for f in frames}, self.made
        def next_of(ids):
            count = {}
            for i in ids:
                for user in made.used_in.get(i, ()):
                    count[user] = count.get(user, 0) + 1
            return sorted(count, key=lambda u: -count[u])
        alone = frames[0] if len(frames) == 1 else None
        columns, joints = [], []
        if alone and alone.id in made.made_from:  # a stack: what it was made of comes first
            parts = made.made_from[alone.id]
            stacks = [i for i in parts if i in made.made_from or self.ids[i].kind != 'frame'][:3]
            singles = [i for i in parts if self.ids[i].kind == 'frame']
            column = [self._node(i) for i in stacks]
            if singles:
                column.append(('parts', f'{len(singles)} кадъра', self._about([self.ids[i] for i in singles]), '#5fd39a', ('ids', singles)))
            columns.append(column)
            joints += [(key, alone.id) for key, *_ in column]
            columns.append([self._node(alone.id)])
            start = [alone.id]
        else:
            title = frames[0].name if alone else f"{len(frames)} {'кадъра' if all(f.kind == 'frame' for f in frames) else 'файла'}"
            columns.append([('chosen', title, self._about(frames), '#5fd39a', None)])
            start = ['chosen']
        users = next_of(chosen)
        analyses = [a for a in made.analyses if a['ids'] & chosen]
        column = [self._node(i) for i in users[:3 if len(analyses) else 4]]
        for n, a in enumerate(analyses[:max(1, 3 - len(column))]):
            column.append((f'analysis{n}', a['name'], f"Анализ · {len(a['ids'])} кадъра", '#5aa9ff', ('analysis', a)))
        more = len(users) + len(analyses) - len(column)
        if more > 0:
            column.append(('more', f'и още {more}', '', NONE, None))
        joints += [(s, key) for s in start for key, *_ in column]
        if column:
            columns.append(column)
            shown = [key for key, *_ in column if key in self.ids]
            last = [i for i in next_of(shown) if i not in shown][:3]
            if last:
                columns.append([self._node(i) for i in last])
                joints += [(a, b) for b in last for a in shown if b in made.used_in.get(a, ())]
        if len(columns) == 1:
            single = alone and alone.kind != 'frame'
            return self.links.show_links([], [], 'Не се знае от кои кадри е този файл. С бутона „Свържи с кадрите…“ вляво можеш да го посочиш.' if single
                                         else 'Още не са влезли в стак или анализ, за който програмата знае.')
        self.links.show_links(columns, joints)

    @staticmethod
    def _about(frames):
        objects, nights = sorted({f.object for f in frames if f.object}), sorted({f.night for f in frames if f.night})
        return ' · '.join(t for t in (objects[0] if len(objects) == 1 else f'{len(objects)} обекта' if objects else '',
                                      nights[0] if len(nights) == 1 else f'{len(nights)} нощи' if nights else '') if t)

    def _open_link(self, data):
        kind, value = data
        if kind == 'file':
            self.choose([value])
        elif kind == 'ids':
            self.choose(value)
        elif value.get('path'):
            self.host.open_analysis(value['path'])
        else:
            self.host.open_tool('Качество на кадрите')
            tool = self.host.tools.get('Качество на кадрите')
            if tool:
                tool._load(value['ident'])

    def link(self):
        stack = self.ids[self.picked()[0]]
        dialog = LinkDialog(self, stack, [f for f in self.made.frames if f.kind == 'frame'])
        if dialog.exec() and dialog.ids():
            ids = dialog.ids()
            try:
                before = self.app.catalog.link_sources(stack.id, ids)
            except (OSError, ValueError) as error:
                self.warn(str(error))
            else:
                self.host.archive.record(f'връзка на „{stack.name}“', lambda: self.app.catalog.link_sources(stack.id, before),
                                         lambda: self.app.catalog.link_sources(stack.id, ids))
        dialog.deleteLater()

    # Actions
    def _menu(self, point):
        menu = QMenu(self)
        for b in (self.b_open, self.b_show, self.b_blink, self.b_pack, self.b_trash) + ((self.b_link,) if not self.b_link.isHidden() else ()):
            menu.addAction(b.text(), b.click).setEnabled(b.isEnabled())
        menu.exec(point)

    def show_in_archive(self):
        f = self.ids[self.picked()[0]]
        self.host.side.show_tab('archive')
        self.host.archive.go(f.archive, f.relative.rpartition('/')[0])

    def blink(self):
        self.host.open_tool('Бърз преглед')
        tool = self.host.tools.get('Бърз преглед')
        if tool:
            tool.load(self.picked())

    def pack(self):
        frames = {f.id: f for f in self.usage.compressible(self.made)}
        ids = [i for i in self.picked() if i in frames]
        size = sum(frames[i].size for i in ids)
        less = self.usage.estimate([frames[i] for i in ids]) if all(self.usage._kind(frames[i]) in self.usage.ratios for i in ids) else None
        text = (f'Да се компресират ли {len(ids)} файла ({gib(size)})?\n\n' + (f'Ще заемат около {gib(less)} по-малко. ' if less else '')
                + 'Данните остават същите до последния пиксел и всяко копие се проверява.\n\nОригиналите отиват в кошчето: '
                'мястото се освобождава, когато го изпразниш. С Ctrl+Z се връщат.')
        if QMessageBox.question(self, 'Компресия без загуба', text) != QMessageBox.Yes:
            return
        state = {}
        def finished(_, error):
            entries = state.get('entries', [])
            if entries:
                def undo():
                    while entries:
                        self.app.catalog.restore(entries[-1])
                        entries.pop()
                def redo():
                    entries.extend(self.app.wait_task(self.app.task('archive', 'Компресиране на кадри', lambda c, p: packing.pack(self.app.catalog, ids, c, p), 'important'))['entries'])
                self.host.archive.record(f'компресия: {len(entries)}', undo, redo)
            problems = state.get('problems', [])
            if error and not entries:
                self.warn(error)
            elif entries or problems:
                text = f"Компресирани: {len(entries)} от {len(ids)}. По-малко: {gib(state['before'] - state['after'])}, след като изпразниш кошчето."
                if error:
                    text += '\n\n' + error
                if problems:
                    text += '\n\nОстанаха както са:\n' + '\n'.join(f'{name}: {why}' for name, why in problems[:8]) + (f'\nи още {len(problems) - 8}' if len(problems) > 8 else '')
                QMessageBox.information(self, 'Компресия без загуба', text)
        self.work('Компресиране на кадри', lambda cancel, progress: packing.pack(self.app.catalog, ids, cancel, progress, state), self._answer(finished))

    @staticmethod
    def _answer(done):
        def call(answer, error):
            try:
                done(answer, error)
            except RuntimeError as problem:
                if 'already deleted' not in str(problem):
                    raise
        return call

    def trash(self):
        ids = self.picked()
        frames = [self.ids[i] for i in ids]
        used = sum(f.stacked for f in frames)
        text = f'Да се преместят ли {len(ids)} избрани ({gib(sum(f.size for f in frames))}) в кошчето? Може да се върнат от кошчето.'
        if used:
            text += f'\n\n{used} от тях са влезли в стак: без тях той не може да се направи отново.'
        if QMessageBox.question(self, 'В кошчето', text) != QMessageBox.Yes:
            return
        made = []
        def finished(_, error):
            if made:
                self.host.archive.record(f'в кошчето: {len(made)}', *self.host.archive._trash_steps(dict(entries=made)))
            if error and len(made) < len(ids):
                self.warn(error)
        self.work('Преместване в кошчето', lambda cancel, progress: self.app.catalog.trash(ids, confirmed=True, cancel=cancel, progress=progress, result=made), self._answer(finished))

    def _program(self, name):
        action = {'Обновявания': self.clear_updates, 'Отчети': self.clear_reports, 'Кошче': self.open_trash}.get(name)
        if action:
            action()
        else:
            self.status.emit({'Каталог': 'Каталогът пази всичко, което програмата знае за файловете. Не се трие.',
                              'Копия на каталога': 'Дневните копия на каталога. Старите се сменят сами.'}.get(name, name))

    def open_trash(self):
        from Interface.trash_dialog import show_trash
        show_trash(self.host.archive)
        self.reload()

    def clear_updates(self):
        if self.app.updates.status()['phase'] in ('downloading', 'installing'):
            self.warn('Сега се обновява програмата. Опитай по-късно.')
            return
        paths = [p for p in self.made.updates if p.exists()]
        if not paths:
            return
        names = '\n'.join(f'{p.name} · {gib(p.stat().st_size)}' for p in paths)
        if QMessageBox.question(self, 'Стари обновявания', f'Тези пакети са вече изтеглени и не са нужни за работата на програмата:\n\n{names}\n\n'
                                'Да отидат ли в кошчето на Windows?') != QMessageBox.Yes:
            return
        left = [p.name for p in paths if not QFile.moveToTrash(str(p))]
        if left:
            self.warn('Не се преместиха: ' + ', '.join(left))
        self.reload()

    def clear_reports(self):
        dialog = ReportsDialog(self, [a for a in self.made.analyses if a.get('ident')])
        if dialog.exec():
            for ident in dialog.idents():
                self.app.quality.delete(ident)
            self.reload()
        dialog.deleteLater()


class LinkDialog(QDialog):
    """From which nights a stack was made: the frames of its object, night by night."""
    def __init__(self, tool, stack, frames):
        super().__init__(tool)
        self.setWindowTitle('Свържи с кадрите')
        self.resize(430, 380)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f'От кои нощи е направен „{stack.name}“?'))
        same = [f for f in frames if f.object == stack.object and (not stack.telescope or f.telescope == stack.telescope)]
        self.list, self.groups = QListWidget(), {}
        for f in same:
            self.groups.setdefault((f.night, f.filter, f.exposure), []).append(f)
        for key, group in sorted(self.groups.items(), key=lambda g: tuple(str(k) for k in g[0])):
            good = [f for f in group if f.decision != 'excluded']
            text = ' · '.join(t for t in (key[0] or 'Без дата', key[1], f'{key[2]:g} s' if key[2] else '', f'{len(good)} кадъра') if t)
            item = QListWidgetItem(text + (f' (без {len(group) - len(good)} отхвърлени)' if len(good) < len(group) else ''))
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if key[0] and key[0] == stack.night and (not stack.filter or key[1] == stack.filter) else Qt.Unchecked)
            item.setData(Qt.UserRole, [f.id for f in good])
            self.list.addItem(item)
        lay.addWidget(self.list, 1)
        try:
            count = tool.app.catalog.record(stack.id)['meta'].get('frames')
        except Exception:
            count = None
        self.count, self.total = count, muted('', True)
        lay.addWidget(self.total)
        buttons = bulgarian(QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.ok = buttons.button(QDialogButtonBox.Ok)
        lay.addWidget(buttons)
        self.list.itemChanged.connect(lambda _: self._sum())
        self._sum()

    def ids(self):
        items = [self.list.item(i) for i in range(self.list.count())]
        return [ident for item in items if item.checkState() == Qt.Checked for ident in item.data(Qt.UserRole)]

    def _sum(self):
        n = len(self.ids())
        text = f'Избрани: {n} кадъра.' if self.list.count() else 'В архива няма кадри на този обект от същия телескоп.'
        if self.count and self.list.count():
            text += f' В самия файл пише, че е от {self.count}.'
        self.total.setText(text)
        self.ok.setEnabled(bool(n))


class ReportsDialog(QDialog):
    def __init__(self, tool, analyses):
        super().__init__(tool)
        self.setWindowTitle('Отчети от анализи')
        self.resize(460, 340)
        lay = QVBoxLayout(self)
        note = QLabel('Отбележи анализите, които не са ти нужни. Изтриват се веднага и не се връщат; измерванията на кадрите остават, '
                      'така че нов анализ на същите кадри става бързо.')
        note.setWordWrap(True)
        lay.addWidget(note)
        self.list = QListWidget()
        for a in analyses:
            day = dt.datetime.fromtimestamp(a['created']).strftime('%d.%m.%Y')
            item = QListWidgetItem(f"{a['name']} · {len(a['ids'])} кадъра · {day} · {gib(a['size'])}")
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Unchecked)
            item.setData(Qt.UserRole, a['ident'])
            self.list.addItem(item)
        lay.addWidget(self.list, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.remove = buttons.addButton('Изтрий избраните', QDialogButtonBox.AcceptRole)
        bulgarian(buttons)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self.list.itemChanged.connect(lambda _: self.remove.setEnabled(bool(self.idents())))
        self.remove.setEnabled(False)

    def idents(self):
        items = [self.list.item(i) for i in range(self.list.count())]
        return [item.data(Qt.UserRole) for item in items if item.checkState() == Qt.Checked]
