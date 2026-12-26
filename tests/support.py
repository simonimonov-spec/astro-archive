"""Loads the plugin without the program and stands in for the site of IASC, the program and Astrometrica."""
import importlib, io, pathlib, sys, threading, types, zipfile
from datetime import date, timedelta
import numpy as np
from astropy.io import fits

PLUGIN, NAME = pathlib.Path(__file__).resolve().parents[1], 'iasc_test'
if NAME not in sys.modules:
    package = types.ModuleType(NAME)
    package.__path__ = [str(PLUGIN)]
    sys.modules[NAME] = package
load = lambda module: importlib.import_module(NAME + '.' + module)
site, sets, state, stars, report, login, main, view = map(load, ('site', 'sets', 'state', 'stars', 'report', 'login', 'main', 'view'))

combined = load('astrometrica').combined

LINE = '     {:<7}  C2025 11 23.50517{} 04 22 31.412+17 12 08.21         21.3 G      F51'
HEAD = 'COD F51\nOBS A. Observer\nMEA B. Measurer\nTEL 1.8-m f/4.4 Ritchey-Chretien + CCD\nACK MPCReport file updated 2027.01.05 21:14:08\nNET Gaia DR1\n'
CONFIG = b'[Settings]\r\nMPCCode=F51\r\nObserver=A. Observer\r\nMeasurer=B. Measurer\r\nTelescope=1.8-m f/4.4 Ritchey-Chretien + CCD\r\nOutDir=C:\\x\r\nCCDDir=C:\\x\r\nVizierServer=a\r\nVizierPath=/b\r\n'


def mpc(**counts):
    return HEAD + '\n'.join(LINE.format(name, n) for name, count in counts.items() for n in range(count)) + '\n----- end -----'


def frame(minute=7, telescope='PS1'):
    head = fits.Header(dict(TELESCOP=telescope, CRVAL1=65.62, CRVAL2=17.23))
    head['DATE-OBS'] = f'2025-11-23T12:{minute:02}:27.156637'
    out = io.BytesIO()
    fits.PrimaryHDU(np.random.default_rng(minute).integers(0, 99, (40, 40)).astype('i2'), head).writeto(out)
    return out.getvalue()


def package(name='XY37_p11', count=4):
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as archive:
        for n in range(count):
            archive.writestr(f'{name}/o{n}.{name}.fits', frame(7 + n))
    return out.getvalue()


def spoken(day):
    return f'{day:%A}, {day:%B} {day.day}, {day.year}'


class Site(site.Client):
    """The pages of IASC as they were seen, from memory. `offered`: {set name: (package, reported)}."""
    def __init__(self, offered=None, start=None, end=None, live=True, signed=True):
        super().__init__([dict(name='.AspNet.ApplicationCookie', value='x')] if signed else [])
        self.offered, self.live, self.asked = offered or {}, live, []
        self.start, self.end = start or date.today() - timedelta(days=3), end or date.today() + timedelta(days=21)

    def page(self, path):
        table = lambda head, rows: f'<table><tr>{"".join(f"<th>{h}</th>" for h in head)}</tr>{"".join(rows)}</table>'
        cells = lambda *values, ident='': f'<tr id="{ident}">' + ''.join(f'<td>{v}</td>' for v in values) + '</tr>'
        if path == '/Home':
            return table(('Start Date', 'End Date', 'Campaign Name'), [cells(spoken(self.start), spoken(self.end), 'All Bulgaria Asteroid Search Campaign', 'FULL')])
        if path == '/Home/Campaigns':
            return table(('Campaign Name', ''), [cells('All Bulgaria Asteroid Search Campaign', 'View', ident='77')] if self.live else [])
        if path.startswith('/Home/ViewCampaign'):
            return f'<p>{spoken(self.start)} through {spoken(self.end)}</p>' + table(('Team Name', 'Country'), [cells('Star Team', 'Bulgaria', ident='5 77'), cells('Other', 'Bulgaria', ident='6 77')])
        if not self.signed():
            raise site.LoginRequired('Входът липсва.')
        return '<a href="/Files/PS1.cfg">Configuration file</a>' + table(('Image Set Name', '', 'Downloaded', 'Report Submitted'), [
            cells(name, f'<a href="/ImageSets/{name}.zip">Download</a>', '', '&check;' if reported else '') for name, (_, reported) in self.offered.items()])

    def open(self, path, timeout=30):
        path = path.removeprefix(site.ORIGIN)
        self.asked.append(path)
        name = path.rpartition('/')[2]
        body = CONFIG if name == 'PS1.cfg' else self.offered[name[:-4]][0] if name.endswith('.zip') else self.page(path).encode()
        response = io.BytesIO(body)
        response.url, response.headers = site.ORIGIN + path, {'Content-Length': str(len(body))}
        return response


