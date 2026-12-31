"""The tools „Памет“, „Бърз преглед“ and „Отчет за обект“, and the compressed frames (.fit.fz).

    python Tools/check_tools.py [files] [archive] [again] [tools]

Works only in a temporary folder, with frames made here. Checks: a compressed frame gives the same pixels
and header, keeps its id, decision, tag and measurements, and comes back with Ctrl+Z; nothing is lost when
a frame is locked, holds decimals, changes meanwhile or the task is stopped; the original of a compressed frame
is known when it comes once more, and a source is cleaned only into the trash. Then the three windows are used
as by hand, and the report is compared with numbers added by hand."""
from __future__ import annotations
import json
import os
from pathlib import Path
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(1, str(ROOT / 'Tools'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import numpy as np  # noqa: E402
from astropy.io import fits as astro  # noqa: E402
from PySide6.QtCore import QThreadPool  # noqa: E402
from Backend.Archive import packing  # noqa: E402
from Backend.Fits import packing as packer  # noqa: E402
from Backend.Fits.images import edit_header, metadata, numbered, pixels  # noqa: E402
from Backend.Foundation.runtime import digest  # noqa: E402
import check_cleanup  # noqa: E402
import check_explorer  # noqa: E402

failures = check_explorer.failures
check = check_explorer.check
QUIET = lambda *a: None  # noqa: E731
SIZE = 420, 640
STARS = np.random.default_rng(4).uniform((40, 40), (SIZE[0] - 40, SIZE[1] - 40), (60, 2))
POWER = np.random.default_rng(5).uniform(4000, 30000, 60)


def sky(seed, shift=(0, 0), fwhm=3.2):
    """A noisy frame with 60 round stars, moved by ``shift`` (y, x)."""
    image = np.random.default_rng(seed).normal(1500, 25, SIZE)
    y, x = np.mgrid[:SIZE[0], :SIZE[1]]
    sigma = fwhm / 2.3548
    for (cy, cx), power in zip(STARS + shift, POWER):
        top, left = max(0, int(cy) - 12), max(0, int(cx) - 12)
        part = slice(top, top + 25), slice(left, left + 25)
        image[part] += power * np.exp(-((y[part] - cy) ** 2 + (x[part] - cx) ** 2) / (2 * sigma ** 2))
    return np.clip(image, 0, 65535).astype(np.uint16)


def frame(path, seed=1, shift=(0, 0), fwhm=3.2, night='2026-11-17', minute=0, data=None, **cards):
    hdu = astro.PrimaryHDU(sky(seed, shift, fwhm) if data is None else data)
    values = {'OBJECT': 'M 45', 'TELESCOP': 'S30 Pro', 'DATE-OBS': f'{night}T20:{minute:02}:00', 'EXPTIME': 10.0, 'FILTER': 'LP',
              'GAIN': 200, 'XBINNING': 1, 'FOCALLEN': 160.0, 'APERTURE': 5.0, 'CCD-TEMP': 12.4, 'XPIXSZ': 2.9} | cards
    for key, value in values.items():
        if value is not None:
            hdu.header[key] = value
    path.parent.mkdir(parents=True, exist_ok=True)
    hdu.writeto(path)
    return path


def refused(work, kinds=(OSError, ValueError)):
    try:
        work()
    except kinds:
        return True
    return False


def files(base):
    folder = base / 'one'
    plain = frame(folder / 'a.fit', HISTORY='one line')
    before = digest(plain)
    packed = packer.pack_file(plain).rename(folder / 'a.fit.fz')
    (data, header, _), (again, back, _) = pixels(plain), pixels(packed)
    check('компресираният кадър дава същите пиксели', data.dtype == again.dtype and np.array_equal(data, again))
    check('и същия хедър', all(back.get(k) == v for k, v in header.items() if k not in ('SIMPLE', 'EXTEND', 'BITPIX', 'NAXIS')))
    check('заема по-малко', packed.stat().st_size < .75 * plain.stat().st_size, f'{packed.stat().st_size / plain.stat().st_size:.2f}')
    check('оригиналът не е пипан', digest(plain) == before)
    one, two = metadata(plain), metadata(packed)
    same = [k for k in ('object', 'telescope', 'night', 'filter', 'exposure', 'width', 'height', 'kind', 'observed')]
    check('програмата чете същите данни от него', all(one.get(k) == two.get(k) for k in same), str({k: (one.get(k), two.get(k)) for k in same if one.get(k) != two.get(k)}))
    edit_header(packed, [dict(op='set', hdu='image', key='OBJECT', value='NGC 1432')])
    after, header, _ = pixels(packed)
    check('смяна в хедъра не променя пикселите', np.array_equal(after, data) and header['OBJECT'] == 'NGC 1432')
    check('зает файл: „име (2).fit.fz“', numbered('x/a.fit.fz', 2).name == 'a (2).fit.fz' and numbered('a.fit', 2).name == 'a (2).fit')
    decimals = frame(folder / 'stack.fit', data=sky(1).astype(np.float32) / 65535)
    check('дробни стойности се отказват', refused(lambda: packer.pack_file(decimals)))
    small = folder / 'small.fit'
    small.write_bytes(check_explorer.fits('M 1', '2026-10-01'))
    check('файл, който не става по-малък, се отказва', refused(lambda: packer.pack_file(small)))
    several = folder / 'several.fit'
    astro.HDUList([astro.PrimaryHDU(sky(1)), astro.ImageHDU(sky(2))]).writeto(several)
    check('файл с няколко изображения се отказва', refused(lambda: packer.pack_file(several)))
    real = packer._cards
    packer._cards = lambda header: object()  # nothing equals it: as if the copy came back different
    try:
        check('различно копие се отказва', refused(lambda: packer.pack_file(plain)) and digest(plain) == before)
    finally:
        packer._cards = real
    check('няма останали временни файлове', not list(folder.glob('.*')))


def night(desk):
    """Six frames, a locked one and a stack with decimals."""
    folder = desk.root / 'S30 Pro' / 'M 45' / '2026-11-17'
    for n in range(6):
        frame(folder / f'l_{n}.fit', n, minute=n)
    frame(folder / 'locked.fit', 40, minute=40)
    frame(folder / 'stack.fit', data=sky(1).astype(np.float32) / 65535, minute=50)
    desk.scan()
    desk.app.catalog.wait_verified(30)
    return folder


def archive(desk, base):
    catalog, app = desk.app.catalog, desk.app
    folder = night(desk)
    ids = {Path(r['relative']).name: r['id'] for r in catalog.query(dict(archive='frames')) if r['relative'].startswith('S30')}
    lights = [ids[f'l_{n}.fit'] for n in range(6)]
    app.call('python.archive.decide', dict(ids=[lights[1]], decision='approved'))
    catalog.set_file_lock([ids['locked.fit']], True)
    with app.store.db() as db:
        for ident in lights:
            row = catalog.record(ident)
            db.execute('INSERT INTO measurements VALUES(?,?,?)', (ident, f"v:{row['size']}:{row['mtime']}", json.dumps(dict(fwhm=3.1))))
    side = Path(str(folder / 'l_3.fit') + '.astroarchive.json')
    side.write_text('{"note": "мъгла"}', encoding='utf-8')
    desk.scan()
    hashes = {i: digest(catalog.path(i)) for i in lights}
    done = packing.pack(catalog, list(ids.values()), threading.Event(), QUIET)
    check('компресирани са шестте кадъра', len(done['entries']) == 6 and done['after'] < done['before'], f"{done['after'] / done['before']:.2f}")
    check('заключеният и дробният са останали с обяснение', {n for n, _ in done['problems']} == {'locked.fit', 'stack.fit'}, str(done['problems']))
    rows = {i: catalog.record(i) for i in lights}
    check('кадърът пази номера си и е на новото място', all(r['relative'].endswith('.fit.fz') and catalog.path(i).is_file() for i, r in rows.items()))
    check('и решението', rows[lights[1]]['decision'] == 'approved')
    check('и бележката до него', json.loads(Path(str(folder / 'l_3.fit.fz') + '.astroarchive.json').read_text(encoding='utf-8'))['note'] == 'мъгла')
    def measured():
        with app.store.db() as db:
            return all(db.execute('SELECT 1 FROM measurements WHERE file=? AND signature=?', (i, f"v:{r['size']}:{r['mtime']}")).fetchone()
                       for i, r in ((i, catalog.record(i)) for i in lights))
    check('и измерването', measured())
    check('оригиналите са в кошчето', len([t for t in catalog.trash_summary() if t['state'] == 'trashed']) == 6 and not (folder / 'l_0.fit').exists())
    desk.scan()
    check('повторното обхождане не прави нови записи', {i for i in lights} <= {r['id'] for r in catalog.query(dict(archive='frames'))}
          and len(catalog.query(dict(archive='frames', relative='S30 Pro'))) == 8)
    check('повторно компресиране не прави нищо', not packing.pack(catalog, lights, threading.Event(), QUIET)['entries'])

    app.call('python.archive.decide', dict(ids=[lights[4]], decision='excluded'))
    for entry in reversed(done['entries']):
        catalog.restore(entry)
    check('оригиналите се връщат до байт', {i: digest(catalog.path(i)) for i in lights} == hashes)
    check('без компресираните копия и бележките им', not list(folder.glob('*.fz*')) and side.exists(), str(list(folder.glob('*.fz*'))))
    check('с новото решение и измерванията', catalog.record(lights[4])['decision'] == 'excluded' and measured())
    check('кошчето е празно', not catalog.trash_list())

    done = packing.pack(catalog, lights[:1], threading.Event(), QUIET)
    path = catalog.path(lights[0])
    copy = path.read_bytes()
    edit_header(path, [dict(op='set', hdu='image', key='OBSERVER', value='me')])
    check('променено копие не се заменя с оригинала', refused(lambda: catalog.restore(done['entries'][0])) and path.exists())
    path.write_bytes(copy)
    catalog.trash([lights[0]], confirmed=True)
    catalog.restore(done['entries'][0])
    check('след кошчето оригиналът се връща', digest(catalog.path(lights[0])) == hashes[lights[0]])
    copy = next(t['id'] for t in catalog.trash_list())
    check('и двата файла не стават активни заедно', refused(lambda: catalog.restore(copy)))
    catalog.empty_trash(True)

    stop = threading.Event()
    result = {}
    def progress(done, total, text):
        if done == 2:
            stop.set()
    stopped = refused(lambda: packing.pack(catalog, lights, stop, progress, result), InterruptedError)
    alive = [catalog.path(i).is_file() for i in lights]
    check('спиране по средата: всеки кадър има файл, направеното може да се върне', stopped and all(alive) and 2 <= len(result['entries']) < 6, str(len(result['entries'])))
    check('и няма временни файлове', not list(folder.glob('.*.partial')))
    for entry in result['entries']:
        catalog.restore(entry)
    real = packer.pack_file
    def changed(source, *rest):
        copy = real(source, *rest)
        with source.open('r+b') as stream:
            stream.seek(-1, 2)
            stream.write(b'\1')
        return copy
    content = (folder / 'l_5.fit').read_bytes()
    packing.pack_file = changed
    try:
        result = packing.pack(catalog, [lights[5]], threading.Event(), QUIET)
    finally:
        packing.pack_file = real
    check('кадър, променен по време на работа, остава', not result['entries'] and (folder / 'l_5.fit').exists() and not list(folder.glob('*.fz')))
    (folder / 'l_5.fit').write_bytes(content)


def again():
    """The originals of compressed frames come once more: from the telescope, or by hand."""
    with check_cleanup.world(0, 0) as (catalog, _, source, _):
        originals = [frame(source / f'l_{n}.fit', n, minute=n) for n in range(2)] + [frame(source / 'untimed.fit', 7, **{'DATE-OBS': None})]
        kept = {p.name: p.read_bytes() for p in originals}
        def bring(*paths):
            return catalog.import_files([str(p) for p in paths], threading.Event(), QUIET, forced_archive='frames')
        done = packing.pack(catalog, bring(*originals)['imported'], threading.Event(), QUIET)
        catalog.empty_trash(True)  # only the compressed frames are left
        found = bring(*originals)
        check('оригиналът на компресиран кадър се познава', len(done['entries']) == 3 and not found['imported'] and len(found['duplicates']) == 3, str(found))
        card = source.parent / 'Card'
        found = bring(frame(card / 'renamed.fit', 0, minute=0))
        check('и под друго име', not found['imported'] and len(found['duplicates']) == 1, str(found))
        found = bring(frame(card / 'l_0.fit', 99, minute=0), frame(card / 'l_1.fit', 1, minute=1, OBSERVER='me'))
        check('други пиксели или друг хедър от същата секунда са нов кадър', len(found['imported']) == 2, str(found))

        report = check_cleanup.all_clean(catalog, source)
        items = [i for e in check_cleanup.entries(catalog) for i in e['items']]
        check('почистване на източника: оригиналите отиват цели в кошчето', report['duplicates'] == 3 and report['cleaned'] and not source.exists()
              and len(items) == 3 and all(i['stored'] for i in items), str(report))
        for entry in report['trash']:
            catalog.restore(entry)
        check('и се връщат до байт', source.exists() and {p.name: p.read_bytes() for p in source.iterdir()} == kept)


def links(desk):
    """Which frames a stack was made from, kept in the file beside it and taken back."""
    catalog = desk.app.catalog
    folder = desk.root / 'S30 Pro' / 'M 45' / '2026-11-17'
    ids = {Path(r['relative']).name: r['id'] for r in catalog.query(dict(archive='frames')) if r['relative'].startswith('S30')}
    stack, parts = ids['stack.fit'], [ids[f'l_{n}.fit'] for n in range(4)]
    side = Path(str(folder / 'stack.fit') + '.astroarchive.json')
    check('стакът още не знае кадрите си', catalog.link_sources(stack, parts) == [])
    kept = json.loads(side.read_text(encoding='utf-8'))
    check('връзката е записана и до файла', kept['sourceFiles'] == parts and kept['sourceNights'] == ['2026-11-17'], str(kept))
    desk.scan()
    check('и остава след обхождане', catalog.record(stack)['meta'].get('sourceFiles') == parts)
    check('непознат кадър се отказва', refused(lambda: catalog.link_sources(stack, ['no'])) and catalog.record(stack)['meta']['sourceFiles'] == parts)
    check('отмяната маха връзката и празния файл', catalog.link_sources(stack, []) == parts and not side.exists() and 'sourceFiles' not in catalog.record(stack)['meta'])
    catalog.link_sources(stack, parts)


def map_():
    """The blocks fill the place, do not cover each other, and are as big as the files."""
    from PySide6.QtCore import QRectF
    from Interface.memory_map import squarify
    sizes = [(n, s) for n, s in enumerate(sorted(np.random.default_rng(1).uniform(1, 90, 40), reverse=True))]
    room = QRectF(5, 7, 700, 430)
    placed = squarify(sizes, room)
    area = sum(s for _, s in sizes)
    check('картата: площта отговаря на размера', len(placed) == 40 and all(abs(r.width() * r.height() / (700 * 430) - sizes[n][1] / area) < 1e-9 for n, r in placed))
    inside = room.adjusted(-1e-6, -1e-6, 1e-6, 1e-6)
    apart = all((a & b).width() * (a & b).height() < 1e-6 for i, (_, a) in enumerate(placed) for _, b in placed[:i])
    check('картата: нищо не излиза и не се застъпва', apart and all(inside.contains(r) for _, r in placed))
    check('картата: празно място не я чупи', squarify(sizes, QRectF()) == [] and squarify([], room) == [])


def report(desk):
    """The numbers of an object against ones added by hand."""
    from Backend.Analysis import object_report as made
    folder = desk.root / 'S30 Pro' / 'M 45' / '2026-11-20'
    for n in range(3):
        frame(folder / f'r_{n}.fit', 60 + n, night='2026-11-20', minute=n, EXPTIME=20.0, FILTER='IRCUT', GAIN=80, **{'SET-TEMP': -10.0})
    for n, kind in enumerate(('Dark', 'Master Dark', 'Flat', 'Dark Flat', 'Bias')):
        frame(desk.root / 'S30 Pro' / 'calibration' / f'c_{n}.fit', 80 + n, night='2026-11-20', minute=30 + n, OBJECT=None, IMAGETYP=kind, EXPTIME=20.0, FILTER='IRCUT', GAIN=80)
    desk.scan()
    store = desk.app.store
    ids = {Path(r['relative']).name: r['id'] for r in desk.app.catalog.query(dict(archive='frames'))}
    for name, decision in ((f'l_{n}.fit', 'excluded' if n == 4 else None) for n in range(6)):
        desk.app.catalog.decide([ids[name]], decision)
    with store.db() as db:
        for n, fwhm in enumerate((2.0, 3.0, 4.0)):
            row = desk.app.catalog.record(ids[f'r_{n}.fit'])
            db.execute('INSERT INTO measurements VALUES(?,?,?)', (row['id'], f"v:{row['size']}:{row['mtime']}", json.dumps(dict(fwhm=fwhm, pixelScale=3.0))))
    found = made.report(store, 'M 45')
    rows = {(r['night'], r['filter']): r for r in found['rows']}
    first, second = rows['2026-11-17', 'LP'], rows['2026-11-20', 'IRCUT']
    check('отчет: без отхвърления, със заключения', first['number'] == 6 and first['seconds'] == 60 and found['leftOut'] == 1, str(first))
    check('отчет: втората нощ', second['number'] == 3 and second['seconds'] == 60 and second['gain'] == 80 and abs(second['fwhm'] - 9) < 1e-9, str(second))
    check('отчет: общо', found['number'] == 9 and found['seconds'] == 120 and found['nights'] == ['2026-11-17', '2026-11-20'])
    check('отчет: с отхвърления', made.report(store, 'M 45', skip_excluded=False)['number'] == 10)
    check('отчет: една нощ', [r['night'] for r in made.report(store, 'M 45', '2026-11-20')['rows']] == ['2026-11-20'])
    check('отчет: калибрация за същите настройки', [second[k] for k in made.CALIBRATION] == [2, 1, 1, 1] and [first[k] for k in made.CALIBRATION] == [0, 0, 1, 0],
          str([(r['night'], [r[k] for k in made.CALIBRATION]) for r in found['rows']]))
    text = made.astrobin(found, {made.filter_key(second): 4663})
    check('AstroBin: редовете са по правилата му', text.split('\n') == [
        'date,filter,number,duration,binning,gain,sensorCooling,fNumber,darks,flats,flatDarks,bias,meanFwhm',
        '2026-11-17,,6,10,1,200,,5,,,1,,', '2026-11-20,4663,3,20,1,80,-10,5,2,1,1,1,9'], '\n' + text)
    check('светлосила: Seestar я пише в APERTURE, други пишат отвор', made.f_number(dict(APERTURE=5.0), 'S50') == 5 and made.f_number(dict(APERTURE=100.0, FOCALLEN=500.0), 'X') is None
          and made.f_number(dict(APTDIA=100.0, FOCALLEN=500.0), 'X') == 5 and made.f_number(dict(FOCRATIO=4.0, APTDIA=1.0, FOCALLEN=9.0)) == 4)
    check('таблицата има ред за всяка нощ', len(made.table(found).strip().split('\r\n')) == 3)
    check('непознат обект: празен отчет', made.report(store, 'няма')['rows'] == [])


def tools(desk):
    """The three windows, used as by hand."""
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QMessageBox
    import time
    window, catalog = desk.window, desk.app.catalog
    asked, answer = [], [QMessageBox.Yes]
    QMessageBox.question = staticmethod(lambda *a, **k: asked.append(a[2]) or answer[0])
    QMessageBox.information = QMessageBox.warning = staticmethod(lambda *a, **k: asked.append(a[2]))

    def until(what, limit=20):
        end = time.time() + limit
        while not what() and time.time() < end:
            desk.qt.processEvents()
            time.sleep(.005)
        return bool(what())
    ids = {Path(r['relative']).name: r['id'] for r in catalog.query(dict(archive='frames'))}
    lights = [ids[f'l_{n}.fit'] for n in range(6)]
    for ident in lights:
        catalog.decide([ident], None)

    window.open_tool('Памет')
    memory = window.tools['Памет']
    check('Памет: чете архива', until(lambda: memory.made and memory.saving is not None))
    made = memory.made
    by_id = made.by_id()
    check('Памет: всички файлове и размери', sum(f.size for f in made.frames) == sum(r['size'] for r in catalog.query({})) and len(made.frames) == len(ids))
    check('Памет: в стак са четирите свързани', [f.name for f in made.frames if f.stacked] == [f'l_{n}.fit' for n in range(4)], str([f.name for f in made.frames if f.stacked]))
    check('Памет: отделно ниво за всяка дълбочина', all((memory.enter(p), memory.map.grab(), memory.path == p)[2] for p in (('frames',), ('frames', 'M 45'), ('frames', 'M 45', '2026-11-17'), ())))
    for i in range(memory.colours.count()):
        memory.colours.setCurrentIndex(i)
        memory.map.grab()
    memory.choose(lights[:2])
    check('Памет: избраното и връзките му', memory.picked() == lights[:2] and [c[0][0] for c in memory.links.columns] == ['chosen', ids['stack.fit']], str(memory.links.columns))
    answer[0] = QMessageBox.No
    memory.pack()
    memory.trash()
    desk.wait()
    check('Памет: „Не“ не прави нищо', len(asked) == 2 and '2 от тях са влезли в стак' in asked[1] and all((catalog.path(i)).name.endswith('.fit') for i in lights), str(asked))
    answer[0] = QMessageBox.Yes
    before = {i: digest(catalog.path(i)) for i in lights}
    memory.pack()
    check('Памет: компресира избраните', until(lambda: 'Компресирани: 2 от 2' in asked[-1]) and all(catalog.path(i).name.endswith('.fz') for i in lights[:2]), str(asked[-1:]))
    until(lambda: not memory.reading and not memory.later.isActive())
    window._step(window.history.undo)
    check('Памет: Ctrl+Z ги връща до байт', {i: digest(catalog.path(i)) for i in lights} == before)
    window._step(window.history.redo)
    check('Памет: Ctrl+Y ги компресира пак', all(catalog.path(i).name.endswith('.fz') for i in lights[:2]))
    window._step(window.history.undo)
    check('Памет: и второ връщане', {i: digest(catalog.path(i)) for i in lights} == before)
    until(lambda: not memory.reading and not memory.later.isActive() and not memory.again)
    memory.choose(lights[4:])
    memory.trash()
    check('Памет: в кошчето', until(lambda: len(catalog.trash_list()) == 2, 8), f'{asked[-2:]} {len(catalog.trash_list())} {memory.picked()} {lights[4:]}')
    desk.wait()
    window._step(window.history.undo)
    check('Памет: и обратно', not catalog.trash_list() and all((desk.root / 'S30 Pro/M 45/2026-11-17' / f'l_{n}.fit').is_file() for n in (4, 5)))
    desk.wait()
    until(lambda: not memory.reading and not memory.later.isActive())
    memory.choose([ids['stack.fit']])
    memory.show_in_archive()
    desk.wait()
    check('Памет: „Покажи в архива“', desk.panel.relative == 'S30 Pro/M 45/2026-11-17', desk.panel.relative)
    check('Памет: стакът показва от какво е направен', [c[0][0] for c in memory.links.columns] == ['parts', ids['stack.fit']])

    from PySide6.QtCore import QFile, Qt as Q
    from Backend.Archive.usage import measures
    from Interface import memory_tool
    catalog.link_sources(ids['stack.fit'], [])
    ready = lambda: not memory.reading and not memory.later.isActive() and not memory.again  # noqa: E731
    until(lambda: ready() and not memory.b_link.isHidden())
    real = memory_tool.LinkDialog.exec
    memory_tool.LinkDialog.exec = lambda dialog: 1  # OK, as it opens: the night of the stack is ticked
    try:
        memory.link()
    finally:
        memory_tool.LinkDialog.exec = real
    now = set(catalog.record(ids['stack.fit'])['meta'].get('sourceFiles') or ())
    check('Памет: „Свържи с кадрите“ взема нощта на стака', now == {ids[f'l_{n}.fit'] for n in range(6)} | {ids['locked.fit']}, str(len(now)))
    window._step(window.history.undo)
    check('Памет: и се връща', not catalog.record(ids['stack.fit'])['meta'].get('sourceFiles'))

    package, gone = desk.app.store.folder / 'Updates' / 'old.zip', []
    package.parent.mkdir(exist_ok=True)
    package.write_bytes(b'x' * 5000)
    desk.app.quality.run(lights[:3], threading.Event(), QUIET)
    memory.reload()
    until(lambda: ready() and memory.made.analyses and memory.made.updates)
    check('Памет: вижда анализа и кадрите му', memory.made.analyses[0]['ids'] == set(lights[:3]) and memory.made.updates == [package], str(memory.made.analyses))
    move, QFile.moveToTrash = QFile.moveToTrash, staticmethod(lambda path: gone.append(path) or True)  # not into the real Recycle Bin
    try:
        memory.clear_updates()
    finally:
        QFile.moveToTrash = move
    check('Памет: старите обновявания отиват в кошчето на Windows', gone == [str(package)], str(gone))
    def tick(dialog):
        dialog.list.item(0).setCheckState(Q.Checked)
        return 1
    real, memory_tool.ReportsDialog.exec = memory_tool.ReportsDialog.exec, tick
    try:
        memory.clear_reports()
    finally:
        memory_tool.ReportsDialog.exec = real
    check('Памет: отбелязаният анализ се изтрива, измерванията остават', not desk.app.quality.history()['entries'] and len(measures(desk.app.store, lights[:3])) == 3)
    until(ready)

    ids = {Path(r['relative']).name: r['id'] for r in catalog.query(dict(archive='frames'))}
    lights = [ids[f'l_{n}.fit'] for n in range(6)]
    memory.choose(lights)
    memory.blink()
    blink = window.tools['Бърз преглед']
    until(lambda: len(blink.rows) == 6 and blink.order)
    check('Преглед: докато чете, не казва, че няма кадри', blink.whole.made is not None or blink.whole.caption == 'Зареждане…', blink.whole.caption)
    until(lambda: blink.order[0] in blink.pictures)
    check('Преглед: кадрите са по време', blink.order == lights, str(len(blink.order)))
    def press(code, qt=Qt.Key_unknown, text=''):
        blink.keyPressEvent(QKeyEvent(QEvent.KeyPress, qt, Qt.NoModifier, 0, code, 0, text))
    press(0x41, text='а')  # a Cyrillic layout writes another letter with the same key
    press(0x58, text='ь')
    check('Преглед: A одобрява, X отхвърля, и отива напред', catalog.decisions(lights) == {lights[0]: 'approved', lights[1]: 'excluded'} and blink.at == 2, str(catalog.decisions(lights)))
    window._step(window.history.undo)
    check('Преглед: Ctrl+Z връща последното и показва кадъра му', catalog.decisions(lights) == {lights[0]: 'approved'} and blink.at == 1)
    window._step(window.history.redo)
    check('Преглед: Ctrl+Y', catalog.decisions(lights)[lights[1]] == 'excluded')
    blink.show_.setCurrentIndex(blink.show_.findData('excluded'))
    check('Преглед: само отхвърлените', blink.order == [lights[1]])
    blink.show_.setCurrentIndex(0)
    blink.b_loop.setChecked(False)
    press(0, Qt.Key_Home)
    press(0, Qt.Key_Space)
    check('Преглед: филмът стига до края и спира', until(lambda: not blink.film.isActive()) and blink.at == 5)
    blink.b_loop.setChecked(True)
    blink.go(4)
    press(0, Qt.Key_Space)
    check('Преглед: филмът почва отначало', until(lambda: blink.at == 0) and blink.film.isActive())
    press(0, Qt.Key_Space)
    linked(desk, blink, lights, until)
    blink.set_files(lights[:3])
    check('Преглед: избор в архива не сменя кадрите сам', len(blink.rows) == 6 and not blink.b_load.isHidden())
    path = catalog.path(lights[2])
    content = path.read_bytes()
    path.write_bytes(b'broken')
    blink._renew()
    blink.go(2)
    check('Преглед: повреден файл се казва на мястото му', until(lambda: lights[2] in blink.pictures) and blink.pictures[lights[2]].problem != '')
    blink.whole.grab()
    path.write_bytes(content)
    turn, own = blink.turn, next(w for w in window.workspace.subWindowList() if w.widget() is blink)
    own.close()
    stopped = blink.turn > turn
    desk.qt.sendPostedEvents(None, QEvent.DeferredDelete)
    check('Преглед: при затваряне спира четенето и се маха', stopped and 'Бърз преглед' not in window.tools)

    window.open_tool('Отчет за обект')
    page = window.tools['Отчет за обект']
    page.touched = True
    until(lambda: page.object.count())
    page.object.setCurrentIndex(page.object.findData('M 45'))
    check('Отчет: показва обекта', until(lambda: page.made and page.made['object'] == 'M 45' and len(page.fields) == 2), str(page.made and page.made['object']))
    field = page.fields['S30 Pro|LP']
    field.setText('4663')
    page.copy()
    from PySide6.QtGui import QGuiApplication
    check('Отчет: копираното има номера', ',4663,' in QGuiApplication.clipboard().text(), QGuiApplication.clipboard().text())
    until(lambda: not page.saving.isActive())
    from Backend.Foundation.runtime import Settings
    check('Отчет: номерът е запомнен', Settings(desk.app.store).value['astrobinFilters'] == {'S30 Pro|LP': 4663})
    target = desk.root.parent / 'report.png'
    page._target = lambda title, suffix: str(target.with_suffix(suffix))
    page.save_png()
    page.save_csv()
    check('Отчет: снимка и таблица', target.stat().st_size > 5000 and target.with_suffix('.csv').read_text(encoding='utf-8-sig').startswith('Обект,Нощ'))


def linked(desk, blink, lights, until):
    """A plugin's table of frames and the quick view: a frame chosen in one is shown in the other."""
    from Interface.frames_view import FramesView
    from Interface.plugin_ui import PluginForm
    view, asked = FramesView(desk.app), []
    view.asked.connect(asked.append)
    rows = [dict(id=i, name=f'{n}.fit', group='cloud' if n in (2, 3) else 'good', count=100 - n) for n, i in enumerate(lights)]
    view.take(dict(type='frames', id='f', command='choose', value=lights[1], rows=rows, columns=[dict(key='count', label='Звезди')], x=dict(key='count', label='X'), y=dict(key='count', label='Y'),
                   groups=[dict(id='good', label='Добри', color='#5bd08a', plain=True), dict(id='cloud', label='Облак', color='#ffb454')]))
    blink.link(view)
    check('Свързване: същите кадри и същият избран', blink.order == lights and blink.at == 1 and not blink.b_column.isChecked(), str(blink.at))
    view._pick(lights[3])
    check('Свързване: избраният в таблицата се показва в прегледа', blink.at == 3)
    blink.step(1)
    check('Свързване: и обратно', view.current_frame() == view.table.here == lights[4])
    check('Свързване: плъгинът научава кой е избран', until(lambda: asked and asked[-1] == lights[4]), str(asked))
    blink.decide('excluded')
    check('Свързване: решението се вижда в таблицата', view.row(lights[4])['decision'] == 'excluded' and view.table.item(4, 0).text() == '✕')
    desk.window._step(desk.window.history.undo)
    view._only('cloud')
    check('Свързване: филтърът важи и за прегледа', blink.order == lights[2:4], str(len(blink.order)))
    view._only('')
    blink.unlink()
    view.deleteLater()
    form, done, real = PluginForm(desk.app, 'p', 'c', lambda: {}), [], desk.app.plugins.input
    form.render([dict(type='button', id=i, label=i, command=i) for i in 'abc'])
    desk.app.plugins.input = lambda plugin, place, element, *a: done.append(element) or threading.Event().wait(.05)
    try:
        for e, _ in list(form.shown) * 2:
            form.send(e)
        check('Плъгин: бързите щраквания се изпълняват поред, нито едно не се губи', until(lambda: len(done) == 6) and done == list('abcabc'), str(done))
        until(lambda: not form.busy)
    finally:
        desk.app.plugins.input = real
    form.deleteLater()


def align():
    """The way between two frames, found from their stars, puts a star where it is in the other one."""
    from Backend.Analysis.quality import measure
    from Interface.blink_tool import Plan
    import tempfile
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        one, two = frame(Path(folder) / '1.fit', 1), frame(Path(folder) / '2.fit', 2, shift=(9, -14))
        results = {i: measure((i, str(p), 'frame')) for i, p in (('1', one), ('2', two))}
    rows = {i: dict(id=i, stars=100 - int(i), group=0, width=SIZE[1], height=SIZE[0]) for i in results}
    plan = Plan(None, rows, True, True, SIZE, 0)
    plan._stars = results.get
    matrix = plan.matrix('2')
    y, x = STARS[7]
    moved = None if matrix is None else np.array(matrix) @ (x - 14, y + 9, 1)
    check('подравняване: звездата идва на мястото си', moved is not None and np.hypot(moved[0] - x, moved[1] - y) < .3, str(moved))
    plan._stars, plan.matrices, plan.stars = lambda i: None, {}, {}
    check('подравняване: без измерване няма', plan.matrix('2') is None)


def main():
    with tempfile.TemporaryDirectory(prefix='astro-tools-', ignore_cleanup_errors=True) as temporary:
        base, parts = Path(temporary), sys.argv[1:] or ['files', 'archive', 'again', 'tools']
        if 'files' in parts:
            files(base)
            map_()
            align()
        if 'again' in parts:
            again()
        if {'archive', 'tools'} & set(parts):
            desk = check_explorer.Desk(base, ['M 1'], window=True)
            try:
                if 'archive' in parts:
                    archive(desk, base)
                else:
                    night(desk)
                if 'tools' in parts:
                    links(desk)
                    report(desk)
                    tools(desk)
            finally:
                QThreadPool.globalInstance().waitForDone(5000)
                desk.window.close()
                desk.app.close()
    print('\nНеуспешни: ' + ', '.join(failures) if failures else '\nВсичко е наред.')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
