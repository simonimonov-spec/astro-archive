"""The map of the tool „Памет“: blocks as big as the files they stand for.

Archive › object › night are nested blocks, laid out as a squarified treemap (Bruls, Huizing, van Wijk
2000, "Squarified Treemaps"). The frames of a night are a grid in the order of time, so a bad stretch of
the night stays together; files of different sizes (stacks) are blocks of their own.
"""
from __future__ import annotations
import math
import numpy as np
from PySide6.QtCore import QPoint, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QToolTip, QWidget
from Interface.translate import tr

GROUND, TITLE = QColor('#161616'), 20
DIM = 70  # of 255: what is not chosen, while something is
SHADES = ('#2b2b2b', '#262626', '#212121')
APART = 300  # files of different sizes in one block: up to so many get a block of their own


def squarify(items, rect):
    """[(key, area)], the biggest first → [(key, QRectF)] that fill ``rect`` with blocks near to squares."""
    total = sum(area for _, area in items)
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    if total <= 0 or w <= 0 or h <= 0:
        return []
    items = [(key, area * w * h / total) for key, area in items if area > 0]
    out, i = [], 0
    while i < len(items):
        side = min(w, h)
        if side <= 0:
            break
        first = total = items[i][1]
        score, j = max(side * side / first, first / (side * side)), i + 1
        while j < len(items):
            area = items[j][1]
            s = total + area
            new = max(side * side * first / (s * s), s * s / (side * side * area))
            if new > score:
                break
            total, score, j = s, new, j + 1
        thick, at = total / side, 0
        for key, area in items[i:j]:
            length = area / thick
            out.append((key, QRectF(x, y + at, thick, length) if w >= h else QRectF(x + at, y, length, thick)))
            at += length
        if w >= h:
            x, w = x + thick, w - thick
        else:
            y, h = y + thick, h - thick
        i = j
    return out


