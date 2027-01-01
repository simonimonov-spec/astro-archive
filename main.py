"""Споделяне на архиви: this program gives chosen archives to allowed computers, and uses theirs as its own.

The controller joins the program with the parts: engine (Share.dll: encrypted connections and files), keys (who this
program is), net (on which network it listens) and view (the panel). The records of a foreign archive and the copies of its
files are kept by the program itself (Backend/Archive/foreign.py). No window is needed: sharing works without the panel."""
from __future__ import annotations
import hashlib, platform, re, shutil, threading, time
from pathlib import Path
from . import keys, net, view
from .engine import AWAY, Engine, Trouble

PORT, PORTS = 47811, 20
LOOK, CHECK, QUIET = 30, 5, 30  # seconds: between two looks at the others; at the own archives; the longest wait for an import to end
LINES = 6                       # connections with files to one computer, for everything that reads at once
REST = 10                       # seconds without a new try after a computer did not answer
SOON = .7                       # seconds: a file that comes sooner needs no small copy before it
INVITE = 600
ROOMS = (5, 10, 20, 50, 100, 200, 300, 500, 1000, 2000)  # GB for the copies on one disk
FIELDS = ('object', 'telescope', 'night', 'filter')  # what a file from outside may say about itself


OLD = 'Нужна е по-нова версия на Astro Archive.'


def clean(saved):
    saved = saved if isinstance(saved, dict) else {}
    o = dict(on=saved.get('on') is True, writable=saved.get('writable') is True, together=saved.get('together') is True)
    o['via'] = saved['via'] if isinstance(saved.get('via'), str) and saved['via'].split(' ')[0] in net.NAMES else ''
    o['port'] = saved['port'] if type(saved.get('port')) is int and 1024 <= saved['port'] < 65500 else PORT
    disks = saved['disks'] if isinstance(saved.get('disks'), list) else [['', saved.get('room')]]  # up to V-3.0: one number
    o['disks'] = [[d[0], d[1] if d[1] in ROOMS else 20] for d in disks
                  if isinstance(d, list) and len(d) == 2 and isinstance(d[0], str) and re.fullmatch('([A-Z]:)?', d[0])] or [['', 20]]
    o['archives'] = [a for a in saved['archives'] if isinstance(a, str)] if isinstance(saved.get('archives'), list) else []
    o['name'] = str(saved.get('name') or platform.node() or 'Astro Archive').strip()[:60]
    return o


def setup(context):
    if not hasattr(context, 'archives'):
        raise RuntimeError(OLD)
    try:
        context.archives('share-disks')
    except ValueError as error:
        raise RuntimeError(OLD) from error
    c = Controller(context)
    c.start()
    return c.close


def offered(hello):
    """What the other computer shares, in the form this program counts on, whatever it said."""
    count = lambda v: v if type(v) is int and 0 <= v < 2**60 else 0
    word = lambda v, other: str(v).strip()[:64] if isinstance(v, str) and v.strip() else other
    rows = hello.get('archives') if isinstance(hello.get('archives'), list) else []
    good = [a for a in rows[:50] if isinstance(a, dict) and all(isinstance(a.get(k), str) and 0 < len(a[k]) <= 200 for k in ('id', 'kind', 'revision'))]
    return dict(name=word(hello.get('name'), 'Компютър'), writable=hello.get('writable') is True, ms=hello['ms'] if isinstance(hello.get('ms'), (int, float)) else 0,
                archives=[dict(id=a['id'], kind=a['kind'], revision=a['revision'], name=word(a.get('name'), a['id'][:64]), **{k: count(a.get(k)) for k in ('files', 'bytes', 'packed')}) for a in good])


