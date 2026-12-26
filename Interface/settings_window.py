"""The settings (chosen variant 1): a window of its own, outside the work area, with the sections
listed on the left and the chosen one on the right. "Запази" keeps the changes, "Отказ" drops them,
"По подразбиране" puts the open section back to its defaults.

It keeps the settings of Beta 1.4:
- Облик: theme (night sky, violet nebula, day, red observing mode with the pictures tinted red too,
  own colours), work area background (theme, colour or picture), smooth animations;
- Архиви и папки: the archives (change folder, remove, new), the database folder, asking about
  pasted files that do not match the folder, telescope names;
- Памет и работа: worker threads and the memory limit;
- Изглед: the columns of the archive list and the quality tool's extended measures;
- Плъгини: on/off with their permissions, problems, the plugins folder;
- Език: Bulgarian or English;
- За програмата: version and new versions, restart, archive check, logs.
Plugin switches, the database folder and the archive check act at once, as in Beta 1.4.
"""
from __future__ import annotations
import copy, os
from pathlib import Path
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QColorDialog, QComboBox, QDialog, QFileDialog, QFormLayout,
                               QFrame, QGridLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QListWidget, QMessageBox, QPushButton,
                               QRadioButton, QScrollArea, QSpinBox, QStackedWidget, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)
from Backend.Foundation.branding import APP_NAME, APP_VERSION
from Interface import translate
from Interface.archive_panel import COLUMNS
from Interface.worker import background
from Core.native import user_profile

SECTIONS = [('look', 'Облик'), ('archives', 'Архиви и папки'), ('protection', 'Защита на данните'), ('memory', 'Памет и работа'), ('view', 'Изглед'),
            ('plugins', 'Плъгини'), ('language', 'Език'), ('users', 'Профили'), ('about', 'За програмата')]
THEMES = [('builtin.night', 'Нощно небе'), ('builtin.violet', 'Виолетова мъглявина'), ('builtin.day', 'Дневен режим'),
          ('builtin.red', 'Червен режим за наблюдение'), ('builtin.custom', 'Свои цветове')]
CUSTOM = [('background', 'Фон'), ('surface', 'Панели'), ('text', 'Текст'), ('muted', 'Бледен текст'), ('accent', 'Акцент'), ('border', 'Линии')]
DEFAULT_PREFERENCES = dict(themeId='builtin.night', customColors={}, redImageTint=False, backgroundMode='theme', backgroundColor='#0c111a', animations=True)


def note(text):
    label = QLabel(text)
    label.setObjectName('muted')
    label.setWordWrap(True)
    return label


def heading(text):
    label = QLabel(text)
    label.setStyleSheet('font-weight:600;color:#d6d6d6;margin-top:6px')
    return label


class ColourButton(QPushButton):
    """A small button showing a colour; a click picks another one."""
    changed = Signal(str)

    def __init__(self, colour):
        super().__init__()
        self.setProperty('noTheme', True)  # the swatch shows the colour itself in every theme
        self.setFixedSize(46, 22)
        self.set(colour)
        self.clicked.connect(self._pick)

    def set(self, colour):
        self.colour = colour
        self.setStyleSheet(f'background:{colour};border:1px solid #555;border-radius:4px')
        self.setToolTip(colour)

    def _pick(self):
        chosen = QColorDialog.getColor(QColor(self.colour), self, 'Избери цвят')
        if chosen.isValid():
            self.set(chosen.name())
            self.changed.emit(chosen.name())


