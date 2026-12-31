# Beta 1.3 UI
"""The "Run a program" tool: programs the user adds, started with the chosen files.

The list lives in the settings ("programs"); a program is an .exe and its files are
passed as arguments. Nothing is copied: the program opens the archive files where
they are.
"""
from __future__ import annotations
import subprocess, uuid
from pathlib import Path

LIMIT = 30000  # Windows command lines end near 32 767 characters


class Programs:
    def __init__(self, settings, catalog, choose):
        self.settings, self.catalog, self.choose = settings, catalog, choose

    def _all(self):
        return self.settings.value.setdefault('programs', [])

    def _find(self, ident):
        program = next((p for p in self._all() if p.get('id') == ident), None)
        if not program:
            raise ValueError('Програмата вече я няма в списъка.')
        return program

    def list(self):
        return dict(programs=[dict(id=p['id'], name=p.get('name') or Path(p.get('executable', '')).stem,
                                   stacksOnly=p.get('stacksOnly') is True) for p in self._all()])

    def add(self):
        path = self.choose()
        if not path:
            return dict(cancelled=True)
        executable = Path(path)
        if not executable.is_file() or executable.suffix.lower() != '.exe':
            raise ValueError('Избери изпълним .exe файл.')
        self._all().append(dict(id=uuid.uuid4().hex, name=executable.stem, executable=str(executable)))
        self.settings.save()
        return self.list()

    def update(self, ident, name=None, stacks_only=None):
        program = self._find(ident)
        if name is not None:
            name = str(name).strip()
            if not name or len(name) > 80:
                raise ValueError('Дай име до 80 знака.')
            program['name'] = name
        if stacks_only is not None:
            program['stacksOnly'] = stacks_only is True
        self.settings.save()
        return self.list()

    def remove(self, ident):
        program = self._find(ident)
        self._all().remove(program)
        self.settings.save()
        return self.list()

    def run(self, ident, ids):
        program = self._find(ident)
        executable = Path(program.get('executable', ''))
        if not executable.is_file() or executable.suffix.lower() != '.exe':
            raise ValueError('Не е намерен изпълнимият файл на програмата.')
        rows = self.catalog.query(dict(ids=[str(i) for i in ids or []]), slim=True) if ids else []
        if program.get('stacksOnly'):
            rows = [r for r in rows if r['meta'].get('kind') == 'stack']
            if ids and not rows:
                raise ValueError('Програмата приема само стакове, а сред избраните няма стак.')
        self.catalog.bring([r['id'] for r in rows], whole=True)
        paths = [str(self.catalog.path(r['id'])) for r in rows]
        if sum(len(p) + 3 for p in paths) > LIMIT:
            raise ValueError('Файловете са твърде много за един път. Избери по-малко.')
        subprocess.Popen([str(executable), *paths], cwd=executable.parent)  # noqa: S603 - the user's own program
        return dict(opened=True, files=len(paths))
