"""The archive's right-click menu: every Beta 1.4 file action on the chosen file(s) or folder(s).

An action that works on several files is open for several (open, open with, decisions, tag,
group, tools, copy, cut, trash); one that works on a single file or folder (information, editing
the information, rename, the frames of a stack, finding its nights) is shown dimmed for several,
with the reason. Links to frames (inside a saved analysis) have their own actions: open the frame,
its data from the analysis, show the original in the archive, copy its path. With nothing chosen
(a right click on empty space) the menu is for the open folder.
"""
from __future__ import annotations
import subprocess
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QInputDialog, QLabel, QMenu, QMessageBox,
                               QTableWidget, QTableWidgetItem, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QHeaderView)
from Interface.top_bar import TOOLS
from Interface.worker import background
from Backend.Archive.foreign import is_foreign

ONE = 'Само за един файл или папка (папката важи за всичко в нея).'


def single(action, several):
    action.setEnabled(not several)
    if several:
        action.setToolTip(ONE)
    return action


def _place(panel, m, chosen):
    """Where the chosen entries (or the open folder) are on the disk: shown in Explorer, or as text."""
    def paths():
        return [str(panel.file_path(e)) for e in chosen] or [str(panel.app.catalog.root(panel.archive) / panel.relative)]
    def guarded(work):
        try:
            work()
        except Exception as error:
            QMessageBox.warning(panel, 'Път', str(error))
    def show():
        subprocess.Popen(f'explorer /select,"{paths()[0]}"' if chosen else f'explorer "{paths()[0]}"')  # noqa: S603,S607 - a path cannot hold quotes
    def copy():
        found = paths()
        QGuiApplication.clipboard().setText('\n'.join(found))
        panel.footer.setText(f'Копирани пътища: {len(found)}')
    single(m.addAction('Покажи в Explorer', lambda: guarded(show)), len(chosen) > 1)
    m.addAction('Копирай пътя', lambda: guarded(copy))
    m.addSeparator()


def build(panel, chosen):
    """The menu for the chosen archive entries, or for the open folder when nothing is chosen."""
    m = QMenu(panel)
    m.setToolTipsVisible(True)
    foreign = any(is_foreign(panel.of(e) or '') for e in chosen or [{}])
    if not chosen:
        m.addAction('Постави\tCtrl+V', panel.paste).setEnabled(panel.can_paste)
        if foreign:
            return m
        m.addAction('Нова папка тук…', panel.new_folder)
        m.addSeparator()
        _place(panel, m, chosen)
        from Interface.trash_dialog import show_trash
        m.addAction('Отвори кошчето…', lambda: show_trash(panel))
        return m
    links = [e for e in chosen if e['kind'] == 'link']
    analyses = [e for e in chosen if e['kind'] == 'analysis']
    entries = [e for e in chosen if e['kind'] not in ('link', 'analysis')]
    files = [e for e in entries if e['kind'] != 'folder']
    from Interface.trash_dialog import file_actions,show_trash
    if files and not links and not analyses:  # first, as in Explorer
        first = m.addAction('Отвори', lambda: [panel.activate(e) for e in files[:12]])
        first.setFont(QFont('Segoe UI', 9, QFont.DemiBold))
        m.addMenu(panel._open_with(files, m))
        m.addSeparator()
    if len(chosen) == 1 and chosen[0]['kind'] == 'folder':
        m.addAction('Отвори в нов раздел', lambda: panel.new_tab(panel.of(chosen[0]), chosen[0]['relativePath']))
        m.addSeparator()
    if foreign:
        return _foreign(panel, m, chosen, files)
    file_actions(m,panel,[e['id'] for e in files if e.get('id')])
    m.addAction('Отвори кошчето…',lambda:show_trash(panel))
    m.addSeparator()
    several = len(chosen) > 1
    if links:
        _links(panel, m, links)
    else:
        _place(panel, m, chosen)
    if analyses:
        m.addAction('Отвори анализа' + (f' ({len(analyses)})' if len(analyses) > 1 else ''), lambda: [panel.activate(e) for e in analyses])
        m.addSeparator()
    if links or analyses:
        if not entries:
            m.addAction('В кошчето', panel.trash)
            return m
    if panel.found:
        parent = chosen[0]['relativePath'].rpartition('/')[0]
        single(m.addAction('Отвори папката, в която е', lambda: panel.go(panel.of(chosen[0]), parent)), several)
    _judge(panel, m, files)
    if entries:
        m.addMenu(_tags(panel, m, entries))
        m.addAction('Добави към група…', panel.to_group).setEnabled(any(e.get('id') for e in entries))  # files go to a group, by id
        _tools(panel, m)
        one = entries[0]
        single(m.addAction('Информация…', lambda: information(panel, one)), several)
        single(m.addAction('Редактирай информацията…', lambda: edit(panel, one)), several)
        m.addAction('Преименувай\tF2', panel.rename)
        if one['kind'] == 'folder' or several:
            single(m.addAction('Именуване по формула…', lambda: naming(panel, one)), several or one['kind'] != 'folder')
        stack = one.get('id') and ((one.get('info') or {}).get('kind') == 'stack' or panel.of(one) == 'stacks' or (one.get('details') or {}).get('kind') == 'stack')
        if stack or several:
            single(m.addAction('Изходни кадри…', lambda: provenance(panel, one)), several or not stack)
            single(m.addAction('Намери вечерите…', lambda: nights(panel, one)), several or not stack)
        m.addSeparator()
    m.addAction('Изрежи\tCtrl+X', lambda: panel.remember('cut'))
    m.addAction('Копирай\tCtrl+C', lambda: panel.remember('copy'))
    m.addAction('Постави\tCtrl+V', panel.paste).setEnabled(panel.can_paste)
    m.addAction('Нова папка тук…', panel.new_folder).setEnabled(bool(panel.archive))
    m.addAction('В кошчето', panel.trash)
    return m


