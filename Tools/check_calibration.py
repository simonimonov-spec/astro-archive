"""Dark, flat and bias: which of them fit a night, where they stand and how they get there; off screen.

    python Tools/check_calibration.py [rules] [archive] [moving] [creating] [bringing] [window] [report]     (all of them without a name)

Works only in temporary folders with made-up frames. Checks:
  rules    what must be the same for a dark, a flat and a bias, the nearest date among several, and what is said
           when nothing fits or a header is silent;
  archive  the folders of „Калибрация“; an import sends them there, once, whatever archive was chosen; the old
           ones of „Неизвестен обект“ go there on request and come back with Ctrl+Z, byte for byte;
  moving   two sets of darks with the same names, a stop in the middle, a locked frame, and no „Калибрация“ yet;
  creating „Нов архив“ › „Калибрация“: its example and the archive made from it;
  bringing the import window asks once where „Калибрация“ is to be and shows its branch; frames from a telescope;
  window   the row above a night, its cards, and the folder they open;
  report   „Отчет за обект“ counts the same frames as the row above the night."""
from __future__ import annotations
import contextlib
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parent.parent)]
from PySide6.QtCore import Qt  # noqa: E402
from Backend.Archive import archives, calibration, templates  # noqa: E402
from check_cleanup import NONE, STEP, check, failures, world  # noqa: E402

CAMERA = dict(INSTRUME='ZWO ASI2600MC Pro', GAIN=100, OFFSET=50, XBINNING=1, YBINNING=1, SET_TEMP=-10.0)
SKY = dict(TELESCOP='RC8', FILTER='L-Pro')
NIGHT = 'RC8/M42/Наблюдателна нощ 2026-10-01'


def raw(width=4, **cards):
    """A small FITS file with these header cards (SET_TEMP is SET-TEMP; None leaves a card out)."""
    cards = {k.replace('_', '-'): v for k, v in cards.items() if v is not None}
    cards = dict(SIMPLE='T', BITPIX=8, NAXIS=2, NAXIS1=width, NAXIS2=3) | cards
    text = ''.join(f"{k:<8}= {v if k == 'SIMPLE' or not isinstance(v, str) else chr(39) + v + chr(39):>20}".ljust(80) for k, v in cards.items()) + 'END'.ljust(80)
    return (text + ' ' * (-len(text) % 2880)).encode('ascii') + b'\0' * 2880 + os.urandom(200)


def put(folder, name, count, kind, seconds, when, **more):
    """`count` frames of one session; `more` replaces what the camera writes."""
    folder.mkdir(parents=True, exist_ok=True)
    for n in range(count):
        cards = CAMERA | dict(IMAGETYP=kind, EXPTIME=float(seconds), DATE_OBS=f'{when}:{n:02}') | more
        (folder / f'{name}_{n + 1:03}.fit').write_bytes(raw(**cards))


def lights(root, **more):
    put(root / NIGHT, 'M42_300s', 3, 'Light', 300, '2026-10-01T20:00', **(SKY | dict(OBJECT='M42') | more))


@contextlib.contextmanager
def night(*sets, **more):
    """An archive with three lights of 300 s and these calibration frames: what is said about the night."""
    with world(0, 0) as (catalog, root, _, _):
        lights(root, **more)
        for at, (args, cards) in enumerate(sets):
            put(root / 'Cal' / str(at), f'cal{at}', *args, **cards)
        catalog.scan('frames', threading.Event(), STEP, wait=True)
        yield catalog, calibration.needs(catalog, 'frames', NIGHT)


def frames(*args, **cards):
    return args, cards


def one(found, kind):
    return next((n for n in found if n['kind'] == kind), None)


def told(need, label):
    return next((row for row in need['rows'] if row[0] == label), None)


