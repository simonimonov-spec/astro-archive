"""The archive's list under harder use: two archives, hundreds of files, work that overlaps, steps that fail; off screen.

    python Tools/check_safety.py

Works only in temporary folders, with its own settings; no other program is started. Checks:
  - another archive gets every file, not only the images, and nothing is done to an archive that is not on screen;
  - the question about the information counts all files; without an answer from the folder they may still be put there;
  - names: in every view, with another case, a series again, a folder together with what is in it;
  - Ctrl+Z: after a rename and a rewrite, of a new folder, of an empty one, all or nothing, and while files are copied;
  - "Спри" and errors: what was done is known and can be undone;
  - arrows, dates before 1970, a damaged ZIP in the trash, thousands of rows."""
from __future__ import annotations
from pathlib import Path
import gc
import os
import shutil
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_explorer import Desk, answers, check, failures, fits, said  # noqa: E402
from PySide6.QtCore import QEvent, QPointF, Qt, QThreadPool  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QComboBox, QLineEdit  # noqa: E402
from Backend.Archive import archives  # noqa: E402
from Backend.Tools.open_with import command_line  # noqa: E402
from Interface import conflicts  # noqa: E402


def fails(step):
    try:
        step()
    except ValueError as error:
        return str(error)
    return ''


def main():
    base = Path(tempfile.mkdtemp(prefix='astro-safety-check-'))
    answers()
    desk = Desk(base, ['M42'] * 6 + ['M31'] * 2)
    panel, history, catalog, editor = desk.panel, desk.history, desk.app.catalog, desk.app.archive_editor
    try:
        night42, = {p.rpartition('/')[0] for p in desk.files() if '/M42/' in p}
        night31, = {p.rpartition('/')[0] for p in desk.files() if '/M31/' in p}
        object42, telescope = night42.rpartition('/')[0], night42.split('/')[0]
        others = {'raw.cr2', 'flat.xisf', 'moon.ser', 'notes.txt'}
        for name in others:
            (desk.root / night42 / name).write_bytes(name.encode() * 40)
        root2 = base / 'Second'
        root2.mkdir()
        desk.app.settings.value['archives'].append(archives.normalize(dict(id='second', name='Втори', path=str(root2), type='frames')))
        def scan():
            for archive in ('frames', 'second'):
                catalog.scan(archive, threading.Event(), lambda *a: None, wait=True)
        scan()
        panel.load()
        desk.wait()
        start = desk.files()
        def back(name):
            check(name, desk.files() == start, (said, set(desk.files()) ^ set(start)))
            said.clear()
        def new():
            history.actions.__init__(history.actions.core, history.actions.keep)
            said.clear()
        def second():
            return {p.name for p in root2.rglob('*') if p.is_file() and not any(x.startswith('.') for x in p.relative_to(root2).parts) and not p.name.endswith('.json')}

        # Another archive
        everything = others | {f'light_{n}.fit' for n in range(6)}
        for kind in ('copy', 'cut'):
            panel._put(kind, 'frames', [object42], 'second', '')
            desk.wait()
            check(f'друг архив ({kind}): стигат всички файлове, не само изображенията', second() == everything, everything - second())
            check(f'друг архив ({kind}): оригиналите', (desk.root / night42 / 'raw.cr2').exists() == (kind == 'copy'))
            desk.undo()
            back(f'друг архив ({kind}): отмяна')
            check(f'друг архив ({kind}): след отмяната е празен', not second() and not (root2 / telescope).exists(), second())
        shutil.copytree(desk.root, root2, dirs_exist_ok=True, ignore=shutil.ignore_patterns('.*'))
        scan()
        desk.go(night42)
        desk.pick('light_0.fit')
        listing = panel._list
        def slow(archive, relative, folders=False):
            if archive == 'second':
                time.sleep(.4)
            return listing(archive, relative, folders)
        panel._list = slow
        panel.go('second', night42)
        check('докато другият архив се чете, нищо не е избрано', not panel.chosen())
        panel.trash()
        desk.wait()
        check('и Del не изтрива от него', everything <= second())
        panel._list = listing

        # The question
        new()
        many = desk.root / night31
        for n in range(101):
            (many / f'many_{n:03}.fit').write_bytes(fits('M31', '2026-10-01') + os.urandom(64))
        desk.scan()
        before = desk.files()
        plan = editor.move_preview('frames', [p for p in before if '/many_' in p] + [night42 + '/light_0.fit'], 'frames', night31)
        check('въпросът брои всички файлове, не първите 100', plan['changes'] == ['Обект: M42 → M31'], plan['changes'])
        begin = time.time()
        plan = editor.move_preview('frames', [p for p in before if '/many_' in p], 'frames', night42, keep=True)
        check('101 отделно избрани файла се планират бързо', plan['count'] == 101 and time.time() - begin < 5, time.time() - begin)
        for path in many.glob('many_*'):
            path.unlink()
        desk.scan()
        (desk.root / object42 / 'Избрани').mkdir()
        desk.put('cut', [night42 + '/light_0.fit'], object42 + '/Избрани')
        check('папка със собствено име: пита и премества без промяна', 'не определя' in str(said) and desk.files().get(object42 + '/Избрани/light_0.fit') == start[night42 + '/light_0.fit'], said)
        desk.undo()
        back('папка със собствено име: отмяна')

        # Names
        for view in ('huge', 'large', 'medium', 'rows', 'list', 'details'):
            new()
            panel.set_view(view)
            desk.go(night42)
            shown = panel.stack.currentWidget()
            shown.clearSelection()
            at = next(i for i, e in enumerate(panel.rows) if e['name'] == 'light_1.fit')
            (shown.topLevelItem(at) if view == 'details' else shown.item(at)).setSelected(True)
            panel.rename()
            desk.qt.processEvents()
            field = next(e for e in shown.viewport().findChildren(QLineEdit) if e.isVisible())
            field.insert('друго')
            row = shown.topLevelItem(at) if view == 'details' else shown.item(at)
            row.setData(*((0,) if view == 'details' else ()), Qt.UserRole + 9, 'picture')  # as when the thumbnail arrives
            check(f'написаното остава, когато миниатюрата дойде ({view})', field.text() == 'друго.fit', field.text())
            QTest.keyClick(field, Qt.Key_Escape)
            desk.wait()
            desk.type_name('ново')
            gc.collect()
            check(f'F2 ({view})', 'ново.fit' in desk.names() and not panel.renaming, desk.names())
            desk.undo()
            back(f'F2 ({view}): отмяна')
        desk.go(night42)
        desk.pick('light_1.fit')
        desk.type_name('LIGHT_1')
        check('само друга голяма или малка буква', 'LIGHT_1.fit' in desk.names() and not said, said)
        desk.undo()
        back('само друга буква: отмяна')
        for _ in range(2):
            desk.pick(*(name for name in desk.names() if name.startswith(('light_0', 'light_1', 'light_2', 'M ('))))
            desk.type_name('M')
            check('поредица, и пак със същото име', {'M (1).fit', 'M (2).fit', 'M (3).fit'} <= set(desk.names()) and not said, (desk.names(), said))
        while history.state()['back']:
            desk.undo()
        back('поредица: отмяна')
        file, folder = (catalog.entry('frames', p) for p in (night42 + '/light_0.fit', object42))
        for chosen in ((file, folder), (folder, file)):
            new()
            panel.rename_entries(list(chosen), 'двете')
            desk.wait()
            check('файл и папката му се преименуват заедно', len(set(start) - set(desk.files())) == 10 and not said, said)
            desk.undo()
            back('файл и папката му: отмяна')

        # Ctrl+Z
        new()
        answers(information=False)
        desk.go(night42)
        desk.pick('light_1.fit')
        desk.type_name('мой')
        desk.put('cut', [night42 + '/мой.fit'], night31)
        after = desk.files()
        for _ in range(2):
            desk.undo()
            desk.undo()
            back('ново име и промяна: двете отмени')
            desk.redo()
            desk.redo()
            check('ново име и промяна: двете повторения', desk.files() == after, said)
        desk.undo()
        desk.undo()
        answers(rename='M99')
        new()
        desk.go(telescope)
        panel.new_folder()
        desk.wait()
        desk.go(telescope + '/M99')
        desk.put('cut', [night42 + '/light_0.fit'], telescope + '/M99')
        desk.undo()
        check('отмяна в отворената нова папка: показва се горната', panel.relative == telescope and panel.rows, panel.relative)
        desk.undo()
        back('нова папка с нещо в нея: двете отмени')
        (desk.root / object42 / 'Празна').mkdir()
        desk.go(object42)
        desk.pick('Празна')
        panel.trash()
        desk.wait()
        check('празна папка в кошчето', not (desk.root / object42 / 'Празна').exists())
        desk.undo()
        check('празна папка се връща', (desk.root / object42 / 'Празна').is_dir())
        desk.redo()
        check('и пак я няма', not (desk.root / object42 / 'Празна').exists())
        new()
        for folder in (night42, night31):
            (desk.root / folder / 'x.txt').write_bytes(folder.encode())
        desk.scan()
        start = desk.files()
        earlier = len(catalog.trash_summary())  # the copies that were undone
        ask, conflicts.ask = conflicts.ask, lambda parent, taken, folder: {c['source']: 'replace' for c in taken}
        desk.put('cut', [night42 + '/x.txt'], night31)
        replaced = desk.files()
        restore = catalog.restore
        def broken(_):
            raise ValueError('няма го')
        catalog.restore = broken
        check('„Замени“: ако старият не може да се върне, новият си остава', fails(desk.undo) == 'няма го' and desk.files() == replaced)
        catalog.restore = restore
        desk.undo()
        back('„Замени“: после отмяната минава')
        moved = desk.root / night42 / 'y.txt'
        (desk.root / night42 / 'x.txt').rename(moved)
        check('„Замени“: ако новият го няма, повторението не пипа стария', fails(desk.redo) and (desk.root / night31 / 'x.txt').exists() and len(catalog.trash_summary()) == earlier)
        moved.rename(desk.root / night42 / 'x.txt')
        conflicts.ask = ask
        new()
        desk.go(night42)
        desk.pick('light_1.fit', 'light_2.fit', 'x.txt')
        panel.trash()
        desk.wait()
        blocker = desk.root / night42 / 'light_2.fit'
        blocker.write_bytes(b'other')
        check('кошче: заето място спира отмяната, преди нещо да се върне', fails(desk.undo) and not (desk.root / night42 / 'light_1.fit').exists() and len(catalog.trash_summary()) == earlier + 3)
        blocker.unlink()
        desk.undo()
        back('кошче: после се връщат всичките')
        new()
        panel._put('copy', 'frames', [night42 + '/light_3.fit'], 'frames', night31)
        history.record('докато се копира', lambda: None, lambda: None)
        history.busy = True
        desk.wait()
        history.busy = False
        history.record('после', lambda: None, lambda: None)
        check('стъпка, дошла по време на отмяна, не се губи', history.state()['back'] == ['докато се копира', 'копиране: 1', 'после'], history.state()['back'])
        history.undo()
        desk.undo()
        back('и се отменя')

        # Stops and errors
        new()
        read = catalog.scan
        def stopped(archive, cancel, progress, **k):
            panel.stop()
            if cancel.is_set():
                raise InterruptedError()
            return read(archive, cancel, progress, **k)
        catalog.scan = stopped
        desk.put('cut', [night42 + '/light_0.fit'], night31)
        catalog.scan = read
        check('„Спри“ след преместването: стъпката е записана', history.state()['back'] == ['преместване: 1'], (history.state()['back'], panel.footer.text()))
        desk.undo()
        back('„Спри“ след преместването: отмяна')
        new()
        (desk.root / telescope / 'M77').mkdir()
        folders = lambda: {p.relative_to(desk.root) for p in desk.root.rglob('*') if p.is_dir() and not any(x.startswith('.') for x in p.relative_to(desk.root).parts)}
        there, commit = folders(), editor._commit
        def midway(token, cancel, progress, confirmed=False):
            def told(done, total, step):
                if step == 'Записване и подреждане' and done > total - 2:
                    panel.stop()
                progress(done, total, step)
            return commit(token, cancel, told, confirmed)
        editor._commit = midway
        for kind in ('copy', 'cut'):
            desk.put(kind, [night42], telescope + '/M77')
            check(f'„Спри“ по средата ({kind}): няма и нови празни папки', 'Спряно' in panel.footer.text() and folders() == there, folders() ^ there)
            back(f'„Спри“ по средата ({kind}): файловете са както преди')
        editor._commit = commit
        real, seen = catalog.record, []
        def second_fails(ident):
            seen.append(ident)
            if len(seen) == 3:
                raise OSError('заключен')
            return real(ident)
        catalog.record = second_fails
        desk.go(object42)
        panel.details.selectAll()
        panel.trash()
        desk.wait()
        catalog.record = real
        gone = len(start) - len(desk.files())
        check('грешка по средата на кошчето: казва я и записва стъпката', said == ['заключен'] and 0 < gone < 8 and history.state()['back'] == [f'в кошчето: {gone}'], (gone, said, history.state()['back']))
        desk.undo()
        back('грешка по средата на кошчето: отмяна')

        # Small things
        for view in ('details', 'list', 'rows'):
            desk.go(object42)
            panel.set_view(view)
            panel.set_group('type')
            desk.go(night42)
            shown, files, walked = panel.stack.currentWidget(), [e['name'] for e in panel.rows if e['kind'] != 'group'], []
            shown.clearSelection()
            shown.setFocus()
            for _ in files:
                QTest.keyClick(shown, Qt.Key_Down)
                walked += [e['name'] for e in panel.chosen()]
            check(f'стрелката минава през групите ({view})', walked == files, (walked, files))
            QTest.keyClick(shown, Qt.Key_Down)
            check(f'и спира на последния ({view})', [e['name'] for e in panel.chosen()] == files[-1:], panel.chosen())
            panel.set_group('')
        panel.set_view('details')
        desk.wait()
        desk.pick('light_1.fit', 'light_2.fit')
        panel.set_view('large')
        check('смяната на изгледа пази избора', {e['name'] for e in panel.chosen()} == {'light_1.fit', 'light_2.fit'})
        panel.set_view('details')
        desk.pick('light_1.fit', 'light_2.fit')
        spot = panel.details.visualItemRect(panel.details.selectedItems()[0]).center()
        for kind, held in ((QEvent.MouseButtonPress, Qt.LeftButton), (QEvent.MouseButtonRelease, Qt.NoButton)):
            desk.qt.sendEvent(panel.details.viewport(), QMouseEvent(kind, QPointF(spot), QPointF(panel.details.viewport().mapToGlobal(spot)), Qt.LeftButton, held, Qt.NoModifier))
        check('щракване върху един от няколко избрани не отваря името', not panel.may_rename(panel.rows[0]))
        old = desk.root / night42 / 'notes.txt'
        os.utime(old, (-86400 * 400, -86400 * 400))
        panel.load()
        desk.wait()
        check('файл с дата преди 1970 не скрива папката', len(panel.rows) == 11, panel.footer.text())
        check('име с % не се чете като част от командата', command_line('"a.exe" "%1"', [r'D:\M31 %20 gain%2.fit']) == r'"a.exe" "D:\M31 %20 gain%2.fit"')
        rows = [dict(source=str(n), name=f'{n}.fit', same=n % 2 == 0, old=dict(size=1, mtime=1.7e18), new=dict(size=1, mtime=1.7e18)) for n in range(2000)]
        begin, window = time.time(), conflicts.ConflictDialog(panel, rows, 'x')
        window.show()
        desk.qt.processEvents()
        check('2000 еднакви имена се показват веднага', time.time() - begin < 2, time.time() - begin)
        window.findChildren(QComboBox)[0].setCurrentIndex(2)
        check('и изборът за всяко се чете', [window.choices()[n] for n in ('0', '1', '1998', '1999')] == ['replace', 'both', 'skip', 'both'], window.choices()['0'])
        window.close()
        desk.app.settings.value['archives'][-1]['path'] = str(base / 'няма')
        desk.go(night42)
        panel.new_tab('second', night42)
        desk.wait()
        check('архив, който не е свързан: разделът му е отворен и го казва', panel.archive == 'second' and not panel.rows and panel.footer.text(), panel.footer.text())
        panel.next_tab()
        desk.wait()
        check('другият раздел си е същият', (panel.archive, panel.relative) == ('frames', night42) and panel.rows)
    finally:
        QThreadPool.globalInstance().waitForDone(5000)
        panel.close()
        desk.app.close()
        shutil.rmtree(base, ignore_errors=True)
    print('Грешки: ' + ', '.join(failures) if failures else 'Всичко е наред.')
    return bool(failures)


if __name__ == '__main__':
    sys.exit(main())
