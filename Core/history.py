"""Две независими истории за сесията. Rust управлява курсорите и лимитите."""
import threading
from dataclasses import dataclass
from typing import Callable
from Core.native import Cursor, load_core

KEEP = 20


@dataclass
class Step:
    name: str
    undo: Callable[[], object]
    redo: Callable[[], object]


class Timeline:
    def __init__(self, core, keep, folders=False):
        if type(keep) is not int or not 1 <= keep <= 1000:
            raise ValueError('Историята допуска от 1 до 1000 записа.')
        self.core, self.keep, self.folders = core, keep, folders
        self.cursor = Cursor()
        self.items = []

    def next(self, delta):
        if abs(delta) > self.keep:
            return self.cursor
        return self.core.astro_core_history_next(self.cursor, delta, self.keep, self.folders)

    def append(self, item):
        new = self.next(0)
        del self.items[self.cursor.position:]
        self.items.append(item)
        del self.items[:len(self.items) - new.length]
        self.cursor = new


class History:
    def __init__(self, keep=KEEP, folder_limit=100):
        core = load_core()
        self.actions = Timeline(core, keep)
        self.folders = Timeline(core, folder_limit, True)
        self.lock = threading.Lock()
        self.listeners = []
        self.busy = False
        self.waiting = []

    def record(self, name, undo, redo):
        """One that comes while a step is undone or redone is written right after it."""
        with self.lock:
            self.waiting.append(Step(name, undo, redo))
            self._write()
        self._changed()

    def _write(self):
        while self.waiting and not self.busy:
            self.actions.append(self.waiting.pop(0))

    def undo(self):
        return self._step(-1)

    def redo(self):
        return self._step(1)

    def _step(self, direction):
        with self.lock:
            actions = self.actions
            target = actions.next(direction)
            if self.busy or target.position == actions.cursor.position:
                return None
            step = actions.items[min(target.position,actions.cursor.position)]
            self.busy = True
        try:
            (step.undo if direction < 0 else step.redo)()
            with self.lock:
                actions.cursor = target
        finally:
            with self.lock:
                self.busy = False
                self._write()
            self._changed()
        return step.name

    def destination(self, delta=0):
        with self.lock:
            track = self.folders
            cursor = track.next(delta) if delta else track.cursor
            if not cursor.position or (delta and cursor.position == track.cursor.position):
                return None
            return track.items[cursor.position-1]

    def visited(self, archive, relative, label, delta=0):
        with self.lock:
            track = self.folders
            location = (archive,relative,label)
            target = track.next(delta) if delta else track.cursor
            if target.position and track.items[target.position-1][:2] == location[:2]:
                track.cursor = target
                track.items[target.position-1] = location
            else:
                track.append(location)
        self._changed()

    def state(self):
        with self.lock:
            a, f = self.actions, self.folders
            i, j = a.cursor.position, f.cursor.position
            return dict(back=[s.name for s in a.items[:i]],
                        forward=[s.name for s in reversed(a.items[i:])],
                        previous=[s[2] for s in f.items[:max(0,j-1)]],
                        following=[s[2] for s in reversed(f.items[j:])])

    def new_folders(self):
        """An empty list of visited folders, for a new tab."""
        return Timeline(self.folders.core, self.folders.keep, True)

    def use_folders(self, folders):
        """Go on with the visited folders of another tab."""
        with self.lock:
            self.folders = folders
        self._changed()

    def _changed(self):
        state = self.state()
        for listener in list(self.listeners):
            listener(state)