def _judge(panel, m, files):
    if any(e.get('id') for e in files):  # only frames are judged
        m.addAction('Одобри', lambda: panel.decide('approved'))
        m.addAction('Изключи', lambda: panel.decide('excluded'))
        m.addAction('За преглед', lambda: panel.decide('review'))
        m.addSeparator()


def _tools(panel, m):
    tools = m.addMenu('Инструменти')
    for name in TOOLS:
        tools.addAction(name, lambda n=name: panel.toolRequested.emit(n))
    m.addSeparator()


def _foreign(panel, m, chosen, files):
    """What can be done with the files of another computer: nothing is changed there."""
    if panel.found:
        parent = chosen[0]['relativePath'].rpartition('/')[0]
        single(m.addAction('Отвори папката, в която е', lambda: panel.go(panel.of(chosen[0]), parent)), len(chosen) > 1)
    _judge(panel, m, files)
    _tools(panel, m)
    single(m.addAction('Информация…', lambda: information(panel, chosen[0])), len(chosen) > 1)
    m.addAction('Копирай\tCtrl+C', lambda: panel.remember('copy')).setEnabled(len({panel.of(e) for e in chosen}) == 1)
    return m


# Links to frames in a saved analysis ------------------------------------------------------------
def _links(panel, m, links):
    from Backend.Analysis import saved
    root = panel.app.catalog.root(panel.archive)
    paths = [str(root / e['relativePath']) for e in links]
    m.addAction('Отвори кадъра' + (f'ите ({len(links)})' if len(links) > 1 else ''), lambda: [panel.openLink.emit(p) for p in paths[:12]])
    def original(path):
        target, _, _ = saved.for_link(path)
        return target
    def show():
        target = original(paths[0])
        located = locate(panel, target)
        if located is None:
            QMessageBox.information(panel, 'Връзка', 'Оригиналът не е в архив на програмата или вече го няма.')
            return
        panel.go(*located)
    def copy():
        targets = [str(t) for t in (original(p) for p in paths) if t]
        QGuiApplication.clipboard().setText('\n'.join(targets))
        panel.footer.setText(f'Копирани пътища: {len(targets)}')
    single(m.addAction('Данни от анализа…', lambda: link_information(panel, paths[0])), len(links) > 1)
    single(m.addAction('Покажи оригинала в архива', show), len(links) > 1)
    m.addAction('Копирай пътя на оригинала', copy)
    m.addSeparator()


def locate(panel, target):
    """(archive id, folder) of a file inside one of the program's archives, or None."""
    if not target:
        return None
    target = Path(target)
    for a in panel.archives():
        if not a.get('path'):
            continue  # its files are elsewhere
        try:
            relative = target.resolve().relative_to(Path(a['path']).resolve())
        except (ValueError, OSError):
            continue
        return a['id'], relative.parent.as_posix() if str(relative.parent) != '.' else ''
    return None