class SettingsWindow(QDialog):
    saved = Signal()
    restart_requested = Signal()

    def __init__(self, app, archive_panel=None, parent=None):
        super().__init__(parent)
        self.app, self.archive_panel = app, archive_panel
        self.setWindowTitle('Настройки')
        self.setWindowFlags(Qt.Window)  # a window of its own, not in the work area
        self.setObjectName('settings')
        self.setStyleSheet('QDialog#settings, QWidget#settingspage, QScrollArea, QScrollArea > QWidget > QWidget {background:#1e1e1e}')
        self.resize(780, 540)
        v = app.settings.value
        self.preferences = copy.deepcopy(v['preferences'])
        self.archives = copy.deepcopy(v['archives'])
        self.aliases = dict(v.get('aliases') or {})
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        body = QHBoxLayout()
        body.setSpacing(0)
        self.list = QListWidget()
        self.list.setObjectName('settingsnav')
        self.list.setFixedWidth(180)
        self.list.setStyleSheet('QListWidget#settingsnav{background:#232323;border:none;border-right:1px solid #333;padding-top:6px}'
                                'QListWidget#settingsnav::item{padding:7px 12px}'
                                'QListWidget#settingsnav::item:selected{background:#2f4a6b;border-left:2px solid #3584e4;color:white}')
        self.pages = QStackedWidget()
        self.builders = {}
        for key, label in SECTIONS:
            self.list.addItem(label)
            page = QWidget()
            page.setObjectName('settingspage')
            page.setAttribute(Qt.WA_StyledBackground)
            page_lay = QVBoxLayout(page)
            page_lay.setContentsMargins(18, 12, 18, 12)
            page_lay.setSpacing(6)
            getattr(self, '_' + key)(page_lay)
            page_lay.addStretch(1)
            scroll = QScrollArea()
            scroll.setWidget(page)
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)  # long paths are shortened, never pushed sideways
            self.pages.addWidget(scroll)
        body.addWidget(self.list)
        body.addWidget(self.pages, 1)
        lay.addLayout(body, 1)
        bottom = QHBoxLayout()
        bottom.setContentsMargins(12, 8, 12, 10)
        self.b_default = QPushButton('По подразбиране')
        self.b_default.setToolTip('Връща отворения раздел към началните стойности')
        self.b_cancel, self.b_save = QPushButton('Отказ'), QPushButton('Запази')
        self.b_save.setObjectName('accent')
        bottom.addWidget(self.b_default)
        bottom.addStretch(1)
        bottom.addWidget(self.b_cancel)
        bottom.addWidget(self.b_save)
        line = QFrame()
        line.setObjectName('divider')
        line.setFixedHeight(1)
        lay.addWidget(line)
        lay.addLayout(bottom)
        self.list.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.list.currentRowChanged.connect(lambda row: self.b_default.setEnabled(SECTIONS[row][0] in ('look', 'memory', 'view', 'language')))
        self.b_default.clicked.connect(self.defaults)
        self.b_cancel.clicked.connect(self.reject)
        self.b_save.clicked.connect(self.save)
        self.show_section('look')

    def show_section(self, key):
        keys = [k for k, _ in SECTIONS]
        row = keys.index(key) if key in keys else 0
        self.list.setCurrentRow(row)
        self.pages.setCurrentIndex(row)  # also back from a plugin's own page

    # Облик ----------------------------------------------------------------------------
    def _look(self, lay):
        lay.addWidget(heading('Тема'))
        self.themes = QButtonGroup(self)
        for i, (ident, label) in enumerate(THEMES):
            r = QRadioButton(label)
            r.setProperty('theme', ident)
            self.themes.addButton(r, i)
            lay.addWidget(r)
        self.red_tint = QCheckBox('Оцветявай и снимките в червено')
        self.red_tint.setToolTip('Пази нощното зрение: снимките също се показват в червено')
        lay.addWidget(self.red_tint)
        self.custom_box = QWidget()
        grid = QGridLayout(self.custom_box)
        grid.setContentsMargins(20, 0, 0, 0)
        self.colour_buttons = {}
        for i, (key, label) in enumerate(CUSTOM):
            button = ColourButton('#000000')
            button.changed.connect(lambda value, k=key: self.preferences.setdefault('customColors', {}).__setitem__(k, value))
            self.colour_buttons[key] = button
            grid.addWidget(QLabel(label), i // 2, (i % 2) * 2)
            grid.addWidget(button, i // 2, (i % 2) * 2 + 1)
        grid.setColumnStretch(4, 1)  # the colours stay together on the left
        grid.setHorizontalSpacing(10)
        lay.addWidget(self.custom_box)
        lay.addWidget(heading('Фон на работното поле'))
        row = QHBoxLayout()
        self.background = QComboBox()
        for key, label in (('theme', 'Фон от темата'), ('color', 'Собствен цвят'), ('image', 'Собствена снимка')):
            self.background.addItem(label, key)
        self.background_colour = ColourButton('#0c111a')
        self.background_colour.changed.connect(lambda value: self.preferences.__setitem__('backgroundColor', value))
        self.b_image = QPushButton('Избери снимка…')
        self.b_image.clicked.connect(self._image)
        self.image_name = note('')
        for w in (self.background, self.background_colour, self.b_image):
            row.addWidget(w)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(self.image_name)
        self.image_note = note('PNG или JPEG; пази се копие до 3840 px.')
        lay.addWidget(self.image_note)
        lay.addWidget(heading('Движение'))
        self.animations = QCheckBox('Плавни анимации')
        lay.addWidget(self.animations)
        lay.addWidget(note('Без мигащи или пулсиращи светлини. Темата се прилага при „Запази“.'))
        self.themes.idToggled.connect(lambda i, on: on and self._theme(THEMES[i][0]))
        self.red_tint.toggled.connect(lambda on: self.preferences.__setitem__('redImageTint', on))
        self.background.currentIndexChanged.connect(lambda *_: self._background(self.background.currentData()))
        self.animations.toggled.connect(lambda on: self.preferences.__setitem__('animations', on))
        self._fill_look()

    def _fill_look(self):
        p = self.preferences
        ids = [t for t, _ in THEMES]
        self.themes.button(ids.index(p.get('themeId')) if p.get('themeId') in ids else 0).setChecked(True)
        self.red_tint.setChecked(bool(p.get('redImageTint')))
        from Core.appearance import NIGHT
        for key, button in self.colour_buttons.items():
            button.set((p.get('customColors') or {}).get(key) or NIGHT[key])
        self.background.setCurrentIndex(max(0, self.background.findData(p.get('backgroundMode', 'theme'))))
        self.background_colour.set(p.get('backgroundColor') or '#0c111a')
        self.animations.setChecked(p.get('animations', True) is not False)
        self._theme(p.get('themeId', 'builtin.night'))
        self._background(p.get('backgroundMode', 'theme'))

    def _theme(self, ident):
        self.preferences['themeId'] = ident
        self.red_tint.setVisible(ident == 'builtin.red')
        self.custom_box.setVisible(ident == 'builtin.custom')

    def _background(self, mode):
        self.preferences['backgroundMode'] = mode
        self.background_colour.setVisible(mode == 'color')
        self.b_image.setVisible(mode == 'image')
        has = bool(self.app.settings.value.get('backgroundDataUrl'))
        self.image_name.setVisible(mode == 'image')
        self.image_note.setVisible(mode == 'image')
        self.image_name.setText('Избрана е снимка.' if has else 'Още няма избрана снимка.')

    def _image(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Избери фон', '', 'Изображения (*.png *.jpg *.jpeg)')
        if not path:
            return
        import base64, io
        from PIL import Image
        try:
            with Image.open(path) as image:
                image = image.convert('RGB')
                image.thumbnail((3840, 2160))
                out = io.BytesIO()
                image.save(out, 'JPEG', quality=88)
        except Exception as error:
            QMessageBox.warning(self, 'Фон', f'Снимката не се прочете: {error}')
            return
        self.pending_image = 'data:image/jpeg;base64,' + base64.b64encode(out.getvalue()).decode()
        self.image_name.setText(f'Избрана: {Path(path).name}')

    # Архиви и папки -------------------------------------------------------------------
    def _archives(self, lay):
        lay.addWidget(heading('Архиви'))
        self.archive_rows = QVBoxLayout()
        lay.addLayout(self.archive_rows)
        b_new = QPushButton('+ Нов архив…')
        b_new.clicked.connect(self._new_archive)
        lay.addWidget(b_new, 0, Qt.AlignLeft)
        lay.addWidget(note('Подробната структура на всеки архив се избира при създаването му.'))
        lay.addWidget(heading('Място на базата данни'))
        self.data_folder = note('')
        lay.addWidget(self.data_folder)
        row = QHBoxLayout()
        b_move, b_back = QPushButton('Смени…'), QPushButton('Върни по подразбиране')
        b_move.clicked.connect(lambda: self._data('data.location.choose'))
        b_back.clicked.connect(lambda: self._data('data.location.default'))
        row.addWidget(b_move)
        row.addWidget(b_back)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(note('При нормално затваряне базата се копира и проверява. Старата папка се запазва. Връщането по подразбиране изисква свободна папка за базата.'))
        lay.addWidget(heading('Поставяне'))
        self.paste_ask = QCheckBox('Питай, когато поставените файлове не съвпадат с папката')
        lay.addWidget(self.paste_ask)
        lay.addWidget(heading('Имена на телескопите'))
        lay.addWidget(note('Име от хедъра → името, което да показва архивът.'))
        self.alias_table = QTableWidget(0, 2)
        self.alias_table.setHorizontalHeaderLabels(['От хедъра', 'Показвай като'])
        self.alias_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.alias_table.verticalHeader().hide()
        self.alias_table.setMinimumHeight(110)
        lay.addWidget(self.alias_table)
        row = QHBoxLayout()
        b_add, b_remove = QPushButton('+ Ред'), QPushButton('Махни реда')
        b_add.clicked.connect(lambda: self.alias_table.insertRow(self.alias_table.rowCount()))
        b_remove.clicked.connect(lambda: self.alias_table.removeRow(self.alias_table.currentRow()) if self.alias_table.currentRow() >= 0 else None)
        row.addWidget(b_add)
        row.addWidget(b_remove)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(heading('Мрежови пътища на телескопи'))
        lay.addWidget(note(r'По един на ред, например \\seestar.local\EMMC Images. Когато пътят стане достъпен, програмата предлага внасяне.'))
        from PySide6.QtWidgets import QPlainTextEdit
        self.shares = QPlainTextEdit('\n'.join(self.app.settings.value.get('telescopeShares') or []))
        self.shares.setMaximumHeight(70)
        lay.addWidget(self.shares)
        lay.addWidget(heading('Профил на астронома'))
        lay.addWidget(note('Определя кои файлове се внасят и какво се показва. Може няколко.'))
        self.profiles = {}
        try:
            described = self.app.astronomer_profiles()
        except Exception:
            described = dict(active=[], profiles=[])
        for item in described['profiles']:
            box = QCheckBox(item['name'])
            box.setChecked(item['id'] in described['active'])
            box.setToolTip(item.get('description', ''))
            self.profiles[item['id']] = box
            lay.addWidget(box)
        self._fill_archives()

    def _fill_archives(self):
        while self.archive_rows.count():
            item = self.archive_rows.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for archive in self.archives:
            if archive.get('hidden') or archive.get('ownerPlugin'):
                continue
            line = QWidget()
            row = QHBoxLayout(line)
            row.setContentsMargins(0, 0, 0, 0)
            text = QLabel()
            path = archive.get('path') or 'без папка'
            text.setText(archive['name'] + '\n' + text.fontMetrics().elidedText(path, Qt.ElideMiddle, 330))
            text.setToolTip(path)
            from PySide6.QtWidgets import QSizePolicy
            text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            change, remove = QPushButton('Смени папката…'), QPushButton('Премахни')
            change.clicked.connect(lambda _=False, a=archive: self._change_folder(a))
            remove.clicked.connect(lambda _=False, a=archive: self._remove_archive(a))
            row.addWidget(text, 1)
            row.addWidget(change)
            row.addWidget(remove)
            self.archive_rows.addWidget(line)
        try:
            data = self.app.call('data.location.get', {})
            self.data_folder.setText(data['folder'] + (f"\nПри следващо стартиране: {data['pending']}" if data.get('pending') else '') + ('\n' + data['lastError'] if data.get('lastError') else ''))
        except Exception as error:
            self.data_folder.setText(str(error))
        try:
            self.paste_ask.setChecked(self.app.call('archive.paste.setting', {})['ask'] is not False)
        except Exception:
            self.paste_ask.setChecked(True)
        self.alias_table.setRowCount(0)
        for key, value in sorted(self.aliases.items()):
            r = self.alias_table.rowCount()
            self.alias_table.insertRow(r)
            self.alias_table.setItem(r, 0, QTableWidgetItem(key))
            self.alias_table.setItem(r, 1, QTableWidgetItem(value))

    def _change_folder(self, archive):
        folder = QFileDialog.getExistingDirectory(self, f"Папка за „{archive['name']}“", archive.get('path') or '')
        if folder:
            archive['path'] = folder
            self._fill_archives()

    def _remove_archive(self, archive):
        if QMessageBox.question(self, 'Премахни архив', f"Да се махне ли „{archive['name']}“ от програмата?\n"
                                "Файловете остават в папката си.") == QMessageBox.Yes:
            self.archives = [a for a in self.archives if a is not archive]
            self._fill_archives()

    def _new_archive(self):
        if self.archive_panel is not None:
            self.archive_panel.create_archive()
            self.archives = copy.deepcopy(self.app.settings.value['archives'])
            self._fill_archives()

    def _data(self, method):
        try:
            result = self.app.call(method, {})
        except Exception as error:
            QMessageBox.warning(self, 'База данни', str(error))
            return
        if not (result or {}).get('cancelled'):
            self._fill_archives()

    def _aliases(self):
        out = {}
        for r in range(self.alias_table.rowCount()):
            key, value = self.alias_table.item(r, 0), self.alias_table.item(r, 1)
            key, value = (key.text().strip() if key else ''), (value.text().strip() if value else '')
            if key and value:
                out[key] = value
        return out

    # Памет и работа -------------------------------------------------------------------
    def _protection(self, lay):
        from Interface.protection import ProtectionPanel
        self.protection = ProtectionPanel(self.app.protection)
        lay.addWidget(self.protection)

    def _memory(self, lay):
        v = self.app.settings.value
        form = QFormLayout()
        self.workers = QSpinBox()
        self.workers.setRange(1, os.cpu_count() or 1)
        self.workers.setValue(int(v.get('workers', 1)))
        self.memory = QSpinBox()
        self.memory.setRange(128, 65536)
        self.memory.setSingleStep(256)
        self.memory.setSuffix(' MB')
        self.memory.setValue(int(v.get('memoryMb', 1024)))
        for w in (self.workers, self.memory):
            w.setButtonSymbols(QSpinBox.NoButtons)
            w.setFixedWidth(110)
        form.addRow('Нишки за работа', self.workers)
        form.addRow('Памет за изображения', self.memory)
        lay.addLayout(form)
        lay.addWidget(note(f'Компютърът има {os.cpu_count() or 1} нишки. Повече нишки мерят по-бързо, но натоварват компютъра.'))
        lay.addWidget(note('Паметта е горната граница за отворени кадри, покритие и стакове. При голямо покритие програмата казва, ако не стига.'))

    # Изглед ---------------------------------------------------------------------------
    def _view(self, lay):
        custom = self.preferences.get('customization') or {}
        lay.addWidget(heading('Колони в архива'))
        lay.addWidget(note('„Име“ се вижда винаги.'))
        self.column_boxes = {}
        hidden = set(custom.get('hiddenColumns') or [])
        for key, label in COLUMNS[1:]:  # the name is always shown
            box = QCheckBox(label)
            box.setChecked(key not in hidden)
            self.column_boxes[key] = box
            lay.addWidget(box)
        lay.addWidget(heading('Качество на кадрите'))
        self.extended = QCheckBox('Разширени показатели в таблицата по подразбиране')
        self.extended.setChecked(bool(custom.get('qualityExtended')))
        lay.addWidget(self.extended)
        from Interface.plugin_ui import PluginForm, approved
        for p, c in approved(self.app, 'customization'):  # the plugins' own view settings (they save them themselves)
            lay.addWidget(heading(c.get('title') or p['name']))
            if c.get('description'):
                lay.addWidget(note(c['description']))
            form = PluginForm(self.app, p['id'], c['id'])
            form.render(c.get('elements', []))
            lay.addWidget(form)

    def _customization(self):
        return dict(self.preferences.get('customization') or {},
                    hiddenColumns=[k for k, box in self.column_boxes.items() if not box.isChecked()],
                    qualityExtended=self.extended.isChecked())

    # Плъгини --------------------------------------------------------------------------
    def _plugins(self, lay):
        lay.addWidget(note('Включването и изключването се запазва веднага. Всеки плъгин е в своя подпапка на Plugins.'))
        self.plugin_rows = QVBoxLayout()
        lay.addLayout(self.plugin_rows)
        row = QHBoxLayout()
        b_scan, b_folder, b_add = QPushButton('Провери папката'), QPushButton('Папка на плъгините'), QPushButton('Добави от папка…')
        b_scan.clicked.connect(self._scan_plugins)
        b_folder.clicked.connect(lambda: self._call('ui.plugins.folder'))
        b_add.clicked.connect(self._add_plugin)
        for b in (b_scan, b_folder, b_add):
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(heading('Каталог в GitHub'))
        lay.addWidget(note('Официалните плъгини: всеки пакет се проверява (SHA-256) преди инсталиране. '
                           'Обновяването се прилага при следващо пускане на програмата.'))
        self.b_catalog = QPushButton('Провери каталога и версиите')
        self.b_catalog.clicked.connect(self._refresh_catalog)
        lay.addWidget(self.b_catalog, 0, Qt.AlignLeft)
        self.catalog_note = note('')
        self.catalog_note.hide()
        lay.addWidget(self.catalog_note)
        self.catalog_rows = QVBoxLayout()
        lay.addLayout(self.catalog_rows)
        self._fill_plugins()
        self._fill_catalog()

    def _fill_plugins(self):
        while self.plugin_rows.count():
            item = self.plugin_rows.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        translate.learn(self.app.plugins.records.values())  # also of one that was just added
        plugins = self.app.plugins.list()
        if not plugins:
            self.plugin_rows.addWidget(note('Няма намерени плъгини.'))
        for p in plugins:
            box = QCheckBox(f"{p['name']}  ·  {p['version']}")
            box.setChecked(p['enabled'])
            box.setToolTip(p.get('description') or '')
            box.toggled.connect(lambda on, p=p, box=box: self._toggle_plugin(p, on, box))
            self.plugin_rows.addWidget(box)
            if p['enabled'] and p.get('uiAllowed'):  # its own settings pages
                for c in p['contributions']:
                    if c['slot'] == 'settings':
                        link = QPushButton(c.get('title') or 'Настройки')
                        link.setStyleSheet('text-align:left;margin-left:22px')
                        link.clicked.connect(lambda _=False, p=p, c=c: self.open_plugin_page(p['id'], c['id']))
                        self.plugin_rows.addWidget(link)
            if p.get('problem'):
                problem = note('! ' + str(p['problem']))
                problem.setStyleSheet('color:#e0b050')
                self.plugin_rows.addWidget(problem)
        for problem in getattr(self.app.plugins, 'problems', []) or []:
            self.plugin_rows.addWidget(note('! ' + str(problem.get('message') if isinstance(problem, dict) else problem)))

    def _toggle_plugin(self, plugin, on, box):
        if on:
            rights = '\n'.join('· ' + r['label'] for r in plugin.get('permissions', [])) or '· без допълнителни разрешения'
            if QMessageBox.question(self, 'Включи плъгин', f"„{plugin['name']}“ ще се изпълнява в програмата с тези разрешения:\n{rights}\n\nДа се включи ли?") != QMessageBox.Yes:
                box.blockSignals(True)
                box.setChecked(False)
                box.blockSignals(False)
                return
        try:
            listing = self.app.plugins.toggle(plugin['id'], on, confirmed=True)
            if on:  # the confirmation covers its interface too (its fields, tools and settings pages)
                revision = next(p['uiRevision'] for p in listing if p['id'] == plugin['id'])
                self.app.plugins.allow_ui(plugin['id'], revision, True)
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, self._fill_plugins)  # its settings pages appear or go
        except Exception as error:
            QMessageBox.warning(self, 'Плъгин', str(error))
            box.blockSignals(True)
            box.setChecked(not on)
            box.blockSignals(False)

    def open_plugin_page(self, plugin_id, contribution_id):
        """A plugin's own settings page, in place of the plugins list (← goes back)."""
        from Interface.plugin_ui import PluginForm, contribution, events, respond
        plugin, entry = contribution(self.app, plugin_id, contribution_id)
        page = QWidget()
        page.setObjectName('settingspage')
        page.setAttribute(Qt.WA_StyledBackground)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(18, 12, 18, 12)
        back = QPushButton('← Плъгини')
        back.clicked.connect(lambda: self.show_section('plugins'))
        lay.addWidget(back, 0, Qt.AlignLeft)
        lay.addWidget(heading(entry.get('title') or plugin['name']))
        if entry.get('description'):
            lay.addWidget(note(entry['description']))
        form = PluginForm(self.app, plugin_id, contribution_id)
        form.render(entry.get('elements', []))
        lay.addWidget(form)
        lay.addStretch(1)
        def changed(item):
            try:
                if item.get('name') == 'plugin.ui.changed' and item.get('plugin') == plugin_id and item.get('contribution') == contribution_id:
                    form.render(item.get('elements') or [])
            except RuntimeError:
                pass
        events(self.app).event.connect(changed)
        scroll = QScrollArea()
        scroll.setWidget(page)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        if getattr(self, 'plugin_page', None) is not None:
            self.pages.removeWidget(self.plugin_page)
            self.plugin_page.deleteLater()
        self.plugin_page = scroll
        self.pages.addWidget(scroll)
        self.pages.setCurrentWidget(scroll)
        if entry.get('activate'):
            try:
                respond(self, self.app, plugin_id, self.app.plugins.activate(plugin_id, contribution_id, {}), quiet=True)
            except Exception as error:
                lay.insertWidget(2, note(f'! {error}'))

    def _fill_catalog(self):
        while self.catalog_rows.count():
            item = self.catalog_rows.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        entries = self.app.downloads.list()
        if not entries:
            self.catalog_rows.addWidget(note('Списъкът още не е зареден. Натисни „Провери каталога и версиите“.'))
        for item in entries:
            line = QWidget()
            row = QHBoxLayout(line)
            row.setContentsMargins(0, 2, 0, 2)
            state = 'има обновяване' if item.get('updateAvailable') else 'инсталиран' if item.get('installed') else ''
            text = QLabel(f"{item.get('name', item['id'])}  ·  {item.get('version', '')}" + (f'  ·  {state}' if state else ''))
            text.setToolTip(item.get('description', ''))
            from PySide6.QtWidgets import QSizePolicy
            text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            row.addWidget(text, 1)
            if item.get('updateAvailable'):
                b = QPushButton('Обнови')
                b.setObjectName('accent')
                b.clicked.connect(lambda _=False, i=item: self._update_plugin(i))
                row.addWidget(b)
            if item.get('installed'):
                b = QPushButton('Премахни')
                b.clicked.connect(lambda _=False, i=item: self._remove_plugin(i))
            else:
                b = QPushButton('Инсталирай')
                b.clicked.connect(lambda _=False, i=item: self._install_plugin(i))
            row.addWidget(b)
            self.catalog_rows.addWidget(line)

    def _refresh_catalog(self):
        self.b_catalog.setEnabled(False)
        self.catalog_note.setText('Проверявам в GitHub…')
        self.catalog_note.show()
        def done(_):
            self.b_catalog.setEnabled(True)
            self.catalog_note.setText(self.app.downloads.problem or 'Списъкът е обновен.')
            self._fill_catalog()
        def failed(error):
            self.b_catalog.setEnabled(True)
            self.catalog_note.setText(str(error))
        background(self.app.downloads.refresh, done, failed)

    def _install_plugin(self, item):
        self.catalog_note.setText(f"Изтеглям „{item.get('name', item['id'])}“…")
        self.catalog_note.show()
        def done(_):
            self.catalog_note.setText(f"„{item.get('name', item['id'])}“ е инсталиран. Включи го от списъка горе.")
            self._fill_plugins()
            self._fill_catalog()
        background(lambda: self.app.downloads.install(item['id']), done, lambda e: self.catalog_note.setText(f'Не се инсталира: {e}'))

    def _update_plugin(self, item):
        """The new version is checked and set aside now, and replaces the old one at the next start."""
        self.catalog_note.setText(f"Изтеглям обновяването на „{item.get('name', item['id'])}“…")
        self.catalog_note.show()
        def work():
            with self.app.downloads.stage_update(item['id'], item['commit']) as staged:
                self.app.downloads.queue_update(item['id'], staged)
        def done(_):
            self.catalog_note.setText('Обновяването е готово и се прилага при следващо пускане.')
            if QMessageBox.question(self, 'Обновяване на плъгин', 'Обновяването се прилага при следващо пускане.\nДа се рестартира ли програмата сега?') == QMessageBox.Yes:
                self.restart(ask=False)
        background(work, done, lambda e: self.catalog_note.setText(f'Не се обнови: {e}'))

    def _remove_plugin(self, item):
        if QMessageBox.question(self, 'Премахни плъгин', f"Да се премахне ли „{item.get('name', item['id'])}“?\n"
                                "Папката му се мести настрана в данните на програмата (не се трие).") != QMessageBox.Yes:
            return
        try:
            self.app.plugins.remove(item['id'], confirmed=True)
        except Exception as error:
            QMessageBox.warning(self, 'Плъгин', str(error))
        self._fill_plugins()
        self._fill_catalog()

    def _add_plugin(self):
        folder = QFileDialog.getExistingDirectory(self, 'Папка на плъгин с plugin.json')
        if not folder:
            return
        try:
            self.app.plugins.install(folder)
        except Exception as error:
            QMessageBox.warning(self, 'Плъгин', str(error))
            return
        self._fill_plugins()
        self._fill_catalog()

    def _scan_plugins(self):
        try:
            self.app.plugins.scan()
        except Exception as error:
            QMessageBox.warning(self, 'Плъгини', str(error))
        self._fill_plugins()

    # Език -----------------------------------------------------------------------------
    def _language(self, lay):
        self.languages = QButtonGroup(self)
        for i, (ident, label) in enumerate((('bg', 'Български'), ('en', 'English'))):
            r = QRadioButton(label)
            r.setProperty('language', ident)
            from Interface.translate import chosen as language_of
            r.setChecked(language_of(self.preferences) == ident)
            self.languages.addButton(r, i)
            lay.addWidget(r)
        lay.addWidget(note('Езикът се сменя при следващото пускане на програмата.'))

    def language(self):
        return self.languages.checkedButton().property('language') if self.languages.checkedButton() else 'bg'

    def _users(self, lay):
        lay.addWidget(heading('Потребителски профили'))
        lay.addWidget(note('Всеки профил запомня облика, езика, колоните, показателите за качество и избора на астрономически профили.'))
        data = self.app.settings.value
        self.drafts = copy.deepcopy(data.get('userProfiles') or {})
        self.active_name = data.get('activeUserProfile') or 'Основен'
        if self.profiles:
            self.drafts[self.active_name] = self._snapshot()
        self.user_list = QComboBox()
        self._refresh_users()
        self.user_list.activated.connect(lambda _: self._switch_user(self.user_list.currentText()))
        lay.addWidget(self.user_list)
        for actions in [(('Нов от текущия…', 'new'), ('Преименувай…', 'rename'), ('Премахни', 'delete')),
                        (('Внеси…', 'import'), ('Изнеси…', 'export'))]:
            row = QHBoxLayout()
            for label, action in actions:
                button = QPushButton(label)
                button.clicked.connect(lambda _, key=action: self._user_action(key))
                row.addWidget(button)
            row.addStretch(1)
            lay.addLayout(row)
        lay.addWidget(note('Промените се прилагат със „Запази“. Износът записва текущата чернова веднага в нов файл.'))
        lay.addWidget(note('Архивите, плъгините, снимката за фон, паметта и нишките остават на този компютър.'))

    def _refresh_users(self):
        self.user_list.clear()
        self.user_list.addItems(list(self.drafts))
        self.user_list.setCurrentText(self.active_name)

    def _snapshot(self):
        chosen = [k for k, box in self.profiles.items() if box.isChecked()]
        if not chosen:
            raise ValueError('Избери поне един профил на астронома.')
        profile = {k: copy.deepcopy(self.preferences.get(k, v)) for k, v in DEFAULT_PREFERENCES.items()}
        profile.update(languageId=self.language(), astronomerProfiles=chosen,
                       hiddenColumns=[k for k, box in self.column_boxes.items() if not box.isChecked()],
                       qualityExtended=self.extended.isChecked())
        return profile

    def _switch_user(self, name):
        if name == self.active_name:
            return
        try:
            current = self._snapshot()
            target = self.drafts[name]
            user_profile(self.app.settings.core, 'check', target)
        except Exception as error:
            self.user_list.setCurrentText(self.active_name)
            QMessageBox.warning(self, 'Профили', str(error))
            return
        self.drafts[self.active_name] = current
        self.active_name = name
        self.preferences.update({k: copy.deepcopy(target[k]) for k in DEFAULT_PREFERENCES})
        self._fill_look()
        for button in self.languages.buttons():
            if button.property('language') == target['languageId']:
                button.setChecked(True)
        for key, box in self.column_boxes.items():
            box.setChecked(key not in target['hiddenColumns'])
        self.extended.setChecked(target['qualityExtended'])
        for key, box in self.profiles.items():
            box.setChecked(key in target['astronomerProfiles'])
        self._refresh_users()

    def _user_action(self, action):
        file_filter = 'Astro Archive (*.astroprofile)'
        try:
            current = self._snapshot()
            old = self.active_name
            if action == 'export':
                path, _ = QFileDialog.getSaveFileName(self, 'Изнеси в нов файл', 'profile.astroprofile', file_filter)
                if path:
                    if not path.lower().endswith('.astroprofile'):
                        path += '.astroprofile'
                    if Path(path).exists():
                        raise ValueError('Файлът съществува. Избери ново име.')
                    user_profile(self.app.settings.core, 'export', current, path)
                return
            if action == 'delete':
                if len(self.drafts) == 1:
                    raise ValueError('Необходим е поне един профил.')
                if QMessageBox.question(self, 'Профили', f'Да премахна ли „{old}“?', QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                    return
                self._switch_user(next(k for k in self.drafts if k != old))
                if self.active_name != old:
                    del self.drafts[old]
                    self._refresh_users()
                return
            suggested = old if action == 'rename' else ''
            if action == 'import':
                path, _ = QFileDialog.getOpenFileName(self, 'Внеси профил', '', file_filter)
                if not path:
                    return
                current = user_profile(self.app.settings.core, 'import', path=path)
                suggested = Path(path).stem
            name, ok = QInputDialog.getText(self, 'Профили', 'Име на профила', text=suggested)
            name = name.strip()
            if not ok or (action == 'rename' and name == old):
                return
            if not name or len(name) > 64:
                raise ValueError('Въведи име от 1 до 64 знака.')
            if any(k.casefold() == name.casefold() for k in self.drafts if action != 'rename' or k != old):
                raise ValueError('Вече има профил с това име.')
            self.drafts[name] = current
            if action == 'rename':
                del self.drafts[old]
                self.active_name = name
                self._refresh_users()
            else:
                self._switch_user(name)
        except Exception as error:
            QMessageBox.warning(self, 'Профили', str(error))

    # За програмата --------------------------------------------------------------------
    def _about(self, lay):
        title = QLabel(f'{APP_NAME} · {APP_VERSION}')
        title.setStyleSheet('font-size:12pt;font-weight:600')
        lay.addWidget(title)
        lay.addWidget(note(f'Данни: {self.app.store.folder}'))
        lay.addWidget(heading('Нова версия'))
        self.update_text = note('Не е проверявано.')
        b_check = QPushButton('Провери за нова версия')
        b_check.clicked.connect(self._check_update)
        lay.addWidget(b_check, 0, Qt.AlignLeft)
        lay.addWidget(self.update_text)
        lay.addWidget(heading('Програмата'))
        b_restart = QPushButton('Рестартирай програмата')
        b_restart.clicked.connect(lambda: self.restart())
        lay.addWidget(b_restart, 0, Qt.AlignLeft)
        lay.addWidget(note('Затваря и стартира отново цялата програма.'))
        lay.addWidget(heading('Проверка на архивите'))
        self.b_audit = QPushButton('Провери и обнови архивите')
        self.b_audit.clicked.connect(self._audit)
        lay.addWidget(self.b_audit, 0, Qt.AlignLeft)
        self.audit_text = note('Проверява видимите архиви, включително съдържанието по SHA-256. Липсващите контролни суми се отчитат отделно. Оригиналите не се променят.')
        lay.addWidget(self.audit_text)
        lay.addWidget(heading('Дневници'))
        b_logs = QPushButton('Отвори папката с дневниците')
        b_logs.clicked.connect(lambda: self._call('debug.logs.folder'))
        lay.addWidget(b_logs, 0, Qt.AlignLeft)

    def _call(self, method, p=None):
        try:
            return self.app.call(method, p or {})
        except Exception as error:
            QMessageBox.warning(self, 'Настройки', str(error))
            return None

    def _check_update(self):
        self.update_text.setText('Проверявам в GitHub…')
        from Interface import updater
        updater.check(self.parent() or self, self.app, quiet=False, report=self.update_text.setText)

    def _audit(self):
        self.b_audit.setEnabled(False)
        self.audit_text.setText('Проверявам архивите… Може да отнеме време.')
        def done(r):
            self.b_audit.setEnabled(True)
            self.audit_text.setText(f"Съвпадат по SHA-256: {r['verified']} · проблеми: {r['issues']} · пропуснати скрити архиви: {r['skipped']}" +
                                    ''.join(f"\n· {e['path']}: {e['reason']}" for e in r.get('examples', [])[:5]))
        def failed(e):
            self.b_audit.setEnabled(True)
            self.audit_text.setText(str(e))
        background(lambda: self.app.call('archive.audit', {}), done, failed)

    def restart(self, ask=True):
        if ask and QMessageBox.question(self, 'Рестарт', 'Да се рестартира ли програмата сега?') != QMessageBox.Yes:
            return
        self.restart_requested.emit()

    # Saving ---------------------------------------------------------------------------
    def defaults(self):
        key = SECTIONS[self.list.currentRow()][0]
        if key == 'look':
            self.preferences.update(copy.deepcopy(DEFAULT_PREFERENCES))
            self._fill_look()
        elif key == 'memory':
            from Core.native import normalize_profile
            defaults = normalize_profile(self.app.settings.core, b'{}')
            self.workers.setValue(defaults['workers'])
            self.memory.setValue(defaults['memoryMb'])
        elif key == 'view':
            for box in self.column_boxes.values():
                box.setChecked(True)
            self.extended.setChecked(False)
        elif key == 'language':
            self.languages.button(0).setChecked(True)

    def save(self):
        app = self.app
        before = {k: app.settings.value['preferences'].get(k) for k in ('themeId', 'customColors')}
        from Interface.translate import chosen as language_of
        language_before = language_of(app.settings.value['preferences'])
        try:
            from Backend.Archive import profiles
            from Backend.Archive.sources.detect import validate_network
            current = self._snapshot()
            user_profile(app.settings.core, 'check', current)
            self.drafts[self.active_name] = current
            changes = dict(userProfiles=copy.deepcopy(self.drafts), activeUserProfile=self.active_name,
                           astronomerProfiles=profiles.validate(current['astronomerProfiles']),
                           pasteAsk=self.paste_ask.isChecked(),
                           telescopeShares=validate_network([x.strip() for x in self.shares.toPlainText().splitlines() if x.strip()]))
            preferences = dict(self.preferences, customization=self._customization(), languageId=self.language(), languageChosen=True)
            if getattr(self, 'pending_image', None):
                changes['backgroundDataUrl'] = self.pending_image
            app.save_settings(dict(archives=self.archives, aliases=self._aliases(), workers=self.workers.value(),
                                   memoryMb=self.memory.value(), preferences=preferences), window_changes=changes)
        except Exception as error:
            QMessageBox.warning(self, 'Настройки', f'Не се запази: {error}')
            return
        app.events.emit('ui.appearance.changed')
        self.saved.emit()
        self.accept()
        if language_of(app.settings.value['preferences']) != language_before:
            if QMessageBox.question(self.parentWidget() or self, 'Език', 'Езикът се сменя при следващото пускане на програмата.\n'
                                    'Да се рестартира ли програмата сега?') == QMessageBox.Yes:
                self.restart(ask=False)
        elif {k: app.settings.value['preferences'].get(k) for k in ('themeId', 'customColors')} != before:
            if QMessageBox.question(self.parentWidget() or self, 'Тема', 'Цветовете са сменени. Иконките се сменят напълно след рестарт.\n'
                                    'Да се рестартира ли програмата сега?') == QMessageBox.Yes:
                self.restart(ask=False)
