"""Versioned offline recovery sets. No routine here overwrites a user's file."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import tempfile
import time
import uuid

from Backend.Foundation import datalocation as loc
from Backend.Foundation.runtime import stream_digest, within

MARK = '.astroarchive-backup.json'
FORMAT = 'AstroArchive/1'
DB = 'Data/' + loc.DATABASE
SHA = re.compile('[0-9a-f]{64}')
VERSION = re.compile(r'([0-9]{20})-([0-9a-f]{64})(\.partial)?\.json')
RESERVE = 256 * 1024**2


class ProtectionError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise ProtectionError(message)


def check_stop(cancel):
    if cancel is not None and cancel.is_set():
        raise InterruptedError('Операцията е спряна. Готовите версии са запазени.')


def checksum(path, cancel=None):
    with path.open('rb') as src:
        return stream_digest(src, cancel)


def stamp(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def regular(path):
    require(not loc._is_link(path) and path.is_file(), f'Липсва файл или е връзка: {path}')
    return path


def directory(path):
    p = Path(path)
    require(p.is_absolute() and p.is_dir() and not loc._is_link(p), f'Папката не е достъпна: {p}')
    return p.resolve(strict=True)


def valid_name(name):
    """Portable relative paths only. Never let a manifest name a drive, device or stream."""
    require(isinstance(name, str) and name and '\\' not in name and not any(
        part in ('', '.', '..') or part.endswith((' ', '.')) or
        re.search(r'[\x00-\x1f<>:"|?*]', part) or os.path.isreserved(part)
        for part in name.split('/')), f'Невалиден път в копието: {name}')
    return name


def write_once(path, data):
    with path.open('xb') as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def publish(source, target):
    """Use a no-replace operation even if the target appeared during the copy."""
    if os.name == 'nt':
        source.rename(target)
    else:
        os.link(source, target)
        source.unlink()


def transfer(source, target, sha, cancel):
    regular(source)
    with source.open('rb') as src, target.open('xb') as dst:
        value = stream_digest(src, cancel, dst)
        dst.flush()
        os.fsync(dst.fileno())
    require(value == sha and checksum(target, cancel) == sha, f'Копието не съвпада: {source.name}')


def database(path):
    return contextlib.closing(sqlite3.connect(regular(path).as_uri() + '?mode=ro&immutable=1', uri=True))


def check_catalog(path, archives, files):
    count = unknown = 0
    with database(path) as db:
        require(db.execute('PRAGMA integrity_check').fetchall() == [('ok',)], 'Повреден каталог.')
        require(not db.execute('SELECT 1 FROM archive_edit_recovery LIMIT 1').fetchone(),
                'Първо довърши възстановяването на прекъсната редакция.')
        require(not db.execute("SELECT 1 FROM trash WHERE state!='trashed' LIMIT 1").fetchone(),
                'В кошчето има незавършена операция.')
        for table in ('files', 'assets'):
            for archive, rel, expected in db.execute(
                    f'SELECT archive,relative,fingerprint FROM {table} WHERE deleted=0'):
                name = archives.get(archive, '') + '/' + rel
                actual = files.get(name)
                require(actual, f'Липсва архивен файл: {name}')
                require(not expected or actual[0] == expected, f'Променено съдържание: {name}')
                count += 1
                unknown += not expected
        available = {item[0] for item in files.values()}
        for entry, raw in db.execute('SELECT id,manifest FROM trash'):
            m = json.loads(raw)
            require(m['id'] == entry and re.fullmatch('[a-zA-Z0-9]{32}', entry), 'Невалиден запис в кошчето.')
            if m.get('kind') == 'source':
                for item in m['items']:
                    name = f"Data/Trash/source-{entry}/" + valid_name(item['relative'])
                    if item['stored']:
                        require(files.get(name, [None])[0] == item['hash'], 'Повреден файл в кошчето: ' + name)
                    else:
                        require(item['hash'] in available, 'Липсва оригинал от кошчето: ' + item['relative'])
            elif m.get('storage') == 'folder':
                folder = archives[m['archive']] + '/' + valid_name(m['folder']) + '/'
                require(files.get(folder + valid_name(m['image']), [None])[0] == m['hash'],
                        'Липсва или е повреден кадър в кошчето.')
                if m.get('sideHash'):
                    require(files.get(folder + 'metadata.json', [None])[0] == m['sideHash'],
                            'Повредени метаданни в кошчето.')
            else:
                require('Data/Trash/' + valid_name(m['zip']) in files, 'Липсва пакет от кошчето.')
    return dict(records=count, withoutBaseline=unknown)


class Vault:
    """Immutable version manifests and separate, content-addressed file copies."""
    def __init__(self, path, ident):
        self.path, self.ident = path, ident

    @classmethod
    def create(cls, path):
        path = directory(path)
        require(not any(path.iterdir()), 'Избери празна папка за резервните копия.')
        ident = uuid.uuid4().hex
        for sub in ('objects', 'versions'):
            (path / sub).mkdir()
        write_once(path / MARK, json.dumps(dict(format=FORMAT, id=ident)).encode())
        return cls.open(path, ident)

    @classmethod
    def open(cls, path, ident=None):
        path = directory(path)
        marker = json.loads(regular(path / MARK).read_text(encoding='utf8'))
        require(isinstance(marker, dict) and marker.get('format') == FORMAT and
                re.fullmatch('[a-f0-9]{32}', str(marker.get('id'))) and
                (ident is None or marker['id'] == ident), 'Свързан е друг диск или друга папка.')
        for sub in ('objects', 'versions'):
            directory(path / sub)
        return cls(path, marker['id'])

    def object(self, sha):
        require(isinstance(sha, str) and SHA.fullmatch(sha), 'Невалидна контролна сума.')
        parent = self.path / 'objects' / sha[:2]
        require(not loc._is_link(parent.parent) and not loc._is_link(parent), 'Връзка в хранилището.')
        return parent / sha

    def versions(self, partial=False):
        return sorted((entry.name for entry in directory(self.path / 'versions').iterdir()
                       if (match := VERSION.fullmatch(entry.name)) and bool(match[3]) == partial), reverse=True)

    def history(self):
        # Prefer the last complete version. Emergency sets require explicit selection.
        return self.versions() + self.versions(partial=True)

    def manifest(self, version=None):
        if version is None:
            versions = self.versions()
            require(versions, 'Няма завършени версии.')
            version = versions[0]
        match = VERSION.fullmatch(version)
        require(match, 'Невалидна версия.')
        raw = regular(within(self.path, 'versions/' + version)).read_bytes()
        require(hashlib.sha256(raw).hexdigest() == match[2], 'Повреден опис на версията.')
        doc = json.loads(raw)
        require(isinstance(doc, dict) and isinstance(doc.get('archives'), dict) and
                isinstance(doc.get('files'), dict) and doc.get('format') == FORMAT and doc['id'] == self.ident and
                doc['created'] == int(match[1]), 'Опис от друго хранилище.')
        previous = doc.get('previous')
        require(previous is None or (isinstance(previous, str) and VERSION.fullmatch(previous) and
                previous < version), 'Невалидна предишна версия.')
        names = set()
        roots = set(doc['archives'].values())
        require(len(roots) == len(doc['archives']) and all(re.fullmatch('Archive-[1-9][0-9]*', x)
                for x in roots), 'Невалидно разпределение на архивите.')
        for name, (sha, size, mtime) in doc['files'].items():
            valid_name(name)
            require('/' in name and name.casefold() not in names and name.split('/')[0] in roots | {'Data'} and
                    SHA.fullmatch(sha) and isinstance(size, int) and size >= 0 and isinstance(mtime, int),
                    'Невалиден запис в описа.')
            names.add(name.casefold())
        require(bool(match[3]) == bool(doc.get('partial')), 'Несъответствие на типа на копието.')
        if match[3]:
            require(names and not any(k.startswith('data/') for k in names), 'Невалидно аварийно копие.')
        else:
            require(DB in doc['files'] and 'Data/profile.json' in doc['files'], 'Непълен опис.')
        return doc

    def put(self, source, sha, cancel):
        blob = self.object(sha)
        if os.path.lexists(blob):
            require(checksum(regular(blob), cancel) == sha, 'Повредено резервно копие: ' + sha)
            return 0
        blob.parent.mkdir(exist_ok=True)
        require(shutil.disk_usage(blob.parent).free >= source.stat().st_size + RESERVE,
                'Няма достатъчно място. Старите версии са запазени.')
        with tempfile.TemporaryDirectory(dir=blob.parent, prefix='.copy-') as name:
            temp = Path(name) / 'data'
            transfer(source, temp, sha, cancel)
            publish(temp, blob)
        return 1

    def commit(self, payload):
        self.open(self.path, self.ident)
        versions = self.versions()
        previous = versions[0] if versions else None
        require(previous == payload.get('previous'), 'Хранилището е променено по време на записа.')
        created = max(time.time_ns(), int(previous[:20]) + 1 if previous else 0)
        doc = dict(payload, id=self.ident, format=FORMAT, created=created)
        raw = json.dumps(doc, ensure_ascii=False, separators=(',', ':'), sort_keys=True).encode()
        digest = hashlib.sha256(raw).hexdigest()
        suffix = '.partial.json' if payload.get('partial') else '.json'
        filename = f'{created:020}-{digest}' + suffix
        folder = self.path / 'versions'
        with tempfile.TemporaryDirectory(dir=folder, prefix='.version-') as part:
            temp = Path(part) / 'index'
            write_once(temp, raw)
            require(checksum(temp) == digest, 'Неуспешен запис на описа.')
            publish(temp, folder / filename)
        return filename

    def verify(self, version=None, cancel=None, seen=None, tick=None, predecessor=None):
        doc = self.manifest(version)
        if predecessor is not None:
            require((doc.get('previous') or '') == predecessor, 'Липсва версия от историята.')
        seen = seen if seen is not None else set()
        for i, (name, (sha, size, _)) in enumerate(doc['files'].items(), 1):
            check_stop(cancel)
            if sha not in seen:
                blob = regular(self.object(sha))
                require(blob.stat().st_size == size and checksum(blob, cancel) == sha,
                        f'Повредено копие: {name}')
                seen.add(sha)
            if tick:
                tick(i, len(doc['files']))
        if doc.get('partial'):
            return dict(partial=True, records=len(doc['files']))
        return check_catalog(self.object(doc['files'][DB][0]), doc['archives'], doc['files'])

    def verify_all(self, cancel=None, tick=None):
        versions = self.versions()
        require(versions, 'Няма завършени версии.')
        seen = set()
        for i, version in enumerate(versions):
            self.verify(version, cancel, seen, tick, versions[i+1] if i+1 < len(versions) else '')
        for version in self.versions(partial=True):
            self.verify(version, cancel, seen, tick)
        return len(versions)

    def extract(self, version, name, target, cancel=None):
        sha, size, mtime = self.manifest(version)['files'][valid_name(name)]
        target = Path(target)
        parent = directory(target.parent)
        require(not parent.is_relative_to(self.path) and not os.path.lexists(target),
                'Избери нов файл извън хранилището.')
        valid_name(target.name)
        with tempfile.TemporaryDirectory(dir=parent, prefix='.restore-') as name:
            temp = Path(name) / 'data'
            transfer(self.object(sha), temp, sha, cancel)
            os.utime(temp, ns=(mtime, mtime))
            publish(temp, target)
        return target


def rebase(stage, destination, doc):
    data = stage / 'Data'
    profile = data / 'profile.json'
    settings = json.loads(profile.read_text(encoding='utf-8-sig'))
    for entry in settings['archives']:
        if entry.get('path'):
            key = doc['archives'][entry['id']]
            entry.update(path=str(destination / key), storage='folder')
    for watch in settings.get('watchFolders', []):
        watch['enabled'] = False
    settings['telescopeShares'] = []
    settings.pop('approvedPluginPermissions', None)
    # Leave only passive data in the working profile. Keep old paths, journals,
    # plugins and recovery instructions isolated from the next application startup.
    old = stage / 'Original'
    old.mkdir()
    for child in list(data.iterdir()):
        if child.name not in (loc.DATABASE, 'Trash', 'TrashPreview', 'Reports', 'Coverage',
                              'Exports', 'viewer-preferences.json'):
            child.rename(old / child.name)
    write_once(profile, json.dumps(settings, ensure_ascii=False, allow_nan=False).encode())
    dbfile = data / loc.DATABASE
    shutil.copyfile(dbfile, old / dbfile.name)
    require(checksum(old / dbfile.name) == doc['files'][DB][0], 'Неуспешно запазване на каталога.')
    with contextlib.closing(sqlite3.connect(dbfile)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('DELETE FROM interrupted_tasks')
        for entry, raw in db.execute('SELECT id,manifest FROM trash').fetchall():
            m = json.loads(raw)
            if m.get('kind') == 'source':
                m['root'] = m['file']['relative'] = str(destination / 'RecoveredSources' / valid_name(entry))
                db.execute('UPDATE trash SET manifest=? WHERE id=?', (json.dumps(m), entry))
        db.execute("UPDATE plan_automation SET document=json_set(document,'$.enabled',json('false'))")
        db.commit()
        require(db.execute('PRAGMA integrity_check').fetchall() == [('ok',)], 'Грешка при възстановяване.')


def recover(vault, version, destination, alternatives=(), cancel=None, tick=None):
    """Recover without a live installation. The chosen destination must be new."""
    destination = Path(destination)
    parent = directory(destination.parent)
    valid_name(destination.name)
    destination = parent / destination.name
    require(not os.path.lexists(destination), 'Целта вече съществува.')
    sources = [vault, *alternatives]
    require(not any(loc._overlap(v.path, destination) for v in sources),
            'Целта за възстановяване се припокрива с резервно копие.')
    doc = vault.manifest(version)
    files = doc['files']
    partial = bool(doc.get('partial'))
    needed = sum(row[1] for row in files.values()) + (0 if partial else files[DB][1]) + RESERVE
    require(shutil.disk_usage(parent).free >= needed, 'Недостатъчно място за възстановяване.')
    fallback = 0
    with tempfile.TemporaryDirectory(dir=parent, prefix='.recovery-') as temp:
        stage = Path(temp) / 'result'
        stage.mkdir()
        for folder in doc['archives'].values():
            (stage / folder).mkdir()
        for i, (name, (sha, size, mtime)) in enumerate(files.items(), 1):
            check_stop(cancel)
            target = stage / name
            target.parent.mkdir(parents=True, exist_ok=True)
            for n, other in enumerate(sources):
                try:
                    blob = regular(other.object(sha))
                    require(blob.stat().st_size == size, 'Различен размер.')
                    transfer(blob, target, sha, cancel)
                    fallback += int(n > 0)
                    break
                except InterruptedError:
                    raise
                except (OSError, ProtectionError) as error:
                    target.unlink(missing_ok=True)
                    if n + 1 == len(sources):
                        raise ProtectionError(f'Няма здраво копие на {name}.') from error
            os.utime(target, ns=(mtime, mtime))
            if tick:
                tick(i, len(files))
        for suffix in loc.DATABASE_FILES[1:]:
            require(not os.path.lexists(stage / 'Data' / suffix), 'Неочакван временен файл до каталога.')
        if partial:
            stats = dict(partial=True, records=len(files))
        else:
            stats = check_catalog(stage / DB, doc['archives'], files)
            rebase(stage, destination, doc)
        check_stop(cancel)
        require(not os.path.lexists(destination), 'Целта вече съществува.')
        stage.rename(destination)
    return dict(stats, restored=len(files), fallback=fallback, path=str(destination))