def link_information(panel, path):
    from Backend.Analysis import saved
    target, row, analysis = saved.for_link(path)
    rows = [('Оригинал', str(target) if target else 'не е намерен')]
    if row:
        for key, label in (('name', 'Кадър'), ('fwhm', 'FWHM [px]'), ('roundness', 'Кръглост'), ('stars', 'Звезди'), ('background', 'Фон'),
                           ('classicQuality', 'Оценка'), ('decision', 'Подбор'), ('statusText', 'Състояние')):
            if row.get(key) not in (None, ''):
                value = row[key]
                rows.append((label, f'{value:.3g}'.replace('.', ',') if isinstance(value, float) else str(value)))
    if analysis:
        rows.append(('Анализ', analysis.get('name', '')))
    table_dialog(panel, f'Връзка · {Path(path).name}', rows)


# Tags --------------------------------------------------------------------------------------------
def _tags(panel, parent, entries):
    menu = QMenu('Етикет', parent)
    stack = panel.of(entries[0]) == 'stacks'
    def apply(tag):
        ids = [e['id'] for e in entries if e.get('id')]
        folders = [e['relativePath'] for e in entries if e['kind'] == 'folder']
        def work():
            for params in ([dict(ids=ids, tag=tag)] if ids else []) + ([dict(archiveId=panel.of(entries[0]), relativePaths=folders, tag=tag)] if folders else []):
                result = panel.app.call('archive.tag.set', params)
                if isinstance(result, dict) and result.get('taskId'):
                    panel.app.wait_task(result)
        panel.footer.setText('Етикет…')
        background(work, lambda _: (panel.refresh(), panel.footer.setText('Етикетът е записан.')), lambda e: QMessageBox.warning(panel, 'Етикет', e))
    menu.addAction('Астрофотография', lambda: apply(dict(kind='astro')))
    if stack:
        menu.addAction('Фотометрия', lambda: apply(dict(kind='photometry')))
    else:
        photometry = menu.addMenu('Фотометрия')
        photometry.addAction('Променлива звезда', lambda: apply(dict(kind='photometry', type='variable')))
        photometry.addAction('Екзопланета', lambda: apply(dict(kind='photometry', type='exoplanet')))
        def other():
            label, ok = QInputDialog.getText(panel, 'Етикет', 'Друг вид фотометрия (до 40 знака):')
            if ok:
                apply(dict(kind='photometry', type='other', label=label.strip()[:40] or None))
        photometry.addAction('Друго…', other)
    menu.addSeparator()
    menu.addAction('Без етикет', lambda: apply(None))
    return menu


# Information and editing it ------------------------------------------------------------------------
def table_dialog(panel, title, rows, extra=()):
    d = QDialog(panel)
    d.setWindowTitle(title)
    lay = QVBoxLayout(d)
    table = QTableWidget(len(rows), 2)
    table.setHorizontalHeaderLabels(['Поле', 'Стойност'])
    table.verticalHeader().hide()
    table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    for r, (key, value) in enumerate(rows):
        table.setItem(r, 0, QTableWidgetItem(key))
        table.setItem(r, 1, QTableWidgetItem(value))
    table.resizeColumnToContents(0)
    lay.addWidget(table)
    for label, action in extra:
        from PySide6.QtWidgets import QPushButton
        b = QPushButton(label)
        b.clicked.connect(lambda _=False, a=action: (d.accept(), a()))
        lay.addWidget(b)
    close = QDialogButtonBox(QDialogButtonBox.Close)
    close.button(QDialogButtonBox.Close).setText('Затвори')
    close.rejected.connect(d.reject)
    lay.addWidget(close)
    d.resize(460, min(560, 120 + 24 * len(rows)))
    d.exec()


def information(panel, e):
    try:
        data = panel.app.call('archive.metadata.describe', dict(archiveId=panel.of(e), relativePath=e['relativePath']))
    except Exception as error:
        QMessageBox.warning(panel, 'Информация', str(error))
        return
    rows = [('Път', e['relativePath'] or e['name']), ('Изображения', str(data['count'])),
            ('Размер', f"{(data['totals'].get('bytes') or 0) / 1048576:.2f} MB".replace('.', ','))]
    rows += [(f['title'], str(data['values'][f['key']])) for f in data['fields'] if data['values'].get(f['key']) not in (None, '')]
    extra = [('Редактирай информацията…', lambda: edit(panel, e))] if data['count'] and not is_foreign(panel.of(e)) else []
    if e.get('id') and e['kind'] != 'folder':
        extra.append(('Отвори в работното поле', lambda: panel.activate(e)))
    table_dialog(panel, f"Информация · {e['name']}", rows, extra)


