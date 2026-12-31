"""Archive schemas and bounded header expressions, shared by routing and display."""
import ast, copy, functools, math, re
from pathlib import Path
from Backend.Archive.formulas import display
from Backend.Fits.images import component
from Backend.Archive import calibration, formats

FIELDS=dict(telescope='Телескоп',realTelescope='Истинско име на телескопа',object='Обект',night='Наблюдателна нощ',observed='Дата на заснемане',created='Дата на създаване',filter='Филтър',sensor='Сензор',resolution='Резолюция',frames='Кадри',files='Файлове',stacks='Стакове',sourceStackCount='Изходни стакове',totalExposure='Обща експозиция',exposure='Експозиция',size='Размер',telescopes='Участвали телескопи',kind='Тип',filename='Име на файла',basename='Име без разширение',extension='Разширение',camera='Камера',imagetype='Вид кадър',gain='Gain/температура',binning='Binning',year='Година/месец',tag='Етикет',otype='Вид обект',constellation='Съзвездие',plan='План',conditions='Условия на снимане')
STYLES=('tree','type','flat')
def preset(kind='frames'):
    from Backend.Archive import templates
    return templates.legacy_structure(kind)

def expression(formula,fields):
    """Only constants, names, +, and parentheses. No attributes, calls or eval."""
    tree=ast.parse(formula,mode='eval')
    if sum(1 for _ in ast.walk(tree))>80:raise ValueError('Формулата е прекалено сложна.')
    def visit(node):
        if isinstance(node,ast.Expression):return visit(node.body)
        if isinstance(node,ast.Constant) and type(node.value) in (str,int,float):return node.value
        if isinstance(node,ast.Name):return fields.get(node.id,'Неизвестно')
        if isinstance(node,ast.BinOp) and isinstance(node.op,ast.Add):
            a,b=visit(node.left),visit(node.right)
            return a+b if isinstance(a,(int,float)) and isinstance(b,(int,float)) else str(a)+str(b)
        raise ValueError('Разрешени са имена на полета, + и текст в кавички.')
    return str(visit(tree))

def _number(value):
    try:number=float(value)
    except (TypeError,ValueError):return None
    if not math.isfinite(number):return None
    return str(int(number)) if number==int(number) else f'{number:g}'

_SEPARATORS=r'[\s:hdms'+chr(176)+chr(39)+chr(34)+r']+'

def _angle(value,hours=False):
    """Degrees from a number or a 'd m s' string, with hours from 'h m s'; None when invalid."""
    if isinstance(value,(int,float)) and not isinstance(value,bool):number=float(value)
    elif isinstance(value,str) and value.strip():
        parts=re.split(_SEPARATORS,value.strip().replace(',','.'));parts=[p for p in parts if p]
        try:
            numbers=[float(p) for p in parts[:3]]
        except ValueError:return None
        if not numbers or len(parts)>3 or any(not 0<=n<60 for n in numbers[1:]):return None
        sign=-1 if parts[0].startswith('-') else 1
        number=sign*sum(abs(n)/60**i for i,n in enumerate(numbers))
        if hours and (len(parts)>1 or 'h' in value) and not re.search('[d°]',value):
            if not 0<=number<=24:return None
            number*=15
    else:return None
    return number if math.isfinite(number) else None

@functools.lru_cache(maxsize=4096)
def _constellation(ra,dec):
    from Core.archive_native import constellations
    return constellations([(ra,dec)])[0]

def constellation(values):
    """Full constellation name from RA/DEC (degrees) or OBJCTRA/OBJCTDEC; '' when unknown."""
    try:
        ra,dec=_angle(values.get('RA'),True),_angle(values.get('DEC'))
        if ra is None or dec is None:ra,dec=_angle(values.get('OBJCTRA'),True),_angle(values.get('OBJCTDEC'))
        if ra is None or dec is None or not -90<=dec<=90:return ''
        return _constellation(round(ra%360,2),round(dec,2))
    except Exception:return ''

