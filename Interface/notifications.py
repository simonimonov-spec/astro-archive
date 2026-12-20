"""Център за текущата сесия. Само Qt нишката показва известия от Windows."""
from datetime import datetime
from PySide6.QtCore import QSettings, QTimer, Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QLabel, QListWidget,
    QPushButton, QStyle, QSystemTrayIcon, QToolButton, QVBoxLayout)


class Notifications(QDialog):
    def __init__(self, window, events):
        super().__init__(window)
        self.main, self.events = window, events
        self.setWindowTitle('Известия')
        self.resize(540, 410)
        self.button = QToolButton(window)
        self.button.setObjectName('flat')
        self.button.clicked.connect(self.open_center)
        self.settings = QSettings(QSettings.IniFormat,QSettings.UserScope,'AstroArchive','Beta2')
        self.tray = None
        self.last_id = 0
        self.rows = []
        self.pending = set()
        self.delivery = QTimer(self,interval=1500,singleShot=True,timeout=self.deliver)
        layout = QVBoxLayout(self)
        self.filter = QComboBox()
        self.filter.addItems(['Всички за тази сесия','Непрочетени','Грешки и предупреждения'])
        self.filter.currentIndexChanged.connect(self.render)
        layout.addWidget(self.filter)
        self.listing = QListWidget()
        self.listing.setWordWrap(True)
        self.listing.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.listing.setSpacing(4)
        layout.addWidget(self.listing)
        self.empty = QLabel('Няма известия')
        layout.addWidget(self.empty)
        actions = QHBoxLayout()
        self.read = QPushButton('Прочети всички')
        self.read.clicked.connect(lambda: self.acknowledge(False))
        self.clear = QPushButton('Изчисти всички')
        self.clear.clicked.connect(lambda: self.acknowledge(True))
        actions.addWidget(self.read)
        actions.addWidget(self.clear)
        layout.addLayout(actions)
        layout.addWidget(QLabel('Windows, когато програмата е на заден план'))
        self.mode = QComboBox()
        self.mode.addItems(['Изключени','Само важни','Всички'])
        saved = str(self.settings.value('windowsNotifications','1'))
        self.mode.setCurrentIndex(int(saved) if saved in ('0','1','2') else 1)
        self.mode.currentIndexChanged.connect(self.set_mode)
        layout.addWidget(self.mode)
        self.refresh(initial=True)

    def set_mode(self, index):
        self.settings.setValue('windowsNotifications',index)
        self.pending.clear()
        self.delivery.stop()
        if not index and self.tray:
            self.tray.hide()

    def open_center(self):
        if self.main.isMinimized():
            self.main.showNormal()
        self.main.raise_()
        self.main.activateWindow()
        self.refresh()
        self.show()
        self.raise_()
        self.activateWindow()

    def acknowledge(self, clear):
        self.events.acknowledge(self.last_id,clear)
        self.refresh()

    def refresh(self, initial=False):
        self.rows = self.events.notices()
        unread = [r for r in self.rows if not r['read']]
        self.button.setText(f'Известия ({len(unread)})' if unread else 'Известия')
        self.button.setToolTip(unread[-1]['title'] if unread else 'Център за известия')
        self.pending.intersection_update(r['id'] for r in unread)
        mode = self.mode.currentIndex()
        if not initial and mode and not self.main.isActiveWindow() and not self.isActiveWindow():
            for row in unread:
                if row['id'] > self.last_id and (mode==2 or row['level'] in ('error','warning')
                                                 or row['name']=='python.task.finished'):
                    self.pending.add(row['id'])
            if self.pending and not self.delivery.isActive():
                self.delivery.start()
        if self.rows:
            self.last_id = self.rows[-1]['id']
        self.read.setEnabled(bool(unread))
        self.clear.setEnabled(bool(self.rows))
        if self.isVisible():
            self.render()

    def showEvent(self, event):
        self.render()
        super().showEvent(event)

    def render(self):
        self.listing.clear()
        selection = self.filter.currentIndex()
        for row in reversed(self.rows):
            if selection==1 and row['read']:
                continue
            if selection==2 and row['level'] not in ('error','warning'):
                continue
            stamp = datetime.fromtimestamp(row['time']/1000).strftime('%H:%M:%S')
            mark = '' if row['read'] else '● '
            count = f" ×{row['count']}" if row['count']>1 else ''
            self.listing.addItem(f"{mark}{stamp}  {row['title']}{count}\n{row['body']}")
        self.empty.setVisible(not self.listing.count())

    def deliver(self):
        items = [r for r in self.rows if r['id'] in self.pending]
        self.pending.clear()
        if not items or self.main.isActiveWindow() or self.isActiveWindow():
            return
        if not QSystemTrayIcon.isSystemTrayAvailable() or not QSystemTrayIcon.supportsMessages():
            return
        if self.tray is None:
            icon = self.main.windowIcon()
            if icon.isNull():
                icon = self.style().standardIcon(QStyle.SP_MessageBoxInformation)
            self.tray = QSystemTrayIcon(icon,self)
            self.tray.setToolTip('Astro Archive')
            self.tray.messageClicked.connect(self.open_center)
            self.tray.activated.connect(lambda reason: self.open_center()
                if reason==QSystemTrayIcon.Trigger else None)
        self.tray.show()
        urgent = any(r['level'] in ('warning','error') for r in items)
        icon = QSystemTrayIcon.Warning if urgent else QSystemTrayIcon.Information
        # На заключен екран не извеждаме пътища, имена на обекти или текст от план.
        summary = items[0]['title'] if len(items)==1 else f'Нови известия: {len(items)}'
        self.tray.showMessage('Astro Archive',summary,icon,5000)