class Lines:
    """How many connections are free for files. Twenty readers of one file each must not open twenty times six."""
    def __init__(self, count):
        self.free, self.wake = count, threading.Condition()

    def take(self, wanted, cancel):
        with self.wake:
            while not self.free:
                self.wake.wait(.2)
                if cancel is not None and cancel.is_set():
                    raise InterruptedError('Свалянето е спряно.')
            taken = min(max(1, wanted), self.free)
            self.free -= taken
            return taken

    def give(self, taken):
        with self.wake:
            self.free += taken
            self.wake.notify_all()


class Controller:
    ROOMS = ROOMS

    def __init__(self, ctx):
        self.ctx, self.folder = ctx, Path(ctx.storage())
        self.options = clean(ctx.settings())
        self.peers = keys.read(self.folder / 'peers.json', {})      # computers allowed here: {id: name}
        self.sources = keys.read(self.folder / 'sources.json', {})  # computers whose archives are used here
        self.lock, self.drawing, self.closed = threading.RLock(), threading.Lock(), threading.Event()
        self.moving = threading.Lock()  # the door is being opened or closed
        self.host_wake, self.guest_wake = threading.Event(), threading.Event()
        self.engine, self.hosting, self.shared, self.settling = None, '', {}, {}
        self.states, self.lines, self.looking = {}, {}, {}
        self.pace, self.plain = {}, {}  # by computer: bytes a second of its last files; until when not to ask it for small copies
        self.invited, self.problem, self.note = None, '', ''
        self.status = dict(peers=[])

    def start(self):
        for name, action in dict(show=self.show, change=self.change, invite=self.invite, connect=self.connect, look=self.look_now,
                                 allowed=self.remove_peer, source=self.remove_source, renew=self.renew, disk=self.move_disk).items():
            self.ctx.command(name, action)
        self.ctx.archives('share-connect', dict(fetch=self.fetch, refresh=self.refresh, send=self.send, glance=self.glance))
        self.ctx.archives('share-together', dict(on=self.options['together']))
        try:
            self.keep_on(self.options['disks'])
        except ValueError:  # the program was moved to one of them
            self.keep_on([['', 20]])
        self.threads = [threading.Thread(target=self.loop, args=(work, wake), daemon=True, name='sharing')
                        for work, wake in ((self.serve, self.host_wake), (self.visit, self.guest_wake))]
        for thread in self.threads:
            thread.start()
        self.draw()

    def close(self):
        self.closed.set()
        self.host_wake.set(), self.guest_wake.set()
        for thread in self.threads:
            thread.join(3)
        with self.lock:
            if self.engine:
                self.engine.close()
                self.engine = None

    def loop(self, work, wake):
        """Whatever happens, the thread stays: the next round may succeed."""
        while not self.closed.is_set():
            try:
                pause = work()
            except Exception as error:
                self.tell(str(error))
                pause = CHECK
            if pause:
                wake.wait(pause)
                wake.clear()

    def tell(self, problem):
        if problem != self.problem and not self.closed.is_set():
            self.problem = problem
            self.draw()

    def draw(self):
        with self.drawing:
            if not self.closed.is_set():
                self.ctx.publish('panel', view.panel(self))

    def request(self, do, cancel=None, progress=None, **p):
        """The library starts with the first need: a program that shares nothing does not load it."""
        with self.lock:
            if self.closed.is_set():
                raise Trouble('Споделянето е изключено.', 'stopped')
            if self.engine is None:
                saved = keys.load(self.folder / 'identity.json')
                engine = Engine(self.folder, saved)
                if engine.made:
                    keys.save(self.folder / 'identity.json', **engine.made)
                self.engine = engine
            engine = self.engine
        return engine.request(do, cancel, progress, **p)

    def save(self):
        with self.lock:
            self.ctx.save_settings(self.options)
            keys.write(self.folder / 'peers.json', self.peers)
            keys.write(self.folder / 'sources.json', self.sources)

    # This program gives ------------------------------------------------------
    def serve(self):
        """One round of the sharing side: open or close the door, tell what is new, answer what came."""
        wanted = net.address(self.options['via']) if self.options['on'] and self.options['via'] else None
        if self.hosting and self.hosting.rpartition(':')[0] != wanted:
            self.shut()
            self.draw()
        if not self.options['on']:
            self.tell('')
            return 3600
        if not wanted:
            self.tell('Избери мрежа за споделянето.' if not self.options['via'] else f'{net.NAMES[self.options["via"].split(" ")[0]]} не е включен на този компютър.')
            return CHECK
        if not self.hosting:
            with self.moving:
                self.open(wanted)
        until = time.monotonic() + CHECK
        self.tell(self.offer())
        self.status = self.request('host.status')
        self.draw()
        while time.monotonic() < until and not self.closed.is_set() and not self.host_wake.is_set():
            for event in self.request('host.events', wait=300)['events']:
                self.happened(event)
        self.host_wake.clear()
        return 0

    def shut(self):
        with self.moving:
            self.hosting, self.shared = '', {}
            self.request('host.stop')

    def open(self, ip):
        first = self.options['port']
        for port in range(first, first + PORTS):
            try:
                self.request('host.start', name=self.options['name'], address=f'{ip}:{port}', incoming=str(self.folder / 'Incoming'),
                             peers=[dict(id=i, name=n) for i, n in self.peers.items()], writable=self.options['writable'])
            except Trouble as error:
                if error.code == 'port' and port < first + PORTS - 1:
                    continue
                raise
            self.hosting, self.shared, self.settling = f'{ip}:{port}', {}, {}
            self.tidy()
            if port != first:
                self.options['port'] = port
                self.save()
            return

    def ready(self):
        """Listening on the network that is chosen now: right after a change the old address is still open."""
        return bool(self.hosting) and self.hosting.rpartition(':')[0] == net.address(self.options['via'])

    def tidy(self):
        """Uploads that never ended. They could go on after a break, but not a week later."""
        for folder in (self.folder / 'Incoming').glob('*'):
            if time.time() - max((p.stat().st_mtime for p in folder.glob('*')), default=0) > 7 * 86400:
                shutil.rmtree(folder, ignore_errors=True)

    def offer(self):
        """The chosen archives as they are now. While files are being added the catalogue waits for a quiet moment.
        Returns what could not be offered, in words."""
        trouble = ''
        listed = {a['id']: a for a in self.ctx.archives('share-list')['archives']}
        chosen = [i for i in self.options['archives'] if i in listed]
        for ident in set(self.shared) - set(chosen):
            self.request('host.withdraw', archive=ident)
            del self.shared[ident]
        for ident in chosen:
            stamp, now = (listed[ident]['revision'], listed[ident]['name']), time.monotonic()
            if self.shared.get(ident) == stamp:
                self.settling.pop(ident, None)
                continue
            if ident in self.shared:
                last, since = self.settling.get(ident, (None, now))
                if last != stamp and now - since < QUIET:
                    self.settling[ident] = stamp, since
                    continue
            self.settling.pop(ident, None)
            blob = self.folder / 'catalog.gz'
            try:
                out = self.ctx.archives('share-export', dict(archiveId=ident, target=str(blob)))
            except (OSError, ValueError) as error:  # its disk is away: what was offered before stays
                trouble = f'{listed[ident]["name"]}: {error}'
                continue
            self.request('host.publish', archive=ident, name=listed[ident]['name'], kind=listed[ident]['kind'], catalog=str(blob), root=out['root'] or '', files=out['files'])
            blob.unlink(missing_ok=True)
            self.shared[ident] = stamp
        return trouble

    def happened(self, event):
        if event['event'] == 'paired':
            self.peers[event['id']] = event['name']
            self.invited = None
            self.save()
            self.note = f'„{event["name"]}“ е свързан.'
            self.draw()
        elif event['event'] == 'incoming':
            file, context = Path(event['file']), event.get('context')
            context = {k: str(context[k])[:200] for k in FIELDS if isinstance(context.get(k), (str, int, float))} if isinstance(context, dict) else {}
            try:
                if not self.options['writable'] or event['archive'] not in self.options['archives']:
                    raise ValueError('Този компютър не приема файлове в архива.')
                result = self.ctx.archives('share-ingest', dict(archiveId=event['archive'], path=str(file), context=context))
            except Exception as error:  # the other side waits for an answer, whatever it is
                result = dict(error=str(error) or 'Файлът не е приет.')
            self.request('host.answer', ticket=event['ticket'], result=result)
            shutil.rmtree(file.parent, ignore_errors=True)  # its own folder in Incoming

    # This program takes ------------------------------------------------------
    def visit(self):
        """One round over the computers whose archives are used here."""
        for ident in list(self.sources):
            if self.closed.is_set():
                break
            try:
                self.look(ident)
            except OSError:
                pass  # said in its row of the panel
        return LOOK if self.sources else 3600

    def look(self, ident):
        """Is it there, what does it share, and what is new in it."""
        with self.lock:
            guard = self.looking.setdefault(ident, threading.Lock())
        with guard:
            source = self.sources.get(ident)
            if source is None:
                raise Trouble('Компютърът с този архив вече не е свързан.', 'gone')
            peer = dict(id=ident, address=source['address'])
            try:
                hello = offered(self.request('hello', peer=peer))
                state = dict(ms=hello['ms'], speed=self.states.get(ident, {}).get('speed'))
                self.states[ident] = state
                source.update(name=hello['name'], writable=hello['writable'])
                for a in hello['archives']:
                    here = self.ctx.archives('share-attach', dict(source=f'{ident}/{a["id"]}', name=f'{hello["name"]} · {a["name"]}', kind=a['kind'], writable=hello['writable']))
                    with self.lock:
                        kept = source['archives'].setdefault(a['id'], dict(revision=''))
                        kept['id'] = here['id']
                    if kept['revision'] != a['revision'] or here['files'] is None:
                        self.states[ident] = dict(state, busy=True)
                        self.draw()
                        file = self.folder / f'{kept["id"]}.gz'
                        self.request('catalog', peer=peer, archive=a['id'], revision=a['revision'], size=a['packed'], target=str(file))
                        self.ctx.archives('share-sync', dict(id=kept['id'], file=str(file)))
                        file.unlink(missing_ok=True)
                        kept['revision'] = a['revision']
                    kept.update(name=a['name'], files=a['files'], bytes=a['bytes'])
                shared = {a['id'] for a in hello['archives']}
                for key, kept in source['archives'].items():
                    kept['offered'] = key in shared
                self.states[ident] = dict(self.states[ident], busy=False)
                self.save()
            except (OSError, ValueError) as error:
                self.states[ident] = dict(problem=str(error), until=time.monotonic() + REST if getattr(error, 'code', '') in AWAY else 0)
                raise error if isinstance(error, OSError) else OSError(str(error)) from error
            finally:
                self.draw()

    def owner(self, archive):
        for ident, source in list(self.sources.items()):
            for key, kept in source['archives'].items():
                if kept.get('id') == archive:
                    state = self.states.get(ident, {})
                    if state.get('until', 0) > time.monotonic():
                        raise Trouble(state['problem'], 'offline')  # it did not answer a moment ago
                    return ident, key, dict(id=ident, address=source['address'])
        raise Trouble('Компютърът с този архив вече не е свързан.', 'gone')

    def move(self, ident, files, cancel, told, do, **p):
        """Files over a few connections at once; the answer for each file."""
        with self.lock:
            lines = self.lines.setdefault(ident, Lines(LINES))
        taken = lines.take(1 + sum(file[2] for file in files) // (1 << 20), cancel)
        try:
            answer = self.request(do, cancel, lambda s: told(s['done'], s['seconds']), files=files, workers=taken, **p)
        finally:
            lines.give(taken)
        if answer['done'] > 1e6:
            self.pace[ident] = answer['done'] / answer['seconds']
        if cancel is not None and cancel.is_set():
            raise InterruptedError('Прехвърлянето е спряно.')
        lost = next((r for r in answer['results'] if r.get('code') in AWAY), None)
        if lost:
            self.states[ident] = dict(problem=lost['error'], until=time.monotonic() + REST)
            self.draw()
        elif answer['seconds'] > .5 and answer['done'] > 20e6:
            self.states[ident] = dict(self.states.get(ident, {}), speed=answer['done'] / answer['seconds'])
        return answer['results']

    def fetch(self, archive, files, cancel, told):
        ident, key, peer = self.owner(archive)
        bad = next((r for r in self.move(ident, files, cancel, told, 'fetch', peer=peer) if r.get('code')), None)
        if bad:
            if bad['code'] in ('gone', 'changed'):
                self.guest_wake.set()  # its catalogue here is old
            raise Trouble(bad['error'] or 'Файлът не пристигна.', bad['code'])

    def glance(self, archive, file):
        """A small copy of a frame, for the first look. False when the file will be here as soon, or the other side makes none."""
        ident, _, peer = self.owner(archive)
        if self.pace.get(ident, 0) * SOON > file[2] or self.plain.get(ident, 0) > time.monotonic():
            return False
        try:
            self.request('glance', peer=peer, file=file)
        except Trouble as error:
            if error.code == 'protocol':  # the plugin there is older
                self.plain[ident] = time.monotonic() + 600
            return False
        return True

    def refresh(self, archive, cancel):
        ident = self.owner(archive)[0]
        self.look(ident)

    def send(self, archive, files, context, cancel, told):
        ident, key, peer = self.owner(archive)
        if not self.sources[ident].get('writable'):
            raise Trouble('Другият компютър не приема файлове в архива си.', 'denied')
        named = [[hashlib.sha256(f'{path}|{size}|{mtime}'.encode()).hexdigest()[:32], path, size, mtime] for path, size, mtime in files]
        return self.move(ident, named, cancel, told, 'send', peer=peer, archive=key, context=context or {})

    # The panel ---------------------------------------------------------------
    def show(self, p):
        self.note = ''
        self.guest_wake.set()
        self.draw()
        return dict(shown=True)

    def look_now(self, p):
        for state in self.states.values():
            state.pop('until', None)
        self.guest_wake.set()
        return dict(looking=True)

    def change(self, p):
        """A switch or a choice of the panel."""
        name, values = p.get('element', ''), p.get('values') or {}
        value, before = values.get(name), dict(self.options)
        o = dict(self.options)
        if name in ('on', 'writable', 'together'):
            o[name] = value is True
        elif name == 'via':
            o['via'] = value
        elif name.startswith('disk-'):
            o['disks'] = [[drive, int(value) if n == int(name[5:]) else room] for n, (drive, room) in enumerate(o['disks'])]
        elif name == 'add' and value:
            o['disks'] = [*o['disks'], [value, 100]]
        elif name == 'name':
            o['name'] = str(value or '')
        elif name.startswith('archive-'):
            listed = self.ctx.archives('share-list')['archives']
            ident = listed[int(name[8:])]['id'] if int(name[8:]) < len(listed) else None
            o['archives'] = [a for a in o['archives'] if a != ident] + ([ident] if ident and value is True else [])
        if name == 'on' and o['on'] and not o['via']:
            kind, ip = net.networks()[0]  # the tunnel, when there is one
            o['via'] = f'{kind} {ip}'
        self.options = clean(o)
        self.save()
        if self.options['disks'] != before['disks']:
            self.keep_on(self.options['disks'])
        if self.options['together'] != before['together']:
            self.ctx.archives('share-together', dict(on=self.options['together']))
        if self.hosting and self.options['writable'] != before['writable']:
            self.request('host.allow', writable=self.options['writable'])
        if self.hosting and self.options['name'] != before['name']:
            self.shut()
        self.note = ''
        self.host_wake.set()
        self.draw()
        return dict(saved=True)

    def keep_on(self, disks):
        self.ctx.archives('share-disks', dict(disks=[[drive, room * 10**9] for drive, room in disks]))
        self.options['disks'] = disks

    def move_disk(self, p):
        """The buttons of a disk: before the one above it, after the one below it, or no longer used."""
        what, _, at = p.get('element', '').partition('-')
        disks, at = list(self.options['disks']), int(at)
        disk = disks.pop(at)
        if what != 'off':
            disks.insert(max(0, at + (-1 if what == 'up' else 1)), disk)
        self.keep_on(disks)
        self.save()
        self.draw()
        return dict(saved=True)

    def invite(self, p):
        if not self.options['on']:
            raise ValueError('Първо включи споделянето.')
        if not self.ready():
            raise ValueError('Споделянето тръгва. Опитай пак след секунда.')
        if not self.options['archives']:
            raise ValueError('Избери поне един архив за споделяне.')
        with self.moving:  # the address does not change between the check and the code
            if not self.ready():
                raise ValueError('Споделянето тръгва. Опитай пак след секунда.')
            code = self.request('host.invite', seconds=INVITE)['code']
        self.invited = time.monotonic() + INVITE
        self.note = 'Кодът е копиран. Постави го в другия компютър до 10 минути. Важи за едно свързване.'
        self.draw()
        return dict(uiActions=[dict(type='copy', text=code)])

    def connect(self, p):
        code = str((p.get('values') or {}).get('code') or '').strip()
        if not code:
            raise ValueError('Постави кода от другия компютър.')
        def work():
            self.note = 'Свързване…'
            self.draw()
            try:
                found = self.request('pair', code=code, name=self.options['name'])
                old = self.sources.get(found['id'], {})
                self.sources[found['id']] = dict(name=found['name'], address=found['address'], archives=old.get('archives', {}))
                self.save()
                self.note = f'Свързан с „{found["name"]}“.'
                self.look(found['id'])
            except (OSError, ValueError) as error:
                self.note = str(error)
            self.draw()
        threading.Thread(target=work, daemon=True, name='sharing').start()
        return dict(started=True)

    def remove_peer(self, p):
        """This computer no longer gets anything; what it already copied stays with it."""
        ident = (p.get('selected') or {}).get('id', '')
        name = self.peers.pop(ident, '')
        self.save()
        if self.hosting:
            self.request('host.remove', id=ident)
            self.status = self.request('host.status')
        self.note = f'„{name}“ вече няма достъп.' if name else ''
        self.draw()
        return dict(removed=True)

    def remove_source(self, p):
        """Its archives leave the program here; the files on the other computer are not touched."""
        ident = (p.get('selected') or {}).get('id', '')
        with self.lock:
            guard = self.looking.setdefault(ident, threading.Lock())
        with guard:  # not in the middle of a look, which would bring its archives back
            source = self.sources.pop(ident, None)
        if source:
            for kept in source['archives'].values():
                try:
                    self.ctx.archives('share-detach', dict(id=kept.get('id')))
                except ValueError:
                    pass  # removed already
            self.save()
            self.request('forget', peer=dict(id=ident, address=source['address']))
            self.states.pop(ident, None)
            self.note = f'Архивите на „{source["name"]}“ са махнати оттук.'
        self.draw()
        return dict(removed=True)

    def renew(self, p):
        """The key belongs to another Windows user or is damaged: a new one, and every computer is connected again."""
        with self.lock:
            (self.folder / 'identity.json').replace(self.folder / 'identity-old.json')
            self.peers = {}
        self.save()
        self.problem = ''
        self.host_wake.set()
        self.draw()
        return dict(renewed=True)