def _imagetype(values,meta):
    for raw in (values.get('IMAGETYP'),values.get('FRAME'),meta.get('kind')):
        text=str(raw or '').lower()
        for word in ('light','dark','flat','bias'):
            if word in text:return word.capitalize()
    return ''

_DERIVED=('camera','imagetype','gain','binning','year','tag','constellation','otype','plan','kind','conditions')

def _derived(values,meta,name,with_constellation=True):
    gain,temp=_number(values.get('GAIN')),_number(values.get('CCD-TEMP'))
    bx,by=_number(values.get('XBINNING')),_number(values.get('YBINNING'))
    night=re.match(r'(\d{4})-(\d{2})',str(meta.get('night') or ''))
    tag=meta.get('tag')
    group=formats.group_of(name)
    result=dict(camera=str(values.get('INSTRUME') or meta.get('sensor') or ''),imagetype=_imagetype(values,meta),
        gain=' '.join(x for x in (f'G{gain}' if gain else '',f'{temp}C' if temp else '') if x),
        binning=f'{bx}x{by}' if bx and by else '',year=f'{night[1]}-{night[2]}' if night else '',
        tag=str(tag.get('kind') or '') if isinstance(tag,dict) else '',constellation=constellation(values) if with_constellation else '',
        otype=str(meta.get('otype') or ''),plan=str(meta.get('plan') or ''),conditions='')
    if result['imagetype'].lower() in calibration.CALIBRATION:result['conditions']=calibration.conditions(result['imagetype'].lower(),meta)
    if group:result['kind']=formats.GROUPS[group]['label']
    return result

def fields(meta,name,aliases=None,styled=False,formula=None):
    values=dict(meta.get('headers',{}),**{k:v for k,v in meta.items() if k!='headers'})
    values.update(filename=name,basename=Path(name).stem,extension=Path(name).suffix,realTelescope=meta.get('telescope',''),size=meta.get('size',0))
    # Old layouts (no style) get no derived values at all, exactly as before the new fields.
    if styled:values.update(_derived(values,meta,name,formula is None or 'constellation' in formula))
    values['telescope']=(aliases or {}).get(meta.get('telescope'),meta.get('telescope','Неизвестен телескоп'))
    # A value chosen by hand at import ("Къде да отиде?") wins over the file's own data.
    values.update(manual(meta))
    if styled:values={k:(None if v=='' else v) for k,v in values.items()}
    return values

MANUAL_LIMIT=120

def manual(meta):
    """The valid manual placement values of a record: {field: text}."""
    value=meta.get('manual')
    if not isinstance(value,dict):return {}
    return {k:v for k,v in value.items() if k in FIELDS and isinstance(v,str) and v.strip()}

def clean_manual(value):
    """Validated manual values from an import request; raises ValueError."""
    if not isinstance(value,dict):raise ValueError('Невалидни ръчни стойности.')
    result={}
    for field,text in value.items():
        if field not in FIELDS:raise ValueError('Непознато поле за ръчна стойност.')
        if not isinstance(text,str) or len(text.strip())>MANUAL_LIMIT:raise ValueError('Ръчната стойност трябва да е текст до 120 знака.')
        if text.strip():result[field]=text.strip()
    return result

PLACEHOLDER='Неизвест'  # metadata() writes 'Неизвестен обект'/'Неизвестен телескоп' for absent values

def _levels(layout,meta):
    """The levels this file has: one with ``only`` is just for some kinds of frames (the night of a flat)."""
    levels=layout.get('levels') or []
    if not any(level.get('only') for level in levels):return levels
    kind=_imagetype(meta.get('headers') or {},meta).lower()
    return [level for level in levels if not level.get('only') or kind in level['only']]

