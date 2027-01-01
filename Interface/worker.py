"""Run slow engine work off the interface thread and get the answer back on it."""
from __future__ import annotations
from PySide6.QtCore import QEventLoop, QObject, QRunnable, Qt, QThread, QThreadPool, Signal
from PySide6.QtGui import QGuiApplication


class _Relay(QObject):
    done = Signal(object)
    failed = Signal(str)


class _Job(QRunnable):
    def __init__(self, work, relay):
        super().__init__()
        self.work, self.relay = work, relay

    def run(self):
        try:
            result = self.work()
        except Exception as error:  # shown to the user, never swallowed
            self.relay.failed.emit(str(error))
        else:
            self.relay.done.emit(result)


_alive = set()


def busy():
    # Резултатът може още да чака обработка от Qt след края на нишката.
    return bool(_alive)


def background(work, done=None, failed=None, pool=None):
    relay = _Relay()
    _alive.add(relay)
    relay.done.connect(lambda r: (_alive.discard(relay), done and done(r)))
    relay.failed.connect(lambda e: (_alive.discard(relay), failed and failed(e)))
    (pool or QThreadPool.globalInstance()).start(_Job(work, relay))


def settle(work):
    """The answer of slow work, waited for while the window keeps drawing. Clicks and keys wait too,
    so nothing else starts in the middle of it."""
    loop, out = QEventLoop(), {}
    background(work, lambda result: (out.update(result=result), loop.quit()), lambda error: (out.update(error=error), loop.quit()))
    loop.exec(QEventLoop.ExcludeUserInputEvents)
    if 'error' in out:
        raise ValueError(out['error'])
    return out['result']


def frame_path(catalog, ident):
    """The file of a frame. One from another computer is waited for with the window alive."""
    if QThread.currentThread() is not QGuiApplication.instance().thread() or catalog.here(ident):
        return catalog.path(ident)
    return _waited(lambda: catalog.path(ident))


def glance(catalog, ident):
    """A small copy of a frame that is on another computer, to show while the file is on its way; None when there is none."""
    return None if catalog.here(ident) else _waited(lambda: catalog.glance(ident))


def _waited(work):
    app = QGuiApplication.instance()
    app.setOverrideCursor(Qt.BusyCursor)
    try:
        return settle(work)
    finally:
        app.restoreOverrideCursor()