def rules():
    good = frames(4, 'Dark', 300, '2026-09-05T12:00')
    with night(good, frames(5, 'Flat', 2, '2026-10-02T05:00', **SKY), frames(6, 'Bias', 0.001, '2026-09-05T13:00')) as (_, found):
        dark, flat, bias = (one(found, k) for k in ('dark', 'flat', 'bias'))
        check('подходящ dark, flat и bias', [(n['state'], n['count']) for n in (dark, flat, bias)] == [('fits', 4), ('fits', 5), ('fits', 6)], str(found)[:300])
        check('dark: казва за кои кадри е и всяко условие', dark['lights'] == 3 and dark['light']['exposure'] == 300 and all(row[2] in ('yes', 'info') for row in dark['rows']), dark['rows'])
        check('dark: датата и колко дни по-рано', dark['taken'] == '2026-09-05' and dark['days'] == 26, (dark['taken'], dark['days']))
    for name, cards, label in (('експозиция', dict(EXPTIME=120.0), 'Експозиция'), ('gain', dict(GAIN=0), 'Gain · offset'), ('offset', dict(OFFSET=10), 'Gain · offset'),
                               ('температура', dict(SET_TEMP=0.0), 'Температура'), ('binning', dict(XBINNING=2, YBINNING=2), 'Binning'), ('размер', dict(width=8), 'Размер')):
        with night(frames(4, 'Dark', 300, '2026-09-05T12:00', **cards)) as (_, found):
            dark = one(found, 'dark')
            check(f'dark с друго условие не става: {name}', dark['state'] == 'none' and told(dark, label)[2] == 'no', dark['rows'])
    with night(frames(4, 'Dark', 300, '2026-09-05T12:00', SET_TEMP=-10.3, TELESCOP='FMA180', FILTER='Ha')) as (_, found):
        check('dark: частта от градуса, телескопът и филтърът нямат значение', one(found, 'dark')['state'] == 'fits')
    for name, cards in (('телескоп', dict(TELESCOP='FMA180')), ('филтър', dict(FILTER='Ha')), ('binning', dict(XBINNING=2, YBINNING=2))):
        with night(frames(4, 'Flat', 2, '2026-10-02T05:00', **(SKY | cards))) as (_, found):
            check(f'flat с друго условие не става: {name}', one(found, 'flat')['state'] == 'none')
    with night(frames(4, 'Flat', 2, '2026-10-02T05:00', **(SKY | dict(GAIN=0, SET_TEMP=5.0)))) as (_, found):
        check('flat: gain и температурата нямат значение', one(found, 'flat')['state'] == 'fits')

    with night(frames(4, 'Flat', 2, '2026-09-12T20:00', **SKY), frames(5, 'Flat', 2, '2026-10-02T05:00', **SKY), frames(6, 'Flat', 2, '2026-11-20T20:00', **SKY)) as (_, found):
        flat = one(found, 'flat')
        check('от няколко се взима най-близката нощ', flat['count'] == 5 and flat['days'] == 0 and flat['others'] == ['2026-09-12', '2026-11-20'], flat)
    with night(frames(4, 'Dark', 60, '2026-09-05T12:00'), frames(4, 'Dark', 240, '2026-09-01T12:00')) as (_, found):
        dark = one(found, 'dark')
        check('няма подходящ: показва най-близкия', dark['state'] == 'none' and dark['count'] == 4 and '240 s' in told(dark, 'Експозиция')[1], dark['rows'])
    with night(frames(4, 'Dark', 300, '2026-09-05T12:00', OFFSET=None)) as (_, found):
        dark = one(found, 'dark')
        check('хедърът мълчи: неизвестно, не се брои за подходящ', dark['state'] == 'unsure' and told(dark, 'Gain · offset')[2] == 'unknown', dark['rows'])
    with night(frames(4, 'Flat', 2, '2026-10-02T05:00', FILTER='L-Pro')) as (_, found):
        check('flat без телескоп в хедъра: неизвестно', one(found, 'flat')['state'] == 'unsure' and told(one(found, 'flat'), 'Телескоп')[2] == 'unknown', one(found, 'flat')['rows'])
    with night(frames(4, 'Dark', 300, '2026-09-05T12:00', SET_TEMP=None, CCD_TEMP=21.0), SET_TEMP=None, CCD_TEMP=14.0) as (_, found):
        dark = one(found, 'dark')
        check('без охлаждане температурата само се показва', dark['state'] == 'fits' and told(dark, 'Температура')[2] == 'info', dark['rows'])
    with night(frames(4, 'Dark', 2, '2026-10-02T06:00'), frames(5, 'Flat', 2, '2026-10-02T05:00', **SKY)) as (_, found):
        check('dark flat: dark с експозицията на flat кадрите, вместо bias', one(found, 'darkflat')['count'] == 4 and not one(found, 'bias'), [n['kind'] for n in found])
    with night(frames(5, 'Flat', 2, '2026-10-02T05:00', **SKY)) as (_, found):
        check('липсва dark и bias: казва го', one(found, 'dark')['state'] == one(found, 'bias')['state'] == 'none' and one(found, 'dark')['count'] == 0)
    with night(frames(4, 'Dark', 300, '2026-09-05T12:00', INSTRUME='ZWO ASI533MC')) as (_, found):
        check('камера без нито един такъв кадър: нищо не се показва', found == [], found)
    with night(good) as (catalog, _):
        with catalog.store.db() as db:
            for (ident,) in db.execute("SELECT id FROM files WHERE c_kind='dark'").fetchall()[:3]:
                db.execute("INSERT INTO decisions VALUES(?,'excluded',0)", (ident,))
        check('изключените не се броят', one(calibration.needs(catalog, 'frames', NIGHT), 'dark')['count'] == 1)


