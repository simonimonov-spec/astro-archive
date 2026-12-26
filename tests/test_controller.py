"""End-to-end controller tests with a fake host and a fake Siril (no real Siril needed)."""
import json,os,pathlib,re,shutil,tempfile,threading,time,unittest,uuid
from tests.support import load
main=load('main')

def flat(items):
    for item in items:
        yield item
        yield from flat(item.get('children',[]))

class FakeEngine:
    """Leaves the files that Siril leaves: the copies as "light", the aligned "r_light", the sequences and the stack."""
    reject={}      # folder name -> set of local numbers Siril "drops"
    fail=set()     # folder names that fail
    links=False    # create a symlink like Siril's convert
    need=0.        # share of the memory below which Siril refuses
    ran=[]         # (folder name, commands) of every run
    def __init__(self):self.process=None
    def stop(self):pass
    def run(self,executable,folder,commands,cancel,log,status,progress):
        folder=pathlib.Path(folder);status('green','работи');FakeEngine.ran.append((folder.name,commands))
        if folder.name in FakeEngine.fail:raise RuntimeError('Siril приключи с грешка (1).')
        if float(next(c for c in commands if c.startswith('setmem ')).split()[1])<FakeEngine.need:raise main.NotEnoughMemory('Паметта не стига')
        stack=next(c for c in commands if c.startswith('stack '));sequence=stack.split()[1]
        if any(c.startswith('convert ') for c in commands):
            count=len(list((folder/'source').iterdir()));drop=FakeEngine.reject.get(folder.name,set())
            for name in {'light',sequence}:
                gone=drop if name==sequence else set()
                lines=[f"S '{name}_' 1 {count} {count-len(gone)} 5 -1 5 0 0 0"]+[f'I {n} {0 if n in gone else 1}' for n in range(1,count+1)]
                lines+=[f'R1 {3+n/100} {3+n/90} 0.9 0 0.02 200 H 1 0 0 0 1 0 0 0 1' for n in range(1,count+1)]
                (folder/(name+'_.seq')).write_text('\n'.join(lines),encoding='utf-8')
                for n in range(1,count+1):(folder/f'{name}_{n:05d}.fit').write_bytes(b'A')
            if FakeEngine.links:os.symlink(next((folder/'source').iterdir()),folder/'light_00099.fit')
        elif not (folder/(sequence+'_.seq')).is_file():raise RuntimeError('няма подравнени кадри')
        (folder/'result.fit').write_bytes(stack.encode());(folder/'siril.log').write_text('log');(folder/'commands.ssf').write_text('\n'.join(commands))
        if '-rejmap' in stack:(folder/'result_low+high_rejmap.fit').write_bytes(b'M')
        log('log: Pixel rejection in channel #1: 0.25% - 0.50%');progress(100,100,'');log('done '+folder.name)

