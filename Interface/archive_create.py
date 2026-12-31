"""Create a new archive, or connect an existing archive folder in place (chosen variants 1 + 3).

New archive: templates on the left, settings in the middle, a live tree of example files on
the right. Connect existing: pick a folder; the archive mark inside it tells which archive it is,
and the program reads the files where they are. Nothing is moved or copied.
"""
from __future__ import annotations
import copy
import json
import uuid
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QDialog, QFileDialog, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPushButton, QRadioButton, QStackedWidget, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)
from Backend.Archive import formats, kinds, templates
from Backend.Archive.structure import FIELDS
from Backend.Foundation.branding import marker as archive_marker
from Backend.Foundation.home import BETA1, ROOT
from Interface import archive_signs as signs, icons
from Interface.archive_panel import line

# Where the Beta 1.4 program keeps its settings: found by the installer, or next to this program in the working folder.
OLD_PROFILE = BETA1 or ROOT / 'Astro Archive Beta 1.4' / 'Backend' / 'Cache' / 'data' / 'profile.json'
STORAGE = [('folder', 'Избрана папка', 'Диск, NAS или папка на облак (Google Drive, OneDrive).'),
           ('program', 'Папка в програмата', 'Архивът стои в папката Archives на програмата.'),
           ('reference', 'Само препратки', 'Файловете остават където са; дървото в архива е само изглед.')]


def template_icon(template):
    return icons.archive_icon({'frames': 'archive-frames', 'stacks': 'archive-stacks', 'photos': 'archive-photos'}.get(template.get('id'), 'archive'))


def read_marker(folder):
    try:
        return json.loads(archive_marker(Path(folder), 'archive').read_text(encoding='utf-8')).get('id')
    except (OSError, ValueError, AttributeError):
        return None