def calibrated(catalog, root):
    """The archive „Калибрация“ beside the archive of the lights."""
    root.mkdir(exist_ok=True)
    catalog.settings.value['archives'].append(archives.normalize(dict(id='cal', name='Калибрация', type='frames', path=str(root), template='calibration',
                                                                      structure=templates.TEMPLATES['calibration']['structure'])))


def where(catalog, archive):
    with catalog.store.db() as db:
        return sorted(r[0] for r in db.execute('SELECT relative FROM files WHERE archive=? AND deleted=0', (archive,)))


def tree(*roots):
    return {str(p.relative_to(r)): hashlib.sha256(p.read_bytes()).hexdigest() for r in roots for p in r.rglob('*') if p.is_file() and not any(x.startswith('.') for x in p.relative_to(r).parts)}


def frames_of(files):
    """{name: contents} without the small files the program keeps beside a moved frame."""
    return {Path(name).name: value for name, value in files.items() if name.endswith('.fit')}


def session(folder):
    """One evening from the telescope: lights and all of their calibration."""
    put(folder / 'Light', 'M42_300s', 2, 'Light', 300, '2026-10-01T20:00', OBJECT='M42', **SKY)
    put(folder / 'Dark', 'd', 2, 'Dark', 300, '2026-10-02T06:00')
    put(folder / 'Flat', 'f', 2, 'Flat', 2, '2026-10-02T05:00', **SKY)
    put(folder / 'DarkFlat', 'df', 1, 'DARKFLAT', 2, '2026-10-02T05:30')
    put(folder / 'Bias', 'b', 1, 'Bias', 0.001, '2026-10-02T06:30')
    put(folder / 'Darks', 'silent', 1, None, 60, '2026-10-02T07:00')  # only its folder says what it is


CAM = 'ZWO ASI2600MC Pro'
PLACES = [f'{CAM}/Bias/G100 · O50/b_001.fit', f'{CAM}/Dark/2 s · G100 · O50 · -10 °C/df_001.fit', f'{CAM}/Dark/300 s · G100 · O50 · -10 °C/d_001.fit',
          f'{CAM}/Dark/300 s · G100 · O50 · -10 °C/d_002.fit', f'{CAM}/Dark/60 s · G100 · O50 · -10 °C/silent_001.fit',
          f'{CAM}/Flat/RC8 · L-Pro/Наблюдателна нощ 2026-10-01/f_001.fit', f'{CAM}/Flat/RC8 · L-Pro/Наблюдателна нощ 2026-10-01/f_002.fit']
LIGHTS = [f'{NIGHT}/M42_300s_001.fit', f'{NIGHT}/M42_300s_002.fit']


