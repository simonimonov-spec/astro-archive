"""A copy of the catalogue every day in Data/Backups; the last seven are kept.

The copy is made with SQLite's backup in one step, so what the program writes meanwhile cannot
start it over (https://sqlite.org/backup.html), and is checked before it takes its name. To put
one back: close the program, remove catalog.sqlite3 with its -wal and -shm files, and copy the
chosen file in its place as catalog.sqlite3. The copies are on the disk of the catalogue: they
help after damage or a mistake, not after the loss of that disk."""
from __future__ import annotations
import contextlib, datetime, os, shutil, sqlite3, threading

KEEP = 7
RESERVE = 256 * 1024**2  # left free on the disk for the catalogue and the system


def daily(store, today=None):
    """Today's copy: its path, or None when it is already there."""
    folder = store.folder / 'Backups'
    target = folder / f'catalog-{today or datetime.date.today()}.sqlite3'
    if target.exists():
        return None
    folder.mkdir(exist_ok=True)
    if shutil.disk_usage(folder).free < store.path.stat().st_size + RESERVE:
        raise OSError('няма достатъчно място на диска')
    partial = target.with_suffix('.partial')
    partial.unlink(missing_ok=True)  # of a stopped process
    try:
        with (contextlib.closing(sqlite3.connect(store.path.as_uri() + '?mode=rw', uri=True)) as source,
              contextlib.closing(sqlite3.connect(partial)) as copy):
            source.backup(copy)
            copy.execute('PRAGMA journal_mode=DELETE')  # one file, without -wal and -shm beside it
            if copy.execute('PRAGMA quick_check(1)').fetchone() != ('ok',):
                raise OSError('базата не премина проверката')
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)
    for old in sorted(p for p in folder.glob('catalog-[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9].sqlite3') if p != target)[:1 - KEEP]:
        with contextlib.suppress(OSError):  # open in another program: removed another day
            old.unlink()
    return target


class Daily:
    """Makes the copy in the background, shortly after the start and on every new day."""
    today = staticmethod(datetime.date.today)

    def __init__(self, store, events, delay=30):
        self.store, self.events, self.delay = store, events, delay
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self._run, name='catalog-backup', daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        """Before the catalogue is closed: a copy already begun is finished."""
        self.stopped.set()
        if self.thread.is_alive():
            self.thread.join()

    def _run(self):
        wait = self.delay
        while not self.stopped.wait(wait):
            wait = 3600
            try:
                daily(self.store, self.today())
            except (OSError, sqlite3.Error) as error:
                self.events.emit('action.problem', id='catalog-backup', message=f'Дневното копие на базата не беше направено: {error}. Старите копия са запазени.')
