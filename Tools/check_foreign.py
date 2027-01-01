"""Archives of other computers: one program reads the archive of another (Backend/Archive/foreign.py).

Two catalogues in a temporary folder, without a window and without a network: the connection is a function that
copies the files. Run: .runtime/python/python.exe -B Tools/check_foreign.py"""
import gzip, json, os, shutil, sys, tempfile, threading, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class NoWindow:
    """The core must work on a computer without a window: any use of PySide6 here is a failure."""
    def find_spec(self, name, path=None, target=None):
        if name.split('.')[0] in ('PySide6', 'shiboken6'):
            raise ImportError('no window here: ' + name)


sys.meta_path.insert(0, NoWindow())
import numpy as np
from astropy.io import fits
from Backend.Archive import foreign
from Backend.Foundation.runtime import Store
from Core.app import App

OWNER, COUNT, passed = 'sharing-test', 8, []


def check(name, good, said=''):
    assert good, f'{name} {said}'
    passed.append(name)
    print('OK ', name, flush=True)


def refused(name, call):
    try:
        call()
    except (ValueError, OSError) as error:
        return check(f'{name}: {error}', True)
    raise AssertionError(name + ' was allowed')


def frame(path, number, seed=5):
    """A sky with stars, so quality has what to measure."""
    r = np.random.default_rng(seed)
    h, w = 400, 600
    data = 1000 + np.random.default_rng([seed, number]).normal(0, 8, (h, w))
    Y, X = np.mgrid[:h, :w]
    for x, y, light in zip(r.uniform(20, w - 20, 60), r.uniform(20, h - 20, 60), np.exp(r.uniform(6, 9, 60))):
        data += light * np.exp(-((X - x - number * .5) ** 2 + (Y - y) ** 2) / 4.5)
    header = fits.Header(dict(OBJECT='M 45', TELESCOP='T1', FILTER='L', EXPTIME=30., IMAGETYP='Light', SITELAT=1.0,
                              **{'DATE-OBS': f'2026-11-17T20:{number:02d}:00'}))
    fits.PrimaryHDU(data.clip(0, 65535).astype(np.uint16), header).writeto(path)


def program(folder):
    (folder / 'Data').mkdir(parents=True)
    (folder / 'Plugins').mkdir()
    return App(store=Store(folder / 'Data'), plugin_folder=folder / 'Plugins')


