import unittest
from tests.support import load
engine=load('engine');view=load('view')

def night(ident='d1',state='pending',count=20,**extra):
    return dict(id=ident,object='M31',night='2026-10-01',filter='L',kind='frame',exposure=10.,ids=[f'{ident}-{n}' for n in range(count)],state=state,settings={},**extra)
def result(number=1,snr=200.,**values):
    return dict(number=number,relative='attempt_01/result.fit',map='',settings=engine.settings(values),usedIds=list(range(18)),rejectedIds=[1,2],groups=1,rejected=.7,seconds=75.,siril='1.4.4',metrics=dict(fwhm=3.4,roundness=.8,snr=snr,pixelScale=2.,side=1500))
def model(*groups,phase='settings',shown=None,options=None,**extra):
    row=next((g for g in groups if g['id']==shown),None);o=engine.settings(options or {})
    m=dict(options=o,day=row if row and row['state'] in ('review','error','paused') and phase=='work' else None,row=row,result=next((r for r in (row or {}).get('results',[]) if r['number']==row.get('shown')),None),
           state=dict(groups=list(groups),phase=phase,slots=[],selectedSlot=1,graph=[],look='whole',metric='fwhm',source='',excluded=0),busy=False,confirm=False,ai=False,more=False,naming=False,console=False,
           check=dict(need=5e9,kept=9e9,free=30e9,fits=True,keep=True,archives=[dict(id='a',name='Стакове')],archive=dict(id='a',name='Стакове'),lost=False,seconds=None),
           limits=engine.allocation(o,1),profiles=['Стандартен'],own=[],profile='Стандартен',picture=None,table=[],quick=True,name='M31',history=[],old=None,detail=None)
    m.update(extra);return m
def flat(items):
    for i in items:
        yield i
        yield from flat(i.get('children',[]))
def ids(m):return [e['id'] for e in flat(view.screen(m))]
def find(m,ident):return next((e for e in flat(view.screen(m)) if e['id']==ident),None)

class SettingsTests(unittest.TestCase):
    def test_nothing_about_weights(self):
        import json
        self.assertNotIn('тежест',json.dumps(view.screen(model(night(),more=True,options=dict(split='count')))+view.options(model()),ensure_ascii=False).lower())
    def test_each_method_shows_its_own_numbers(self):
        for kind,shown in (('w',['sigmaLow','sigmaHigh']),('p',['percentLow','percentHigh']),('g',['outliers','significance']),('none',[]),('auto',['reject-note'])):
            got=[i for i in ids(model(night(),options=dict(reject=kind))) if i in ('sigmaLow','sigmaHigh','percentLow','percentHigh','outliers','significance','reject-note')];self.assertEqual(got,shown,kind)
        self.assertIn('winsorized',find(model(night()),'reject-note')['value'])
    def test_stack_settings_only_with_groups_or_stacks(self):
        self.assertNotIn('g-stacks',ids(model(night())));self.assertIn('g-stacks',ids(model(night(),options=dict(split='count'))))
        stacks=ids(model(dict(night(count=3),kind='stack')));self.assertIn('g-stacks',stacks);self.assertNotIn('g-stack',stacks)
    def test_return_offers_archive_or_its_creation(self):
        self.assertEqual([o['label'] for o in find(model(night()),'archive')['options']],['Първият: Стакове','Стакове']);m=model(night());m['check'].update(archives=[],archive=None)
        self.assertIsNone(find(m,'archive'));self.assertIsNotNone(find(m,'create-archive'));self.assertFalse(find(m,'start')['disabled'])
    def test_no_room_blocks_the_start(self):
        m=model(night());m['check'].update(fits=False);self.assertTrue(find(m,'start')['disabled']);self.assertEqual(find(m,'check-space')['tone'],'error')
    def test_ids_are_unique_everywhere(self):
        done=night(state='review',results=[result(),result(2,220.)],shown=2,parts=[dict(name=f'part_0{n}',ids=[1],state='done') for n in (1,2)]);slot=dict(number=1,status='green',task='x',pid=1,cpu=2,memory=.5,log=['a'])
        for m in (model(night(),more=True,naming=True,ai=True,options=dict(split='count',drizzle=True,aiFilter=True)),model(done,phase='work',shown='d1',options=dict(split='count'),console=True,table=[dict(name='a',time='',used=True,fwhm=3.)])):
            m['state']['slots']=[slot];m['state']['graph']=[dict(name='a')];found=ids(m);self.assertEqual(len(found),len(set(found)));self.assertLess(len(found),200)

class WorkTests(unittest.TestCase):
    def test_settings_hide_while_siril_works(self):
        m=model(night(state='running',progress=40,parts=[dict(state='done'),dict(state='running')]),phase='work',busy=True);self.assertNotIn('reject',ids(m));self.assertIn('групи 1/2 · 40 %',find(m,'days')['items'][0]['status'])
    def test_judging(self):
        m=model(night(state='review',results=[result(),result(2,220.,reject='l')],shown=2),phase='work',shown='d1');found=ids(m)
        for ident in ('accept','attempt','compare','attempts','picture-note'):self.assertIn(ident,found)
        self.assertEqual([r['snr'] for r in find(m,'attempts')['rows']],['200','220 (+10 %)']);self.assertEqual(find(m,'m-exposure')['value'],'3,0 мин');self.assertEqual(find(m,'accept')['label'],'Приеми опит 2')
    def test_words_of_an_attempt(self):
        words=lambda count,groups=1,**values:view.settings_words(engine.settings(values),count,groups)
        self.assertEqual(words(20),'winsorized 3/3');self.assertEqual(words(5),'процентно 0,2/0,1');self.assertEqual(words(300,3,sReject='p',feather=20),'GESDT 0,3/0,05 · 3 групи (процентно, преливане 20 px)');self.assertEqual(words(20,reject='none',framing='min'),'без отхвърляне · само общото поле')
    def test_methods_left_to_compare(self):
        row=night(results=[result()]);self.assertEqual(view.comparable(engine.settings({}),row),['l','none']);self.assertEqual(view.comparable(engine.settings({}),dict(row,ids=list(range(80)))),['w','l','none']);self.assertEqual(view.comparable(engine.settings({}),dict(row,ids=[1,2,3,4])),['w','none'])
    def test_chart_separates_what_is_left_out(self):
        table=[dict(name='a',time='2026-10-01T01:02:03',used=True,fwhm=3.),dict(name='b',time='',used=False,fwhm=5.),dict(name='c',time='',used=False)];chart=view.frames_chart(table,'fwhm')
        self.assertEqual([(s['name'],len(s['points'])) for s in chart['series']],[('в стака',1),('извън стака',1)]);self.assertIn('01:02:03',chart['series'][0]['points'][0]['label']);self.assertIsNone(view.frames_chart(table,'stars'))
    def test_status_of_an_accepted_night(self):
        self.assertEqual(view.day_status(night(state='approved',final=dict(used=812,groups=4),aiRemovedIds=[1]*100,count=1000)),'Прибран · 812/1000 кадъра · 4 групи · AI махна 100')

if __name__=='__main__':unittest.main()
