"""What the windows show about dark, flat and bias frames; the rules are in Backend/Archive/calibration.py."""
from __future__ import annotations
from pathlib import Path
from PySide6.QtCore import QPoint, QSize, Qt
from PySide6.QtWidgets import QCheckBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QMessageBox, QPushButton, QToolButton, QVBoxLayout, QWidget
from Backend.Archive import calibration
from Interface import archive_signs as signs
from Interface.translate import tr


def offer(app, parent, archive, count):
    """Ask where the archive „Калибрация“ is to be, when frames for it come to an ordinary archive for the first time.
    True when it was made."""
    archives = app.settings.value['archives']
    if not count or calibration.home(archives) or app.preference('calibrationAsk', None, True)['ask'] is False or archive not in {a['id'] for a in calibration.own(archives)}:
        return False
    box = QMessageBox(QMessageBox.Question, 'Калибрация', f'Калибрационни кадри: {count}', parent=parent)
    box.setInformativeText('Да направя ли отделен архив „Калибрация“ за dark, flat и bias? Там стоят по камера, вид и условия на снимане, '
                           'а всяка нощ показва кои от тях са подходящи за нея.')
    choose = box.addButton('Избери папка…', QMessageBox.AcceptRole)
    leave = box.addButton('Остави ги тук', QMessageBox.RejectRole)
    never = QCheckBox('Не питай повече', box)  # kept here: the box itself does not hold it
    box.setCheckBox(never)
    box.setDefaultButton(choose)
    box.setEscapeButton(leave)
    box.exec()
    if box.clickedButton() is not choose:
        if never.isChecked():
            app.preference('calibrationAsk', False, True)
        return False
    return make(app, parent, archive)


def make(app, parent, beside):
    """Choose a folder and make the archive in it; the window opens at the folder of the archive `beside`."""
    folder = QFileDialog.getExistingDirectory(parent, 'Папка за архива „Калибрация“', str(Path(app.settings.archive(beside)['path']).parent))
    if not folder:
        return False
    try:
        app.create_calibration(folder, tr('Калибрация'))
    except (OSError, ValueError) as error:
        QMessageBox.warning(parent, 'Калибрация', str(error))
        return False
    return True


# The row above a night -------------------------------------------------------------------------
NAMES = {'dark': 'Dark', 'flat': 'Flat', 'bias': 'Bias', 'darkflat': 'Dark flat'}


def sign(kind):
    return signs.icon('dark' if kind == 'darkflat' else kind, 18)


def label(need, detailed=False):
    """„Dark 300 s · 40“; `detailed`: with gain and temperature, when two kinds of lights differ only by them."""
    light = need['light']
    parts = [NAMES[need['kind']]]
    if need['kind'] in ('dark', 'darkflat') and light['exposure'] is not None:
        parts.append(f"{light['exposure']:g} s")
    if need['kind'] == 'flat':
        parts.append(light['filter'])
    if detailed:
        parts += [light['gain'] is not None and f"G{light['gain']:g}", light['offset'] is not None and f"O{light['offset']:g}",
                  light['setpoint'] is not None and calibration.degrees(light['setpoint']), light['binning'] != (1, 1) and '{}×{}'.format(*light['binning'])]
    return ' '.join(part for part in parts if part) + ' · ' + (str(need['count']) if need['state'] == 'fits' else tr('няма'))


def title(need):
    n, light = need['lights'], need['light']
    seconds = f"{light['exposure']:g} s" if light['exposure'] is not None else ''
    if need['kind'] == 'flat':
        return f"{tr('Flat за филтър')} {light['filter']}" if light['filter'] else tr('Flat без филтър')
    if need['kind'] == 'dark':
        return f"Dark {tr('за')} {signs.count(n, 'кадър', 'кадъра')}" + (f" {tr('по')} {seconds}" if seconds else '')
    of = signs.count(n, 'flat кадър', 'flat кадъра') if light['kind'] == 'flat' else signs.count(n, 'кадър', 'кадъра')
    return f"{NAMES[need['kind']]} {tr('за')} {of}" + (f" {tr('по')} {seconds}" if need['kind'] == 'darkflat' and seconds else '')


def when(need):
    """When the frames were taken, against the night they are for."""
    if need['days'] == 0:
        return tr('същата нощ')
    text = signs.night_name(need['night']) if need['kind'] == 'flat' else signs.day_name(need['taken'])
    days = need['days']
    return text if days is None else f"{text}, {signs.count(abs(days), 'ден', 'дни')} {tr('по-рано' if days > 0 else 'по-късно')}"


