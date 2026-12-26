"""The start of the program: what is loaded, and what stands in the place of the parts that are not; off screen.

    python Tools/check_start.py

Works only in a temporary folder, with its own settings. Checks:
  - the window opens without numpy, the network modules, the groups and the image window, which are slow to load;
  - the skeleton stands exactly where the window opens, in both modes, also with a damaged profile;
  - the groups are built when their tab is first opened, after the grey bars were seen;
  - the grey bars stand in the list while another archive is read, and go when it is read or fails;
  - start.pyw gives the work area the saved background, the skeleton already has its colour, and a damaged one stops nothing."""
from __future__ import annotations
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import threading
import time
from types import SimpleNamespace

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding='utf-8')
from PySide6.QtCore import QBuffer, QEvent, QIODevice, QRect, QSettings, QThreadPool  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from Backend.Archive import archives  # noqa: E402
from Backend.Foundation.runtime import Store  # noqa: E402
from Core.app import App  # noqa: E402
from Core.history import History  # noqa: E402
from Interface import theme, updater  # noqa: E402
from Interface.main_window import MainWindow  # noqa: E402
from Interface.startup import Skeleton  # noqa: E402
from Interface.worker import busy  # noqa: E402

SLOW = ('numpy', 'PIL', 'scipy', 'astropy', 'ssl', 'http.client', 'Interface.groups_panel', 'Interface.group_page', 'Interface.image_window')
failures = []


def check(name, condition, detail=''):
    print(('OK   ' if condition else 'FAIL ') + name + (f'  ({detail})' if detail and not condition else ''), flush=True)
    if not condition:
        failures.append(name)


def until(condition, limit=20):
    end = time.time() + limit
    while time.time() < end and not condition():
        qt.processEvents()
        time.sleep(.005)
    return condition()


def remove(*windows):
    """Closed and deleted now: without a running event loop they would stay, and every new style would redraw them all."""
    until(lambda: not busy())  # their work ends in them
    for window in windows:
        window.close()
        window.deleteLater()
    qt.sendPostedEvents(None, QEvent.DeferredDelete.value)


def picture(colour):
    image, out = QImage(64, 36, QImage.Format_RGB32), QBuffer()
    image.fill(QColor(colour))
    out.open(QIODevice.WriteOnly)
    image.save(out, 'PNG')
    return 'data:image/png;base64,' + bytes(out.data().toBase64()).decode()


def backgrounds(base, app):
    """The real run_window of start.pyw with each saved background; its event loop only looks and closes."""
    run_window = runpy.run_path(str(ROOT / 'start.pyw'))['run_window']
    seen = {}

    def look():
        window = next(w for w in qt.topLevelWidgets() if isinstance(w, MainWindow) and w.isVisible())
        area = window.workspace.viewport()
        seen.update(window=area.grab().toImage().pixelColor(6, 6), at=area.mapTo(window, area.rect().topLeft()))
        window.prepare_exit = None
        remove(window)
        return 0
    loop = SimpleNamespace(setStyleSheet=qt.setStyleSheet, setEffectEnabled=qt.setEffectEnabled, processEvents=qt.processEvents, exec=look)

    def start(preferences, image=None):
        app.settings.value['preferences'] = dict(languageId='bg', **preferences)
        app.settings.value['backgroundDataUrl'] = image
        (base / 'profile.json').write_text(json.dumps(dict(preferences=preferences)), encoding='utf-8')
        theme.current = dict(themeId='builtin.night')
        cover = Skeleton(base)
        drawn = cover.grab().toImage()
        run_window(loop, app, None, None, cover)
        remove(cover)
        return drawn.pixelColor(seen['at'].x() + 6, seen['at'].y() + 6), seen['window']
    plain = start(dict(themeId='builtin.night'))
    for name in ('night', 'violet', 'day', 'custom', 'red'):
        skeleton, window = start(dict(themeId='builtin.' + name))
        check(f'скелетът и работното поле са с един цвят, тема {name}', skeleton == window, f'{skeleton.name()} {window.name()}')
        if name in ('violet', 'red'):
            check(f'темата {name} оцветява работното поле още при старт', window != plain[1])
    skeleton, window = start(dict(themeId='builtin.night', backgroundMode='color', backgroundColor='#204060'))
    check('избраният цвят се вижда при старт', window.name() == '#204060', window.name())
    check('избраният цвят е още в скелета', skeleton.name() == '#204060', skeleton.name())
    window = start(dict(themeId='builtin.night', backgroundMode='image'), picture('#ff0000'))[1]
    check('избраната картинка се вижда при старт', window.red() > 100 and window.green() < 10, window.name())
    for text, values, image in (('цвят', dict(backgroundMode='color', backgroundColor='zzz'), None),
                                ('картинка', dict(backgroundMode='image'), 'data:image/jpeg;base64,@@@'), ('липсваща картинка', dict(backgroundMode='image'), None)):
        window = start(dict(themeId='builtin.night', **values), image)[1]
        check(f'повреден фон не спира старта: {text}', window == plain[1], window.name())


