"""Learning from the user: better only on nights that were not taught, the base stays, a foreign file is only data."""
import json,pathlib,tempfile,threading,unittest
import numpy as np
from tests.support import PLUGIN,load
learn,model,look=load('learn'),load('model'),load('look')
def rows(n,shift,seed,wrong=0.):
    """Frames of three nights where the user's clouds look otherwise than the base model expects (``shift`` in one number)."""
    r=np.random.default_rng(seed);at=look.NAMES.index('sky_near');out={}
    for i in range(n):
        z=r.normal(0,.3,model.INPUTS);cloud=i%2==0
        if cloud:z[at]+=shift
        out[f'k{i}']=dict(truth='cloud' if cloud!=(r.random()<wrong) else 'clear',z=[float(v) for v in z],night=f'n{i%3}',camera='c',at=0.)
    return out
class Learning(unittest.TestCase):
    def setUp(self):self.folder=pathlib.Path(tempfile.mkdtemp());self.models=learn.Models(self.folder,PLUGIN/'model.json');self.lessons=learn.Lessons(self.folder)
    def learned(self):return self.lessons.learn(self.models.net,threading.Event(),lambda *a:None)
    def test_better_model_is_taken_and_can_be_taken_back(self):
        self.lessons.rows=rows(120,-4.,1);new,text=self.learned();self.assertIsNotNone(new,text);self.assertIn('Научен',text);base=self.models.net;self.models.use(new);x=np.array([r['z'] for r in rows(60,-4.,9).values()]);y=np.arange(60)%2==0;self.assertGreater(((self.models.net(x)[:,0]>.5)==y).mean(),((base(x)[:,0]>.5)==y).mean())
        self.assertTrue(learn.Models(self.folder,PLUGIN/'model.json').own);self.models.back();np.testing.assert_allclose(self.models.net(x),base(x));self.assertFalse(self.models.previous)
    def test_noise_teaches_nothing(self):
        self.lessons.rows=rows(120,0.,2,.5);new,text=self.learned();self.assertIsNone(new,text);self.assertIn('Остава сегашният',text)
    def test_the_other_kinds_are_not_spoiled(self):
        self.lessons.rows=rows(120,-4.,3);new,_=self.learned();self.assertIsNotNone(new);x=np.random.default_rng(5).normal(0,.6,(300,model.INPUTS));a,b=self.models.net(x),model.Net(new)(x);self.assertLess(np.abs(a-b)[:,1:].mean(),.08)
    def test_foreign_and_broken_files(self):
        file=self.folder/'x.json'
        for text in('[]','{}','{"format":"frame-inspector-examples","examples":3}'):
            file.write_text(text,encoding='utf-8')
            with self.assertRaises((ValueError,AttributeError)):self.lessons.take(file)
        good=dict(key='a',truth='cloud',z=[None]*model.INPUTS);bad=[dict(good,key='b',truth='x'),dict(good,key='c',z=[1]),dict(good,key='d',z=['1']*model.INPUTS),7,dict(good,key='e',z=[1e30]*model.INPUTS)]
        file.write_text(json.dumps(dict(format='frame-inspector-examples',schema=look.SCHEMA,examples=[good,*bad])),encoding='utf-8');self.assertEqual(self.lessons.take(file),1);self.assertEqual(list(self.lessons.rows),['a'])
    def test_a_damaged_list_is_kept_aside(self):
        (self.folder/'examples.json').write_text('{broken',encoding='utf-8');self.assertEqual(learn.Lessons(self.folder).rows,{});self.assertEqual(len(list(self.folder.glob('examples-*.json'))),1)
if __name__=='__main__':unittest.main()
