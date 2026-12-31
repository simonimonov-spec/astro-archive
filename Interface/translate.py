"""The program in English (Settings › Език › English, after a restart).

Every text of the interface is written in Bulgarian. In English the Qt classes the interface
builds with are swapped, before any window is made, for thin ones that pass each text through
`tr()`: labels, buttons, menus, tooltips, titles, tables, lists and the small message windows,
also when a text changes later. `tr()` looks the text up in `lang_en.py`: a whole text, a text
with numbers or names in it (templates made from the f-strings), "a known start: some detail",
and line by line. A text without a translation stays as it is. In Bulgarian nothing is swapped.
The texts of a plugin are looked up in its own plugin.json too (`learn()`).
"""
from __future__ import annotations
import re

LANGUAGE = 'bg'
_exact, _templates, _prefixes, _suffixes = {}, [], [], []
_learned = set()  # the texts taken from plugins
CYRILLIC = re.compile('[А-Яа-я]')


def _read(texts):
    """A dictionary as `tr()` uses it: exact texts, templates ({} = a number or a name), known starts and endings."""
    exact, templates, prefixes, suffixes = {}, [], [], []
    for bg, en in texts.items():
        if '{}' in bg:
            parts = [re.escape(p) for p in bg.split('{}')]
            templates.append((re.compile('^' + '(.+?)'.join(parts) + '$', re.S), en))
            continue
        exact[bg] = en
        if bg.endswith((': ', ' · ', ' — ', '№', ':\n')):  # a known start followed by a name, a number or a list
            prefixes.append((bg, en))
        if bg.startswith((' · ', '  · ', ' (')):  # a known ending after a name
            suffixes.append((bg, en))
    for store in (prefixes, suffixes):
        store.sort(key=lambda item: -len(item[0]))
    templates.sort(key=lambda item: -len(item[0].pattern))
    return exact, templates, prefixes, suffixes


def load():
    """The English dictionary of the program."""
    from Interface import lang_en, lang_en_engine, lang_en_extra
    found = _read({**lang_en_engine.TEXTS, **lang_en.TEXTS, **lang_en_extra.TEXTS})
    _exact.clear()
    _exact.update(found[0])
    for store, items in zip((_templates, _prefixes, _suffixes), found[1:]):
        store[:] = items
    _learned.clear()


def learn(plugins):
    """The English that plugins bring in the `translations` of their plugin.json, after the program's own texts."""
    if LANGUAGE != 'en':
        return
    new = {}
    for plugin in plugins:
        for bg, en in plugin.get('translations', {}).get('en', {}).items():
            if bg not in _exact and bg not in _learned:
                new.setdefault(bg, en)
    if new:
        _learned.update(new)
        found = _read(new)
        _exact.update(found[0])
        for store, items in zip((_templates, _prefixes, _suffixes), found[1:]):
            store.extend(items)


def _ways(text):
    """Each way of reading a text that is not in the dictionary as a whole."""
    if '\n' in text:  # lines put together (a name over its path): each line on its own, before any template
        yield '\n'.join(tr(part) for part in text.split('\n'))
    if ' › ' in text:  # a place: archive › folder › …, each part on its own
        yield ' › '.join(tr(part) for part in text.split(' › '))
    for pattern, en in _templates:
        match = pattern.match(text)
        if match:
            out = en
            for value in match.groups():
                out = out.replace('{}', tr(value), 1)
            yield out
    for bg, en in _prefixes:
        if text.startswith(bg):
            yield en + tr(text[len(bg):])
    for bg, en in _suffixes:
        if text.endswith(bg) and len(text) > len(bg):
            yield tr(text[:-len(bg)]) + en
    for joint in ('\n', '\t', ' › ', ' · '):  # pieces put together: each on its own
        if joint in text:
            yield joint.join(tr(part) for part in text.split(joint))
    if text != text.strip():
        yield text.replace(text.strip(), tr(text.strip()))


def tr(text):
    """`text` in the chosen language (unchanged when it has no translation)."""
    if LANGUAGE != 'en' or not isinstance(text, str) or not text or not CYRILLIC.search(text):
        return text
    found = _exact.get(text)
    if found is not None:
        return found
    stripped = text.strip()
    if stripped != text and stripped in _exact:
        return text.replace(stripped, _exact[stripped])
    best = None
    for candidate in _ways(text):
        if not CYRILLIC.search(candidate):
            return candidate  # fully English
        left = len(CYRILLIC.findall(candidate))
        if best is None or left < best[0]:
            best = left, candidate  # the most translated reading, if nothing better turns up
    return best[1] if best else text


