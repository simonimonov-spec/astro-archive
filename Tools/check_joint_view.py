"""The archives of another computer in one list with the own ones, as the window shows them, off screen.

    .runtime/python/python.exe -B Tools/check_joint_view.py

The other computer is a second program in the same temporary folder; its „network“ is a function that copies files."""
from __future__ import annotations
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_explorer import Desk, answers, check, failures, said  # noqa: E402
import numpy as np  # noqa: E402
from astropy.io import fits as pyfits  # noqa: E402
from PySide6.QtCore import QEvent, QPoint, Qt, QThreadPool  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from Backend.Archive.foreign import Foreign  # noqa: E402
from Backend.Foundation.runtime import Store  # noqa: E402
from Core.app import App  # noqa: E402
from Interface import archive_menu  # noqa: E402
from Interface.archive_list import COLUMNS, PLACE  # noqa: E402
from Interface.settings_window import SettingsWindow  # noqa: E402
from Interface.worker import busy  # noqa: E402

OWNER = 'sharing-test'
Foreign.KEEP_FREE = 10**8


def sky(path, thing, night):
    header = pyfits.Header({'OBJECT': thing, 'TELESCOP': 'Seestar S50', 'DATE-OBS': f'{night}T22:00:00', 'EXPTIME': 10., 'FILTER': 'LP'})
    pixels = np.random.default_rng(len(path.name) + ord(path.stem[-1])).normal(1000, 20, (120, 160)).astype(np.uint16)
    pyfits.PrimaryHDU(pixels, header).writeto(path)


def other_computer(base, source):
    """Its archive: two of the nights are also here, and one of the files."""
    for folder in ('Data', 'Plugins', 'Archive', 'New'):
        (base / folder).mkdir(parents=True)
    app = App(store=Store(base / 'Data'), plugin_folder=base / 'Plugins')
    app.save_settings(dict(archives=[dict(a, path=str(base / 'Archive')) if a['id'] == 'frames' else a for a in app.settings.value['archives']]))
    shutil.copy2(source / 'light_0.fit', base / 'New')
    for name, thing, night in (('theirs_1', 'M42', '2026-10-01'), ('theirs_2', 'M42', '2026-10-02'), ('theirs_3', 'NGC7000', '2026-10-02')):
        sky(base / 'New' / f'{name}.fit', thing, night)
    report = app.catalog.import_files(sorted((base / 'New').iterdir()), threading.Event(), lambda *a: None, forced_archive='frames')
    assert len(report['imported']) == 4, report
    return app


def connect(desk, host):
    """What the sharing plugin does: the connection, the archive and its catalogue."""
    services, brought = desk.app.plugins.archive_services, []
    blob = desk.app.plugins.settings_path(OWNER).parent / 'catalog.gz'
    places = {key: Path(place) for key, place, _, _ in host.catalog.foreign.export('frames', blob)['files']}
    def fetch(archive, files, cancel, told):
        for key, target, _, _ in files:
            shutil.copy2(places[key], target)
            brought.append(key)
    link = dict(fetch=fetch, refresh=lambda *a: None, send=lambda *a: [])
    services.share(OWNER, 'share-connect', link)
    own = next(a['name'] for a in desk.app.settings.value['archives'] if a['id'] == 'frames')
    ident = services.share(OWNER, 'share-attach', dict(source='peer/frames', name=f'Обсерватория · {own}', kind='frames'))['id']
    services.share(OWNER, 'share-sync', dict(id=ident, file=str(blob)))
    return services, ident, brought, link