class Context:
    """The part of the program that the plugin talks to. Tasks run at once, in the calling thread."""
    def __init__(self, folder, choose=''):
        self.folder, self.choose = pathlib.Path(folder), str(choose)
        self.saved, self.rows, self.published, self.tasks, self.notices, self.commands = {}, [], [], [], [], {}

    storage = lambda self: self.folder
    settings = lambda self: self.saved
    save_settings = lambda self, values: self.saved.update(values)
    command = lambda self, name, handler: self.commands.__setitem__(name, handler)
    publish = lambda self, ident, document: self.published.append(document)
    notify = lambda self, message, tone='normal': self.notices.append(message)

    def task(self, title, work, section='archive', tier='normal'):
        self.tasks.append((title, tier))
        work(threading.Event(), lambda *_: None)
        return dict(taskId=str(len(self.tasks)))

    def archives(self, action, p=None):
        if action == 'list':
            return dict(archives=self.rows)
        if action == 'choose':
            return dict(path=self.choose)
        if action == 'register':
            self.rows.append(dict(id='plugin-' + p['key'], name=p['name'], path='', ownerPlugin='iasc-campaigns', pluginArchiveKey=p['key']))
            return self.rows[-1]
        if action == 'attach':
            next(r for r in self.rows if r['id'] == p['id'])['path'] = p['path']
        return {}


class Measuring:
    """Stands in for Astrometrica."""
    def __init__(self, out):
        self.out, self.kind, self.process, self.text, self.log, self.open = pathlib.Path(out), '', 0, '', [], False

    alive = lambda self: self.open
    report = lambda self: self.text

    def start(self, kind, base, wait, keep=False):
        self.base = base
        self.open, self.kind, self.process = True, kind, 1
        self.text = self.text if keep else ''
        self.log.append(('start', kind, keep))

    def reset(self, wait):
        self.text = ''
        self.log.append('reset')

    def close(self, wait):
        self.open = False

    load = lambda self, files, wait: self.log.append([pathlib.Path(f).name for f in files])
    prepare = lambda self, wait: self.log.append('prepare')


def controller(folder, client=None, joined=True):
    folder = pathlib.Path(folder)
    (folder / 'archives').mkdir()
    (folder / 'data').mkdir()
    (folder / 'Settings').mkdir()
    (folder / 'Settings/PS1.cfg').write_bytes(CONFIG)
    (folder / 'Astrometrica.exe').touch()
    context = Context(folder / 'data', folder / 'archives')
    context.saved['program'] = str(folder / 'Astrometrica.exe')
    made = main.Controller(context, client or Site({'ps1-1_XY37_p11': (package(), False), 'ps1-2_XY40_p00': (package('XY40_p00'), False)}))
    made.am, made.stars.prepare = Measuring(folder), lambda ra, dec: None
    if joined:
        made.do_archives({})
        made._known()
        made.do_joined(dict(values=dict(team='star  team'), selected=dict(id='known-' + made.state.data['known'][0]['key'])))
    return made
