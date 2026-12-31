"""Revision-aware RAM index. One pass per change, O(1) folder statistics thereafter."""
import datetime as dt, json, threading, time
from Backend.Fits.images import finite

def blank():return dict(files=0,frames=0,exposure=0,bytes=0,exposureUnknown=0,framesUnknown=0,metadataIncomplete=0,stacks=0,knownExposureFrames=0,firstObservation=None,lastObservation=None,created=None,info={},tagKeys={},tag=None)
def accumulate(out,row):
    m=row['meta'];frames=max(1,int(finite(m.get('frames'),1)));exp=finite(m.get('totalExposure'))
    out['files']+=1;out['frames']+=frames;out['bytes']+=row['size'];out['stacks']+=m.get('kind')=='stack'
    out['exposure']+=max(0,exp or 0);out['exposureUnknown']+=exp is None;out['framesUnknown']+=m.get('framesKnown') is False
    out['metadataIncomplete']+=bool(m.get('missingFields') or m.get('indexProblem'));out['knownExposureFrames']+=frames if exp is not None else 0
    dates=m.get('sourceNights') or [m.get('night') or m.get('observed','')[:10]]
    for stamp in dates:
        if stamp:out['firstObservation']=min(out['firstObservation'] or stamp,stamp);out['lastObservation']=max(out['lastObservation'] or stamp,stamp)
    stamp=m.get('created') or dt.datetime.fromtimestamp(row['mtime']/1e9,dt.timezone.utc).isoformat()
    out['created']=max(out['created'] or stamp,stamp)
    # Beta 1.3 UI: data tag summary (uniform tag, or mixed).
    tag=m.get('tag');out.setdefault('tagKeys',{})[json.dumps(tag,sort_keys=True) if tag else '']=1;out['tag']=tag
    for key in ('object','telescope','filter','sensor','resolution','telescopes'):
        values=m.get(key,[]);values=values if isinstance(values,list) else [values]
        out['info'].setdefault(key,set()).update(str(v) for v in values if v)

def group_details(group, kind, meta=None, *, building=False, stale=False):
    return dict(kind=kind,files=group['files'],stacks=group['stacks'],frames=group['frames'] if kind!='frame' else None,exposure=(meta or {}).get('exposure'),
        totalExposure=group['exposure'] if not group['files'] or group['exposureUnknown']<group['files'] else None,
        dateKind='observation' if kind in ('frame','dark','flat','bias','stack','day','night') else 'modified',firstObservation=group['firstObservation'],lastObservation=group['lastObservation'],created=group['created'],
        minimumExposure=bool(group['exposureUnknown']),minimumFrames=bool(group['framesUnknown']),unknownExposure=group['exposureUnknown'],metadataIncomplete=group['metadataIncomplete'],building=building,stale=stale,
        tag=_tag_summary(group))

def _tag_summary(group):
    keys=set(group.get('tagKeys') or ())
    if not keys or keys=={''}:return None
    return group.get('tag') if len(keys)==1 else 'mixed'


class BrowseIndex:
    def __init__(self,catalog):self.catalog=catalog;self.lock=threading.RLock();self.cache={}
    def get(self,archive):
        root=next((entry for entry in self.catalog.settings.value['archives'] if entry['id']==archive),{})
        if root.get('sharedSource'):
            return dict(revision=0,rows=[],files={},groups={'':blank()},children={})
        with self.lock:
            old=self.cache.get(archive)
            if old and time.monotonic()-old.get('validated',0)<.2:return old
            with self.catalog.store.db() as db:row=db.execute('SELECT revision FROM archive_revision WHERE archive=?',(archive,)).fetchone()
            revision=row[0] if row else 0
            if old:old['validated']=time.monotonic()
            if old and (old['revision']==revision or self.catalog.index_status(archive)['building'] and time.monotonic()-old['time']<1):return old
            # Storage.dll reads the rows and adds up every folder in one snapshot (Rust/Storage/src/browse.rs,
            # the same rules as accumulate above; Tools/check_browse.py compares the two).
            rows,groups,children=self.catalog.store.engine.browse(archive)
            by_rel={row['relative']:row for row in rows}
            value=dict(revision=revision,time=time.monotonic(),validated=time.monotonic(),rows=rows,files=by_rel,groups=groups,children=children);self.cache[archive]=value;return value
    def build(self,rows):
        """groups and children of rows in Python: the reference for Tools/check_browse.py."""
        groups={'':blank()};children={}
        for row in rows:
            rel=row['relative'];parents=['']+['/'.join(rel.split('/')[:i]) for i in range(1,len(rel.split('/'))) ]
            for parent in parents:accumulate(groups.setdefault(parent,blank()),row)
            for parent in parents:
                tail=rel[len(parent)+1:] if parent else rel;child=(parent+'/' if parent else '')+tail.split('/')[0]
                children.setdefault(parent,set()).add(child)
        for group in groups.values():group['info']={k:', '.join(sorted(v)) for k,v in group['info'].items()}
        return groups,children
    def group(self,archive,relative=''):return self.get(archive)['groups'].get(relative.replace('\\','/').strip('/'),blank())
    def details(self,archive,relative,kind='folder'):
        rel=relative.replace('\\','/').strip('/');cache=self.get(archive);row=cache['files'].get(rel);group=blank()
        if row:accumulate(group,row)
        else:group=cache['groups'].get(rel,group)
        state=self.catalog.index_status(archive)
        return group_details(group,kind,row['meta'] if row else None,building=state['building'],stale=state['stale'])
    def beneath(self,archive,relative=''):
        """What the sums of the folders directly in `relative` do not hold: {folder: dict(nights, taken, approved, excluded, review, all)}; taken: the date of its last frame."""
        start=relative+'/' if relative else '';found={}
        for rel,row in self.get(archive)['files'].items():
            if not rel.startswith(start) or '/' not in rel[len(start):]:continue
            one=found.setdefault(start+rel[len(start):].split('/',1)[0],dict(nights=set(),taken='',approved=0,excluded=0,review=0,all=0))
            meta=row['meta'];one['all']+=1;one['taken']=max(one['taken'],str(meta.get('observed') or '')[:10]);one['nights'].update(n for n in meta.get('sourceNights') or [meta.get('night')] if n)
        with self.catalog.store.db() as db:  # asked anew: a judgement does not change the records
            for rel,decision in db.execute("SELECT f.relative,d.decision FROM decisions d JOIN files f ON f.id=d.file WHERE f.archive=? AND f.deleted=0 AND f.relative>=? AND f.relative<?",(archive,start,relative+'0' if relative else '\U0010ffff')):
                one=found.get(start+rel[len(start):].split('/',1)[0])
                if one and decision in one:one[decision]+=1
        for one in found.values():one['nights']=len(one['nights'])
        return found
    def last_stacks(self,objects):
        """{object: id of its newest stack that is not excluded}, from all own archives."""
        with self.catalog.store.db() as db:
            return {name:ident for name,ident,_ in db.execute("SELECT f.c_object,f.id,max(coalesce(json_extract(f.meta,'$.created'),'')) FROM files f LEFT JOIN decisions d ON d.file=f.id "
                "WHERE f.deleted=0 AND f.archive NOT GLOB 'remote-*' AND f.c_kind='stack' AND coalesce(d.decision,'')<>'excluded' AND f.c_object IN (SELECT value FROM json_each(?)) GROUP BY f.c_object",(json.dumps(sorted(objects)),))}
