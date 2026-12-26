import json,os,pathlib,tempfile,unittest
from tests.support import load
parts=load('parts');engine=load('engine')

def split(count,**values):return [len(g) for g in parts.split(list(range(count)),engine.settings(values))]
def workspace(count=0):
    folder=pathlib.Path(tempfile.mkdtemp());(folder/'source').mkdir();sources=[]
    for n in range(1,count+1):
        name=f'input_{n+40:06d}.fit';(folder/'source'/name).write_bytes(str(n).encode());sources.append(dict(id='id'+str(n),number=n+40,name=name))
    return folder,sources
def write(folder,*names):
    folder.mkdir(parents=True,exist_ok=True)
    for name in names:(folder/name).write_bytes(name.encode())

class SplitTests(unittest.TestCase):
    def test_by_size(self):
        self.assertEqual(split(1000,split='size',chunkSize=300),[250]*4);self.assertEqual(split(80,split='size',chunkSize=100),[80]);self.assertEqual(split(21,split='size',chunkSize=10),[7,7,7])
    def test_by_count(self):
        self.assertEqual(split(20,split='count',groups=3),[7,7,6]);self.assertEqual(split(12,split='count',groups=8),[6,6]);self.assertEqual(split(3,split='count',groups=8),[3])
    def test_none_and_order(self):
        self.assertEqual(split(80),[80]);self.assertEqual(parts.split(list('abcdefghijkl'),engine.settings(dict(split='count',groups=2)))[1],list('ghijkl'))

class FolderTests(unittest.TestCase):
    def test_place_numbers_from_one(self):
        folder,sources=workspace(3);members=parts.place(folder,'part_02',sources[1:]);self.assertEqual(members,[dict(id='id2',number=1,name='input_000001.fit'),dict(id='id3',number=2,name='input_000002.fit')])
        self.assertEqual((folder/'part_02/source/input_000002.fit').read_bytes(),b'3');self.assertEqual(len(list((folder/'source').iterdir())),1)
    def test_reset_only_our_folders(self):
        folder,_=workspace();write(folder/'part_01','r_light_00001.fit');parts.reset(folder/'part_01');self.assertEqual([p.name for p in (folder/'part_01').iterdir()],['source'])
        for refused in (folder,folder/'source'):
            with self.assertRaises(ValueError):parts.reset(refused)
            with self.assertRaises(ValueError):parts.clean(refused)
    def test_clean_keeps_the_stack_the_log_and_the_aligned(self):
        folder,_=workspace();part=folder/'part_01'
        def fill():
            write(part,'light_00001.fit','r_light_00001.fit','r_light_00002.fit','light_.seq','r_light_.seq','result.fit','result_low+high_rejmap.fit','siril.log','commands.ssf','master-dark.fit','siril-worker.ini');write(part/'source','input_000001.fit');write(part/'cache','x')
        small=['commands.ssf','light_.seq','r_light_.seq','result.fit','result_low+high_rejmap.fit','siril.log'];fill();parts.clean(part,'r_light');self.assertEqual(sorted(p.name for p in part.iterdir()),sorted(small+['r_light_00001.fit','r_light_00002.fit']))
        parts.clean(part);self.assertEqual(sorted(p.name for p in part.iterdir()),small);fill();parts.clean(part,'light');self.assertTrue((part/'source').is_dir());self.assertTrue((part/'light_00001.fit').is_file());self.assertFalse((part/'r_light_00001.fit').exists())
    def test_masters(self):
        folder,_=workspace();write(folder,'master-flat.fit');write(folder/'part_01');parts.copy_masters(folder,folder/'part_01');self.assertTrue((folder/'part_01/master-flat.fit').is_file())
    def test_merge_takes_only_the_named_groups(self):
        folder,_=workspace();write(folder/'merge/source','part_09.fit')
        for name in ('part_01','part_02','part_03'):write(folder/name,'result.fit')
        parts.prepare_merge(folder,['part_01','part_03']);self.assertEqual(sorted(p.name for p in (folder/'merge/source').iterdir()),['part_01.fit','part_03.fit'])
        with self.assertRaises(ValueError):parts.prepare_merge(folder,['part_04'])
    def test_attempt_keeps_a_result_that_a_group_still_needs(self):
        folder,_=workspace();write(folder/'part_01','result.fit','result_low+high_rejmap.fit','siril.log','commands.ssf')
        kept=parts.keep_attempt(folder,1,['part_01'],[dict(id='a')],True);self.assertEqual(kept,dict(relative='attempt_01/result.fit',map='attempt_01/rejmap.fit'));self.assertTrue((folder/'part_01/result.fit').is_file())
        self.assertEqual(json.loads((folder/'attempt_01/frames.json').read_text()),[dict(id='a')]);self.assertIn('# part_01',(folder/'attempt_01/commands.txt').read_text())
        parts.keep_attempt(folder,2,['part_01'],[],False);self.assertFalse((folder/'part_01/result.fit').exists());write(folder/'merge','result.fit')
        self.assertEqual(parts.keep_attempt(folder,3,['part_01','merge'],[],False)['map'],'');self.assertFalse((folder/'merge').exists())
    def test_links_are_removed_and_their_targets_stay(self):
        folder,sources=workspace(2);parts.place(folder,'part_01',sources);part=folder/'part_01'
        try:os.symlink(part/'source/input_000001.fit',part/'light_00001.fit')
        except OSError:self.skipTest('Symlinks are not allowed on this machine.')
        self.assertEqual(parts.remove_links(folder),1);self.assertTrue((part/'source/input_000001.fit').is_file());os.symlink(part/'source/input_000001.fit',part/'light_00001.fit');parts.reset(part);self.assertEqual([p.name for p in part.iterdir()],['source'])

if __name__=='__main__':unittest.main()