def archive():
    from Backend.Archive.editing import ArchiveEditor
    with world(0, 0) as (catalog, root, source, _):
        session(source)
        given = sorted(str(p) for p in source.rglob('*.fit'))
        before = catalog.import_files(given, NONE, STEP, forced_archive='frames', mode='copy')
        check('без „Калибрация“ внасянето е както досега', not before['errors'] and len(where(catalog, 'frames')) == 9)
        catalog.wait_verified(60)
        calibrated(catalog, root.parent / 'Calibration')
        cal = root.parent / 'Calibration'
        again = catalog.import_files(given, NONE, STEP, forced_archive='frames', mode='copy', gather=True)
        check('каквото вече е при кадрите, не се внася втори път', len(again['duplicates']) == 9 and not where(catalog, 'cal'), again)

        editor, start = ArchiveEditor(catalog), tree(root, cal)
        plan = editor.gather_calibration('frames')
        check('местят се само калибрационните', plan['moves'] == 6, plan['moves'])
        done = editor.commit(plan['token'], NONE, STEP, True)
        silent = [p for p in PLACES if 'silent' not in p]
        check('старите отиват по местата си', where(catalog, 'cal') == silent, where(catalog, 'cal'))
        check('светлите кадри не мърдат', [p for p in where(catalog, 'frames') if 'M42_' in p] == LIGHTS)
        check('кадрите са същите байт по байт', frames_of(tree(root, cal)) == frames_of(start))
        editor.undo(done['archiveId'], done['token'], NONE, STEP)
        check('Ctrl+Z връща всичко както беше', tree(root, cal) == start and not where(catalog, 'cal'), set(tree(root, cal)) ^ set(start))

    for name, options in (('избран архив', dict(forced_archive='frames', gather=True)), ('без избран архив', {})):
        with world(0, 0) as (catalog, root, source, _):
            session(source)
            calibrated(catalog, root.parent / 'Calibration')
            given = sorted(str(p) for p in source.rglob('*.fit'))
            result = catalog.import_files(given, NONE, STEP, mode='move', **options)
            check(f'внасяне, {name}: всяко на мястото си', not result['errors'] and where(catalog, 'cal') == PLACES and where(catalog, 'frames') == LIGHTS, result['errors'] or where(catalog, 'cal'))
            check(f'внасяне, {name}: преместените ги няма в източника', not any(source.rglob('*.fit')))
            check('след пълно четене местата и видът са същите', catalog.scan('cal', NONE, STEP, wait=True) is not None and where(catalog, 'cal') == PLACES)
            found = calibration.needs(catalog, 'frames', NIGHT)
            check('нощта намира своите', [(n['kind'], n['state']) for n in found] == [('dark', 'fits'), ('flat', 'fits'), ('darkflat', 'fits')], [(n['kind'], n['state'], n['rows']) for n in found])
    with world(0, 0) as (catalog, root, source, _):
        session(source)
        calibrated(catalog, root.parent / 'Calibration')
        hand, plugin = (str(source / 'Dark' / f'd_00{n}.fit') for n in (1, 2))
        catalog.import_files([hand], NONE, STEP, forced_archive='frames', mode='copy', placements={hand: dict(object='Мой обект')}, gather=True)
        check('подреден на ръка кадър отива където е сложен', not where(catalog, 'cal') and 'Мой обект' in where(catalog, 'frames')[0], where(catalog, 'frames'))
        catalog.import_files([plugin], NONE, STEP, forced_archive='frames', mode='copy')
        check('плъгин с право за един архив не пише в друг', not where(catalog, 'cal') and len(where(catalog, 'frames')) == 2)
        put(source / 'Flat', 'light', 1, 'Light', 300, '2026-10-01T21:00', OBJECT='M42', **SKY)
        light = str(source / 'Flat' / 'light_001.fit')
        catalog.import_files([light], NONE, STEP, forced_archive='frames', mode='copy', gather=True)
        check('светъл кадър в папка „Flat“ си остава светъл', f'{NIGHT}/light_001.fit' in where(catalog, 'frames'), where(catalog, 'frames'))
        refused = catalog.import_files([str(source / 'Light' / 'M42_300s_001.fit')], NONE, STEP, forced_archive='cal', mode='copy')
        check('в „Калибрация“ не влиза светъл кадър', not where(catalog, 'cal') and len(refused['errors']) == 1, refused)


