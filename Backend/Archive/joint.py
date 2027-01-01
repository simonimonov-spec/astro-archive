"""The archives of other computers shown as one with the own ones (switched on in the sharing plugin).

Only the view is joined. Every file stays in its archive, and an entry says in which one: `archiveId`, and `also` for
the others that hold the same folder, or the same file (the same place and size). The own archive is the first of its
group; of a file that is in several, the record of the first one counts."""
from __future__ import annotations
import re
from Backend.Archive.browse import accumulate, blank, group_details
from Backend.Archive.foreign import is_foreign

APART = {'calibration', 'analyses'}  # templates of archives that are joined only with one of the same name
SPECIAL = re.compile('калибрац|анализ|calibrat|analys', re.IGNORECASE)
ADDED = ('files', 'frames', 'exposure', 'bytes', 'exposureUnknown', 'framesUnknown', 'metadataIncomplete', 'stacks', 'knownExposureFrames')


class Joint:
    def __init__(self, catalog):
        self.catalog, self.on, self.known = catalog, False, (None, {}, {})

    # Which archives ----------------------------------------------------------
    def archives(self):
        """The archives there are to show: those of another computer only while their plugin is on."""
        return [a for a in self.catalog.settings.value.get('archives', []) if (a.get('path') or a.get('storage') == 'reference') and not a.get('hidden')
                and (not is_foreign(a['id']) or a.get('ownerPlugin') in self.catalog.foreign.links)]

    def groups(self):
        """[[an archive, those shown together with it]], in the order of the archives."""
        archives = self.archives()
        groups = {a['id']: [a] for a in archives}
        for a in archives if self.on else ():
            if is_foreign(a['id']) and (home := self._home(a, archives)):
                groups[home['id']] += groups.pop(a['id'])
        return list(groups.values())

    @staticmethod
    def _home(a, archives):
        """The own archive of the same kind and name, or else the first ordinary one of that kind."""
        name = a['name'].partition(' · ')[2]
        own = [b for b in archives if not is_foreign(b['id']) and not b.get('ownerPlugin') and not b.get('sharedSource') and b.get('type', 'frames') == a['type']]
        same = [b for b in own if b['name'].casefold() == name.casefold()]
        return next(iter(same or [b for b in own if b.get('template') not in APART and not SPECIAL.search(name)]), None)

    def members(self, archive):
        """The archives shown together with this one, in their order; alone: only it."""
        return next((ids for group in self.groups() if archive in (ids := [a['id'] for a in group])), [archive])

    def having(self, archive, relative):
        """Those of them that have this folder. It opens as a folder of the first."""
        members = self.members(archive)
        return members if len(members) == 1 or not relative else [a for a in members if self._has(a, relative)] or [archive]

    def _has(self, archive, relative):
        if self.catalog.is_reference(archive):
            with self.catalog.store.db() as db:  # '0' follows '/': every path that starts with the folder
                return db.execute('SELECT 1 FROM files WHERE archive=? AND deleted=0 AND relative>=? AND relative<? LIMIT 1', (archive, relative + '/', relative + '0')).fetchone() is not None
        try:
            return (self.catalog.root(archive) / relative).is_dir()
        except (OSError, ValueError):  # its disk is not connected
            return False

    def names(self):
        """{archive: its computer, '' for this one}."""
        return {a['id']: a['name'].partition(' · ')[0] if is_foreign(a['id']) else '' for a in self.catalog.settings.value['archives']}

    # What is in them ---------------------------------------------------------
    @staticmethod
    def places(e):
        return [e['archiveId'], *e.get('also', ())]

    def _same(self, archive):
        """{archive: its files that an earlier one of the group holds too}, and {folder: the sums of those files}."""
        members = self.members(archive)
        caches = [self.catalog.browse.get(a) for a in members]
        key = [(a, cache['revision']) for a, cache in zip(members, caches)]
        if self.known[0] != key:
            seen, same, twice = set(), {}, {}
            for a, cache in zip(members, caches):
                files = {(relative, row['size']) for relative, row in cache['files'].items()}
                same[a] = {relative for relative, _ in files & seen}
                seen |= files
                for relative in same[a]:
                    folder = relative
                    while folder:
                        folder = folder.rpartition('/')[0]
                        accumulate(twice.setdefault(folder, blank()), cache['files'][relative])
            self.known = key, same, twice
        return self.known[1:]

    def group(self, archives, relative):
        """The sums of a folder in these archives, each file counted once."""
        parts = [self.catalog.browse.group(a, relative) for a in archives]
        if len(parts) == 1:
            return parts[0]
        twice, out = self._same(archives[0])[1].get(relative) or blank(), blank()
        out.update({key: sum(part[key] for part in parts) - twice[key] for key in ADDED})
        for key, pick in (('firstObservation', min), ('lastObservation', max), ('created', max)):
            out[key] = pick((part[key] for part in parts if part[key]), default=None)
        for key in {key for part in parts for key in part['info']}:
            out['info'][key] = ', '.join(sorted({value for part in parts for value in part['info'].get(key, '').split(', ') if value}))
        out['tagKeys'] = {key: 1 for part in parts for key in part.get('tagKeys') or ()}
        out['tag'] = next((part['tag'] for part in parts if part.get('tag')), None)
        return out

    def merge(self, lists):
        """One list of the entries of a folder in several archives, the first archive first."""
        found = {}
        for entries in lists:
            for e in entries:
                first = found.setdefault((e['relativePath'], 'folder' if e['kind'] == 'folder' else e['bytes']), e)
                if first is not e:
                    first['also'] = [*first.get('also', ()), e['archiveId']]
                    first['modified'] = max(first['modified'], e['modified'])
        for e in found.values():
            if e['kind'] == 'folder' and e.get('also'):
                group = self.group(self.places(e), e['relativePath'])
                states = [self.catalog.index_status(a) for a in self.places(e)]
                e.update(bytes=group['bytes'], info={**e['info'], **group['info']},
                         details=group_details(group, e['details']['kind'], building=any(s['building'] for s in states), stale=any(s['stale'] for s in states)))
        return list(found.values())

    def beneath(self, archives, relative=''):
        """BrowseIndex.beneath of the folders in several archives."""
        return self.catalog.browse.beneath(archives, relative, self._same(archives[0])[0] if len(archives) > 1 else {})

    def ids_under(self, e):
        """Every file in a folder, once."""
        places = self.places(e)
        if len(places) == 1:
            return self.catalog.ids_under(places[0], e['relativePath'])
        same, start = self._same(places[0])[0], e['relativePath'] + '/'
        return [row['id'] for a in places for relative, row in self.catalog.browse.get(a)['files'].items() if relative.startswith(start) and relative not in same[a]]