def run(base):
    data = base / 'Data'
    for name in ('Data', 'One', 'Two', 'Plugins'):
        (base / name).mkdir()
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(base / 'ini'))
    app = App(store=Store(data), plugin_folder=base / 'Plugins')
    for entry, folder in zip(app.settings.value['archives'], ('One', 'Two')):
        entry.update(archives.normalize(dict(entry, path=str(base / folder))))
    updater.check = lambda *a, **k: None
    store = QSettings(QSettings.IniFormat, QSettings.UserScope, 'AstroArchive', 'Beta2')
    try:
        for compact in (True, False):
            store.setValue('compact', compact)
            store.setValue('compactRect' if compact else 'fullRect', QRect(20, 30, 700 if compact else 780, 560))
            store.sync()
            for text in ('{', '[]', '{"preferences":[]}', json.dumps(dict(preferences=dict(themeId='builtin.custom', customColors=dict(text=5))))):
                (base / 'profile.json').write_text(text, encoding='utf-8')
                cover = Skeleton(base)
                cover.grab()
                place = QRect(cover.geometry())
                remove(cover)
            check('повреден профил не спира скелета', theme.current.get('themeId') == 'builtin.night')
            window = MainWindow(app, History())
            seen = window.geometry()
            check(f'скелетът е на мястото на прозореца, умален: {compact}', seen.topLeft() == place.topLeft()
                  and seen.height() == place.height(), f'{place} {seen}')
            if compact:
                remove(window)
        archive = window.archive
        check('лентите стоят, преди прозорецът да се покаже', archive.loading.isVisibleTo(archive.details))
        window.show()
        check('списъкът се зареди и лентите ги няма', until(lambda: archive._ticket is None) and not archive.loading.isVisible())
        loaded = [m for m in SLOW if m in sys.modules]
        check('бавните модули не са заредени при старт', not loaded, loaded)

        groups = window.groups
        check('групите още не са построени', groups.part is None)
        window.refresh_archive()  # must not need them
        window.side.show_tab('groups')
        groups.resize(500, 400)
        seen = groups.grab().toImage()
        check('първо се виждат ленти', groups.part is None and len({seen.pixel(20, y) for y in range(0, 60)}) > 1)
        check('групите се построяват при отваряне', until(lambda: groups.part is not None and groups.part.isVisible()))
        part = groups.part
        window.side.show_tab('archive')
        window.side.show_tab('groups')
        qt.processEvents()
        check('групите се строят само веднъж', groups.part is part)
        window.side.show_tab('archive')

        hold, real = threading.Event(), archive._list
        for fail, target in ((False, 1), (True, 0)):
            def slow(*a, fail=fail):
                hold.wait(10)
                if fail:
                    raise OSError('няма диск')
                return real(*a)
            archive._list = slow
            hold.clear()
            until(lambda: archive._ticket is None)
            archive.go(app.settings.value['archives'][target]['id'])
            check('бързото четене не премигва', not archive.loading.isVisible())
            check('при бавно четене има ленти', until(archive.loading.isVisible, 5))
            hold.set()
            check('лентите изчезват след ' + ('грешка' if fail else 'четенето'), until(lambda: archive._ticket is None) and not archive.loading.isVisible())
        archive._list = real

        app.settings.value['workers'] = 3
        app.load_imaging()
        check('numpy идва с частта за снимки', 'numpy' in sys.modules)
        remove(window)
        backgrounds(base, app)
    finally:
        QThreadPool.globalInstance().waitForDone()
        qt.processEvents()
        app.close()


if __name__ == '__main__':
    qt = QApplication([])
    with tempfile.TemporaryDirectory(prefix='aa start ', ignore_cleanup_errors=True) as folder:
        run(Path(folder))
    print('\nГРЕШКИ: ' + '; '.join(failures) if failures else '\nВсичко е наред.')
    sys.exit(bool(failures))