def moving():
    """The old frames of „Неизвестен обект“: what can go wrong on their way."""
    from Backend.Archive.editing import ArchiveEditor
    def sets(folder):
        for name, day in (('A', '2026-07-05'), ('B', '2026-09-05')):
            put(folder / name, 'Dark', 3, 'Dark', 300, day + 'T12:00')
        return sorted(map(str, folder.rglob('*.fit')))
    names = [f'{CAM}/Dark/300 s · G100 · O50 · -10 °C/Dark_00{n}{more}.fit' for n in (1, 2, 3) for more in (' (2)', '')]
    with world(0, 0) as (catalog, root, source, _):
        calibrated(catalog, root.parent / 'Calibration')
        catalog.import_files(sets(source), NONE, STEP, forced_archive='frames', mode='copy', gather=True)
        check('внасяне: еднакви имена от два дни, нищо не се губи', where(catalog, 'cal') == names, where(catalog, 'cal'))
    with world(0, 0) as (catalog, root, source, _):
        catalog.import_files(sets(source), NONE, STEP, forced_archive='frames', mode='copy')
        cal = root.parent / 'Calibration'
        calibrated(catalog, cal)
        catalog.wait_verified(60)
        editor, start, old, steps, stop = ArchiveEditor(catalog), tree(root, cal), where(catalog, 'frames'), [], threading.Event()
        def step(*args):
            steps.append(args)
            if len(steps) == 3:
                stop.set()
        try:
            editor.commit(editor.gather_calibration('frames')['token'], stop, step, True)
            stopped = False
        except InterruptedError:
            stopped = True
        check('спиране по средата: всичко се връща', stopped and tree(root, cal) == start and where(catalog, 'frames') == old and not where(catalog, 'cal'), where(catalog, 'cal'))
        with catalog.store.db() as db:
            ident = db.execute("SELECT id FROM files WHERE archive='frames' ORDER BY relative LIMIT 1").fetchone()[0]
        catalog.set_file_lock([ident], True, confirmed=True)
        try:
            editor.commit(editor.gather_calibration('frames')['token'], NONE, STEP, True)
            said = ''
        except ValueError as error:
            said = str(error)
        check('заключен кадър: казва го и не мести нищо', 'заключени' in said and tree(root, cal) == start, said)
        catalog.set_file_lock([ident], False, confirmed=True)
        editor.commit(editor.gather_calibration('frames')['token'], NONE, STEP, True)
        check('местене: еднакви имена от два дни, нищо не се губи', where(catalog, 'cal') == names and not where(catalog, 'frames'), where(catalog, 'cal'))
    with desk() as (it, base):
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        app, panel, place = it.app, it.panel, base / 'Library'
        place.mkdir()
        app.catalog.import_files(sets(base / 'Night'), NONE, STEP, forced_archive='frames', mode='copy')
        panel.load()
        panel.go('frames', '')
        it.wait()
        for folder in ('', str(place)):
            with patch.object(QMessageBox, 'question', staticmethod(lambda *a, **k: QMessageBox.Yes)), patch.object(QFileDialog, 'getExistingDirectory', staticmethod(lambda *a, **k: folder)):
                panel.gather_calibration()
            it.wait()
            library = calibration.home(app.settings.value['archives'])
            if folder:
                check('без архив „Калибрация“ първо пита за папка и после мести', library and where(app.catalog, library) == names and len(list(place.rglob('*.fit'))) == 6, library)
            else:
                check('отказ от папката: нищо не се мести', library is None and len(where(app.catalog, 'frames')) == 6, library)


@contextlib.contextmanager
def desk():
    """A program with one archive and its panel, off screen."""
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    from check_explorer import Desk
    with tempfile.TemporaryDirectory(prefix='astro-calibration-check-', ignore_cleanup_errors=True) as folder:
        it = Desk(Path(folder), [])
        try:
            yield it, Path(folder)
        finally:
            it.window.close()
            it.app.close()


def creating():
    """The window „Нов архив“."""
    with desk() as (it, base):
        from Interface import archive_create, archive_signs
        used = []
        def icon(kind, *rest, real=archive_signs.icon):
            used.append(kind)
            return real(kind, *rest)
        page = archive_create.NewPage(it.app)
        row = next(i for i, t in enumerate(page.templates) if t.get('id') == 'calibration')
        with patch.object(archive_signs, 'icon', icon):
            page.list.setCurrentRow(row)
            kinds_shown = ' '.join(page.app.structure_example(dict(structure=page.template()['structure'], accepts=page.accepts()))['paths'])
            page.formats['raw'].setChecked(False)  # a photo camera writes no gain, telescope or filter
        shown = []
        def walk(item, depth):
            for at in range(item.childCount()):
                shown.append((depth, item.child(at).text(0)))
                walk(item.child(at), depth + 1)
        walk(page.tree.topLevelItem(0), 0)
        names = [text for _, text in shown]
        check('архивът се казва „Калибрация“', page.name.text() == 'Калибрация', page.name.text())
        check('примерът е с dark, flat и bias, не със снимки', {'Dark', 'Flat', 'Bias'} <= set(names) and 'Light' not in kinds_shown and not any('Неизвест' in n for n in names), shown)
        check('в примера са и условията', {'300 s · G100 · O50 · -10 °C', 'G100 · O50', 'Рефрактор 80 · L'} <= set(names), names)
        check('знаците в примера са на dark, flat и bias', {'dark', 'flat', 'bias'} <= set(used) and 'object' not in used, used)
        page.storage.button(1).setChecked(True)
        made = page.archive()
        check('програмата го познава като място за тях', calibration.home([archives.normalize(dict(made, id='x', path=str(base)))]) == 'x', made)
        page.close()


