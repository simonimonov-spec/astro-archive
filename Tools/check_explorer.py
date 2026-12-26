"""The archive panel used as Explorer: what a person does with the mouse and the keys, off screen.

    python Tools/check_explorer.py

Works only in temporary folders, with its own settings and clipboard. Checks:
  - files that are not images (XISF, RAW, video, notes) are listed, and go with their folder when it is
    moved, copied, renamed or sent to the trash, and come back with Ctrl+Z;
  - moving a frame to another object asks first: "only move" leaves the file byte for byte,
    "move and change" writes the folder's object in it, "cancel" does nothing;
  - a rename keeps the extension; a renamed folder shows its own name;
  - Ctrl+Z covers renames, decisions (also "never judged"), new folders and edited information,
    and the window keeps drawing meanwhile;
  - the tree stays open after a change, and typing a name finds a judged frame."""
from __future__ import annotations
import hashlib
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(1, str(ROOT / 'Tools'))
sys.stdout.reconfigure(encoding='utf-8')
from PySide6.QtCore import QSettings, Qt, QThreadPool, QTimer  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QInputDialog, QLineEdit, QMessageBox  # noqa: E402
from Backend.Archive import archives  # noqa: E402
from Backend.Foundation.runtime import Store  # noqa: E402
from Core.app import App  # noqa: E402
from Core.history import History  # noqa: E402
from Interface import archive_menu  # noqa: E402
from Interface.archive_panel import ArchivePanel  # noqa: E402
from Interface.worker import busy  # noqa: E402
from check_scan import fits  # noqa: E402

failures, said = [], []
OTHERS = ('flat.xisf', 'moon.ser', 'raw.cr2', 'бележки.txt', 'без разширение')


def check(name, condition, detail=''):
    print(('OK   ' if condition else 'FAIL ') + name + (f'  ({detail})' if detail and not condition else ''), flush=True)
    if not condition:
        failures.append(name)


class Desk:
    """A program with one archive, its panel (or, with `window`, the whole window), and the hands that use it."""
    def __init__(self, base, frames, window=False):
        self.qt = QApplication.instance() or QApplication([])
        data, self.root, source = base / 'Data', base / 'Archive', base / 'Source'
        for folder in (data, self.root, source, base / 'Plugins'):
            folder.mkdir()
        QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(base / 'ini'))
        self.app = App(store=Store(data), plugin_folder=base / 'Plugins')
        entry = next(a for a in self.app.settings.value['archives'] if a['id'] == 'frames')
        entry.update(archives.normalize(dict(entry, path=str(self.root))))
        for n, name in enumerate(frames):
            (source / f'light_{n}.fit').write_bytes(fits(name, '2026-10-01') + os.urandom(3000))
        self.app.catalog.import_files(sorted(map(str, source.iterdir())), threading.Event(), lambda *a: None, forced_archive='frames', mode='copy')
        self.app.catalog.wait_verified(30)
        self.scan()
        self.history = History()
        if window:
            from Interface import updater
            from Interface.main_window import MainWindow
            updater.check = lambda *a, **k: None
            self.window = MainWindow(self.app, self.history)
            self.panel = self.window.archive
        else:
            self.window = self.panel = ArchivePanel(self.app, self.history)
        self.window.resize(1300 if window else 900, 700)
        self.window.show()
        self.wait()

    def scan(self):
        self.app.catalog.scan('frames', threading.Event(), lambda *a: None, wait=True)

    def wait(self, limit=20):
        end, calm = time.time() + limit, 0
        while time.time() < end and calm < 5:
            self.qt.processEvents()
            time.sleep(.01)
            calm = 0 if busy() or self.panel._ticket or self.panel._looking else calm + 1
        if calm < 5:
            check('панелът приключи навреме', False)

    def go(self, folder):
        self.panel.go('frames', folder)
        self.wait()

    def pick(self, *names):
        self.panel.details.clearSelection()
        for i, e in enumerate(self.panel.rows):
            if e['name'] in names:
                self.panel.details.topLevelItem(i).setSelected(True)

    def put(self, kind, relatives, folder):
        self.panel._put(kind, 'frames', relatives, 'frames', folder)
        self.wait()

    def type_name(self, text, key=Qt.Key_Return):
        """F2, a new name, Enter: typed in the list itself."""
        self.panel.rename()
        editor = next(e for e in self.panel.stack.currentWidget().findChildren(QLineEdit) if e.isVisible())  # a closed one waits for its deletion
        self.qt.processEvents()
        chosen = editor.selectedText()
        QTest.keyClick(editor, Qt.Key_Delete)  # the list must not take this key as "to the trash"
        editor.insert(text)  # QTest itself stops the program on a letter outside Latin-1
        QTest.keyClick(editor, key)
        self.wait()
        return chosen

    def undo(self):
        self.history.undo()
        self.wait()

    def redo(self):
        self.history.redo()
        self.wait()

    def files(self):
        """{path: SHA-256} of all visible files, without the side files."""
        found = {}
        for path in self.root.rglob('*'):
            relative = path.relative_to(self.root)
            if path.is_file() and not any(p.startswith('.') for p in relative.parts) and not path.name.endswith('.astroarchive.json'):
                found[relative.as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
        return found

    def names(self):
        return [e['name'] for e in self.panel.rows]


def answers(rename='', information=True):
    """How the person answers the windows from now on."""
    for kind in ('warning', 'information'):
        setattr(QMessageBox, kind, staticmethod(lambda *a: said.append(a[2])))
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)
    QInputDialog.getText = staticmethod(lambda *a, **k: (rename, True))
    QDialog.exec = lambda self: QDialog.Accepted
    ArchivePanel._ask_information = lambda self, kind, changes, unplaced=None: said.append(unplaced or changes) or bool(unplaced) or information