class FakeContext:
    def __init__(self,root,ai=None,archives=(dict(id='a1',name='Стакове',path='x'),)):
        self.root=pathlib.Path(root);self.commands={};self.published={};self.imports=[];self.discarded=[];self.ai=ai;self.saved={};self.stacks=list(archives);self.kind={};self.decision={};self.size=(10,10);self.sizes={};self.inside={}
        (self.root/'storage').mkdir(exist_ok=True);(self.root/'work').mkdir(exist_ok=True)
    def storage(self):return str(self.root/'storage')
    def settings(self):return self.saved
    def save_settings(self,values):self.saved=json.loads(json.dumps(values))
    def command(self,name,handler):self.commands[name]=handler
    def publish(self,ident,elements):
        json.dumps(elements);names=[x['id'] for x in flat(elements)];assert len(names)==len(set(names)),'повторен '+str({n for n in names if names.count(n)>1});self.published[ident]=elements
    def task(self,title,work,section=None):
        try:work(threading.Event(),lambda *a:None)
        except InterruptedError:pass
        except RuntimeError as error:self.task_error=str(error)
        return dict(taskId='t')
    def capability(self,ident,p):
        if self.ai is None:raise ValueError('Няма включен плъгин за функцията.')
        op=p['operation']
        if op=='available':return dict(ok=True)
        if op=='score-start':self.scored=p['ids'];return dict(ticket='T')
        if op=='score-status':return dict(state='completed',fraction=1,message='')
        if op=='score-result':
            if self.ai=='broken':raise ValueError('AI грешка')
            return dict(scores={i:float(n) for n,i in enumerate(self.scored)})
    def processing(self,action,p=None,cancel=None,progress=None):
        p=p or {}
        if action=='archives':return dict(archives=self.stacks)
        if action=='describe':return dict(rows=[dict(id=i,kind=self.kind.get(i,'frame'),telescope='T',object='M31',night=i.split('-')[0],filter='L',width=self.sizes.get(i,self.size)[0],height=self.sizes.get(i,self.size)[1],size=100,exposure=10.,frames=self.inside.get(i,1),
            name=i+'.fit',observed='2026-01-01T00:00:%02d'%(int(i.split('-')[1])%60) if i.split('-')[1].isdigit() else '',cfa=False,decision=self.decision.get(i,'')) for i in p['ids']])
        if action=='begin':
            ident=uuid.uuid4().hex;folder=self.root/'work'/ident;(folder/'source').mkdir(parents=True);(folder/'session.json').write_text('{}');return dict(session=ident,folder=str(folder))
        if action=='stage':
            folder=self.root/'work'/p['session'];sources=[]
            for n,i in enumerate(p['ids'],1):
                name=f'input_{n:06d}_{i}.fit';(folder/'source'/name).write_bytes(i.encode());sources.append(dict(id=i,number=n,name=name,meta=dict(headers={})))
            return dict(session=p['session'],folder=str(folder),sources=sources)
        if action=='discard' and p['session'] in getattr(self,'locked',set()):raise OSError('Файлът е заключен.')
        if action=='discard' and any(x.is_symlink() for x in (self.root/'work'/p['session']).rglob('*')):raise ValueError('Работната папка съдържа връзка и е запазена за проверка.')
        if action=='discard':self.discarded.append(p['session']);shutil.rmtree(self.root/'work'/p['session'],ignore_errors=True);return dict(removed=True)
        if action in ('preview','measure','import') and not (self.root/'work'/p['session']/p['relative']).is_file():raise FileNotFoundError(p['relative'])
        if action=='preview':return dict(image='data:image/png;base64,AA',levels=[[0,1]])
        if action=='measure':return dict(width=10,height=10,side=p['side'],stars=50,fwhm=3.2,roundness=.9,background=.02,noise=.001,snr=200.,pixelScale=3.7,against=[.5]*len(p['others']))
        if action=='import':
            if not self.stacks:raise ValueError('Няма архив за стакове.')
            self.imports.append(p);return dict(id='stack-'+str(len(self.imports)),archiveId='a1',archiveName='Стакове',relativePath='T/M31/'+p['name']+'.fit')
        raise AssertionError(action)

def frames(night,count):return [f'{night}-{n}' for n in range(count)]

class Case(unittest.TestCase):
    def setUp(self):
        FakeEngine.reject={};FakeEngine.fail=set();FakeEngine.links=False;FakeEngine.need=0.;FakeEngine.ran=[]
        self.tmp=tempfile.mkdtemp();self.addCleanup(shutil.rmtree,self.tmp,ignore_errors=True)
    def make(self,ai=None,**extra):
        ctx=FakeContext(self.tmp,ai,**extra);c=main.Controller(ctx,engine_factory=FakeEngine);c.register();return ctx,c
    def run_cmd(self,ctx,name,**p):return ctx.commands[name](p)
    def found(self,ctx,ident):return next((x for x in flat(ctx.published['automatic-stacking']) if x['id']==ident),None)
    def start(self,ctx,ids,**values):
        self.run_cmd(ctx,'prepare',context=dict(ids=ids))
        self.run_cmd(ctx,'start',values=dict(executable='x/siril-cli.exe',**values))
    def days(self,c):return {g['night']:g for g in c.state['groups']}
    def pick(self,c,row):c.state['selected']=row['id']
    def folders(self):return [name for name,_ in FakeEngine.ran]

GROUPS=dict(split='size',chunkSize=10)

