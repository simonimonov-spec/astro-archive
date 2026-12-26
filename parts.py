"""The work folder of one night: groups of frames, their results, and the results of each attempt.

Only files are moved or copied inside the plugin-owned session; links are never created,
so the host can always clean the session afterwards."""
from __future__ import annotations
import json,math,os,shutil
from pathlib import Path
from .engine import MIN_GROUP

def split(ids:list,options:dict)->list[list]:
    """Groups of neighbouring frames, equal to within one frame: neighbours are the least turned to one another, so
    their aligned frames are the smallest."""
    count=len(ids);mode=options['split']
    number=1 if mode=='none' else min(options['groups'],max(1,count//MIN_GROUP)) if mode=='count' else math.ceil(count/options['chunkSize'])
    base,extra=divmod(count,number);result=[];at=0
    for index in range(number):
        size=base+(index<extra);result.append(list(ids[at:at+size]));at+=size
    return result

def part_name(index:int)->str:return f'part_{index:02d}'

def place(folder,name:str,sources:list[dict])->list[dict]:
    """Move the staged copies into <name>/source, numbered from 1; returns [dict(id, number, name)]."""
    folder=Path(folder);target=folder/name/'source';target.mkdir(parents=True,exist_ok=True);members=[]
    for local,source in enumerate(sources,1):
        new=f'input_{local:06d}.fit';os.replace(folder/'source'/source['name'],target/new)
        members.append(dict(id=source['id'],number=local,name=new))
    return members

def prepare_merge(folder,part_names:list[str])->None:
    """Copy every group's stack into merge/source/part_XX.fit (fresh each time)."""
    folder=Path(folder);merge=folder/'merge'
    if merge.exists():remove_links(merge);shutil.rmtree(merge)
    (merge/'source').mkdir(parents=True)
    for name in part_names:
        result=folder/name/'result.fit'
        if not result.is_file():raise ValueError('Групата '+name+' няма готов стак.')
        shutil.copyfile(result,merge/'source'/(name+'.fit'))

def remove_links(folder)->int:
    """Siril's convert links light_XXXXX.fit to the copies. Remove only the links (never
    their targets) so the host can clean the workspace. Returns how many were removed."""
    removed=0
    for parent,dirs,names in os.walk(folder,followlinks=False):
        for name in dirs+names:
            path=Path(parent)/name
            if path.is_symlink() or getattr(path,'is_junction',lambda:False)():
                try:path.unlink()
                except (IsADirectoryError,PermissionError):os.rmdir(path)
                removed+=1
    return removed

def own(folder)->Path:
    folder=Path(folder)
    if folder.name!='merge' and not folder.name.startswith('part_'):raise ValueError('Не е папка на група.')
    return folder

def reset(folder)->None:
    """An empty folder for a group: nothing of an earlier or interrupted run stays."""
    folder=own(folder)
    if folder.exists():remove_links(folder);shutil.rmtree(folder)
    (folder/'source').mkdir(parents=True)

def sequence_files(folder,sequence):
    """The files of one Siril sequence: <name>_00001.fit … and <name>_.seq."""
    return [p for p in Path(folder).iterdir() if p.name.startswith(sequence) and p.name[len(sequence):].lstrip('_').partition('.')[0].isdigit()]

def clean(folder,keep_sequence:str='')->None:
    """After a run only the stack, its rejection map, the log and Siril's small sequence files stay, and with
    ``keep_sequence`` the aligned frames, for a quick new attempt."""
    folder=own(folder);kept=set()
    if keep_sequence:
        kept={p.name for p in sequence_files(folder,keep_sequence)}
        if not keep_sequence.startswith('r_'):kept.add('source')  # without alignment they can be links to the copies
    if 'source' not in kept:remove_links(folder)
    for path in folder.iterdir():
        if path.name in kept or path.is_file() and (path.suffix in ('.seq','.log','.ssf') or path.name.startswith('result')):continue
        shutil.rmtree(path) if path.is_dir() else path.unlink()

def rejection_map(folder)->Path|None:
    return next(iter(sorted(Path(folder).glob('result*rejmap.fit'))),None)

def attempt_name(number:int)->str:return f'attempt_{number:02d}'

def keep_attempt(folder,number:int,runs:list[str],frames:list[dict],needed:bool)->dict:
    """The result of an attempt in a folder of its own: the stack and the map of the last of the ``runs``, the logs
    and commands of all of them, and the table of the frames. ``needed``: the last run's stack is also the stack of a
    group and stays there. Returns the relative paths of its pictures."""
    folder=Path(folder);last=folder/runs[-1];target=folder/attempt_name(number)
    if target.exists():shutil.rmtree(target)
    target.mkdir();found=rejection_map(last);out=dict(relative=target.name+'/result.fit',map='')
    (shutil.copyfile if needed else os.replace)(last/'result.fit',target/'result.fit')
    if found:shutil.copyfile(found,target/'rejmap.fit');out['map']=target.name+'/rejmap.fit'
    for name,joined in (('siril.log','siril.log'),('commands.ssf','commands.txt')):
        with (target/joined).open('w',encoding='utf-8') as output:
            for run in runs:
                source=folder/run/name
                if source.is_file():output.write(f'# {run}\n'+source.read_text(encoding='utf-8',errors='replace')+'\n')
    (target/'frames.json').write_text(json.dumps(frames,ensure_ascii=False),encoding='utf-8')
    if last.name=='merge':remove_links(last);shutil.rmtree(last)
    return out

def copy_masters(session,part)->None:
    for master in Path(session).glob('master-*.fit'):shutil.copyfile(master,Path(part)/master.name)
