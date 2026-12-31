"""The whole window used as Explorer: taken names, dragging, tabs, default programs, the trash; off screen.

    python Tools/check_desk.py

Works only in temporary folders, with its own settings and clipboard; no other program is started. Checks:
  - a name that is taken: an identical file is left out, a different one becomes "name (2)", "replace" sends
    the old one to the trash; Ctrl+Z puts everything back byte for byte, also after "Спри" in the middle;
  - the first hold only marks, in every view; what is marked is dragged;
  - dragging in the archive moves, with Ctrl copies; over the work area it opens; files of another program are
    imported; the words under the mouse and the frame say so, and nothing happens where nothing can;
  - tabs keep their folder and their own way back, and open while files are held over them;
  - the default program of a type is this one until the user picks another;
  - the trash: several records at once, sizes, sorting, all of it; groups, columns and the preview pane;
  - adding frames without a backup starts with "copy", and a move is asked about once more;
  - so is cleaning the telescope after an import: what is proposed imports the same files and leaves the source."""
from __future__ import annotations
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_explorer import Desk, answers, check, failures, said  # noqa: E402
from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, Qt, QThreadPool, QUrl  # noqa: E402
from PySide6.QtGui import QDrag, QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent, QMouseEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QMessageBox  # noqa: E402
from Backend.Tools import open_with  # noqa: E402
from Interface import conflicts  # noqa: E402
from Interface.archive_list import PLACE  # noqa: E402
from Interface.import_dialog import ImportDialog  # noqa: E402
from Interface.source_import import Review  # noqa: E402
from Interface.trash_dialog import TrashDialog  # noqa: E402
from check_scan import fits  # noqa: E402


class Mouse:
    """Holds files over a place and lets them go, with the events Windows would send."""
    def __init__(self, desk):
        self.desk, self.panel, self.words = desk, desk.panel, ''
        say = desk.panel.say
        def heard(text):
            self.words = text
            say(text)
        desk.panel.say = heard

    def take(self, *names):
        self.desk.pick(*names)
        self.panel.dragged = self.panel.chosen()
        self.panel.drag = QDrag(self.panel.details)
        self.panel.dragged_icon = self.panel._drag_icon(self.panel.details)
        self.data = self.panel._files_data(self.panel.dragged)

    def swipe(self, view, start, end):
        """The left button pressed at `start`, moved to `end` and let go."""
        for kind, pos in ((QEvent.MouseButtonPress, start), *((QEvent.MouseMove, start + (end - start) * (i / 8)) for i in range(1, 9)), (QEvent.MouseButtonRelease, end)):
            button, held = Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton, Qt.NoButton if kind == QEvent.MouseButtonRelease else Qt.LeftButton
            self.desk.qt.sendEvent(view.viewport(), QMouseEvent(kind, QPointF(pos), QPointF(view.viewport().mapToGlobal(pos)), button, held, Qt.NoModifier))

    def outside(self, *paths):
        self.panel.dragged, self.data = [], QMimeData()
        self.data.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])

    def over(self, target, pos, keys=Qt.NoModifier):
        for kind in (QDragEnterEvent, QDragMoveEvent):
            event = kind(QPoint(pos), Qt.CopyAction, self.data, Qt.LeftButton, keys)
            event.setAccepted(False)
            self.desk.qt.sendEvent(target, event)
        self.target, self.pos, self.keys = target, pos, keys
        return event.isAccepted()

    def leave(self):
        self.desk.qt.sendEvent(self.target, QDragLeaveEvent())
        self.panel.dragged = []

    def drop(self):
        self.desk.qt.sendEvent(self.target, QDropEvent(self.pos, Qt.CopyAction, self.data, Qt.LeftButton, self.keys))
        self.panel.dragged = []
        self.desk.wait()