def edit(panel, e):
    """The header information of a file or of everything in a folder: change, see what moves, confirm."""
    try:
        data = panel.app.call('archive.metadata.describe', dict(archiveId=panel.of(e), relativePath=e['relativePath']))
    except Exception as error:
        QMessageBox.warning(panel, 'Информация', str(error))
        return
    if not data['count']:
        QMessageBox.information(panel, 'Информация', 'Тук няма индексирани изображения.')
        return
    d = QDialog(panel)
    d.setWindowTitle(f"Редактирай · {e['name']}")
    lay = QVBoxLayout(d)
    lay.addWidget(QLabel(f"{data['count']} изображения. Празно поле = без промяна; само „Различни“ полета не се пипат."))
    form = QFormLayout()
    fields = {}
    for f in data['fields']:
        box = QComboBox()
        box.setEditable(True)
        box.addItems([''] + data['suggestions'].get(f['key'], []))
        value = data['values'].get(f['key'])
        box.setCurrentText('' if value is None else str(value))
        box.lineEdit().setPlaceholderText('Различни' if value is None else '')
        fields[f['key']] = (box, '' if value is None else str(value))
        form.addRow(f['title'], box)
    lay.addLayout(form)
    note = QLabel('')
    note.setWordWrap(True)
    note.setObjectName('muted')
    lay.addWidget(note)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.button(QDialogButtonBox.Ok).setText('Провери и запиши')
    buttons.button(QDialogButtonBox.Cancel).setText('Отказ')
    buttons.rejected.connect(d.reject)
    lay.addWidget(buttons)
    def values():
        out = {}
        for key, (box, before) in fields.items():
            text = box.currentText().strip()
            if text and text != before:
                out[key] = float(text.replace(',', '.')) if key == 'exposure' else text
        return out
    def save():
        changed = values()
        if not changed:
            note.setText('Няма промяна.')
            return
        try:
            preview = panel.app.call('archive.metadata.preview', dict(archiveId=panel.of(e), relativePath=e['relativePath'], values=changed))
        except Exception as error:
            note.setText(str(error))
            return
        d.accept()
        plan(panel, preview, 'Нова информация · преглед', 'Запиши')
    buttons.accepted.connect(save)
    d.resize(470, 300)
    d.exec()


# Stacks ------------------------------------------------------------------------------------------
def provenance(panel, e):
    try:
        tree = panel.app.call('archive.provenance', dict(id=e['id']))
    except Exception as error:
        QMessageBox.warning(panel, 'Изходни кадри', str(error))
        return
    d = QDialog(panel)
    d.setWindowTitle(f"Изходни кадри · {e['name']}")
    lay = QVBoxLayout(d)
    view = QTreeWidget()
    view.setHeaderLabels(['Файл', 'Вечери', 'Кадри', 'Експозиция'])
    def add(node, parent):
        item = QTreeWidgetItem([node.get('name') or node.get('id', ''), ', '.join(n for n in (node.get('nights') or []) if n),
                                str(node.get('frames') or ''), f"{node['exposure']:g} s" if isinstance(node.get('exposure'), (int, float)) else ''])
        item.setData(0, Qt.UserRole, node)
        if node.get('missing'):
            item.setText(0, item.text(0) + ' · вече не е в архива')
        parent.addChild(item) if isinstance(parent, QTreeWidgetItem) else parent.addTopLevelItem(item)
        for child in node.get('sources') or []:
            add(child, item)
    add(tree, view)
    view.expandToDepth(1)
    view.header().setSectionResizeMode(0, QHeaderView.Stretch)
    def go(item, _column):
        node = item.data(0, Qt.UserRole) or {}
        if node.get('archiveId') and node.get('relativePath'):
            d.accept()
            panel.go(node['archiveId'], '/'.join(node['relativePath'].replace('\\', '/').split('/')[:-1]))
    view.itemDoubleClicked.connect(go)
    lay.addWidget(QLabel('Двоен клик отваря папката на файла в архива.'))
    lay.addWidget(view)
    d.resize(620, 420)
    d.exec()


def nights(panel, e):
    try:
        found = panel.app.call('archive.source.nights', dict(id=e['id']))
    except Exception as error:
        QMessageBox.warning(panel, 'Вечери', str(error))
        return
    if not found:
        QMessageBox.information(panel, 'Вечери', 'Не са намерени папки с кадрите на този стак.')
        return
    places = list(found.values())
    names = [p['name'] for p in places]
    name, ok = QInputDialog.getItem(panel, 'Вечерите на стака', f'Папки с кадрите ({len(names)}). Избери, за да я отвориш:', names, 0, False)
    if ok:
        place = places[names.index(name)]
        panel.go(place['archiveId'], place['relativePath'])


