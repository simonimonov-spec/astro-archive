"""The archive's list as Explorer draws it: rows and tiles, groups under a header, a name edited in its
place, the picture under the mouse while files are dragged, and the sign that says where they will go."""
from __future__ import annotations
import datetime as dt
import os
import re
from html import escape
from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QLabel, QLineEdit, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QVBoxLayout, QWidget
from Interface import theme
from Interface.translate import tr

MARK, ASKED = Qt.UserRole + 1, Qt.UserRole + 2  # the decision's colour; whether a tile's picture was asked for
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


def type_text(e):
    if e['kind'] == 'folder':
        return 'Папка с файлове'
    suffix = e['name'].rpartition('.')[2].upper() if '.' in e['name'] else ''
    return {'link': 'Връзка', 'analysis': 'Анализ'}.get(e['kind']) or f'Файл {suffix}'.strip()


class Rows(QStyledItemDelegate):
    """Draws and renames a row or a tile. A judged frame's dot sits on its icon; a group's header spans the list."""
    def __init__(self, panel, view):
        super().__init__(view)
        self.panel = panel

    def entry(self, index):
        return self.panel.rows[index.siblingAtColumn(0).data(Qt.UserRole)]

    def paint(self, p, option, index):
        e = self.entry(index)
        if e['kind'] == 'group':
            return self._header(p, option.rect, e)
        super().paint(p, option, index)
        if index.column() == 0 and (colour := index.data(MARK)):
            full = QStyleOptionViewItem(option)
            self.initStyleOption(full, index)
            icon = full.widget.style().subElementRect(QStyle.SE_ItemViewItemDecoration, full, full.widget)
            size = 7 if icon.width() < 40 else 12
            p.save()
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(QPen(QColor(theme.ink(theme.PANEL)), 1.5))
            p.setBrush(QColor(theme.ink(colour)))
            p.drawEllipse(QRectF(icon.right() - size + 3, icon.bottom() - size + 3, size, size))
            p.restore()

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
        editor.setGeometry(place if option.widget is self.panel.details else QRect(option.rect.left(), place.top(), option.rect.width(), 22))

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
