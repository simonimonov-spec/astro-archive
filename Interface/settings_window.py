"""The settings: a window of its own, outside the work area, with the sections listed on the left and the chosen
one on the right, in the manner of the tools (Interface/fields.py). "Запази" lights when something is changed and
keeps the changes, "Отказ" drops them, "Начални стойности" puts the open section back to its defaults.

- Облик и език: theme (night sky, violet nebula, day, red observing mode with the pictures tinted red too,
  own colours), work area background (theme, colour or picture), smooth animations, Bulgarian or English;
- Архиви: the archives (change folder, remove, new), the columns of the archive list, the quality tool's extended
  measures, asking about pasted files that do not match the folder;
- Телескопи: telescope names, network folders;
- Профили: the user's profiles, what kind of astronomer they are;
- Резервни копия: Interface/protection.py;
- Данни и памет: the database folder, worker threads, the memory limit, the archive check;
- Плъгини: on/off with their permissions, problems, the plugins folder, the catalogue;
- За програмата: version and new versions, logs, restart.
Plugin switches, the database folder, a new archive and the archive check act at once.
"""
from __future__ import annotations
import copy, os
from pathlib import Path
from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QColorDialog, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
                               QHeaderView, QInputDialog, QLabel, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QRadioButton, QScrollArea,
                               QSpinBox, QStackedWidget, QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget)
from Backend.Foundation.branding import APP_NAME, APP_VERSION
from Interface import icons, theme, translate
from Interface.archive_list import COLUMNS, EXTRA, shown, toggled
from Interface.fields import BAR, Fields, Place
from Interface.rail import button, main, plain, quiet, rule
from Interface.worker import background
from Core.native import user_profile

THEMES = [('builtin.night', 'Нощно небе', 'Нощно небе'), ('builtin.violet', 'Виолетова', 'Виолетова мъглявина'), ('builtin.day', 'Дневна', 'Дневен режим'),
          ('builtin.red', 'Червена', 'Червен режим за наблюдение'), ('builtin.custom', 'Свои цветове', 'Свои цветове')]
CUSTOM = [('background', 'Фон'), ('surface', 'Панели'), ('text', 'Текст'), ('muted', 'Бледен текст'), ('accent', 'Акцент'), ('border', 'Линии')]
DEFAULT_PREFERENCES = dict(themeId='builtin.night', customColors={}, redImageTint=False, backgroundMode='theme', backgroundColor='#0c111a', animations=True)
SECTIONS = ((('look', 'Облик и език', 'palette'), ('archives', 'Архиви', 'folder'), ('scopes', 'Телескопи', 'telescope'), ('users', 'Профили', 'user')),
            (('copies', 'Резервни копия', 'shield'), ('system', 'Данни и памет', 'disk')),
            (('plugins', 'Плъгини', 'plugin'), ('about', 'За програмата', 'info')))
FORMER = dict(protection='copies', memory='system', view='archives', language='look')  # names of sections that plugins and buttons still use
TABLE = ('QTableWidget{background:#28292b;border:none;border-radius:6px;outline:0}QTableWidget::item{padding:0 10px;border-top:1px solid #343538}'
         'QTableWidget::item:selected{background:#28456b;color:#ffffff}QHeaderView{background:transparent}'
         'QHeaderView::section{background:transparent;border:none;color:#8f8f8f;padding:6px 13px;font-weight:400}')


def note(text):
    label = QLabel(text)
    label.setObjectName('fieldnote')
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


