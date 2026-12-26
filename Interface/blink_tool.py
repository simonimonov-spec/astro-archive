"""The tool „Бърз преглед“: the frames of a night one after another, like a film, to choose by eye (as the
Blink of PixInsight). Left the whole frame, right its middle at 1:1; the stars stay in place, taken from
the saved measurements, and all frames are shown with the same stretch, so a cloud is seen as a cloud.

Frames are read ahead in two threads and only their screen pictures are kept, up to MEMORY.
"""
from __future__ import annotations
import collections, json, math, threading
import numpy as np
from PySide6.QtCore import QObject, QPointF, QRectF, QRunnable, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QTransform
from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel, QWidget
from Backend.Archive.usage import measures
from Backend.Fits.images import pixels
from Backend.Imaging.display import reduced, stretch
from Interface.quality_tool import number, small
from Interface.side_tool import Line, SideTool, muted
from Interface.worker import background

EDGE = 1200            # pixels of the longer side of the whole frame
CLOSE = 900            # file pixels of the middle that are kept
MEMORY = 480 * 2 ** 20  # bytes of pictures kept
AHEAD, THREADS = 10, 2
COLOURS = {'approved': '#5fd39a', 'excluded': '#ef6262', 'review': '#f0b35a', None: '#5d6b7a'}
ORDERS = [('observed', 'По време'), ('fwhm', 'По FWHM'), ('name', 'По име')]
SHOWN = [('all', 'Всички'), ('open', 'Без оценка'), ('kept', 'Без отхвърлените'), ('excluded', 'Отхвърлени')]
KEYS = {0x41: 'approved', 0x58: 'excluded'}  # the A and X keys, whatever the keyboard writes with them


class Picture:
    """What is kept of a frame: two screen pictures and where they lie in the file."""
    __slots__ = 'whole', 'close', 'corner', 'size', 'step', 'levels', 'problem'

    def __init__(self, problem=''):
        self.whole = self.close = self.levels = None
        self.corner, self.size, self.step, self.problem = (0, 0), (1, 1), 1, problem

    def bytes(self):
        return sum(i.sizeInBytes() for i in (self.whole, self.close) if i is not None) + 1000


def read(path, levels, centre=None):
    """A Picture of the file. ``levels``: the stretch of another frame, or None for its own.
    ``centre`` (x, y): the file pixel for the middle of the close picture."""
    from Interface.image_window import to_qimage
    made = Picture()
    data, header, _ = pixels(path)
    height, width = data.shape[:2]
    made.size, made.step = (width, height), max(1, math.ceil(max(height, width) / EDGE))
    whole = reduced(data, header, made.step)
    picture, own = stretch(whole, dict(fixed=levels) if levels else {})
    made.whole, made.levels = to_qimage(picture), levels or own
    x, y = centre or (width / 2, height / 2)
    side = min(CLOSE, width, height)
    # From an even row and column, so the colours of the Bayer pattern stay where the header says.
    left = int(min(max(0, x - side / 2), width - side)) // 2 * 2
    top = int(min(max(0, y - side / 2), height - side)) // 2 * 2
    part = np.ascontiguousarray(data[top:top + side, left:left + side])
    if str(header.get('ROWORDER', '')).upper() == 'BOTTOM-UP' and (height - part.shape[0]) % 2:
        part = part[:-1]  # the pattern is counted from the last row then
    made.close, made.corner = to_qimage(stretch(reduced(part, header, 1), dict(fixed=made.levels))[0]), (left, top)
    return made


class _Answer(QObject):
    ready = Signal(int, str, object)


class _Read(QRunnable):
    def __init__(self, tool, turn, ident):
        super().__init__()
        self.turn, self.ident, self.answer = turn, ident, tool.answer
        self.plan, self.app = tool.plan, tool.app

    def run(self):
        try:
            made = self.plan.picture(self.app, self.ident)
        except Exception as error:  # shown on the frame's place
            made = Picture(str(error))
        try:
            self.answer.ready.emit(self.turn, self.ident, made)
        except RuntimeError:  # the tool was closed
            pass


