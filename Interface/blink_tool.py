"""The tool „Бърз преглед“: the frames of a night one after another, like a film, to choose by eye (as the
Blink of PixInsight). Left the whole frame, right its middle at 1:1; the stars stay in place, taken from
the saved measurements, and all frames are shown with the same stretch, so a cloud is seen as a cloud.

Frames are read ahead in a few threads and only their screen pictures are kept, up to MEMORY.

Another tool can be linked („Качество на кадрите“, a plugin's table of frames): then both show the same frame.
It has: ``title``; the signals ``picked(id)``, a frame was chosen there, and ``changed()``, its rows, colours or
filter; ``frame_ids()`` → (all, shown); ``mark(id)``, the frame shown here; ``frame_bar(id)`` → (value, colour) and
``bar_word()`` for the strip; ``frame_note(id)``, what it says about the frame.
"""
from __future__ import annotations
import collections, datetime, json, math, os, threading
import numpy as np
from PySide6.QtCore import QObject, QPointF, QRectF, QRunnable, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QTransform
from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLabel, QSlider, QWidget
from Backend.Archive.usage import measures
from Backend.Fits.images import pixels
from Backend.Imaging.display import reduced, stretch
from Core.imaging_native import set_workers_here
from Interface.fields import fill
from Interface.film_buttons import RoundButton
from Interface.plugin_ui import events
from Interface.quality_tool import number
from Interface.rail import button, quiet
from Interface.side_tool import Line, SideTool, muted
from Interface.worker import background

EDGE = 1200            # most pixels of the longer side of the whole frame
CLOSE = 900            # most file pixels of the middle that are kept
MEMORY = 480 * 2 ** 20  # bytes of pictures kept
AHEAD = 10
READERS, LARGE = 4, 16_000_000  # frames read at once; half as many when they have more pixels than this
SPEEDS = (2, 4, 8, 12, 16)  # frames a second
AROUND = 10            # frames on each side of the chosen one, when only those are played
COLOURS = {'approved': '#5fd39a', 'excluded': '#ef6262', 'review': '#f0b35a', None: '#5d6b7a'}
ORDERS = [('observed', 'По време'), ('fwhm', 'По FWHM'), ('name', 'По име')]
SHOWN = [('all', 'Всички'), ('open', 'Без оценка'), ('kept', 'Без отхвърлените'), ('excluded', 'Отхвърлени')]
KEYS = {0x41: 'approved', 0x58: 'excluded'}  # the A and X keys, whatever the keyboard writes with them


def local(observed, form='%H:%M:%S'):
    """The moment of the file (UTC) as the clock of this computer shows it."""
    try:
        moment = datetime.datetime.fromisoformat(observed[:26].rstrip('Z'))
        return (moment if moment.tzinfo else moment.replace(tzinfo=datetime.timezone.utc)).astimezone().strftime(form)
    except ValueError:
        return ''


class Picture:
    """What is kept of a frame: two screen pictures and where they lie in the file."""
    __slots__ = 'whole', 'close', 'corner', 'size', 'step', 'levels', 'problem'

    def __init__(self, problem=''):
        self.whole = self.close = self.levels = None
        self.corner, self.size, self.step, self.problem = (0, 0), (1, 1), 1, problem

    def bytes(self):
        return sum(i.sizeInBytes() for i in (self.whole, self.close) if i is not None) + 1000


