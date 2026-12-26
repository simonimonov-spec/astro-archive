import pathlib,tempfile,unittest
from tests.support import load
engine=load('engine')

def lines(cfa=False,**values):return engine.align_plan(engine.settings(values),cfa)[0]
def stack(count=20,groups=False,**values):return engine.stack_plan(engine.settings(values),'x',count,groups)

class SettingsTests(unittest.TestCase):
    def test_defaults_are_valid_and_new_values_accepted(self):
        o=engine.settings(dict(split='size',chunkSize=250,aiFilter=True,aiPercent=15,sReject='p'));self.assertEqual((o['chunkSize'],o['aiPercent'],o['sReject'],o['reject']),(250,15,'p','auto'))
    def test_wrong_values_are_refused(self):
        for bad in (dict(chunkSize=5),dict(chunkSize=2.5),dict(chunkSize='100'),dict(chunkSize=True),dict(aiPercent=91),dict(aiFilter=1),dict(reject='x'),dict(groups=1),dict(feather=-1),
                    dict(dark='a"b'),dict(pattern='a\nb'),dict(drizzle=True,registration=False)):
            with self.assertRaises(ValueError,msg=bad):engine.settings(bad)
    def test_settings_of_older_versions(self):
        self.assertEqual(engine.migrate(dict(mosaic=False,rejection=False,chunkSize=0,parallel=3,scope=[1])),dict(framing='current',reject='none',split='none',parallel=3))
        self.assertEqual(engine.migrate(dict(mosaic=True,rejection=True,chunkSize=200)),dict(framing='max',split='size',chunkSize=200))
        now=engine.settings(dict(split='count',groups=4));self.assertEqual(engine.migrate(now),now)
    def test_processors_and_memory_are_divided(self):
        budget=engine.allocation(dict(parallel=3,cpu=engine.DEFAULTS['cpu'],memory=.6),9);self.assertEqual(sum(b['cpu'] for b in budget),engine.DEFAULTS['cpu']);self.assertAlmostEqual(sum(b['memory'] for b in budget),.6);self.assertEqual(len(engine.allocation(dict(parallel=3),1)),1)

class CommandTests(unittest.TestCase):
    def test_method_follows_the_number_of_images(self):
        for count,letter in ((2,'n'),(6,'p'),(7,'w'),(50,'w'),(51,'g')):self.assertEqual(stack(count).split()[3],letter,count)
    def test_each_method_gets_its_own_numbers(self):
        self.assertIn('rej p 0.25 0.15',stack(reject='p',percentLow=.25,percentHigh=.15));self.assertIn('rej g 0.3 0.05',stack(reject='g'));self.assertIn('rej l 2.5 3',stack(reject='l',sigmaLow=2.5))
        self.assertIn('rej n -norm',stack(reject='none'));self.assertNotIn('rejmap',stack(reject='none'));self.assertIn('-rejmap',stack())
    def test_frames(self):
        self.assertEqual(lines(cfa=True)[1],'convert light -out=.. -debayer');self.assertNotIn('-debayer',' '.join(lines()))
        self.assertIn('-framing=min',lines(framing='min')[-1]);self.assertNotIn('-maximize',stack(framing='min'));self.assertIn('-maximize',stack());self.assertIn('-filter-included',lines()[-1])
        self.assertTrue(any(l=='calibrate light -dark=master-dark -cfa -debayer' for l in lines(cfa=True,dark='d.fit')));self.assertIn('-drizzle',lines(cfa=True,drizzle=True)[-1]);self.assertNotIn('-debayer',' '.join(lines(cfa=True,drizzle=True)))
    def test_stacks_have_their_own_plan(self):
        o=engine.as_stacks(dict(drizzle=True,background=True,dark='d.fit',reject='s',normalize='mul',overlap=True,feather=30));plan=engine.align_plan(o)[0]
        self.assertFalse(any(w in ' '.join(plan) for w in ('-debayer','calibrate','seqsubsky','-drizzle')));self.assertTrue(any(l.startswith('register ') for l in plan))
        merged=engine.stack_plan(o,'r_light',3,groups=True);self.assertIn(' rej n -norm=addscale ',merged);self.assertTrue(merged.endswith('-overlap_norm -feather=30 -weight=nbstack'))
        self.assertNotIn('feather',engine.stack_plan(engine.as_frames(dict(overlap=True,feather=30)),'r_light',30))
    def test_what_a_change_repeats(self):
        base=engine.settings({});self.assertNotEqual(engine.align_key(base),engine.align_key(engine.settings(dict(framing='min'))));other=engine.settings(dict(sigmaLow=2.))
        self.assertEqual(engine.align_key(base),engine.align_key(other));self.assertNotEqual(engine.stack_key(base,20),engine.stack_key(other,20));self.assertEqual(engine.stack_key(base,4),engine.stack_key(other,4))

