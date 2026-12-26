"""What was kept with each accepted stack: its settings, measurements, commands, frames and Siril's log.

A short part also travels in the archive with the stack; this is the whole of it, in the plugin's own folder."""
from __future__ import annotations
import json,os,re,shutil,time
from pathlib import Path

class History:
    def __init__(self,folder):self.folder=Path(folder);self.index=self.folder/'index.json';self.cache=None;self.last=None
    def rows(self)->list[dict]:
        if self.cache is None:
            try:self.cache=json.loads(self.index.read_text(encoding='utf-8'))
            except (OSError,ValueError):self.cache=[]
        return self.cache
    def add(self,taken,row,result,commands,table,log)->None:
        ident=re.sub(r'[^\w-]','_',str(taken['id']));self.folder.mkdir(parents=True,exist_ok=True)
        head=dict(id=ident,archiveId=taken.get('archiveId',''),relativePath=taken.get('relativePath',''),object=row['object'],night=row['night'],telescope=row['telescope'],filter=row.get('filter',''),
                  frames=len(result['usedIds']),all=len(row['ids']),exposure=row.get('exposure'),metrics=result['metrics'],groups=result['groups'],accepted=time.time())
        self.write(self.folder/(ident+'.json'),dict(head,settings=result['settings'],rejected=result['rejected'],siril=result['siril'],seconds=result['seconds'],commands=commands,table=table))
        if Path(log).is_file():shutil.copyfile(log,self.folder/(ident+'.log'))
        self.cache=[head]+[r for r in self.rows() if r['id']!=ident];self.write(self.index,self.cache)
    @staticmethod
    def write(path,value):
        temp=path.with_suffix('.tmp');temp.write_text(json.dumps(value,ensure_ascii=False),encoding='utf-8');os.replace(temp,path)
    def read(self,ident)->dict:
        if not any(r['id']==ident for r in self.rows()):raise ValueError('Избери стак от списъка.')
        if not self.last or self.last['id']!=ident:self.last=json.loads((self.folder/(ident+'.json')).read_text(encoding='utf-8'))
        return self.last
