"""Generic archive-folder SDK. Transport and credentials stay in each plugin."""
from __future__ import annotations
import copy, json, os, re, threading, uuid
from pathlib import Path
from Backend.Foundation.runtime import ROOT, read_json
from Backend.Foundation.branding import marker
from Backend.Archive import foreign
from Backend.Archive.structure import preset, validate


class ArchiveServices:
    def __init__(self, service):
        self.service = service
        self.lock = threading.RLock()

    def folder(self, value):
        if not isinstance(value, str) or not value or len(value) > 2000 or '\x00' in value:
            raise ValueError('Невалидна архивна папка.')
        path = Path(value)
        if not path.is_absolute():
            raise ValueError('Избери пълен път до архивната папка.')
        path = path.resolve(strict=True)
        if not path.is_dir() or path == Path(path.anchor) or path.is_relative_to(ROOT) or ROOT.is_relative_to(path):
            raise ValueError('Избери отделна архивна папка извън програмата, а не целия диск.')
        return path

    def register(self, owner, parameters):
        """Declare an owned archive before a folder is chosen; never overwrite edits."""
        key, name, kind = parameters.get('key'), parameters.get('name','').strip(), parameters.get('kind','frames')
        if not isinstance(key,str) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,39}',key):
            raise ValueError('Невалиден ключ на плъгин архива.')
        if not name or len(name)>120 or kind not in ('frames','stacks','photos'):
            raise ValueError('Въведи име и вид на плъгин архива.')
        if type(parameters.get('managedStructure',False)) is not bool:
            raise ValueError('Невалиден режим на структурата.')
        layout = validate(parameters.get('structure'),kind)
        changed = False
        with self.lock, self.service.settings.lock:
            previous = self.service.settings.value['archives']
            archives = copy.deepcopy(previous)
            row = next((a for a in archives if a.get('ownerPlugin')==owner and a.get('pluginArchiveKey')==key),None)
            if row is None and parameters.get('previousId'):
                row = next((a for a in archives if a['id']==parameters['previousId'] and a.get('ownerPlugin')==owner
                            and a.get('originPlugin')==owner and not a.get('pluginArchiveKey')),None)
                if row is not None:
                    row['pluginArchiveKey'] = key
                    row.setdefault('managedStructure',parameters.get('managedStructure',False))
                    if parameters.get('structure') and row.get('structure')==preset(row.get('type',kind)):
                        row['structure']=layout
                    changed = True
            if row is None:
                if len(archives)>=27:
                    raise ValueError('Достигнат е лимитът за допълнителни архиви.')
                ident = 'plugin-'+owner+'-'+key
                if any(a['id']==ident for a in archives):
                    raise ValueError('Идентификаторът на плъгин архива вече е зает.')
                row = dict(id=ident,name=name,type=kind,path='',identity=None,structure=layout,
                           ownerPlugin=owner,originPlugin=owner,pluginArchiveKey=key,
                           managedStructure=parameters.get('managedStructure',False))
                archives.append(row)
                changed = True
            if changed:
                try:
                    self.service.settings.value['archives'] = archives
                    self.service.settings.save()
                except BaseException:
                    self.service.settings.value['archives'] = previous
                    raise
            result = copy.deepcopy(row)
        if changed:
            self.service.catalog.browse.cache.clear()
            self.service.events.emit('archive.changed')
        return result

    def attach(self, owner, parameters):
        path = self.folder(parameters.get('path'))
        kind = parameters.get('kind', 'frames')
        name = parameters.get('name', '').strip()
        if kind not in ('frames', 'stacks', 'photos') or not name or len(name) > 120:
            raise ValueError('Въведи име и вид на архива.')
        with self.lock, self.service.settings.lock:
            archives = copy.deepcopy(self.service.settings.value['archives'])
            target = None
            if parameters.get('id'):
                target = next((a for a in archives if a['id']==parameters['id'] and a.get('ownerPlugin')==owner
                               and a.get('originPlugin')==owner),None)
                if target is None:
                    raise PermissionError('Плъгинът може да настройва само собствен архив.')
            for archive in archives:
                if archive is target:
                    continue
                if not archive.get('path'):
                    continue
                other = Path(archive['path']).resolve()
                if path == other:
                    if target is not None:
                        raise ValueError('Тази папка вече е зададена на друг архив.')
                    return dict(id=archive['id'], name=archive['name'], path=str(path), existing=True)
                if path.is_relative_to(other) or other.is_relative_to(path):
                    raise ValueError('Архивите не могат да бъдат вложени един в друг.')
            existing_marker=marker(path, 'archive')
            identity = read_json(existing_marker, {}).get('id') or parameters.get('identity') or uuid.uuid4().hex
            try:identity=uuid.UUID(identity).hex
            except (ValueError,TypeError,AttributeError):raise ValueError('Невалиден идентификатор на архива.')
            if parameters.get('initialize') is True and not existing_marker.exists():
                with existing_marker.open('x',encoding='utf-8') as stream:
                    json.dump(dict(id=identity,version=1),stream);stream.flush();os.fsync(stream.fileno())
            if target is None:
                archive = dict(id='shared-' + uuid.uuid4().hex, name=name, type=kind,
                               path=str(path), identity=identity, structure=preset(kind),
                               ownerPlugin=owner, originPlugin=owner)
                archives.append(archive)
            else:
                archive = target
                archive.update(path=str(path),identity=identity,name=name,type=kind)
            previous = self.service.settings.value['archives']
            try:
                self.service.settings.value['archives'] = archives
                self.service.settings.save()
            except BaseException:
                self.service.settings.value['archives'] = previous
                raise
        self.service.catalog.browse.cache.clear()
        self.service.events.emit('archive.changed')
        return dict(id=archive['id'], name=name, path=str(path), existing=False, archive=copy.deepcopy(archive))

    def _shares(self, owner):
        # Beta 1.3 UI: only the plugin that provides shared archive sources may feed them; found by capability, not by name.
        from Core.plugins.shared_sources import CAPABILITY
        return any(c['id'] == CAPABILITY and c['pluginId'] == owner for c in self.service.plugins.capabilities())

    def own_file(self, owner, value):
        """A file inside the plugin's own folder; it need not exist yet."""
        file, folder = Path(value).resolve(), self.service.plugins.settings_path(owner).parent.resolve()
        if not file.is_relative_to(folder) or file == folder:
            raise PermissionError('Файлът е извън папката на плъгина.')
        return file

    def foreign_row(self, owner, ident):
        row = next((a for a in self.service.settings.value['archives'] if a['id'] == ident and a.get('ownerPlugin') == owner), None)
        if row is None or not foreign.is_foreign(ident):
            raise ValueError('Чуждият архив вече е премахнат.')
        return row

    def share(self, owner, action, p):
        """Archives between computers. The plugin keeps the connection; the records and the files are kept by
        Backend/Archive/foreign.py."""
        service, here = self.service, self.service.catalog.foreign
        if action == 'share-connect':  # fetch, refresh, send and glance, called straight from the tools' threads
            if set(p) - {'glance'} != {'fetch', 'refresh', 'send'} or not all(callable(f) for f in p.values()):
                raise ValueError('Невалидна връзка за споделяне.')
            here.connect(owner, dict(p))
            service.events.emit('archive.changed')  # its archives are shown from now on
            return dict(connected=True)
        if action == 'share-list':  # the own archives, and a number that grows with every change in them
            with service.store.db() as db:
                revisions = dict(db.execute('SELECT archive,revision FROM archive_revision').fetchall())
            return dict(archives=[dict(id=a['id'], name=a.get('name') or a['id'], kind=a.get('type', 'frames'), revision=revisions.get(a['id'], 0))
                                  for a in service.settings.value['archives']
                                  if not foreign.is_foreign(a['id']) and not a.get('hidden') and (a.get('path') or a.get('storage') == 'reference')])
        if action == 'share-export':
            return here.export(p['archiveId'], self.own_file(owner, p['target']))
        if action == 'share-ingest':  # a file from an allowed computer goes in as if it was added here
            file = self.own_file(owner, p['path'])
            if foreign.is_foreign(p['archiveId']) or service.catalog.is_reference(p['archiveId']):
                raise ValueError('Този архив не приема файлове отвън.')
            result = service.catalog.import_files([file], threading.Event(), lambda *_: None, forced_archive=p['archiveId'], context=p.get('context'))
            if result['errors']:
                raise ValueError(result['errors'][0]['problem'].replace(str(file), file.name))
            return dict(paths=[service.catalog.record(i)['relative'] for i in result['imported']], duplicate=bool(result['duplicates']))
        if action == 'share-attach':  # the same source again gives the same archive, with its decisions
            name, kind = str(p.get('name') or '').strip()[:120], p.get('kind')
            if not name or kind not in foreign.KINDS:
                raise ValueError('Невалиден чужд архив.')
            ident = foreign.archive_id(str(p['source']))
            with self.lock, service.settings.lock:
                previous = service.settings.value['archives']
                row = next((a for a in previous if a['id'] == ident), None)
                fresh = dict(row or dict(id=ident, path='', storage='reference', importDefault='copy', accepts=None, structure=preset(kind),
                                         ownerPlugin=owner, originPlugin=owner), name=name, type=kind, writable=p.get('writable') is True)
                if fresh != row:
                    try:
                        service.settings.value['archives'] = [fresh if a is row else a for a in previous] if row else [*previous, fresh]
                        service.settings.save()
                    except BaseException:
                        service.settings.value['archives'] = previous
                        raise
            status = service.catalog.index_status(ident)
            if status.get('problem'):  # the computer answers again
                here.state(ident, status.get('totalFiles', 0))
            if fresh != row or status.get('problem'):
                service.events.emit('archive.changed')
            return dict(id=ident, files=status.get('totalFiles'))
        if action == 'share-sync':
            self.foreign_row(owner, p['id'])
            return here.sync(p['id'], self.own_file(owner, p['file']))
        if action == 'share-detach':
            self.foreign_row(owner, p['id'])
            return service.remove_archive(dict(archiveId=p['id'], confirmed=True), owner)
        if action == 'share-together':  # foreign archives in one list with the own ones (Backend/Archive/joint.py)
            service.catalog.joint.on = p['on'] is True
            service.events.emit('archive.changed')
            return dict(on=service.catalog.joint.on)
        if action == 'share-disks':  # where the copies of foreign files are kept: [[drive, bytes]], the first is filled first
            if 'disks' in p:
                here.keep_on([(str(drive), max(10**9, int(limit))) for drive, limit in p['disks']])
            return dict(disks=here.state_of_disks(), others=here.others())
        if action == 'share-room':  # the same for the plugin up to V-3.0, which knows one disk
            if 'limit' in p:
                here.keep_on([('', max(10**9, int(p['limit'])))])
            used, files = here.used()
            return dict(limit=here.disks[0][1], used=used, files=files)
        raise ValueError('Непозната операция на архивния SDK.')

    def invoke(self, owner, action, p):
        if isinstance(action, str) and action.startswith('share-'):
            return self.share(owner, action, p)
        if action == 'register':
            return self.register(owner,p)
        if action in ('source-metadata','source-ingest') and self._shares(owner):
            archive = p['archiveId']
            root = self.service.catalog.root(archive)
            if root != Path(p['root']).resolve(strict=True):
                raise ValueError('Архивната папка на хоста е променена.')
            if action == 'source-metadata':
                self.service.ensure_index(archive)
                keys = ('object','telescope','realTelescope','night','filter','sensor','width','height',
                        'kind','frames','framesKnown','exposure','totalExposure','observed','created',
                        'sourceNights','sourceStackCount','telescopes')
                return {path: dict(mtime=row['mtime'], added=row['added'],
                                   fields={key:row['meta'][key] for key in keys if key in row['meta']})
                        for path,row in self.service.catalog.browse.get(archive)['files'].items()}
            file = Path(p['path']).resolve(strict=True)
            staging = (self.service.plugins.settings_path(owner).parent/'Incoming').resolve(strict=True)
            if not file.is_relative_to(staging) or not file.is_file():
                raise PermissionError('Файлът е извън входящата папка на плъгина.')
            with self.service.catalog.operation_lock:
                if self.service.catalog.root(archive) != root:
                    raise ValueError('Архивната папка на хоста е променена.')
                result = self.service.catalog.import_files([file], threading.Event(), lambda *_:None,
                                                           forced_archive=archive, context=p.get('context'))
            if result['errors']:
                raise ValueError('Хостът не успя да внесе файла: '+result['errors'][0]['problem'].replace(str(file),file.name))
            return dict(paths=[self.service.catalog.record(ident)['relative'] for ident in result['imported']],
                        duplicate=bool(result['duplicates']))
        if action == 'source-changed' and self._shares(owner):
            message = p.get('message')
            if not isinstance(message, str) or len(message)>500:raise ValueError('Невалидно известие за архив.')
            self.service.events.emit('archive.source.changed', message=message)
            return dict(updated=True)
        if action == 'hold':
            if type(p.get('active')) is not bool:
                raise ValueError('Очаква се отметка за жизнения цикъл на плъгина.')
            with self.service.host_services.lock:
                if p['active']:self.service.host_services.owners.add(owner)
                else:self.service.host_services.owners.discard(owner)
            return dict(active=p['active'])
        if action == 'list':
            return dict(archives=[{k: copy.deepcopy(a.get(k)) for k in
                        ('id', 'name', 'path', 'type', 'identity', 'ownerPlugin', 'pluginArchiveKey', 'managedStructure')}
                        for a in self.service.settings.value['archives']])
        if action == 'choose':
            if not self.service.desktop_actions:
                raise ValueError('Изборът на папка е наличен само на компютъра.')
            return dict(path=str(self.service.choose_folder(str(p.get('title', 'Избери архивна папка'))[:120])))
        if action == 'choose-file':
            if not self.service.desktop_actions:raise ValueError('Изборът на файл е наличен само на компютъра.')
            kind=p.get('kind','report')
            if kind not in ('report','program'):raise ValueError('Неподдържан избор на файл.')
            types=[('Отчет / журнал','*.txt *.psv *.xml *.log')] if kind=='report' else [('Програма','*.exe')]
            path=self.service.dialogs.choose('file',title=str(p.get('title','Избери файл'))[:120],filetypes=types)
            return dict(path=str(path) if path else '')
        if action == 'attach':
            return self.attach(owner, p)
        if action == 'refresh':
            self.service.settings.archive(p['id'])
            return self.service.start_index(p['id'])
        if action == 'detach':
            with self.lock, self.service.settings.lock:
                archives = self.service.settings.value['archives']
                row = next((a for a in archives if a['id'] == p.get('id')), None)
                if not row or row.get('originPlugin') != owner or row['id'] in ('frames', 'stacks', 'photos'):
                    raise ValueError('Добавката може да отделя само собствените си допълнителни архиви.')
                self.service.settings.value['archives'] = [a for a in archives if a is not row]
                try:
                    self.service.settings.save()
                except BaseException:
                    self.service.settings.value['archives'] = archives
                    raise
            self.service.catalog.browse.cache.clear()
            self.service.events.emit('archive.changed')
            return dict(detached=True, filesDeleted=False)
        raise ValueError('Непозната операция на архивния SDK.')
