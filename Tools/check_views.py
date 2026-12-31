"""The views of the archive: what each kind of folder shows, the path, the tree and the album; off screen.

    python Tools/check_views.py

Works only in temporary folders, with its own settings. Checks:
  - a telescope lists objects, an object nights, a night frames, each with its own columns and right numbers;
  - every object and night has its sign;
  - the path opens the folders above, also when it is cut; back and forward know whether there is a way;
  - all of it goes with the keyboard alone;
  - the tree opens to the folder on screen and marks it, and leaves alone what the user closed;
  - in the album an object shows the frames of all its nights, night by night; its picture is its last stack;
  - the columns the user hides or asks for stay so, from the list and from the settings."""
from __future__ import annotations
from pathlib import Path
import json
import os
import shutil
import sys
import tempfile
import threading

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_explorer import Desk, answers, check, failures, fits, said  # noqa: E402
from PySide6.QtCore import QPoint, QThreadPool, QTimer, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QToolButton  # noqa: E402
from Interface.archive_list import PLACE  # noqa: E402
from Interface.settings_window import SettingsWindow  # noqa: E402

NIGHTS = {'2026-10-01': 6, '2026-10-12': 3, '2026-11-30': 2}


def main():
    base = Path(tempfile.mkdtemp(prefix='astro-views-check-'))
    answers()
    desk = Desk(base, ['M42'] * NIGHTS['2026-10-01'] + ['M31'] * 2, window=True)
    panel, window, catalog = desk.panel, desk.window, desk.app.catalog
    try:
        more = base / 'More'
        more.mkdir()
        for night in list(NIGHTS)[1:]:
            for n in range(NIGHTS[night]):
                (more / f'late_{night}_{n}.fit').write_bytes(fits('M42', night) + os.urandom(3000))
        catalog.import_files(sorted(map(str, more.iterdir())), threading.Event(), lambda *a: None, forced_archive='frames', mode='copy')
        catalog.wait_verified(30)
        desk.scan()
        panel.load()
        desk.wait()
        nights = sorted({p.rpartition('/')[0] for p in desk.files() if '/M42/' in p})
        object42 = nights[0].rpartition('/')[0]
        telescope = object42.rpartition('/')[0]
        with catalog.store.db() as db:
            known = {r['relative']: r['id'] for r in db.execute('SELECT id,relative FROM files WHERE deleted=0')}
        first = [known[p] for p in sorted(known) if p.startswith(nights[0] + '/')]
        catalog.decide(first[:3], 'approved')
        catalog.decide(first[3:4], 'excluded')

        def columns():
            return [key for key, at in PLACE.items() if not panel.details.isColumnHidden(at)]

        def cell(name, key):
            return panel.text(next(e for e in panel.rows if e['name'] == name), PLACE[key])

        # What a folder shows
        check('изгледът по подразбиране е „Колони“', panel.view == 'details' and panel.stack.currentWidget() is panel.details)
        desk.go(telescope)
        check('телескоп: обекти с техните колони', panel.level == 'objects' and columns() == ['name', 'nights', 'frames', 'time', 'filter', 'last'], columns())
        check('нощите и кадрите на обекта са верни', (cell('M42', 'nights'), cell('M42', 'frames'), cell('M31', 'nights'), cell('M31', 'frames')) == ('3', '11', '1', '2'), [cell('M42', k) for k in PLACE])
        check('последната нощ се чете като дата', cell('M42', 'last') == '30 ное/1 дек 2026', cell('M42', 'last'))
        check('обектите имат своя знак', {e['name']: panel.role(e) for e in panel.rows} == {'M31': 'galaxy', 'M42': 'nebula'}, [panel.role(e) for e in panel.rows])
        check('долният ред казва какво има', panel.footer.text().startswith('2 обекта · 13 кадъра'), panel.footer.text())
        panel.set_sort('nights', False)
        check('подреждане по нощи', desk.names() == ['M42', 'M31'], desk.names())
        desk.go(object42)
        check('обект: нощи с техните колони', panel.level == 'nights' and columns() == ['name', 'frames', 'time', 'filter', 'moon', 'judged'], columns())
        check('подреждане, което тук го няма, става по име', panel.sort == 'name', panel.sort)
        check('нощите се четат като дати', [panel.text(e, 0) for e in panel.rows][:1] in (['1/2 окт 2026'], ['30 ное/1 дек 2026']), [panel.text(e, 0) for e in panel.rows])
        check('подборът на нощта е преброен', sorted(panel.judged(e) for e in panel.rows) == [(0, 0, 0, 2), (0, 0, 0, 3), (3, 1, 0, 6)], [panel.judged(e) for e in panel.rows])
        check('всяка нощ има своята Луна', all(panel.role(e) == 'night' and cell(e['name'], 'moon').endswith(' %') for e in panel.rows))
        desk.go(nights[0])
        check('нощ: кадри с техните колони', panel.level == 'files' and columns() == ['name', 'clock', 'exposure', 'filter', 'judged'], columns())
        check('одобрените са в долния ред', panel.footer.text().endswith('одобрени 3'), panel.footer.text())

        # The path, back and forward, the tree
        crumbs = [b for b in panel.crumbs.findChildren(QToolButton) if b.isVisible()]
        check('пътят има бутон за всяка папка', [p[2] for p in panel.crumbs.parts] == ['', telescope, object42, nights[0]], panel.crumbs.parts)
        next(b for b in crumbs if b.text() == 'M42').click()
        desk.wait()
        check('щракване в пътя отваря папката', panel.relative == object42, panel.relative)
        check('напред е изключено, назад – не', panel.b_back.isEnabled() and not panel.b_forward.isEnabled())
        panel.b_back.click()
        desk.wait()
        check('назад връща, напред се включва', panel.relative == nights[0] and panel.b_forward.isEnabled(), panel.relative)
        marked = panel.tree.currentItem()
        check('дървото отваря и бележи папката на екрана', marked and marked.data(0, Qt.UserRole)[1] == nights[0], marked and marked.data(0, Qt.UserRole))
        marked.parent().setExpanded(False)
        panel.refresh()
        desk.wait()
        check('затворен от човека клон си остава затворен', panel.tree.currentItem().data(0, Qt.UserRole)[1] == object42 and not panel.tree.currentItem().isExpanded(), panel.tree.currentItem().data(0, Qt.UserRole))
        panel.crumbs.setFixedWidth(150)
        desk.wait()
        cut = [b for b in panel.crumbs.findChildren(QToolButton) if b.isVisible() and b.menu()]
        check('в тесен панел горните папки са зад „…“', len(cut) == 1 and [a.text() for a in cut[0].menu().actions()][:1] == [panel.crumbs.parts[0][0]], len(cut))
        if cut:
            cut[0].menu().actions()[-1].trigger()
            desk.wait()
        check('и се отварят оттам', panel.relative == panel.crumbs.parts[-1][2] != nights[0], panel.relative)
        panel.crumbs.setMinimumWidth(0)
        panel.crumbs.setMaximumWidth(16777215)

        # Only the keyboard
        window.activateWindow()
        desk.go(object42)
        panel.details.setFocus()
        def press(key, keys=Qt.NoModifier):
            QTest.keyClick(panel.stack.currentWidget(), key, keys)
            desk.wait()
        press(Qt.Key_Down)
        chosen = panel.chosen()[0]['relativePath']
        press(Qt.Key_Return)
        check('стрелка и Enter отварят нощта', panel.relative == chosen in nights, panel.relative)
        press(Qt.Key_Left, Qt.AltModifier)
        check('Alt+← връща', panel.relative == object42, panel.relative)
        press(Qt.Key_Right, Qt.AltModifier)
        check('Alt+→ пак отваря', panel.relative == chosen, panel.relative)
        press(Qt.Key_Backspace)
        check('Backspace отива нагоре', panel.relative == object42, panel.relative)
        seen = []
        for number in (8, 3, 5, 6):
            press(getattr(Qt, f'Key_{number}'), Qt.ControlModifier | Qt.ShiftModifier)
            seen.append(panel.view)
        check('Ctrl+Shift+число сменя изгледа', seen == ['rows', 'medium', 'list', 'details'], seen)

        # The album
        desk.go(object42)
        panel.set_view('medium')
        desk.wait()
        heads = [e for e in panel.rows if e['kind'] == 'group']
        frames = [e for e in panel.rows if e['kind'] != 'group']
        check('албумът на обект показва всички кадри по нощи', [h['count'] for h in sorted(heads, key=lambda h: h['night']['name'])] == list(NIGHTS.values()) and len(frames) == 11, [h['count'] for h in heads])
        panel.activate(heads[0])
        check('затворена нощ скрива само своите', len(panel.rows) == 3 + 11 - heads[0]['count'], len(panel.rows))
        panel.activate(next(e for e in panel.rows if e['kind'] == 'group' and e['closed']))
        at = next(i for i, e in enumerate(panel.rows) if e.get('id') == first[0])
        panel.thumbs.clearSelection()
        panel.thumbs.item(at).setSelected(True)
        panel.decide('review')
        desk.wait()
        check('подбор направо от албума', panel.decisions.get(first[0]) == 'review' and [e['id'] for e in panel.chosen()] == [first[0]], panel.decisions.get(first[0]))
        desk.undo()
        check('и отмяната му', panel.decisions.get(first[0]) == 'approved')
        desk.go(telescope)
        check('албумът на телескопа е от обекти', sorted(desk.names()) == ['M31', 'M42'], desk.names())
        with catalog.store.db() as db:  # two stacks of the object, the newer one excluded
            row = dict(db.execute('SELECT * FROM files WHERE id=?', (first[0],)).fetchone())
        for ident, made in (('stack-old', '2026-10-02'), ('stack-new', '2026-10-20')):
            meta = dict(json.loads(row['meta']), kind='stack', created=made)
            with catalog.store.db() as db:
                db.execute('INSERT INTO files(id,archive,relative,size,mtime,added,fingerprint,meta) VALUES(?,?,?,?,?,?,?,?)', (ident, 'frames', f'{made}.fit', 1, 1, 1, None, json.dumps(meta)))
        name = json.loads(row['meta'])['object']
        check('картинката на обекта е последният му стак', catalog.browse.last_stacks({name}) == {name: 'stack-new'}, catalog.browse.last_stacks({name}))
        catalog.decide(['stack-new'], 'excluded')
        check('но не изключен', catalog.browse.last_stacks({name}) == {name: 'stack-old'})
        with catalog.store.db() as db:
            db.execute("DELETE FROM files WHERE id LIKE 'stack-%'")

        # The columns the user wants
        panel.set_view('details')
        desk.go(nights[0])
        custom = desk.app.settings.value.setdefault('preferences', {}).setdefault('customization', {})
        custom['hiddenColumns'] = ['+size', 'filter']
        panel.apply_columns()
        check('скрита и поискана колона', columns() == ['name', 'clock', 'exposure', 'judged', 'size'], columns())
        custom['hiddenColumns'] = []
        named = {}
        def menu(choose):
            """The right button on the header: the open menu is read, one of its columns chosen, and it is closed."""
            def act():
                opened = QApplication.activePopupWidget()
                named.update((a.text(), a) for a in opened.actions() if a.text())
                names = list(named)
                named[choose].trigger()
                named.clear()
                named.update(dict.fromkeys(names))
                opened.close()
            QTimer.singleShot(50, act)
            panel._columns_menu(QPoint(5, 5))
        menu('Размер')
        check('десният бутон предлага колоните на папката', list(named)[1:] == ['Име', 'Час', 'Експ.', 'Филтър', 'Подбор', 'Нощ', 'Променен', 'Тип', 'Размер'], list(named))
        menu('Филтър')
        check('и включва и изключва колона', columns() == ['name', 'clock', 'exposure', 'judged', 'size'] and custom['hiddenColumns'] == ['+size', 'filter'], (columns(), custom['hiddenColumns']))
        prefs = SettingsWindow(desk.app, panel)
        boxes = prefs.column_boxes
        check('настройките показват същото', boxes['size'].isChecked() and not boxes['filter'].isChecked() and not boxes['type'].isChecked())
        boxes['night'].setChecked(True)
        check('и записват същото', sorted(prefs._hidden_columns()) == ['+night', '+size', 'filter'], prefs._hidden_columns())
        prefs.close()
        custom['hiddenColumns'] = []
        panel.apply_columns()

        check('нищо не се оплака', not said, said)
        check('файловете са същите', len(desk.files()) == 13)
    finally:
        QThreadPool.globalInstance().waitForDone(10000)
        window.close()
        desk.app.close()
        shutil.rmtree(base, ignore_errors=True)
    print('\nПровалени: ' + ', '.join(failures) if failures else '\nВсички проверки минаха.')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