def old_archives(profile=OLD_PROFILE):
    """The user's own archives of the older program (plugin archives are left to their plugins)."""
    try:
        value = json.loads(Path(profile).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    return [a for a in value.get('archives', []) if a.get('path') and not str(a.get('id', '')).startswith(('plugin-', 'shared-'))
            and not a.get('ownerPlugin') and not a.get('sharedSource')]


def connect(app, found):
    """Point this program at existing archive folders. The files stay where they are; the
    archive keeps its mark (identity), its name and its layout, so both programs read the same."""
    archives = copy.deepcopy(app.settings.value['archives'])
    for old in found:
        same = next((a for a in archives if a['id'] == old['id']), None)
        if same is None or (same.get('path') and Path(same['path']) != Path(old['path'])):
            same = dict(id=old['id'] if same is None else f"{old['id']}-{uuid.uuid4().hex[:6]}")
            archives.append(same)
        for key in ('name', 'type', 'path', 'identity', 'structure', 'accepts', 'template'):
            if key in old:
                same[key] = copy.deepcopy(old[key])
        same.update(storage='folder', importDefault=old.get('importDefault', 'copy'))
    return app.save_settings(dict(archives=archives))


def segment(texts):
    """Siril-like joined toggle buttons."""
    row, group = QHBoxLayout(), QButtonGroup()
    row.setSpacing(0)
    for i, text in enumerate(texts):
        b = QPushButton(text)
        b.setCheckable(True)
        b.setChecked(i == 0)
        b.setObjectName('segment')
        b.setMinimumWidth(b.sizeHint().width() + 16)
        group.addButton(b, i)
        row.addWidget(b)
    return row, group


class NewPage(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.templates = templates.list_templates(app.settings)
        self.list = QListWidget()
        self.list.setFixedWidth(170)
        for t in self.templates:
            item = QListWidgetItem(template_icon(t), t['name'])
            item.setData(Qt.UserRole, t)
            self.list.addItem(item)

        middle = QVBoxLayout()
        self.name = QLineEdit()
        middle.addWidget(self._muted('Име'))
        middle.addWidget(self.name)
        middle.addSpacing(8)
        middle.addWidget(self._muted('Къде да стоят файловете'))
        self.storage = QButtonGroup(self)
        self.path = QLineEdit()
        self.path.setPlaceholderText('Избери папка…')
        self.b_path = QPushButton('Избери…')
        self.b_path.clicked.connect(self._choose)
        for i, (key, label, tip) in enumerate(STORAGE):
            r = QRadioButton(label)
            r.setToolTip(tip)
            r.setChecked(i == 0)
            self.storage.addButton(r, i)
            middle.addWidget(r)
            if key == 'folder':
                row = QHBoxLayout()
                row.setContentsMargins(22, 0, 0, 4)
                row.addWidget(self.path, 1)
                row.addWidget(self.b_path)
                middle.addLayout(row)
        self.storage.idToggled.connect(lambda *_: self._storage())
        middle.addSpacing(8)
        middle.addWidget(self._muted('Формати'))
        grid, self.formats = QGridLayout(), {}
        for i, (key, group) in enumerate(formats.GROUPS.items()):
            box = QCheckBox(group['label'])
            box.toggled.connect(lambda *_: self.preview())
            self.formats[key] = box
            grid.addWidget(box, i // 2, i % 2)
        middle.addLayout(grid)
        middle.addStretch(1)

        right = QVBoxLayout()
        right.addWidget(self._muted('Как ще изглежда'))
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setFixedWidth(270)
        self.warning = QLabel()
        self.warning.setWordWrap(True)
        self.warning.setStyleSheet('color:#f0b35a')
        right.addWidget(self.tree, 1)
        right.addWidget(self.warning)

        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self.list)
        row.addWidget(line(vertical=True, stretch=True))
        holder = QWidget()
        holder.setLayout(middle)
        middle.setContentsMargins(12, 10, 12, 10)
        row.addWidget(holder, 1)
        row.addWidget(line(vertical=True, stretch=True))
        right.setContentsMargins(10, 10, 10, 10)
        row.addLayout(right)
        self.list.currentItemChanged.connect(self._template)
        self.list.setCurrentRow(0)

    @staticmethod
    def _muted(text):
        label = QLabel(text)
        label.setObjectName('muted')
        return label

    def template(self):
        return self.list.currentItem().data(Qt.UserRole)

    def start_with(self, template_id):
        """The offered archive, ready to create: its template chosen, its files kept in the program's folder."""
        row = next((i for i, t in enumerate(self.templates) if t.get('id') == template_id), None)
        if row is not None:
            self.list.setCurrentRow(row)
        self.storage.button(1).setChecked(True)

    def _template(self, *_):
        t = self.template()
        self.name.setText(t['name'] if 'архив' in t['name'].casefold() or t.get('id') == 'calibration' else f"Архив на {t['name'].casefold()}")
        accepts = t.get('accepts') or list(formats.GROUPS)
        for key, box in self.formats.items():
            box.blockSignals(True)
            box.setChecked(key in accepts)
            box.blockSignals(False)
        self.preview()

    def _storage(self):
        needs = self.storage.checkedId() != 1
        self.path.setEnabled(needs)
        self.b_path.setEnabled(needs)

    def _choose(self):
        folder = QFileDialog.getExistingDirectory(self, 'Папка на архива')
        if folder:
            self.path.setText(folder)

    def accepts(self):
        return [k for k, box in self.formats.items() if box.isChecked()]

    def preview(self):
        """Example files placed by the template's layout, as a tree; '!' where a format lacks a field."""
        self.tree.clear()
        analyses = self.template().get('id') == 'analyses'  # laid out by the tools themselves: kind → object → format
        library = self.template().get('id') == 'calibration'  # camera → kind → what they were taken with
        try:
            if analyses:
                from Backend.Analysis import saved
                result = dict(paths=saved.example_paths())
            else:
                result = self.app.structure_example(dict(structure=self.template()['structure'], accepts=self.accepts() or None))
        except Exception as error:
            self.warning.setText(str(error))
            return
        root = QTreeWidgetItem([self.name.text()])
        root.setIcon(0, template_icon(self.template()))
        self.tree.addTopLevelItem(root)
        nodes = {}
        for path in result['paths'][:12]:
            parent, key = root, ''
            parts = path.split('/')
            for depth, part in enumerate(parts):
                key += '/' + part
                if key not in nodes:
                    last = depth == len(parts) - 1
                    nodes[key] = QTreeWidgetItem([part])
                    if last:
                        role = 'link' if analyses and '/Кадри/' in path else 'analysis' if analyses and part.endswith('.json') else kinds.file_kind(part)
                    elif library:
                        role = signs.branch(dict(type='frames', structure=self.template()['structure']), dict(kind='folder', name=part, relativePath=key[1:]))
                    else:
                        role = 'folder' if analyses else ('telescope', kinds.object_kind(part), 'night', 'folder')[min(depth, 3)]
                    nodes[key].setIcon(0, signs.icon(role, 16, part[-10:]))
                    parent.addChild(nodes[key])
                parent = nodes[key]
        self.tree.expandAll()
        missing = result.get('unsupported') or {}
        self.warning.setText('! ' + '; '.join(f"„{FIELDS.get(field, field)}“ липсва в {', '.join(g['label'] for g in groups)}" for field, groups in missing.items())
                             if missing else '')

    def archive(self):
        """The new archive record, or an error the user can act on."""
        if not self.accepts():
            raise ValueError('Избери поне един формат.')
        storage = STORAGE[self.storage.checkedId()][0]
        if storage == 'folder' and not self.path.text().strip():
            raise ValueError('Избери папка за архива.')
        t = self.template()
        record = dict(id='a-' + uuid.uuid4().hex[:10], name=self.name.text().strip() or t['name'], type=t['type'], storage=storage,
                      importDefault='copy', accepts=self.accepts(), structure=copy.deepcopy(t['structure']),
                      path=self.path.text().strip() if storage != 'program' else '')
        if t.get('builtIn') or str(t.get('id', '')).startswith('user-'):
            record['template'] = t['id']
        return record


class ConnectPage(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.addWidget(NewPage._muted('Папка'))
        row = QHBoxLayout()
        self.path = QLineEdit()
        self.path.setReadOnly(True)
        choose = QPushButton('Избери…')
        choose.clicked.connect(self._choose)
        row.addWidget(self.path, 1)
        row.addWidget(choose)
        lay.addLayout(row)
        self.verdict = QLabel()
        self.verdict.setWordWrap(True)
        lay.addWidget(self.verdict)
        lay.addSpacing(8)
        self.old = old_archives()
        lay.addWidget(NewPage._muted('Намерени в Astro Archive Beta 1.4' if self.old else 'Не намерих архиви от Astro Archive Beta 1.4.'))
        self.boxes = []
        linked = {a.get('identity') for a in app.settings.value['archives'] if a.get('path')}
        for a in self.old:
            box = QCheckBox(f"{a['name']}   ·   {a['path']}")
            box.setIcon(icons.archive_icon(icons.archive_role(a, '', 'archive')))
            done = a.get('identity') in linked
            box.setChecked(not done and Path(a['path']).is_dir())
            box.setEnabled(not done and Path(a['path']).is_dir())
            if done:
                box.setToolTip('Вече е свързан.')
            elif not Path(a['path']).is_dir():
                box.setToolTip('Папката не е достъпна сега.')
            self.boxes.append((box, a))
            lay.addWidget(box)
        lay.addStretch(1)

    def _choose(self):
        folder = QFileDialog.getExistingDirectory(self, 'Папка на съществуващ архив')
        if not folder:
            return
        self.path.setText(folder)
        mark = read_marker(folder)
        match = next((a for a in self.old if mark and a.get('identity') == mark), None)
        if match:
            for box, a in self.boxes:
                if a is match and box.isEnabled():
                    box.setChecked(True)
            self._say(True, f"Това е „{match['name']}“ от Astro Archive Beta 1.4. Ще се чете на място; нищо няма да се мести.")
        elif mark:
            self._say(False, 'Папката е архив, но не от Beta 1.4. Свържи я с „Нов архив“ → Избрана папка; знакът ѝ се запазва.')
        else:
            self._say(False, 'В папката няма знак на архив. Създай я с „Нов архив“ → Избрана папка.')

    def _say(self, good, text):
        colour, back = ('#5fd39a', '#1d2b22') if good else ('#f0b35a', '#2d2618')
        self.verdict.setStyleSheet(f'background:{back};border:1px solid {colour}55;border-radius:6px;padding:8px;color:{colour}')
        self.verdict.setText(text)

    def chosen(self):
        return [a for box, a in self.boxes if box.isChecked() and box.isEnabled()]


class ArchiveCreateDialog(QDialog):
    def __init__(self, app, parent=None, connect_first=False):
        super().__init__(parent)
        self.app = app
        self.setWindowTitle('Архиви')
        self.resize(900, 560)
        head = QHBoxLayout()
        head.setContentsMargins(12, 8, 12, 8)
        title = QLabel('Създай архив')
        title.setObjectName('title')
        head.addWidget(title)
        head.addStretch(1)
        seg, self.mode = segment(['Нов архив', 'Свържи съществуващ'])
        head.addLayout(seg)
        self.pages = QStackedWidget()
        self.new, self.existing = NewPage(app), ConnectPage(app)
        self.pages.addWidget(self.new)
        self.pages.addWidget(self.existing)
        self.ok = QPushButton('Създай')
        self.ok.setObjectName('accent')
        cancel = QPushButton('Отказ')
        cancel.clicked.connect(self.reject)
        self.ok.clicked.connect(self._save)
        foot = QHBoxLayout()
        foot.setContentsMargins(12, 8, 12, 10)
        foot.addStretch(1)
        foot.addWidget(cancel)
        foot.addWidget(self.ok)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addLayout(head)
        lay.addWidget(line())
        lay.addWidget(self.pages, 1)
        lay.addWidget(line())
        lay.addLayout(foot)
        self.mode.idToggled.connect(self._mode)
        self.title = title
        if connect_first:
            self.mode.button(1).setChecked(True)

    def _mode(self, index, on):
        if not on:
            return
        self.pages.setCurrentIndex(index)
        self.title.setText(('Създай архив', 'Свържи съществуващ архив')[index])
        self.ok.setText(('Създай', 'Свържи')[index])

    def _save(self):
        try:
            if self.pages.currentIndex() == 0:
                record = self.new.archive()
                archives = copy.deepcopy(self.app.settings.value['archives'])
                # The archive of this template that never got a folder is completed, not doubled.
                empty = next((a for a in archives if a['id'] == record.get('template') and not a.get('path') and a.get('storage', 'folder') == 'folder'), None)
                if empty is None:
                    archives.append(record)
                else:
                    empty.update(record, id=empty['id'])
                self.app.save_settings(dict(archives=archives))
            else:
                found = self.existing.chosen()
                if not found:
                    raise ValueError('Избери поне един архив.')
                connect(self.app, found)
        except Exception as error:
            QMessageBox.warning(self, 'Архиви', str(error))
            return
        self.accept()