def bringing():
    """The import window and the telescope."""
    with desk() as (it, base):
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        from Interface.import_dialog import ImportDialog
        app, source, place, asked = it.app, base / 'Night', base / 'Library', []
        session(source)
        place.mkdir()
        (place / 'notes.txt').write_text('mine', encoding='utf-8')
        def until(done):
            end = time.monotonic() + 20
            while not done() and time.monotonic() < end:
                it.qt.processEvents()
                time.sleep(.01)
        def window(answer, tick=False):
            """The import window over the night, with this answer when it asks about the archive."""
            def press(box):
                asked.append(box.text())
                if tick:
                    box.checkBox().setChecked(True)
                next(b for b in box.buttons() if b.text() == answer).click()
            with patch.object(QMessageBox, 'exec', press), patch.object(QFileDialog, 'getExistingDirectory', staticmethod(lambda *a, **k: str(place))):
                dialog = ImportDialog(app, 'frames', [str(source)], it.window)
                until(lambda: dialog.files and dialog.ok.isEnabled())
            return dialog
        def branches(dialog):
            return sorted({' › '.join(path) for path in dialog.folders if len(path) == 1})
        library = lambda: calibration.home(app.settings.value['archives'])

        dialog = window('Остави ги тук')
        check('първия път пита за архив „Калибрация“', len(asked) == 1 and not library(), asked)
        check('„Остави ги тук“: списъкът е както досега', branches(dialog) == ['RC8', CAM], branches(dialog))
        dialog.reject()
        window('Остави ги тук', tick=True).reject()
        window('').reject()
        check('„Не питай повече“ се помни', len(asked) == 2, asked)
        app.preference('calibrationAsk', True, True)

        dialog = window('Избери папка…')
        made = app.settings.archive(library())
        check('архивът е в нова папка, чуждите файлове не са вътре', Path(made['path']) == place / 'Калибрация' and made['name'] == 'Калибрация', made)
        check('калибрационните стоят в свой клон', branches(dialog) == ['RC8', 'Калибрация'] and ('Калибрация', CAM, 'Dark', '300 s · G100 · O50 · -10 °C') in dialog.folders, list(dialog.folders))
        check('никой не чака данни', not any(f['missing'] for f in dialog.files.values()), [(f['name'], f['missing']) for f in dialog.files.values()])
        rows = {dialog.files[i.data(0, Qt.UserRole)]['name']: i for i in dialog.table.findItems('*', Qt.MatchWildcard | Qt.MatchRecursive) if i.data(0, Qt.UserRole) is not None}
        light = dialog.folders[('RC8', 'M42')]
        check('кадър се изнася оттам с влачене', dialog.move_frames([rows['b_001.fit']], light) and rows['b_001.fit'].parent().path_parts[:2] == ('RC8', 'M42'), rows['b_001.fit'].parent().path_parts)
        dialog._undo()
        dialog.ok.click()
        until(lambda: not dialog.task)
        it.wait()
        check('внасянето следва прозореца', where(app.catalog, library()) == PLACES and where(app.catalog, 'frames') == LIGHTS, (dialog.result, where(app.catalog, library())))
        check('вече има архив: не пита', window('') and len(asked) == 3, asked)

        more = base / 'Telescope'
        put(more / 'M33', 'd', 1, 'Dark', 120, '2026-10-03T06:00')
        put(more / 'M33', 'm', 1, 'Light', 120, '2026-10-02T21:00', OBJECT='M33', **SKY)
        for name, options in (('без избран архив', {}), ('в избран архив', dict(archiveId='frames'))):
            summary = app.wait_task(app.call('archive.sources.open', dict(kind='folder', path=str(more))))
            report = app.wait_task(app.call('archive.sources.import', dict(token=summary['token'], options=dict(preset='frames', **options))))
            it.wait()
            check(f'от телескоп, {name}: dark отива в „Калибрация“', not report['errors'] and sum('120 s' in p for p in where(app.catalog, library())) == 1 and not any('/d_' in p for p in where(app.catalog, 'frames')),
                  (report['errors'], where(app.catalog, 'frames')))


