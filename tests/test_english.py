"""Every text of the plugin through the translator of the program, with the English of plugin.json."""
import ast, itertools, json, re, unittest
from tests.support import ROOT, NAME
from Interface import translate

FOLDER = ROOT / 'Plugins' / NAME
CYRILLIC = re.compile('[А-Яа-я]')


def texts(node):
    """Each text in the code, with 7 for what is filled in later; no comments and no comparisons."""
    if isinstance(node, ast.Compare) or isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
        return
    if isinstance(node, ast.JoinedStr):
        yield ''.join(p.value if isinstance(p, ast.Constant) else '7' for p in node.values)
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node.value
    for child in ast.iter_child_nodes(node):
        if not (isinstance(node, ast.JoinedStr) and isinstance(child, ast.Constant)):
            yield from texts(child)


class English(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = json.loads((FOLDER / 'plugin.json').read_text(encoding='utf-8'))
        translate.LANGUAGE = 'en'
        translate.load()
        translate.learn([cls.manifest])

    @classmethod
    def tearDownClass(cls):
        translate.LANGUAGE = 'bg'

    def english(self, found):
        self.assertEqual([t for t in sorted(set(found)) if CYRILLIC.search(translate.tr(t))], [])

    def test_the_places_for_numbers_and_names_are_kept(self):
        for bg, en in self.manifest['translations']['en'].items():
            self.assertEqual(bg.count('{}'), en.count('{}'), bg)
            self.assertNotRegex(en, CYRILLIC)

    def test_the_manifest(self):
        m = self.manifest
        self.english([m['name'], f'{m["name"]} {m["version"]}', m['description'], *(c[k] for c in m['contributions'] for k in ('title', 'description'))])

    def test_the_code(self):
        found = [t for file in FOLDER.glob('*.py') for t in texts(ast.parse(file.read_text(encoding='utf-8')))]
        self.assertGreater(sum(bool(CYRILLIC.search(t)) for t in found), 50)
        self.english(t for t in found if t != 'ключ')  # looked for in a message, never shown

    def test_the_library(self):
        found = []
        for file in (FOLDER / 'rust/src').glob('*.rs'):
            if file.name != 'tests.rs':
                for line in file.read_text(encoding='utf-8').partition('#[cfg(test)]')[0].splitlines():
                    found += [re.sub(r'\{\w*\}', '7', t) for t in re.findall(r'"([^"]*)"', line.partition('//')[0]) if CYRILLIC.search(t)]
        self.assertGreater(len(found), 30)
        self.english(found)

    def test_the_program(self):
        source = (ROOT / 'Backend/Archive/foreign.py').read_text(encoding='utf-8')
        self.english([*(t for t in texts(ast.parse(source)) if not t.endswith('MB7')), 'Кадри от другия компютър · 7 от 9 MB · 12 MB/s', 'Изтеглени: 3 · вече ги има: 2 · неуспешни: 1', 'Архивът е на друг компютър и е само за четене.', 'Изпрати копие',
                      'Споделяне на избраните от теб архиви с допуснати компютри и добавяне на техните архиви тук', 'Архив: 12 файла, 13 MB · последно 90 MB/s', 'Домашна мрежа · 192.168.1.5'])


if __name__ == '__main__':
    unittest.main()
