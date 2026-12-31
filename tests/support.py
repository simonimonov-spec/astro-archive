"""Two whole programs without a window, each with this plugin, joined over the real encrypted connection on this computer."""
import os, shutil, sys, tempfile, threading, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
import numpy as np
from astropy.io import fits
from Backend.Archive.foreign import Foreign
from Backend.Foundation.runtime import Store
from Core.app import App

NAME = 'shared-archives'
Foreign.KEEP_FREE = 10**8  # the tests need little and must not depend on how full this disk is


def frame(path, number, side=(600, 900)):
    """A 16-bit sky with stars and noise, as a camera makes it."""
    r, sky = np.random.default_rng(5), np.random.default_rng([5, number])
    h, w = side
    data = 1000 + sky.normal(0, 8, side)
    Y, X = np.mgrid[:h, :w]
    for x, y, light in zip(r.uniform(20, w - 20, 60), r.uniform(20, h - 20, 60), np.exp(r.uniform(6, 9, 60))):
        near = slice(max(0, int(y) - 15), int(y) + 16), slice(max(0, int(x) - 15), int(x) + 16)
        data[near] += light * np.exp(-((X[near] - x) ** 2 + (Y[near] - y) ** 2) / 4.5)
    header = fits.Header(dict(OBJECT='M 45', TELESCOP='T1', FILTER='L', EXPTIME=30., **{'DATE-OBS': f'2026-11-17T{20 + number // 60}:{number % 60:02d}:00'}))
    fits.PrimaryHDU(data.clip(0, 65535).astype(np.uint16), header).writeto(path)


class Program:
    def __init__(self, folder, archive=False):
        self.folder = Path(folder)
        (self.folder / 'Data').mkdir(parents=True, exist_ok=True)
        plugins = self.folder / 'Plugins'
        if not plugins.exists():
            shutil.copytree(ROOT / 'Plugins' / NAME, plugins / NAME, ignore=shutil.ignore_patterns('rust', 'tests', '__pycache__'))
        self.app = App(store=Store(self.folder / 'Data'), plugin_folder=plugins)
        self.app.plugins.scan()
        if archive:
            (self.folder / 'Archive').mkdir(exist_ok=True)
            self.app.save_settings(dict(archives=[dict(a, path=str(self.folder / 'Archive')) if a['id'] == 'frames' else a for a in self.app.settings.value['archives']]))
        self.app.plugins.toggle(NAME, True, confirmed=True)
        known = self.app.plugins.list()
        record = next(p for p in (known['plugins'] if isinstance(known, dict) else known) if p['id'] == NAME)
        self.app.plugins.allow_ui(NAME, record['uiRevision'], True)
        self.catalog = self.app.catalog

    @property
    def plugin(self):
        """The controller, for what the panel does not show."""
        stop = self.app.plugins.live[NAME]['stop']
        return stop.__self__

    def add(self, *numbers, **k):
        new = Path(tempfile.mkdtemp(dir=self.folder))
        for n in numbers:
            frame(new / f'Light_{n:03d}.fit', n, **k)
        report = self.catalog.import_files(sorted(new.iterdir()), threading.Event(), lambda *a: None, forced_archive='frames')
        assert len(report['imported']) == len(numbers), report
        shutil.rmtree(new)

    def panel(self):
        def flat(items):
            for e in items:
                yield e
                yield from flat(e.get('children', []))
        return {e['id']: e for e in flat(self.app.plugins.live[NAME]['documents']['panel'])}

    def press(self, element, value=None, item=None):
        return self.app.plugins.input(NAME, 'panel', element, {element: value} if value is not None else {}, item_id=item)

    def foreign(self):
        return [a for a in self.app.settings.value['archives'] if a['id'].startswith('remote-')]

    def close(self):
        self.app.close()


def until(what, seconds=15, name=''):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if found := what():
            return found
        time.sleep(.05)
    raise AssertionError(name or 'it did not happen in time')


def join(host, guest):
    """The way the user does it: switch, choice, code, connect."""
    host.press('on', True)
    host.press('via', 'here 127.0.0.1')
    host.press('archive-0', True)
    until(lambda: not host.panel()['invite'].get('disabled'), name='the button for a code')
    until(lambda: host.plugin.shared, name='the archive is offered')
    code = host.press('invite')['uiActions'][0]['text']
    guest.app.plugins.input(NAME, 'panel', 'connect', dict(code=code))
    try:
        until(lambda: guest.foreign() and guest.catalog.index_status(guest.foreign()[0]['id']).get('complete'), name='the archive has arrived')
    except AssertionError as error:
        raise AssertionError(f'{error}: {guest.plugin.note} | {guest.plugin.problem} | {guest.plugin.states} | {host.plugin.hosting} {host.plugin.problem}') from None
    return code
