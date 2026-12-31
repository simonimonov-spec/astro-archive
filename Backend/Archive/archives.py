"""Model of user-created archives: storage kind, default import mode and routing by type."""
from __future__ import annotations
import re
from pathlib import Path
from Backend.Foundation.home import HOME

STORAGE=('folder','program','reference')
IMPORT=('copy','move')
TYPES=('frames','stacks','photos')
KINDS=dict(frame='frames',stack='stacks',photo='photos')
PROGRAM_ARCHIVES=HOME/'Archives'

def normalize(archive:dict,strict:bool=False)->dict:
    """Fill defaults on an archive record. Plugin fields are never touched.
    Loading (``strict`` False) never raises: an invalid template is dropped.
    Saving (``strict`` True) refuses it."""
    ident=archive.get('id')
    archive.setdefault('type',ident if ident in TYPES else 'frames')
    archive.setdefault('storage','folder')
    archive.setdefault('importDefault','copy')
    if archive.get('template') in (None,''):archive.pop('template',None)  # no template chosen
    elif not isinstance(archive['template'],str):
        if strict:raise ValueError('Непознат шаблон.')
        archive.pop('template',None)
    foreign=archive.get('sharedSource') or archive.get('ownerPlugin') or str(ident or '').startswith(('shared-','plugin-'))
    if 'accepts' not in archive and archive.get('template') and not foreign:
        from Backend.Archive import templates
        built=templates.TEMPLATES.get(archive['template'])
        archive['accepts']=list(built['accepts']) if built else None
    archive.setdefault('accepts',None)
    return archive

def _safe_name(archive):
    name=re.sub(r'[<>:"/\\|?*\x00-\x1f]','_',str(archive.get('name') or '')).strip(' .')
    if not name and str(archive.get('name') or '').strip():raise ValueError('Невалидно име на архива.')
    if not name or name.upper() in ('CON','PRN','AUX','NUL') or re.fullmatch(r'(COM|LPT)\d',name.upper()):
        name=re.sub(r'[^\w.-]','_',str(archive.get('id') or 'archive')).strip(' .')
    name=name[:80].rstrip(' .')
    if not name or set(name)<={'.'}:raise ValueError('Невалидно име на архива.')
    return name

def _strict_child(path,base):
    path=Path(path).resolve();base=Path(base).resolve()
    return path!=base and path.is_relative_to(base)

def validate_storage(archive:dict)->dict:
    if archive.get('storage') not in STORAGE:raise ValueError('Непознат начин на съхранение на архива.')
    if archive.get('importDefault') not in IMPORT:raise ValueError('Непознат начин на внасяне: избери копиране или преместване.')
    if archive['storage']=='program':
        base=Path(PROGRAM_ARCHIVES)
        current=archive.get('path')
        if not (current and _strict_child(current,base)):
            target=base/_safe_name(archive)
            if not _strict_child(target,base):raise ValueError('Името на архива води извън папката на програмата.')
            archive['path']=str(target)
        Path(archive['path']).mkdir(parents=True,exist_ok=True)
    elif archive['storage']=='reference':
        archive['path']=archive.get('path') or ''
    return archive

def needs_first_archive(archives:list)->bool:
    """First start: no usable archive yet. Hidden, plugin and shared archives are ignored; the rest
    must all be empty slots (no path, storage neither 'program' nor 'reference'). The UI mirrors this
    rule in archive-create.js (needsFirstArchive)."""
    for a in archives or []:
        if not isinstance(a,dict):continue
        ident=str(a.get('id') or '')
        if a.get('hidden') or a.get('ownerPlugin') or a.get('sharedSource') or ident.startswith(('plugin-','shared-')):continue
        if a.get('path') or a.get('storage') in ('program','reference'):return False
    return True

def archive_for(archives:list,kind:str)->str:
    """Default archive for a kind. Plugin, shared and (Stage 1) reference archives are never chosen
    automatically; a forced archive is handled by the callers."""
    wanted=KINDS.get(kind)
    for a in archives:
        if a.get('type')!=wanted or a.get('hidden') or a.get('ownerPlugin') or a.get('sharedSource'):continue
        if a.get('storage','folder') not in ('folder','program') or not a.get('path') or a.get('template')=='calibration':continue
        return a['id']
    if kind in ('dark','flat','bias'):raise ValueError('Няма архив за dark, flat и bias. Създай го от „Нов архив“ › „Калибрация“.')
    raise ValueError('Няма архив за '+{'frame':'кадри','stack':'стакове','photo':'снимки'}.get(kind,str(kind))+'. Създай архив от Настройки.')