class Plan:
    """What the reading threads need: for each group of like frames one reference, its stretch and its stars."""
    def __init__(self, store, rows, same, align):
        self.store, self.rows, self.same, self.align = store, rows, same, align
        self.guard, self.levels, self.matrices = threading.Lock(), {}, {}
        self.reference = {}
        for r in rows.values():
            best = self.reference.get(r['group'])
            if best is None or (r['stars'] or 0) > (rows[best]['stars'] or 0):
                self.reference[r['group']] = r['id']
        self.stars = {}

    def _stars(self, ident):
        with self.store.db() as db:
            found = db.execute('SELECT result FROM measurements WHERE file=? ORDER BY rowid DESC LIMIT 1', (ident,)).fetchone()
        return json.loads(found[0]) if found else None

    def matrix(self, ident):
        """The way from this frame's pixels to those of its reference; None when the stars do not say."""
        from Backend.Analysis.alignment import register
        if ident in self.matrices:
            return self.matrices[ident]
        reference = self.reference[self.rows[ident]['group']]
        with self.guard:
            if reference not in self.stars:
                self.stars[reference] = self._stars(reference)
        if ident == reference:
            found = np.eye(3)
        else:
            own, other = self._stars(ident), self.stars[reference]
            answer = register(own, other) if own and other and own.get('starList') and other.get('starList') else None
            found = answer[0] if answer else None
        self.matrices[ident] = found
        return found

    def picture(self, app, ident):
        group = self.rows[ident]['group']
        levels = None
        if self.same:
            with self.guard:  # the first thread makes the stretch, the other waits for it
                if group not in self.levels:
                    self.levels[group] = self._levels(app, group, ident)
                levels = self.levels[group]
        centre, path = None, app.catalog.path(ident)
        if self.align:
            matrix = self.matrix(ident)
            if matrix is not None and self.rows[ident]['width']:
                middle = self.rows[ident]['width'] / 2, self.rows[ident]['height'] / 2, 1
                x, y, z = np.linalg.solve(matrix, middle)
                centre = x / z, y / z
        return read(path, levels, centre)

    def _levels(self, app, group, ident):
        for source in (self.reference[group], ident):
            try:
                data, header, _ = pixels(app.catalog.path(source))
                return stretch(reduced(data, header, max(1, math.ceil(max(data.shape[:2]) / EDGE))), {})[1]
            except (OSError, ValueError):
                continue
        return None


class View(QWidget):
    """One picture. ``near``: the middle at 1:1, otherwise the whole frame."""
    def __init__(self, near=False):
        super().__init__()
        self.near, self.made, self.matrix, self.size_, self.lines, self.caption = near, None, None, (1, 1), '', ''
        self.setMinimumSize(160, 160)

    def show_picture(self, made, matrix, size, lines='', caption=''):
        """``size``: of the reference frame, in whose pixels everything is placed."""
        self.made, self.matrix, self.size_, self.lines, self.caption = made, matrix, size, lines, caption
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor('#0e0e0e'))
        made = self.made
        image = made and (made.close if self.near else made.whole)
        if image is not None:
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            width, height = self.size_
            scale = 1 / self.devicePixelRatioF() if self.near else min(self.width() / width, self.height() / height)
            place = QTransform().translate(self.width() / 2, self.height() / 2).scale(scale, scale).translate(-width / 2, -height / 2)
            if self.matrix is not None:
                m = self.matrix
                place = QTransform(m[0][0], m[1][0], m[2][0], m[0][1], m[1][1], m[2][1], m[0][2], m[1][2], m[2][2]) * place
            p.save()
            p.setTransform(place, True)
            if self.near:
                p.drawImage(QPointF(*made.corner), image)
            else:
                p.drawImage(QRectF(0, 0, image.width() * made.step, image.height() * made.step), image)
            p.restore()
        for text, bottom in ((self.lines, False), (made.problem if made and made.problem else self.caption, True)):
            if text:
                m, rows = p.fontMetrics(), text.split('\n')
                r = QRectF(8, 8, max(m.horizontalAdvance(t) for t in rows) + 16, m.height() * len(rows) + 8)
                if bottom:
                    r.moveBottom(self.height() - 8)
                p.setPen(QPen(QColor('#3a3a3a'), 1))
                p.setBrush(QColor(20, 20, 20, 200))
                p.drawRoundedRect(r, 6, 6)
                p.setPen(QColor('#e4e4e4'))
                p.drawText(r.adjusted(8, 4, -8, -4), text)


