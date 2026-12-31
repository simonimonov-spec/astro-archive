"""What stands at a pressed place of a solved picture, in a small window beside it (chosen by the owner, 2026-12-31):
the name and how sure it is, what the catalogues say, what is measured on the frame."""
from __future__ import annotations
import math
from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QScrollArea, QToolButton, QVBoxLayout, QWidget
from Interface.rail import plain, quiet
from Interface.translate import tr

WIDTH = 296
STYLE = ('QFrame#skycard{background:#2c2d2f;border:1px solid #47494d;border-radius:8px}QFrame#skycard QScrollArea,QFrame#skycard QWidget#body{background:transparent;border:none}'
         'QFrame#skycard QLabel{color:#e4e4e4}QFrame#skycard QLabel#name{color:#ffffff;font-size:12pt;font-weight:600}QFrame#skycard QLabel#key,QFrame#skycard QLabel#head{color:#9a9a9a}'
         'QFrame#skycard QLabel#why{color:#ecc068}QFrame#skycard QFrame#cardline{background:#43454a;border:none}'
         'QLabel#chip{border-radius:9px;padding:1px 9px}QLabel#chip[sure="yes"]{background:#26392f;color:#7be0ae}'
         'QLabel#chip[sure="likely"]{background:#40361f;color:#ecc068}QLabel#chip[sure="no"]{background:#3a3b3f;color:#c4c4c4}')


# Numbers as people write them
def number(value, digits=1):
    return f'{value:.{digits}f}'.replace('.', ',')


def big(value):
    return f'{round(value):,}'.replace(',', '\u202f')


def hours(degrees, tenths=False):
    total = round(((degrees % 360) + 360) % 360 / 15 * (36000 if tenths else 3600))
    if tenths:
        total %= 864000
        return f'{total // 36000:02d}h {total // 600 % 60:02d}m {number(total % 600 / 10).zfill(4)}s'
    return f'{total // 3600 % 24:02d}h {total // 60 % 60:02d}m {total % 60:02d}s'


def arc(degrees, seconds=True):
    total = round(abs(degrees) * 3600)
    text = f"{'−' if degrees < 0 else '+'}{total // 3600:02d}° {total // 60 % 60:02d}′"
    return text + (f' {total % 60:02d}″' if seconds else '')


def known(value):
    return value is not None and value == value


def years(distance):
    """A distance in light years, to the digit that its error leaves."""
    value, error = distance
    unit = 10 ** max(0, math.floor(math.log10(error))) if error > 0 else 1
    return f'{big(round(value / unit) * unit)} ± {big(math.ceil(error / unit) * unit)} св. г.'


# The words of an answer (Backend/Tools/identity.py)
def capital(text):
    return text[:1].upper() + text[1:]


def title(answer):
    if answer.get('name'):
        return answer['name']
    if answer['kind'] == 'trail':
        return 'Следа'
    if answer['kind'] == 'defect':
        return 'Горещ пиксел'
    return 'Търся го…' if answer['waiting'] else 'Непознат обект' if answer.get('certainty') else 'Няма отговор от каталозите'


def told(answer):
    """What the catalogues say: [(name, value)]."""
    rows, kind = [], answer['kind']
    light = [f'{band} {number(answer[key], 2)}' for band, key in (('V', 'v'), ('G', 'g')) if known(answer.get(key))]
    if light and kind in ('star', 'moving'):
        rows.append(('Блясък', ' · '.join(light)))
    if kind == 'star':
        if answer.get('distance'):
            rows.append(('Разстояние', years(answer['distance'])))
        if answer.get('variable'):
            rows.append(('Променливост', answer['variable']))
            if known(answer.get('period')):
                rows.append(('Период', number(answer['period'], 3) + ' дни'))
        if answer.get('blended'):
            rows.append(('Още тук', f"{len(answer['blended'])} {'звезда' if len(answer['blended']) == 1 else 'звезди'}"))
    elif kind == 'extended':
        rows.append(('Размер', ' × '.join(number(side) + '′' for side in answer['size'])))
    elif kind == 'moving':
        rows += [('Разстояние', number(answer['away'], 3) + ' AU'), ('Скорост', number(answer['speed'], 2) + '″ в минута')]
    elif kind == 'trail' and answer.get('range'):
        rows += [('Разстояние', big(answer['range']) + ' km'), ('Скорост', number(answer['speed']) + '″ в секунда')]
        if answer.get('others'):
            rows.append(('Пасва и', ', '.join(answer['others'])))
    return rows


def measured(answer, scale):
    """What the frame shows; ``scale``: arcseconds in a pixel."""
    rows, found, kind = [], answer.get('measured'), answer['kind']
    if kind == 'trail':
        line = answer['line']
        minutes = line['length'] * scale / 60
        ends = sum(bool(end) for end in line['inside'])
        rows += [('Дължина', arc(minutes / 60, False)[1:].removeprefix('00° ')), ('Ширина', f"{number(line['width'])} px · {number(line['width'] * scale)}″"),
                 ('Край в кадъра', ('не се вижда', 'единият', 'и двата')[ends])]
    elif found and kind != 'extended':  # the light of a galaxy is not that of a star
        if known(found.get('fwhm')):
            wide = math.sqrt(found['fwhm'] * found['fwhmY'])
            rows += [('FWHM', f'{number(wide, 2)} px · {number(wide * scale)}″'), ('Сигма (σ)', number(found['sigma'], 2) + ' px'),
                     ('Закръгленост', number(found['round'], 2)), ('HFR', number(found['hfr'], 2) + ' px')]
        if known(found.get('snr')) and found['snr'] > 0:
            rows.append(('Сигнал/шум', f"{big(found['snr'])} · {number(10 * math.log10(found['snr']), 0)} dB"))
        if kind != 'defect':
            if found.get('full'):
                rows.append(('Яркост', 'преекспонирана'))
            elif known(found.get('g')):
                rows.append(('Яркост', f"G {number(found['g'], 2)} ± {number(found['gError'], 2)}"))
            rows += [('RA', hours(found['ra'], True)), ('Dec', arc(found['dec']))]
    return rows