def window():
    """The row above a night, its cards, and the lists of the archive for calibration."""
    with desk() as (it, base):
        from PySide6.QtWidgets import QMessageBox
        app, panel, source = it.app, it.panel, base / 'Night'
        session(source)
        put(source / 'Light', 'M42_60s', 1, 'Light', 60, '2026-10-01T22:00', OBJECT='M42', **SKY)
        put(source / 'Dark120', 'd120', 3, 'Dark', 120, '2026-09-05T12:00')
        given = sorted(str(p) for p in source.rglob('*.fit') if 'silent' not in p.name)
        app.catalog.import_files(given, NONE, STEP, forced_archive='frames', mode='copy')
        app.catalog.wait_verified(30)
        def chips(folder, archive='frames'):
            panel.go(archive, folder)
            it.wait()
            return [chip.text() for chip in panel.needs.chips] if panel.needs.isVisible() else []

        row = ['Dark 300 s · 2', 'Dark 60 s · няма', 'Flat L-Pro · 2', 'Dark flat 2 s · 1']
        check('нощта казва какво има за нея, и без отделен архив', chips(NIGHT) == row, chips(NIGHT))
        check('другаде редът го няма', not chips('RC8/M42') and not chips('') and not chips(f'{CAM}/Неизвестен обект/Наблюдателна нощ 2026-10-01'), chips('RC8/M42'))

        (base / 'Calibration').mkdir()
        app.create_calibration(str(base / 'Calibration'))
        library = calibration.home(app.settings.value['archives'])
        panel.load()
        it.wait()
        with patch.object(QMessageBox, 'question', staticmethod(lambda *a, **k: QMessageBox.Yes)):
            panel.gather_calibration()
        it.wait()
        check('„Премести…“ ги изнася от „Неизвестен обект“', len(where(app.catalog, library)) == 9 and len(where(app.catalog, 'frames')) == 3, where(app.catalog, 'frames'))
        check('празните папки не остават', not (it.root / CAM).exists() and (it.root / 'RC8' / 'M42').is_dir(), sorted(p.name for p in it.root.iterdir()))
        check('редът в нощта е същият', chips(NIGHT) == row, chips(NIGHT))

        def card(at):
            panel.needs.chips[at].click()
            it.qt.processEvents()
            return panel.needs.card
        shown = card(0)
        check('карта с подходящ', shown.isVisible() and shown.title.text() == 'Dark за 2 кадъра по 300 s' and shown.verdict.text() == '2 подходящи кадъра' and ('Експозиция', '300 s', '✓') in shown.lines
              and ('Температура', '−10 °C', '✓') in shown.lines and ('Снети', 'същата нощ', '') in shown.lines, (shown.title.text(), shown.verdict.text(), shown.lines))
        ground = shown.grab().toImage().pixelColor(165, 4)
        check('картата има плътен фон', ground.alpha() == 255 and ground.lightness() > 0, ground.getRgb())
        shown = card(1)
        check('карта без подходящ казва какво пречи', shown.title.text() == 'Dark за 1 кадър по 60 s' and shown.verdict.text() == 'Няма подходящ. Най-близкият е:' and ('Експозиция', '120 s, а трябва 60 s', '≠') in shown.lines, (shown.title.text(), shown.verdict.text(), shown.lines))
        shown = card(2)
        check('карта за flat', shown.title.text() == 'Flat за филтър L-Pro' and ('Телескоп', 'RC8', '✓') in shown.lines and ('Снети', 'същата нощ', '') in shown.lines, (shown.title.text(), shown.lines))
        shown.button.click()
        it.wait()
        check('„Покажи кадрите“ отваря папката им', (panel.archive, panel.relative) == (library, f'{CAM}/Flat/RC8 · L-Pro/Наблюдателна нощ 2026-10-01') and not shown.isVisible(), (panel.archive, panel.relative))
        check('в самата „Калибрация“ ред няма', not panel.needs.isVisible())

        panel.go(library, f'{CAM}/Dark')
        it.wait()
        head = [panel.details.headerItem().text(at) for at in range(panel.details.columnCount()) if not panel.details.isColumnHidden(at)]
        cells = [[panel.text(e, at) for at in range(panel.details.columnCount()) if not panel.details.isColumnHidden(at)][:6] for e in panel.rows]
        check('папката Dark показва условията в колони', head[:6] == ['Експозиция', 'Кадри', 'Gain', 'Offset', 'Темп.', 'Снети'], head)
        check('редовете са по експозиция', cells == [['2 s', '1', '100', '50', '−10 °C', '2 окт 2026'], ['120 s', '3', '100', '50', '−10 °C', '5 сеп 2026'], ['300 s', '2', '100', '50', '−10 °C', '2 окт 2026']], cells)
        check('долу пише колко експозиции има', panel.footer.text() == '3 експозиции · 6 кадъра', panel.footer.text())
        check('знаците са по вид', [panel.role(e) for e in panel.rows] == ['dark'] * 3, [panel.role(e) for e in panel.rows])

        panel.go('frames', NIGHT)
        it.wait()
        wide, least = panel.needs.height(), panel.minimumSizeHint().width()
        panel.needs.hide()
        check('редът не прави лентата по-широка', panel.minimumSizeHint().width() == least, (least, panel.minimumSizeHint().width()))
        panel.needs.show()
        panel.resize(least, 700)
        it.wait()
        check('в тясна лента редът продължава отдолу', panel.needs.height() > wide and all(c.geometry().right() < panel.width() for c in panel.needs.chips), (wide, panel.needs.height()))
        it.undo()
        check('Ctrl+Z ги връща', len(where(app.catalog, 'frames')) == 12 and not where(app.catalog, library), where(app.catalog, library))


