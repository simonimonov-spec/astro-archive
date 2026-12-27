"""The look and the judgement on a sky with known faults."""
import math,threading,unittest
import numpy as np
from tests.support import Context,Sky,load
look,engine,verdict,model,learn=map(load,('look','engine','verdict','model','learn'))
FAULTS={5:'trail',8:'cloud',9:'cloud',10:'cloud',13:'blur',16:'trailing'}
class Judged(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx=Context(Sky(24,FAULTS));cls.net=learn.Models(cls.ctx.folder,learn.Path(look.__file__).parent/'model.json').net;cls.frames=engine.Look(cls.ctx,cls.net).run(list(cls.ctx.sky.frames),None,threading.Event(),lambda *a:None)['frames'];cls.options=dict(strict='normal',kinds={})
    def test_each_fault_is_found_and_nothing_else(self):
        said={i:verdict.choose(f,self.options,self.net.cuts)[0] for i,f in enumerate(self.frames)};self.assertEqual({i:k for i,k in said.items() if k},FAULTS)
    def test_neighbours_with_one_finding_are_one_event(self):
        events=verdict.events(self.frames,self.options,self.net.cuts);self.assertEqual([(e['kind'],len(e['ids'])) for e in events],[('trail',1),('cloud',3),('blur',1),('trailing',1)])
    def test_reasons_name_what_changed(self):
        why=lambda i:' '.join(t for t,_ in verdict.why(self.frames[i],FAULTS[i],self.net));self.assertIn('светят',why(8));self.assertIn('Права линия',why(5));self.assertIn('по-широки',why(13));self.assertIn('Кръглостта',why(16))
    def test_quality_falls_with_every_fault(self):
        good=[f['quality'] for i,f in enumerate(self.frames) if i not in FAULTS];self.assertGreater(min(good),75);self.assertTrue(all(self.frames[i]['quality']<min(good) for i in FAULTS))
    def test_each_picture_is_read_once(self):self.assertEqual(self.ctx.reads,24)
    def test_strictness_moves_the_limit(self):
        few,many=(sum(bool(verdict.choose(f,dict(strict=s,kinds={}),self.net.cuts)[0]) for f in self.frames) for s in('sure','doubt'));self.assertLessEqual(few,6);self.assertGreaterEqual(many,6)
    def test_a_kind_that_is_not_wanted_is_not_said(self):self.assertEqual(verdict.choose(self.frames[8],dict(strict='normal',kinds=dict(cloud=False)),self.net.cuts)[0],'')
class Hidden(unittest.TestCase):
    def test_branch_lid_and_a_thick_cloud(self):   # a thick cloud hides all stars too, but the sky under it is bright
        ctx=Context(Sky(16,{3:'thick',6:'branch',11:'lid'}));net=learn.Models(ctx.folder,learn.Path(look.__file__).parent/'model.json').net;frames=engine.Look(ctx,net).run(list(ctx.sky.frames),None,threading.Event(),lambda *a:None)['frames'];said={i:verdict.choose(f,dict(strict='normal',kinds={}),net.cuts)[0] for i,f in enumerate(frames)}
        self.assertEqual({i:k for i,k in said.items() if k},{3:'cloud',6:'blocked',11:'blocked'});self.assertEqual((frames[6]['where'],frames[11]['where']),('горе','целият кадър'))
class Nights(unittest.TestCase):
    def test_a_night_that_is_mostly_cloudy(self):   # the middle of the night is cloud; light is measured against its clearest frames
        cloudy={i:'cloud' for i in range(8,24)};self.assertEqual(said(Sky(24,cloudy)),cloudy)
    def test_the_same_place(self):
        turn=np.eye(3);self.assertTrue(look.still(turn,(640,960)));turn[0,2]=200;self.assertFalse(look.still(turn,(640,960)));self.assertFalse(look.still(None,(640,960)))
class Exposures(unittest.TestCase):
    def test_a_shorter_exposure_is_not_a_cloud(self):   # seen on M 42: 120 s among 300 s frames had stars 57 % fainter
        self.assertEqual(said(Sky(20,{8:'short',9:'short',14:'short'})),{})
class Few(unittest.TestCase):
    def test_a_few_clear_frames_are_clear(self):
        for n in(1,2,3,6):
            with self.subTest(frames=n):self.assertEqual(said(Sky(n)),{})
    def test_a_fault_among_a_few_frames(self):
        for fault in('trail','trailing','blur','cloud'):
            with self.subTest(fault=fault):self.assertEqual(said(Sky(6,{3:fault})),{3:fault})
        self.assertEqual(said(Sky(3,{1:'blur'})),{1:'blur'})
    def test_a_trail_does_not_pass_to_its_neighbours(self):   # two neighbours: their middle would keep half of it
        self.assertEqual(said(Sky(3,{1:'trail'})),{1:'trail'})
def said(sky):
    ctx=Context(sky);net=learn.Models(ctx.folder,learn.Path(look.__file__).parent/'model.json').net;frames=engine.Look(ctx,net).run(list(sky.frames),None,threading.Event(),lambda *a:None)['frames']
    kinds=[verdict.choose(f,dict(strict='normal',kinds={}),net.cuts)[0] for f in frames];return {i:k for i,k in enumerate(kinds) if k}
class Parts(unittest.TestCase):
    def test_neighbours_stand_on_both_sides_and_near_in_time(self):
        class F:
            def __init__(self,when):self.when=when
        g=[F(60*i) for i in range(10)]+[F(90000)];self.assertEqual(engine.neighbours(g,5,4),[3,4,6,7]);self.assertEqual(engine.neighbours(g,0,4),[1,2,3,4]);self.assertEqual(engine.neighbours(g,10,4),[]);self.assertEqual(engine.neighbours(g[:3],1,8),[0,2])
    def test_frames_are_laid_over_one_common_frame(self):
        ctx=Context(Sky(30,{3:'lid'}));report=ctx.inspection('prepare',dict(ids=list(ctx.sky.frames)),None,lambda *a:None);group=[look.Frame(r,n*60.) for n,r in enumerate(report['frames'])];done=[]
        def register(a,b):done.append((a.id,b.id));m=ctx.inspection('register',dict(sourceId=a.id,targetId=b.id))['matrix'];return None if m is None else np.array(m)
        laid=engine.Laid(group,register);worst=0
        for i,j in((0,1),(5,9),(20,2),(25,28),(2,27),(29,0)):
            p=np.array([[50,50,1],[600,900,1],[320,480,1.]]).T;q=laid(i,j)@p;worst=max(worst,np.abs(q[:2]/q[2]-p[:2]-[[.7*(j-i)],[-.5*(j-i)]]).max())   # the sky drifts by .7 and -.5 pixels a frame
        self.assertLess(worst,.3);self.assertLessEqual(len(done),13);self.assertIsNone(laid(3,4))
    def test_the_line_is_found_where_it_is(self):
        r=np.random.default_rng(1);a=r.normal(0,1,(480,270)).astype(np.float32);empty=look.line(a,np.zeros((0,8)),1);y,x=np.mgrid[:480,:270];a+=2*np.exp(-.5*((x*math.cos(1)+y*math.sin(1)-300)/1)**2);found=look.line(a,np.zeros((0,8)),1)
        self.assertLess(empty[0],7);self.assertGreater(found[0],15);self.assertAlmostEqual(found[6][0],math.degrees(1),delta=1.6);self.assertAlmostEqual(found[6][1],300,delta=6)
    def test_a_glowing_edge_is_not_a_trail(self):
        a=np.random.default_rng(1).normal(0,1,(480,270)).astype(np.float32);a[:,255:262]+=3;self.assertLess(look.line(a,np.zeros((0,8)),1)[0],7)
    def test_median_of_few_pictures_with_holes(self):
        v=np.random.default_rng(0).normal(size=(4,30,20));v[0,:5]=np.nan;v[1:,:2]=np.nan;v[:,0]=np.nan
        import warnings
        with warnings.catch_warnings():warnings.simplefilter('ignore');want=np.nanmedian(v,0)
        np.testing.assert_allclose(look.median_of(list(v)),want)
    def test_a_frame_that_cannot_be_read_is_told_and_does_not_stop_the_rest(self):
        ctx=Context(Sky(12));real=ctx.inspection
        def inspection(action,p=None,*a):
            if action=='sample' and p['id']=='f004':raise ValueError('Кадърът е променен.')
            return real(action,p,*a)
        ctx.inspection=inspection;net=learn.Models(ctx.folder,learn.Path(look.__file__).parent/'model.json').net;frames=engine.Look(ctx,net).run(list(ctx.sky.frames),None,threading.Event(),lambda *a:None)['frames']
        self.assertIsNone(frames[4]['p']);self.assertEqual(frames[4]['error'],'Кадърът е променен.');self.assertTrue(all(f['p'] for i,f in enumerate(frames) if i!=4))
    def test_stop(self):
        stop=threading.Event();stop.set()
        with self.assertRaises(InterruptedError):engine.Look(Context(Sky(4)),None).run(['f000','f001','f002'],None,stop,lambda *a:None)
if __name__=='__main__':unittest.main()
