"""The archive's list as Explorer draws it: rows and tiles, groups under a header, a name edited in its
place, the picture under the mouse while files are dragged, and the sign that says where they will go."""
from __future__ import annotations
import datetime as dt
import os
import re
from html import escape
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QLabel, QLineEdit, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QToolTip, QVBoxLayout, QWidget
from Backend.Archive import kinds
from Interface import archive_signs as signs, theme
from Interface.translate import tr

ASKED, PICTURE = Qt.UserRole + 1, Qt.UserRole + 2  # whether an entry's picture was asked for; the picture
COLUMNS = [('name', 'Име'), ('nights', 'Нощи'), ('frames', 'Кадри'), ('time', 'Време'), ('clock', 'Час'), ('exposure', 'Експ.'), ('where', 'Къде'), ('filter', 'Филтър'), ('gain', 'Gain'), ('offset', 'Offset'), ('held', 'Темп.'), ('moon', 'Луна'),
           ('judged', 'Подбор'), ('last', 'Последно'), ('night', 'Нощ'), ('modified', 'Променен'), ('type', 'Тип'), ('size', 'Размер')]
PLACE = {key: at for at, (key, _) in enumerate(COLUMNS)}
TITLES = {('objects', 'name'): 'Обект', ('objects', 'filter'): 'Филтри', ('nights', 'name'): 'Нощ',
          ('dark', 'name'): 'Експозиция', ('dark', 'last'): 'Снети', ('bias', 'name'): 'Gain и offset', ('bias', 'last'): 'Снети', ('flat', 'name'): 'Телескоп и филтър', ('flat', 'last'): 'Снети'}
LEVELS = {'objects': ('name', 'nights', 'frames', 'time', 'where', 'filter', 'last'), 'nights': ('name', 'frames', 'time', 'where', 'filter', 'moon', 'judged'),
          'dark': ('name', 'frames', 'where', 'gain', 'offset', 'held', 'last'), 'bias': ('name', 'frames', 'where', 'last'), 'flat': ('name', 'nights', 'frames', 'where', 'last'),
          'files': ('name', 'clock', 'exposure', 'where', 'filter', 'judged'), 'folders': ('name', 'frames', 'time', 'where', 'last')}  # what a folder holds: the columns it has („Къде“: ArchivePanel.columns)
EXTRA = ('night', 'modified', 'type', 'size')  # in every folder, once the user asks for them
VIEWS = [('details', 'Колони', 20), ('list', 'Списък', 18), ('rows', 'Редове с картинка', 68), ('medium', 'Албум · средни', 130), ('large', 'Албум · големи', 200), ('huge', 'Албум · много големи', 430)]
ALBUM = ('medium', 'large', 'huge')
NUMBERS = {'nights', 'frames', 'time', 'exposure', 'gain', 'offset', 'held', 'size'}  # columns that stand at the right
WORDS = {'approved': 'одобрен', 'excluded': 'изключен', 'review': 'за преглед'}
SIZES = [(16 * 1024, 'Много малки (до 16 KB)'), (1024 ** 2, 'Малки (16 KB – 1 MB)'), (128 * 1024 ** 2, 'Средни (1 – 128 MB)'),
         (1024 ** 3, 'Големи (128 MB – 1 GB)'), (4 * 1024 ** 3, 'Огромни (1 – 4 GB)'), (float('inf'), 'Гигантски (над 4 GB)')]  # Explorer's own


def natural(text):
    """A name's place in Explorer's order: Light_2 comes before Light_10."""
    return [(0, int(part), '') if part.isdecimal() else (1, 0, part) for part in re.split(r'(\d+)', text.casefold()) if part]


def modified(e):
    time = dt.datetime.fromisoformat(e['modified'])
    try:
        return time.astimezone()
    except OSError:  # Windows knows no local time before 1970
        return time


def exposure_text(value):
    try:
        return f'{float(value):g} s' if value not in (None, '') else ''
    except ValueError:
        return str(value)


