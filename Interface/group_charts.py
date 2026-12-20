"""Интерактивен изглед на обобщените стойности от Core."""
from html import escape
from PySide6.QtCore import Qt, Signal, QSaveFile, QIODevice, QRectF
from PySide6.QtGui import QPainter, QColor
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QToolTip
from Interface.plugin_ui import Chart


class GroupChart(Chart):
    selected = Signal(str)

    def __init__(self, chart, metric, split):
        self.rows = chart['points']
        self.total = chart['total']
        self.metric_label = metric
        self.split_label = split
        self.by_night = chart['split'] == 'night'
        self.bars = chart['kind'] == 'bar'
        self.cumulative = chart.get('cumulative', False)
        title = f"{chart['title']} · {metric}" if chart.get('title') else metric
        if self.cumulative:
            title += ' · натрупване за показаните нощи'
        super().__init__(dict(label=title, chartType=chart['kind'], xLabel=split,
                             series=[dict(name=metric, color=chart.get('color', '#70bfff'))]))
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumHeight(190)
        self.reset_view()

    def reset_view(self):
        self._show(0, len(self.rows))

    def _show(self, start, size):
        self.start = max(0, min(start, len(self.rows) - size))
        self.visible = self.rows[self.start:self.start + size]
        self.index = None
        self.e['series'][0]['points'] = [
            dict(x=i, y=r['plot'], label=' ') for i, r in enumerate(self.visible)]
        end = self.start + size
        caption = self.split_label
        if size:
            if self.total > len(self.rows):
                subset = 'последни' if self.by_night else 'водещи'
                caption += f' · {subset} {len(self.rows)} от {self.total}'
            if size < len(self.rows):
                caption += f' · {self.start+1}–{end} от {len(self.rows)}'
        self.e['xLabel'] = caption
        self.update()

    def zoom(self, closer, fraction=.5):
        n = len(self.visible)
        size = min(len(self.rows), max(2, (n+1)//2 if closer else n*2))
        self._show(self.start + round((n-size)*fraction), size)

    def wheelEvent(self, event):
        plot = self.plot_rect()
        if event.modifiers() & Qt.ControlModifier and plot.contains(event.position()):
            self.zoom(event.angleDelta().y() > 0, (event.position().x()-plot.left())/plot.width())
            event.accept()
        else:
            event.ignore()

    def _at(self, pos):
        plot = self.plot_rect()
        if self.visible and plot.width() > 0 and plot.contains(pos):
            ratio = (pos.x()-plot.left())/plot.width()
            n = len(self.visible)
            return min(n-1, int(ratio*n)) if self.bars else round(ratio*(n-1))

    def _highlight(self, i, pos):
        self.index = i
        self.update()
        if i is None:
            QToolTip.hideText()
            return
        r = self.visible[i]
        value = f"{r['plot']:.9g}".replace('.', ',')
        hint = 'Файлове само за тази нощ' if self.cumulative else 'Покажи файловете'
        QToolTip.showText(pos, f"<b>{escape(r['label'])}</b><br>{self.metric_label} · {value}"
                         f"<br>В избора · {r['count']} файла · {r['seconds']} s<br>Клик или Enter · {hint}", self)

    def mouseMoveEvent(self, event):
        self._highlight(self._at(event.position()), event.globalPosition().toPoint())

    def leaveEvent(self, event):
        self._highlight(None, None)

    def mousePressEvent(self, event):
        i = self._at(event.position())
        if event.button() == Qt.LeftButton and i is not None:
            self.selected.emit(self.visible[i]['key'])

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key_Left, Qt.Key_Right) and self.visible:
            step = 1 if key == Qt.Key_Right else -1
            i = self.index + step if self.index is not None else 0
            if not 0 <= i < len(self.visible):
                self._show(self.start + step, len(self.visible))
                i = max(0, min(i, len(self.visible)-1))
            self._highlight(i, self.mapToGlobal(self.rect().center()))
        elif key in (Qt.Key_Enter, Qt.Key_Return) and self.index is not None:
            self.selected.emit(self.visible[self.index]['key'])
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        n, plot = len(self.visible), self.plot_rect()
        if not n or plot.width() < 1:
            return
        p = QPainter(self)
        step = plot.width() / (n if self.bars else max(1, n-1))
        stride = max(1, int(86/step)+1)
        width = min(110, step*stride, plot.width())
        for i, row in enumerate(self.visible):
            x = plot.left() + step*(i + (.5 if self.bars else 0))
            if i == self.index:
                p.setPen(QColor('#eeeeee'))
                p.drawLine(round(x), round(plot.top()), round(x), round(plot.bottom()))
            if i % stride == 0:
                left = max(0, min(self.width()-width, x-width/2))
                p.setPen(QColor('#bdbdbd'))
                label = p.fontMetrics().elidedText(row['label'], Qt.ElideRight, int(width)-2)
                p.drawText(QRectF(left, plot.bottom()+2, width, 15), Qt.AlignCenter, label)
        p.end()

    def image(self, copy=False):
        self.index = None
        self.update()
        pixmap = self.grab()
        if copy:
            QApplication.clipboard().setPixmap(pixmap)
            return
        path, _ = QFileDialog.getSaveFileName(self, 'Изнеси изгледа', 'chart.png', 'PNG (*.png)')
        if path:
            out = QSaveFile(path)
            if not (out.open(QIODevice.WriteOnly) and pixmap.save(out, 'PNG') and out.commit()):
                QMessageBox.warning(self, 'Грешка при запис', out.errorString())
