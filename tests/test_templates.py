import copy
import tempfile
import unittest
from pathlib import Path

from Backend.Archive import archives, formats, structure, templates
from Backend.Foundation.runtime import Settings, Store
from tests.test_custom_archives import isolate

OLD_PRESETS = {
    'frames': {'version': 1, 'preset': 'frames', 'levels': [
        {'field': 'telescope', 'formula': '{telescope}', 'icon': 'telescope', 'columns': ['frames', 'totalExposure', 'size', 'realTelescope']},
        {'field': 'object', 'formula': '{object}', 'icon': 'object', 'columns': ['frames', 'totalExposure', 'size']},
        {'field': 'night', 'formula': 'Наблюдателна нощ {night}', 'icon': 'day', 'columns': ['frames', 'totalExposure', 'size']}],
        'fileFormula': '{filename}', 'fileColumns': ['exposure', 'observed', 'filter', 'size', 'sensor', 'resolution']},
    'stacks': {'version': 1, 'preset': 'stacks', 'levels': [
        {'field': 'telescope', 'formula': '{telescope}', 'icon': 'telescope', 'columns': ['frames', 'totalExposure', 'size', 'realTelescope']},
        {'field': 'object', 'formula': '{object}', 'icon': 'object', 'columns': ['stacks', 'frames', 'totalExposure', 'size']}],
        'fileFormula': '{filename}', 'fileColumns': ['frames', 'totalExposure', 'created', 'filter', 'sensor', 'telescope', 'size', 'resolution']},
    'photos': {'version': 1, 'preset': 'photos', 'levels': [
        {'field': 'object', 'formula': '{object}', 'icon': 'object', 'columns': ['files', 'created']}],
        'fileFormula': '{filename}', 'fileColumns': ['created', 'sourceStackCount', 'telescopes', 'size', 'kind', 'resolution']},
}
EXPECTED = [('frames', 'frames'), ('stacks', 'stacks'), ('photos', 'photos'), ('smart', 'frames'), ('planetary', 'frames'),
            ('photometry', 'frames'), ('spectroscopy', 'frames'), ('mixed', 'frames'), ('documents', 'photos')]


class TemplateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        isolate(self, self.tmp)
        self.store = Store(self.tmp / 'data')
        self.settings = Settings(self.store)

    def test_template_ids_and_types(self):
        self.assertEqual([(k, v['type']) for k, v in templates.TEMPLATES.items()], EXPECTED)
        for template in templates.TEMPLATES.values():
            self.assertTrue(template['name'])
            self.assertTrue(set(template['accepts']) <= set(formats.GROUPS))
            structure.validate(copy.deepcopy(template['structure']), template['type'])
        t = templates.TEMPLATES
        self.assertEqual(t['smart']['accepts'], ['fits', 'jpgpng', 'video'])
        self.assertEqual([x['field'] for x in t['planetary']['structure']['levels']], ['object', 'night', 'kind'])
        self.assertEqual([x['field'] for x in t['photometry']['structure']['levels']], ['object', 'night', 'filter'])
        self.assertEqual([x['field'] for x in t['spectroscopy']['structure']['levels']], ['object', 'night', 'imagetype'])
        self.assertEqual(t['mixed']['accepts'], list(formats.GROUPS))
        self.assertEqual((t['mixed']['structure']['style'], t['mixed']['structure']['levels']), ('type', []))
        self.assertEqual((t['documents']['structure']['style'], t['documents']['structure']['levels']), ('flat', []))
        self.assertTrue(all(v['structure']['style'] == 'tree' for k, v in t.items() if k not in ('mixed', 'documents')))

    def test_old_presets_identical(self):
        for kind, old in OLD_PRESETS.items():
            self.assertEqual(structure.preset(kind), old)
            self.assertNotIn('style', structure.preset(kind))

    def test_preset_is_a_copy(self):
        structure.preset('frames')['levels'].clear()
        self.assertEqual(len(structure.preset('frames')['levels']), 3)
        templates.list_templates(self.settings)[0]['structure']['levels'].clear()
        self.assertEqual(len(templates.TEMPLATES['frames']['structure']['levels']), 3)

    def test_user_template_roundtrip(self):
        archive = dict(type='frames', accepts=['fits'], structure=structure.preset('frames'))
        saved = templates.save_user_template(self.settings, 'Моят шаблон', archive)
        self.assertTrue(saved['id'].startswith('user-'))
        listed = templates.list_templates(self.settings)
        self.assertEqual(len(listed), 10)
        self.assertEqual(listed[-1]['id'], saved['id'])
        self.assertEqual(listed[-1]['accepts'], ['fits'])
        self.assertEqual(Settings(self.store).value['archiveTemplates'][0]['id'], saved['id'])
        templates.delete_user_template(self.settings, saved['id'])
        self.assertEqual(len(templates.list_templates(self.settings)), 9)

    def test_user_template_refusals(self):
        archive = dict(type='frames', accepts=None, structure=structure.preset('frames'))
        for name in ('Кадри', 'кадри', ' КАДРИ ', '', '   ', 'x' * 81):
            with self.assertRaises(ValueError, msg=repr(name)):
                templates.save_user_template(self.settings, name, archive)
        templates.save_user_template(self.settings, 'Нов', archive)
        with self.assertRaises(ValueError):
            templates.save_user_template(self.settings, 'нов', archive)
        with self.assertRaises(ValueError):
            templates.save_user_template(self.settings, 'Друг', dict(archive, accepts=['nope']))
        with self.assertRaises(ValueError):
            templates.save_user_template(self.settings, 'Друг', dict(archive, type='x'))
        with self.assertRaises(ValueError):
            templates.delete_user_template(self.settings, 'frames')

    def test_normalize_fills_accepts_only_for_new_template_archive(self):
        a = archives.normalize(dict(id='n1', template='planetary'))
        self.assertEqual(a['accepts'], templates.TEMPLATES['planetary']['accepts'])
        self.assertEqual(archives.normalize(dict(id='n2', template='planetary', accepts=['fits']))['accepts'], ['fits'])
        self.assertIsNone(archives.normalize(dict(id='n3'))['accepts'])
        self.assertIsNone(archives.normalize(dict(id='frames'))['accepts'])

    def test_normalize_skips_shared_and_plugin_archives(self):
        for extra in (dict(id='shared-1'), dict(id='x', sharedSource={'a': 1}), dict(id='plugin-p'), dict(id='y', ownerPlugin='p')):
            self.assertIsNone(archives.normalize(dict(extra, template='planetary'))['accepts'])

    def test_corrupt_template_list_never_raises(self):
        archive = dict(type='frames', accepts=None, structure=structure.preset('frames'))
        self.settings.value['archiveTemplates'] = 'junk'
        self.assertEqual(len(templates.list_templates(self.settings)), 9)
        self.settings.value['archiveTemplates'] = [5, None, dict(id='user-aa'), dict(id='user-bb', name='Добър')]
        self.assertEqual(len(templates.list_templates(self.settings)), 11)
        templates.save_user_template(self.settings, 'Нов', archive)
        with self.assertRaises(ValueError):
            templates.save_user_template(self.settings, 'добър', archive)
        templates.delete_user_template(self.settings, 'user-aa')
        self.settings.value['archiveTemplates'] = 'junk'
        templates.delete_user_template(self.settings, 'user-zz')
        self.assertEqual(self.settings.value['archiveTemplates'], [])

    def test_template_none_or_empty_is_absent(self):
        from Bridge.Core.service import Service
        service = Service(self.store, plugin_folder=self.tmp / 'Plugins')
        self.addCleanup(service.jobs.pool.shutdown, cancel_futures=True)
        folder = self.tmp / 'arch'
        folder.mkdir()
        base = dict(id='n1', name='Нов', type='frames', storage='folder', path=str(folder))
        for empty in (None, ''):
            with self.subTest(template=empty):
                service.save_settings(dict(archives=[dict(base, template=empty)]))
                saved = self.settings.__class__(self.store).value['archives'][0]
                self.assertNotIn('template', saved)
                self.assertIsNone(saved['accepts'])
        for wrong in (['frames'], {'a': 1}, 5):
            with self.subTest(template=wrong):
                with self.assertRaises(ValueError) as caught:
                    service.save_settings(dict(archives=[dict(base, template=wrong)]))
                self.assertEqual(str(caught.exception), 'Непознат шаблон.')
                with self.assertRaises(ValueError) as caught:
                    archives.normalize(dict(id='n2', template=wrong), strict=True)
                self.assertEqual(str(caught.exception), 'Непознат шаблон.')
        self.assertNotIn('template', archives.normalize(dict(id='n3', template=None)))
        self.assertNotIn('template', archives.normalize(dict(id='n4', template='')))

    def test_invalid_template_in_profile_loads(self):
        import json
        profile = dict(version=1, archives=[
            dict(id='a1', name='A', path='', identity=None, template=1),
            dict(id='a2', name='B', path='', identity=None, template=['x']),
            dict(id='plugin-p-c', name='P', path='', ownerPlugin='p', template=1),
            dict(id='shared-1', name='S', path='', sharedSource={'a': 1}, template=['x']),
            dict(id='a3', name='C', path='', identity=None, template={'a': 1})])
        (self.store.folder / 'profile.json').write_text(json.dumps(profile), encoding='utf-8')
        loaded = Settings(self.store).value['archives']
        self.assertEqual([a['id'] for a in loaded], ['a1', 'a2', 'plugin-p-c', 'shared-1', 'a3'])
        self.assertTrue(all('template' not in a for a in loaded))
        self.assertTrue(all(a['accepts'] is None for a in loaded))

    def test_routes(self):
        from Bridge.Core.service import Service
        service = Service(self.store, plugin_folder=self.tmp / 'Plugins')
        self.addCleanup(service.jobs.pool.shutdown, cancel_futures=True)
        self.assertEqual(len(service.call('archive.templates.list', {})), 9)
        support = service.call('archive.structure.support', dict(accepts=['fits', 'jpgpng'], fields=['filter']))
        self.assertEqual(support, dict(filter=[dict(id='jpgpng', label=formats.GROUPS['jpgpng']['label'])]))
        with self.assertRaises(ValueError):
            service.call('archive.structure.support', dict(accepts='fits', fields=['filter']))
        saved = service.call('archive.templates.save', dict(name='Свой', archive=dict(type='photos', accepts=None, structure=structure.preset('photos'))))
        self.assertEqual(len(service.call('archive.templates.list', {})), 10)
        service.call('archive.templates.delete', dict(id=saved['id']))
        self.assertEqual(len(service.call('archive.templates.list', {})), 9)

    def test_formats_route(self):
        from Bridge.Core.service import Service
        service = Service(self.store, plugin_folder=self.tmp / 'Plugins')
        self.addCleanup(service.jobs.pool.shutdown, cancel_futures=True)
        result = service.call('archive.formats.list', {})
        self.assertEqual([g['id'] for g in result], list(formats.GROUPS))
        self.assertEqual(len(result), 14)
        self.assertEqual(result[0], dict(id='fits', label='FITS'))


if __name__ == '__main__':
    unittest.main()