class Card(QFrame):
    """Which frames fit, or what stands in the way of the nearest ones. A click outside closes it."""
    MARKS = {'yes': ('✓', signs.GOOD), 'no': ('≠', signs.ASK), 'unknown': ('?', signs.ASK), 'info': ('', signs.GOOD)}

    def __init__(self, need, parent):
        super().__init__(parent, Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)  # the corners are round
        body = QFrame(self)
        body.setObjectName('calibrationcard')
        body.setStyleSheet('QFrame#calibrationcard{background:#303030;border:1px solid #474747;border-radius:8px}')
        fits = need['state'] == 'fits'
        head, sign_, self.title, self.verdict = QHBoxLayout(), QLabel(), QLabel(title(need)), QLabel()
        sign_.setPixmap(sign(need['kind']).pixmap(20, 20))
        self.title.setStyleSheet('font-weight:600')
        head.addWidget(sign_)
        head.addWidget(self.title, 1)
        self.verdict.setText(signs.count(need['count'], 'подходящ кадър', 'подходящи кадъра') if fits else
                             tr('Няма подходящ. Най-близкият е:') if need['count'] else tr('Няма нито един от тази камера.'))
        self.verdict.setStyleSheet(f'color:{signs.GOOD if fits else signs.ASK}')
        self.lines = [(tr(what), tr(value), self.MARKS[state][0]) for what, value, state in need['rows']]
        states = [state for *_, state in need['rows']]
        if need['count']:
            self.lines.append((tr('Снети'), when(need), ''))
        if need['others']:
            self.lines.append((tr('Има и от'), ', '.join(map(signs.night_name if need['kind'] == 'flat' else signs.day_name, need['others'][:3])), ''))
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(3)
        grid.setColumnStretch(1, 1)
        for row, line in enumerate(self.lines):
            state = states[row] if row < len(states) else 'info'
            for at, text in enumerate(line):
                cell = QLabel(text)
                cell.setWordWrap(at == 1)
                colour = '#9a9a9a' if not at else self.MARKS[state][1] if at == 2 or state in ('no', 'unknown') else ''
                cell.setStyleSheet((f'color:{colour};' if colour else '') + ('font-weight:600' if at == 2 else ''))
                grid.addWidget(cell, row, at, Qt.AlignTop)
        lay = QVBoxLayout(body)
        lay.setContentsMargins(14, 11, 14, 12)
        lay.setSpacing(7)
        lay.addLayout(head)
        lay.addWidget(self.verdict)
        lay.addLayout(grid)
        self.button = QPushButton('Покажи кадрите')
        foot = QHBoxLayout()
        foot.addStretch(1)
        foot.addWidget(self.button)
        lay.addSpacing(2)
        lay.addLayout(foot)
        self.button.setHidden(not need['files'])  # once it is in the card: before that it would be a window of its own
        self.ensurePolished()
        body.setFixedSize(330, lay.heightForWidth(330))
        self.setFixedSize(body.size())


class Needs(QWidget):
    """What a night needs and what there is for it, in one line; in a narrow panel it goes on below."""
    def __init__(self, show, parent=None):
        super().__init__(parent)
        self.show_files, self.chips, self.card = show, [], None
        self.word = QLabel('Калибрация', self)
        self.word.setObjectName('muted')
        self.hide()

    def fill(self, needs):
        for chip in self.chips:
            chip.hide()
            chip.deleteLater()
        self.chips = []
        plain = [label(need) for need in needs]
        for need, text in zip(needs, plain):
            chip, good = QToolButton(self), need['state'] == 'fits'
            chip.setText(text if plain.count(text) == 1 else label(need, True))
            chip.setIcon(sign(need['kind']))
            chip.setIconSize(QSize(18, 18))
            chip.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            chip.setStyleSheet(f'QToolButton{{background:#323232;border:1px solid {"#3f3f3f" if good else "#6b5328"};border-radius:6px;padding:3px 9px 3px 6px;'
                               f'color:{"#e2e2e2" if good else signs.ASK}}}QToolButton:hover{{background:#3a3a3a}}')
            chip.clicked.connect(lambda _=False, need=need, chip=chip: self.open(need, chip))
            chip.show()
            self.chips.append(chip)
        self.setVisible(bool(needs))
        self._place()

    def open(self, need, chip):
        if self.card:
            self.card.deleteLater()
        self.card = card = Card(need, self)
        card.button.clicked.connect(lambda: (card.close(), self.show_files(*need['files'][0])))
        place, room = chip.mapToGlobal(QPoint(0, chip.height() + 4)), chip.screen().availableGeometry()
        card.move(max(room.left(), min(place.x(), room.right() - card.width())), min(place.y(), room.bottom() - card.height()))
        card.show()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place()

    def _place(self):
        """The word and the buttons one after another, as many in a line as there is room for."""
        x, y, high = 10, 4, 0
        for part, gap in ((self.word, 10), *((chip, 4) for chip in self.chips)):
            size = part.sizeHint()
            if x > 10 and x + size.width() > self.width() - 8:
                x, y = 10, y + high + 4
            high = max(high, size.height()) if part is not self.word else self.chips[0].sizeHint().height() if self.chips else size.height()
            part.setGeometry(x, y, size.width(), high)
            x += size.width() + gap
        self.setFixedHeight(y + high + 4)


def short(name):
    """The folder of a dark in the list, where gain, offset and temperature have columns of their own: „300 s“."""
    known = calibration.read(name)
    return ' · '.join(known['rest']) or name