def moving(desk, source):
    """The import window while the frames have no backup, and after one is made."""
    app, asked = desk.app, []
    source.mkdir()
    entry = next(a for a in app.settings.value['archives'] if a['id'] == 'frames')
    def window(*names):
        for name in names:
            (source / name).write_bytes(fits('M33', '2026-10-05') + os.urandom(3000))
        entry['importDefault'] = 'move'
        dialog = ImportDialog(app, 'frames', [str(source / n) for n in names], desk.window)
        until(lambda: dialog.files)
        return dialog
    def until(done):
        end = time.monotonic() + 20
        while not done() and time.monotonic() < end:
            desk.qt.processEvents()
            time.sleep(.01)
    def answer(dialog, text):
        def press(box):
            asked.append(box.text())
            next(b for b in box.buttons() if b.text() == text).click()
        with patch.object(QMessageBox, 'exec', press):
            dialog.ok.click()
        until(lambda: not dialog.task)
    there = lambda name: any(p.endswith('/' + name) for p in desk.files())

    dialog = window('a.fit')
    check('без резервно копие прозорецът започва с „Копирай“', dialog.mode.checkedId() == 0 and not dialog.remembered.text())
    dialog.mode.button(1).click()
    check('„Премести“ казва, че няма копие', dialog.remembered.text() == 'Няма резервно копие')
    answer(dialog, 'Отказ')
    check('„Отказ“ не внася нищо', asked == ['Няма резервно копие на кадрите'] and (source / 'a.fit').exists() and not there('a.fit'), asked)
    answer(dialog, 'Копирай')
    check('„Копирай“ внася и оставя оригинала', there('a.fit') and (source / 'a.fit').exists(), dialog.result)
    check('подсказаното „Копирай“ не сменя запомнения избор', entry['importDefault'] == 'move', entry['importDefault'])
    dialog = window('b.fit')
    dialog.mode.button(1).click()
    answer(dialog, 'Премести въпреки това')
    check('„Премести въпреки това“ мести', there('b.fit') and not (source / 'b.fit').exists(), dialog.result)

    before = app.protection.config
    app.protection.config = dict(before, targets=[dict(id='x', path=str(source.parent / 'Backup'), backup=0)])
    try:
        check('избрана папка без готово копие още не е защита', window('c.fit').mode.checkedId() == 0)
        app.protection.config['targets'][0]['backup'] = time.time()
        dialog = window('c.fit')
        check('с резервно копие изборът се помни', dialog.mode.checkedId() == 1 and dialog.remembered.text() == 'Изборът се запомня')
        with patch.object(QMessageBox, 'question', staticmethod(lambda *a, **k: asked.append(a[2]) or QMessageBox.No)):
            dialog.ok.click()
        app.catalog.remember_mode({'frames'}, 'copy')
        check('с резервно копие новият избор се записва', entry['importDefault'] == 'copy')
        check('и въпросът е предишният', asked[-1].startswith('След проверка на копията') and (source / 'c.fit').exists(), asked[-1])
    finally:
        app.protection.config = before


