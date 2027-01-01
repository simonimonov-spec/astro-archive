"""The archives of another computer shown as one with the own ones (Backend/Archive/joint.py).

Two catalogues in a temporary folder, without a window and without a network.
Run: .runtime/python/python.exe -B Tools/check_joint.py"""
import sys, tempfile, threading, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np
from check_foreign import OWNER, check, fits, foreign, passed, program  # also: no window can be used


def frame(folder, name, thing='M 42', telescope='T1', night='2026-11-17', side=40, light=1000, filter='L'):
    header = fits.Header(dict(OBJECT=thing, TELESCOP=telescope, FILTER=filter, EXPTIME=30., IMAGETYP='Light', **{'DATE-OBS': f'{night}T20:00:00'}))
    fits.PrimaryHDU(np.full((side, side), light, np.uint16), header).writeto(folder / name)


def fill(app, folder, *frames):
    """An archive with these frames, in the program's own structure."""
    archive, incoming = folder / 'archive', folder / 'new'
    archive.mkdir(), incoming.mkdir()
    for name, about in frames:
        frame(incoming, name, **about)
    app.save_settings(dict(archives=[dict(a, path=str(archive)) if a['id'] == 'frames' else a for a in app.settings.value['archives']]))
    report = app.catalog.import_files(sorted(incoming.iterdir()), threading.Event(), lambda *a: None, forced_archive='frames')
    assert len(report['imported']) == len(frames), report


