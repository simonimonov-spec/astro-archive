"""The path of the open folder as buttons, one for every folder above it."""
from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QSizePolicy, QToolButton, QWidget
from Interface import icons, theme


class Path(QWidget):
    """What does not fit from the left is behind the first button, „…“. go(archive, relative) opens a folder."""
    def __init__(self, go):
        super().__init__()
        self.go, self.parts = go, []
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)  # never pushes the search box away
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(4, 0, 0, 0)
        self.lay.setSpacing(0)

    def show_path(self, parts):
        """parts: [(name, archive, relative)], the open folder last."""
        self.parts = parts
        self._fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        while self.lay.count():
            widget = self.lay.takeAt(0).widget()
            if widget:
                widget.hide()
                widget.deleteLater()
        wide = [self.fontMetrics().horizontalAdvance(name) + 12 for name, *_ in self.parts]
        first, room = 0, self.width() - 6
        while first < len(wide) - 1 and sum(wide[first:]) + 14 * (len(wide) - first - 1) + 36 * bool(first) > room:
            first += 1
        if first:
            menu = QMenu(self)
            for name, archive, relative in self.parts[:first]:
                menu.addAction(name.replace('&', '&&'), lambda a=archive, r=relative: self.go(a, r))
            self._add('…', 'Папките отгоре', last=False).setMenu(menu)
        for at, (name, archive, relative) in enumerate(self.parts[first:], first):
            last = at == len(self.parts) - 1
            left = room - 36 * bool(first)
            b = self._add(self.fontMetrics().elidedText(name, Qt.ElideMiddle, left - 12) if last and wide[at] > left else name, '' if last else 'Отвори папката', last)
            b.clicked.connect(lambda _, a=archive, r=relative: self.go(a, r))
        self.lay.addStretch(1)

    def _add(self, text, tip, last):
        b = QToolButton(self, focusPolicy=Qt.TabFocus, popupMode=QToolButton.InstantPopup)
        b.setText(text.replace('&', '&&'))
        b.setToolTip(tip or text)
        b.setStyleSheet(f"QToolButton{{background:transparent;border:none;padding:3px 5px;border-radius:5px;color:{'#ffffff' if last else '#a9a9a9'}}}"
                        'QToolButton:hover{background:#343434} QToolButton:focus{border:1px solid ' + theme.ACCENT + ';padding:2px 4px} QToolButton::menu-indicator{image:none}')
        self.lay.addWidget(b)  # the layout shows it a moment later; show() here would resize this row while it is being made
        if not last:
            self.lay.addWidget(QLabel(pixmap=icons.glyph('right', '#6f6f6f', 14).pixmap(QSize(14, 14))))
        return b
