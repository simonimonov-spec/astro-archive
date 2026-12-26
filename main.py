"""IASC campaigns: follow the site, keep the sets, open them in Astrometrica, collect the reports.

The controller joins the tested parts: site and login (iasc.cosmosearch.org), sets (frames on the disk), stars
and astrometrica (the measuring program), report (its text), state (memory) and view (the window).
A report is never sent from here: IASC takes it only through its own page, from the user.
"""
from __future__ import annotations
import io, threading, time, zipfile, zlib
from datetime import date, datetime, timedelta
from pathlib import Path
from . import login, report, sets, site, view
from .astrometrica import CODES, Astrometrica, combined
from .stars import Stars
from .state import State

DEFAULTS = dict(check=True, download=True, notify=True, openNext=True, after='pack', campaign='', team='', program=r'C:\Astrometrica\Astrometrica.exe')
EVERY = 2 * 3600        # seconds between two checks of the site
LATE = 14               # days after a campaign in which IASC may still mark a report as received
ARCHIVES = dict(frames=('IASC · Кадри', 'frames', ['frames', 'size']), reports=('IASC · Отчети', 'photos', ['files', 'created']))


def setup(context):
    controller = Controller(context)
    controller.begin()
    return controller.stop


def stamp():
    return datetime.now().isoformat(timespec='seconds')