class Strip(QWidget):
    """The FWHM of every frame in the order shown; a click goes to a frame."""
    chosen = Signal(int)

    def __init__(self):
        super().__init__()
        self.rows, self.at, self.ends = [], 0, ('', '')
        self.setFixedHeight(84)
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor('#161616'))
        if not self.rows:
            return
        w, h = (self.width() - 16) / len(self.rows), self.height() - 22
        values = sorted(r['fwhm'] for r in self.rows if r['fwhm'])
        # From a little under the best to the 98th percentile: one bad frame does not press the others flat.
        low, high = (values[0] * .8, max(values[min(len(values) - 1, int(len(values) * .98))], values[0] * 1.2)) if values else (0, 1)
        for i, r in enumerate(self.rows):
            t = max(3, min(h, h * ((r['fwhm'] or 0) - low) / (high - low)))
            p.fillRect(QRectF(8 + i * w, 4 + h - t, max(w - (1 if w > 4 else 0), .8), t), QColor(COLOURS.get(r['decision'], COLOURS[None])))
        x = 8 + (self.at + .5) * w
        p.setPen(QPen(QColor('white'), 1.5))
        p.drawLine(QPointF(x, 2), QPointF(x, h + 6))
        p.setPen(QColor('#9a9a9a'))
        under = QRectF(8, h + 5, self.width() - 16, 16)
        p.drawText(under, Qt.AlignLeft, f'FWHM · {self.ends[0]}' if values else 'Няма измерен FWHM')
        p.drawText(under, Qt.AlignRight, self.ends[1])

    def _go(self, event):
        if self.rows:
            self.chosen.emit(max(0, min(len(self.rows) - 1, int((event.position().x() - 8) * len(self.rows) / max(1, self.width() - 16)))))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._go(event)

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton:
            self._go(event)


