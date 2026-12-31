"""Astro Archive Beta 2. Starts the Qt window directly: no server, no browser."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


APP_ID = 'AstroArchive.Beta2'  # Windows groups the taskbar button by this, so it shows our logo, not Python's


def main():
    if (ROOT / '.update' / 'journal').is_file():  # the power has cut an update: the installer finishes it and starts the program
        import subprocess
        try:
            subprocess.Popen([str(ROOT / 'Tools' / 'AstroArchiveSetup.exe'), '--resume', str(ROOT)], cwd=ROOT.parent)
            return 0
        except OSError:
            pass  # without the installer: as it is
    from Backend.Foundation.home import BETA1, HOME
    if HOME != ROOT:
        sys.pycache_prefix = str(HOME / 'Data' / 'Compiled')  # the program's folder may be closed for writing
    if sys.platform == 'win32':
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMessageBox
    from Core.native import CoreError, claim_catalog, core_session, load_core
    from Backend.Foundation import datalocation
    from Backend.Foundation.branding import APP_NAME, APP_VERSION
    from Backend.Foundation.runtime import Store
    import sqlite3
    from PySide6.QtCore import QProcess, QThreadPool
    qt = QApplication(sys.argv)
    qt.setApplicationName('Astro Archive Beta 2')
    qt.setWindowIcon(QIcon(str(ROOT / 'Interface' / 'assets' / 'logo.ico')))
    try:
        core = load_core()
        with core_session(core) as session_id:
            try:
                folder = datalocation.startup_folder()
                state = claim_catalog(core, session_id, folder)
                if state < 0:
                    from Core.desktop.single_instance import activate
                    if not activate(f'{APP_NAME} · {APP_VERSION}', pid=-state):
                        QMessageBox.information(None, qt.applicationName(),
                            'Каталогът вече се използва. Изчакай отварянето или затварянето на другия прозорец.')
                    return 0
                from Interface.startup import Skeleton
                cover = Skeleton(folder)  # seen until the window is ready
                staged = datalocation.check_recovery(folder, state)
                actions = dict(interface='qt')
                if staged is not None:
                    message = 'Проверката на каталога премина успешно.'
                    if state == 1:
                        message = 'Предишната сесия е прекъсната. ' + message
                    if staged:
                        message += f'\nНезавършени операции в кошчето: {staged}. Провери ги ръчно.'
                    message += ('\nДа включа ли автоматизациите и наблюдението на папките?'
                                '\nПри „Не“ те ще останат спрени за тази сесия.')
                    actions['recoveryPause'] = QMessageBox.question(
                        None, qt.applicationName(), message, QMessageBox.Yes | QMessageBox.No,
                        QMessageBox.No) != QMessageBox.Yes
                from Core.app import App
                def confirm_restore(reason):
                    return QMessageBox.question(
                        None, qt.applicationName(),
                        f'{reason}\nДа възстановя ли настройките от последното валидно копие?\n'
                        'Повреденият файл ще бъде запазен. Плъгините ще изискват ново разрешение. '
                        'Автоматизациите и наблюдението ще останат спрени за тази сесия.',
                        QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes
                app = App(store=Store(folder), plugin_folder=HOME / 'Plugins', desktop_actions=actions,
                          confirm_restore=confirm_restore)
                if state == 2 and BETA1:  # a new catalogue: the archives of Beta 1.x open where they are
                    from Interface.archive_create import connect, old_archives
                    try:
                        connect(app, [a for a in old_archives() if Path(a['path']).is_dir()])
                    except (OSError, ValueError) as error:
                        QMessageBox.warning(None, qt.applicationName(), f'Архивите от Beta 1 не се свързаха. Свържи ги с „Нов архив“.\n{error}')
            except (OSError, sqlite3.Error, ValueError) as error:
                raise CoreError(f'Неуспешно отваряне на данните.\n{error}') from error
            try:
                result = run_window(qt, app, core, session_id, cover)
            finally:
                QThreadPool.globalInstance().waitForDone()
                app.close()
            if result == 0:
                try:
                    datalocation.apply_pending(folder)
                except (OSError, ValueError) as error:
                    QMessageBox.warning(None, qt.applicationName(), str(error))
            restart = core.astro_core_restart_requested(session_id)
            if result == 0 and not core.astro_core_mark_clean(session_id):
                raise CoreError('Неуспешен запис на състоянието при изход.')
    except CoreError as error:
        qt.closeAllWindows()  # the skeleton
        QMessageBox.critical(None, qt.applicationName(), str(error))
        return 1
    # Новият процес може да отвори каталога едва след освобождаване на старата сесия.
    if restart and result == 0:
        while True:
            started, _ = QProcess.startDetached(sys.executable, [str(ROOT / 'start.pyw')], str(ROOT))
            if started:
                break
            answer = QMessageBox.critical(None, qt.applicationName(),
                'Програмата беше затворена, но новият процес не стартира. Да опитам ли отново?',
                QMessageBox.Retry | QMessageBox.Cancel)
            if answer != QMessageBox.Retry:
                return 1
    return result


def run_window(qt, app, core, session_id, cover):
    from Core.history import History
    from Interface.worker import busy

    def prepare_exit(restart):
        if busy():
            raise ValueError('Има незавършена операция в прозореца. Изчакай я и опитай отново.')
        suspend = False
        if app.jobs.can_suspend():
            from PySide6.QtWidgets import QMessageBox
            suspend = QMessageBox.question(window,'Прекъсване на задачите',
                'Да спра ли задачите и да ги запазя за продължаване от меню „Задачи“ при следващото отваряне?',
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes
            if not suspend:
                return False
        app.jobs.begin_restart(suspend=suspend)
        if not core.astro_core_begin_exit(session_id, restart):
            app.jobs.abort_restart()
            raise ValueError('Ядрото не прие заявката за затваряне.')

    from Interface import translate
    translate.install(translate.chosen(app.settings.value.get('preferences')))  # before any window is built
    from PySide6.QtCore import QEventLoop, Qt, QThreadPool, QTimer
    from Interface.main_window import MainWindow
    qt.setEffectEnabled(Qt.UI_General, False)  # Qt fades menus in and unrolls lists in a second window: they blinked
    from Interface import themer
    themer.apply(app.settings.value.get('preferences'))  # the look with the saved theme, on every window and dialog
    window = MainWindow(app, History())
    window.prepare_exit = prepare_exit
    window.show()
    qt.processEvents(QEventLoop.ExcludeUserInputEvents)  # the window is drawn before its skeleton goes
    cover.close()
    window.workspace.set_background(app.settings.value.get('backgroundDataUrl'))  # a chosen picture takes up to 0.2 s to read
    QTimer.singleShot(1000, lambda: QThreadPool.globalInstance().start(app.load_imaging))  # after the archive's first listing
    return qt.exec()


if __name__ == '__main__':
    sys.exit(main())