class Leaf:
    """Frames drawn as a grid (or as blocks, when their sizes differ)."""
    def __init__(self, rect, frames):
        self.rect, self.frames, self.blocks = rect, frames, None
        sizes = [f.size for f in frames]
        if len(frames) <= APART and max(sizes) > 1.5 * max(1, min(sizes)):
            ordered = sorted(range(len(frames)), key=lambda i: -sizes[i])
            self.blocks = squarify([(i, max(1, sizes[i])) for i in ordered], rect)
        self.columns = max(1, math.ceil(math.sqrt(len(frames) * rect.width() / max(1, rect.height()))))
        self.rows = math.ceil(len(frames) / self.columns)
        self.w, self.h = rect.width() / self.columns, rect.height() / self.rows

    def cells(self):
        if self.blocks is not None:
            yield from ((self.frames[i], r) for i, r in self.blocks)
            return
        for i, f in enumerate(self.frames):
            yield f, QRectF(self.rect.x() + i % self.columns * self.w, self.rect.y() + i // self.columns * self.h, self.w, self.h)

    def at(self, point):
        if self.blocks is not None:
            return next((self.frames[i] for i, r in self.blocks if r.contains(point)), None)
        i = int((point.y() - self.rect.y()) / self.h) * self.columns + min(self.columns - 1, int((point.x() - self.rect.x()) / self.w))
        return self.frames[i] if 0 <= i < len(self.frames) else None


class MemoryMap(QWidget):
    picked = Signal(list, bool)   # frame ids; True: added to what is chosen
    entered = Signal(tuple)       # a block was double-clicked: (archive, object, night), as deep as it is
    opened = Signal(str)          # a frame was double-clicked
    program = Signal(str)         # a block of the program's own data
    asked = Signal(QPoint)        # right button

    def __init__(self, words, size_text):
        super().__init__()
        self.words, self.size_text = words, size_text  # words(frame) → the lines of its tooltip
        self.setMinimumSize(300, 220)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.groups, self.path, self.extra, self.colour, self.chosen = {}, (), [], lambda f: '#5d6b7a', set()
        self.boxes, self.leaves, self.others, self.canvas, self.last = [], [], [], None, None

    def show_frames(self, groups, path, extra, colour, chosen):
        """groups: {(archive, object, night): [frames]}, extra: [(key, name, bytes)] beside the archives,
        path: how deep the view is. ``colour(frame)`` gives a colour."""
        self.groups, self.path, self.extra, self.colour, self.chosen = groups, path, extra, colour, chosen
        self.canvas = None
        self.update()

    def recolour(self, colour, chosen):
        self.colour, self.chosen, self.canvas = colour, chosen, None
        self.update()

    def resizeEvent(self, event):
        self.canvas = None

    # Layout and drawing
    def _place(self, painter):
        self.boxes, self.leaves, self.others = [], [], []
        area = QRectF(self.rect()).adjusted(3, 3, -3, -3)
        depth = len(self.path)
        inside = {k: v for k, v in self.groups.items() if k[:depth] == self.path}
        self._level(painter, inside, self.path, area, self.extra if not depth else [e for e in self.extra if e[0] == self.path])

    def _level(self, painter, groups, path, rect, extra=()):
        """The blocks one step below ``path``, each with what is in it."""
        depth = len(path)
        if depth == 3 or not groups:
            frames = [f for group in groups.values() for f in group]
            if frames:
                self.leaves.append(Leaf(rect, frames))
            return
        parts = {}
        for key, frames in groups.items():
            parts.setdefault(key[:depth + 1], {})[key] = frames
        if len(parts) == 1 and not extra and depth:  # one night of one object: no empty frame around a frame
            key, inner = next(iter(parts.items()))
            self._box(painter, key, inner, rect)
            return
        sizes = {key: sum(f.size for frames in inner.values() for f in frames) for key, inner in parts.items()}
        blocks = [(('frames', key), size) for key, size in sizes.items()] + [(('other', e), e[2]) for e in extra]
        whole = sum(size for _, size in blocks)
        blocks = [(key, max(size, whole * .004)) for key, size in blocks]  # what is tiny can still be hit
        for (kind, key), r in squarify(sorted(blocks, key=lambda b: -b[1]), rect):
            r = r.adjusted(1, 1, -1, -1)
            if kind == 'other':
                self.others.append((r, key))
                painter.fillRect(r, QColor('#4b5a70'))
                self._text(painter, r.adjusted(5, 0, -3, 0), f'{key[1]} · {self.size_text(key[2])}', Qt.AlignVCenter)
            else:
                self._box(painter, key, parts[key], r)

    def _box(self, painter, key, groups, r):
        if r.width() < 46 or r.height() < 46:  # no room for a title
            self.boxes.append((r, QRectF(), key))
            self.leaves.append(Leaf(r, [f for group in groups.values() for f in group]))
            return
        frames = [f for group in groups.values() for f in group]
        painter.setPen(QPen(QColor('#4a4a4a'), 1))
        painter.setBrush(QColor(SHADES[len(key) - 1]))
        painter.drawRect(r)
        name = self.names(key)
        self._text(painter, QRectF(r.x() + 6, r.y() + 1, r.width() - 10, TITLE - 2), f'{name} · {self.size_text(sum(f.size for f in frames))}', Qt.AlignVCenter)
        self.boxes.append((r, QRectF(r.x(), r.y(), r.width(), TITLE), key))
        self._level(painter, groups, key, r.adjusted(3, TITLE, -3, -3))

    def names(self, key):
        return key[-1]

    def _text(self, painter, r, text, flags):
        if r.width() > 24 and r.height() >= painter.fontMetrics().height() - 2:
            painter.setPen(QColor('#dcdcdc'))
            painter.drawText(r, Qt.AlignLeft | flags, painter.fontMetrics().elidedText(tr(text), Qt.ElideRight, int(r.width())))

    def _draw(self):
        ratio = self.devicePixelRatioF()
        self.canvas = QPixmap(self.size() * ratio)
        self.canvas.setDevicePixelRatio(ratio)
        self.canvas.fill(GROUND)
        p = QPainter(self.canvas)
        self._place(p)
        ringed = 0 < len(self.chosen) < 200
        for leaf in self.leaves:
            if leaf.blocks is None and min(leaf.w, leaf.h) < 3:
                self._tiny(p, leaf)
                continue
            gap = .6 if min(leaf.w, leaf.h) >= 4 or leaf.blocks is not None else 0
            for f, r in leaf.cells():
                colour = QColor(self.colour(f))
                on = f.id in self.chosen
                if self.chosen and not on:
                    colour.setAlpha(DIM)
                r = r.adjusted(gap, gap, -gap, -gap)
                p.fillRect(r, colour)
                if on and ringed:
                    p.setPen(QPen(QColor('white'), 1.2))
                    p.setBrush(Qt.NoBrush)
                    p.drawRect(r)
        p.end()

    def _tiny(self, p, leaf):
        """Thousands of frames in a small block: one small picture instead of a rectangle for each."""
        pixels = np.full(leaf.rows * leaf.columns, GROUND.rgb(), np.uint32)
        shades = {}
        for i, f in enumerate(leaf.frames):
            key = self.colour(f), bool(self.chosen) and f.id not in self.chosen
            if key not in shades:
                c = QColor(key[0])
                part = DIM / 255 if key[1] else 1
                shades[key] = QColor(*(int(a * part + b * (1 - part)) for a, b in zip(c.getRgb()[:3], GROUND.getRgb()))).rgb()
            pixels[i] = shades[key]
        image = QImage(pixels.tobytes(), leaf.columns, leaf.rows, leaf.columns * 4, QImage.Format_RGB32)
        p.drawImage(leaf.rect, image)

    def paintEvent(self, _):
        if self.canvas is None:
            self._draw()
        QPainter(self).drawPixmap(0, 0, self.canvas)

    # The mouse
    def _hit(self, point):
        """('title', key), ('frame', frame, key), ('other', extra) or None."""
        for r, extra in self.others:
            if r.contains(point):
                return 'other', extra
        found = None
        for r, title, key in self.boxes:  # the deepest one is the last
            if r.contains(point):
                found = ('title' if title.contains(point) else 'box'), key
        if found and found[0] == 'title':
            return found
        for leaf in self.leaves:
            if leaf.rect.contains(point):
                frame = leaf.at(point)
                if frame:
                    return 'frame', frame, found[1] if found else self.path
        return found

    def ids_of(self, key):
        return [f.id for k, frames in self.groups.items() if k[:len(key)] == key for f in frames]

    def mousePressEvent(self, event):
        hit = self._hit(event.position())
        if event.button() == Qt.RightButton:
            if hit and hit[0] == 'frame' and hit[1].id not in self.chosen:
                self.picked.emit([hit[1].id], False)
            elif hit and hit[0] == 'title':
                self.picked.emit(self.ids_of(hit[1]), False)
            self.asked.emit(event.globalPosition().toPoint())
            return
        if event.button() != Qt.LeftButton:
            return
        more = bool(event.modifiers() & Qt.ControlModifier)
        if hit is None or hit[0] == 'box':
            self.picked.emit([], more)
        elif hit[0] == 'other':
            self.program.emit(hit[1][1])
        elif hit[0] == 'title':
            self.picked.emit(self.ids_of(hit[1]), more)
        elif event.modifiers() & Qt.ShiftModifier and self.last:
            row = self.ids_of(hit[2])
            if self.last in row:
                a, b = sorted((row.index(self.last), row.index(hit[1].id)))
                self.picked.emit(row[a:b + 1], more)
        else:
            self.last = hit[1].id
            self.picked.emit([hit[1].id], more)

    def mouseDoubleClickEvent(self, event):
        hit = self._hit(event.position())
        if event.button() == Qt.LeftButton and hit:
            if hit[0] == 'frame':
                self.opened.emit(hit[1].id)
            elif hit[0] in ('title', 'box'):
                self.entered.emit(hit[1])

    def mouseMoveEvent(self, event):
        hit = self._hit(event.position())
        text = ''
        if hit and hit[0] == 'frame':
            text = self.words(hit[1])
        elif hit and hit[0] == 'other':
            text = f'{hit[1][1]} · {self.size_text(hit[1][2])}'
        elif hit:
            ids = self.ids_of(hit[1])
            text = f'{self.names(hit[1])} · {len(ids)}'
        QToolTip.showText(event.globalPosition().toPoint(), tr(text), self) if text else QToolTip.hideText()