class BlinkTool(SideTool):
    NAME = 'Бърз преглед'

    def build(self):
        self.rows, self.order, self.at, self.offered = {}, [], 0, []
        self.pictures, self.kept, self.asked, self.turn = collections.OrderedDict(), 0, set(), 0
        self.answer = _Answer()
        self.answer.ready.connect(self._arrived)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(THREADS)
        self.plan = None

        lay = self.block('Кадри')
        self.about = muted('Избери кадри в архива.', True)
        lay.addWidget(self.about)
        self.b_load = small('Зареди избраните', 'Кадрите, избрани в архива')
        lay.addWidget(self.b_load)
        self.b_load.hide()
        form = QFormLayout()
        form.setSpacing(3)
        self.by, self.show_ = QComboBox(), QComboBox()
        for box, items in ((self.by, ORDERS), (self.show_, SHOWN)):
            for key, name in items:
                box.addItem(name, key)
        form.addRow('Подредба', self.by)
        form.addRow('Покажи', self.show_)
        lay.addLayout(form)

        lay = self.block('Показване')
        form = QFormLayout()
        self.speed = QComboBox()
        for n in (2, 4, 8, 12, 16):
            self.speed.addItem(f'{n} кадъра/s', n)
        self.speed.setCurrentIndex(2)
        form.addRow('Скорост', self.speed)
        lay.addLayout(form)
        self.align, self.same, self.near = QCheckBox('Подравни по звездите'), QCheckBox('Еднакво разтягане'), QCheckBox('Отблизо 1:1')
        self.align.setToolTip('Звездите стоят на място, движат се дефектите и облаците')
        self.same.setToolTip('Всички кадри с еднаква яркост и контраст: облакът и луната се виждат')
        for box in (self.align, self.same, self.near):
            box.setChecked(True)
            box.setFocusPolicy(Qt.NoFocus)
            lay.addWidget(box)
        self.b_measure = small('Измери кадрите…', 'Отваря „Качество на кадрите“ с тях')
        self.unmeasured = muted('', True)
        lay.addWidget(self.unmeasured)
        lay.addWidget(self.b_measure)

        lay = self.block('Подбор')
        self.counts = {}
        for key, name in (('approved', 'Одобрени'), ('excluded', 'Отхвърлени'), ('review', 'За преглед'), (None, 'Без оценка')):
            self.counts[key] = Line(name, '0', COLOURS[key])
            lay.addWidget(self.counts[key])

        lay = self.block('Клавиши')
        for key, what in (('Интервал', 'пусни / спри'), ('←  →', 'кадър назад / напред'), ('A', 'одобри и напред'), ('X', 'отхвърли и напред'), ('Ctrl+Z', 'върни последното')):
            lay.addWidget(Line(key, what))

        row = QHBoxLayout()
        row.setSpacing(1)
        self.whole, self.middle = View(), View(True)
        row.addWidget(self.whole, 3)
        row.addWidget(self.middle, 2)
        self.right.addLayout(row, 1)
        self.strip = Strip()
        self.right.addWidget(self.strip)
        bar = QWidget()
        row = QHBoxLayout(bar)
        row.setContentsMargins(8, 4, 8, 4)
        row.setSpacing(5)
        self.b_first, self.b_back = small('|◀', 'Първият кадър'), small('◀', 'Предишният кадър')
        self.b_play = small('▶  Пусни', 'Пусни или спри (интервал)')
        self.b_play.setObjectName('accent')
        self.b_next, self.b_last = small('▶', 'Следващият кадър'), small('▶|', 'Последният кадър')
        self.b_no, self.b_yes = small('✕ Отхвърли', 'Отхвърли и покажи следващия (X)'), small('✓ Одобри', 'Одобри и покажи следващия (A)')
        self.position, self.moment = QLabel('0 / 0'), muted()
        for w in (self.b_first, self.b_back, self.b_play, self.b_next, self.b_last, self.position, self.moment):
            row.addWidget(w)
        row.addStretch(1)
        row.addWidget(self.b_no)
        row.addWidget(self.b_yes)
        self.right.addWidget(bar)
        for b in (self.b_first, self.b_back, self.b_play, self.b_next, self.b_last, self.b_no, self.b_yes, self.b_load, self.b_measure):
            b.setFocusPolicy(Qt.NoFocus)  # the space bar plays, it does not press the last button
        self.setFocusPolicy(Qt.StrongFocus)

        self.film = QTimer(self, timeout=self._tick)
        self.speed.currentIndexChanged.connect(lambda _: self.film.setInterval(1000 // self.speed.currentData()))
        self.film.setInterval(1000 // self.speed.currentData())
        self.b_first.clicked.connect(lambda: self.go(0))
        self.b_back.clicked.connect(lambda: self.step(-1))
        self.b_play.clicked.connect(self.play)
        self.b_next.clicked.connect(lambda: self.step(1))
        self.b_last.clicked.connect(lambda: self.go(len(self.order) - 1))
        self.b_no.clicked.connect(lambda: self.decide('excluded'))
        self.b_yes.clicked.connect(lambda: self.decide('approved'))
        self.b_load.clicked.connect(lambda: self.load(self.offered))
        self.b_measure.clicked.connect(self._measure)
        self.strip.chosen.connect(self.go)
        self.by.currentIndexChanged.connect(lambda _: self._sort())
        self.show_.currentIndexChanged.connect(lambda _: self._sort())
        self.align.toggled.connect(lambda _: self._renew())
        self.same.toggled.connect(lambda _: self._renew())
        self.near.toggled.connect(self.middle.setVisible)
        self._show()

    # Which frames
    def set_files(self, ids):
        """The choice in the archive is taken by itself only by an empty tool: a click there must not
        throw away the frames that are looked through now."""
        self.offered = list(ids)
        if not self.rows and len(self.offered) > 1:
            self.load(self.offered)
            return
        self.b_load.setText(f'Зареди избраните ({len(self.offered)})')
        self.b_load.setVisible(len(self.offered) > 1 and set(self.offered) != self.rows.keys())

    def load(self, ids):
        ids = list(ids)
        self.film.stop()
        self.waiting(True)
        self.about.setText('Чета списъка с кадрите…')
        self.loading = ticket = object()
        def read_rows():
            rows, app = {}, self.app
            values = measures(app.store, ids)
            for start in range(0, len(ids), 20000):
                for r in app.catalog.query(dict(ids=ids[start:start + 20000]), slim=True):
                    meta, (fwhm, stars, sky, _) = r['meta'], values.get(r['id'], (None,) * 4)
                    size = meta.get('width') or 0, meta.get('height') or 0
                    rows[r['id']] = dict(id=r['id'], name=r['relative'].rpartition('/')[2], observed=meta.get('observed') or '', night=meta.get('night') or '',
                                         object=meta.get('object') or '', decision=r.get('decision'), fwhm=fwhm or None, stars=stars, background=sky,
                                         width=size[0], height=size[1], group=(meta.get('object'), meta.get('telescope'), meta.get('filter'), meta.get('exposure'), size))
            return rows
        def done(rows):
            if ticket is not self.loading:
                return
            self.waiting(False)
            self.rows, self.order, self.at = rows, [], 0
            objects, nights = sorted({r['object'] for r in rows.values() if r['object']}), sorted({r['night'] for r in rows.values() if r['night']})
            self.about.setText(' · '.join(t for t in (f'{len(rows)} кадъра', objects[0] if len(objects) == 1 else f'{len(objects)} обекта' if objects else '',
                                                     nights[0] if len(nights) == 1 else f'{len(nights)} нощи' if nights else '') if t) if rows else 'Избери кадри в архива.')
            self.set_files(self.offered) if rows else self.b_load.hide()
            missing = sum(not r['fwhm'] for r in rows.values())
            self.unmeasured.setText(('1 кадър не е измерен: за него' if missing == 1 else f'{missing} кадъра не са измерени: за тях') + ' няма подравняване и FWHM.')
            self.unmeasured.setVisible(bool(missing))
            self.b_measure.setVisible(bool(missing))
            self._renew()
            self._sort()
            self.setFocus()
        def failed(error):
            if ticket is self.loading:
                self.waiting(False)
                self.about.setText(error)
        def alive(answer):
            def call(value):
                try:
                    answer(value)
                except RuntimeError as error:  # the window was closed meanwhile
                    if 'already deleted' not in str(error):
                        raise
            return call
        background(read_rows, alive(done), alive(failed))

    def _measure(self):
        self.host.open_tool('Качество на кадрите')
        tool = self.host.tools.get('Качество на кадрите')
        if tool:
            tool.set_files(list(self.rows))

    def _sort(self, keep=None):
        current = keep or (self.order[self.at] if self.order else None)
        wanted, key = self.show_.currentData(), self.by.currentData()
        rows = [r for r in self.rows.values() if wanted == 'all' or wanted == 'open' and r['decision'] is None
                or wanted == 'kept' and r['decision'] != 'excluded' or wanted == 'excluded' and r['decision'] == 'excluded']
        rows.sort(key=lambda r: (r[key] is None, r[key] or 0) if key == 'fwhm' else (r[key], r['name']))
        self.order = [r['id'] for r in rows]
        self.strip.rows = rows
        ends = ('', '')
        if rows and key == 'observed':
            ends = tuple(r['observed'][:16].replace('T', ' ') for r in (rows[0], rows[-1]))
            ends = ends[0] + ' UTC', ends[1] + ' UTC'
        self.strip.ends = ends
        self.at = self.order.index(current) if current in self.order else min(self.at, max(0, len(self.order) - 1))
        self._show()

    # The pictures
    def _renew(self):
        """Everything is read again: other frames, another stretch or alignment."""
        self.turn += 1
        self.pool.clear()
        self.pictures.clear()
        self.asked, self.kept = set(), 0
        self.plan = Plan(self.app.store, self.rows, self.same.isChecked(), self.align.isChecked())
        self._show()

    def _ask(self):
        """Read the frame that is due and the next ones, those not read or asked for yet."""
        if not self.plan or not self.order:
            return
        ahead = AHEAD if self.film.isActive() else 4
        for i in range(self.at, min(len(self.order), self.at + ahead + 1)):
            ident = self.order[i]
            if ident not in self.pictures and ident not in self.asked:
                self.asked.add(ident)
                self.pool.start(_Read(self, self.turn, ident), len(self.order) - i)
        if self.at and self.order[self.at - 1] not in self.pictures and self.order[self.at - 1] not in self.asked:
            self.asked.add(self.order[self.at - 1])
            self.pool.start(_Read(self, self.turn, self.order[self.at - 1]))

    def _arrived(self, turn, ident, made):
        if turn != self.turn:
            return
        self.asked.discard(ident)
        self.pictures[ident] = made
        self.kept += made.bytes()
        near = set(self.order[max(0, self.at - 1):self.at + AHEAD + 1])
        while self.kept > MEMORY and len(self.pictures) > 1:
            old = next((i for i in self.pictures if i not in near), None)
            if old is None:
                break
            self.kept -= self.pictures.pop(old).bytes()
        if self.order and self.order[self.at] == ident:
            self._show()

    def _show(self):
        count = {}
        for r in self.rows.values():
            count[r['decision']] = count.get(r['decision'], 0) + 1
        for key, line in self.counts.items():
            line.value.setText(str(count.get(key, 0)))
        self.strip.at = self.at
        self.strip.update()
        some = bool(self.order)
        for b in (self.b_first, self.b_back, self.b_play, self.b_next, self.b_last, self.b_no, self.b_yes):
            b.setEnabled(some)
        self.b_play.setText('❚❚  Спри' if self.film.isActive() else '▶  Пусни')
        self.position.setText(f'{self.at + 1 if some else 0} / {len(self.order)}')
        if not some:
            self.film.stop()
            self.moment.setText('')
            for view in (self.whole, self.middle):
                view.show_picture(None, None, (1, 1), '', 'Няма кадри за показване.' if self.rows else '')
            return
        row = self.rows[self.order[self.at]]
        self.moment.setText(row['observed'][11:19])
        self.moment.setToolTip(row['name'])
        made = self.pictures.get(row['id'])
        if made is not None:
            self.pictures.move_to_end(row['id'])
            matrix = self.plan.matrices.get(row['id']) if self.align.isChecked() else None
            reference = self.rows[self.plan.reference[row['group']]]
            size = (reference['width'], reference['height']) if matrix is not None and reference['width'] else made.size
            words = {'approved': ' · одобрен', 'excluded': ' · отхвърлен', 'review': ' · за преглед'}.get(row['decision'], '')
            stars = '—' if row['stars'] is None else row['stars']
            lines = f"FWHM   {number(row['fwhm'])} px\nЗвезди  {stars}\nФон       {number(row['background'], 0)}" if row['fwhm'] else ''
            loose = self.align.isChecked() and matrix is None
            self.whole.show_picture(made, matrix, size, lines, 'Цял кадър' + words + (' · не е подравнен' if loose else ''))
            self.middle.show_picture(made, matrix, size, '', 'Център · 1:1')
        self._ask()

    # Moving
    def go(self, at):
        if self.order:
            self.at = max(0, min(len(self.order) - 1, at))
            self._show()

    def step(self, delta):
        self.film.stop()
        self.go(self.at + delta)

    def play(self):
        if self.film.isActive():
            self.film.stop()
        elif self.order:
            if self.at == len(self.order) - 1:
                self.at = 0
            self.film.start()
        self._show()

    def _tick(self):
        if self.at >= len(self.order) - 1:
            self.film.stop()
            self._show()
        elif self.order[self.at + 1] in self.pictures:
            self.go(self.at + 1)
        else:  # not read yet: this frame stays a moment longer, none is skipped
            self._ask()

    # Choosing
    def decide(self, decision):
        if not self.order:
            return
        ident = self.order[self.at]
        before, name = self.app.catalog.decisions([ident]).get(ident), self.rows[ident]['name']
        def apply(value):
            self.app.call('python.archive.decide', dict(ids=[ident], decision=value))
            try:
                if ident in self.rows:
                    self.rows[ident]['decision'] = value
                    self._sort(ident)  # back to the frame it is about
            except RuntimeError:  # the tool was closed; the decision is in the catalogue
                pass
        following = self.order[self.at + 1] if self.at + 1 < len(self.order) else ident
        try:
            self.app.call('python.archive.decide', dict(ids=[ident], decision=decision))
        except Exception as error:
            self.film.stop()
            self.warn(str(error))
            return
        self.rows[ident]['decision'] = decision
        self.history.record(f"{'одобрен' if decision == 'approved' else 'отхвърлен'}: {name}", lambda: apply(before), lambda: apply(decision))
        self._sort(following)

    def keyPressEvent(self, event):
        key = event.nativeVirtualKey()
        if event.modifiers() & (Qt.ControlModifier | Qt.AltModifier):
            super().keyPressEvent(event)
        elif event.key() == Qt.Key_Space:
            self.play()
        elif event.key() in (Qt.Key_Left, Qt.Key_Right):
            self.step(-1 if event.key() == Qt.Key_Left else 1)
        elif event.key() in (Qt.Key_Home, Qt.Key_End):
            self.go(0 if event.key() == Qt.Key_Home else len(self.order) - 1)
        elif key in KEYS or event.key() in (Qt.Key_A, Qt.Key_X):
            self.decide(KEYS.get(key) or ('approved' if event.key() == Qt.Key_A else 'excluded'))
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):
        self.film.stop()
        self.turn += 1
        self.pool.clear()
        self.pool.waitForDone(3000)
        super().closeEvent(event)
