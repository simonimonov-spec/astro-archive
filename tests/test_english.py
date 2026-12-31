"""Every text of the plugin through the translator of the program, with the English of plugin.json."""
import ast,itertools,json,re,unittest
from tests.support import PLUGIN
from tests.test_controller import Case,FAULTS

CYRILLIC=re.compile('[А-Яа-я]')
SHOWN=('label','description','status','actionLabel','help','placeholder','xLabel','message')

def words(element):
    """What a person reads in a published window."""
    if isinstance(element,dict):
        for key,value in element.items():
            if isinstance(value,str) and (key in SHOWN or key=='value' and element.get('type') in ('text','metric') or key=='name' and 'points' in element):yield value
            elif key=='rows':yield from (cell for row in value for name,cell in row.items() if name not in('id','name','color','group') and isinstance(cell,str))
            else:yield from words(value)
    elif isinstance(element,(list,tuple)):
        for part in element:yield from words(part)

def variants(node,fill):
    """The texts an expression can give; ``fill`` stands for every number and name in it. None: not a text."""
    if isinstance(node,ast.Constant):return [node.value] if isinstance(node.value,str) else None
    if isinstance(node,ast.IfExp):
        both=[variants(n,fill) for n in (node.body,node.orelse)];return None if both==[None,None] else [t for v in both for t in v or [fill]]
    if isinstance(node,ast.JoinedStr):parts=[p.value if isinstance(p,ast.FormattedValue) else p for p in node.values]
    elif isinstance(node,ast.BinOp) and isinstance(node.op,ast.Add):
        parts=[node.left,node.right]
        if all(variants(p,fill) is None for p in parts):return None
    else:return None
    return [''.join(t) for t in itertools.product(*(variants(p,fill) or [fill] for p in parts))]

def pieces(node):
    """What stands inside a text and may hold texts of its own."""
    if isinstance(node,ast.JoinedStr):inside=[p.value for p in node.values if isinstance(p,ast.FormattedValue)]
    elif isinstance(node,ast.BinOp):inside=[node.left,node.right]
    elif isinstance(node,ast.IfExp):inside=[node.test,node.body,node.orelse]
    else:inside=[]
    for part in inside:yield from [part] if variants(part,'') is None else pieces(part)

def texts(node):
    """Each text in the code, whole: as pairs filled with a number and with nothing. No comments, no comparisons."""
    if isinstance(node,ast.Compare) or isinstance(node,ast.Expr) and isinstance(node.value,ast.Constant):return
    if variants(node,'') is None:inside=ast.iter_child_nodes(node)
    else:yield from zip(variants(node,'7'),variants(node,''));inside=pieces(node)
    for child in inside:yield from texts(child)

class English(Case):
    @classmethod
    def setUpClass(cls):
        try:
            from Interface import translate
            translate.learn
        except (ImportError,AttributeError):raise unittest.SkipTest('Тази програма не чете преводите на плъгините.')
        cls.manifest=json.loads((PLUGIN/'plugin.json').read_text(encoding='utf-8'));cls.translate,translate.LANGUAGE=translate,'en'
        translate.load();translate.learn([cls.manifest])
    @classmethod
    def tearDownClass(cls):cls.translate.LANGUAGE='bg'
    def left(self,text):
        """The Bulgarian left in a text; the folder of examples keeps its name on the disk."""
        return CYRILLIC.search(self.translate.tr(text.strip().removeprefix('· ')).replace('Примери',''))
    def english(self,found):self.assertEqual([t for t in sorted(set(found)) if self.left(t)],[])
    def test_each_translation_keeps_the_places_for_numbers_and_names(self):
        for bg,en in self.manifest['translations']['en'].items():
            self.assertEqual(bg.count('{}'),en.count('{}'),bg);self.assertNotRegex(en,CYRILLIC)
    def test_the_manifest(self):
        m=self.manifest;blocks=[c['block'] for c in m['capabilities'] if 'block' in c]
        self.english([m['name'],m['description'],m['name']+' '+m['version'],*(c[k] for c in m['contributions'] for k in ('title','description') if k in c),*(c['name'] for c in m['capabilities']),
                      *(b[k] for b in blocks for k in ('name','note')),*(s['label'] for b in blocks for s in b['settings'])])
    def test_every_text_in_the_code(self):
        found=[(file.name,*pair) for file in sorted(PLUGIN.glob('*.py')) for pair in texts(ast.parse(file.read_text(encoding='utf-8')))]
        self.assertGreater(sum(bool(CYRILLIC.search(t)) for _,t,_ in found),150)
        self.assertEqual([(name,number) for name,number,nothing in found if self.left(number) and self.left(nothing)],[])
    def test_the_window_through_the_whole_work(self):
        found=[];publish=self.ctx.publish
        def seen(place,elements):found.extend(words(elements));publish(place,elements)
        def press(command,**p):
            out=self.press(command,**p);found.extend(words(out));return out
        self.ctx.publish=seen;press('prepare',context=dict(ids=['f001']));press('prepare',context=dict(ids=list(self.ctx.sky.frames)));press('start');self.ctx.wait()
        for kind in ('good',*dict.fromkeys(FAULTS.values())):self.see(kind);found.extend(words(self.ctx.documents['inspect']))
        for truth in('clear','cloud','blocked'):press('remember',values=dict(truth=truth))
        press('exclude');press('exclude');press('leave');self.see('cloud');press('exclude-event');press('restore');press('give');press('take');self.field('o-strict','own')
        for y in('quality','sky','noise','round'):self.field('w-y',y)
        self.field('w-x','n');self.field('w-tint','quality')
        found+=self.ctx.said+[w['message'] for r in self.ctx.annotated for w in r['warnings']];self.english(found);self.assertGreater(len({t for t in found if CYRILLIC.search(t)}),90)

if __name__=='__main__':unittest.main()