class WorkTests(Case):
    def test_prepare_shows_settings_and_checks(self):
        ctx,c=self.make();self.run_cmd(ctx,'prepare',context=dict(ids=frames('A',3)))
        self.assertIsNotNone(self.found(ctx,'start'));self.assertIsNone(self.found(ctx,'days'));self.assertEqual(self.found(ctx,'check-space')['tone'],'success')
    def test_start_ends_with_a_measured_attempt(self):
        ctx,c=self.make();self.start(ctx,frames('A',3));day=self.days(c)['A'];result=day['results'][0]
        self.assertEqual((day['state'],day['shown'],result['metrics']['fwhm'],result['rejected']),('review',1,3.2,.75))
        self.assertEqual((result['relative'],result['map']),('attempt_01/result.fit','attempt_01/rejmap.fit'));self.assertTrue((pathlib.Path(day['folder'])/result['relative']).is_file())
        for ident in ('accept','attempts','frames-chart','m-fwhm'):self.assertIsNotNone(self.found(ctx,ident),ident)
    def test_day_split_into_groups_and_put_together(self):
        ctx,c=self.make();self.start(ctx,frames('A',25),parallel=2,**GROUPS);day=self.days(c)['A']
        self.assertEqual((len(day['parts']),day['merge'],day['state'],day['results'][0]['groups']),(3,'done','review',3));self.assertEqual(self.folders()[-1],'merge')
        self.assertFalse((pathlib.Path(day['folder'])/'merge').exists());self.assertEqual((day['parts'][0]['info']['metrics']['snr'],day['results'][0]['rejected']),(100.,1.5))
    def test_groups_are_neighbours_in_time(self):
        ctx,c=self.make();self.start(ctx,list(reversed(frames('A',20))),split='count',groups=2)
        self.assertEqual(self.days(c)['A']['parts'][0]['ids'],frames('A',10))
    def test_frames_and_stacks_have_their_own_settings(self):
        ctx,c=self.make();self.start(ctx,frames('A',30),reject='s',sigmaLow=2.5,sReject='p',sPercentLow=.3,sNormalize='mul',overlap=True,feather=40,**GROUPS)
        stack={name:next(l for l in commands if l.startswith('stack ')) for name,commands in FakeEngine.ran}
        self.assertIn('rej s 2.5 3 -norm=addscale',stack['part_01']);self.assertNotIn('-feather',stack['part_01']);self.assertNotIn('nbstack',stack['part_01'])
        self.assertIn('rej p 0.3 0.1 -norm=mul ',stack['merge']);self.assertIn('-overlap_norm -feather=40 -weight=nbstack',stack['merge'])
    def test_accept_imports_used_frames_with_name_and_report(self):
        FakeEngine.reject={'part_02':{1}};ctx,c=self.make();self.start(ctx,frames('A',25),**GROUPS);day=self.days(c)['A'];lost=day['parts'][1]['ids'][0]
        answer=self.run_cmd(ctx,'accept');sent=ctx.imports[0];self.assertEqual(len(sent['usedIds']),24);self.assertNotIn(lost,sent['usedIds'])
        self.assertEqual((sent['name'],sent['archive'],sent['settings']['parts'],sent['report']['left']),('M31_A_T_24x10s_L','',3,1));self.assertIn('stack ',sent['report']['commands'])
        self.assertEqual(day['state'],'approved');self.assertIn('M31_A_T_24x10s_L.fit',answer['message']);self.assertEqual(len(ctx.discarded),1)
        kept=c.history.read('stack-1');self.assertEqual((len(kept['table']),sum(f['used'] for f in kept['table'])),(25,24))
    def test_dropping_a_group_excludes_its_frames(self):
        FakeEngine.reject={'merge':{2}};ctx,c=self.make();self.start(ctx,frames('A',30),**GROUPS);self.assertEqual(len(self.days(c)['A']['results'][0]['usedIds']),20)
    def test_the_last_step_gets_all_the_memory(self):
        ctx,c=self.make();self.start(ctx,frames('A',20),parallel=2,cpu=4,memory=.8,**GROUPS);self.assertEqual([[l for l in commands if l.startswith('set')][2:] for _,commands in FakeEngine.ran],[['setcpu 2','setmem 0.4']]*2+[['setcpu 4','setmem 0.8']])
    def test_too_little_memory_for_several_goes_one_by_one(self):
        FakeEngine.need=.5;ctx,c=self.make();self.start(ctx,frames('A',30),parallel=3,cpu=6,memory=.9,**GROUPS);self.assertEqual(self.days(c)['A']['state'],'review');self.assertEqual(self.folders()[-4:][-1],'merge')
        FakeEngine.need=.95;ctx,c=self.make();self.run_cmd(ctx,'abandon');self.run_cmd(ctx,'abandon');self.start(ctx,frames('A',30),parallel=3,cpu=6,memory=.9,**GROUPS);self.assertEqual(self.days(c)['A']['state'],'error');self.assertIn('Паметта',self.days(c)['A']['problem'])
    def test_error_in_one_group_and_retry(self):
        FakeEngine.fail={'part_02'};ctx,c=self.make();self.start(ctx,frames('A',30),**GROUPS);day=self.days(c)['A']
        self.assertEqual((day['state'],[p['state'] for p in day['parts']]),('error',['done','error','done']))
        FakeEngine.fail=set();FakeEngine.ran=[];self.pick(c,day);self.run_cmd(ctx,'retry');self.assertEqual((day['state'],self.folders()),('review',['part_02','merge']))
    def test_restart_keeps_finished_groups(self):
        ctx,c=self.make();self.start(ctx,frames('A',100),**GROUPS);day=self.days(c)['A']
        for p in day['parts'][6:]:p['state']='running'
        day['merge']='pending';day['state']='running';c.save(force=True)
        ctx2,c2=self.make();day2=self.days(c2)['A'];self.assertEqual((day2['state'],sum(p['state']=='done' for p in day2['parts'])),('paused',6))
        FakeEngine.ran=[];self.run_cmd(ctx2,'start')
        self.assertEqual(sorted(self.folders()),['merge','part_07','part_08','part_09','part_10']);self.assertEqual(day2['state'],'review')
    def test_work_folder_keeps_only_what_a_new_attempt_needs(self):
        ctx,c=self.make();self.start(ctx,frames('A',3));part=pathlib.Path(self.days(c)['A']['folder'])/'part_01'
        self.assertEqual(sorted(p.name for p in part.glob('r_*.fit')),[f'r_light_0000{n}.fit' for n in (1,2,3)]);self.assertFalse((part/'source').exists())
        ctx,c=self.make();self.run_cmd(ctx,'abandon');self.run_cmd(ctx,'abandon');self.start(ctx,frames('A',3),keep=False);part=pathlib.Path(self.days(c)['A']['folder'])/'part_01'
        self.assertEqual(list(part.glob('*light*.fit')),[])
    def test_no_room_is_refused_before_the_start(self):
        ctx,c=self.make();ctx.size=(400000,400000)
        with self.assertRaisesRegex(ValueError,'Няма място'):self.start(ctx,frames('A',50))
        self.assertEqual((FakeEngine.ran,c.busy),([],False));self.assertTrue(self.found(ctx,'start')['disabled']);self.assertEqual(self.found(ctx,'check-space')['tone'],'error')
    def test_bad_day_settings_do_not_stop_the_batch(self):
        ctx,c=self.make();self.run_cmd(ctx,'prepare',context=dict(ids=frames('A',3)+frames('B',3)));self.run_cmd(ctx,'configure',values=dict(executable='x'))
        FakeEngine.fail=set();original=c.prepare_day
        def broken(row,*a):
            if row['night']=='A':raise ValueError('лоша вечер')
            return original(row,*a)
        c.prepare_day=broken;self.run_cmd(ctx,'start');self.assertEqual([self.days(c)[n]['state'] for n in 'AB'],['error','review']);self.assertFalse(c.busy)

