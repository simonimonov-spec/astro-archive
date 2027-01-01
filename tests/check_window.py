"""The window of a program that uses the archive of another one, off screen.

    .runtime/python/python.exe -B Plugins/shared-archives/tests/check_window.py [folder for pictures]
"""
import os, sys, tempfile, time
from pathlib import Path
PICTURES = Path(sys.argv[1]) if len(sys.argv) > 1 else None
if not PICTURES:
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.support import NAME, Program, join, until
from PySide6.QtCore import QSettings, Qt, QThreadPool, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QMessageBox
from Core.history import History
from Interface import archive_menu, updater
from Interface.main_window import MainWindow
from Interface.worker import busy

passed, said = [], []


def check(name, good, detail=''):
    assert good, f'{name} {detail}'
    passed.append(name)
    print('OK ', name, flush=True)


def main(work, qt):
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(work / 'ini'))
    updater.check = lambda *a, **k: None
    QMessageBox.warning = staticmethod(lambda parent, title, text, *a: said.append(text))
    QMessageBox.information = staticmethod(lambda parent, title, text, *a: said.append(text))
    host, guest = Program(work / 'host', archive=True), Program(work / 'guest', archive=True)
    host.add(*range(12))
    window = MainWindow(guest.app, History())
    if PICTURES:
        window.setAttribute(Qt.WA_DontShowOnScreen)
    window.resize(1300, 800)
    window.show()
    panel, foreign = window.archive, guest.catalog.foreign

    def wait(limit=20):
        end, calm = time.time() + limit, 0
        while time.time() < end and calm < 8:
            qt.processEvents()
            time.sleep(.01)
            calm = 0 if busy() or panel._ticket or panel._looking or panel.tasks else calm + 1
        assert calm >= 8, 'the window did not come to rest'

    def picture(name, widget=None):
        wait()
        if PICTURES:
            (widget or window).grab().save(str(PICTURES / f'{name}.png'))

    wait()
    host.press('on', True), host.press('name', 'Обсерватория'), guest.plugin.options.update(name='Лаптоп')
    join(host, guest)
    ident = guest.foreign()[0]['id']
    panel.load()
    wait()
    check('it is in the list of archives', any(a['id'] == ident for a in panel.archives()))
    deep = guest.catalog.query(dict(archive=ident))[0]['relative'].rpartition('/')[0]
    panel.go(ident, deep)
    wait()
    check('its frames are listed', len([e for e in panel.rows if e.get('id')]) == 12)
    picture('archive')
    panel.view, old = 'large', panel.view
    panel.fill()
    wait()
    check('small pictures bring nothing', foreign.used() == (0, 0))
    panel.view = old
    panel.fill()
    wait()

    ticks = []
    timer = QTimer(interval=5, timeout=lambda: ticks.append(1))
    timer.start()
    first = next(e for e in panel.rows if e.get('id'))
    panel.activate(first, builtin=True)
    timer.stop()
    wait()
    check('a frame opens', foreign.used()[1] == 1 and not said, said)
    picture('frame')

    panel.details.topLevelItem(0).setSelected(True)
    panel.details.topLevelItem(1).setSelected(True)
    wait()
    menu = archive_menu.build(panel, panel.chosen())
    names = [a.text() for a in menu.actions() if a.text()]
    menu.ensurePolished(), menu.adjustSize()
    picture('menu', menu)
    check('the menu offers only what works', not {'Изрежи\tCtrl+X', 'В кошчето', 'Преименувай\tF2'} & set(names) and 'Копирай\tCtrl+C' in names, names)
    check('so do the buttons', panel.b_copy.isEnabled() and not any(b.isEnabled() for b in (panel.b_cut, panel.b_rename, panel.b_trash)))
    before = {r['id'] for r in host.catalog.query()}
    panel.b_trash.click(), panel.b_rename.click(), panel.new_folder()  # Delete and F2 press these buttons
    wait()
    check('Delete changes nothing there', {r['id'] for r in host.catalog.query()} == before and len(guest.catalog.query(dict(archive=ident))) == 12)
    said.clear()

    if PICTURES:  # on the real screen the clipboard is the user's
        panel._put('copy', ident, [e['relativePath'] for e in panel.chosen()], 'frames', '')
    else:
        panel.remember('copy')
        panel.go('frames', '')
        wait()
        panel.paste()
        wait()
        QGuiApplication.clipboard().clear()  # Qt's off-screen clipboard breaks at exit when it still holds something
    wait()
    check('copied and pasted into the own archive', len(guest.catalog.query()) == 2 and not said, said)
    check('and the footer says it', 'Изтеглени: 2' in panel.footer.text(), panel.footer.text())

    host.press('on', False)
    until(lambda: not host.plugin.hosting)
    panel.go(ident, deep)
    wait()
    away = next(e for e in panel.rows if e.get('id') and not guest.catalog.here(e['id']))
    begun = time.monotonic()
    panel.activate(away, builtin=True)
    wait()
    check('without the other computer the window says so', len(said) == 1 and time.monotonic() - begun < 15, said)
    host.press('on', True)
    until(lambda: host.plugin.shared)
    guest.plugin.look_now({})
    until(lambda: 'ms' in guest.panel()['sources']['items'][0]['status'])

    from Interface.archive_list import PLACE
    guest.press('together', True)
    panel.go('frames', deep)
    wait(), panel.load(), wait()
    places = [panel.text(e, PLACE['where']) for e in panel.rows if e.get('id')]
    check('the switch shows both archives as one', panel.tree.topLevelItemCount() == 1 and sorted(set(places)) == ['Локален + Обсерватория', 'Обсерватория'] and len(places) == 12, places)
    picture('together')
    guest.press('together', False)
    panel.load(), wait()
    check('and apart again', panel.tree.topLevelItemCount() == 2 and not panel.joined)
    window.places.open_settings(NAME)
    wait()
    picture('guest-panel', window.settings_window)
    window.settings_window.close()
    other = MainWindow(host.app, History())
    if PICTURES:
        other.setAttribute(Qt.WA_DontShowOnScreen)
    other.show()
    other.places.open_settings(NAME)
    picture('host-panel', other.settings_window)
    other.settings_window.close(), other.close()
    window.close()
    wait()
    QThreadPool.globalInstance().waitForDone(5000)
    guest.close(), host.close()


if __name__ == '__main__':
    begun, application = time.perf_counter(), QApplication([])  # outlives the windows
    with tempfile.TemporaryDirectory(prefix='sharing-', ignore_cleanup_errors=True) as folder:
        main(Path(folder).resolve(), application)
    print(f'{len(passed)} checks, {time.perf_counter() - begun:.1f} s')