def cleaning(desk, source):
    """„Всичко и почисти“ from a telescope while the frames have no backup, and after one is made."""
    app, asked = desk.app, []
    (source / 'M51').mkdir(parents=True)
    frame, note = source / 'M51' / 'light_001.fit', source / 'M51' / 'light_001.xyz'  # no archive takes this format
    frame.write_bytes(fits('M51', '2026-10-06') + os.urandom(3000))
    note.write_text('note', encoding='utf-8')
    def ask(text):
        """The window with „Всичко и почисти“ chosen, after the answer `text`."""
        summary = app.wait_task(app.call('archive.sources.open', dict(kind='folder', path=str(source))))
        review = Review(app, summary, desk.window)
        review.presets.button(2).setChecked(True)
        def press(box):
            asked.append(box.text())
            next(b for b in box.buttons() if b.text() == text).click()
        with patch.object(QMessageBox, 'exec', press):
            review._go()
        return review
    def bring(review):
        report = app.wait_task(app.call('archive.sources.import', dict(token=review.summary['token'], options=review.options(), confirmed=review.confirmed)))
        desk.wait()
        return report
    there = lambda: any(p.endswith('/light_001.fit') for p in desk.files())

    review = ask('Отказ')
    check('почистване без резервно копие: пита, „Отказ“ спира', asked == ['Няма резервно копие на кадрите'] and review.result() != Review.Accepted, asked)
    review = ask('Внеси без почистване')
    report = bring(review) if review.result() == Review.Accepted else {}
    check('„Внеси без почистване“ внася и оставя източника', there() and frame.exists() and note.exists() and not report.get('cleaned'), report)
    review = ask('Почисти въпреки това')
    report = bring(review) if review.result() == Review.Accepted else {}
    check('„Почисти въпреки това“ чисти и вече внесените', report.get('cleaned') and not frame.exists() and not note.exists() and there(), report)

    (source / 'M51').mkdir(exist_ok=True)
    frame.write_bytes(fits('M51', '2026-10-06') + os.urandom(3000))
    before = app.protection.config
    app.protection.config = dict(before, targets=[dict(id='x', path=str(source.parent / 'Backup'), backup=time.time())])
    try:
        with patch.object(QMessageBox, 'question', staticmethod(lambda *a, **k: asked.append(a[2]) or QMessageBox.No)):
            review = ask('')
        check('с резервно копие въпросът за почистване е предишният', asked[-1].startswith('След внасянето файловете') and review.result() != Review.Accepted, asked[-1])
    finally:
        app.protection.config = before


def english():
    """The questions before a move and a cleaning in English. The last check: the classes of Qt stay swapped after it."""
    from PySide6 import QtWidgets
    from Interface import import_dialog, translate
    translate.install('en')
    shown = []
    def read(box):
        shown.extend([box.text(), box.informativeText(), *(b.text() for b in box.buttons())])
    with patch.object(import_dialog, 'QMessageBox', QtWidgets.QMessageBox), patch.object(QtWidgets.QMessageBox, 'exec', read):
        ImportDialog._ask_alone(None)
        Review._ask_alone(None)
    check('на английски въпросите са преведени целите', len(shown) == 10 and not any(translate.CYRILLIC.search(text) for text in shown), shown)