class AttemptTests(Case):
    def test_changed_rejection_stacks_the_kept_frames_again(self):
        ctx,c=self.make();self.start(ctx,frames('A',12));day=self.days(c)['A'];FakeEngine.ran=[]
        self.run_cmd(ctx,'attempt',values=dict(reject='l'));commands=FakeEngine.ran[0][1]
        self.assertFalse(any(l.startswith(('convert','register','seqapplyreg')) for l in commands));self.assertEqual([(r['number'],r['metrics']['snr']) for r in day['results']],[(1,200.),(2,400.)]);self.assertEqual(day['shown'],2)
        self.assertEqual(c.options['reject'],'auto');self.assertTrue(all((pathlib.Path(day['folder'])/r['relative']).is_file() for r in day['results']))
    def test_changed_alignment_repeats_everything(self):
        ctx,c=self.make();self.start(ctx,frames('A',12));FakeEngine.ran=[];self.run_cmd(ctx,'attempt',values=dict(framing='min'));self.assertTrue(any(l.startswith('register') for l in FakeEngine.ran[0][1]))
    def test_changed_stack_settings_only_put_groups_together(self):
        ctx,c=self.make();self.start(ctx,frames('A',30),**GROUPS);FakeEngine.ran=[];self.run_cmd(ctx,'attempt',values=dict(sNormalize='mul'));self.assertEqual(self.folders(),['merge'])
    def test_group_left_out_and_back(self):
        ctx,c=self.make();self.start(ctx,frames('A',30),**GROUPS);day=self.days(c)['A'];FakeEngine.ran=[]
        self.run_cmd(ctx,'group',selected=dict(id='part_02'));self.run_cmd(ctx,'attempt');self.assertEqual((self.folders(),len(day['results'][-1]['usedIds'])),(['merge'],20))
        self.run_cmd(ctx,'group',selected=dict(id='part_02'))
        with self.assertRaisesRegex(ValueError,'Опит 1'):self.run_cmd(ctx,'attempt')
    def test_one_group_left_is_its_own_result(self):
        ctx,c=self.make();self.start(ctx,frames('A',20),**GROUPS);day=self.days(c)['A']
        self.run_cmd(ctx,'group',selected=dict(id='part_01'));self.run_cmd(ctx,'attempt');self.assertEqual((day['state'],len(day['results'][-1]['usedIds'])),('review',10))
        with self.assertRaises(ValueError):self.run_cmd(ctx,'group',selected=dict(id='part_02'))
        self.run_cmd(ctx,'group',selected=dict(id='part_01'));self.run_cmd(ctx,'attempt',values=dict(sNormalize='mul'));self.assertEqual((day['state'],len(day['results'][-1]['usedIds'])),('review',20))
    def test_same_settings_are_refused(self):
        ctx,c=self.make();self.start(ctx,frames('A',3))
        with self.assertRaisesRegex(ValueError,'Опит 1'):self.run_cmd(ctx,'attempt')
        self.assertEqual((c.busy,self.days(c)['A']['state']),(False,'review'))
    def test_changed_groups_split_again(self):
        ctx,c=self.make();self.start(ctx,frames('A',20));self.run_cmd(ctx,'attempt',values=dict(split='count',groups=2));day=self.days(c)['A']
        self.assertEqual((len(day['parts']),len(day['results']),day['state']),(2,2,'review'));self.assertTrue((pathlib.Path(day['folder'])/'attempt_01/result.fit').is_file())
    def test_compare_runs_the_other_methods(self):
        ctx,c=self.make();self.start(ctx,frames('A',12));day=self.days(c)['A'];FakeEngine.ran=[];self.run_cmd(ctx,'compare')
        used=[next(l for l in x[1] if l.startswith('stack ')).split()[3] for x in FakeEngine.ran];self.assertEqual(used,['l','n']);self.assertEqual((len(day['results']),day['state']),(3,'review'))
        with self.assertRaises(ValueError):self.run_cmd(ctx,'compare')
    def test_show_brings_back_the_attempts_settings(self):
        ctx,c=self.make();self.start(ctx,frames('A',12));self.run_cmd(ctx,'attempt',values=dict(reject='l'));day=self.days(c)['A']
        self.run_cmd(ctx,'show',selected=dict(number=1));self.assertEqual((day['shown'],self.found(ctx,'reject')['value']),(1,'auto'));self.run_cmd(ctx,'accept');self.assertEqual(ctx.imports[0]['report']['attempt'],1)
    def test_attempt_for_all_leaves_accepted_nights_alone(self):
        ctx,c=self.make();self.start(ctx,frames('A',3)+frames('B',3)+frames('C',3));d=self.days(c);self.pick(c,d['A']);self.run_cmd(ctx,'accept')
        self.pick(c,d['B']);self.run_cmd(ctx,'attempt-all',values=dict(reject='s',sigmaLow=2.));self.assertEqual([len(d[n].get('results',[])) for n in 'ABC'],[0,2,2]);self.assertEqual(c.options['sigmaLow'],3.)
    def test_failed_attempt_can_go_back_to_a_finished_one(self):
        ctx,c=self.make();self.start(ctx,frames('A',12));day=self.days(c)['A'];FakeEngine.fail={'part_01'};self.run_cmd(ctx,'attempt',values=dict(reject='l'));self.assertEqual(day['state'],'error')
        self.assertIsNotNone(self.found(ctx,'accept'));self.run_cmd(ctx,'accept');self.assertEqual((day['state'],len(ctx.imports)),('approved',1))