def main(work):
    host, guest = program(work / 'host'), program(work / 'guest')
    fill(host, work / 'host', ('a.fit', {}), ('b.fit', dict(light=2000)), ('c.fit', dict(light=3000)), *((f'{n}.fit', dict(thing='M 31', telescope='T2', night=f'2026-11-1{n}', light=n)) for n in (1, 2)))
    fill(guest, work / 'guest', ('a.fit', {}), ('b.fit', dict(side=70)), ('d.fit', dict(night='2026-11-20', filter='Ha')), ('e.fit', dict(thing='M 33')))
    services, catalog, joint = guest.plugins.archive_services, guest.catalog, guest.catalog.joint
    told = []
    emit, guest.events.emit = guest.events.emit, lambda name, **k: (told.append(name), emit(name, **k))[1]

    blob = guest.plugins.settings_path(OWNER).parent / 'catalog.gz'
    host.catalog.foreign.export('frames', blob)
    link = dict(fetch=None, refresh=None, send=None)
    services.share(OWNER, 'share-connect', {key: lambda *a: None for key in link})
    def attach(source, name, kind='frames'):
        return services.share(OWNER, 'share-attach', dict(source=source, name=name, kind=kind))['id']
    own = next(a['name'] for a in guest.settings.value['archives'] if a['id'] == 'frames')
    away = attach('peer/frames', f'Обсерватория · {own}')
    services.share(OWNER, 'share-sync', dict(id=away, file=str(blob)))
    shown = lambda: [[a['id'] for a in group] for group in joint.groups()]
    check('apart until it is asked for', shown() == [['frames'], [away]] and joint.members(away) == [away] and joint.having('frames', '') == ['frames'])

    told.clear()
    services.share(OWNER, 'share-together', dict(on=True))
    check('together, the own one first', shown() == [['frames', away]] and joint.members(away) == joint.members('frames') == ['frames', away] and 'archive.changed' in told)
    others = [attach('peer/dark', 'Обсерватория · Калибрация'), attach('peer/stacks', 'Обсерватория · Стакове', 'stacks')]
    check('calibration frames, and a kind this computer has not, stay apart', shown() == [['frames', away], *([i] for i in others)], shown())
    renamed = attach('other/frames', 'Вила · Моите нощи')
    check('another name goes with the ordinary archive', shown()[0] == ['frames', away, renamed])
    for ident in (*others, renamed):
        services.share(OWNER, 'share-detach', dict(id=ident))

    def folder(relative):
        return joint.merge([guest.call('archive.list', dict(archiveId=a, relativePath=relative))['entries'] for a in joint.having('frames', relative)])
    root = {e['name']: e for e in folder('')}
    one, two = (next(e for name, e in root.items() if name.startswith(t)) for t in ('T1', 'T2'))
    names = joint.names()
    places = lambda e: [names[i] for i in joint.places(e)]
    check('each folder says where it is', len(root) == 2 and places(one) == ['', 'Обсерватория'] and places(two) == ['Обсерватория'], root.keys())
    check('a folder of one computer belongs to its archive', joint.having('frames', two['relativePath']) == [away] and joint.having(away, one['relativePath']) == ['frames', away])
    sums = joint.group(['frames', away], '')
    check('the same file is counted once', (one['details']['files'], one['details']['totalExposure'], sums['files'], sums['exposure']) == (6, 180, 8, 240), (one['details'], sums))
    mine, theirs = (catalog.browse.get(a)['files'] for a in ('frames', away))
    twin = next(r for r in mine if r.endswith('a.fit'))
    check('also in the size', sums['bytes'] == sum(r['size'] for r in (*mine.values(), *theirs.values())) - mine[twin]['size'] and one['info']['filter'] == 'Ha, L', one['info'])

    thing = twin.rpartition('/')[0].rpartition('/')[0]
    inside, facts = folder(one['relativePath']), joint.beneath(['frames', away], one['relativePath'])
    check('the objects of both', sorted(e['info']['object'] for e in inside) == ['M 33', 'M 42'] and next(e for e in inside if e['relativePath'] == thing)['details']['files'] == 5)
    check('the nights of both, each once', (facts[thing]['nights'], facts[thing]['all']) == (2, 5), facts)
    night = folder(twin.rpartition('/')[0])
    check('the same file is one row, another file with the same name its own', sorted((e['name'], places(e)) for e in night) ==
          [('a.fit', ['', 'Обсерватория']), ('b.fit', ['']), ('b.fit', ['Обсерватория']), ('c.fit', ['Обсерватория'])], [(e['name'], places(e)) for e in night])
    check('and its record is the own one', next(e for e in night if e['name'] == 'a.fit')['id'] == mine[twin]['id'])
    ids = joint.ids_under(one)
    check('a chosen folder gives every file once', len(ids) == len(set(ids)) == 6 and theirs[twin]['id'] not in ids and joint.ids_under(two) == catalog.ids_under(away, two['relativePath']))
    catalog.decide([mine[twin]['id'], theirs[twin]['id']], 'approved')
    check('a judgement is counted once', joint.beneath(['frames', away], one['relativePath'])[thing]['approved'] == 1)
    check('one archive alone as before', joint.beneath(['frames'], one['relativePath'])[thing]['all'] == 3 and joint.group([away], '') == catalog.browse.group(away, ''))

    fill_again = catalog.query(dict(ids=[theirs[twin]['id']]))[0]
    assert fill_again['archive'] == away
    begun = time.process_time()  # of this program alone, whatever else the computer does
    for _ in range(200):
        joint.having('frames', thing)
    check('asking where a folder is takes no time', time.process_time() - begun < 2)

    told.clear()
    guest.catalog.foreign.disconnect(OWNER)
    check('with the plugin off only the own archive is shown', shown() == [['frames']])
    services.share(OWNER, 'share-connect', {key: lambda *a: None for key in link})
    check('and both again when it is on', shown() == [['frames', away]] and 'archive.changed' in told)
    services.share(OWNER, 'share-together', dict(on=False))
    check('apart again', shown() == [['frames'], [away]])
    guest.close(), host.close()


if __name__ == '__main__':
    foreign.Foreign.KEEP_FREE, begun = 10**8, time.perf_counter()
    with tempfile.TemporaryDirectory(prefix='joint-', ignore_cleanup_errors=True) as folder:
        main(Path(folder).resolve())
    print(f'{len(passed)} checks, {time.perf_counter() - begun:.1f} s')