def missing(layout,meta,name,context=None):
    """Fields of the tree levels this file cannot fill in itself (only for layouts with a style).

    A placeholder such as 'Неизвестен обект' counts as missing; object, telescope or night
    chosen for the whole import (``context``) count as present."""
    if not layout or 'style' not in layout or layout.get('style')!='tree':return []
    chosen={k:str(v) for k,v in (context or {}).items() if k in ('object','telescope','night') and isinstance(v,str) and v.strip()}
    values=fields(dict(meta,**chosen),name,styled=True,formula=''.join('{'+str(level.get('field'))+'}' for level in layout.get('levels') or []))
    result=[]
    for level in _levels(layout,meta):
        field=level.get('field')
        if field not in FIELDS or field in result:continue
        value=values.get(field)
        if value is None or (isinstance(value,str) and value.startswith(PLACEHOLDER)):result.append(field)
    return result

def render(formula,meta,name,aliases=None,styled=False):
    values=fields(meta,name,aliases,styled,formula)
    if '{' in formula:
        # Derived values must win over raw meta keys of the same name (e.g. tag is a dict there).
        derived={k:values[k] for k in _DERIVED if k in values} if styled else {}
        derived.update(manual(meta))
        text=display(formula,name,dict(meta,headers=values,**derived),aliases)
        return text.replace('—','Неизвестно') if styled else text
    return expression(formula,values)

def validate(value,kind='frames'):
    value=copy.deepcopy(value or preset(kind))
    if not isinstance(value,dict) or value.get('style','tree') not in STYLES:raise ValueError('Непознат стил на дървото.')
    flat=value.get('style') in ('flat','type')
    if not isinstance(value.get('levels'),list) or not (0 if flat else 1)<=len(value['levels'])<=8:raise ValueError('Избери от 1 до 8 нива на архива.')
    for item in [*value['levels'],dict(formula=value.get('fileFormula','{filename}'),columns=value.get('fileColumns',[]))]:
        formula=item.get('formula','')
        if not isinstance(formula,str) or not 1<=len(formula)<=512:raise ValueError('Името трябва да има формула до 512 знака.')
        render(formula,dict(object='M16',telescope='S50',night='2026-10-25',headers={}), 'example.fit')
        if not isinstance(item.get('columns'),list) or len(item['columns'])>24 or any(k not in FIELDS for k in item['columns']):raise ValueError('Непознато информационно поле.')
    for level in value['levels']:
        if not isinstance(level.get('field',''),str) or len(level.get('field',''))>80:raise ValueError('Невалидно поле за групиране.')
        if not isinstance(level.get('icon','folder'),str) or len(level.get('icon','folder'))>160:raise ValueError('Невалидна икона.')
        if 'only' in level and (not isinstance(level['only'],list) or any(kind not in calibration.CALIBRATION for kind in level['only'])):raise ValueError('Невалиден вид кадър за ниво.')
    value['version']=1;return value

def schema(settings,archive):
    root=next(a for a in settings.value['archives'] if a['id']==archive)
    return root.get('structure') or preset(root.get('type',archive))

def destination(settings,archive,meta,name,layout=None):
    layout=layout or schema(settings,archive)
    # Display aliases must not split an existing telescope into two physical
    # groups when an unrelated object's metadata is edited.
    style=layout.get('style','tree')
    file=component(render(layout.get('fileFormula','{filename}'),meta,name))
    if Path(file).suffix.lower()!=Path(name).suffix.lower():file+=Path(name).suffix
    if style=='flat':return Path(file)
    if style=='type':
        group=formats.group_of(name)
        return Path(component(formats.GROUPS[group]['label'] if group else 'Неизвестно'))/file
    # Old layouts (no style) keep their exact text; styled ones name a missing value "Неизвестно".
    styled='style' in layout
    return Path(*[component(render(level['formula'],meta,name,styled=styled)) for level in _levels(layout,meta)])/file


