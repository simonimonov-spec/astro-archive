import tempfile, unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock
from .support import CONFIG, Site, combined, controller, main, mpc, package, sets, site


def flat(document):
    for e in document:
        yield e
        yield from flat(e.get('children', []))


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def shown(self, c):
        return {e['id']: e for e in flat(main.view.build(c))}

    def rows(self, c):
        return c.state.data['sets']

    def test_from_the_site_to_a_received_report(self):
        c = controller(self.folder)
        first, second = self.rows(c)
        self.assertEqual([r['state'] for r in self.rows(c)], ['ready', 'ready'])
        self.assertEqual(len(list(self.folder.glob('archives/IASC · Кадри/All Bulgaria Asteroid Search Campaign */*/*.fits'))), 8)
        self.assertIn('2 нови комплекта от IASC', c.ctx.notices)
        c.do_open(dict(selected=dict(id=first['id'])))
        self.assertEqual((first['state'], c.am.log[0], c.am.log[-1]), ('work', ('start', 'PS1', False), 'prepare'))
        with self.assertRaisesRegex(ValueError, 'Още няма измервания'):
            c.do_done({})
        c.am.text = mpc(ABC0001=4)
        with self.assertRaisesRegex(ValueError, 'има измервания'):
            c.do_open(dict(selected=dict(id=second['id'])))
        with self.assertRaisesRegex(ValueError, 'ABC0001'):
            c.do_nothing({})
        c.do_done({})
        self.assertEqual((first['state'], second['state'], c.am.log.count('reset')), ('done', 'work', 1))  # the next one opened by itself
        self.assertEqual(c.am.text, '')
        file, = self.folder.glob('archives/IASC · Отчети/*/ps1-1_XY37_p11.txt')
        self.assertEqual(file.read_text(encoding='utf-8').strip(), mpc(ABC0001=4))
        ident = first['id']
        self.assertEqual(self.shown(c)['line-' + ident]['value'], 'ps1-1_XY37_p11 · 1 обект, 4 измервания · не е изпратен')
        self.assertEqual(c.do_copy(dict(element='copy-' + ident)), dict(uiActions=[dict(type='copy', text=mpc(ABC0001=4))]))
        c.do_sent(dict(element='sent-' + ident))
        c.client.offered['ps1-1_XY37_p11'] = (b'', True)
        c.do_check({})
        self.assertTrue(first['received'])
        self.assertIn('IASC го е получил', self.shown(c)['line-' + ident]['value'])
        self.assertIn('IASC получи 1 отчет', c.ctx.notices)
        self.assertNotIn('sent-' + ident, self.shown(c))

    def test_a_set_without_moving_objects(self):
        c = controller(self.folder)
        c.do_open(dict(selected=dict(id=self.rows(c)[0]['id'])))
        c.am.text = mpc(xxx0000=1)
        (c.am.out / 'Astrometrica.log').write_text("23:44:01 - Gaia DR1: 1151 Records read (24.2' x 24.2')\n")
        c.do_nothing({})
        text = c.text(self.rows(c)[0])
        self.assertIn('"No moving objects detected"', text)
        self.assertNotIn('xxx0000', text)

    def test_measurements_survive_a_closed_astrometrica(self):
        c = controller(self.folder)
        row = self.rows(c)[0]
        c.do_open(dict(selected=dict(id=row['id'])))
        c.am.text, c.am.open, c.measured = mpc(ABC0001=2), False, 2
        self.assertIn('2 измервания са запазени', self.shown(c)['state']['value'])
        c.do_open(dict(element='again-' + row['id']))
        self.assertIn(('start', 'PS1', True), c.am.log)
        self.assertEqual(c.am.text, mpc(ABC0001=2))

    def test_a_failure_while_opening_is_told(self):
        c = controller(self.folder)
        with mock.patch.object(type(c.am), 'prepare', side_effect=ValueError('Звездите не съвпаднаха.')), self.assertRaises(ValueError):
            c.do_open(dict(selected=dict(id=self.rows(c)[0]['id'])))
        self.assertEqual((c.busy, self.rows(c)[0]['state']), (set(), 'work'))  # the frames are open, the user can go on by hand
        self.assertEqual(self.shown(c)['problem']['value'], 'Звездите не съвпаднаха.')
        c.am.text = mpc(ABC0001=1)
        c.do_open(dict(element='again-' + self.rows(c)[0]['id']))
        self.assertIn('● Отворен в Astrometrica', self.shown(c)['state']['value'])
        self.assertEqual((c.am.text, self.rows(c)[0]['half']), (mpc(ABC0001=1), False))

    def test_without_a_sign_in_nothing_is_fetched(self):
        c = controller(self.folder, Site({'a_XY1_p00': (package(), False)}, signed=False))
        self.assertEqual(self.rows(c), [])
        self.assertIn('login', self.shown(c))
        self.assertEqual(c.state.data['joined'][0]['team'], '5')  # the public list of teams is enough for this

    def test_an_expired_sign_in_is_told(self):
        c = controller(self.folder)
        with mock.patch.object(Site, 'team', side_effect=site.LoginRequired('')):
            c.do_check({})
        self.assertEqual(self.shown(c)['unsigned']['value'], 'Входът е изтекъл.')
        self.assertEqual(len(self.rows(c)), 2)

    def test_a_campaign_that_has_not_begun(self):
        begin = date.today() + timedelta(days=9)
        client = Site({'a_XY1_p00': (package(), False)}, begin, begin + timedelta(days=24), live=False)
        c = controller(self.folder, client)
        self.assertEqual((self.shown(c)['rest']['label'], self.shown(c)['rest']['value']), ('До началото', '9 дни'))
        client.live, client.start = True, date.today()
        c.state.data['joined'][0]['start'] = date.today().isoformat()
        c.do_check({})
        self.assertEqual([r['state'] for r in self.rows(c)], ['ready'])

    def test_a_wrong_team_is_told_at_once(self):
        c = controller(self.folder, joined=False)
        c._known()
        with self.assertRaisesRegex(ValueError, 'Непознат'):
            c.do_joined(dict(values=dict(team='Непознат'), selected=dict(id='known-' + c.state.data['known'][0]['key'])))
        with self.assertRaisesRegex(ValueError, 'Списъкът се обнови'):
            c.do_joined(dict(values=dict(team='Star Team'), selected=dict(id='known-0')))
        self.assertEqual(c.state.data['joined'], [])

    def finish(self, how):
        c = controller(self.folder)
        c.options['after'] = how
        c.state.data['joined'][0]['end'] = (date.today() - timedelta(days=3)).isoformat()
        with mock.patch.object(Site, 'campaign', side_effect=OSError('HTTP Error 404: Not Found')):  # the site may drop it after the end
            c.do_check({})
        return c, list(self.folder.glob('archives/IASC · Кадри/*/*'))

    def test_a_prolonged_campaign_is_not_closed_by_its_old_date(self):
        c = controller(self.folder)
        c.current()['end'] = (date.today() - timedelta(days=5)).isoformat()
        c.do_check({})
        self.assertEqual((c.current()['end'], c.current()['closed']), (c.client.end.isoformat(), ''))
        self.assertTrue(c.kept(c.current()))

    def test_after_a_campaign_the_frames_are_compressed_and_open_again(self):
        c, left = self.finish('pack')
        self.assertEqual(sorted(p.name for p in left), ['ps1-1_XY37_p11.zip', 'ps1-2_XY40_p00.zip'])
        self.assertEqual(c.state.data['joined'][0]['closed'], 'pack')
        c.do_open(dict(selected=dict(id=self.rows(c)[0]['id'])))
        self.assertEqual(len(c.am.log[1]), 4)

    def test_frames_are_deleted_only_after_a_yes(self):
        c, left = self.finish('delete')
        self.assertEqual(sorted(p.name for p in left), ['ps1-1_XY37_p11', 'ps1-2_XY40_p00'])
        self.assertIn('remove-ask', self.shown(c))
        with mock.patch.object(sets, 'recycle') as gone:
            c.do_remove({})
        self.assertEqual([call.args[0].name for call in gone.call_args_list], ['ps1-1_XY37_p11', 'ps1-2_XY40_p00'])
        self.assertNotIn('remove-ask', self.shown(c))

    def test_kept_frames_stay(self):
        c, left = self.finish('keep')
        self.assertEqual((len(left), c.state.data['joined'][0]['closed']), (2, 'keep'))

    def test_it_goes_on_after_a_restart(self):
        c = controller(self.folder)
        c.do_open(dict(selected=dict(id=self.rows(c)[0]['id'])))
        self.rows(c)[1]['state'] = 'loading'
        c._keep_session()
        c.state.save()
        again = main.Controller(c.ctx)
        self.assertEqual([r['state'] for r in self.rows(again)], ['work', 'new'])
        self.assertEqual((again.am.kind, again.signed(), again.current()['teamName']), ('PS1', True, 'Star Team'))
        self.assertNotIn(b'ApplicationCookie', again.sealed.read_bytes())

    def test_settings_from_the_site_keep_the_folders_of_this_computer(self):
        c = controller(self.folder)
        offered = CONFIG.replace(b'B. Measurer', b'New Measurer')
        self.assertEqual(combined(offered.replace(b'C:\\x', b'D:\\other'), CONFIG), offered)
        self.assertEqual(combined(offered.replace(b'OutDir=', b'Lost='), CONFIG), CONFIG)
        (c.folder / 'Settings').mkdir(exist_ok=True)
        (c.folder / 'Settings/PS1.cfg').write_bytes(offered)
        self.assertEqual(c.config('PS1'), offered)
        self.assertEqual(c.config('PS2'), b'')

    def test_a_task_cancelled_before_its_turn_blocks_nothing(self):
        c = controller(self.folder)
        with mock.patch.object(c.ctx, 'task', return_value=dict(taskId='1')):
            c.do_check({})
        self.assertEqual(c.busy, set())
        c.do_check({})

    def test_a_set_that_is_still_loading_does_not_open(self):
        c = controller(self.folder)
        self.rows(c)[0]['state'] = 'loading'
        with self.assertRaisesRegex(ValueError, 'още се тегли'):
            c.do_open(dict(selected=dict(id=self.rows(c)[0]['id'])))
        self.assertEqual(c.am.log, [])

    def test_many_sets_fit_in_the_window(self):
        c = controller(self.folder, Site({f'ps1-{n}_XY{n}': (b'', True) for n in range(90)}))
        document = list(flat(main.view.build(c)))
        self.assertLess(len(document), 200)
        self.assertEqual(len({e['id'] for e in document}), len(document))