def main():
    base = Path(tempfile.mkdtemp(prefix='astro-explorer-check-'))
    answers()
    desk = Desk(base, ['M42'] * 6 + ['M31'] * 2)
    panel, history, catalog = desk.panel, desk.history, desk.app.catalog
    try:
        night42, = {p.rpartition('/')[0] for p in desk.files() if '/M42/' in p}
        night31, = {p.rpartition('/')[0] for p in desk.files() if '/M31/' in p}
        object42, object31 = night42.rpartition('/')[0], night31.rpartition('/')[0]
        telescope = object42.rpartition('/')[0]
        for name in OTHERS:
            (desk.root / night42 / name).write_bytes(name.encode())
        desk.scan()
        start = desk.files()
        frame = night42 + '/light_0.fit'

        # Files that are not images
        desk.go(night42)
        check('другите файлове се виждат в списъка', set(OTHERS) <= set(desk.names()), desk.names())
        def assets():
            with catalog.store.db() as db:
                return {r[0] for r in db.execute("SELECT relative FROM assets WHERE archive='frames' AND deleted=0")}
        known = assets()
        desk.put('cut', [night42], object31)
        moved = desk.files()
        check('преместена папка: всичко е на новото място, старата я няма',
              not (desk.root / object42).exists() and {night31 + '/' + n for n in OTHERS} <= set(moved) and len(moved) == len(start))
        check('преместена папка: другите файлове са същите', all(moved[night31 + '/' + n] == start[night42 + '/' + n] for n in OTHERS))
        check('преместена папка: записите им сочат новото място', assets() == {a.replace('M42', 'M31') for a in known}, assets())
        desk.undo()
        check('отмяна: всички файлове са както преди, байт по байт', desk.files() == start, said)
        check('отмяна: записите също', assets() == known)
        desk.redo()
        check('повтори: пак са преместени', desk.files() == moved, said)
        desk.undo()

        desk.put('copy', [night42 + '/бележки.txt', night42 + '/flat.xisf'], night31)
        check('копирани са само избраните други файлове', set(desk.files()) - set(start) == {night31 + '/бележки.txt', night31 + '/flat.xisf'}, said)
        desk.undo()
        check('отмяна на копирането', desk.files() == start, said)
        desk.redo()
        check('повтори копирането', len(desk.files()) == len(start) + 2, said)
        desk.undo()

        desk.go(object42)
        desk.pick(night42.rpartition('/')[2])
        panel.trash()
        desk.wait()
        check('кошче: папката я няма с всичко в нея', not (desk.root / night42).exists() and len(desk.files()) == 2, said)
        desk.undo()
        check('отмяна на кошчето връща всичко, байт по байт', desk.files() == start, said)
        check('отмяна на кошчето връща и записите', assets() == known, assets())
        desk.redo()
        check('повтори: пак в кошчето', len(desk.files()) == 2 and not assets(), said)
        desk.undo()
        check('и пак върнати', desk.files() == start, said)

        # The information of the frames
        said.clear()
        answers(information=True)
        desk.put('cut', [frame], night31)
        check('местене в друг обект пита и казва какво се сменя', any('M42 → M31' in str(s) for s in said), said)
        check('„Само премести“: файлът е същият, байт по байт', desk.files().get(night31 + '/light_0.fit') == start[frame])
        desk.undo()
        answers(information=False)
        desk.put('cut', [frame], night31)
        check('„Премести и смени“: обектът е записан във файла', b"'M31" in (desk.root / night31 / 'light_0.fit').read_bytes()[:2880])
        desk.undo()
        check('отмяна връща файла байт по байт', desk.files() == start)
        answers(information=None)
        ArchivePanel._ask_information = lambda *a: None
        desk.put('cut', [frame], night31)
        check('„Отказ“ не прави нищо', desk.files() == start)

        # Renaming
        desk.go(night42)
        desk.pick('light_1.fit')
        check('F2 маркира името без разширението', desk.type_name('', Qt.Key_Escape) == 'light_1')
        check('Esc и Del, докато пишеш име, не пипат файла', desk.files() == start, said)
        desk.pick('light_1.fit')
        desk.type_name('моят кадър')
        check('преименуване без разширение го запазва', 'моят кадър.fit' in desk.names(), desk.names())
        desk.undo()
        check('отмяна на преименуването', desk.files() == start, said)
        desk.pick('light_1.fit', 'light_2.fit', 'raw.cr2')
        desk.type_name('серия')
        check('няколко файла: „серия (1)“, „серия (2)“…, всеки с разширението си', {'серия (1).fit', 'серия (2).fit', 'серия (3).cr2'} <= set(desk.names()), desk.names())
        desk.undo()
        check('отмяна на имената на няколко файла', desk.files() == start, said)
        desk.go(telescope)
        desk.pick('M42')
        desk.type_name('M43')
        check('преименувана папка показва новото си име', 'M43' in [e['displayName'] for e in panel.rows])
        check('другите файлове в нея имат новия път в базата', assets() == {a.replace('M42', 'M43') for a in known}, assets())
        desk.undo()
        check('отмяна на името на папката', desk.files() == start and assets() == known)

        # Decisions, folders, edited information
        desk.go(night42)
        desk.pick('light_2.fit', 'light_3.fit')
        panel.decide('approved')
        desk.wait()
        desk.pick('light_3.fit')
        panel.decide('excluded')
        desk.wait()
        ids = [e['id'] for e in panel.rows if e['name'] in ('light_2.fit', 'light_3.fit')]
        desk.undo()
        check('отмяна на оценка връща предишната', set(catalog.decisions(ids).values()) == {'approved'})
        panel.details.setFocus()
        panel.details.setCurrentItem(panel.details.topLevelItem(0))
        QTest.keyClicks(panel.details, 'light_3')
        check('писане на име намира оценен кадър', panel.details.currentItem().text(0) == 'light_3.fit', panel.details.currentItem().text(0))
        desk.undo()
        check('отмяна на първа оценка: кадърът е без оценка', not catalog.decisions(ids))

        answers(rename='подбрани')
        desk.go(telescope)
        panel.new_folder()
        desk.wait()
        check('нова папка', 'подбрани' in desk.names())
        desk.undo()
        check('отмяна на нова папка', 'подбрани' not in desk.names() and not (desk.root / telescope / 'подбрани').exists())
        desk.redo()
        (desk.root / telescope / 'подбрани' / 'ново.txt').write_text('x')
        try:
            desk.undo()
            check('папка, която вече не е празна, не се трие', False)
        except ValueError:
            check('папка, която вече не е празна, не се трие', (desk.root / telescope / 'подбрани' / 'ново.txt').exists())
        shutil.rmtree(desk.root / telescope / 'подбрани')

        preview = desk.app.call('archive.metadata.preview', dict(archiveId='frames', relativePath=night42, values=dict(object='M44')))
        history.actions.__init__(history.actions.core, history.actions.keep)  # a clean history for this part
        archive_menu.plan(panel, preview, 'Нова информация · преглед', 'Запиши')
        desk.wait()
        check('редакция на папка мести и другите файлове', not (desk.root / night42).exists() and night42.replace('M42', 'M44') + '/raw.cr2' in desk.files(), said)
        ticks = []
        timer = QTimer(interval=10, timeout=lambda: ticks.append(1))
        timer.start()
        history.undo()
        timer.stop()
        desk.wait()
        check('Ctrl+Z отменя редакцията на информация', desk.files() == start, said)
        check('прозорецът не замръзва при отмяна', len(ticks) > 3, len(ticks))

        # The tree
        def branch(place):
            items = panel.tree.findItems('', panel_flags)
            return next((i for i in items if i.data(0, 256) and tuple(i.data(0, 256)) == ('frames', place)), None)
        panel_flags = Qt.MatchContains | Qt.MatchRecursive
        for place in ('', telescope, object42):
            branch(place).setExpanded(True)
        panel.load()
        desk.wait()
        check('дървото остава отворено след промяна', all(branch(p) is not None and branch(p).isExpanded() for p in ('', telescope, object42)))
    finally:
        QThreadPool.globalInstance().waitForDone(5000)
        desk.window.close()
        desk.app.close()
        shutil.rmtree(base, ignore_errors=True)
    print('\nПровалени: ' + ', '.join(failures) if failures else '\nВсички проверки минаха.')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
