# Beta 1.3 UI
"""Automation as a scheme of blocks: validation, templates, branches, answers and outputs. Temp folders only."""
import unittest
from pathlib import Path

from Backend.Plans import flow
from Backend.Plans.automation import Automation
from tests import test_plans
from tests.test_automation import RATE, STACK, FakeCapabilities


class FlowValidationTests(unittest.TestCase):
    def test_one_input_and_known_ports(self):
        with self.assertRaises(ValueError):
            flow.validate(flow.chain(('import', {}), ('use', {})))
        scheme = flow.chain(('import', {}), ('if', {}))
        scheme['links'].append({'from': 'b2', 'port': 'out', 'to': 'b1'})
        with self.assertRaises(ValueError):
            flow.validate(scheme)  # "if" has only yes / no

    def test_exposure_filter_needs_a_number(self):
        with self.assertRaises(ValueError):
            flow.clean_settings('filter', dict(field='exposureMin', value='abc'))
        self.assertEqual(flow.clean_settings('filter', dict(field='exposureMin', value='30,5'))['value'], '30.5')

    def test_templates_and_old_settings(self):
        stacking = flow.template('stacking')
        self.assertEqual(flow.start(stacking)['settings']['source'], 'telescope')
        self.assertEqual([l['port'] for l in stacking['links'] if l['from'] == 'b6'], ['yes', 'no'])
        self.assertEqual(flow.template('iasc')['blocks'][1]['type'], 'tool')
        older = flow.validate(dict(blocks=[dict(id='b1', type='import'), dict(id='b2', type='program', settings=dict(program='p1'))], links=[]))
        self.assertEqual((older['blocks'][1]['type'], older['blocks'][1]['settings']), ('tool', dict(tool='program', program='p1')))
        old = flow.from_legacy(dict(watchFolder='C:/capture', quietMinutes=30, rate=dict(enabled=False), stack=dict(enabled=True)))
        self.assertEqual([b['type'] for b in old['blocks']], ['import', 'wait', 'plugin', 'output'])
        self.assertEqual(old['blocks'][2]['settings']['block'], 'role:stack')  # the core names no plugin
        saved = flow.validate(flow.chain(('import', {}), ('ai', dict(dropPercent=20))))  # a scheme saved before
        self.assertEqual(saved['blocks'][1]['settings'], dict(block='role:rate', values=dict(dropPercent=20)))