class ChoiceTests(Case):
    def test_quality_sends_the_approved_ones(self):
        ctx,c=self.make();ctx.decision={'A-1':'excluded'};answer=self.run_cmd(ctx,'from-quality',context=dict(ids=frames('A',5)))
        self.assertEqual(answer['uiActions'],[dict(type='open-contribution',contributionId='automatic-stacking')]);self.assertEqual(self.days(c)['A']['ids'],['A-0','A-2','A-3','A-4'])
        self.run_cmd(ctx,'prepare',context=dict(ids=frames('A',9)));self.assertEqual(len(self.days(c)['A']['ids']),4)
        self.run_cmd(ctx,'take-all',context=dict(ids=frames('A',9)));self.assertEqual(len(self.days(c)['A']['ids']),8)
    def test_ai_filter_removes_per_day(self):
        ctx,c=self.make(ai='ok');self.start(ctx,frames('A',10)+frames('B',10),aiFilter=True,aiPercent=20)
        for night in 'AB':self.assertEqual((self.days(c)[night]['aiRemovedIds'],len(self.days(c)[night]['parts'][0]['ids'])),([night+'-0',night+'-1'],8))
    def test_ai_option_hidden_without_evaluator(self):
        ctx,c=self.make();self.run_cmd(ctx,'prepare',context=dict(ids=frames('A',3)));self.assertIsNone(self.found(ctx,'aiFilter'))
        ctx,c=self.make(ai='ok');self.run_cmd(ctx,'prepare',context=dict(ids=frames('A',3)));self.assertIsNotNone(self.found(ctx,'aiFilter'))
    def test_ai_failure_does_not_stop_the_batch(self):
        ctx,c=self.make(ai='broken');self.start(ctx,frames('A',10),aiFilter=True);self.assertEqual(self.days(c)['A']['state'],'review');self.assertIn('AI',self.days(c)['A']['problem'])
    def test_no_archive_offers_to_create_one_and_keeps_the_stack(self):
        ctx,c=self.make(archives=());self.start(ctx,frames('A',3));self.assertIsNotNone(self.found(ctx,'create-archive'))
        self.assertEqual(self.run_cmd(ctx,'accept')['uiActions'],[dict(type='create-archive',template='stacks')]);self.assertEqual((self.days(c)['A']['state'],ctx.imports),('review',[]))
        ctx.stacks=[dict(id='n',name='Нов',path='y')];self.run_cmd(ctx,'accept',values=dict(archive='n'));self.assertEqual(ctx.imports[0]['archive'],'n')
    def test_name_without_empty_places(self):
        ctx,c=self.make();self.run_cmd(ctx,'prepare',context=dict(ids=frames('A',3)));row=dict(self.days(c)['A'],filter='',exposure=None);self.assertEqual(c.file_name(row,None),'M31_A_T_3')
        with self.assertRaises(ValueError):self.run_cmd(ctx,'configure',values=dict(pattern='{nope}'))
    def test_profiles(self):
        ctx,c=self.make();self.run_cmd(ctx,'prepare',context=dict(ids=frames('A',3)));self.assertEqual(self.found(ctx,'profile')['value'],'Стандартен')
        self.run_cmd(ctx,'configure',values=dict(reject='l'));self.assertEqual(self.found(ctx,'profile')['value'],'');self.run_cmd(ctx,'profile-save',values=dict(profileName='Мой'));self.assertEqual(self.found(ctx,'profile')['value'],'Мой')
        self.run_cmd(ctx,'profile',values=dict(profile='Стандартен'));self.assertEqual(c.options['reject'],'auto')
        ctx2=FakeContext(self.tmp);ctx2.saved=ctx.saved;c2=main.Controller(ctx2,engine_factory=FakeEngine);self.assertIn('Мой',c2.all_profiles())
        self.run_cmd(ctx,'profile',values=dict(profile='Мой'));self.run_cmd(ctx,'profile-delete');self.assertNotIn('Мой',c.all_profiles())
    def test_settings_of_an_old_stack_are_used_again(self):
        ctx,c=self.make();self.start(ctx,frames('A',12),reject='l',sigmaLow=2.2);self.run_cmd(ctx,'accept');self.run_cmd(ctx,'prepare',context=dict(ids=frames('B',5)));self.run_cmd(ctx,'configure',values=dict(reject='auto',sigmaLow=3))
        self.run_cmd(ctx,'history');self.run_cmd(ctx,'history-select',selected=dict(id='stack-1'));self.assertIsNotNone(self.found(ctx,'old-commands'))
        self.run_cmd(ctx,'history-use');self.assertEqual((c.options['reject'],c.options['sigmaLow']),('l',2.2));self.assertIsNone(self.found(ctx,'g-history'))
    def test_stacks_are_stacked_with_the_stack_settings(self):
        ctx,c=self.make();ids=['A-1','B-2','C-3'];ctx.kind={i:'stack' for i in ids};self.start(ctx,ids,sReject='none',reject='s')
        self.assertEqual(len(c.state['groups']),1);self.assertIn(' rej n ',FakeEngine.ran[0][1][-1])
    def test_stacks_of_different_size_go_together(self):
        ctx,c=self.make();ids=['A-1','B-2'];ctx.kind={i:'stack' for i in ids};ctx.sizes={'A-1':(24,40),'B-2':(42,44)};self.start(ctx,ids)
        self.assertEqual([(len(g['ids']),g['width'],g['height'],g['narrow'],g['state']) for g in c.state['groups']],[(2,42,44,24,'review')])
    def test_name_of_stacked_stacks_counts_the_frames_inside(self):
        ctx,c=self.make();c.state['look']='map';ids=['A-1','B-2'];ctx.kind={i:'stack' for i in ids};ctx.inside={'A-1':8,'B-2':20};self.start(ctx,ids);self.assertEqual(self.found(ctx,'m-exposure')['value'],'4,7 мин');self.assertEqual(c.state['look'],'whole')
        self.run_cmd(ctx,'accept');self.assertIn('_28x10s_',ctx.imports[0]['name'])
    def test_frames_of_different_size_stay_apart(self):
        ctx,c=self.make();ids=frames('A',4);ctx.sizes={i:(20,20) for i in ids[:2]};self.run_cmd(ctx,'prepare',context=dict(ids=ids));self.assertEqual([len(g['ids']) for g in c.state['groups']],[2,2])
    def test_a_night_with_one_file_is_left_out_before_siril(self):
        ctx,c=self.make();self.run_cmd(ctx,'prepare',context=dict(ids=frames('A',3)+frames('B',1)));self.assertEqual([g['night'] for g in c.state['groups']],['A']);self.assertIn('само с един файл',self.found(ctx,'alone')['value'])
        with self.assertRaisesRegex(ValueError,'поне два'):self.run_cmd(ctx,'prepare',context=dict(ids=frames('B',1)))
    def test_old_settings_move_over_and_old_folders_are_cleaned_later(self):
        ctx=FakeContext(self.tmp);ctx.saved=dict(executable='x',chunkSize=0,mosaic=False,rejection=False);(ctx.root/'work'/('a'*32)).mkdir()
        (ctx.root/'storage/session.json').write_text(json.dumps(dict(groups=[dict(id='1',ids=['A-1'],object='M31',night='A',telescope='T',filter='L',kind='frame',width=1,height=1,state='review',session='a'*32,settings=dict(chunkSize=50),relative='x')],scope=['1'],slots=[],selected='1',phase='work',graph=[])),encoding='utf-8')
        c=main.Controller(ctx,engine_factory=FakeEngine);c.register();c.publish()
        self.assertEqual((c.options['framing'],c.options['reject'],c.options['split']),('current','none','none'));self.assertEqual((c.state['groups'],c.state['orphanSessions'],c.state['phase']),([],['a'*32],'settings'))

