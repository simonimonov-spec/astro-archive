"""Files whose names are taken in the folder they go to: leave them out, keep both, or replace."""
from __future__ import annotations
import datetime as dt
from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout

CHOICES = [('skip', 'Пропусни'), ('both', 'Запази и двата'), ('replace', 'Замени')]


class ConflictDialog(QDialog):
    """An identical file is left out unless the user says otherwise; a different one keeps both."""
    def __init__(self, parent, conflicts, folder):
        super().__init__(parent)
        from Interface.archive_panel import size_text
        self.conflicts, self.kinds = conflicts, [0 if c['same'] else 1 for c in conflicts]
        self.setWindowTitle('Еднакви имена')
        self.resize(720, 340)
        same = sum(c['same'] for c in conflicts)
        title = QLabel(f'В „{folder}“ вече има файлове с тези имена: {len(conflicts)}')
        title.setObjectName('title')
        note = QLabel(f'Напълно еднакви: {same}. Те се пропускат, за да няма излишни копия.' if same else 'Имената съвпадат, но съдържанието е различно.')
        note.setObjectName('muted')
        self.table = table = QTreeWidget()
        table.setRootIsDecorated(False)
        table.setUniformRowHeights(True)  # those without a box yet too
        table.setSelectionMode(QTreeWidget.NoSelection)
        table.setHeaderLabels(['Име', 'В папката', 'Новият', 'Съдържание', 'Какво да направя'])
        def about(file):
            try:
                stamp = dt.datetime.fromtimestamp(file['mtime'] / 1e9).strftime('%d.%m.%Y %H:%M')
            except (OSError, OverflowError, ValueError):
                stamp = '—'
            return f"{size_text(file['size'])} · {stamp}"
        table.addTopLevelItems([QTreeWidgetItem([c['name'], about(c['old']), about(c['new']),
                                 'еднакво' if c['same'] else 'различно']) for c in conflicts])
        table.verticalScrollBar().valueChanged.connect(self._boxes)
        table.verticalScrollBar().rangeChanged.connect(self._boxes)  # the window became larger
        for column, width in enumerate((180, 145, 145, 95)):
            table.setColumnWidth(column, width)
        every = QHBoxLayout()
        every.addWidget(QLabel('За всички:'))
        for i, (_, label) in enumerate(CHOICES):
            button = QPushButton(label)
            button.clicked.connect(lambda _=False, i=i: self._all(i))
            every.addWidget(button)
        every.addStretch(1)
        buttons = QDialogButtonBox()
        go = QPushButton('Продължи')
        go.setObjectName('accent')
        buttons.addButton(go, QDialogButtonBox.AcceptRole)
        buttons.addButton(QPushButton('Отказ'), QDialogButtonBox.RejectRole)
        go.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        every.addWidget(buttons)
        hint = QLabel('Замененият файл отива в кошчето. Връща се с Ctrl+Z.')
        hint.setObjectName('muted')
        lay = QVBoxLayout(self)
        for part in (title, note, table, hint):
            lay.addWidget(part)
        lay.addLayout(every)

    def showEvent(self, event):
        super().showEvent(event)
        self._boxes()

    def _boxes(self, *_):
        """Only the rows in sight have a box: thousands of them would take seconds."""
        first = self.table.indexAt(self.table.viewport().rect().topLeft()).row()
        if first < 0:
            return
        bottom = self.table.viewport().height()
        for i in range(first, len(self.kinds)):
            item = self.table.topLevelItem(i)
            if self.table.visualItemRect(item).top() >= bottom:
                break
            if not self.table.itemWidget(item, 4):
                box = QComboBox()
                box.addItems([label for _, label in CHOICES])
                box.setCurrentIndex(self.kinds[i])
                box.currentIndexChanged.connect(lambda kind, i=i: self.kinds.__setitem__(i, kind))
                self.table.setItemWidget(item, 4, box)

    def _all(self, kind):
        self.kinds = [kind] * len(self.kinds)
        for box in self.table.findChildren(QComboBox):
            box.setCurrentIndex(kind)

    def choices(self):
        return {c['source']: CHOICES[kind][0] for c, kind in zip(self.conflicts, self.kinds)}


def ask(parent, conflicts, folder):
    """{source: 'skip' | 'both' | 'replace'}, or None when the user stops."""
    dialog = ConflictDialog(parent, conflicts, folder)
    try:
        return dialog.choices() if dialog.exec() else None
    finally:
        dialog.deleteLater()
