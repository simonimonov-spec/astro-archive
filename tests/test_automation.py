"""Plan automation: waiting for the night to end, plugin blocks (rating, stacking), history."""
import math
import threading
import unittest

from Backend.Plans.automation import Automation, validate
from tests import test_plans

RATE, STACK = 'example.rate', 'example.stack'


class FakeCapabilities:
    """A plugin with two automation blocks, as plugin.json would describe them."""
    def __init__(self, rate=True, stack=True):
        self.offered = {RATE: rate, STACK: stack}
        self.calls = []
        self.rate_state = 'done'
        self.stack_state = 'review'
        self.started = []

    def blocks(self):
        result = []
        if self.offered[RATE]:
            result.append(dict(id=RATE, name='Оценка', role='rate', note='', pluginName='Пример',
                               settings=[dict(key='dropPercent', label='Махни %', type='number', min=0, max=60, default=10)]))
        if self.offered[STACK]:
            result.append(dict(id=STACK, name='Стакване', role='stack', note='', pluginName='Пример',
                               settings=[dict(key='autoAccept', label='Приеми сам', type='checkbox', default=False)]))
        return result

    def call(self, ident, p):
        self.calls.append((ident, p['operation']))
        op = p['operation']
        if op == 'block-start':
            if ident == RATE:
                self.rated = (p['ids'], p['settings']['dropPercent'], p['nights'])
            else:
                self.started, self.accept = p['ids'], p['settings']['autoAccept']
            return dict(ticket='T-' + ident)
        if op == 'block-cancel':
            return {}
        if ident == RATE:
            if self.rate_state != 'done':
                return dict(state=self.rate_state, message='оценката спря')
            ids, percent, _ = self.rated
            return dict(state='done', exclude=ids[:math.floor(len(ids) * percent / 100)], message='оценени')
        if self.stack_state == 'review' and not self.accept:
            return dict(state='review', message='1 стак чака преглед')
        return dict(state='done', stacks=['stack-1'], message='стакове 1')


class AutomationTests(test_plans.PlanTests):
    def setUp(self):
        super().setUp()
        self.now = 10_000_000_000.0
        self.caps = FakeCapabilities()
        self.automation = Automation(self.plans, self.caps, self.catalog.events, clock=lambda: self.now)
        self.plan = self.plans.save({'name': 'Андромеда', 'targets': ['M31']})['id']

    def enable(self, **extra):
        settings = dict(enabled=True, quietMinutes=30, rate=dict(enabled=True, dropPercent=50), stack=dict(enabled=True, autoAccept=False))
        settings.update(extra)
        result = self.automation.save(self.plan, settings)
        # Treat the existing frames as "new" for the run.
        document, state = self.automation._row(self.plan)
        state['processedUntil'] = 1
        self.automation._write(self.plan, document, state)
        return result

    def state(self):
        return self.automation.get(self.plan)['state']

    def test_validation(self):
        with self.assertRaises(ValueError):
            validate({'rate': {'dropPercent': 90}})

    def test_waits_for_quiet_period(self):
        self.enable()
        self.now = max(r['added'] for r in self.catalog.query({'archive': 'frames'})) + 60
        self.automation.tick()
        self.assertEqual(self.state()['status'], 'waiting')
        self.assertIn('мин.', self.state()['message'])

    def test_full_run_rates_stacks_and_waits_for_review(self):
        self.enable()
        self.automation.tick()   # the rating block starts
        self.assertEqual(self.state()['status'], 'working')
        self.assertEqual(self.caps.rated[1], 50)  # the old "rate 50 %" setting reached the plugin
        self.automation.tick()   # rating done -> excluded frames -> stacking started
        self.assertEqual(self.state()['status'], 'working')
        excluded = [r for r in self.catalog.query({'archive': 'frames'}) if r.get('decision') == 'excluded']
        self.assertEqual(len(excluded), 1)  # floor(3 × 50 %) = 1
        self.assertNotIn(excluded[0]['id'], self.caps.started)
        self.automation.tick()   # stacks ready, not accepted automatically: the run waits in the plugin's tool
        self.assertEqual(self.state()['status'], 'review')
        self.automation.tick()   # still in review: the notice stays
        self.assertEqual(self.state()['status'], 'review')
        self.caps.stack_state = 'done'  # approved in the plugin's tool
        self.automation.tick()   # the run continues to the output and ends
        state = self.state()
        self.assertEqual((state['status'], state['history'][0]['frames'], state['history'][0]['stacks']), ('waiting', 3, 1))

    def test_auto_accept_and_no_rerun_of_processed_frames(self):
        self.enable(stack=dict(enabled=True, autoAccept=True))
        for _ in range(3):
            self.automation.tick()
        state = self.state()
        self.assertEqual((state['status'], state['history'][0]['stacks']), ('waiting', 1))
        self.caps.calls.clear()
        self.automation.tick()
        self.assertEqual([c for c in self.caps.calls if c[1] == 'block-start'], [])

    def test_missing_plugins_skip_their_steps(self):
        self.caps.offered = {RATE: False, STACK: False}
        self.enable()
        self.automation.tick()
        self.assertEqual(self.state()['history'][0]['status'], 'done')
        self.assertIn('не е включен', self.state()['message'])

    def test_failure_is_reported_and_not_retried_until_run_now(self):
        self.enable()
        self.caps.rate_state = 'error'
        self.automation.tick(); self.automation.tick()
        self.assertEqual(self.state()['status'], 'error')
        calls = len(self.caps.calls)
        self.automation.tick()
        self.assertEqual(len(self.caps.calls), calls)
        self.caps.rate_state = 'done'
        self.automation.run_now(self.plan)
        self.assertEqual(self.state()['status'], 'working')

    def test_stop_switches_off(self):
        self.enable()
        self.automation.tick()
        result = self.automation.stop(self.plan)
        self.assertEqual((result['settings']['enabled'], result['state']['status']), (False, 'off'))
        self.assertIn((RATE, 'block-cancel'), self.caps.calls)

    def test_watch_folder_is_shared(self):
        self.automation.save(self.plan, dict(enabled=True, watchFolder=str(self.root / 'nina'), watchKind='nina'))
        watch = [w for w in self.settings.value['watchFolders'] if w['id'] == 'plan-' + self.plan]
        self.assertEqual((len(watch), watch[0]['enabled']), (1, True))
        self.automation.remove(self.plan)
        self.assertFalse([w for w in self.settings.value['watchFolders'] if w['id'] == 'plan-' + self.plan])

    # The plan tests are inherited; skip running them twice.
    test_validation = test_plan_gathers_target_data_and_goals = test_groups_and_manual_items = None
    test_import_into_plan_sets_object = test_export_copies_and_lists_files = test_delete_needs_confirmation_and_keeps_files = None


if __name__ == '__main__':
    unittest.main()