def read(path, levels, centre=None, room=None, near=CLOSE):
    """A Picture of the file. ``levels``: the stretch of another frame, or None for its own.
    ``centre`` (x, y): the file pixel for the middle of the close picture. ``room``: the screen pixels for the whole
    frame, ``near``: the side of the close picture (0: none); no more than what is seen is worked out, so that the
    film keeps its pace on a slow processor too."""
    from Interface.image_window import to_qimage
    made = Picture()
    data, header, _ = pixels(path)
    height, width = data.shape[:2]
    made.size, made.step = (width, height), max(1, math.ceil(max(height, width) / EDGE))
    if room:
        made.step = max(made.step, int(max(width / room[0], height / room[1])))
    whole = reduced(data, header, made.step)
    picture, own = stretch(whole, dict(fixed=levels) if levels else {})
    made.whole, made.levels = to_qimage(picture), levels or own
    if not near:
        return made
    x, y = centre or (width / 2, height / 2)
    side = min(near, width, height)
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
        self.share = max(2, (os.cpu_count() or 1) // (2 * tool.pool.maxThreadCount()))

    def run(self):
        set_workers_here(self.share)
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
    def __init__(self, store, rows, same, align, room, near):
        self.store, self.rows, self.same, self.align, self.room, self.near = store, rows, same, align, room, near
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
        return read(path, levels, centre, self.room, self.near)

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
    resized = Signal()

    def __init__(self, near=False):
        super().__init__()
        self.near, self.made, self.matrix, self.size_, self.lines, self.caption = near, None, None, (1, 1), '', ''
        self.setMinimumSize(160, 160)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resized.emit()

    def pixels(self):
        """Its size in pixels of the screen."""
        ratio = self.devicePixelRatioF()
        return max(1, round(self.width() * ratio)), max(1, round(self.height() * ratio))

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
                p.drawText(r.adjusted(8, 4, -8, -4), Qt.AlignLeft | Qt.AlignTop, text)  # without flags Qt wraps the words


class Strip(QWidget):
    """One value of every frame in the order shown (the FWHM, or what the linked tool shows); a click goes to a frame."""
    chosen = Signal(int)

    def __init__(self):
        super().__init__()
        self.bars, self.at, self.ends, self.word, self.part = [], 0, ('', ''), 'FWHM', None  # bars: (value, colour, excluded)
        self.setFixedHeight(84)
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor('#161616'))
        if not self.bars:
            return
        w, h = (self.width() - 16) / len(self.bars), self.height() - 22
        values = sorted(v for v, _, _ in self.bars if v is not None)
        # From a little under the least to the 98th percentile: one bad frame does not press the others flat.
        low, high = (values[0], values[min(len(values) - 1, int(len(values) * .98))]) if values else (0, 1)
        room = max(high - low, abs(low) * .2, 1e-9)
        low, high = (low * .8 if low > 0 else low - room * .1), low + room
        if self.part:  # only these are played
            p.fillRect(QRectF(8 + self.part[0] * w, 0, (self.part[1] - self.part[0] + 1) * w, h + 5), QColor(53, 132, 228, 60))
        for i, (value, colour, out) in enumerate(self.bars):
            t = 3 if value is None else max(3, min(h, h * (value - low) / (high - low)))
            colour = QColor(colour)
            colour.setAlpha(90 if out else 255)
            p.fillRect(QRectF(8 + i * w, 4 + h - t, max(w - (1 if w > 4 else 0), .8), t), colour)
        x = 8 + (self.at + .5) * w
        p.setPen(QPen(QColor('white'), 1.5))
        p.drawLine(QPointF(x, 2), QPointF(x, h + 6))
        p.setPen(QColor('#9a9a9a'))
        under = QRectF(8, h + 5, self.width() - 16, 16)
        p.drawText(under, Qt.AlignLeft, f'{self.word} · {self.ends[0]}' if values else 'Няма измерен FWHM')
        p.drawText(under, Qt.AlignRight, self.ends[1])

    def _go(self, event):
        if self.bars:
            self.chosen.emit(max(0, min(len(self.bars) - 1, int((event.position().x() - 8) * len(self.bars) / max(1, self.width() - 16)))))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._go(event)

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton:
            self._go(event)