def main(work):
    reserve, foreign.Foreign.KEEP_FREE = foreign.Foreign.KEEP_FREE, 10**8  # the test needs little and must not depend on how full this disk is
    host, guest = program(work / 'host'), program(work / 'guest')
    archive, incoming = work / 'archive', work / 'new'
    archive.mkdir(), incoming.mkdir()
    for number in range(COUNT):
        frame(incoming / f'Light_{number:03d}.fit', number)
    host.save_settings(dict(archives=[dict(a, path=str(archive)) if a['id'] == 'frames' else a for a in host.settings.value['archives']]))
    report = host.catalog.import_files(sorted(incoming.iterdir()), threading.Event(), lambda *a: None, forced_archive='frames')
    assert len(report['imported']) == COUNT, report

    # What the plugin would do: a catalogue file and the files behind the keys.
    away, brought, likes = threading.Event(), [], {}
    storage = guest.plugins.settings_path(OWNER).parent
    def published():
        blob = storage / 'catalog.gz'
        out = host.catalog.foreign.export('frames', blob)
        return blob, {key: Path(place) for key, place, _, _ in out['files']}
    def fetch(archive, files, cancel, told):
        if away.is_set():
            raise OSError('Компютърът не е достъпен.')
        _, places = published()
        for key, target, size, mtime, *like in files:
            shutil.copy2(places[key], target)
            brought.append(key)
            likes[key] = like and like[0]
        told(sum(f[2] for f in files), 1.)
    def refresh(archive, cancel):
        if away.is_set():
            raise OSError('Компютърът не е достъпен.')
        services.share(OWNER, 'share-sync', dict(id=archive, file=str(published()[0])))
    def send(archive, files, context, cancel, told):
        answers = []
        for source, _, _ in files:
            r = host.catalog.import_files([source], threading.Event(), lambda *a: None, forced_archive='frames', context=context)
            answers.append(dict(paths=[host.catalog.record(i)['relative'] for i in r['imported']], duplicate=bool(r['duplicates'])))
        return answers
    services = guest.plugins.archive_services
    services.share(OWNER, 'share-connect', dict(fetch=fetch, refresh=refresh, send=send))
    ident = services.share(OWNER, 'share-attach', dict(source='peer/frames', name='Другият', kind='frames'))['id']
    check('the same source gives the same archive', services.share(OWNER, 'share-attach', dict(source='peer/frames', name='Другият', kind='frames'))['id'] == ident)

    guest.wait_task(guest.start_index(ident))
    catalog = guest.catalog
    rows = catalog.query(dict(archive=ident))
    ids = [r['id'] for r in rows]
    check('the catalogue came without the files', len(rows) == COUNT and not brought)
    first = guest.call('archive.list', dict(archiveId=ident))
    check('the folders are listed', first['directFolders'] == 1 and not brought)
    deep = rows[0]['relative'].rpartition('/')[0]
    page = guest.call('archive.list', dict(archiveId=ident, relativePath=deep))
    check('the frames are listed with their data', len(page['entries']) == COUNT and all(e['info'].get('object') == 'M 45' for e in page['entries']) and not brought)
    check('the folder has its summary', guest.call('archive.summary', dict(archiveId=ident))['files'] == COUNT and not brought)
    check('rows of folders and files', all(not r['details'].get('problem') for r in guest.call('archive.rows', dict(requests=[
        dict(archiveId=ident, relativePath=deep), dict(archiveId=ident, relativePath=rows[0]['relative'])]))) and not brought)

    check('the chosen ids are found', len(catalog.query(dict(ids=ids))) == COUNT)
    check('search inside it finds them', catalog.search.search(dict(archive=ident, text='M 45'))['total'] == COUNT)
    check('they are not counted with the own frames', not catalog.query() and not catalog.search.search(dict(text='M 45'))['total']
          and 'M 45' not in catalog.search.facets()['object'] and 'M 45' in catalog.search.facets(ident)['object'])
    from Backend.Analysis.object_report import objects
    check('nor in the report of an object', not objects(guest.store) and objects(host.store))
    from Backend.Archive.usage import Usage
    check('nor in the used space', not Usage(guest).read().frames)

    small, asked = True, []
    def glance(archive, file):
        asked.append(file)
        Path(file[1]).write_bytes(b'small')
        return small
    check('without a small copy the program waits for the file', catalog.glance(ids[0]) is None)
    services.share(OWNER, 'share-connect', dict(fetch=fetch, refresh=refresh, send=send, glance=glance))
    look = catalog.glance(ids[0])
    check('a small copy comes before the file', look.read_bytes() == b'small' and [p.name for p in look.parent.iterdir()] == [look.name]
          and asked[0][2:] == [rows[0]['size'], rows[0]['mtime']] and not brought and not catalog.here(ids[0]))
    look.write_bytes(b'kept')
    check('it is kept for the next time', catalog.glance(ids[0]).read_bytes() == b'kept' and len(asked) == 1)
    threads = [threading.Thread(target=catalog.glance, args=(ids[1],)) for _ in range(6)]
    [t.start() for t in threads], [t.join(20) for t in threads]
    check('six who ask bring one small copy', len(asked) == 2)
    stop = threading.Event()
    catalog.look_ahead(ids[1:4], stop)
    check('the small copies of the next frames come ahead', len(asked) == 4 and not brought)
    stop.set()
    catalog.look_ahead(ids[4:], stop)
    check('until they are not needed', len(asked) == 4)
    most, foreign.SMALL = foreign.SMALL, 2
    catalog.glance(ids[4])
    foreign.SMALL = most
    check('only the last ones are kept', len(list(look.parent.iterdir())) == 2 and any(p.name.startswith(ids[4]) for p in look.parent.iterdir()))
    catalog.foreign.clear(ids)
    check('they go with the archive', not list(look.parent.iterdir()))
    small = False
    check('the other computer may have none', catalog.glance(ids[0]) is None and not list(look.parent.iterdir()))
    path = catalog.path(ids[0])
    asked.clear()
    check('of a file that is here none is asked for', catalog.glance(ids[0]) is None and not asked)
    check('one frame is opened', path.is_file() and len(brought) == 1 and path.name == Path(rows[0]['relative']).name)
    catalog.path(ids[0])
    check('a second time it is already here', len(brought) == 1)
    guest.open_viewer(dict(id=ids[0]))
    result = guest.wait_task(guest.start_analysis(dict(ids=ids)))
    check('quality measures them', len(result['frames']) == COUNT and all(f['stars'] > 10 and not f.get('error') for f in result['frames']) and len(brought) == COUNT)
    of = {r['meta']['remoteKey']: r for r in map(catalog.record, ids)}  # which one depends on how many had come when each was asked for
    check('with each goes one like it that is here', likes.pop(brought[0]) == [] and len(likes) == COUNT - 1
          and all(like and like[0] in brought[:brought.index(key)] and Path(like[1]) == catalog.path(of[like[0]]['id']) and like[2] == of[like[0]]['mtime']
                  for key, like in likes.items()), likes)
    def limit(size):
        catalog.foreign.keep_on([('', size)])
    limit(0)
    check('the temporary folder can be emptied', catalog.foreign.used() == (0, 0))
    limit(10**9)
    guest.wait_task(guest.start_analysis(dict(ids=ids)))
    check('measured frames are not brought again', len(brought) == COUNT)

    guest.shared_decision(dict(ids=ids[:2], decision='excluded'))
    check('decisions are kept here', [r['decision'] for r in catalog.query(dict(ids=ids[:2]))] == ['excluded'] * 2 and not host.catalog.decisions([r['id'] for r in host.catalog.query()]))

    # Nothing may change in the other computer's archive.
    refused('trash', lambda: catalog.trash(ids[:1], confirmed=True))
    refused('tag', lambda: catalog.set_tag(ids[:1], dict(kind='photometry')))
    refused('sources of a stack', lambda: catalog.link_sources(ids[0], ids[1:3]))
    refused('rename', lambda: catalog.rename(ident, rows[0]['relative'], 'x.fit'))
    refused('new folder', lambda: guest.archive_editor.create_folder(ident, '', 'x'))
    refused('other metadata', lambda: guest.archive_editor.preview(ident, '', dict(object='M 31')))
    refused('GIF beside the frames', lambda: guest.tool_gif.save(ids[:3], cancel=threading.Event(), progress=lambda *a: None))
    refused('sharing it further', lambda: catalog.foreign.export(ident, storage / 'x.gz'))
    solved = guest.tool_solver.solve(ids[0], write=True, cancel=threading.Event())
    check('coordinates are not written', bool(solved.get('error')))

    # What changed on the other side.
    kept = catalog.record(ids[3])
    host.catalog.trash([host.catalog.query()[0]['id']], confirmed=True)
    frame(work / 'late.fit', 30)
    host.catalog.import_files([work / 'late.fit'], threading.Event(), lambda *a: None, forced_archive='frames')
    browse, go_on = catalog.browse, threading.Event()
    seen, read = browse.get(ident), browse._read
    browse._read = lambda archive: (go_on.wait(20), read(archive))[1]
    out = {}
    syncing = threading.Thread(target=lambda: out.update(services.share(OWNER, 'share-sync', dict(id=ident, file=str(published()[0])))))
    syncing.start()
    while browse.revision(ident) == seen['revision'] and syncing.is_alive():
        time.sleep(.01)
    begun = time.monotonic()
    check('while a new catalogue is read the old one answers at once', browse.get(ident) is seen and browse.ready(ident) and browse.shown(ident) == seen['revision'] and time.monotonic() - begun < .5)
    go_on.set(), syncing.join(20)
    browse._read = read
    check('and then the new one', browse.get(ident) is not seen and browse.shown(ident) == browse.revision(ident) and len(browse.get(ident)['files']) == COUNT)
    again = browse.get(ident)
    services.share(OWNER, 'share-sync', dict(id=ident, file=str(published()[0])))
    check('a catalogue without news is not read again', browse.get(ident) is again)
    check('only the difference is written', (out['files'], out['changed'], out['removed']) == (COUNT, 1, 1) and catalog.record(ids[3]) == kept)
    check('search follows', catalog.search.search(dict(archive=ident, text='M 45'))['total'] == COUNT)

    # Two tools, one file; and a limit that does not hold everything.
    ids = [r['id'] for r in catalog.query(dict(archive=ident))]
    size = catalog.record(ids[0])['size']
    def empty():
        limit(0), limit(10**9)
        brought.clear()
    counts = []
    for _ in range(20):
        empty()
        threads = [threading.Thread(target=catalog.path, args=(ids[0],)) for _ in range(6)]
        [t.start() for t in threads], [t.join(20) for t in threads]
        counts.append(len(brought))
    check('six readers bring one copy', counts == [1] * 20)
    empty()
    catalog.bring(ids[:4])
    check('when none is here, one comes before the others', [likes[key] and likes[key][0] for key in brought] == [[], *[brought[0]] * 3], likes)
    empty()
    real, asked = catalog.foreign.here, []
    def here(row):
        """The slow reader sees that the file is missing, and another one brings it before the slow one goes on."""
        found = real(row)
        if threading.current_thread() is slow:
            asked.append(found)
            if len(asked) == 2:
                other = threading.Thread(target=catalog.path, args=(ids[0],))
                other.start(), other.join(20)
        return found
    slow = threading.Thread(target=catalog.path, args=(ids[0],))
    catalog.foreign.here = here
    slow.start(), slow.join(30)
    del catalog.foreign.here
    check('a reader that was late does not bring it again', asked[:2] == [False, False] and len(brought) == 1)
    limit(int(size * 3.5))
    for i in ids:
        assert catalog.path(i).is_file()
    check('the limit holds and the newest stay', catalog.foreign.used()[1] == 3 and catalog.foreign.here(catalog.record(ids[-1])))
    refused('more than fits, all together', lambda: catalog.bring(ids, whole=True))

    # A nearly full disk, with the reserve the user has.
    def nearly_full(free, call):
        usage = shutil.disk_usage
        empty()
        catalog.foreign.KEEP_FREE = reserve
        limit(50 * 10**9)
        shutil.disk_usage = lambda path: usage(path)._replace(free=free)
        try:
            return call()
        except OSError as error:
            return str(error)
        finally:
            shutil.disk_usage = usage
            del catalog.foreign.KEEP_FREE
    check('a frame opens with 4.7 GB free', isinstance(said := nearly_full(4_700_000_000, lambda: catalog.path(ids[0])), Path), said)
    said = nearly_full(reserve + 1000, lambda: catalog.path(ids[0]))
    check(f'a full disk is named: {said}', 'Диск' in said and 'плъгина' not in said and 'трябват 0.0' not in said)
    empty()
    limit(int(size * 3.5))
    for i in ids:
        catalog.path(i)
    with open(catalog.path(ids[-1]), 'rb'):
        for i in ids[:4]:
            catalog.path(i)
        check('a file in use is not removed', catalog.foreign.here(catalog.record(ids[-1])))
    limit(10**9)

    real_scan, scanned = foreign.os.scandir, []
    foreign.os.scandir = lambda place: (scanned.append(place), real_scan(place))[1]
    catalog.foreign.state_of_disks(), scanned.clear()
    now = catalog.foreign.state_of_disks()[0]
    foreign.os.scandir = real_scan
    check('the disk is not read again for every frame', not scanned and now['files'] == sum(catalog.here(i) for i in ids) and now['used'] == now['files'] * size, (now, scanned))
    gone = next(i for i in ids if catalog.here(i))
    shutil.rmtree(catalog.foreign.home / gone)
    check('a copy removed by hand comes again', catalog.path(gone).stat().st_size == size)

    # Several disks: the first is filled first, then the next; the oldest leave only when there is no room on any.
    here, letters = catalog.foreign, {'X:': work / 'X', 'Y:': work / 'Y'}
    for folder in letters.values():
        folder.mkdir()
    real_drives, real_folder = foreign.drives, foreign.Foreign.folder_of
    foreign.drives = lambda: {drive: shutil.disk_usage(folder).free for drive, folder in letters.items() if folder.is_dir()}
    foreign.Foreign.folder_of = lambda self, drive: letters[drive] / foreign.TEMP if drive else real_folder(self, drive)
    def on(drive):
        return [i for i in ids if (here.folder_of(drive) / i).is_dir()]
    empty()
    here.keep_on([('X:', int(size * 2.5)), ('', int(size * 3.5)), ('Y:', int(size * 1.5))])
    mine = letters['X:'] / 'моите снимки'  # the user's own things on that disk
    mine.mkdir(), (mine / 'a.fit').write_bytes(b'mine')
    (letters['X:'] / foreign.TEMP / 'notes').mkdir(parents=True), (letters['X:'] / foreign.TEMP / 'notes' / 'b.txt').write_bytes(b'mine too')
    for i in ids[:6]:
        catalog.path(i)
    check('the disks are filled in their order', (on('X:'), on(''), on('Y:')) == (ids[:2], ids[2:5], ids[5:6]))
    catalog.path(ids[0])  # used again: now the second is the oldest
    catalog.path(ids[6])
    check('with all full the oldest leaves and its place is taken', (on('X:'), on(''), on('Y:')) == ([ids[0], ids[6]], ids[2:5], ids[5:6]))
    check('a file is found on whichever disk it is', catalog.path(ids[3]).is_relative_to(here.folder_of('')) and catalog.place(ids[5]).is_relative_to(letters['Y:']) and len(brought) == 7)
    now = here.state_of_disks()[0]
    check('each disk says what it holds', (now['drive'], now['files'], now['used']) == ('X:', 2, 2 * size) and not here.others())
    check('a whole selection is spread over the disks', catalog.bring(ids[:6], whole=True) is None and all(catalog.here(i) for i in ids[:6]))
    refused('more than all disks hold', lambda: catalog.bring(ids, whole=True))
    letters['X:'].rename(work / 'away')
    brought.clear()
    check('a disk that is taken out is passed over', catalog.path(ids[0]).is_file() and not catalog.path(ids[0]).is_relative_to(letters['X:']) and brought and here.state_of_disks()[0]['free'] is None)
    refused('a place that is not a disk', lambda: here.keep_on([('', 10**9), ('..', 10**9)]))
    refused('the disk of the program by its letter', lambda: here.keep_on([('', 10**9), (here.home.drive.upper(), 10**9)]))
    refused('no disk at all', lambda: here.keep_on([]))
    refused('the same disk twice', lambda: here.keep_on([('Y:', 10**9), ('Y:', 10**9)]))
    here.keep_on([('X:', 10**9), ('', 10**9)])  # Y: is no longer used, X: is remembered while it is away
    check('a disk that is no longer used is left clean', not (letters['Y:'] / foreign.TEMP).exists() and letters['Y:'].is_dir())
    (work / 'away').rename(letters['X:'])
    here.keep_on([('', 10**9)])
    check('only the copies are removed from it, nothing of the user', (mine / 'a.fit').read_bytes() == b'mine' and [p.name for p in (letters['X:'] / foreign.TEMP).iterdir()] == ['notes'])
    foreign.drives, foreign.Foreign.folder_of = real_drives, real_folder
    drives = foreign.drives()
    check('the disks of this computer are known', all(len(d) == 2 and free >= 0 for d, free in drives.items()) and not {o['drive'] for o in here.others()} & {here.home.drive}, drives)
    empty()

    # Files for the other archive.
    frame(work / 'mine.fit', 40)
    sent = catalog.import_files([work / 'mine.fit'], threading.Event(), lambda *a: None, forced_archive=ident)
    check('a file is added to the other archive', len(sent['imported']) == 1 and not sent['errors'] and (work / 'mine.fit').is_file() and len(host.catalog.query()) == COUNT + 1)
    own = work / 'own'
    own.mkdir()
    guest.save_settings(dict(archives=[dict(a, path=str(own)) if a['id'] == 'frames' else a for a in guest.settings.value['archives']]))
    check('saving the settings keeps the foreign archive', guest.settings.archive(ident)['ownerPlugin'] == OWNER)
    empty()
    foreign.PART = int(size * 1.5)  # one by one
    gone, rows = rows[0]['relative'], catalog.query(dict(archive=ident))
    mine = guest.wait_task(guest.take_frames(dict(archiveId=ident, relativePaths=[gone, *(r['relative'] for r in rows[:3])], targetArchiveId='frames')))
    refused('move out', lambda: guest.archive_editor.move_preview(ident, rows[1]['relative'], 'frames', ''))
    refused('move in', lambda: guest.archive_editor.move_preview('frames', catalog.query()[0]['relative'], ident, ''))
    check('frames are taken into the own archive', len(mine['imported']) == 3 and len(catalog.query()) == 3)
    check('one that is gone there is told', len(mine['errors']) == 1 and Path(gone).name in mine['errors'][0]['problem'])
    folder = rows[0]['relative'].split('/')[0]
    again = guest.wait_task(guest.take_frames(dict(archiveId=ident, relativePaths=[folder], targetArchiveId='frames')))
    inside = sum(r['relative'].startswith(folder + '/') for r in catalog.query(dict(archive=ident)))
    check('a whole folder too, and what is there already is not doubled', len(again['duplicates']) == 3 and len(again['imported']) == inside - 3 and len(catalog.query()) == inside)
    refused('into another foreign archive', lambda: guest.wait_task(guest.take_frames(dict(archiveId=ident, relativePaths=[folder], targetArchiveId=ident))))

    # The other computer is off.
    empty()
    catalog.path(ids[0])
    away.set()
    started = time.perf_counter()
    state = guest.wait_task(guest.start_index(ident))
    check('a refresh tells it is away and keeps the records', state['unavailable'] and len(catalog.query(dict(archive=ident))) == COUNT + 1)
    refused('a file that is not here', lambda: catalog.path(ids[5]))
    check('what is here still opens', catalog.path(ids[0]).is_file())
    result = guest.wait_task(guest.start_analysis(dict(ids=[r['id'] for r in catalog.query(dict(archive=ident))])))
    check('quality says which frames it could not get', any('достъпен' in str(f.get('error')) for f in result['frames']) and any(not f.get('error') for f in result['frames']))
    check('nobody waits long', time.perf_counter() - started < 20)
    away.clear()
    result = guest.wait_task(guest.start_analysis(dict(ids=[r['id'] for r in catalog.query(dict(archive=ident))])))
    check('they are measured when it is back', not any(f.get('error') for f in result['frames']))

    # A catalogue that lies.
    bad = storage / 'bad.gz'
    def record(key='1' * 32, relative='a.fit', size=1, mtime=1, meta=None):
        return json.dumps([key, relative, size, mtime, 0, meta or {}]).encode() + b'\n'
    odd = [record(str(n) * 32, name) for n, name in enumerate(['../a.fit', 'C:/a.fit', '/a.fit', 'a/../../b.fit', 'NUL.fit', 'a\\b.fit', 'x/ .fit', '', 'a:b.fit'], 1)]
    wrong = record('a' * 32, 'ok.fit', 5, 5, dict(frames='много', object=['x'], width={}, headers=3, tag='x', sourceNights=5, night=None, kind=7))
    bad.write_bytes(gzip.compress(b''.join(odd) + wrong + record('b' * 32, 'OK.fit')))
    out = catalog.foreign.sync(ident, bad)
    check('dangerous names are left out', out['files'] == 1 and catalog.query(dict(archive=ident))[0]['relative'] == 'ok.fit')
    page = guest.call('archive.list', dict(archiveId=ident))
    check('wrong values do not break the list', page['entries'][0]['name'] == 'ok.fit' and guest.call('archive.summary', dict(archiveId=ident))['files'] == 1)
    for name, raw in dict(cut=gzip.compress(record())[:-9], text=b'not a catalogue', shape=gzip.compress(b'{"a":1}\n')).items():
        bad.write_bytes(raw)
        try:
            catalog.foreign.sync(ident, bad)
            raise AssertionError(name)
        except (ValueError, OSError, EOFError) as error:
            check(f'a broken catalogue is refused ({name}: {type(error).__name__}) and changes nothing', len(catalog.query(dict(archive=ident))) == 1)

    refused('the button in Settings', lambda: guest.remove_archive(dict(archiveId=ident, confirmed=True)))
    refused('another plugin', lambda: services.share('other-plugin', 'share-detach', dict(id=ident)))
    services.share(OWNER, 'share-detach', dict(id=ident))
    check('it can be removed', not any(foreign.is_foreign(a['id']) for a in guest.settings.value['archives']) and catalog.foreign.used()[1] == 0)
    check('the other computer has everything', len(host.catalog.query()) == COUNT + 1 and all(host.catalog.path(r['id']).is_file() for r in host.catalog.query()))
    check('no window was needed', not any(m.startswith('PySide6') for m in sys.modules))
    host.close(), guest.close()


if __name__ == '__main__':
    begun = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix='foreign-', ignore_cleanup_errors=True) as folder:
        main(Path(folder).resolve())
    print(f'{len(passed)} checks, {time.perf_counter() - begun:.1f} s')
