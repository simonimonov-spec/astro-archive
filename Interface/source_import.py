"""Import from a telescope or a capture program (chosen variant 1, as in Beta 1.4): two small steps.

1. "Откъде внасяш?": the telescopes found now and the last folders on top, the kinds below
   (recognise by itself, Seestar, Dwarf, Vespera / Stellina, ASIAIR, N.I.N.A., Siril, a plain folder).
2. "Какво да се внесе?": the objects found (each can be left out) with their frames, stacks and
   pictures, materials, copies and intermediate files; three choices: only the frames, frames and
   materials, everything and clean (the source folders go to the program's trash, after a confirmation;
   without a backup of the frames the import without cleaning is proposed first).
The import history (the last folders and where they came from) starts step 2 again.
"""
from __future__ import annotations
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QButtonGroup, QDialog, QDialogButtonBox, QFileDialog, QGridLayout, QLabel,
                               QMessageBox, QPushButton, QRadioButton, QTableWidget, QTableWidgetItem, QVBoxLayout)
from Interface.import_dialog import ask_alone
from Interface.worker import background

KINDS = [('auto', '◎ Разпознай сам', 'Програмата търси познатата подредба в папката.'),
         ('seestar', '◉ ZWO Seestar', 'Папката MyWorks: кадри от *_sub, стакове, JPG копия.'),
         ('dwarf', '◉ DWARFLAB Dwarf', 'Папки DWARF_RAW_*: кадри, stacked, shotsInfo.json.'),
         ('vaonis', '◉ Vespera / Stellina', 'FITS кадри и готови снимки.'),
         ('asiair', '▣ ZWO ASIAIR', 'Autorun и Plan: Light, Dark, Flat, Bias.'),
         ('nina', '▣ N.I.N.A.', 'Папката с кадрите от N.I.N.A.'),
         ('siril', '⇄ Siril', 'Работна папка на Siril: входни кадри, process/, резултати.'),
         ('folder', '▤ Обикновена папка', 'Всяка подпапка е отделен обект.')]
NAMES = {k: label.split(' ', 1)[1] for k, label, _ in KINDS}
ROLES = [('frame', 'кадри'), ('result', 'стакове/снимки'), ('material', 'материали'), ('copy', 'копия/миниатюри'),
         ('intermediate', 'междинни (Siril)'), ('other', 'други')]
PRESETS = [('frames', 'Само кадрите', 'Суровите и калибрационните кадри. Всичко друго остава.'),
           ('materials', 'Кадри и материали', 'Кадри, стакове, снимки, графики, логове и таблици.'),
           ('all-clean', 'Всичко и почисти', 'Като горното, после папката на обекта отива в кошчето (може да се върне).')]


def size(value):
    return f'{value / 1073741824:.1f} GB'.replace('.', ',') if value >= 1073741824 else f'{value / 1048576:.0f} MB'


