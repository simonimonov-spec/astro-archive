"""inspector.quality.v1 as Siril and the automation of the plans use it."""
import json,time,unittest
from unittest import mock
from tests.support import PLUGIN,load
from tests.test_controller import Case,FAULTS
quality=load('quality')
class Api(Case):
    def call(self,operation,**p):return self.ctx.commands['quality_api'](dict(p,operation=operation))
    def until(self,operation,ticket,end):
        for _ in range(600):
            s=self.call(operation,ticket=ticket)
            if s['state']!='running':return s
            time.sleep(.1)
        self.fail('Не приключи.')
    def test_index_by_ticket(self):
        self.assertTrue(self.call('available')['ok']);ids=list(self.ctx.sky.frames);ticket=self.call('score-start',ids=ids)['ticket'];self.assertEqual(self.until('score-status',ticket,'')['state'],'completed');scores=self.call('score-result',ticket=ticket)['scores'];self.assertEqual(set(scores),set(ids));bad={f'f{i:03d}' for i in FAULTS};self.assertGreater(min(v for i,v in scores.items() if i not in bad),max(scores[i] for i in bad))
        self.assertEqual(self.ctx.decisions,{});self.assertIsNone(self.ctx.annotated);self.assertNotIn('events',self.shown())   # the window and the choice stay as they were
        with self.assertRaises(ValueError):self.call('score-result',ticket=ticket)   # given once
    def test_block_leaves_out_the_worst_of_the_night(self):
        ids=list(self.ctx.sky.frames);ticket=self.call('block-start',ids=ids,settings=dict(dropPercent=30),nights=dict.fromkeys(ids,'н'))['ticket'];done=self.until('block-status',ticket,'');self.assertEqual((done['state'],set(done['exclude'])),('done',{f'f{i:03d}' for i in FAULTS}))
    def test_block_with_zero(self):t=self.call('block-start',ids=['f001'],settings=dict(dropPercent=0));self.assertEqual(self.call('block-status',ticket=t['ticket'])['exclude'],[])
    def test_one_at_a_time_and_stop(self):
        class Slow:
            def __init__(self,*a):pass
            def run(self,ids,report,cancel,progress):
                while not cancel.is_set():time.sleep(.01)
                raise InterruptedError('Огледът е спрян.')
        ids=list(self.ctx.sky.frames)
        with mock.patch.object(quality,'Look',Slow):
            ticket=self.call('score-start',ids=ids)['ticket'];self.assertEqual(self.call('score-status',ticket=ticket)['state'],'running')
            with self.assertRaises(ValueError):self.call('score-start',ids=ids)
            with self.assertRaises(ValueError):self.press('options',element='w-cloud',values={'w-cloud':False})
            self.call('score-cancel',ticket=ticket);self.ctx.wait()
        self.assertEqual(self.call('score-status',ticket=ticket)['state'],'cancelled');self.call('score-start',ids=ids);self.ctx.wait()   # and free again
    def test_bad_requests(self):
        for op,p in(('score-start',dict(ids=[])),('score-start',dict(ids='f001')),('block-start',dict(ids=['f001'],settings=dict(dropPercent=80))),('score-status',dict(ticket='x')),('other',{})):
            with self.assertRaises(ValueError,msg=op):self.call(op,**p)
class Worst(unittest.TestCase):
    def test_by_night(self):self.assertEqual(sorted(quality.worst(dict(a=1,b=2,c=3,d=4,e=None,x=9,y=8),dict(a=1,b=1,c=1,d=1,e=1,x=2,y=2),50)),['a','b','y'])
class Manifest(unittest.TestCase):
    def test_commands_and_permissions(self):
        m=json.loads((PLUGIN/'plugin.json').read_text(encoding='utf-8'));self.assertEqual(m['capabilities'][0]['command'],'quality_api')
        from Core.plugins.manager import PERMISSIONS
        self.assertLessEqual(set(m['permissions']),PERMISSIONS)
if __name__=='__main__':unittest.main()
