import json, pathlib, re, tempfile, unittest
from datetime import date, timedelta
from .support import PLUGIN, Site, controller, mpc

CYRILLIC = re.compile('[А-Яа-я]')
SHOWN = ('label', 'description', 'status', 'actionLabel')


def words(element):
    """What a person reads in a published window, without the text of a report."""
    if isinstance(element, dict):
        for key, value in element.items():
            if isinstance(value, str) and (key in SHOWN or key == 'value' and element.get('type') in ('text', 'metric')):
                yield value
            yield from words(value)
    elif isinstance(element, (list, tuple)):
        for part in element:
            yield from words(part)


class English(unittest.TestCase):
    """The texts of the plugin through the translator of the program, with the English of plugin.json."""
    @classmethod
    def setUpClass(cls):
        try:
            from Interface import translate
            translate.learn
        except (ImportError, AttributeError):
            raise unittest.SkipTest('Тази програма не чете преводите на плъгините.')
        cls.manifest = json.loads((PLUGIN / 'plugin.json').read_text(encoding='utf-8'))
        cls.translate, translate.LANGUAGE = translate, 'en'
        translate.load()
        translate.learn([cls.manifest])

    @classmethod
    def tearDownClass(cls):
        cls.translate.LANGUAGE = 'bg'

    def english(self, texts):
        self.assertEqual([t for t in sorted(set(texts)) if CYRILLIC.search(self.translate.tr(t))], [])

    def test_each_translation_keeps_the_places_for_numbers_and_names(self):
        for bg, en in self.manifest['translations']['en'].items():
            self.assertEqual(bg.count('{}'), en.count('{}'), bg)
            self.assertNotRegex(en.replace('Кадри', '').replace('Отчети', ''), CYRILLIC)  # the two folders keep their names on the disk

    def test_the_manifest(self):
        m = self.manifest
        self.english([m['name'], m['description'], f"{m['name']} {m['version']}", *(c[k] for c in m['contributions'] for k in ('title', 'description'))])

    def test_the_window_through_a_whole_campaign(self):
        with tempfile.TemporaryDirectory() as folder:
            c = controller(folder)
            row = c.state.data['sets'][0]
            c.do_open(dict(element='open-' + row['id']))
            c.am.text = mpc(ABC0001=4, ABC0002=2)
            c.do_done({})
            c.do_report(dict(element='report-' + row['id']))
            c.do_sent(dict(element='sent-' + row['id']))
            c.do_join({})
            texts = [t for document in c.ctx.published for t in words(document)]
            self.english([*texts, *c.ctx.notices, *(title for title, _ in c.ctx.tasks)])
            self.assertGreater(len(set(texts)), 40)

    def test_a_campaign_that_has_not_begun(self):
        with tempfile.TemporaryDirectory() as folder:
            c = controller(folder, Site({}, date.today() + timedelta(days=9), date.today() + timedelta(days=33), live=False))
            self.english(t for document in c.ctx.published for t in words(document))