class Chooser(QDialog):
    """Step 1: where the files come from."""
    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app, self.choice = app, None
        self.setWindowTitle('Откъде внасяш?')
        lay = QVBoxLayout(self)
        try:
            quick = app.call('archive.folders.quick', {})
        except Exception:
            quick = dict(detected=[], recent=[])
        history = {h['path'].casefold(): h.get('kind', 'folder') for h in app.import_history()}
        found = [(d.get('kind') or 'auto', d['path'], f"{d.get('label') or NAMES.get(d.get('kind'), '')} · открит сега") for d in quick.get('detected', [])]
        found += [(history.get(p.casefold(), 'auto'), p, NAMES.get(history.get(p.casefold()), 'папка') + ' · последно') for p in quick.get('recent', [])]
        if found:
            lay.addWidget(self._muted('Открити сега и последни'))
            for kind, path, note in found[:6]:
                b = QPushButton(f"{Path(path).name or path}  ·  {note}")
                b.setToolTip(path)
                b.setStyleSheet('text-align:left;padding:5px 10px')
                b.clicked.connect(lambda _=False, k=kind, p=path: self._pick(k, p))
                lay.addWidget(b)
        lay.addWidget(self._muted('Или избери вида и папката'))
        grid = QGridLayout()
        grid.setSpacing(4)
        for i, (kind, label, tip) in enumerate(KINDS):
            b = QPushButton(label)
            b.setToolTip(tip)
            b.setStyleSheet('text-align:left;padding:5px 10px')
            b.clicked.connect(lambda _=False, k=kind: self._browse(k))
            grid.addWidget(b, i // 2, i % 2)
        lay.addLayout(grid)
        close = QDialogButtonBox(QDialogButtonBox.Cancel)
        close.button(QDialogButtonBox.Cancel).setText('Отказ')
        close.rejected.connect(self.reject)
        lay.addWidget(close)
        self.setMinimumWidth(460)

    @staticmethod
    def _muted(text):
        label = QLabel(text)
        label.setObjectName('muted')
        return label

    def _browse(self, kind):
        titles = dict(seestar='Папка на Seestar (MyWorks)', dwarf='Папка на Dwarf', asiair='Папка на ASIAIR', nina='Папка с кадри от N.I.N.A.',
                      siril='Работна папка на Siril', vaonis='Папка на Vespera / Stellina')
        path = QFileDialog.getExistingDirectory(self, titles.get(kind, 'Папка за внасяне'))
        if path:
            self._pick(kind, path)

    def _pick(self, kind, path):
        self.choice = (kind, path)
        self.accept()


class Review(QDialog):
    """Step 2: what was found, and what to import."""
    def __init__(self, app, summary, parent=None):
        super().__init__(parent)
        self.app, self.summary = app, summary
        self.setWindowTitle(f"{summary['label']} · Обекти: {len(summary['groups'])}")
        lay = QVBoxLayout(self)
        root = QLabel(summary['root'])
        root.setObjectName('muted')
        lay.addWidget(root)
        roles = [(k, label) for k, label in ROLES if any(g['roles'].get(k) for g in summary['groups'])]
        self.table = QTableWidget(len(summary['groups']), 4 + len(roles))
        self.table.setHorizontalHeaderLabels(['', 'Обект', 'Телескоп', 'Нощи'] + [label for _, label in roles])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        for r, g in enumerate(summary['groups']):
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            check.setCheckState(Qt.Checked)
            self.table.setItem(r, 0, check)
            nights = g.get('nights') or []
            values = [g.get('object') or '—', g.get('telescope') or '—', f"{len(nights)}" + (f" ({nights[0]} … {nights[-1]})" if len(nights) > 1 else f" ({nights[0]})" if nights else '')]
            values += [f"{g['roles'][k]['files']} · {size(g['roles'][k]['bytes'])}" if g['roles'].get(k) else '' for k, _ in roles]
            for c, value in enumerate(values, 1):
                item = QTableWidgetItem(value)
                if c == 1:
                    item.setToolTip('\n'.join(g.get('examples') or []))
                self.table.setItem(r, c, item)
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setStretchLastSection(True)
        lay.addWidget(self.table, 1)
        lay.addWidget(QLabel('Какво да се внесе?'))
        self.presets = QButtonGroup(self)
        for i, (key, label, tip) in enumerate(PRESETS):
            r = QRadioButton(label)
            r.setToolTip(tip)
            r.setProperty('preset', key)
            r.setChecked(i == 0)
            self.presets.addButton(r, i)
            lay.addWidget(r)
            note = QLabel(tip)
            note.setObjectName('muted')
            note.setContentsMargins(22, 0, 0, 2)
            lay.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText('Внеси')
        buttons.button(QDialogButtonBox.Cancel).setText('Откажи')
        buttons.accepted.connect(self._go)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self.resize(720, 460)

    def options(self):
        groups = [r for r in range(self.table.rowCount()) if self.table.item(r, 0).checkState() == Qt.Checked]
        return dict(preset=self.presets.checkedButton().property('preset'), groups=groups)

    def _ask_alone(self):
        """A cleaning without a backup: True to import only, False to clean too, None to stop."""
        return ask_alone(self, 'Почистване на източника', 'Всички файлове в папките на избраните обекти ще отидат в кошчето и кадрите остават само в архива. '
                         'Ако дискът се повреди, кадрите се губят.\n\nПо-сигурно е сега само да внесеш, а източника да почистиш след резервно копие.',
                         'Внеси без почистване', 'Почисти въпреки това')

    def _go(self):
        options = self.options()
        if not options['groups']:
            QMessageBox.information(self, 'Внасяне', 'Отметни поне един обект.')
            return
        self.confirmed = True
        if options['preset'] == 'all-clean' and not self.app.protection.copied:
            keep = self._ask_alone()
            if keep is None:
                return
            if keep:
                self.presets.button(1).setChecked(True)  # "Кадри и материали": the same files, the source stays
        elif options['preset'] == 'all-clean':
            self.confirmed = QMessageBox.question(self, 'Почистване на източника', 'След внасянето файловете в папките на избраните обекти (и копията, '
                                                  'и междинните) се местят в кошчето на програмата. Почиства се само папка, чиито кадри са проверени '
                                                  'в архива. Продължаваш ли?') == QMessageBox.Yes
            if not self.confirmed:
                return
        self.accept()


def start(panel, kind=None, path=None):
    """Both steps; `kind` and `path` given (history, a found telescope) skip the first one."""
    app = panel.app
    if path is None:
        chooser = Chooser(app, panel)
        if chooser.exec() != QDialog.Accepted or not chooser.choice:
            return
        kind, path = chooser.choice
    footer = getattr(panel, 'footer', None)
    footer and footer.setText('Разпознавам източника…')
    def work():
        return app.wait_task(app.call('archive.sources.open', dict(kind=kind or 'auto', path=path)))
    def found(summary):
        footer and footer.setText('')
        review = Review(app, summary, panel)
        if review.exec() != QDialog.Accepted:
            return
        options = review.options()
        footer and footer.setText(f"Внасям от {summary['label']}…")
        def run():
            return app.wait_task(app.call('archive.sources.import', dict(token=summary['token'], options=options, confirmed=review.confirmed)))
        def done(report):
            text = (f"Внесени: {report['imported']} · вече ги има: {report['duplicates']} · материали: {report['materials']} · грешки: {len(report['errors'])}"
                    + (f"\nПочистени папки (в кошчето): {len(report['cleaned'])}" if report.get('cleaned') else '')
                    + (f"\nНе са почистени: {', '.join(Path(k).name for k in report['kept'][:5])}" if report.get('kept') else ''))
            footer and footer.setText(text.split('\n')[0])
            QMessageBox.information(panel, 'Внасянето приключи', text)
            if hasattr(panel, 'refresh'):
                panel.refresh()
        background(run, done, lambda e: QMessageBox.warning(panel, 'Внасяне', e))
    background(work, found, lambda e: (footer and footer.setText(''), QMessageBox.warning(panel, 'Внасяне', e)))


def history(panel):
    """The last import folders and where they came from; a click imports from it again."""
    items = panel.app.import_history()
    d = QDialog(panel)
    d.setWindowTitle('История на вноса')
    lay = QVBoxLayout(d)
    if not items:
        lay.addWidget(QLabel('Още няма внасяния от папки.'))
    import time as _time
    for item in items:
        b = QPushButton(f"↺  {Path(item['path']).name}  ·  {NAMES.get(item.get('kind'), 'папка')}  ·  {_time.strftime('%d.%m.%Y', _time.localtime(item.get('time', 0)))}")
        b.setToolTip(item['path'])
        b.setStyleSheet('text-align:left;padding:5px 10px')
        b.clicked.connect(lambda _=False, i=item: (d.accept(), start(panel, i.get('kind') if i.get('kind') != 'folder' else 'folder', i['path'])))
        lay.addWidget(b)
    close = QDialogButtonBox(QDialogButtonBox.Close)
    close.button(QDialogButtonBox.Close).setText('Затвори')
    close.rejected.connect(d.reject)
    lay.addWidget(close)
    d.setMinimumWidth(420)
    d.exec()