def report():
    """The calibration frames in the report of an object."""
    from Backend.Analysis import object_report
    def counted(*sets, stack=None, **more):
        """(darks, flats, flatDarks, bias) of the night with these sets, and what the row above it says."""
        with world(0, 0) as (catalog, root, _, _):
            if stack:
                put(root / NIGHT, 'M42_stack', 1, 'Light', 300, '2026-10-01T20:00', **(SKY | dict(OBJECT='M42', STACKCNT=40, width=8) | stack))
            else:
                lights(root, **more)
            for at, (args, cards) in enumerate(sets):
                put(root / 'Cal' / str(at), f'cal{at}', *args, **cards)
            catalog.scan('frames', threading.Event(), STEP, wait=True)
            made = object_report.report(catalog.store, 'M42')
            row = {n['kind']: n['count'] for n in calibration.needs(catalog, 'frames', NIGHT) if n['state'] == 'fits'}
            return [tuple(r[k] for k in object_report.CALIBRATION) for r in made['rows']], (row.get('dark', 0), row.get('flat', 0), row.get('darkflat', 0), row.get('bias', 0)), made['stacks']
    dark, flat, bias = (4, 'Dark', 300, '2026-09-05T12:00'), (3, 'Flat', 2, '2026-10-02T05:00'), (5, 'Bias', .001, '2026-09-05T13:00')
    found, row, _ = counted((dark, {}), (flat, SKY), (bias, {}))
    check('dark и bias без телескоп в хедъра се броят по камера', found == [(4, 3, 0, 5)] and row == (4, 3, 0, 5), (found, row))
    found, row, _ = counted((dark, {}), ((6, 'Dark', 300, '2026-07-05T12:00'), {}), (flat, SKY), ((7, 'Flat', 2, '2026-09-13T05:00'), SKY))
    check('от няколко комплекта се брои само най-близкият', found == [(4, 3, 0, 0)] and row[:2] == (4, 3), (found, row))
    found, row, _ = counted((dark, dict(SET_TEMP=-20.)), ((6, 'Dark', 300, '2026-07-05T12:00'), dict(OFFSET=10)))
    check('друга температура и друг offset не се броят', found == [(0, 0, 0, 0)], (found, row))
    found, row, _ = counted((dark, dict(INSTRUME='ZWO ASI533MC Pro', TELESCOP='RC8')), (flat, SKY | dict(INSTRUME='ZWO ASI533MC Pro')))
    check('друга камера на същия телескоп не се брои', found == [(0, 0, 0, 0)], (found, row))
    found, row, _ = counted((dark, dict(INSTRUME=None, TELESCOP='RC8')), ((6, 'Dark', 300, '2026-10-01T12:00'), dict(INSTRUME=None, TELESCOP='Other')), INSTRUME=None)
    check('без камера в хедъра решава телескопът', found == [(4, 0, 0, 0)], (found, row))
    found, row, _ = counted((dark, dict(OFFSET=None)), (flat, SKY | dict(OFFSET=None)), (bias, dict(OFFSET=None)), OFFSET=None)
    check('каквото камерата не записва, не пречи (Seestar няма offset)', found == [(4, 3, 0, 5)], (found, row))
    found, row, _ = counted((flat, SKY | dict(GAIN=0)), (bias, dict(GAIN=0)), ((2, 'Bias', .001, '2026-10-01T13:00'), {}))
    check('bias е за flat кадрите', found == [(0, 3, 0, 5)] and row == (0, 3, 0, 5), (found, row))
    found, row, stacks = counted((dark, {}), (flat, SKY), (bias, {}), stack=dict(OBJECT='M42'))
    check('при стак размерът може да е друг', stacks and found == [(4, 3, 0, 5)], (found, stacks))


PARTS = dict(rules=rules, archive=archive, moving=moving, creating=creating, bringing=bringing, window=window, report=report)


def main():
    for name in sys.argv[1:] or PARTS:
        PARTS[name]()
    print('\nПровалени: ' + ', '.join(failures) if failures else '\nВсички проверки минаха.')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