class FlowRunTests(test_plans.PlanTests):
    def setUp(self):
        super().setUp()
        self.now = 10_000_000_000.0
        self.caps = FakeCapabilities(rate=False, stack=False)
        self.automation = Automation(self.plans, self.caps, self.catalog.events, clock=lambda: self.now)
        self.plan = self.plans.save({'name': 'Андромеда', 'targets': ['M31']})['id']

    def run_scheme(self, *steps, links=None):
        scheme = flow.chain(*steps)
        if links is not None:
            scheme['links'] = links
        self.automation.save(self.plan, dict(enabled=True, flow=scheme))
        document, state = self.automation._row(self.plan)
        state['processedUntil'] = 1  # the existing frames count as new
        self.automation._write(self.plan, document, state)
        self.automation.tick()
        return self.automation.get(self.plan)['state']

    def test_if_takes_the_no_branch_and_filter_narrows(self):
        links = [{'from': 'b1', 'port': 'out', 'to': 'b2'}, {'from': 'b2', 'port': 'out', 'to': 'b3'},
                 {'from': 'b3', 'port': 'yes', 'to': 'b4'}, {'from': 'b3', 'port': 'no', 'to': 'b5'}]
        state = self.run_scheme(('import', {}), ('filter', dict(field='filter', value='Ha')), ('if', dict(kind='count', value=3)),
                                ('output', {}, 'да'), ('output', {}, 'не'), links=links)
        self.assertEqual(state['history'][0]['excluded'], 1)  # the OIII frame left the run
        names = [g['name'] for g in self.plans.groups(self.plan)]
        self.assertIn('Резултати · не', names)
        self.assertNotIn('Резултати · да', names)

    def test_confirm_waits_for_the_answer(self):
        links = [{'from': 'b1', 'port': 'out', 'to': 'b2'}, {'from': 'b2', 'port': 'yes', 'to': 'b3'}]
        state = self.run_scheme(('import', {}), ('confirm', dict(text='Продължи?')), ('output', {}), links=links)
        self.assertEqual((state['status'], state['message']), ('confirm', 'Продължи?'))
        self.automation.tick()
        self.assertEqual(self.automation.get(self.plan)['state']['status'], 'confirm')  # no answer, no change
        result = self.automation.answer(self.plan, True)['state']
        self.assertEqual((result['status'], result['ready']), ('waiting', True))
        group = next(g for g in self.plans.groups(self.plan) if g['name'] == 'Резултати')
        self.assertEqual(self.plans.files(self.plan, group['id'])['total'], 3)
        self.automation.seen(self.plan)
        self.assertNotIn('ready', self.automation.get(self.plan)['state'])

    def test_new_work_waits_for_start(self):
        scheme = flow.chain(('import', {}), ('output', {}))
        self.automation.save(self.plan, dict(enabled=True, askStart=True, flow=scheme))
        document, state = self.automation._row(self.plan)
        state['processedUntil'] = 1
        self.automation._write(self.plan, document, state)
        self.automation.tick()
        self.assertEqual(self.automation.get(self.plan)['state']['status'], 'confirm')
        self.assertEqual(self.automation.answer(self.plan, False)['state']['status'], 'waiting')
        self.automation.tick()  # declined: not asked again until newer files arrive
        self.assertEqual(self.automation.get(self.plan)['state']['message'], 'Отложено до нови файлове.')
        self.automation.run_now(self.plan)  # "Run now" starts it anyway
        self.assertEqual(self.automation.get(self.plan)['state']['history'][0]['status'], 'done')

    def test_output_to_a_folder_copies_results(self):
        target = Path(self.temp.name) / 'out'
        state = self.run_scheme(('import', {}), ('output', dict(target='folder', folder=str(target))))
        self.assertEqual(state['history'][0]['status'], 'done')
        self.assertEqual(len([p for p in target.rglob('*.fits')]), 3)

    def test_missing_plugin_blocks_are_skipped_and_named(self):
        state = self.run_scheme(('import', {}), ('plugin', dict(block=RATE), 'Оценка'), ('plugin', dict(block='role:stack')))
        self.assertIn('Оценка', state['message'])
        self.assertEqual(state['message'].count('не е включен'), 2)

    def test_telescope_options_reach_the_importer(self):
        scheme = flow.chain(('import', dict(source='telescope', telescope=dict(brand='ZWO', model='Seestar S50', fitsOnly=True, deleteAfter=True))))
        self.automation.save(self.plan, dict(enabled=True, flow=scheme))
        # The drive label has only the model, not the brand.
        self.assertEqual(self.automation.on_source(dict(label='Seestar S50 (E:)', path='E:/')), dict(preset='frames', clean=True))
        self.assertIsNone(self.automation.on_source(dict(label='Dwarf 3', path='F:/')))

    def test_use_takes_the_whole_group_on_run_now(self):
        group = self.plans.save_group(self.plan, dict(name='Материали', kind='manual'))
        orion = self.catalog.search.search({'object': 'M42'})['rows'][0]  # an old file, added before the automation
        self.plans.add_items(self.plan, [dict(source='files', id=orion['id'])], group['id'])
        scheme = flow.chain(('use', dict(group=group['id'], category='')), ('output', {}))
        self.automation.save(self.plan, dict(enabled=True, flow=scheme))  # starts counting new files from now
        self.automation.tick()
        self.assertEqual(self.automation.get(self.plan)['state']['status'], 'waiting')  # nothing new by itself
        state = self.automation.run_now(self.plan)['state']
        self.assertEqual((state['history'][0]['status'], state['history'][0]['frames']), ('done', 1))

    # The plan tests are inherited; skip running them twice.
    test_validation = test_plan_gathers_target_data_and_goals = test_groups_and_manual_items = None
    test_import_into_plan_sets_object = test_export_copies_and_lists_files = test_delete_needs_confirmation_and_keeps_files = None


if __name__ == '__main__':
    unittest.main()