def destinations(settings,archive,items,layout=None):
    """destination() for many (meta, name) at once. Storage.dll computes the paths it is sure
    to give exactly as destination() (Rust/Storage/src/structure.rs, compared by
    Tools/check_structure.py); the others, and all of them when the DLL cannot answer, here."""
    layout=layout or schema(settings,archive)
    from Core.storage_native import destinations as native
    try:found=native(layout,items)
    except Exception:found=[None]*len(items)
    return [Path(path) if path is not None else destination(settings,archive,meta,name,layout) for path,(meta,name) in zip(found,items)]


# Made-up observations for the live tree: one list per sample, each value only for groups that know its field.
_SAMPLES=(dict(object='M42',night='2026-01-12',filter='Ha',exposure=300,camera='ASI2600MM',ra=83.82,dec=-5.39),
          dict(object='NGC 7000',night='2026-02-03',filter='OIII',exposure=180,camera='ASI2600MM',ra=314.75,dec=44.33),
          dict(object='M31',night='2026-03-21',filter='L',exposure=60,camera='ASI533MC',ra=10.68,dec=41.27))
# The same for the archive of the calibration frames: `kind` is what the frame is, and its name begins with it.
_CALIBRATION=tuple(dict(object=kind,kind=kind,night='2026-03-21',filter=filter,exposure=seconds,camera='ASI533MC',ra=None,dec=None)
                   for kind,filter,seconds in (('Dark','',300),('Flat','L',2),('Bias','',0.001)))

def _sample(group,item,number):
    known=formats.GROUPS[group]['fields'];suffix=formats.GROUPS[group]['suffixes'][0]
    has=lambda field:field in known
    meta=dict(headers={},size=0,kind=item.get('kind','frame').lower())
    if has('object'):meta['object']=item['object']
    if has('telescope'):meta['telescope']='Рефрактор 80'
    if has('night'):meta['night']=item['night']
    if has('filter'):meta['filter']=item['filter'];meta['headers']['FILTER']=item['filter']
    if has('exposure'):meta['exposure']=item['exposure'];meta['headers']['EXPTIME']=item['exposure']
    if has('camera'):meta['headers']['INSTRUME']=item['camera']
    if has('imagetype'):meta['headers']['IMAGETYP']=item.get('kind','Light')
    if has('gain'):meta['headers'].update(GAIN=100,OFFSET=50,**{'CCD-TEMP':-10,'SET-TEMP':-10})
    if has('binning'):meta['headers'].update(XBINNING=1,YBINNING=1)
    if has('constellation'):meta['headers'].update(RA=item['ra'],DEC=item['dec'])
    parts=[item['object'].replace(' ','') if has('object') else 'Документ']
    if has('filter') and item['filter']:parts.append(item['filter'])
    if has('exposure') and item.get('kind')!='Bias':parts.append(f"{item['exposure']}s")
    parts.append(f'{number:03}')
    return meta,'_'.join(parts)+suffix

def example(value,accepts=None):
    """Example paths of made-up files for each accepted group, and the fields some groups cannot fill.

    The fields checked are those of the tree levels, the file name formula and the file columns."""
    layout=validate(value)
    groups=list(formats.GROUPS) if accepts is None else [g for g in accepts if g in formats.GROUPS]
    known=set().union(*(g['fields'] for g in formats.GROUPS.values()))
    used=[]
    for text in [*(level.get('formula','') for level in layout['levels']),layout.get('fileFormula','')]:
        used.extend(re.findall(r'\{([A-Za-z]+)',text))
    used.extend(level.get('field','') for level in layout['levels'])
    used.extend(layout.get('fileColumns') or [])
    used=[f for f in dict.fromkeys(used) if f in known]
    unsupported=formats.unsupported(accepts,used)
    samples=_CALIBRATION if any(level.get('field')=='conditions' for level in layout['levels']) else _SAMPLES
    paths=[]
    for group in groups:
        for number,item in enumerate(samples,1):
            meta,name=_sample(group,item,number)
            path=destination(None,None,meta,name,layout).as_posix()
            if path not in paths:paths.append(path)
    return dict(paths=paths,unsupported=unsupported)
