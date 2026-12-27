"""The window as a person uses it: look, go through, exclude, return, teach."""
import copy,json,unittest
from tests.support import Context,Sky,load
main,verdict,learn=load('main'),load('verdict'),load('learn')
FAULTS={5:'trail',8:'cloud',9:'cloud',10:'cloud',13:'blur',16:'trailing'}

def fields(elements):
    """Each element by its id, also those inside groups."""
    out={}
    for e in elements:out[e['id']]=e;out.update(fields(e.get('children') or []))
    return out
KEPT={}
class Once(load('engine').Look):
    """The look over one sky is done in earnest once; the other tests take the same answer."""
    def run(self,ids,report,cancel,progress):
        key=(tuple(ids),self.near,self.night)
        if key not in KEPT:KEPT[key]=super().run(ids,report,cancel,progress)
        out=copy.deepcopy(KEPT[key])
        for f in out['frames']:f['decision']=self.ctx.decisions.get(f['id'])
        return out
main.Look=load('quality').Look=Once;SKY=Sky(20,FAULTS)
class Case(unittest.TestCase):
    saved={}
    def setUp(self):
        self.ctx=Context(SKY);self.ctx.saved=dict(self.saved);self.close=main.setup(self.ctx);self.addCleanup(self.close)
    def press(self,command,**p):return self.ctx.commands[command](p)
    def field(self,name,value):return self.press('options',element=name,values={name:value})
    def shown(self,place='inspect'):return fields(self.ctx.documents[place])
    def look(self):self.press('prepare',context=dict(ids=list(self.ctx.sky.frames)));self.press('start');self.ctx.wait()
    def event(self,kind):return next(i for i in self.shown()['events']['items'] if i['label'].startswith(verdict.NAME[kind]))

class Window(Case):
    def test_before_the_first_look(self):
        s=self.shown();self.assertTrue(s['go']['disabled']);self.assertNotIn('events',s);self.assertIn('Избери кадри',s['source']['value'])
    def test_a_look_fills_the_window(self):
        self.look();s=self.shown();self.assertEqual({k:s['sum-'+k]['value'] for k in('good','cloud','trail','blur','trailing','blocked')},dict(good=14,cloud=3,trail=1,blur=1,trailing=1,blocked=0))
        self.assertEqual(len(s['events']['items']),4);self.assertTrue(s['film']['value'].startswith('data:image/png;base64,'));self.assertEqual(sum(len(q['points']) for q in s['night-chart']['series']),21);self.assertFalse(self.ctx.decisions)
    def test_see_an_event_and_go_on(self):
        self.look();self.press('event',selected=dict(id=self.event('cloud')['id']));self.assertIn('Облак',self.shown()['film']['label']);name=self.shown()['film']['label'];self.press('next');self.assertNotEqual(name,self.shown()['film']['label']);self.press('back');self.assertEqual(name,self.shown()['film']['label'])
    def test_ends_of_the_night(self):
        self.look()
        for _ in range(25):self.press('back')
        s=self.shown();self.assertTrue(s['back']['disabled']);self.assertFalse(s['next']['disabled'])
    def test_one_frame_chosen_in_the_archive_is_shown(self):self.look();self.press('prepare',context=dict(ids=['f013']));self.assertIn('f013',self.shown()['film']['label'])
    def test_the_last_look_is_kept(self):
        self.look();again=Context(self.ctx.sky,self.ctx.folder);close=main.setup(again);self.addCleanup(close);again.commands['prepare'](dict(context=dict(ids=[])));self.assertEqual(len(fields(again.documents['inspect'])['events']['items']),4)
    def test_too_few_frames(self):
        self.press('prepare',context=dict(ids=['f001','f002']));self.assertIn('поне 3',self.shown()['problem']['value'])
        with self.assertRaises(ValueError):self.press('start')
    def test_open(self):self.look();self.press('open');self.assertTrue(self.ctx.said[-1].startswith('show f'))

