"""processing.siril.auto.v1: start, follow and accept a batch for the host's automation."""
import shutil, tempfile, unittest
from tests.test_controller import FakeContext, FakeEngine, frames, main


class AutomationCapabilityTests(unittest.TestCase):
    def setUp(self):
        FakeEngine.reject = {}; FakeEngine.fail = set(); FakeEngine.links = False
        self.tmp = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.ctx = FakeContext(self.tmp)
        self.controller = main.Controller(self.ctx, engine_factory=FakeEngine); self.controller.register()
        self.ctx.commands['configure'](dict(values=dict(executable='x/siril-cli.exe')))

    def call(self, **p):
        return self.ctx.commands['automation'](p)

    def test_registered_capability(self):
        import json, pathlib
        manifest = json.loads((pathlib.Path(main.__file__).parent / 'plugin.json').read_text(encoding='utf-8'))
        self.assertIn({'id': 'processing.siril.auto.v1', 'command': 'automation'},
                      [{k: c[k] for k in ('id', 'command')} for c in manifest['capabilities']])

    def test_start_status_accept(self):
        self.assertEqual(self.call(operation='status')['state'], 'idle')
        started = self.call(operation='start', ids=frames('A', 3) + frames('B', 2))
        self.assertEqual(started['days'], 2)
        status = self.call(operation='status')
        self.assertEqual((status['state'], sorted(d['night'] for d in status['days'])), ('review', ['A', 'B']))
        accepted = self.call(operation='accept')
        self.assertEqual((len(accepted['accepted']), accepted['problems']), (2, []))
        self.assertEqual(self.call(operation='status')['state'], 'done')
        self.assertEqual(len(self.ctx.imports), 2)

    def test_automation_block_waits_for_review_or_accepts_by_itself(self):
        # Astro Archive Beta 1.3: the plan automation runs the "Siril стакване" block it declares.
        import json, pathlib
        manifest = json.loads((pathlib.Path(main.__file__).parent / 'plugin.json').read_text(encoding='utf-8'))
        block = next(c['block'] for c in manifest['capabilities'] if c['id'] == 'processing.siril.auto.v1')
        self.assertEqual((block['role'], block['settings'][0]['key']), ('stack', 'autoAccept'))
        ticket = self.call(operation='block-start', ids=frames('A', 3), settings=dict(autoAccept=False))['ticket']
        self.assertEqual(self.call(operation='block-status', ticket=ticket)['state'], 'review')
        self.call(operation='accept')  # approved by hand in the Siril tool
        done = self.call(operation='block-status', ticket=ticket)
        self.assertEqual((done['state'], len(done['stacks'])), ('done', 1))
        ticket = self.call(operation='block-start', ids=frames('B', 2), settings=dict(autoAccept=True))['ticket']
        self.assertEqual(self.call(operation='block-status', ticket=ticket)['state'], 'done')
        self.assertEqual(len(self.ctx.imports), 2)

    def test_refuses_while_unfinished_work_waits(self):
        self.call(operation='start', ids=frames('A', 3))
        with self.assertRaises(ValueError):
            self.call(operation='start', ids=frames('C', 3))

    def test_failed_day_is_reported(self):
        FakeEngine.fail = {'part_01', 'A'}
        self.call(operation='start', ids=frames('A', 3))
        self.assertIn(self.call(operation='status')['state'], ('error', 'review'))

    def test_validation(self):
        for ids in ([], 'x', [1]):
            with self.assertRaises(ValueError):
                self.call(operation='start', ids=ids)
        with self.assertRaises(ValueError):
            self.call(operation='unknown')


if __name__ == '__main__':
    unittest.main()