def main():
    base = Path(tempfile.mkdtemp(prefix='astro-desk-check-'))
    answers()
    desk = Desk(base, ['M42'] * 6 + ['M31'] * 2, window=True)
    panel, window, history, catalog = desk.panel, desk.window, desk.history, desk.app.catalog
    try:
        night42, = {p.rpartition('/')[0] for p in desk.files() if '/M42/' in p}
        night31, = {p.rpartition('/')[0] for p in desk.files() if '/M31/' in p}
        object42, object31 = night42.rpartition('/')[0], night31.rpartition('/')[0]
        telescope = object42.rpartition('/')[0]
        def write(folder, name, data):
            (desk.root / folder / name).write_bytes(data)
        write(night42, 'същите.txt', b'one')
        write(night31, 'същите.txt', b'one')
        write(night42, 'други.txt', b'new')
        write(night31, 'други.txt', b'the old one')
        desk.scan()
        start = desk.files()
        def back(name):
            check(name, desk.files() == start, (said, set(desk.files()) ^ set(start)))
        two = [night42 + '/същите.txt', night42 + '/други.txt']

        # Names that are taken
        said.clear()
        desk.put('copy', two, night31)
        after = desk.files()
        check('еднакъв файл се пропуска, различен става „(2)“', set(after) - set(start) == {night31 + '/други (2).txt'}, set(after) - set(start))
        desk.undo()
        back('отмяна на копието с ново име')
        desk.put('cut', two, night31)
        after = desk.files()
        check('местене: еднаквият си остава, другият е „(2)“', two[0] in after and two[1] not in after and night31 + '/други (2).txt' in after, set(after) ^ set(start))
        desk.undo()
        back('отмяна на местенето с ново име')
        said.clear()
        desk.put('copy', two[:1], night31)
        back('само еднакви файлове: нищо не се прави')
        check('и няма прозорец с грешка', not said, said)
        ask, conflicts.ask = conflicts.ask, lambda parent, taken, folder: {c['source']: 'replace' for c in taken}
        for kind in ('copy', 'cut'):
            desk.put(kind, two[1:], night31)
            after = desk.files()
            check(f'„Замени“ ({kind}): новият е на мястото на стария', after[night31 + '/други.txt'] == start[two[1]] and (two[1] in after) == (kind == 'copy'), said)
            check(f'„Замени“ ({kind}): старият е в кошчето', any(r['name'] == 'други.txt' and r['size'] == 11 for r in catalog.trash_summary()), catalog.trash_summary())
            desk.undo()
            back(f'„Замени“ ({kind}): отмяната връща и двата')
            desk.redo()
            check(f'„Замени“ ({kind}): повтори', desk.files() == after, said)
            desk.undo()
            back(f'„Замени“ ({kind}): и пак отмяна')
        frame = night42 + '/light_0.fit'
        shutil.copy2(desk.root / night31 / 'light_6.fit', desk.root / night31 / 'LIGHT_0.fit')  # Windows sees the same name
        desk.scan()
        start = desk.files()
        def records():
            with catalog.store.db() as db:
                rows = [dict(r) for table in ('files', 'assets') for r in db.execute(f'SELECT id,relative FROM {table} WHERE deleted=0')]
            return {r['relative']: r['id'] for r in rows}
        known = records()
        catalog.decide([known[night31 + '/LIGHT_0.fit']], 'approved')
        for kind in ('copy', 'cut'):
            desk.put(kind, [frame], night31)
            check(f'„Замени“ на кадър ({kind})', (frame in desk.files()) == (kind == 'copy') and desk.files().get(night31 + '/light_0.fit') == start[frame], (said, desk.files()))
            desk.undo()
            back(f'„Замени“ на кадър ({kind}): отмяната връща и двата')
            desk.redo()
            desk.undo()
            back(f'„Замени“ на кадър ({kind}): и след повтори')
            desk.scan()
            check(f'записите в базата са същите ({kind})', records() == known, set(records().items()) ^ set(known.items()))
        check('замененият кадър си пази оценката', catalog.decisions([known[night31 + '/LIGHT_0.fit']]) == {known[night31 + '/LIGHT_0.fit']: 'approved'})
        gone = night42 + '/light_5.fit'
        entry, = catalog.trash([known[gone]], confirmed=True)['trashed']
        catalog.rename('frames', night42 + '/light_4.fit', 'light_5.fit')
        check('името на изтрит кадър е свободно', gone in desk.files())
        catalog.rename('frames', gone, 'light_4.fit')
        catalog.restore(entry)
        back('и той пак се връща на мястото си')
        check('със същия запис', records() == known, set(records().items()) ^ set(known.items()))

        # "Спри"
        commit, reached = desk.app.archive_editor._commit, threading.Event()
        def slow(token, cancel, progress, confirmed=False):
            def told(done, total, step):
                progress(done, total, step)
                if done > total // 2:  # the files are being put in their places
                    reached.set()
                    time.sleep(.4)
            return commit(token, cancel, told, confirmed)
        desk.app.archive_editor._commit = slow
        panel._put('cut', 'frames', [night42 + '/light_1.fit', night42 + '/light_2.fit', frame], 'frames', night31)
        end = time.time() + 15
        while not (reached.is_set() and panel.b_stop.isVisible()) and time.time() < end:
            desk.qt.processEvents()
        said.clear()
        check('дългата работа показва докъде е и „Спри“', panel.b_stop.isVisible() and panel.bar_done.isVisible() and '/' in panel.footer.text(), panel.footer.text())
        panel.b_stop.click()
        desk.wait()
        desk.app.archive_editor._commit = commit
        back('„Спри“ връща всичко, и заменения файл')
        check('„Спри“ не показва грешка', not said and 'Спряно' in panel.footer.text(), (said, panel.footer.text()))
        QTest.qWait(900)  # the list has read itself again
        check('съобщението остава', 'Спряно' in panel.footer.text(), panel.footer.text())
        check('после лентата и бутонът се скриват', panel.b_stop.isHidden() and panel.bar_done.isHidden())
        conflicts.ask = ask
        (desk.root / night31 / 'LIGHT_0.fit').unlink()
        (desk.root / night31 / 'LIGHT_0.fit.astroarchive.json').unlink(missing_ok=True)
        desk.scan()
        start = desk.files()

        # Dragging
        mouse, listing, tree, sign = Mouse(desk), panel.details.viewport(), panel.tree.viewport(), window.sign
        desk.go(telescope)
        row = {e['name']: panel.details.visualItemRect(panel.details.topLevelItem(i)).center() for i, e in enumerate(panel.rows)}
        mouse.take('M42')
        check('папка върху себе си: нищо', not mouse.over(listing, row['M42']) and mouse.words == '', mouse.words)
        check('върху друга папка: премества и го казва', mouse.over(listing, row['M31']) and 'Премести' in mouse.words and 'M31' in mouse.words, mouse.words)
        check('с Ctrl копира и го казва', mouse.over(listing, row['M31'], Qt.ControlModifier) and mouse.words.startswith('+ Копирай в'), mouse.words)
        mouse.drop()
        check('пуснато с Ctrl: копие, оригиналът остава', set(start) < set(desk.files()), said)
        desk.undo()
        back('отмяна на влаченото копие')
        mouse.take('M42')
        mouse.over(listing, row['M31'])
        mouse.drop()
        check('пуснато без Ctrl: преместено, еднаквият файл си остава', [p for p in desk.files() if '/M42/' in p] == two[:1], desk.files())
        desk.undo()
        back('отмяна на влаченото местене')
        mouse.take('M42')
        mouse.leave()
        check('извън програмата винаги е копие', mouse.words == '+ Копирай · оригиналът остава в архива', mouse.words)
        desk.go(night42)
        mouse.take('light_0.fit', 'light_1.fit')
        check('влачат се истинските файлове', sorted(Path(u.toLocalFile()).name for u in mouse.data.urls()) == ['light_0.fit', 'light_1.fit'])
        work = window.workspace.mapTo(window, window.workspace.rect().center())
        check('над работното поле: отваря, с рамка около него', mouse.over(window, work) and 'Отвори' in mouse.words and sign.isVisible() and sign.size() == window.workspace.size(), mouse.words)
        started, begin = [], panel._start_drag
        panel._start_drag = lambda view: started.append(len(panel.chosen()))
        for name in ('huge', 'large', 'medium', 'rows', 'list', 'details'):
            panel.set_view(name)
            desk.wait()
            view = panel.stack.currentWidget()
            view.clearSelection()
            started.clear()
            first, last = (view.visualItemRect(view.topLevelItem(i) if name == 'details' else view.item(i)).topLeft() + QPoint(40, 9) for i in (0, 1))
            mouse.swipe(view, first, last)
            marked = len(panel.chosen()), list(started)
            mouse.swipe(view, first, last)
            check(f'първото задържане маркира, второто влачи ({name})', marked == (2, []) and started == [2] and view.viewport().acceptDrops(), (marked, started))
        panel._start_drag = begin
        mouse.take('light_0.fit', 'light_1.fit')
        mouse.over(window, work)
        opened = []
        open_image, window.open_image = window.open_image, None
        panel.openImage.disconnect(open_image)
        panel.openImage.connect(lambda path, title: opened.append(title))
        mouse.drop()
        check('пуснато там: кадрите се отварят, архивът е същият', opened == ['light_0.fit', 'light_1.fit'] and sign.isHidden() and desk.files() == start, opened)
        imported = []
        panel.import_files = lambda paths=None: imported.extend(paths)
        files = sorted((base / 'Source').iterdir())[:3]
        mouse.outside(*files)
        for name, place in (('работното поле', work), ('архива', panel.stack.mapTo(window, panel.stack.rect().center()))):
            check(f'файлове отвън над {name}: казва какво и къде', mouse.over(window, place) and sign.isVisible() and sign.text.startswith('→ Внеси 3 файла в „'), sign.text)
        mouse.drop()
        check('пуснати: внасят се', [Path(p).name for p in imported] == [p.name for p in files] and sign.isHidden(), imported)
        mouse.outside(base / 'Source')
        mouse.over(window, work)
        check('папка отвън се нарича папка', '1 папка' in sign.text, sign.text)
        mouse.leave()
        check('излязла мишка: рамката изчезва', sign.isHidden())

        # Tabs
        desk.go(night42)
        window.activateWindow()
        panel.details.setFocus()
        QTest.keyClick(panel.details, Qt.Key_T, Qt.ControlModifier)
        desk.wait()
        check('Ctrl+T: втори раздел на същата папка', panel.tabs.count() == 2 and panel.relative == night42 and panel.tab_row.isVisible())
        desk.go(object31)
        desk.go(night31)
        panel.navigate(-1)
        desk.wait()
        check('всеки раздел има свое „назад“', panel.relative == object31 and len(history.state()['previous']) == 1, history.state()['previous'])
        panel.next_tab()
        desk.wait()
        check('другият раздел е където беше', panel.relative == night42 and panel.tabs.currentIndex() == 0, panel.relative)
        mouse.take('light_0.fit')
        mouse.over(panel.tabs, panel.tabs.tabRect(1).center())
        QTest.qWait(700)
        desk.wait()
        check('задържане над раздел го отваря', panel.tabs.currentIndex() == 1 and panel.relative == object31, panel.relative)
        empty = QPoint(listing.width() // 2, listing.height() - 5)
        check('и файлът може да се пусне вътре', mouse.over(listing, empty) and 'M31' in mouse.words, mouse.words)
        mouse.leave()
        catalog.rename('frames', object31, 'M33')
        panel.next_tab()
        desk.wait()
        panel.next_tab()
        desk.wait()
        check('раздел, чиято папка я няма, отива в горната', panel.relative == telescope, panel.relative)
        catalog.rename('frames', object31.replace('M31', 'M33'), 'M31')
        QTest.keyClick(panel.details, Qt.Key_W, Qt.ControlModifier)
        desk.wait()
        check('Ctrl+W затваря раздела; един раздел не се показва', panel.tabs.count() == 1 and panel.tab_row.isHidden() and panel.relative == night42 and list(panel.places) == [0], panel.places)
        QTest.keyClick(panel.details, Qt.Key_W, Qt.ControlModifier)
        check('последният раздел не се затваря', panel.tabs.count() == 1)

        # The default program
        launched = []
        open_with.launch = lambda handler, paths: launched.append((handler['exe'], [p.name for p in paths]))
        light = next(e for e in panel.rows if e['name'] == 'light_0.fit')
        opened.clear()
        panel.activate(light)
        check('по подразбиране отваря програмата', opened == ['light_0.fit'] and not launched)
        panel._set_default('.fit', sys.executable)
        panel.activate(light)
        check('избраната програма отваря вместо нея', launched == [(sys.executable, ['light_0.fit'])] and len(opened) == 1, launched)
        menu = panel._open_with([light], panel)
        check('в „Отвори с“ тя е отбелязана', any('по подразбиране' in a.text() for a in menu.actions()) and '.fit' in desk.app.settings.value['openWith'])
        panel.activate(light, builtin=True)
        check('влачен в работното поле пак се отваря тук', len(opened) == 2 and len(launched) == 1)
        panel._set_default('.fit', None)
        panel.activate(light)
        check('изборът се връща', len(opened) == 3 and not desk.app.settings.value['openWith'])

        # Views, groups, the preview pane
        wrong = []
        for view in ('huge', 'large', 'medium', 'rows', 'list', 'details'):
            panel.set_view(view)
            desk.wait()
            for group in ('type', 'size', 'night', 'exposure', 'filter', 'modified', 'name', ''):
                panel.set_group(group)
                names = [e['name'] for e in panel.rows if e['kind'] != 'group']
                heads = [e for e in panel.rows if e['kind'] == 'group']
                if len(names) != 8 or bool(heads) != bool(group) or sum(h['count'] for h in heads) != (8 if group else 0):
                    wrong.append((view, group, len(names), len(heads)))
        check('групите в шестте изгледа показват всички файлове', not wrong, wrong)
        panel.set_group('type')
        head = next(e for e in panel.rows if e['kind'] == 'group')
        panel.activate(head)
        check('затворена група скрива само своите', len(panel.rows) == 2 + 8 - head['count'], len(panel.rows))
        panel.activate(next(e for e in panel.rows if e['closed']))
        panel.set_group('')
        QTest.keyClick(panel.details, Qt.Key_P, Qt.AltModifier)
        desk.pick('light_0.fit')
        QTest.qWait(200)
        desk.wait()
        check('панелът за преглед показва избрания кадър', panel.preview.isVisible() and 'light_0.fit' in panel.preview.text.text() and 'M42' in panel.preview.text.text(), panel.preview.text.text())
        panel.preview.show_rows('<img src="x">', [('Обект', '<b>M42')])
        check('текст от файла не се тълкува като страница', '<img' not in panel.preview.text.text() and '<b>M42' not in panel.preview.text.text())
        panel._columns_menu = None
        hidden = desk.app.settings.value.setdefault('preferences', {}).setdefault('customization', {})
        hidden['hiddenColumns'] = ['filter', '+type']
        panel.apply_columns()
        check('скрита колона не се вижда, поискана – да', panel.details.isColumnHidden(PLACE['filter']) and not panel.details.isColumnHidden(PLACE['type']))

        # The trash
        names = ['light_0.fit', 'light_1.fit', 'същите.txt']
        desk.pick(*names)
        panel.trash()
        desk.wait()
        trash = TrashDialog(panel)
        rows = {i.text(0): i for i in trash.rows()[:3]}  # the newest are first
        check('кошчето показва размера и на другите файлове', len(rows) == 3 and rows['същите.txt'].data(3, Qt.UserRole) == 3, trash.info.text())
        for column in range(5):
            trash.table.sortByColumn(column, Qt.AscendingOrder)
        for item in rows.values():
            item.setSelected(True)
        check('бутоните работят за няколко записа', trash.restore.isEnabled() and trash.remove.isEnabled() and 'Избрани: 3' in trash.info.text(), trash.info.text())
        trash.apply(False)
        desk.wait()
        back('няколко записа се връщат наведнъж')
        from unittest.mock import patch as mock_input
        from PySide6.QtWidgets import QInputDialog
        count = len(trash.rows())
        if count >= 10:
            with mock_input.object(QInputDialog, 'getText', return_value=('0', True)):
                trash.apply(True, trash.rows())
            desk.wait()
            check('грешен брой спира масовото изтриване', len(trash.rows()) == count, len(trash.rows()))
        with mock_input.object(QInputDialog, 'getText', return_value=(str(count), True)):
            trash.apply(True, trash.rows())
        desk.wait()
        check('„Изпразни кошчето“', not catalog.trash_summary() and not trash.empty.isEnabled(), catalog.trash_summary())
        back('архивът не е пипнат от изпразването')
        trash.close()
        moving(desk, base / 'Card')
        cleaning(desk, base / 'Telescope')
    finally:
        QThreadPool.globalInstance().waitForDone(5000)
        desk.window.close()
        desk.app.close()
        shutil.rmtree(base, ignore_errors=True)
    english()
    print('\nПровалени: ' + ', '.join(failures) if failures else '\nВсички проверки минаха.')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