class BlinkTool(SideTool):
    NAME, NAMES = 'Бърз преглед', 74

    def __init__(self, app, history):
        super().__init__(app, history)
        for box in (self.by, self.show_):  # the space bar plays, it does not open the list that was used last
            box.setFocusPolicy(Qt.NoFocus)
        events(app).decided.connect(self._decided)

    def build(self):
        self.rows, self.order, self.at, self.offered = {}, [], 0, []
        self.source, self.told, self.only, self.wanted, self.loading = None, None, None, None, None  # the linked tool
        self.centre = None  # the frame that was chosen last: the film goes around it
        self.pictures, self.kept, self.asked, self.turn, self.late = collections.OrderedDict(), 0, set(), 0, False
        self.answer = _Answer()
        self.answer.ready.connect(self._arrived)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(READERS)
        self.plan = None

        self.about, self.by, self.show_ = QLabel('Избери кадри в архива.'), QComboBox(), QComboBox()
        fill(self.by, ORDERS)
        fill(self.show_, SHOWN)
        self.left.section('Кадри').note(self.about).pick('Подредба', self.by).pick('Покажи', self.show_)
        self.align, self.same, self.near = QCheckBox('Подравни по звездите'), QCheckBox('Еднакво разтягане'), QCheckBox('Отблизо 1:1')
        self.align.setToolTip('Звездите стоят на място, движат се дефектите и облаците')
        self.same.setToolTip('Всички кадри с еднаква яркост и контраст: облакът и луната се виждат')
        self.unmeasured = QLabel()
        self.b_measure = button(quiet, 'measure', 'Измери кадрите…', 'Отваря „Качество на кадрите“ с тях', self._measure)
        picture = self.left.section('Картина')
        for box in (self.align, self.same, self.near):
            box.setChecked(True)
            box.setFocusPolicy(Qt.NoFocus)
            picture.tick(box)
        picture.note(self.unmeasured).put(self.b_measure)
        self.counts, choice = {}, self.left.section('Подбор')
        for key, name in (('approved', 'Одобрени'), ('excluded', 'Отхвърлени'), ('review', 'За преглед'), (None, 'Без оценка')):
            self.counts[key] = Line(name, '0', COLOURS[key])
            choice.put(self.counts[key])
        keys = self.left.section('Клавиши', lambda: 'A · X · интервал')
        for key, what in (('Интервал', 'пусни / спри'), ('←  →', 'кадър назад / напред'), ('Home  End', 'първият / последният'), ('A', 'одобри и напред'), ('X', 'отхвърли и напред'), ('Ctrl+Z', 'върни последното')):
            keys.put(Line(key, what))

        row = QHBoxLayout()
        row.setSpacing(1)
        self.whole, self.middle = View(), View(True)
        row.addWidget(self.whole, 3)
        row.addWidget(self.middle, 2)
        self.right.addLayout(row, 1)
        self.strip = Strip()
        self.right.addWidget(self.strip)
        self._bar()

        # The top row: what is linked, the archive's choice when it is another one, and the column at the left.
        top = self.header.layout()
        self.linked = muted()
        self.b_load = button(quiet, 'bring', 'Зареди избраните', 'Кадрите, избрани в архива', height=24)
        self.b_column = RoundButton('column', 'Покажи или скрий колоната: подредба, подравняване, подбор', 24, checkable=True)
        for place, w in enumerate((self.linked, self.b_load, self.b_column), 2):
            top.insertWidget(place, w)
            w.setCursor(Qt.ArrowCursor)
        self.linked.hide()
        self.b_load.hide()
        self.b_column.setChecked(True)
        self.b_column.toggled.connect(self._column)
        for b in (self.b_load, self.b_measure):
            b.setFocusPolicy(Qt.NoFocus)  # the space bar plays, it does not press the last button
        self.setFocusPolicy(Qt.StrongFocus)

        self.film = QTimer(self, timeout=self._tick)
        self.film.setTimerType(Qt.PreciseTimer)
        self.speed.valueChanged.connect(self._speed)
        self._speed()
        self.b_first.clicked.connect(lambda: self.go(0))
        self.b_back.clicked.connect(lambda: self.step(-1))
        self.b_play.clicked.connect(self.play)
        self.b_next.clicked.connect(lambda: self.step(1))
        self.b_last.clicked.connect(lambda: self.go(len(self.order) - 1))
        self.b_loop.toggled.connect(lambda _: self._ask())
        self.b_around.toggled.connect(self._around)
        self.b_no.clicked.connect(lambda: self.decide('excluded'))
        self.b_yes.clicked.connect(lambda: self.decide('approved'))
        self.b_load.clicked.connect(lambda: (self.unlink(), self.load(self.offered)))
        self.strip.chosen.connect(self.go)
        self.by.currentIndexChanged.connect(lambda _: self._sort())
        self.show_.currentIndexChanged.connect(lambda _: self._sort())
        self.align.toggled.connect(lambda _: self._renew())
        self.same.toggled.connect(lambda _: self._renew())
        self.near.toggled.connect(self.middle.setVisible)
        self.larger = QTimer(self, singleShot=True, interval=400, timeout=self._larger)
        for view in (self.whole, self.middle):
            view.resized.connect(self.larger.start)
        self.near.toggled.connect(self.larger.start)
        self._show()

    def _bar(self):
        """The row under the pictures: where it is, the film, the choice."""
        bar = QWidget()
        bar.setObjectName('filmbar')
        bar.setAttribute(Qt.WA_StyledBackground)
        bar.setStyleSheet('QWidget#filmbar{background:#242424;border-top:1px solid #333}QLabel#place{font-size:11pt;font-weight:600}'
                          'QSlider::groove:horizontal{height:3px;background:#444;border-radius:1px}QSlider::sub-page:horizontal{background:#3584e4;border-radius:1px}'
                          'QSlider::handle:horizontal{width:12px;height:12px;margin:-5px 0;border-radius:6px;background:#e4e4e4}')
        row = QHBoxLayout(bar)
        row.setContentsMargins(12, 6, 12, 6)
        row.setSpacing(4)
        self.position, self.moment = QLabel('0'), muted()
        self.position.setObjectName('place')
        self.b_first, self.b_back = RoundButton('first', 'Първият кадър (Home)'), RoundButton('back', 'Предишният кадър (←)')
        self.b_play = RoundButton('play', 'Пусни или спри (интервал)', 42, fill='play')
        self.b_next, self.b_last = RoundButton('next', 'Следващият кадър (→)'), RoundButton('last', 'Последният кадър (End)')
        self.b_loop = RoundButton('loop', 'Повтаряй отначало', checkable=True)
        self.b_loop.setChecked(True)
        self.b_around = RoundButton('around', f'Само около избрания кадър: по {AROUND} от двете му страни', checkable=True)
        self.speed, self.speed_word = QSlider(Qt.Horizontal), muted()
        self.speed.setRange(0, len(SPEEDS) - 1)
        self.speed.setValue(2)
        self.speed.setPageStep(1)
        self.speed.setMinimumWidth(28)  # it gives way first in a small window
        self.speed.setMaximumWidth(76)
        self.speed.setFocusPolicy(Qt.NoFocus)
        self.speed.setToolTip('Кадри в секунда')
        self.speed_word.setFixedWidth(self.speed_word.fontMetrics().horizontalAdvance('16/s') + 4)
        self.b_no, self.b_yes = RoundButton('no', 'Отхвърли и покажи следващия (X)', 36, fill='no'), RoundButton('yes', 'Одобри и покажи следващия (A)', 36, fill='yes')
        row.addWidget(self.position)
        row.addWidget(self.moment)
        row.addStretch(1)
        for w in (self.b_first, self.b_back, 4, self.b_play, 4, self.b_next, self.b_last, 10, self.b_loop, self.b_around, 8, self.speed, self.speed_word):
            row.addSpacing(w) if isinstance(w, int) else row.addWidget(w)
        row.addStretch(1)
        row.addWidget(self.b_no)
        row.addSpacing(4)
        row.addWidget(self.b_yes)
        self.right.addWidget(bar)

    def _speed(self, *_):
        self.film.setInterval(1000 // SPEEDS[self.speed.value()])
        self.speed_word.setText(f'{SPEEDS[self.speed.value()]}/s')

    def _column(self, on):
        self.column.setVisible(on)

    # The linked tool
    def link(self, source):
        """The same frames as ``source`` from now on, at the one chosen there; a frame chosen in one is shown in the other."""
        if source is not self.source:
            self.unlink()
            self.source = source
            source.picked.connect(self.follow)
            source.changed.connect(self._source_changed)
            source.destroyed.connect(self._source_gone)
            self.b_column.setChecked(False)
        self.told = None
        self._source_changed(source.current_frame())
        self.setFocus()

    def unlink(self):
        source, self.source, self.only, self.told = self.source, None, None, None
        if source is None:
            return
        try:
            source.picked.disconnect(self.follow)
            source.changed.disconnect(self._source_changed)
            source.destroyed.disconnect(self._source_gone)
            source.mark(None)
        except RuntimeError:  # that tool was closed
            pass
        self.linked.hide()
        self.b_column.setChecked(True)

    def _source_gone(self, *_):
        try:
            self.source, self.only = None, None
            self.linked.hide()
            self.b_column.setChecked(True)
            self._sort()
        except RuntimeError:  # both are closed with the program
            pass

    def _source_changed(self, current=None):
        """Other rows, colours or a filter in the linked tool."""
        every, shown = self.source.frame_ids()
        if not every:
            return
        self.only = set(shown) if len(shown) < len(every) else None
        self.linked.setText(f'свързан с „{self.source.title}“ · {len(shown)} кадъра')
        self.linked.show()
        if self.loading is not None:
            self.wanted = current or self.wanted
        elif self.rows.keys() != set(every):
            self.load(every, current)
        else:
            self._sort(current)

    def follow(self, ident):
        """A frame was chosen in the linked tool: it is shown here."""
        if self.loading is not None:
            self.wanted = ident
            return
        if ident not in self.rows:
            return
        if ident not in self.order:
            self.show_.blockSignals(True)
            self.show_.setCurrentIndex(0)
            self.show_.blockSignals(False)
            self._sort(ident)
        if ident in self.order:
            self.told = ident  # that tool knows
            self.film.stop()
            self.go(self.order.index(ident))

    # Which frames
    def set_files(self, ids):
        """The choice in the archive is taken by itself only by an empty tool: a click there must not
        throw away the frames that are looked through now."""
        self.offered = list(ids)
        if not self.rows and self.offered and self.source is None:
            self.load(self.offered)
            return
        self.b_load.setText(f'Зареди избраните ({len(self.offered)})')
        self.b_load.setVisible(bool(self.offered) and not set(self.offered) <= self.rows.keys() or len(self.offered) > 1 and set(self.offered) != self.rows.keys())

    def _night(self, ident):
        """One frame says which night to look through: all that lie beside it in its folder."""
        row = self.app.catalog.record(ident)
        folder = row['relative'].rpartition('/')[0]
        beside = self.app.catalog.query(dict(archive=row['archive'], relative=folder, kind=row['meta'].get('kind')), slim=True)
        return [r['id'] for r in beside if r['relative'].rpartition('/')[0] == folder] or [ident]

    def load(self, ids, current=None):
        ids = list(ids)
        self.wanted = current or (ids[0] if len(ids) == 1 else None)
        self.film.stop()
        self.waiting(True)
        self.about.setText('Чета списъка с кадрите…')
        self.loading = ticket = object()
        def read_rows():
            rows, app = {}, self.app
            if len(ids) == 1 and self.source is None:
                ids[:] = self._night(ids[0])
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
            self.rows, self.order, self.at, self.centre, self.loading = rows, [], 0, None, None
            self.pool.setMaxThreadCount(READERS if max((r['width'] * r['height'] for r in rows.values()), default=0) <= LARGE else READERS // 2)
            objects, nights = sorted({r['object'] for r in rows.values() if r['object']}), sorted({r['night'] for r in rows.values() if r['night']})
            self.about.setText(' · '.join(t for t in (f'{len(rows)} кадъра', objects[0] if len(objects) == 1 else f'{len(objects)} обекта' if objects else '',
                                                     nights[0] if len(nights) == 1 else f'{len(nights)} нощи' if nights else '') if t) if rows else 'Избери кадри в архива.')
            self.set_files(self.offered) if rows else self.b_load.hide()
            missing = sum(not r['fwhm'] for r in rows.values())
            self.unmeasured.setText(('1 кадър не е измерен: за него' if missing == 1 else f'{missing} кадъра не са измерени: за тях') + ' няма подравняване и FWHM.')
            self.unmeasured.setVisible(bool(missing))
            self.b_measure.setVisible(bool(missing))
            self._renew()
            self._sort(self.wanted)
            self.setFocus()
        def failed(error):
            if ticket is self.loading:
                self.loading = None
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
        rows = [r for r in self.rows.values() if self.only is None or r['id'] in self.only]
        rows = [r for r in rows if wanted == 'all' or wanted == 'open' and r['decision'] is None
                or wanted == 'kept' and r['decision'] != 'excluded' or wanted == 'excluded' and r['decision'] == 'excluded']
        if self.source is not None and key == 'observed':  # as they stand there: a frame has the same number in both
            place = {ident: i for i, ident in enumerate(self.source.frame_ids()[0])}
            rows.sort(key=lambda r: place.get(r['id'], len(place)))
        else:
            rows.sort(key=lambda r: (r[key] is None, r[key] or 0) if key == 'fwhm' else (r[key], r['name']))
        self.order = [r['id'] for r in rows]
        if self.source is not None:
            self.strip.word = self.source.bar_word()
            self.strip.bars = [(*self.source.frame_bar(r['id']), r['decision'] == 'excluded') for r in rows]
        else:
            self.strip.word = 'FWHM'
            self.strip.bars = [(r['fwhm'], COLOURS.get(r['decision'], COLOURS[None]), False) for r in rows]
        self.strip.ends = tuple(local(r['observed'], '%Y-%m-%d %H:%M') for r in (rows[0], rows[-1])) if rows and key == 'observed' else ('', '')
        self.at = self.order.index(current) if current in self.order else min(self.at, max(0, len(self.order) - 1))
        if self.centre not in self.order:
            self.centre = self.order[self.at] if self.order else None
        self._show()

    # The pictures
    def _renew(self):
        """Everything is read again: other frames, another stretch or alignment."""
        self.turn += 1
        self.pool.clear()
        self.pictures.clear()
        self.asked, self.kept = set(), 0
        self.plan = Plan(self.app.store, self.rows, self.same.isChecked(), self.align.isChecked(), *self._room())
        self._show()

    def _room(self):
        """What is seen of a frame: the screen pixels of the whole one, and the side of the close one with some
        to spare for a frame that lies turned or moved."""
        return self.whole.pixels(), min(CLOSE, round(max(self.middle.pixels()) * 1.1)) if self.near.isChecked() else 0

    def _larger(self):
        """The window has grown: the pictures kept are too small for it."""
        if self.rows and self.loading is None:
            (width, height), near = self._room()
            if width > self.plan.room[0] * 1.15 or height > self.plan.room[1] * 1.15 or near > self.plan.near * 1.1:
                self._renew()

    def _part(self):
        """The first and the last frame that are played."""
        if self.b_around.isChecked() and self.centre in self.order:
            middle = self.order.index(self.centre)
            return max(0, middle - AROUND), min(len(self.order) - 1, middle + AROUND)
        return 0, len(self.order) - 1

    def _after(self, at):
        """The frame the film shows after this one; None at its end."""
        first, last = self._part()
        if first <= at < last:
            return at + 1
        return first if self.b_loop.isChecked() and last > first or not first <= at <= last else None

    def _coming(self, count):
        """This frame and the next ones, as the film will show them."""
        out = [self.at]
        while len(out) <= count:
            at = self._after(out[-1]) if self.film.isActive() else out[-1] + 1 if out[-1] + 1 < len(self.order) else None
            if at is None or at in out:
                break
            out.append(at)
        return out

    def _ask(self):
        """Read the frame that is due and the next ones, those not read or asked for yet."""
        if not self.plan or not self.order:
            return
        for due, i in enumerate(self._coming(AHEAD if self.film.isActive() else 4)):
            ident = self.order[i]
            if ident not in self.pictures and ident not in self.asked:
                self.asked.add(ident)
                self.pool.start(_Read(self, self.turn, ident), AHEAD - due)
        if self.at and self.order[self.at - 1] not in self.pictures and self.order[self.at - 1] not in self.asked:
            self.asked.add(self.order[self.at - 1])
            self.pool.start(_Read(self, self.turn, self.order[self.at - 1]))

    def _arrived(self, turn, ident, made):
        if turn != self.turn:
            return
        self.asked.discard(ident)
        self.pictures[ident] = made
        self.kept += made.bytes()
        near = {self.order[i] for i in (max(0, self.at - 1), *self._coming(AHEAD))} if self.order else set()
        while self.kept > MEMORY and len(self.pictures) > 1:
            old = next((i for i in self.pictures if i not in near), None)
            if old is None:
                break
            self.kept -= self.pictures.pop(old).bytes()
        if self.order and self.order[self.at] == ident:
            self._show()
        elif self.late and self.film.isActive():  # the film was waiting for it
            self._tick()

    def _show(self):
        count = {}
        for r in self.rows.values():
            count[r['decision']] = count.get(r['decision'], 0) + 1
        for key, line in self.counts.items():
            line.say(str(count.get(key, 0)))
        some = bool(self.order)
        self.strip.at, self.strip.part = self.at, self._part() if some and self.b_around.isChecked() else None
        self.strip.update()
        for b in (self.b_first, self.b_back, self.b_play, self.b_next, self.b_last, self.b_no, self.b_yes):
            b.setEnabled(some)
        self.b_play.show_icon('pause' if self.film.isActive() else 'play')
        self.position.setText(str(self.at + 1 if some else 0))
        if not some:
            self.film.stop()
            self.b_play.show_icon('play')
            self.moment.setText('/ 0')
            for view in (self.whole, self.middle):
                view.show_picture(None, None, (1, 1), '', 'Няма кадри за показване.' if self.rows else '')
            return
        row = self.rows[self.order[self.at]]
        self.moment.setText(f'/ {len(self.order)}' + (f' · {clock}' if (clock := local(row['observed'])) else ''))
        self.moment.setToolTip(row['name'])
        if self.source is not None and self.told != row['id']:
            self.told = row['id']
            self.source.mark(row['id'])
        made = self.pictures.get(row['id'])
        if made is not None:
            self.pictures.move_to_end(row['id'])
            matrix = self.plan.matrices.get(row['id']) if self.align.isChecked() else None
            reference = self.rows[self.plan.reference[row['group']]]
            size = (reference['width'], reference['height']) if matrix is not None and reference['width'] else made.size
            words = {'approved': ' · одобрен', 'excluded': ' · отхвърлен', 'review': ' · за преглед'}.get(row['decision'], '')
            stars = '—' if row['stars'] is None else row['stars']
            lines = f"FWHM   {number(row['fwhm'])} px\nЗвезди  {stars}\nФон       {number(row['background'], 0)}" if row['fwhm'] else ''
            lines = '\n'.join(t for t in (self.source.frame_note(row['id']) if self.source is not None else '', lines) if t)
            loose = self.align.isChecked() and matrix is None
            self.whole.show_picture(made, matrix, size, lines, 'Цял кадър' + words + (' · не е подравнен' if loose else ''))
            self.middle.show_picture(made, matrix, size, '', 'Център · 1:1')
        elif self.whole.made is None:  # nothing was shown yet; later the last frame stays until the next one is read
            for view in (self.whole, self.middle):
                view.show_picture(None, None, (1, 1), '', 'Зареждане…')
        self._ask()

    # Moving
    def go(self, at):
        """To a frame the user chose; the film goes on from it."""
        if self.order:
            self.at = max(0, min(len(self.order) - 1, at))
            self.centre = self.order[self.at]
            self._show()

    def step(self, delta):
        self.film.stop()
        self.go(self.at + delta)

    def _around(self, on):
        if self.order:
            self.centre = self.order[self.at]
        self._show()

    def play(self):
        self.late = False
        if self.film.isActive():
            self.film.stop()
        elif self.order:
            if self._after(self.at) is None:
                self.at = self._part()[0]
            self.film.start()
        self._show()

    def _tick(self):
        following = self._after(self.at)
        self.late = False
        if following is None:
            self.film.stop()
            self._show()
        elif self.order[following] in self.pictures:
            self.at = following
            self._show()
        else:  # not read yet: this frame stays a moment longer, none is skipped
            self.late = True
            self._ask()

    # Choosing
    def _decided(self, ids, decision):
        """The choice was changed, here or in another tool."""
        try:
            mine = [i for i in ids if i in self.rows and self.rows[i]['decision'] != decision]
            for ident in mine:
                self.rows[ident]['decision'] = decision
            if mine:
                self._sort()
        except RuntimeError:  # the tool was closed
            pass

    def decide(self, decision):
        if not self.order:
            return
        ident = self.order[self.at]
        before, name = self.app.catalog.decisions([ident]).get(ident), self.rows[ident]['name']
        def apply(value):
            self.app.call('python.archive.decide', dict(ids=[ident], decision=value))
            events(self.app).poll()  # every open tool shows it now
            try:
                if ident in self.rows:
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
        events(self.app).poll()  # every open tool shows it now
        self.history.record(f"{'одобрен' if decision == 'approved' else 'отхвърлен'}: {name}", lambda: apply(before), lambda: apply(decision))
        self._sort(following)
        self.centre = following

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
        self.unlink()
        self.turn += 1
        self.pool.clear()
        self.pool.waitForDone(3000)
        super().closeEvent(event)
