"""Plan automation: waiting for the night to end, AI rating, Siril stacking, history."""
import threading
import unittest

from Backend.Plans.automation import AI, SIRIL, Automation, validate, worst
from tests import test_plans


class FakeCapabilities:
    def __init__(self, ai=True, siril=True):
        self.available = {AI: ai, SIRIL: siril}
        self.calls = []
        self.ai_state = 'completed'
        self.siril_state = 'review'
        self.started = []

    def has(self, ident):
        return self.available[ident]

    def call(self, ident, p):
        self.calls.append((ident, p['operation']))
        op = p['operation']
        if ident == AI:
            if op == 'score-start':
                self.scored = p['ids']
                return dict(ticket='T')
            if op == 'score-status':
                return dict(state=self.ai_state, fraction=.5, message='')
            if op == 'score-result':
                return dict(scores={i: float(n) for n, i in enumerate(self.scored)})
            return {}
        if op == 'start':
            self.started = p['ids']
            return dict(started=True, days=1)
        if op == 'status':
            return dict(state=self.siril_state, days=[dict(id='d', night='n', state=self.siril_state, problem='', accepted='stack-1' if self.siril_state == 'done' else None)])
        if op == 'accept':
            self.siril_state = 'done'
            return dict(accepted=['stack-1'], problems=[])
        raise AssertionError(op)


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

    def test_validation_and_worst(self):
        with self.assertRaises(ValueError):
            validate({'rate': {'dropPercent': 90}})
        self.assertEqual(worst({'a': 1.0, 'b': 2.0, 'c': None, 'd': 5.0}, {'a': 'x', 'b': 'x', 'c': 'x', 'd': 'y'}, 50), ['a'])

    def test_waits_for_quiet_period(self):
        self.enable()
        self.now = max(r['added'] for r in self.catalog.query({'archive': 'frames'})) + 60
        self.automation.tick()
        self.assertEqual(self.state()['status'], 'waiting')
        self.assertIn('мин.', self.state()['message'])

    def test_full_run_rates_stacks_and_waits_for_review(self):
        self.enable()
        self.automation.tick()   # starts the AI rating
        self.assertEqual(self.state()['status'], 'rating')
        document, state = self.automation._row(self.plan)
        state['run']['nights'] = {i: 'one night' for i in state['run']['ids']}  # three frames of one night
        self.automation._write(self.plan, document, state)
        self.automation.tick()   # rating done -> excluded frames -> Siril started
        self.assertEqual(self.state()['status'], 'stacking')
        excluded = [r for r in self.catalog.query({'archive': 'frames'}) if r.get('decision') == 'excluded']
        self.assertEqual(len(excluded), 1)  # floor(3 × 50 %) = 1
        self.assertNotIn(excluded[0]['id'], self.caps.started)
        self.automation.tick()   # stacks ready, not accepted automatically: the run waits at the Siril block
        self.assertEqual(self.state()['status'], 'review')
        self.automation.tick()   # still in review: the notice stays
        self.assertEqual(self.state()['status'], 'review')
        self.caps.siril_state = 'done'  # approved in Preparation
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
        self.assertEqual([c for c in self.caps.calls if c[1] in ('score-start', 'start')], [])

    def test_missing_plugins_skip_their_steps(self):
        self.caps.available = {AI: False, SIRIL: False}
        self.enable()
        self.automation.tick()
        self.assertEqual(self.state()['history'][0]['status'], 'done')
        self.assertIn('Siril', self.state()['message'])

    def test_failure_is_reported_and_not_retried_until_run_now(self):
        self.enable()
        self.caps.ai_state = 'failed'
        self.automation.tick(); self.automation.tick()
        self.assertEqual(self.state()['status'], 'error')
        calls = len(self.caps.calls)
        self.automation.tick()
        self.assertEqual(len(self.caps.calls), calls)
        self.caps.ai_state = 'completed'
        self.automation.run_now(self.plan)
        self.assertEqual(self.state()['status'], 'rating')

    def test_stop_switches_off(self):
        self.enable()
        self.automation.tick()
        result = self.automation.stop(self.plan)
        self.assertEqual((result['settings']['enabled'], result['state']['status']), (False, 'off'))
        self.assertIn((AI, 'score-cancel'), self.caps.calls)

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