# Previewing a planned change, and naming a folder by formula ---------------------------------------
def plan(panel, preview, title, action):
    """What a planned change does (count, moves, merges, examples before → after); applied on confirm."""
    from PySide6.QtWidgets import QPushButton
    d = QDialog(panel)
    d.setWindowTitle(title)
    lay = QVBoxLayout(d)
    text = f"Файлове: {preview['count']} · ще се преместят или преименуват: {preview.get('moves', 0)}"
    if preview.get('merges'):
        text += '\nСливат се с вече съществуващи папки: ' + ', '.join(preview['merges'][:5]) + (' …' if len(preview['merges']) > 5 else '')
    info = QLabel(text)
    info.setWordWrap(True)
    lay.addWidget(info)
    examples = preview.get('examples') or []
    table = QTableWidget(len(examples), 2)
    table.setHorizontalHeaderLabels(['Преди', 'След'])
    table.verticalHeader().hide()
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    for r, item in enumerate(examples):
        table.setItem(r, 0, QTableWidgetItem(item['before']))
        after = QTableWidgetItem(item['after'] if item['after'] != item['before'] else 'без промяна')
        table.setItem(r, 1, after)
    lay.addWidget(table, 1)
    if preview['count'] > len(examples):
        lay.addWidget(QLabel(f"Показани са първите {len(examples)} от {preview['count']}."))
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.button(QDialogButtonBox.Ok).setText(action)
    buttons.button(QDialogButtonBox.Cancel).setText('Отказ')
    buttons.accepted.connect(d.accept)
    buttons.rejected.connect(d.reject)
    lay.addWidget(buttons)
    d.resize(720, 460)
    if d.exec() != QDialog.Accepted:
        return False
    def work():
        return panel.app.wait_task(panel.app.call('archive.metadata.commit', dict(token=preview['token'], confirmed=True)))
    panel.footer.setText(action + '…')
    def done(result):
        panel.load()
        panel.record_move(result, f"{title.split(' · ')[0].lower()}: {preview['count']}")
    background(work, done, lambda error: QMessageBox.warning(panel, title, error))
    return True


def naming(panel, e):
    """A folder's subfolders and file names by formula (the archive's own structure as the start)."""
    from PySide6.QtWidgets import QLineEdit
    from Backend.Archive.structure import FIELDS
    try:
        structure = panel.app.call('archive.structure.sample', dict(archiveId=panel.of(e)))['structure']
    except Exception as error:
        QMessageBox.warning(panel, 'Именуване', str(error))
        return
    depth = len([x for x in e['relativePath'].replace('\\', '/').split('/') if x])
    d = QDialog(panel)
    d.setWindowTitle(f"Именуване в „{e['name']}“")
    lay = QVBoxLayout(d)
    hint = QLabel('Полетата се пишат във фигурни скоби, например {object}, {night}, {filter}, {exposure}; {filename} е старото име. '
                  'Промяната се вижда преди да се приложи.')
    hint.setWordWrap(True)
    hint.setObjectName('muted')
    lay.addWidget(hint)
    form = QFormLayout()
    levels = []
    for index, level in enumerate(structure.get('levels', [])[depth:]):
        field = QLineEdit(level.get('formula', ''))
        form.addRow(f"Подпапка {depth + index + 1} · {FIELDS.get(level.get('field'), level.get('field') or '')}", field)
        levels.append(field)
    file_formula = QLineEdit(structure.get('fileFormula') or '{filename}')
    form.addRow('Имена на файловете', file_formula)
    lay.addLayout(form)
    problem = QLabel('')
    problem.setWordWrap(True)
    problem.setStyleSheet('color:#e07070')
    lay.addWidget(problem)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.button(QDialogButtonBox.Ok).setText('Виж промяната')
    buttons.button(QDialogButtonBox.Cancel).setText('Отказ')
    buttons.rejected.connect(d.reject)
    lay.addWidget(buttons)
    def go():
        try:
            preview = panel.app.call('archive.entries.renamePreview', dict(archiveId=panel.of(e), relativePath=e['relativePath'],
                                                                         formulas=[f.text() for f in levels], fileFormula=file_formula.text()))
        except Exception as error:
            problem.setText(str(error))
            return
        d.accept()
        plan(panel, preview, 'Именуване · преглед', 'Преименувай')
    buttons.accepted.connect(go)
    d.resize(520, 220)
    d.exec()