class NewVersionTests(Case):
    def test_attempts_of_a_version_with_other_options_can_be_accepted(self):
        ctx,c=self.make();self.start(ctx,frames('A',3));kept=self.days(c)['A']['results'][0]['settings'];kept['gone']=1;kept.pop('overlap');c.save(force=True)
        ctx2,c2=self.make();c2.publish();self.run_cmd(ctx2,'accept');self.assertEqual((len(ctx2.imports),'gone' in ctx2.imports[0]['settings']),(1,False))

class CleanupTests(Case):
    def test_abandon_stops_siril_before_its_task_gets_a_turn(self):
        ctx,c=self.make();self.start(ctx,frames('A',3));stopped=[];c.engines={0:type('E',(),dict(stop=lambda self:stopped.append(1)))()};c.busy=True;c.local_cancel.clear()
        ctx.task=lambda *a:dict(taskId='queued');self.run_cmd(ctx,'abandon');self.assertFalse(c.local_cancel.is_set());self.run_cmd(ctx,'abandon')
        for t in threading.enumerate():
            if t is not threading.current_thread() and t.daemon:t.join(1)
        self.assertEqual((c.local_cancel.is_set(),stopped),(True,[1]));c.busy=False
    def test_abandon_requires_second_click_and_keeps_approved(self):
        ctx,c=self.make();self.start(ctx,frames('A',3)+frames('B',3));d=self.days(c);self.pick(c,d['A']);self.run_cmd(ctx,'accept')
        first=self.run_cmd(ctx,'abandon');self.assertEqual(len(c.state['groups']),2);self.assertNotIn('returnToPreparation',first);session=d['B']['session'];second=self.run_cmd(ctx,'abandon')
        self.assertEqual((c.state['groups'],len(ctx.imports),second['returnToPreparation'],second['taskId']),([],1,True,'t'));self.assertIn(session,ctx.discarded)
    def test_slots_and_console(self):
        ctx,c=self.make();self.start(ctx,frames('A',30),parallel=3,**GROUPS);self.assertEqual(len(c.state['slots']),3);self.run_cmd(ctx,'slot',selected=dict(id='2'))
        self.assertEqual((c.state['selectedSlot'],len(self.found(ctx,'slots')['items'])),(2,3));self.assertIsNotNone(self.found(ctx,'console'))
    def test_retry_after_the_check_failed(self):
        FakeEngine.reject={'merge':{1,2,3}};ctx,c=self.make();self.start(ctx,frames('A',30),**GROUPS);day=self.days(c)['A'];self.assertEqual(day['state'],'error')
        FakeEngine.reject={};self.pick(c,day);self.run_cmd(ctx,'retry');self.assertEqual(day['state'],'review')
    def test_failed_discard_is_kept_and_retried(self):
        ctx,c=self.make();self.start(ctx,frames('A',3));session=self.days(c)['A']['session'];ctx.locked={session};self.run_cmd(ctx,'accept');self.assertIn(session,c.state['orphanSessions'])
        ctx.locked=set();self.run_cmd(ctx,'abandon');self.run_cmd(ctx,'abandon');self.assertIn(session,ctx.discarded);self.assertEqual(c.state['orphanSessions'],[])
    def test_abandon_with_locked_folder_keeps_reference(self):
        ctx,c=self.make();self.start(ctx,frames('A',3));session=self.days(c)['A']['session'];ctx.locked={session};self.run_cmd(ctx,'abandon')
        with self.assertRaises(OSError):self.run_cmd(ctx,'abandon')
        self.assertEqual(c.state['orphanSessions'],[session])
    def test_siril_links_do_not_block_cleanup(self):
        probe=pathlib.Path(tempfile.mkdtemp())
        try:os.symlink(probe,probe/'l')
        except OSError:self.skipTest('Symlinks are not allowed on this machine.')
        FakeEngine.links=True;ctx,c=self.make();self.start(ctx,frames('A',20)+frames('B',3),**GROUPS);d=self.days(c);self.pick(c,d['A']);session=d['A']['session'];self.run_cmd(ctx,'accept')
        self.assertIn(session,ctx.discarded);other=d['B']['session'];self.run_cmd(ctx,'abandon');self.run_cmd(ctx,'abandon');self.assertIn(other,ctx.discarded)
    def test_update_drops_the_batch(self):
        ctx,c=self.make();self.start(ctx,frames('A',3));day=self.days(c)['A'];c.cleanup_update_batch([(day,day['attempt'])]);self.assertEqual((day['state'],len(ctx.discarded)),('pending',1));self.assertNotIn('results',day)

if __name__=='__main__':unittest.main()