def _args(args, positions):
    return tuple(tr(a) if i in positions and isinstance(a, str) else a for i, a in enumerate(args))


def install(language):
    """Swap the Qt classes for translating ones (English only; call before the interface is imported)."""
    global LANGUAGE
    LANGUAGE = language if language in ('bg', 'en') else 'bg'
    if LANGUAGE != 'en':
        return
    load()
    from PySide6 import QtGui, QtWidgets

    def with_text(base, text_methods=('setText',), first_text=True):
        """A subclass whose constructor text and text setters go through tr()."""
        namespace = {}
        def __init__(self, *args, **kwargs):
            if first_text and args and isinstance(args[0], str):
                args = (tr(args[0]),) + args[1:]
            base.__init__(self, *args, **kwargs)
        namespace['__init__'] = __init__
        for name in text_methods:
            original = getattr(base, name)
            namespace[name] = (lambda original: lambda self, value, *rest: original(self, tr(value), *rest))(original)
        return type(base.__name__, (base,), namespace)

    W = QtWidgets
    # Every widget: tooltips, window titles, placeholders.
    original_tip, original_title = W.QWidget.setToolTip, W.QWidget.setWindowTitle
    W.QWidget.setToolTip = lambda self, text: original_tip(self, tr(text))
    W.QWidget.setWindowTitle = lambda self, text: original_title(self, tr(text))
    for cls in (W.QLineEdit, W.QPlainTextEdit, W.QComboBox):
        original = cls.setPlaceholderText
        cls.setPlaceholderText = (lambda original: lambda self, text: original(self, tr(text)))(original)
    replaced = dict(
        QLabel=with_text(W.QLabel), QPushButton=with_text(W.QPushButton), QCheckBox=with_text(W.QCheckBox),
        QRadioButton=with_text(W.QRadioButton), QToolButton=with_text(W.QToolButton, first_text=False),
        QGroupBox=with_text(W.QGroupBox, ('setTitle',)), QMenu=with_text(W.QMenu, ('setTitle',)),
        QLineEdit=with_text(W.QLineEdit, ()), QPlainTextEdit=with_text(W.QPlainTextEdit, (), first_text=False),
        QProgressBar=with_text(W.QProgressBar, ('setFormat',), first_text=False),
        QTreeWidgetItem=None, QTableWidgetItem=with_text(W.QTableWidgetItem, ('setText',)),
        QListWidgetItem=None,
    )
    # Buttons made by Qt itself (dialog buttons) are retitled through QAbstractButton.setText.
    original_button = W.QAbstractButton.setText
    W.QAbstractButton.setText = lambda self, text: original_button(self, tr(text))
    # Menus: actions added by text and submenus by title.
    original_add_action, original_add_menu = W.QMenu.addAction, W.QMenu.addMenu
    def add_action(self, *args, **kwargs):
        if args and isinstance(args[0], str):
            args = (tr(args[0]),) + args[1:]
        elif len(args) > 1 and isinstance(args[1], str):  # (icon, text, …)
            args = (args[0], tr(args[1])) + args[2:]
        return original_add_action(self, *args, **kwargs)
    def add_menu(self, *args, **kwargs):
        if args and isinstance(args[0], str):
            args = (tr(args[0]),) + args[1:]
        return original_add_menu(self, *args, **kwargs)
    W.QMenu.addAction, W.QMenu.addMenu = add_action, add_menu
    original_action_text = QtGui.QAction.setText
    QtGui.QAction.setText = lambda self, text: original_action_text(self, tr(text))
    # Lists, tables and trees.
    for cls, names in ((W.QComboBox, ('addItem', 'insertItem')), (W.QTabWidget, ('addTab', 'insertTab')), (W.QTabBar, ('addTab', 'insertTab'))):
        for name in names:
            original = getattr(cls, name)
            def wrapped(self, *args, original=original, **kwargs):
                return original(self, *tuple(tr(a) if isinstance(a, str) else a for a in args), **kwargs)
            setattr(cls, name, wrapped)
    original_items = W.QComboBox.addItems
    W.QComboBox.addItems = lambda self, texts: original_items(self, [tr(t) for t in texts])
    for cls, name in ((W.QTreeWidget, 'setHeaderLabels'), (W.QTableWidget, 'setHorizontalHeaderLabels'), (W.QTableWidget, 'setVerticalHeaderLabels')):
        original = getattr(cls, name)
        setattr(cls, name, (lambda original: lambda self, labels: original(self, [tr(l) for l in labels]))(original))
    TreeBase, ListBase = W.QTreeWidgetItem, W.QListWidgetItem  # the originals (the module names are swapped below)
    class TreeItem(TreeBase):
        def __init__(self, *args):
            args = tuple([tr(x) for x in a] if isinstance(a, list) and all(isinstance(x, str) for x in a) else a for a in args)
            TreeBase.__init__(self, *args)
        def setText(self, column, text):
            TreeBase.setText(self, column, tr(text))
    class ListItem(ListBase):
        def __init__(self, *args):
            args = tuple(tr(a) if isinstance(a, str) else a for a in args)
            ListBase.__init__(self, *args)
    replaced.update(QTreeWidgetItem=TreeItem, QListWidgetItem=ListItem)
    original_list_add = W.QListWidget.addItem
    W.QListWidget.addItem = lambda self, item: original_list_add(self, tr(item) if isinstance(item, str) else item)
    # Message and input windows.
    box = W.QMessageBox
    for name in ('information', 'warning', 'question', 'critical'):
        original = getattr(box, name)
        setattr(box, name, staticmethod((lambda original: lambda parent, title, text, *rest, **kw: original(parent, tr(title), tr(text), *rest, **kw))(original)))
    original_box_init = box.__init__
    def box_init(self, *args, **kwargs):
        args = tuple(tr(a) if isinstance(a, str) else a for a in args)
        original_box_init(self, *args, **kwargs)
    for name in ('setText', 'setInformativeText'):
        original = getattr(box, name)
        setattr(box, name, (lambda original: lambda self, text: original(self, tr(text)))(original))
    original_box_button = box.addButton
    box.addButton = lambda self, *args: original_box_button(self, *tuple(tr(a) if isinstance(a, str) else a for a in args))
    replaced['QMessageBox'] = type('QMessageBox', (box,), {'__init__': box_init})
    dialog = W.QInputDialog
    original_get_item = dialog.getItem
    def get_item(parent, title, label, items, *rest, **kw):
        """The choices are shown in English, but the code gets back the text it offered."""
        shown = [tr(x) for x in items]
        text, ok = original_get_item(parent, tr(title), tr(label), shown, *rest, **kw)
        return (items[shown.index(text)] if text in shown else text), ok
    dialog.getItem = staticmethod(get_item)
    for name in ('getText', 'getInt', 'getDouble', 'getMultiLineText'):
        original = getattr(dialog, name)
        def wrapped(parent, title, label, *rest, original=original, **kw):
            rest = tuple([tr(x) for x in r] if isinstance(r, list) else r for r in rest)
            return original(parent, tr(title), tr(label), *rest, **kw)
        setattr(dialog, name, staticmethod(wrapped))
    files = W.QFileDialog
    for name in ('getOpenFileName', 'getOpenFileNames', 'getExistingDirectory', 'getSaveFileName'):
        original = getattr(files, name)
        def wrapped(parent=None, caption='', *rest, original=original, **kw):
            return original(parent, tr(caption), *rest, **kw)
        setattr(files, name, staticmethod(wrapped))
    original_row = W.QFormLayout.addRow
    def add_row(self, *args):
        if args and isinstance(args[0], str):
            args = (tr(args[0]),) + args[1:]
        return original_row(self, *args)
    W.QFormLayout.addRow = add_row  # labels the form makes itself
    original_status = W.QStatusBar.showMessage
    W.QStatusBar.showMessage = lambda self, text, *rest: original_status(self, tr(text), *rest)
    # Text painted by hand (chart labels, the picture's messages).
    original_draw = QtGui.QPainter.drawText
    def draw_text(self, *args):
        return original_draw(self, *tuple(tr(a) if isinstance(a, str) else a for a in args))
    QtGui.QPainter.drawText = draw_text
    for name, cls in replaced.items():
        if cls is not None:
            setattr(W, name, cls)


def chosen(preferences):
    """The language to start in: English only when it was chosen in the settings (an old profile
    carries 'en' from the first versions without anyone choosing it)."""
    preferences = preferences or {}
    return 'en' if preferences.get('languageChosen') and preferences.get('languageId') == 'en' else 'bg'