class FailureTests(unittest.TestCase):
    def test_memory_is_said_in_plain_words(self):
        found=engine.failure(1,['Total: 0 failed, 2 registered.','Apply registration: not enough memory to do this operation (689.0 MiB required per thread, 620.0 MiB considered available)','Transformation aborted.',"Setting CWD to 'x'"])
        self.assertIsInstance(engine.failure(1,['FindStar: not enough memory to do this operation (205.0\xa0MiB required per image, 154.0\xa0MiB considered available)']),engine.NotEnoughMemory)
        self.assertIsInstance(found,engine.NotEnoughMemory);self.assertIn('689.0 MiB',str(found));self.assertIn('620.0 MiB',str(found))
    def test_the_line_that_names_the_failure(self):
        self.assertIn('Could not load x',str(engine.failure(1,['Total: 0 failed','Could not load x','Setting CWD','Script execution failed.'])));self.assertIn('(3)',str(engine.failure(3,[])))

class FileTests(unittest.TestCase):
    def folder(self,**files):
        folder=pathlib.Path(tempfile.mkdtemp())
        for name,text in files.items():(folder/(name+'_.seq')).write_text(text,encoding='utf-8')
        return folder
    def test_measurements_by_number(self):
        r='R1 3.5 4.1 0.88 0 0.02 250 H 0.866 -0.5 10 0.5 0.866 -4 0 0 1';folder=self.folder(light=f"S 'light_' 1 3 3 5 -1 5 0 0 0\nI 1 1\nI 2 1\nI 4 0\n{r}\nR1 0 0 0 0 0 0 H 0 0 0 0 0 0 0 0 0\n{r}\n")
        rows=engine.registration(folder,'light');self.assertEqual(sorted(rows),[1,2,4]);self.assertEqual((rows[1]['fwhm'],rows[1]['stars'],rows[2]),(3.5,250,{}));self.assertAlmostEqual(rows[4]['rotation'],30,places=1);self.assertEqual(engine.registration(folder,'none'),{})
    def test_used_frames(self):
        folder=self.folder(r_light="S 'r_light_' 1 2 2 5 -1 5 0 0 0\nI 1 1\nI 3 1\n",light="S 'light_' 1 3 3 5 -1 5 0 0 0\nI 1 1\nI 2 1\nI 3 1\n");self.assertEqual(engine.included(folder,'r_light',3),[1,3])
        with self.assertRaises(ValueError):engine.included(folder,'r_light',4)
    def test_space_falls_with_groups(self):
        o=dict(parallel=2);whole=engine.space(2160,3840,True,16e6,[1000],o);parted=engine.space(2160,3840,True,16e6,[50]*20,o);self.assertLess(parted[1],whole[1]/5);self.assertGreater(parted[0],parted[1])
        self.assertAlmostEqual(engine.turned(2160,3840)*12/1e6,216,places=0)

if __name__=='__main__':unittest.main()
