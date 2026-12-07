"""Archive schemas and bounded header expressions, shared by routing and display."""
import ast, copy, functools, math, re
from pathlib import Path
from Backend.Archive.formulas import display
from Backend.Fits.images import component
from Backend.Archive import formats

FIELDS=dict(telescope='Телескоп',realTelescope='Истинско име на телескопа',object='Обект',night='Наблюдателна нощ',observed='Дата на заснемане',created='Дата на създаване',filter='Филтър',sensor='Сензор',resolution='Резолюция',frames='Кадри',files='Файлове',stacks='Стакове',sourceStackCount='Изходни стакове',totalExposure='Обща експозиция',exposure='Експозиция',size='Размер',telescopes='Участвали телескопи',kind='Тип',filename='Име на файла',basename='Име без разширение',extension='Разширение',camera='Камера',imagetype='Вид кадър',gain='Gain/температура',binning='Binning',year='Година/месец',tag='Етикет',otype='Вид обект',constellation='Съзвездие',plan='План')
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
    """Degrees from a number or a 'h m s' / 'd m s' string; None when invalid."""
    if isinstance(value,(int,float)) and not isinstance(value,bool):number=float(value)
    elif isinstance(value,str) and value.strip():
        parts=re.split(_SEPARATORS,value.strip().replace(',','.'));parts=[p for p in parts if p]
        try:
            numbers=[float(p) for p in parts[:3]]
        except ValueError:return None
        if not numbers:return None
        sign=-1 if parts[0].startswith('-') else 1
        number=sign*sum(abs(n)/60**i for i,n in enumerate(numbers))
        if hours:number*=15
    else:return None
    return number if math.isfinite(number) else None

@functools.lru_cache(maxsize=4096)
def _constellation(ra,dec):
    from astropy import units
    from astropy.coordinates import SkyCoord, get_constellation
    return str(get_constellation(SkyCoord(ra=ra*units.deg,dec=dec*units.deg)))

def constellation(values):
    """Full constellation name from RA/DEC (degrees) or OBJCTRA/OBJCTDEC; '' when unknown."""
    try:
        ra,dec=_angle(values.get('RA')),_angle(values.get('DEC'))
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

_DERIVED=('camera','imagetype','gain','binning','year','tag','constellation','otype','plan','kind')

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
        otype=str(meta.get('otype') or ''),plan=str(meta.get('plan') or ''))
    if group:result['kind']=formats.GROUPS[group]['label']
    return result

def fields(meta,name,aliases=None,styled=False,formula=None):
    values=dict(meta.get('headers',{}),**{k:v for k,v in meta.items() if k!='headers'})
    values.update(filename=name,basename=Path(name).stem,extension=Path(name).suffix,realTelescope=meta.get('telescope',''),size=meta.get('size',0))
    # Old layouts (no style) get no derived values at all, exactly as before the new fields.
    if styled:values.update(_derived(values,meta,name,formula is None or 'constellation' in formula))
    values['telescope']=(aliases or {}).get(meta.get('telescope'),meta.get('telescope','Неизвестен телескоп'))
    if styled:values={k:(None if v=='' else v) for k,v in values.items()}
    return values

def render(formula,meta,name,aliases=None,styled=False):
    values=fields(meta,name,aliases,styled,formula)
    if '{' in formula:
        # Derived values must win over raw meta keys of the same name (e.g. tag is a dict there).
        derived={k:values[k] for k in _DERIVED if k in values} if styled else {}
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
    return Path(*[component(render(level['formula'],meta,name,styled=styled)) for level in layout['levels']])/file