def main(base):
    answers()
    (base / 'here').mkdir()
    desk = Desk(base / 'here', ['M42', 'M42', 'M31'], window=True)
    host = other_computer(base / 'there', base / 'here' / 'Source')
    panel, window, catalog = desk.panel, desk.window, desk.app.catalog
    try:
        services, away, brought, link = connect(desk, host)

        def settle():
            end, calm = time.monotonic() + 15, 0  # the event of the change is heard, its timer goes off, and what is read late comes
            while calm < 60 and time.monotonic() < end:
                QApplication.processEvents()
                time.sleep(.01)
                calm = 0 if busy() or panel.changed.isActive() or panel.awaited or panel._ticket else calm + 1

        def until(what):
            end = time.monotonic() + 10
            while not what() and time.monotonic() < end:
                QApplication.processEvents()
                QApplication.sendPostedEvents(None, QEvent.DeferredDelete)  # a closed window goes, as in the running program
                time.sleep(.01)

        def rows():
            return {e['name']: panel.text(e, PLACE['where']) for e in panel.rows if e['kind'] != 'group'}

        def columns():
            return [key for key, at in PLACE.items() if not panel.details.isColumnHidden(at)]

        def choose(*names):
            panel.fill([])
            panel._choose(panel.stack.currentWidget(), [i for i, e in enumerate(panel.rows) if e['name'] in names])
            desk.wait()

        def enabled():
            return [name for name in ('cut', 'copy', 'rename', 'group', 'trash') if getattr(panel, 'b_' + name).isEnabled()]

        def menu():
            return {a.text().partition('\t')[0]: a.isEnabled() for a in archive_menu.build(panel, panel.chosen()).actions() if a.text()}

        tops = lambda: [panel.tree.topLevelItem(i).text(0) for i in range(panel.tree.topLevelItemCount())]
        settle()
        check('докато не е поискано, архивите са отделни и няма „Къде“', len(tops()) == 2 and 'where' not in columns(), (tops(), columns()))
        services.share(OWNER, 'share-together', dict(on=True))
        settle()
        check('заедно са един архив с колона „Къде“', len(tops()) == 1 and 'where' in columns(), (tops(), columns()))
        telescope = next(iter(rows()))
        check('телескопът е и на двете места', rows() == {telescope: 'Локален + Обсерватория'}, rows())

        panel.activate(panel.rows[0])
        desk.wait()
        objects = panel.relative
        check('обектите казват къде са', rows() == {'M42': 'Локален + Обсерватория', 'M31': 'Локален', 'NGC7000': 'Обсерватория'}, rows())
        shown = [key for key in columns()]
        check('„Къде“ стои точно преди „Филтри“', shown.index('filter') - shown.index('where') == 1 and [k for k, _ in COLUMNS].index('filter') - PLACE['where'] == 1, shown)
        m42 = next(e for e in panel.rows if e['name'] == 'M42')
        check('сборът брои еднаквия файл веднъж', (m42['details']['frames'], panel.facts[m42['relativePath']]['nights']) == (4, 2), (m42['details']['frames'], panel.facts))
        panel.set_sort('where', True)
        check('сортиране по място: моите, общите, чуждите', list(rows()) == ['M31', 'M42', 'NGC7000'], list(rows()))
        panel.set_group('where')
        check('групи по място', [e['displayName'] for e in panel.rows if e['kind'] == 'group'] == ['Локален', 'Локален + Обсерватория', 'Обсерватория'], [e['displayName'] for e in panel.rows])
        panel.set_group('')
        panel.set_sort('name', True)
        choose('M42')
        check('избраната обща папка дава всеки кадър веднъж', len(panel.chosen_files()) == 4, panel.chosen_files())
        choose('NGC7000')
        check('чужд обект само се копира', enabled() == ['copy'] and not {'В кошчето', 'Изрежи', 'Преименувай'} & set(menu()), (enabled(), menu()))
        choose('M31')
        check('с моя се прави всичко', enabled() == ['cut', 'copy', 'rename', 'group', 'trash'] and 'В кошчето' in menu(), (enabled(), menu()))
        choose('M31', 'NGC7000')
        check('със смесен избор нищо не се мести и копира', enabled() == [] and menu()['Копирай'] is False and 'В кошчето' not in menu(), (enabled(), menu()))
        check('и не се дава на други програми', not panel._files_data(panel.chosen()).hasUrls())

        ngc = next(e for e in panel.rows if e['name'] == 'NGC7000')
        panel.activate(ngc)
        desk.wait()
        check('чужда папка се отваря в своя архив', panel.archive == away and panel.joined and set(rows().values()) == {'Обсерватория'} and 'where' in columns(), (panel.archive, rows()))
        check('дървото я показва под моя архив', panel.tree.currentItem() and panel.tree.currentItem().data(0, Qt.UserRole) == (away, ngc['relativePath']), panel.tree.currentItem() and panel.tree.currentItem().text(0))
        panel.up()
        desk.wait()
        check('нагоре пак са всички', panel.archive == 'frames' and len(rows()) == 3, rows())

        panel.go('frames', m42['relativePath'])
        desk.wait()
        night = next(e['relativePath'] for e in panel.rows if e['name'].endswith('2026-10-01'))
        panel.go('frames', night)
        desk.wait()
        files = rows()
        check('еднаквият кадър е един ред с двете места', sorted(files.values()) == ['Локален', 'Локален + Обсерватория', 'Обсерватория'], files)
        theirs = next(name for name, where in files.items() if where == 'Обсерватория')
        before = sorted(p.name for p in desk.root.rglob('*.fit')), [r['id'] for r in host.catalog.query()]
        choose(theirs)
        panel.b_trash.click(), panel.b_rename.click(), panel.b_cut.click()
        desk.wait()
        check('кошче, име и изрязване не пипат чуждия кадър', (sorted(p.name for p in desk.root.rglob('*.fit')), [r['id'] for r in host.catalog.query()]) == before)
        panel.dragged = panel.chosen()
        check('влачен в същата папка не тръгва да се тегли', panel._drop_place(panel.details, QPoint(5, 5000)) is None and not brought)
        panel.dragged = [e for e in panel.rows if e['kind'] != 'folder']
        check('смесен избор не се пуска в папка', panel._drop_place(panel.details, QPoint(5, 5000)) is None)
        panel.dragged = []
        check('общ кадър е моят', next(e for e in panel.rows if e.get('also'))['archiveId'] == 'frames' and len(panel.chosen_ids()) == 1)
        panel.set_view('rows'), desk.wait()
        panel.set_view('large'), desk.wait()
        check('картинките не теглят нищо', not brought)
        panel.set_view('details'), desk.wait()

        panel.search.setText('M42')
        end = time.monotonic() + 10
        while not panel.found and time.monotonic() < end:
            QApplication.processEvents()
            time.sleep(.01)
        check('търсенето намира и на двете места', {'Локален', 'Обсерватория', 'Локален + Обсерватория'} <= set(rows().values()) and panel.found_total == len(panel.found), (rows(), panel.found_total))
        panel.search.clear()
        desk.wait()

        panel.go('frames', m42['relativePath'])
        desk.wait()
        panel.set_view('large')
        desk.wait()
        check('албумът събира нощите с кадрите им', sorted(len(f) for f in panel.inside.values()) == [1, 3], {k: len(v) for k, v in panel.inside.items()})
        panel.set_view('details')
        panel.go('frames', night)
        desk.wait()

        choose(theirs)
        panel.activate(panel.chosen()[0], builtin=True)
        desk.wait()
        check('чужд кадър се отваря', len(brought) == 1 and not said, said)
        panel._put('copy', away, [e['relativePath'] for e in panel.chosen()], 'frames', '')
        desk.wait()
        settle()
        check('копиран при мен вече е и на двете места', rows()[theirs] == 'Локален + Обсерватория', rows())

        # A frame on a slow line: first its small copy, then the file in its place.
        later, late = [r['id'] for r in catalog.query(dict(archive=away)) if 'theirs_' in r['relative'] and not catalog.here(r['id'])], threading.Event()
        def slowly(archive, files, cancel, told):
            while not late.wait(.01):
                if cancel is not None and cancel.is_set():
                    raise InterruptedError('спряно')
            if services.broken:
                raise OSError('Компютърът не е достъпен.')
            link['fetch'](archive, files, cancel, told)
        def glance(archive, file):
            with pyfits.open(places[file[0]]) as whole:
                data, header = whole[0].data, whole[0].header
            pyfits.HDUList([pyfits.PrimaryHDU(data[::2, ::2], header), pyfits.ImageHDU(data[::4, ::4])]).writeto(file[1])
            return True
        places = {key: Path(place) for key, place, _, _ in host.catalog.foreign.export('frames', base / 'places.gz')['files']}
        services.broken = False
        services.share(OWNER, 'share-connect', dict(link, fetch=slowly, glance=glance))
        buttons = lambda w: {b.isEnabled() for b in (w.b_one, w.b_tiles, w.b_copy)}
        brought.clear()
        shown = window.open_frame(later[0], 'далечен')
        shown.view.apply_view(dict(zoom=900., cx=.3, cy=.6))
        small, view = shown.data.shape, shown.view.view()
        check('малкото копие се вижда, преди да е дошъл файлът', not brought and shown.coming == 'Идва…' and 'Идва…' in shown.b_zoom.text() and buttons(shown) == {False}, (shown.coming, shown.b_zoom.text(), buttons(shown)))
        check('и се пази за следващия път', len(list((catalog.foreign.home / 'Glance').iterdir())) == 1)
        late.set()
        arrived = lambda w: until(lambda: w.coming != 'Идва…')
        arrived(shown)
        now = shown.view.view()
        check('целият кадър идва на същото място', len(brought) == 1 and shown.data.shape == tuple(2 * n for n in small) and shown.path == catalog.path(later[0]) and buttons(shown) == {True} and all(abs(now[k] - view[k]) < 1e-6 for k in now), (small, shown.data.shape, shown.coming, said, len(brought)))
        late.clear()
        services.broken = True
        said.clear()
        other = window.open_frame(later[1], 'счупен')
        late.set()
        arrived(other)
        check('недошъл файл: казва защо, малкото копие остава', other.coming == 'Малко копие' and len(said) == 1 and buttons(other) == {False}, (other.coming, said))
        other.parentWidget().close()
        services.broken = False
        late.clear()
        closed = window.open_frame(later[1], 'затворен')
        closed.parentWidget().close()
        until(lambda: window.arriving.activeThreadCount() == 0)
        check('затворен прозорец не тегли повече', window.arriving.activeThreadCount() == 0 and not catalog.here(later[1]) and len(brought) == 1, (catalog.here(later[1]), len(brought)))
        late.set()
        shown.parentWidget().close()
        # Stepping on before the file has come: the line is for the frame looked at now.
        shutil.rmtree(catalog.place(later[0]).parent)
        late.clear(), brought.clear()
        class Source:
            row, mark = staticmethod(lambda ident: {}), staticmethod(lambda ident: None)
        window.open_frames(Source, later, later[0], 'стъпки')
        stepped = window.workspace.activeSubWindow().widget()
        stepped.bar.go(1)
        check('следващият кадър пак започва с малкото си копие', stepped.coming == 'Идва…' and stepped.path == catalog.place(later[1]) and not brought, (stepped.coming, stepped.path, catalog.place(later[1]), len(brought)))
        until(lambda: window.arriving.activeThreadCount() == 1)
        late.set()
        arrived(stepped)
        check('прескоченият не се тегли, идва показаният', stepped.coming == '' and [catalog.here(i) for i in later] == [False, True] and len(brought) == 1, (stepped.coming, len(brought), said))
        stepped.parentWidget().close()
        said.clear()
        services.share(OWNER, 'share-connect', link)

        settings = SettingsWindow(desk.app, window)
        check('колоната се избира и в настройките', 'where' in settings.column_boxes)
        settings.close()

        panel.go(away, ngc['relativePath'])
        desk.wait()
        desk.app.catalog.foreign.disconnect(OWNER)
        desk.app.events.emit('archive.changed')
        settle()
        check('с изключен плъгин остават само моите, без „Къде“', panel.archive == 'frames' and len(tops()) == 1 and not panel.joined and 'where' not in columns(), (panel.archive, tops(), columns()))
        services.share(OWNER, 'share-connect', link)
        settle()
        check('с включен пак са заедно', len(tops()) == 1 and panel.joined and 'where' in columns())

        browse, read = catalog.browse, catalog.browse.get  # a big archive of the other computer is read for the first time
        slow = threading.Event()
        browse.get = lambda archive: (archive == away and archive not in browse.cache and slow.wait(20), read(archive))[1]
        browse.cache.clear()
        begun = time.monotonic()
        panel.go('frames', m42['relativePath'].rpartition('/')[0])
        while panel._ticket:
            QApplication.processEvents()
        panel._plant()
        check('моите се виждат веднага, без да чакат чуждите', list(rows()) == ['M31', 'M42'] and time.monotonic() - begun < 3 and 'зареждат' in panel.footer.text(), (rows(), panel.footer.text()))
        slow.set()
        desk.wait()
        settle()
        check('чуждите идват, щом се прочетат', list(rows()) == ['M31', 'M42', 'NGC7000'] and 'зареждат' not in panel.footer.text(), (rows(), panel.footer.text()))
        browse.get = read
        panel.activate(panel.rows[0])
        desk.wait()
        moved = desk.root.rename(desk.root.with_name('Away'))
        panel.go('frames', '')
        desk.wait()
        check('с изключен мой диск се виждат чуждите', set(rows().values()) == {'Обсерватория'}, (rows(), panel.footer.text()))
        moved.rename(desk.root)
    finally:
        window.close()
        QThreadPool.globalInstance().waitForDone(5000)
        desk.app.close(), host.close()


if __name__ == '__main__':
    begun = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix='astro-joint-', ignore_cleanup_errors=True) as folder:
        main(Path(folder).resolve())
    print(f'{time.perf_counter() - begun:.1f} s')
    sys.exit(bool(failures))