class Tile(QRadioButton):
    """A theme, shown as a small window in its own colours."""
    def __init__(self, ident, name, preferences):
        super().__init__(name)
        self.ident, self.preferences = ident, preferences
        self.setFixedSize(100, 92)
        self.setCursor(Qt.PointingHandCursor)

    def hitButton(self, place):
        return self.rect().contains(place)

    def paintEvent(self, _):
        own = dict(self.preferences, themeId=self.ident)
        colour = lambda grey: QColor(*theme.recolour_rgb(theme._rgb(grey), own))
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        on = self.isChecked()
        p.setPen(QPen(QColor(theme.ink('#3584e4' if on else '#484a4e')), 2 if on else 1))
        p.setBrush(colour('#1e1e1e'))
        p.drawRoundedRect(QRectF(1.5, 1.5, 97, 61), 7, 7)
        p.setPen(Qt.NoPen)
        for grey, box, r in (('#2d2d2d', (6, 6, 88, 9), 2), ('#252525', (6, 18, 24, 40), 2), ('#3584e4', (9, 22, 18, 5), 2), ('#9a9a9a', (9, 31, 14, 2), 1),
                             ('#9a9a9a', (9, 37, 17, 2), 1), ('#e4e4e4', (35, 21, 40, 3), 1), ('#9a9a9a', (35, 28, 54, 2), 1), ('#9a9a9a', (35, 34, 47, 2), 1),
                             ('#3a3a3a', (35, 46, 26, 9), 3), ('#3584e4', (64, 46, 26, 9), 3)):
            p.setBrush(colour(grey))
            p.drawRoundedRect(QRectF(*box), r, r)
        p.setBrush(Qt.NoBrush)
        if self.hasFocus():
            p.setPen(QColor(theme.ink('#5a5c60')))
            p.drawRoundedRect(QRectF(.5, 66.5, 99, 20), 4, 4)
        p.setPen(QColor(theme.ink('#ffffff' if on else '#b4b4b4')))
        p.drawText(QRectF(0, 67, 100, 22), Qt.AlignHCenter | Qt.AlignTop, self.text())