def size_text(n):
    if n is None:
        return ''
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or unit == 'GB':
            return f'{n:.0f} {unit}' if unit == 'B' else f'{n:.1f} {unit}'.replace('.', ',')
        n /= 1024


def shown(key, hidden):
    """Whether a column is wanted. The saved list names the hidden ones, and with a „+“ those of EXTRA that are shown."""
    return '+' + key in hidden if key in EXTRA else key not in hidden


def toggled(key):
    return '+' + key if key in EXTRA else key


class Rows(QStyledItemDelegate):
    """Draws and renames an entry: a row of the columns, a row with a picture, a tile of the album. A group's header spans the list."""
    ROW, LINE, GAP = 26, 58, 10  # a row of the columns, a row with a picture, the space between tiles

    def __init__(self, panel, view):
        super().__init__(view)
        self.panel = panel

    def entry(self, index):
        return self.panel.rows[index.siblingAtColumn(0).data(Qt.UserRole)]

    # Sizes --------------------------------------------------------------------------------
    def tile(self, frame):
        """(width, height) of a tile and (width, height) of its picture: so many across that they fill the list."""
        size = next(size for name, _, size in VIEWS if name == self.panel.view)
        base, gap = (round(size * .59), 6) if frame else (size, self.GAP)
        area = self.panel.thumbs.width() - 18 - 6  # the scroll bar's place is kept, so the tiles do not jump when it comes
        across = max(1, (area + gap) // (base + gap))
        width = area // across
        return width, (width - gap) * 3 // 4 + (28 if frame else 56), width - gap, (width - gap) * 3 // 4

    def sizeHint(self, option, index):
        panel, view = self.panel, self.panel.view
        if view == 'details':
            return QSize(super().sizeHint(option, index).width(), self.ROW)
        e = self.entry(index)
        if e['kind'] == 'group':
            return QSize(230 if view == 'list' else panel.thumbs.width() - 24, 34 if e.get('night') else 28)
        if view == 'rows':
            return QSize(panel.thumbs.width() - 24, self.LINE)
        if view == 'list':  # reckoned here: Qt would ask for the sign of every row in the folder
            return QSize(option.fontMetrics.horizontalAdvance(index.data()) + 38, max(22, option.fontMetrics.height() + 4))
        return QSize(*self.tile(e['kind'] != 'folder')[:2])

    def initStyleOption(self, option, index):
        """The sign beside the name, and the text of the other columns."""
        super().initStyleOption(option, index)
        view, e = self.panel.view, self.entry(index)
        if view not in ('details', 'list') or e['kind'] == 'group':
            return
        if not index.column():
            size = 20 if view == 'details' else 18
            option.icon, option.decorationSize = signs.icon(self.panel.role(e), size, signs.night_of(e) if e['kind'] == 'folder' else ''), QSize(size, size)
            option.features |= QStyleOptionViewItem.HasDecoration
            return
        key = COLUMNS[index.column()][0] if index.column() < len(COLUMNS) else ''
        option.text = self.panel.text(e, index.column())
        option.features |= QStyleOptionViewItem.HasDisplay
        option.palette.setColor(QPalette.Text, QColor(theme.ink('#c4c4c4')))
        if key in NUMBERS:
            option.displayAlignment = Qt.AlignRight | Qt.AlignVCenter
            option.text += '\u2002'  # air before the next column
        elif key == 'where':
            option.text = ''  # paint() draws it
        elif key == 'judged' and option.text:
            option.text = '\u2003 ' + option.text  # after the dot

    def helpEvent(self, event, view, option, index):
        """The whole name, what it is and how it was judged, under the mouse."""
        e = self.entry(index) if index.isValid() and event.type() == QEvent.ToolTip else {'kind': 'group'}
        if e['kind'] == 'group':
            return super().helpEvent(event, view, option, index)
        place = self.panel.text(e, len(COLUMNS)) if self.panel.found else ''
        QToolTip.showText(event.globalPos(), '\n'.join(x for x in (e['name'], tr(self.panel.type_of(e)), tr(WORDS.get(self.panel.decisions.get(e.get('id')), '')), self.panel.joined and self.panel.text(e, PLACE['where']), place) if x), view)
        return True

    # Drawing ------------------------------------------------------------------------------
    def paint(self, p, option, index):
        e = self.entry(index)
        if e['kind'] == 'group':
            return self._night(p, option.rect, e) if e.get('night') else self._header(p, option.rect, e)
        if self.panel.view == 'rows':
            return self._row(p, option, index, e)
        if self.panel.view not in ('details', 'list'):
            return self._tile(p, option, index, e)
        super().paint(p, option, index)
        decision, r = self.panel.decisions.get(e.get('id')), option.rect
        key = COLUMNS[index.column()][0] if index.column() < len(COLUMNS) else ''
        if self.panel.view == 'details' and key == 'where':
            signs.draw_computers(p, r.adjusted(4, 0, -4, 0), self.panel.where(e))
        elif self.panel.view == 'details' and key == 'judged':
            if e['kind'] == 'folder':
                bar = self.panel.judged(e)
                bar and signs.draw_bar(p, QRectF(r.left() + 6, r.center().y() - 2, r.width() - 16, 6), *bar)
            elif e.get('id'):
                signs.draw_dot(p, QPointF(r.left() + 10, r.center().y() + 1), decision)
        elif decision and not index.column() and (self.panel.view == 'list' or self.panel.details.isColumnHidden(PLACE['judged'])):
            full = QStyleOptionViewItem(option)
            self.initStyleOption(full, index)
            icon = full.widget.style().subElementRect(QStyle.SE_ItemViewItemDecoration, full, full.widget)
            signs.draw_dot(p, QPointF(icon.right() - 1, icon.bottom() - 1), decision)

    @staticmethod
    def _header(p, rect, e):
        p.save()
        p.fillRect(rect, QColor(theme.ink(theme.PANEL)))
        p.setPen(QColor(theme.ink('#7fb0ef')))
        text = f"{'›' if e['closed'] else '⌄'}  {tr(e['displayName'])}  ({e['count']})"
        p.drawText(rect.adjusted(8, 0, -8, 0), Qt.AlignVCenter, text)
        p.setPen(QColor(theme.ink('#3a3a3a')))
        p.drawLine(rect.left() + 20 + p.fontMetrics().horizontalAdvance(text), rect.center().y(), rect.right() - 8, rect.center().y())
        p.restore()

    def _write(self, p, rect, text, colour, bold=False, align=Qt.AlignLeft, size=0, cut=Qt.ElideMiddle):
        """A line of text, cut when it has no room (a name in the middle, facts at their end); gives the width it took."""
        font = QFont(self.panel.font())
        if bold:
            font.setWeight(QFont.DemiBold)
        if size:
            font.setPointSizeF(size)
        p.setFont(font)
        p.setPen(QColor(theme.ink(colour)))
        text = p.fontMetrics().elidedText(text, cut, rect.width())
        p.drawText(rect, align | Qt.AlignVCenter, text)
        return p.fontMetrics().horizontalAdvance(text)

    def _night(self, p, r, e):
        """The head of a night in the album: its date, its frames and its Moon."""
        p.save()
        folder = e['night']
        if e is not self.panel.rows[0]:
            p.setPen(QColor(theme.ink('#303133')))
            p.drawLine(r.left() + 6, r.top() + 2, r.right() - 6, r.top() + 2)
        self._write(p, QRect(r.left() + 6, r.top() + 8, 12, 20), '›' if e['closed'] else '⌄', '#8f8f8f')
        wide = self._write(p, QRect(r.left() + 20, r.top() + 8, r.width() - 80, 20), signs.shown_name(folder), '#f0f0f0', bold=True)
        self._write(p, QRect(r.left() + 30 + wide, r.top() + 8, max(0, r.width() - wide - 100), 20), self.panel.about(folder, 'frames', 'time', 'filter'), '#a4a4a4', cut=Qt.ElideRight)
        lit = kinds.moon(signs.night_of(folder))
        if lit:
            signs.draw_moon(p, QRectF(r.right() - 54, r.top() + 12, 12, 12), signs.night_of(folder))
            self._write(p, QRect(r.right() - 38, r.top() + 8, 38, 20), f'{lit[0]:.0%}'.replace('%', ' %'), '#a4a4a4')
        p.restore()

    def _picture(self, p, box, index, e, sign):
        """The frame's picture (an object's: from its last stack), or its sign until there is one."""
        pixmap = index.data(PICTURE)
        if pixmap:
            return signs.draw_cover(p, QRectF(box), pixmap, 4 if sign == 'plain' else 6)
        size = min(48, box.height() - 4)
        if sign != 'plain':
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.ink('#1a1d22')))
            p.drawRoundedRect(QRectF(box), 6, 6)
            size = min(48, box.height() * 2 // 3)
        p.drawPixmap(QPoint(box.center().x() - size // 2 + 1, box.center().y() - size // 2 + 1), signs.picture(self.panel.role(e), size, signs.night_of(e) if e['kind'] == 'folder' else ''))

    def _row(self, p, option, index, e):
        """A picture, the name over what is known, the time or the judgement at the right."""
        panel, r, folder = self.panel, option.rect, e['kind'] == 'folder'
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        if option.state & QStyle.State_Selected:
            p.fillRect(r, QColor(theme.ink(theme.SELECT)))
        else:
            p.setPen(QColor(theme.ink('#303133')))
            p.drawLine(r.left() + 84, r.bottom(), r.right() - 8, r.bottom())
        self._picture(p, QRect(r.left() + 8, r.top() + 6, 68, 46), index, e, 'plain')
        left, right = r.left() + 88, r.right() - 10
        clock, info = panel.clock(e), e.get('info') or {}
        total = signs.span(e['details']['totalExposure']) if folder and (e.get('details') or {}).get('totalExposure') else ''
        room = right - left - (p.fontMetrics().horizontalAdvance(total) + 14 if total else 0)
        wide = self._write(p, QRect(left, r.top() + 8, room, 20), clock or signs.shown_name(e), '#f0f0f0', bold=True, size=10.5)
        lit = panel.role(e) == 'night' and kinds.moon(signs.night_of(e))
        if lit and room - wide > 90:
            self._write(p, QRect(left + wide + 12, r.top() + 9, room - wide - 12, 20), f"{tr('Луна')} {lit[0] * 100:.0f} %", '#8f8f8f')
        self._write(p, QRect(left, r.top() + 8, right - left, 20), total, '#e4e4e4', align=Qt.AlignRight)
        judged = panel.role(e) == 'night' and panel.judged(e)
        if judged:
            signs.draw_bar(p, QRectF(right - 80, r.top() + 37, 80, 6), *judged)
        elif e.get('id'):
            decision = panel.decisions.get(e['id'])
            wide = self._write(p, QRect(right - 90, r.top() + 29, 90, 20), tr(WORDS.get(decision, 'неоценен')), '#a4a4a4', align=Qt.AlignRight)
            signs.draw_dot(p, QPointF(right - wide - 10, r.top() + 40), decision)
        under = panel.about(e, 'where', 'nights', 'frames', 'filter', 'last') if folder else ' · '.join(x for x in (panel.joined and panel.text(e, PLACE['where']), exposure_text(info.get('exposure')), info.get('filter'), e['displayName'] if clock else tr(panel.type_of(e)), '' if clock else size_text(e.get('bytes'))) if x)
        self._write(p, QRect(left, r.top() + 29, right - left - (100 if judged or e.get('id') else 0), 20), under, '#a4a4a4', cut=Qt.ElideRight if folder else Qt.ElideMiddle)
        p.restore()

    def _tile(self, p, option, index, e):
        """The album: an object with its picture, sign and name; a frame with its judgement and time."""
        panel, r, folder = self.panel, option.rect, e['kind'] == 'folder'
        _, _, w, h = self.tile(not folder)
        box = QRect(r.left() + (r.width() - w) // 2, r.top() + 3, w, h)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        decision = panel.decisions.get(e.get('id'))
        p.setOpacity(.35 if decision == 'excluded' else 1)
        self._picture(p, box, index, e, '')
        p.setOpacity(1)
        if option.state & QStyle.State_Selected:
            p.setPen(QPen(QColor(theme.ink(theme.ACCENT)), 2.5))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(box).adjusted(1, 1, -1, -1), 6, 6)
        if folder:
            p.drawPixmap(QPoint(box.left() + 2, box.bottom() + 7), signs.picture(panel.role(e), 16, signs.night_of(e)))
            self._write(p, QRect(box.left() + 22, box.bottom() + 5, w - 22, 20), signs.shown_name(e), '#f0f0f0', bold=True, size=10)
            self._write(p, QRect(box.left() + 2, box.bottom() + 25, w - 2, 18), panel.about(e, 'where', 'nights' if panel.facts.get(e['relativePath'], {}).get('nights') and e.get('icon') == 'object' else 'frames', 'time'), '#a4a4a4', cut=Qt.ElideRight)
        else:
            if e.get('id'):
                signs.draw_dot(p, QPointF(box.left() + 5, box.bottom() + 13), decision, 6)
            at = 12 if e.get('id') else 0
            self._write(p, QRect(box.left() + at, box.bottom() + 3, w - at, 20), panel.clock(e) or signs.shown_name(e), '#a4a4a4')
        p.restore()

    # Renaming in place --------------------------------------------------------------------
    def createEditor(self, parent, option, index):
        if index.column() or not self.panel.may_rename(self.entry(index)):
            return None
        self.named = self.panel.chosen()  # a click elsewhere also ends the typing, and chooses another row
        entry = self.entry(index)
        name = entry['name']
        editor = QLineEdit(name, parent)
        stem = name.rfind('.') if entry['kind'] != 'folder' else -1
        length = len((name[:stem] if stem > 0 else name).encode('utf-16-le')) // 2
        editor.setSelection(0, length)
        def select_stem():
            if not editor.isModified() and editor.text() == name:
                editor.setSelection(0, length)
        QTimer.singleShot(0, editor, select_stem)
        editor.setStyleSheet(theme.recolour(f'padding: 0 2px; border-radius: 0; selection-background-color: {theme.ACCENT};'))
        return editor

    def setEditorData(self, editor, index):
        pass  # the name is in it already; Qt asks again when the file's picture arrives, and that must not undo the typing

    def setModelData(self, editor, model, index):
        text, chosen = editor.text(), self.named
        QTimer.singleShot(0, self.panel, lambda: self.panel.rename_entries(chosen, text))  # once the editor is gone

    def updateEditorGeometry(self, editor, option, index):
        self.initStyleOption(option, index)
        place = option.widget.style().subElementRect(QStyle.SE_ItemViewItemText, option, option.widget)
        r, view = option.rect, self.panel.view
        if view == 'rows':
            place = QRect(r.left() + 84, r.top() + 6, r.width() - 92, 22)
        elif view not in ('details', 'list'):  # under the tile's picture
            place = QRect(r.left(), r.bottom() - (51 if self.entry(index)['kind'] == 'folder' else 25), r.width(), 22)
        elif view == 'list':
            place = QRect(r.left(), place.top(), r.width(), 22)
        editor.setGeometry(place)

    def eventFilter(self, editor, event):
        if event.type() == QEvent.ShortcutOverride:  # while a name is typed every key is the name's, Enter and Del too
            event.accept()
            return True
        return super().eventFilter(editor, event)


class Preview(QWidget):
    """The preview pane (Alt+P): the chosen file's picture and what is known about it."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumWidth(170)
        self.source, self.picture, self.text = QPixmap(), QLabel(alignment=Qt.AlignCenter), QLabel(wordWrap=True, alignment=Qt.AlignTop)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.addWidget(self.picture)
        lay.addWidget(self.text, 1)
        self.show_rows('Избери кадър за бърз преглед.')

    def show_rows(self, title, rows=()):
        cells = ''.join(f'<tr><td style="color:{theme.ink(theme.MUTED)}; padding-right:10px">{tr(name)}</td><td>{escape(str(value))}</td></tr>' for name, value in rows if value)
        self.text.setText(f'<p><b>{escape(tr(title))}</b></p><table>{cells}</table>')
        self.set_picture(QPixmap())

    def set_picture(self, pixmap):
        self.source = pixmap
        self.picture.setVisible(not pixmap.isNull())
        self._fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        if not self.source.isNull():
            sharp = self.devicePixelRatio()
            shown = self.source.scaled(QSize(self.width() - 20, self.height() // 2) * sharp, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            shown.setDevicePixelRatio(sharp)
            self.picture.setPixmap(shown)


def files_text(paths):
    if any(map(os.path.isdir, paths)):
        return '1 папка' if len(paths) == 1 else f'{len(paths)} елемента'
    return '1 файл' if len(paths) == 1 else f'{len(paths)} файла'


def _sign(p, box, text, border):
    """A small dark sign with a thin border: the count beside the icon, the words under the mouse."""
    p.setPen(QPen(QColor(theme.ink(border)), 1))
    p.setBrush(QColor(theme.ink('#2f2f2f')))
    p.drawRoundedRect(box, 4, 4)
    p.setPen(QColor(theme.ink(theme.TEXT)))
    p.drawText(box, Qt.AlignCenter, text)


def drag_picture(icon, count, text='', sharp=1):
    """What the mouse carries: the file's small picture, how many they are, and what letting go will do."""
    font, small = QFont('Segoe UI', 9), QFont('Segoe UI', 8)
    width = QFontMetrics(font).horizontalAdvance(text) + 16 if text else 0
    pixmap = QPixmap(QSize(max(60, width + 4), 78) * sharp)
    pixmap.setDevicePixelRatio(sharp)
    pixmap.fill(Qt.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.Antialiasing)
    icon.paint(p, QRect(2, 2, 26, 26))
    if count > 1:
        p.setFont(small)
        _sign(p, QRectF(24.5, 14.5, QFontMetrics(small).horizontalAdvance(str(count)) + 10, 15), str(count), theme.ACCENT)
    if text:
        p.setFont(font)
        _sign(p, QRectF(1.5, 54.5, width, 22), text, '#555555')
    p.end()
    return pixmap


class DropSign(QWidget):
    """A thin frame round the place that takes the files held above it. Files of another program
    come with their own picture, so for them the words under the mouse are drawn here too."""
    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.text, self.mouse = '', QPoint()
        self.hide()

    def over(self, area, text='', mouse=QPoint()):
        corner = area.mapTo(self.parentWidget(), QPoint(0, 0))
        self.text, self.mouse = tr(text), mouse - corner
        self.setGeometry(QRect(corner, area.size()))
        self.raise_()
        self.show()
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(theme.ink(theme.ACCENT)), 1.5))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(2, 2, -2, -2), 6, 6)
        if self.text:
            width, below = p.fontMetrics().horizontalAdvance(self.text) + 16, self.mouse.y() + 40
            _sign(p, QRectF(max(6, min(self.mouse.x() - 8, self.width() - width - 6)) + .5, (below if below + 28 < self.height() else self.mouse.y() - 34) + .5, width, 22), self.text, '#555555')