class Decisions(Case):
    def test_nothing_is_excluded_without_the_user(self):self.look();self.assertEqual(self.ctx.decisions,{})
    def test_exclude_and_return(self):
        self.look();self.press('event',selected=dict(id=self.event('trail')['id']));self.press('exclude');self.assertEqual(self.ctx.decisions,{'f005':'excluded'});self.assertIn('restore',self.shown());self.press('exclude');self.assertEqual(self.ctx.decisions,{'f005':None});self.assertNotIn('restore',self.shown())
    def test_a_whole_event_and_all_back(self):
        self.look();self.ctx.decisions['f009']='approved';self.press('event',selected=dict(id=self.event('cloud')['id']));self.press('exclude-event');self.assertEqual(self.ctx.decisions,{f'f{i:03d}':'excluded' for i in(8,9,10)})
        self.press('restore');self.assertEqual(self.ctx.decisions,{'f008':None,'f009':'approved','f010':None})   # as it stood before
    def test_the_list_of_excluded_outlives_the_program(self):
        self.look();self.press('event',selected=dict(id=self.event('trail')['id']));self.press('exclude');again=Context(self.ctx.sky,self.ctx.folder);again.decisions=self.ctx.decisions;close=main.setup(again);self.addCleanup(close);again.commands['restore']({});self.assertEqual(again.decisions,{'f005':None})
    def test_warnings_in_the_report(self):
        self.look();said={r['id']:r['warnings'][0]['type'] for r in self.ctx.annotated if r['warnings']};self.assertEqual(said,{'f005':'satellite','f008':'cloud','f009':'cloud','f010':'cloud','f013':'focus','f016':'elongation'});self.assertTrue(all(r['quality'] is not None for r in self.ctx.annotated))
    def test_no_warnings_when_not_wanted(self):self.field('chart',False);self.look();self.assertIsNone(self.ctx.annotated)
class Alone(Case):
    saved=dict(after='exclude')
    def test_the_sure_ones_are_excluded_by_the_option(self):
        self.look();gone={i for i,d in self.ctx.decisions.items() if d=='excluded'};self.assertTrue(gone);self.assertLessEqual(gone,{f'f{i:03d}' for i in FAULTS});self.press('restore');self.assertFalse(any(self.ctx.decisions.values()))

class Teaching(Case):
    def test_leave_teaches_that_it_is_clear(self):
        self.look();self.press('event',selected=dict(id=self.event('blur')['id']));self.press('leave');rows=json.loads((self.ctx.folder/'examples.json').read_text(encoding='utf-8'))['examples'];self.assertEqual([r['truth'] for r in rows],['clear']);self.assertFalse(self.ctx.decisions)
        self.assertNotIn('f013',json.dumps(rows));self.assertNotIn('M 45',json.dumps(rows))   # no names in what is taken elsewhere
    def test_remember_what_it_is(self):self.look();self.press('remember',values=dict(truth='blocked'));self.assertIn('blocked',(self.ctx.folder/'examples.json').read_text(encoding='utf-8'));self.assertIn('закрито небе 1',self.shown('options')['known']['value'])
    def test_nothing_is_kept_when_not_wanted(self):self.field('keep',False);self.look();self.press('exclude');self.press('leave') if 'leave' in self.shown() else None;self.assertFalse((self.ctx.folder/'examples.json').exists())
    def test_learning_waits_for_enough(self):
        self.assertTrue(self.shown('options')['learn']['disabled'])
        with self.assertRaises(ValueError):self.press('learn')
    def test_give_and_take(self):
        self.look();self.press('remember',values=dict(truth='cloud'));self.press('give');other=Context(self.ctx.sky);close=main.setup(other);self.addCleanup(close);place=other.folder/'Примери';place.mkdir();source=next((self.ctx.folder/'Примери').glob('*.json'));(place/'a.json').write_bytes(source.read_bytes());self.assertIn('1 нови',other.commands['take']({})['message']);self.assertIn('0 нови',other.commands['take']({})['message'])

class Options(Case):
    def test_saved_and_cleaned(self):
        self.field('w-cloud',False);self.field('o-strict','own');self.field('own-blur',75);self.field('night','6');o=self.ctx.saved;self.assertEqual((o['kinds']['cloud'],o['strict'],o['own']['blur'],o['night']),(False,'own',75,'6'))
        self.assertEqual(main.clean(dict(strict='x',near='9',own=dict(blur=5,trail=70),kinds=dict(cloud='no'),other=1)),dict(main.DEFAULTS,own=dict(main.DEFAULTS['own'],trail=70)));self.assertEqual(main.clean([]),main.DEFAULTS)
    def test_a_stricter_look_needs_no_new_one(self):self.look();reads=self.ctx.reads;self.field('w-strict','sure');self.assertEqual(self.ctx.reads,reads)
if __name__=='__main__':unittest.main()
