"""What the plugin remembers: the campaigns of the user and their sets, in one file replaced whole."""
from __future__ import annotations
import json, os, threading
from pathlib import Path
from .site import same


class State:
    def __init__(self, folder):
        self.file, self.lock = Path(folder) / 'campaigns.json', threading.RLock()
        self.data = dict(version=1, joined=[], sets=[], known=[], checked='', shown='')
        if self.file.is_file():
            try:
                self.data.update(json.loads(self.file.read_text(encoding='utf-8')))
            except ValueError:  # keep the unreadable file for a look and begin a new one
                self.file.replace(self.file.with_suffix('.broken.json'))
        for row in self.data['sets']:  # what was stopped with the program is tried again
            if row['state'] == 'loading':
                row['state'] = 'new'

    def save(self):
        with self.lock:
            part = self.file.with_suffix('.part')
            with open(part, 'w', encoding='utf-8') as out:
                json.dump(self.data, out, ensure_ascii=False, indent=1)
                out.flush()
                os.fsync(out.fileno())
            os.replace(part, self.file)

    def campaign(self, key):
        return next((c for c in self.data['joined'] if c['key'] == key), None)

    def sets(self, key, *states):
        return [s for s in self.data['sets'] if s['campaign'] == key and (not states or s['state'] in states)]

    def row(self, ident):
        found = next((s for s in self.data['sets'] if s['id'] == ident), None)
        if found is None:
            raise ValueError('Комплектът вече не е в списъка.')
        return found

    def merge(self, key, offered, now):
        """Add the new sets that the site offers and note the received reports. Returns the number of new ones."""
        with self.lock:
            have, added = {same(s['name']): s for s in self.sets(key)}, 0
            for item in offered:
                row = have.get(same(item['name']))
                if row is None:
                    number = 1 + max((int(s['id'].rsplit('-', 1)[1]) for s in self.sets(key)), default=0)
                    row = dict(id=f'{key}-{number}', campaign=key, name=item['name'], url=item['url'], state='new', found=now, frames=[],
                               folder='', report='', done='', sent='', received='', error='')
                    self.data['sets'].append(row)
                    added += 1
                    if item['reported']:  # finished before the plugin, or by another person of the team
                        row.update(state='done', received=now, elsewhere=True)
                row['url'] = item['url'] or row['url']
                if item['reported'] and not row['received']:
                    row['received'] = now
            self.save()
            return added