class Controller:
    def __init__(self, context, client=None):
        self.ctx, self.folder = context, Path(context.storage())
        self.state = State(self.folder)
        saved = context.settings()
        self.options = {k: saved[k] if type(saved.get(k)) is type(v) else v for k, v in DEFAULTS.items()}
        self.lock, self.closed = threading.RLock(), threading.Event()
        self.sealed = self.folder / 'session.dpapi'
        self.client = client or site.Client(self._cookies())
        self.stars = Stars(self.folder / 'Stars')
        self._driver(**self.state.data.get('driver', {}))
        self.busy, self.step, self.opening, self.problem, self.measured = set(), '', '', '', 0
        self.choosing, self.signing, self.shown = False, False, None

    def _driver(self, **known):
        self.am = Astrometrica(self.options['program'], self.folder / 'Astrometrica', self.stars, **known)

    def begin(self):
        for name in ('opened', 'option', 'login', 'register', 'join', 'joined', 'back', 'campaign', 'archives', 'program',
                     'open', 'done', 'nothing', 'report', 'sent', 'copy', 'page', 'remove', 'keep', 'check'):
            self.ctx.command(name, getattr(self, 'do_' + name))
        if self.am.alive():
            self.stars.start()
        self.publish()
        threading.Thread(target=self._watch, daemon=True, name='IASC').start()

    def stop(self):
        """The program closes or the plugin is switched off. An open Astrometrica stays with its user."""
        self.closed.set()
        self.stars.stop()

    # ---------- small things ----------
    def _cookies(self):
        try:
            return login.unseal(self.sealed.read_bytes()) if self.sealed.is_file() else []
        except ValueError:
            return []

    def _keep_session(self):
        part = self.sealed.with_suffix('.part')
        part.write_bytes(login.seal([dict(name=c.name, value=c.value) for c in self.client.jar]))
        part.replace(self.sealed)

    def publish(self):
        if self.closed.is_set():
            return
        with self.lock:
            document = view.build(self)
            text = repr(document)
            if text == self.shown:
                return
            self.shown = text
            self.ctx.publish('work', document)

    def signed(self):
        return self.client.signed() and not self.state.data.get('expired')

    def current(self):
        return self.state.campaign(self.options['campaign']) or next(iter(self.state.data['joined']), None)

    def working(self):
        return next((s for s in self.state.data['sets'] if s['state'] == 'work'), None)

    def roots(self):
        """The folders of the two archives that exist now: {'frames': …, 'reports': …}."""
        rows = self.ctx.archives('list')['archives']
        found = {a['pluginArchiveKey']: a for a in rows if a.get('ownerPlugin') == 'iasc-campaigns' and a.get('pluginArchiveKey') in ARCHIVES}
        return {k: dict(id=a['id'], path=Path(a['path'])) for k, a in found.items() if a.get('path') and Path(a['path']).is_dir()}

    def root(self, key):
        found = self.roots().get(key)
        if not found:
            raise ValueError(f'Архивът „{ARCHIVES[key][0]}“ го няма. Създай двата архива отляво.')
        return found

    def task(self, key, title, work, tier='normal'):
        def free():
            if key in self.busy:
                raise ValueError('Тази работа вече върви.')

        def run(cancel, progress):
            with self.lock:  # only now: a task that is cancelled while it waits its turn never gets here
                free()
                self.busy.add(key)
                self.problem = ''
            self.publish()

            def wait(seconds=0, step=None):
                """One small step of waiting: tells what happens and stops when the user or the program asks."""
                if step and step != self.step and key == 'open':
                    self.step = step
                    self.publish()
                if step:
                    progress(0, 1, step)
                if self.closed.is_set() or cancel.is_set():
                    raise InterruptedError('Спряно.')
                time.sleep(seconds)
            try:
                return work(cancel, progress, wait)
            except InterruptedError:
                raise
            except Exception as error:
                self.problem = str(error)[:500]
                raise
            finally:
                with self.lock:
                    self.busy.discard(key)
                    if key == 'open':
                        self.step = ''
                    self.state.save()
                self.publish()
        free()
        return self.ctx.task(title, run, 'archive', tier=tier)

    def _watch(self):
        """Every two seconds: the number of measurements. Every two hours: the site."""
        tried = None
        while not self.closed.wait(2):
            try:
                if self.working():
                    self.measured = sum(report.objects(self.am.report()).values())
                    self.publish()
                due = not self.state.data['checked'] or datetime.now() - datetime.fromisoformat(self.state.data['checked']) > timedelta(seconds=EVERY)
                if self.options['check'] and self.state.data['joined'] and due and not self.busy and (tried is None or time.monotonic() - tried > 900):
                    tried = time.monotonic()
                    self.task('site', 'IASC · проверка за нови комплекти', self._scan, 'ambient')
            except Exception as error:  # the watcher itself must go on
                self.problem = str(error)[:500]

    # ---------- window ----------
    def do_opened(self, p):
        self.publish()
        if not self.state.data['joined'] and 'site' not in self.busy:
            self.do_join(p)
        return dict(accepted=True)

    def do_option(self, p):
        name = p['element']
        self.options[name] = p['values'][name]
        self.ctx.save_settings(self.options)
        self.publish()
        return dict(accepted=True)

    def do_campaign(self, p):
        self.choosing = False
        return self.do_option(p)

    def do_back(self, p):
        self.choosing = False
        self.publish()
        return dict(accepted=True)

    def do_check(self, p):
        return self.task('site', 'IASC · проверка за нови комплекти', self._scan)

    def do_program(self, p):
        path = self.ctx.archives('choose-file', dict(title='Посочи Astrometrica.exe', kind='program')).get('path')
        if path:
            self.options['program'] = path
            self.ctx.save_settings(self.options)
            self._driver()
            self.publish()
        return dict(accepted=True)

    def do_archives(self, p):
        """Both archives with one choice of a folder in which their folders are made."""
        chosen = self.ctx.archives('choose', dict(title='Къде да са папките „IASC · Кадри“ и „IASC · Отчети“?')).get('path')
        if not chosen:
            return dict(accepted=True)
        have = self.roots()
        for key, (name, kind, columns) in ARCHIVES.items():
            if key in have:
                continue
            path = Path(chosen) / name
            path.mkdir(exist_ok=True)
            level = dict(field='filename', formula='{filename}', icon='folder', columns=columns)
            row = self.ctx.archives('register', dict(key=key, name=name, kind=kind, managedStructure=True, structure=dict(
                version=1, preset=kind, levels=[level] * (2 if key == 'frames' else 1), fileFormula='{filename}',
                fileColumns=['observed', 'exposure', 'filter', 'size'] if key == 'frames' else ['created', 'size'])))
            self.ctx.archives('attach', dict(id=row['id'], path=str(path), name=name, kind=kind, initialize=True))
        self.publish()
        if self.state.data['joined'] and 'site' not in self.busy:
            self.do_check(p)
        return dict(message='Двата архива са готови.')

    # ---------- signing in ----------
    def do_login(self, p):
        def work(cancel, progress, wait):
            self.signing = True
            try:
                self.publish()
                rows = login.sign_in(self.folder / 'Browser', cancel, progress)
            finally:
                self.signing = False
            self.client.sign_in(rows)
            self.state.data['expired'] = False
            self._keep_session()
            self._scan(cancel, progress, wait)
        return self.task('site', 'IASC · вход през браузъра', work)

    def do_register(self, p):
        login.everyday(site.ORIGIN + '/Home/Registration')
        return dict(accepted=True)

    def do_page(self, p):
        campaign = self.current()
        if not campaign or not campaign['team']:
            raise ValueError('Екипът още не е намерен в сайта.')
        login.show(self.folder / 'Browser', site.team_page(campaign['id'], campaign['team']))
        return dict(accepted=True)

    # ---------- campaigns ----------
    def do_join(self, p):
        self.choosing = True

        def work(cancel, progress, wait):
            self._known()
        return self.task('site', 'IASC · списък с кампании', work, 'ambient')

    def _known(self):
        """What can be joined: the campaigns under way, and the announced ones that have not begun."""
        live, planned = self.client.campaigns(), self.client.schedule()
        dates = {site.same(c['name']): c for c in planned}
        rows = [dict(id=c['id'], name=c['name'], start=dates.get(site.same(c['name']), {}).get('start', ''), end=dates.get(site.same(c['name']), {}).get('end', '')) for c in live]
        begun = {site.same(c['name']) for c in live}
        rows += [dict(id='', **c) for c in planned if site.same(c['name']) not in begun and c['end'] >= date.today().isoformat()]
        for row in rows:
            row['key'] = f"{zlib.crc32(repr((site.same(row['name']), row['start'])).encode()):08x}"
        self.state.data['known'] = rows
        return live

    def do_joined(self, p):
        """The user chose a campaign from the list and wrote the name of the team."""
        team = ' '.join(str(p['values'].get('team', '')).split())
        chosen = next((c for c in self.state.data['known'] if 'known-' + c['key'] == p['selected']['id']), None)
        if chosen is None:
            raise ValueError('Списъкът се обнови. Избери кампанията отново.')
        if not team:
            raise ValueError('Напиши името на екипа, както е в регистрацията в IASC.')
        if any(site.same(c['name']) == site.same(chosen['name']) and c['start'] == chosen['start'] and site.same(c['teamName']) == site.same(team) for c in self.state.data['joined']):
            raise ValueError('Вече участваш с този екип в тази кампания.')
        key = 'c' + str(1 + max((int(c['key'][1:]) for c in self.state.data['joined']), default=0))
        campaign = dict(key=key, id=chosen['id'], name=chosen['name'], start=chosen['start'], end=chosen['end'], team='', teamName=team,
                        folder='', note='', closed='')
        if chosen['id']:
            self._team(campaign)  # a wrong name is told at once
        self.state.data['joined'].append(campaign)
        self.state.data['checked'] = ''  # the watcher looks at the site again as soon as it is free
        self.state.save()
        self.options.update(campaign=key, team=team)
        self.ctx.save_settings(self.options)
        self.choosing = False
        self.publish()
        if chosen['id'] and 'site' not in self.busy:
            self.do_check(p)
        return dict(message=f'Участваш в „{chosen["name"]}“.')

    def _team(self, campaign):
        found = self.client.campaign(campaign['id'])
        if found['period']:
            campaign.update(found['period'])
        if campaign['team']:
            return
        team = next((t for t in found['teams'] if site.same(t['name']) == site.same(campaign['teamName'])), None)
        if team is None:
            raise ValueError(f'Екип „{campaign["teamName"]}“ го няма в списъка на кампанията. Провери името в сайта.')
        campaign.update(team=team['id'], teamName=team['name'], note='')

    # ---------- the site ----------
    def _scan(self, cancel, progress, wait):
        data, added, received = self.state.data, 0, 0
        live = self._known()
        for campaign in list(data['joined']):
            wait(.3, f'Проверка · {campaign["name"]}')
            if not campaign['id']:
                begun = next((c for c in live if site.same(c['name']) == site.same(campaign['name'])), None)
                if begun is None or (campaign['start'] and date.today().isoformat() < (date.fromisoformat(campaign['start']) - timedelta(days=7)).isoformat()):
                    continue
                campaign['id'] = begun['id']
            if self._over(campaign, LATE) or campaign['closed'] and all(s['received'] for s in self.state.sets(campaign['key'], 'done')):
                continue
            try:
                self._team(campaign)  # its number the first time; always the dates, which IASC may move
                if not self.signed():
                    continue
                page = self.client.team(campaign['id'], campaign['team'])
            except site.LoginRequired:
                data['expired'] = True
                continue
            except (ValueError, OSError) as error:  # the other campaigns go on
                campaign['note'] = str(error)[:300]
                continue
            campaign['note'] = ''
            before = {s['id'] for s in self.state.sets(campaign['key']) if s['received']}
            added += self.state.merge(campaign['key'], page['sets'], stamp())
            received += sum(bool(s['sent'] and s['received'] and s['id'] not in before) for s in self.state.sets(campaign['key']))
            self._config(campaign, page['config'])
        if self.signed():
            self._keep_session()  # the site renews its cookie
        data['checked'] = stamp()
        self.state.save()
        self.publish()
        if added:
            self._tell(report.counted(added, 'нов комплект', 'нови комплекта') + ' от IASC')
        if received:
            self._tell('IASC получи ' + report.counted(received, 'отчет', 'отчета'))
        if self.options['download'] and 'frames' in self.roots():
            for row in [s for s in data['sets'] if s['state'] == 'new' and s['url'] and not self.state.campaign(s['campaign'])['closed']]:
                try:
                    self._fetch(row, cancel, progress)
                except (ValueError, OSError) as error:  # the others go on; this one is tried again at the next check
                    row['error'] = str(error)[:300]
        for campaign in data['joined']:
            if not campaign['closed'] and self._over(campaign, 1) and self.options['after'] != 'delete':
                self._close(campaign, self.options['after'], cancel, progress)
        return dict(newSets=added)

    def _tell(self, text):
        if self.options['notify']:
            self.ctx.notify(text, 'success')
            self.ctx.task('IASC · ' + text, lambda cancel, progress: dict(message=text), 'archive', tier='important')

    def _over(self, campaign, days):
        return bool(campaign['end']) and date.today() > date.fromisoformat(campaign['end']) + timedelta(days=days)

    def _config(self, campaign, url):
        """The settings file that IASC gives for the campaign. It is kept by the code of its telescope."""
        if not url or campaign.get('config') == url:
            return
        try:
            with self.client.open(url) as response:
                body = response.read(200_000)
            if body[:2] == b'PK':
                with zipfile.ZipFile(io.BytesIO(body)) as archive:
                    body = next(archive.read(i) for i in archive.infolist() if i.filename.lower().endswith('.cfg') and i.file_size < 100_000)
            kind = next(k for k, code in CODES.items() if report.value(body, 'MPCCode') == code and report.value(body, 'VizierServer'))
        except (ValueError, OSError, StopIteration, zipfile.BadZipFile):
            return  # the settings of the installed Astrometrica are used instead
        self.folder.joinpath('Settings').mkdir(exist_ok=True)
        (self.folder / 'Settings' / f'{kind}.cfg').write_bytes(body)
        campaign['config'] = url

    def config(self, kind):
        """The settings for PS1 or PS2: those from the page of the team, or the ones installed with Astrometrica."""
        installed, offered = Path(self.options['program']).parent / 'Settings' / f'{kind}.cfg', self.folder / 'Settings' / f'{kind}.cfg'
        if not installed.is_file():
            return b''
        return combined(offered.read_bytes(), installed.read_bytes()) if offered.is_file() else installed.read_bytes()

    def _folder(self, row):
        """The folder of a set; the folder of its campaign gets its name once, with the year and the month."""
        campaign = self.state.campaign(row['campaign'])
        if not campaign['folder']:
            name = sets.folder_name(f"{campaign['name'][:60].strip()} {campaign['start'][:7]}")
            taken = {c['folder'].casefold() for c in self.state.data['joined']}
            campaign['folder'] = name if name.casefold() not in taken else sets.folder_name(f"{name} {campaign['teamName'][:15]} {campaign['key']}")
        return self.root('frames')['path'] / campaign['folder'] / sets.folder_name(row['name'])

    def _fetch(self, row, cancel, progress):
        if not row['url']:
            raise ValueError('IASC още не дава връзка за този комплект.')
        folder, row['state'], row['error'] = self._folder(row), 'loading', ''
        self.publish()
        try:
            if folder.is_dir() and sets.frames(folder):  # already here, for example after a stopped program
                row['frames'] = [sets.seen(p) for p in sets.frames(folder)]
            else:
                row['frames'] = sets.download(self.client, row['url'], folder, self.folder / 'Incoming', cancel, progress)
            row['state'] = 'ready'
        finally:
            if row['state'] == 'loading':
                row['state'] = 'new'
            self.state.save()
            self.publish()
        self.ctx.archives('refresh', dict(id=self.root('frames')['id']))

    # ---------- one set in Astrometrica ----------
    def do_open(self, p):
        return self._open(self.state.row(p['selected']['id'] if 'selected' in p else p['element'].partition('-')[2]))

    def _open(self, row):
        now = self.working()
        if now and now is not row and self.am.alive() and report.objects(self.am.report()):
            raise ValueError(f'В „{now["name"]}“ има измервания. Първо го завърши с „Готово“.')

        def work(cancel, progress, wait):
            if row['state'] == 'loading':
                raise ValueError('Комплектът още се тегли. Опитай след малко.')
            if row['state'] == 'new':
                self._fetch(row, cancel, progress)
            folder = self._folder(row)
            package = folder.with_name(folder.name + '.zip')
            if not folder.is_dir() and package.is_file():
                sets.unpack(package, folder, cancel, progress)
                package.unlink()
            files = sets.plain(folder, self.folder / 'Frames')
            if not files:
                raise ValueError(f'Кадрите на „{row["name"]}“ ги няма в архива.')
            row['frames'] = row['frames'] or [sets.seen(f) for f in files]
            kind = row['frames'][0]['telescope'] if row['frames'][0]['telescope'] in CODES else 'PS1'
            config = self.config(kind)
            if not config:
                raise ValueError(f'Липсва {kind}.cfg. Инсталирай Astrometrica от страницата на IASC.')
            stars = threading.Thread(target=self._stars, args=(row,), daemon=True)  # while Astrometrica starts
            stars.start()
            again = row['state'] == 'work'  # it was open when Astrometrica was closed
            if self.am.alive() and self.am.kind != kind:
                self.am.close(wait)
            if not self.am.alive():
                self.am.start(kind, config, wait, keep=again)
                self.state.data['driver'] = dict(process=self.am.process, kind=kind)
            elif not again:
                self.am.reset(wait)
            self.am.load(files, wait)
            with self.lock:
                for other in self.state.data['sets']:
                    if other['state'] == 'work':
                        other['state'] = 'ready'
                row.update(state='work', half=True)
                self.measured = 0
                self.state.save()
            while stars.is_alive():
                wait(.3, 'Звездите за полето се теглят')
            self.am.prepare(wait)
            row['half'] = False
            self.state.save()
            return dict(message=f'„{row["name"]}“ е отворен в Astrometrica.')
        self.opening = row['name']
        return self.task('open', f'IASC · {row["name"]} в Astrometrica', work)

    def _stars(self, row):
        try:
            self.stars.prepare(row['frames'][-1]['ra'], row['frames'][-1]['dec'])
        except (ValueError, OSError):  # Astrometrica will ask too, and the problem is told then
            pass

    def _collect(self, nothing):
        row = self.working()
        if row is None or 'open' in self.busy:
            raise ValueError('Изчакай комплектът да се отвори.')
        text = self.am.report()
        found = report.objects(text)
        if nothing:
            real = [name for name in found if name.casefold() != report.PLACEHOLDER]
            if real:
                raise ValueError(f'Измерени са обекти: {", ".join(real)}. Натисни „Готово“ или ги махни в Astrometrica.')
            log = (self.am.out / 'Astrometrica.log')
            text = report.nothing_found(self.config(self.am.kind), report.net(log.read_text(encoding='mbcs', errors='replace') if log.is_file() else ''))
        elif not found:
            raise ValueError('Още няма измервания. Ако в комплекта нищо не се движи, натисни „Няма движещи се обекти“.')
        root, campaign = self.root('reports'), self.state.campaign(row['campaign'])
        self._folder(row)
        target = root['path'] / campaign['folder'] / (sets.folder_name(row['name']) + '.txt')
        target.parent.mkdir(parents=True, exist_ok=True)
        number = 1
        while target.exists():  # an earlier report is never replaced
            number += 1
            target = target.with_name(f'{sets.folder_name(row["name"])} ({number}).txt')
        target.write_text(text + '\n', encoding='utf-8')
        with self.lock:
            row.update(state='done', done=stamp(), report=target.relative_to(root['path']).as_posix())
            self.state.data['shown'], self.problem, self.measured = row['id'], '', 0
            self.state.save()
        self.ctx.archives('refresh', dict(id=root['id']))
        self.publish()
        follow = next((s for s in self.state.sets(row['campaign'], 'ready', 'new') if s['state'] == 'ready' or s['url']), None)
        if self.options['openNext'] and follow:
            self._open(follow)
        return dict(message=f'Отчетът за „{row["name"]}“ е прибран.')

    def do_done(self, p):
        return self._collect(False)

    def do_nothing(self, p):
        return self._collect(True)

    # ---------- reports ----------
    def text(self, row):
        root = self.roots().get('reports')
        try:
            return (root['path'] / row['report']).read_text(encoding='utf-8').strip() if root and row['report'] else ''
        except OSError:
            return ''

    def _row(self, p):
        return self.state.row(p['selected']['id'] if 'selected' in p else p['element'].partition('-')[2])

    def do_report(self, p):
        row = self._row(p)
        self.state.data['shown'] = '' if self.state.data['shown'] == row['id'] else row['id']
        self.state.save()
        self.publish()
        return dict(accepted=True)

    def do_sent(self, p):
        self._row(p)['sent'] = stamp()
        self.state.save()
        self.publish()
        return dict(accepted=True)

    def do_copy(self, p):
        text = self.text(self._row(p))
        if not text:
            raise ValueError('Файлът с отчета го няма в архива.')
        return dict(uiActions=[dict(type='copy', text=text)])

    # ---------- after a campaign ----------
    def kept(self, campaign):
        """The sets of a campaign whose frames are on the disk."""
        if 'frames' not in self.roots():
            return []
        return [f for f in (self._folder(s) for s in self.state.sets(campaign['key'])) if f.is_dir()]

    def _close(self, campaign, how, cancel, progress):
        if how == 'keep' or not campaign['folder']:
            campaign['closed'] = 'keep'
            return
        if any(s['state'] == 'work' for s in self.state.sets(campaign['key'])):
            return  # somebody still works on it
        folders = self.kept(campaign)
        for folder in folders:
            if how == 'pack':
                if not sets.squeezed(folder):  # those are small already
                    sets.pack(folder, cancel, progress)
            else:
                sets.recycle(folder)
        campaign['closed'] = how
        self.state.save()
        if folders:
            self.ctx.archives('refresh', dict(id=self.root('frames')['id']))
            self._tell(f'„{campaign["name"]}“ приключи: ' + report.counted(len(folders), 'комплект е ', 'комплекта са ')
                       + ('компресирани' if how == 'pack' else 'преместени в Кошчето'))

    def do_remove(self, p):
        campaign = self.current()
        return self.task('close', 'IASC · кадрите в Кошчето', lambda cancel, progress, wait: self._close(campaign, 'delete', cancel, progress))

    def do_keep(self, p):
        self.current()['closed'] = 'keep'
        self.state.save()
        self.publish()
        return dict(accepted=True)