class SettingsWindow(QDialog):
    saved = Signal()
    restart_requested = Signal()

    def __init__(self, app, archive_panel=None, parent=None):
        super().__init__(parent)
        self.app, self.archive_panel = app, archive_panel
        self.setWindowTitle('Настройки')
        self.setWindowFlags(Qt.Window)  # a window of its own, not in the work area
        self.setObjectName('settings')
        self.setStyleSheet('QDialog#settings, QDialog#settings QWidget#fields{background:#1e1e1e}'
                           'QFrame#settingsnav{background:#232323;border:none;border-right:1px solid #333}'
                           'QFrame#settingsnav QPushButton{padding:1px 8px;color:#cfcfcf}QFrame#settingsnav QPushButton:checked{color:#ffffff}')
        self.resize(780, 540)
        v = app.settings.value
        self.preferences = copy.deepcopy(v['preferences'])
        self.archives = copy.deepcopy(v['archives'])
        self.aliases = dict(v.get('aliases') or {})
        self.pending_image = self.opened = None
        self.unsaved = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        body = QHBoxLayout()
        body.setSpacing(0)
        body.addWidget(self._nav())
        self.pages, self.areas, self.plugin_page = QStackedWidget(), {}, None
        for key, *_ in (entry for group in SECTIONS for entry in group):
            if key == 'copies':
                from Interface.protection import ProtectionPanel
                page = self.protection = ProtectionPanel(app.protection)
            else:
                page = Fields(140, 206)
                getattr(self, '_' + key)(page)
            self.areas[key] = self._area(page)
        body.addWidget(self.pages, 1)
        lay.addLayout(body, 1)
        self.b_default = button(quiet, 'undo', 'Начални стойности', 'Връща отворения раздел към началните стойности', self.defaults, height=30)
        self.b_cancel = button(quiet, 'close', 'Отказ', run=self.reject, height=30)
        self.b_save = button(main, 'tick', 'Запази', run=self.save)
        self.b_save.setDefault(True)
        self.state = note('')
        bottom = QHBoxLayout()
        bottom.setContentsMargins(12, 8, 12, 10)
        bottom.setSpacing(6)
        for w in (self.b_default, self.state, None, self.b_cancel, self.b_save):
            bottom.addWidget(w) if w else bottom.addStretch(1)
        line = QFrame()
        line.setObjectName('divider')
        line.setFixedHeight(1)
        lay.addWidget(line)
        lay.addLayout(bottom)
        self.opened = self._state()
        for key, area in self.areas.items():
            if key in ('copies', 'plugins'):  # they act at once
                continue
            for kind, signal in ((QCheckBox, 'toggled'), (QComboBox, 'currentIndexChanged'), (QSpinBox, 'valueChanged'),
                                 (ColourButton, 'changed'), (QTableWidget, 'cellChanged'), (QPlainTextEdit, 'textChanged')):
                for field in area.widget().findChildren(kind):
                    getattr(field, signal).connect(self._mark)
        self.themes.idToggled.connect(self._mark)  # after the theme itself is noted
        self._mark()
        self.show_section('look')

    def _nav(self):
        """The list of the sections, in three groups."""
        nav = QFrame()
        nav.setObjectName('settingsnav')
        nav.setFixedWidth(182)
        side = QVBoxLayout(nav)
        side.setContentsMargins(8, 10, 8, 8)
        side.setSpacing(2)
        self.nav = {}
        group = QButtonGroup(self)
        for n, entries in enumerate(SECTIONS):
            if n:
                side.addSpacing(4)
                side.addWidget(rule(False, 165))
                side.addSpacing(4)
            for key, label, icon in entries:
                b = self.nav[key] = button(quiet, icon, label, run=lambda k=key: self.show_section(k), height=32)
                b.setCheckable(True)
                b.setAutoDefault(False)
                b.setToolTip('')
                group.addButton(b)
                side.addWidget(b)
        side.addStretch(1)
        return nav

    def _area(self, page):
        page.lay.setContentsMargins(20, 14, 20, 14)
        page.lay.addStretch(1)
        area = QScrollArea()
        area.setWidget(page)
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)  # long paths are shortened, never pushed sideways
        area.verticalScrollBar().setStyleSheet(BAR.replace('#252525', '#1e1e1e'))
        area.setMinimumWidth(page.minimumSizeHint().width())  # a translation may be longer; the scroll bar stands in the margin
        self.pages.addWidget(area)
        return area

    def show_section(self, key):
        key = FORMER.get(key, key) if FORMER.get(key, key) in self.areas else 'look'
        self.section = key
        self.nav[key].setChecked(True)
        self.pages.setCurrentWidget(self.areas[key])  # also back from a plugin's own page
        self.b_default.setVisible(key in ('look', 'archives', 'system'))
        self._mark()

    # What is changed ------------------------------------------------------------------
    def _state(self):
        """All that „Запази“ stores: compared with the same at the opening, it says whether something is changed."""
        return copy.deepcopy(dict(
            preferences=self.preferences, view=self._customization(), language=self.language(), picture=self.pending_image,
            archives=self.archives, aliases=self._aliases(), shares=self._shares(), paste=self.paste_ask.isChecked(),
            workers=self.workers.value(), memory=self.memory.value(), user=self.active_name,
            users={k: v for k, v in self.drafts.items() if k != self.active_name}, astronomer=[k for k, box in self.profiles.items() if box.isChecked()]))

    def _mark(self, *_):
        if self.opened is None:  # still being built
            return
        self.unsaved = self._state() != self.opened
        self.b_save.setEnabled(self.unsaved)
        self.state.setText({'plugins': 'Промените тук важат веднага.', 'copies': 'Папките и графикът важат след „Приложи“.'}.get(
            self.section, 'Има незапазени промени.' if self.unsaved else '') if hasattr(self, 'section') else '')

    # Облик и език ---------------------------------------------------------------------
    def _look(self, page):
        part = page.section('Тема')
        self.themes = QButtonGroup(self)
        for i, (ident, name, whole) in enumerate(THEMES):
            tile = Tile(ident, name, self.preferences)
            tile.setToolTip(whole)
            self.themes.addButton(tile, i)
        part.line(*self.themes.buttons(), None, height=92)
        self.red_tint = QCheckBox('Оцветявай и снимките в червено')
        self.red_tint.setToolTip('Пази нощното зрение: снимките също се показват в червено')
        part.put(self.red_tint)
        self.custom_box = QWidget()
        grid = QGridLayout(self.custom_box)
        grid.setContentsMargins(2, 4, 0, 2)
        self.colour_buttons = {}
        for i, (key, label) in enumerate(CUSTOM):
            colour = ColourButton('#000000')
            colour.changed.connect(lambda value, k=key: self._own_colour(k, value))
            self.colour_buttons[key] = colour
            grid.addWidget(QLabel(label), i // 2, (i % 2) * 2)
            grid.addWidget(colour, i // 2, (i % 2) * 2 + 1)
        grid.setColumnStretch(4, 1)  # the colours stay together on the left
        grid.setHorizontalSpacing(10)
        part.put(self.custom_box)
        self.background = QComboBox()
        for key, label in (('theme', 'Фон от темата'), ('color', 'Собствен цвят'), ('image', 'Собствена снимка')):
            self.background.addItem(label, key)
        self.background_colour = ColourButton('#0c111a')
        self.background_colour.changed.connect(lambda value: self.preferences.__setitem__('backgroundColor', value))
        self.b_image = button(quiet, 'picture', 'Избери снимка…', run=self._image)
        self.image_name, self.image_note = note(''), note('PNG или JPEG; пази се копие до 3840 px.')
        self.animations = QCheckBox('Плавни анимации')
        page.section('Работно поле').pick('Фон', self.background, self.background_colour, self.b_image).note(self.image_name).note(self.image_note).tick(self.animations)
        from Interface.translate import chosen as language_of
        self.languages = QComboBox()
        for ident, label in (('bg', 'Български'), ('en', 'English')):
            self.languages.addItem(label, ident)
        self.languages.setCurrentIndex(max(0, self.languages.findData(language_of(self.preferences))))
        page.section('Език · Language').pick('Език', self.languages, note('Сменя се при следващото пускане.'))
        self.themes.idToggled.connect(lambda i, on: on and self._theme(THEMES[i][0]))
        self.red_tint.toggled.connect(lambda on: self.preferences.__setitem__('redImageTint', on))
        self.background.currentIndexChanged.connect(lambda *_: self._background(self.background.currentData()))
        self.animations.toggled.connect(lambda on: self.preferences.__setitem__('animations', on))
        self._fill_look()

    def language(self):
        return self.languages.currentData() or 'bg'

    def _own_colour(self, key, value):
        self.preferences.setdefault('customColors', {})[key] = value
        self.themes.button(4).update()  # its small window is in these colours

    def _fill_look(self):
        p = self.preferences
        ids = [t for t, *_ in THEMES]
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
        self._mark()

    # Архиви ---------------------------------------------------------------------------
    def _archives(self, page):
        self.archive_rows = page.section('Архиви').beside(button(quiet, 'plus', 'Нов архив…', 'Подробната структура на архива се избира при създаването му.', self._new_archive))
        self._fill_archives()
        custom = self.preferences.get('customization') or {}
        hidden = set(custom.get('hiddenColumns') or [])
        always = QCheckBox(COLUMNS[0][1])
        always.setChecked(True)
        always.setEnabled(False)
        always.setToolTip('Вижда се винаги')
        self.column_boxes = {}
        for key, label in COLUMNS[1:]:
            if key == 'where' and not self.app.catalog.joint.on:
                continue  # only while the archives of other computers are shown with the own ones
            box = self.column_boxes[key] = QCheckBox(label)
            box.setChecked(shown(key, hidden))
        self.extended = QCheckBox('Разширени показатели в „Качество на кадрите“')
        self.extended.setChecked(bool(custom.get('qualityExtended')))
        page.section('Таблици').line(note('Колони в архива'), height=22).ticks([always, *self.column_boxes.values()], 4).tick(self.extended)
        self.paste_ask = QCheckBox('Питай, когато поставените файлове не съвпадат с папката')
        try:
            self.paste_ask.setChecked(self.app.call('archive.paste.setting', {})['ask'] is not False)
        except Exception:
            self.paste_ask.setChecked(True)
        page.section('Поставяне').tick(self.paste_ask)
        from Interface.plugin_ui import PluginForm, approved
        for p, c in approved(self.app, 'customization'):  # the plugins' own view settings (they save them themselves)
            part = page.section(c.get('title') or p['name'])
            if c.get('description'):
                part.note(c['description'])
            form = PluginForm(self.app, p['id'], c['id'])
            form.render(c.get('elements', []))
            part.put(form)

    def _hidden_columns(self):
        kept = {'where'} & set((self.preferences.get('customization') or {}).get('hiddenColumns') or []) - set(self.column_boxes)  # it has no box now
        return [*kept, *(toggled(k) for k, box in self.column_boxes.items() if box.isChecked() == (k in EXTRA))]

    def _customization(self):
        return dict(self.preferences.get('customization') or {},
                    hiddenColumns=self._hidden_columns(),
                    qualityExtended=self.extended.isChecked())

    def _fill_archives(self):
        self.archive_rows.clear()
        for archive in self.archives:
            if archive.get('hidden') or archive.get('ownerPlugin'):
                continue
            sign = QLabel()
            sign.setPixmap(icons.glyph('folder', '#8f8f8f', 18).pixmap(18, 18))
            name = Place(archive['name'], 'fieldvalue')
            name.setFixedWidth(114)
            path = Place(archive['path']) if archive.get('path') else Place('Избери папка', 'fieldwarn')
            self.archive_rows.line(sign, name, (path, 1), button(plain, 'open', tip='Смени папката…', run=lambda a=archive: self._change_folder(a)),
                                   button(plain, 'trash', tip='Премахни от програмата. Файловете остават в папката си.', run=lambda a=archive: self._remove_archive(a), colour=icons.RED), height=30)
        self._mark()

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
        """It is made at once, by its own window; the changes that are not saved yet stay."""
        if self.archive_panel is None:
            return
        before = {a['id'] for a in self.app.settings.value['archives']}
        self.archive_panel.create_archive()
        new = [a for a in self.app.settings.value['archives'] if a['id'] not in before]
        self.archives += copy.deepcopy(new)
        self.opened['archives'] += copy.deepcopy(new)
        self._fill_archives()

    # Телескопи ------------------------------------------------------------------------
    def _scopes(self, page):
        table = self.alias_table = QTableWidget(0, 2)
        table.setHorizontalHeaderLabels(['От хедъра', 'Показвай като'])
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(30)
        table.setShowGrid(False)
        table.setStyleSheet(TABLE)
        for key, value in sorted(self.aliases.items()):
            self._alias(key, value)
        self._size_table()
        page.section('Имена на телескопите').beside(button(quiet, 'plus', 'Ред', 'Нов ред', self._alias)).beside(
            button(plain, 'trash', tip='Махни реда', run=self._remove_alias, colour=icons.RED)).line(
            note('Име от хедъра и името, което да показва архивът.'), height=20).put(table)
        self.shares = QPlainTextEdit('\n'.join(self.app.settings.value.get('telescopeShares') or []))
        self.shares.setFixedHeight(74)
        self.shares.setStyleSheet('QPlainTextEdit{background:#28292b;border:none;border-radius:6px;padding:5px 7px;color:#e2e2e2}')
        page.section('Мрежови папки на телескопи').line(note('По една на ред. Когато стане достъпна, програмата предлага внасяне.'), height=20).put(self.shares)
        self.shares.setToolTip(r'Например \\seestar.local\EMMC Images')

    def _alias(self, key='', value=''):
        table, row = self.alias_table, self.alias_table.rowCount()
        table.insertRow(row)
        table.setItem(row, 0, QTableWidgetItem(key))
        table.setItem(row, 1, QTableWidgetItem(value))
        self._size_table()
        if not key:
            table.setCurrentCell(row, 0)

    def _remove_alias(self):
        if self.alias_table.currentRow() >= 0:
            self.alias_table.removeRow(self.alias_table.currentRow())
            self._size_table()
            self._mark()

    def _size_table(self):
        self.alias_table.setFixedHeight(34 + 30 * min(8, max(3, self.alias_table.rowCount())))

    def _shares(self):
        return [x.strip() for x in self.shares.toPlainText().splitlines() if x.strip()]

    def _aliases(self):
        out = {}
        for r in range(self.alias_table.rowCount()):
            key, value = self.alias_table.item(r, 0), self.alias_table.item(r, 1)
            key, value = (key.text().strip() if key else ''), (value.text().strip() if value else '')
            if key and value:
                out[key] = value
        return out

    # Данни и памет --------------------------------------------------------------------
    def _system(self, page):
        v = self.app.settings.value
        self.data_folder, self.data_note = Place('', 'fieldvalue'), note('')
        page.section('База данни').beside(button(quiet, 'open', 'Смени…', 'Смени папката на базата данни', lambda: self._data('data.location.choose'))).beside(
            button(quiet, 'undo', 'Върни по подразбиране', 'Изисква свободна папка за базата', lambda: self._data('data.location.default'))).line(
            (self.data_folder, 1), name='Папка').note(self.data_note).note('При нормално затваряне базата се копира и проверява. Старата папка се запазва.')
        self._fill_data()
        self.workers, self.memory = QSpinBox(), QSpinBox()
        self.workers.setRange(1, os.cpu_count() or 1)
        self.workers.setValue(int(v.get('workers', 1)))
        self.memory.setRange(128, 65536)
        self.memory.setSingleStep(256)
        self.memory.setSuffix(' MB')
        self.memory.setValue(int(v.get('memoryMb', 1024)))
        self.memory.setToolTip('При голямо покритие програмата казва, ако не стига.')
        page.section('Работа').num('Нишки за работа', self.workers, 86, f'от {os.cpu_count() or 1}. Повече е по-бързо, но натоварва компютъра.').num(
            'Памет за изображения', self.memory, 86, 'Горна граница за кадри, покритие и стакове.')
        self.b_audit = button(quiet, 'task', 'Провери и обнови', 'Провери и обнови архивите', self._audit)
        self.audit_text = note('Проверява видимите архиви, включително съдържанието по SHA-256. Липсващите контролни суми се отчитат отделно. Оригиналите не се променят.')
        page.section('Проверка на архивите').beside(self.b_audit).note(self.audit_text)

    def _fill_data(self):
        try:
            data = self.app.call('data.location.get', {})
            self.data_folder.setText(data['folder'])
            said = '\n'.join(filter(None, (f"При следващо стартиране: {data['pending']}" if data.get('pending') else '', data.get('lastError'))))
        except Exception as error:
            said = str(error)
        self.data_note.setText(said)
        self.data_note.setVisible(bool(said))

    def _data(self, method):
        try:
            result = self.app.call(method, {})
        except Exception as error:
            QMessageBox.warning(self, 'База данни', str(error))
            return
        if not (result or {}).get('cancelled'):
            self._fill_data()

    # Плъгини --------------------------------------------------------------------------
    def _plugins(self, page):
        self.b_catalog = button(quiet, 'refresh', 'Провери за нови', 'Провери каталога и версиите в GitHub', self._refresh_catalog)
        more = plain(QToolButton(), 'more', 'Още')
        menu = QMenu(more)
        for icon, text, run in (('plus', 'Добави от папка…', self._add_plugin), ('open', 'Отвори папката на плъгините', lambda: self._call('ui.plugins.folder')),
                                ('refresh', 'Прочети папката отново', self._scan_plugins)):
            menu.addAction(icons.glyph(icon), text, run)
        more.setMenu(menu)
        more.setPopupMode(QToolButton.InstantPopup)
        self.plugin_rows = page.section('Инсталирани').beside(self.b_catalog).beside(more)
        self.catalog_rows = page.section('От каталога в GitHub')
        self.catalog_note = note('')
        self.catalog_note.hide()
        page.section('').note('Всеки пакет се проверява (SHA-256), преди да се инсталира. Обновяването се прилага при следващо пускане.').note(self.catalog_note)
        self._fill_plugins()

    def _fill_plugins(self):
        translate.learn(self.app.plugins.records.values())  # also of one that was just added
        self.plugin_rows.clear()
        self.catalog_rows.clear()
        listed, plugins = {item['id']: item for item in self.app.downloads.list()}, self.app.plugins.list()
        if not plugins:
            self.plugin_rows.note('Няма намерени плъгини.')
        for p in plugins:
            box, item = QCheckBox(p['name']), listed.get(p['id'], {})
            box.setChecked(p['enabled'])
            box.setToolTip(p.get('description') or '')
            box.toggled.connect(lambda on, p=p, box=box: self._toggle_plugin(p, on, box))
            actions = []
            if item.get('updateAvailable'):
                actions.append(button(main, 'bring', 'Обнови', run=lambda i=item: self._update_plugin(i), height=26))
            if p['enabled'] and p.get('uiAllowed'):  # its own settings pages
                actions += [button(plain, 'menu', tip=c.get('title') or 'Настройки', run=lambda p=p, c=c: self.open_plugin_page(p['id'], c['id']))
                            for c in p['contributions'] if c['slot'] == 'settings']
            if item.get('installed'):
                actions.append(button(plain, 'trash', tip='Премахни', run=lambda i=item: self._remove_plugin(i), colour=icons.RED))
            self.plugin_rows.line(box, note(p['version']), None, *actions, height=30)
            if p.get('problem'):
                self._problem(p['problem'])
        for problem in getattr(self.app.plugins, 'problems', []) or []:
            self._problem(problem.get('message') if isinstance(problem, dict) else problem)
        for item in listed.values():
            if not item.get('installed'):
                name = QLabel(item.get('name', item['id']))
                name.setToolTip(item.get('description', ''))
                self.catalog_rows.line(name, note(item.get('version', '')), None, button(quiet, 'bring', 'Инсталирай', run=lambda i=item: self._install_plugin(i)), height=30)
        if not listed:
            self.catalog_rows.note('Списъкът още не е зареден. Натисни „Провери за нови“.')
        elif all(item.get('installed') for item in listed.values()):
            self.catalog_rows.note('Всички плъгини от каталога са инсталирани.')

    def _problem(self, text):
        label = QLabel('! ' + str(text))
        self.plugin_rows.note(label)
        label.setObjectName('fieldwarn')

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
        page = Fields(140, 206)
        part = page.section(entry.get('title') or plugin['name'])
        part.head.layout().insertWidget(0, button(plain, 'back', tip='Всички плъгини', run=lambda: self.show_section('plugins')))
        if entry.get('description'):
            part.note(entry['description'])
        form = PluginForm(self.app, plugin_id, contribution_id)
        form.render(entry.get('elements', []))
        part.put(form)
        def changed(item):
            try:
                if item.get('name') == 'plugin.ui.changed' and item.get('plugin') == plugin_id and item.get('contribution') == contribution_id:
                    form.render(item.get('elements') or [])
            except RuntimeError:
                pass
        events(self.app).event.connect(changed)
        self.show_section('plugins')
        if self.plugin_page is not None:
            self.pages.removeWidget(self.plugin_page)
            self.plugin_page.deleteLater()
        self.plugin_page = self._area(page)
        self.pages.setCurrentWidget(self.plugin_page)
        if entry.get('activate'):
            try:
                respond(self, self.app, plugin_id, self.app.plugins.activate(plugin_id, contribution_id, {}), quiet=True)
            except Exception as error:
                part.note(f'! {error}')

    def _refresh_catalog(self):
        self.b_catalog.setEnabled(False)
        self.catalog_note.setText('Проверявам в GitHub…')
        self.catalog_note.show()
        def done(_):
            self.b_catalog.setEnabled(True)
            self.catalog_note.setText(self.app.downloads.problem or 'Списъкът е обновен.')
            self._fill_plugins()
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

    def _scan_plugins(self):
        try:
            self.app.plugins.scan()
        except Exception as error:
            QMessageBox.warning(self, 'Плъгини', str(error))
        self._fill_plugins()

    # Профили --------------------------------------------------------------------------
    def _users(self, page):
        self.profiles = {}
        try:
            described = self.app.astronomer_profiles()
        except Exception:
            described = dict(active=[], profiles=[])
        for item in described['profiles']:
            box = self.profiles[item['id']] = QCheckBox(item['name'])
            box.setChecked(item['id'] in described['active'])
            box.setToolTip(item.get('description', ''))
        data = self.app.settings.value
        self.drafts = copy.deepcopy(data.get('userProfiles') or {})
        self.active_name = data.get('activeUserProfile') or 'Основен'
        if self.profiles:
            self.drafts[self.active_name] = self._snapshot()
        self.user_list = QComboBox()
        self._refresh_users()
        self.user_list.activated.connect(lambda _: self._switch_user(self.user_list.currentText()))
        do = lambda action: lambda: self._user_action(action)
        page.section('Потребителски профил').beside(button(quiet, 'bring', 'Внеси…', 'Внеси профил от файл', do('import'))).beside(
            button(quiet, 'save', 'Изнеси…', 'Изнеси текущия профил веднага в нов файл', do('export'))).pick(
            'Профил', self.user_list, button(plain, 'plus', tip='Нов от текущия…', run=do('new')), button(plain, 'edit', tip='Преименувай…', run=do('rename')),
            button(plain, 'trash', tip='Премахни', run=do('delete'), colour=icons.RED)).note(
            'Помни облика, езика, колоните, показателите за качество и профила на астронома. Архивите, плъгините, снимката за фон, паметта и нишките остават на този компютър.')
        page.section('Профил на астронома').line(note('Определя кои файлове се внасят и какво се показва. Може няколко.'), height=20).ticks(self.profiles.values(), 2)

    def _refresh_users(self):
        self.user_list.clear()
        self.user_list.addItems(list(self.drafts))
        self.user_list.setCurrentText(self.active_name)
        self._mark()

    def _snapshot(self):
        chosen = [k for k, box in self.profiles.items() if box.isChecked()]
        if not chosen:
            raise ValueError('Избери поне един профил на астронома.')
        profile = {k: copy.deepcopy(self.preferences.get(k, v)) for k, v in DEFAULT_PREFERENCES.items()}
        profile.update(languageId=self.language(), astronomerProfiles=chosen,
                       hiddenColumns=self._hidden_columns(),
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
        self.languages.setCurrentIndex(self.languages.findData(target['languageId']))
        for key, box in self.column_boxes.items():
            box.setChecked(shown(key, target['hiddenColumns']))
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
    def _about(self, page):
        self.update_text = note('Инсталаторът проверява и обновява')
        self.update_text.setWordWrap(True)
        part = page.section(APP_NAME)
        part.title.setStyleSheet('font-size:12pt;font-weight:600;color:#e4e4e4')
        part.line(QLabel(APP_VERSION), (self.update_text, 1), button(quiet, 'refresh', 'Провери за нова версия', run=self._check_update), name='Версия', height=0)
        part.line((Place(str(self.app.store.folder), 'fieldvalue'), 1), name='Данни', height=30)
        part.line((note('За търсене на причината при проблем'), 1), button(quiet, 'open', 'Отвори папката', 'Отвори папката с дневниците', lambda: self._call('debug.logs.folder')), name='Дневници', height=30)
        part.line((note('Затваря и пуска отново цялата програма'), 1), button(quiet, 'again', 'Рестартирай', run=self.restart), name='Рестарт', height=30)

    def _call(self, method, p=None):
        try:
            return self.app.call(method, p or {})
        except Exception as error:
            QMessageBox.warning(self, 'Настройки', str(error))
            return None

    def _check_update(self):
        from Interface import updater
        if not updater.check(quiet=False):
            QMessageBox.warning(self, 'Нова версия', f'Инсталаторът не тръгна:\n{updater.SETUP}')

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
        if self.section == 'look':
            self.preferences.update(copy.deepcopy(DEFAULT_PREFERENCES))
            self.pending_image = None
            self._fill_look()
        elif self.section == 'system':
            from Core.native import normalize_profile
            defaults = normalize_profile(self.app.settings.core, b'{}')
            self.workers.setValue(defaults['workers'])
            self.memory.setValue(defaults['memoryMb'])
        elif self.section == 'archives':
            for box in self.column_boxes.values():
                box.setChecked(True)
            self.extended.setChecked(False)
        self._mark()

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
                           telescopeShares=validate_network(self._shares()))
            preferences = dict(self.preferences, customization=self._customization(), languageId=self.language(), languageChosen=True)
            if self.pending_image:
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