def lines(answer):
    """The kind of the thing, the doubt and who did not answer: (kind, why, notes)."""
    kind = ' · '.join(part for part in (capital(answer.get('type') or '') if answer.get('name') else '', answer.get('spectrum')) if part)
    notes = ['Питам каталозите…'] if answer['waiting'] else ['Не отговаря: ' + ', '.join(answer['silent'])] if answer.get('silent') else []
    return kind, capital(answer.get('error') or answer.get('reason') or ''), notes


def text(answer, scale):
    """The whole card as text, for the clipboard."""
    kind, why, _ = lines(answer)
    sure = answer.get('certainty')
    rows = [tr(title(answer)) + (f' ({tr(sure)})' if sure else ''), ' · '.join(answer.get('names') or ()), tr(kind), tr(why)]
    return '\n'.join([row for row in rows if row] + [f'{tr(name)}: {tr(value)}' for name, value in told(answer) + measured(answer, scale)])


def label(words, name='', wraps=False):
    made = QLabel(words)
    made.setObjectName(name)
    made.setTextFormat(Qt.PlainText)
    made.setWordWrap(wraps)
    made.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return made


class Card(QFrame):
    closed = Signal()

    def __init__(self, parent, answer, scale):
        super().__init__(parent)
        self.setObjectName('skycard')
        self.setStyleSheet(STYLE)
        self.setCursor(Qt.ArrowCursor)
        self.setFixedWidth(WIDTH)
        failed = bool(answer.get('error'))
        body = QWidget()
        body.setObjectName('body')
        column = QVBoxLayout(body)
        column.setContentsMargins(13, 9, 13, 8)
        column.setSpacing(2)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.name = label('Няма отговор' if failed else title(answer), 'name', True)
        top.addWidget(self.name, 1)
        sure = answer.get('certainty')
        if sure:
            chip = label(sure, 'chip')
            chip.setProperty('sure', {'сигурно': 'yes', 'вероятно': 'likely'}.get(sure, 'no'))
            top.addWidget(chip, 0, Qt.AlignTop)
        shut = plain(QToolButton(), 'close', 'Затвори', side=22)
        shut.clicked.connect(self.closed)
        top.addWidget(shut, 0, Qt.AlignTop)
        column.addLayout(top)
        kind, why, notes = lines(answer)
        for words, name in ((' · '.join(answer.get('names') or ()), 'key'), (kind, ''), (why, 'why')):
            if words:
                column.addWidget(label(words, name, True))
        self.rows = [] if failed else told(answer) + measured(answer, scale)
        for head, rows in () if failed else (('От каталозите', told(answer)), ('Измерено на кадъра', measured(answer, scale))):
            if not rows:
                continue
            line = QFrame()
            line.setObjectName('cardline')
            line.setFixedHeight(1)
            column.addSpacing(5)
            column.addWidget(line)
            column.addSpacing(3)
            column.addWidget(label(head, 'head'))
            grid = QGridLayout()
            grid.setHorizontalSpacing(8)
            grid.setVerticalSpacing(1)
            grid.setColumnMinimumWidth(0, 102)
            grid.setColumnStretch(1, 1)
            for n, (key, value) in enumerate(rows):
                grid.addWidget(label(key, 'key'), n, 0, Qt.AlignTop)
                grid.addWidget(label(value, '', True), n, 1)
            column.addLayout(grid)
        for note in notes:
            column.addSpacing(4)
            column.addWidget(label(note, 'key', True))
        if not failed:
            row = QHBoxLayout()
            row.setContentsMargins(0, 5, 0, 0)
            row.setSpacing(4)
            if answer.get('link'):
                page = quiet(QToolButton(), 'link', 'Отвори в SIMBAD', height=26)
                page.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(answer['link'])))
                row.addWidget(page)
            copy = self.copy = quiet(QToolButton(), 'copy', 'Копирай', height=26)
            copy.clicked.connect(lambda: self._copy(text(answer, scale)))
            row.addWidget(copy)
            row.addStretch(1)
            column.addLayout(row)
        column.addStretch(1)
        scroll = self.scroll = QScrollArea()  # a low window shows the card in parts
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        around = QVBoxLayout(self)
        around.setContentsMargins(1, 1, 1, 1)
        around.addWidget(scroll)
        self.body = body

    def _copy(self, words):
        QGuiApplication.clipboard().setText(words)
        self.copy.setText('Копирано')
        QTimer.singleShot(1200, self.copy, lambda: self.copy.setText('Копирай'))

    def beside(self, x, y, room):
        """Stands at the right of a place of the picture, or at its left when there is no space; always whole in ``room``."""
        gap = 24
        self.ensurePolished()
        whole = self.body.layout().heightForWidth(WIDTH - 2) + 2
        height = min(whole, max(60, room.height() - 12))
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded if height < whole else Qt.ScrollBarAlwaysOff)
        self.setFixedHeight(height)
        left = x + gap if x + gap + WIDTH <= room.width() - 6 else x - gap - WIDTH
        self.move(room.left() + round(max(6, min(left, room.width() - WIDTH - 6))), room.top() + round(max(6, min(y - 40, room.height() - height - 6))))
