"""New version: a quiet check after start, then download, install and restart on the user's yes."""
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox

from Interface.worker import background


def check(window, app, quiet=True, report=None):
    """quiet: at start, say nothing unless a new version exists. report(text) gets the result for Settings."""
    def done(result):
        if result.get('available') and result.get('downloadable'):
            report and report(f"Има нова версия: {result.get('latest')}.")
            offer(window, app, result)
        elif report:
            report(result.get('problem') or (f"Има нова версия: {result.get('latest')}. Издания: {result.get('url')}"
                                              if result.get('available') else
                                              f"Няма по-нова версия{(' от ' + result['latest']) if result.get('latest') else ''}."))
    background(lambda: app.call('app.updates.check', {}), done,
               None if quiet else (lambda error: report and report(str(error))))


def offer(window, app, result):
    box = QMessageBox(QMessageBox.Information, 'Нова версия',
                      f"Има нова версия на Astro Archive: {result.get('latest')} (сега: {result.get('current')}).\n"
                      'Програмата ще я изтегли, ще се затвори, ще се обнови и ще стартира отново.\n'
                      'Архивите, настройките и плъгините остават.', parent=window)
    yes = box.addButton('Изтегли и обнови', QMessageBox.AcceptRole)
    box.addButton('По-късно', QMessageBox.RejectRole)
    box.exec()
    if box.clickedButton() is not yes:
        return
    try:
        app.call('app.updates.download', {})
    except Exception as error:
        QMessageBox.warning(window, 'Нова версия', str(error))
        return
    timer = QTimer(window)

    def poll():
        status = app.call('app.updates.status', {})
        phase = status.get('phase')
        if phase == 'downloading':
            window.status.showMessage(f"Изтегляне на новата версия… {status.get('percent', 0)} %")
            return
        timer.stop()
        window.status.clearMessage()
        if phase == 'complete':
            install(window, app)
        elif phase == 'error':
            QMessageBox.warning(window, 'Нова версия', status.get('problem') or 'Изтеглянето не успя.')
    timer.timeout.connect(poll)
    timer.start(500)


def install(window, app):
    if QMessageBox.question(window, 'Нова версия', 'Новата версия е изтеглена и проверена.\n'
                            'Да затворя ли програмата сега, за да се обнови и стартира отново?') != QMessageBox.Yes:
        window.status.showMessage('Новата версия ще се инсталира, когато избереш „Изтегли и обнови“ отново.', 8000)
        return
    window.close()
    if window._exiting:  # the window really closes (no unfinished work); the updater waits for this process
        try:
            app.updates.install()  # Shutdown has already stopped accepting bridge calls.
        except Exception as error:
            QMessageBox.critical(None, 'Нова версия', f'Обновяването не започна: {error}')
