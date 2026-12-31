"""Quality metrics and conservative artifact indications; no photometry workflow."""
from __future__ import annotations
import json, re, threading, time, uuid
from pathlib import Path
from Backend.Foundation.runtime import parallel, atomic_json, read_json
from Backend.Archive.foreign import is_foreign
from Backend.Fits.images import pixels, metadata
from Backend.Analysis.grading import VERSION as STANDARD_VERSION, standard_review

VERSION='quality-6-gaussian-green-1'

NOISE_NOTE='Оценки от наличния стак. Мъглявини, градиенти, разтягане и шумопотискане влияят на резултата; броят входни кадри не се възстановява от пикселите.'

def measure(argument):
    ident,path,kind,*extra=argument
    detector=extra[0] if extra else None
    import numpy as np
    from Core.imaging_native import frame_statistics,frame_spatial
    from Backend.Analysis.psf import analysis_plane,background_statistics,detect_stars,detection_settings,angular_scale,saturation_level
    data,header,shape=pixels(path);image,channel,measured=analysis_plane(data,header)
    # Pixel statistics, the noise map, background variation and the trail search run in
    # Imaging.dll (Rust/Imaging/src/quality.rs) with the numbers numpy and SciPy gave.
    pixel=frame_statistics(image,grid=kind=='stacks')
    if pixel['validPixels']<100:raise ValueError('Недостатъчно валидни пиксели.')
    background,noise=background_statistics(measured)
    settings=detection_settings(detector);stars,candidates=detect_stars(image,background,noise,settings,saturation=saturation_level(header,image,pixel['maximum']))
    unsaturated=[star for star in stars if not star.get('saturated')]
    metric=lambda key:float(np.mean([star[key] for star in unsaturated])) if unsaturated else None
    fwhm,fwhmy=metric('fwhm'),metric('fwhmY')
    # The detector orders stars by the Gaussian integral, up to a constant.
    bright_stars = unsaturated[:12]
    bright_signal = float(np.median([star['amplitude'] * star['fwhm'] * star['fwhmY']
                                    for star in bright_stars])) if len(bright_stars) == 12 else None
    result=dict(id=ident,width=shape[1],height=shape[0],stars=len(stars),fittedStars=len(stars),
        measuredStars=len(unsaturated),saturatedStars=len(stars)-len(unsaturated),candidates=candidates,starList=stars[:256],
        fwhm=fwhm,fwhmY=fwhmy,hfr=metric('hfr'),roundness=fwhmy/fwhm if fwhm and fwhmy else None,
        eccentricity=metric('eccentricity'),weightedFwhm=None,peakSnr=metric('peakSnr'),
        background=metric('background') if unsaturated else background,skyMedian=background,noise=noise,
        brightStarSignal=bright_signal,
        mean=pixel['mean'],stdDev=pixel['stdDev'],minimum=pixel['minimum'],maximum=pixel['maximum'],
        validPixels=pixel['validPixels'],invalidPixels=pixel['invalidPixels'],measurementChannel=channel,
        measurementModel='Gaussian',detectionSettings=settings,pixelScale=angular_scale(header),
        warnings=[],transform=None,registrationRms=None,matchedStars=0,shiftX=None,shiftY=None,rotation=None,scale=None)
    if not unsaturated:result['warnings'].append(dict(type='no-psf',severity='high',confidence='measured',message='Няма надеждно измерени ненаситени звезди. FWHM не се заменя с нула. Провери кадъра.'))
    # Spatial diagnostics operate on a reduced image and only propose review: the local
    # background is subtracted so bright stars and broad sky do not set a narrow trail's cutoff.
    spatial=frame_spatial(image,background,noise)
    result['backgroundVariation']=spatial['backgroundVariation'];result['darkFraction']=spatial['darkFraction']
    if spatial['track']:result['warnings'].append(dict(type='bright-track', severity='high', confidence='candidate',
                                       message='Възможна ярка линейна следа. Провери кадъра.'))
    if result['darkFraction']>.15:result['warnings'].append(dict(type='obstruction',severity='high',confidence='candidate',message='Голяма тъмна област: възможно препятствие или реална структура.'))
    if kind=='stacks':result['noiseMap']=dict(pixel['noiseMap'],note=NOISE_NOTE)
    return result

COMPARED=slice(20,100)  # the brightest stars are often cut off, the faint ones are found or lost by chance

def centre_stars(path,side=None):
    """The stars of the central ``side`` pixels of a stack's image: what the framing or the thin edges cannot change."""
    import numpy as np
    from Backend.Analysis.psf import analysis_plane,background_statistics,detect_stars,angular_scale
    data,header,shape=pixels(path);plane,_,_=analysis_plane(data,header)
    filled=plane>0;rows,columns=np.flatnonzero(filled.any(axis=1)),np.flatnonzero(filled.any(axis=0))
    if not len(rows):raise ValueError('Стакът е празен.')
    y,x=(rows[0]+rows[-1])//2,(columns[0]+columns[-1])//2
    half=max(64,int(side or min(len(rows),len(columns))/2)//2)
    area=np.ascontiguousarray(plane[max(0,y-half):y+half,max(0,x-half):x+half])
    background,noise=background_statistics(area);stars,_=detect_stars(area,background,noise)
    return dict(width=area.shape[1],height=area.shape[0],shape=shape,background=float(background),noise=float(noise),starList=stars,scale=angular_scale(header))

def signal_ratio(stars,other):
    """How many times the star signal to noise of ``other`` is that of ``stars``: the median ratio of the same stars'
    brightness, matched by position, over the ratio of the noise. None when the two images do not match."""
    import numpy as np
    from Backend.Analysis.alignment import register,project
    found=register(stars,other)
    if found is None or not (stars['noise']>0 and other['noise']>0):return None
    mine=stars['starList'][COMPARED];there=np.array([(s['x'],s['y']) for s in other['starList']],float);ratios=[]
    for star,place in zip(mine,project(found[0],[(s['x'],s['y']) for s in mine])):
        away=np.hypot(*(there-place).T);near=int(away.argmin())
        if away[near]<2:ratios.append(other['starList'][near]['amplitude']/star['amplitude'])
    return float(np.median(ratios)*stars['noise']/other['noise']) if len(ratios)>=10 else None

def measure_centre(path,side=None,others=()):
    """FWHM, roundness and star signal to noise in the centre of a work result. ``others``: files with the same
    sky; "against" gives, for each, its signal to noise relative to this one, measured on the same stars."""
    import numpy as np
    found=centre_stars(path,side);stars=found['starList'];noise=found['noise'];clean=[s for s in stars if not s.get('saturated')]
    mean=lambda key:float(np.mean([s[key] for s in clean])) if clean else None
    fwhm,narrow=mean('fwhm'),mean('fwhmY');bright=[s['amplitude'] for s in (stars[COMPARED] if len(stars)>=40 else stars)]
    return dict(width=found['shape'][1],height=found['shape'][0],side=min(found['width'],found['height']),stars=len(stars),fwhm=fwhm,roundness=narrow/fwhm if fwhm and narrow else None,
                background=found['background'],noise=noise,snr=float(np.exp(np.mean(np.log(bright)))/noise) if len(bright)>=10 and noise>0 else None,
                pixelScale=found['scale'],against=[signal_ratio(found,centre_stars(other,side)) for other in others])

def measure_safe(argument):
    try:return measure(argument)
    except Exception as error:return unmeasured(argument[0],error,'unreadable')

def unmeasured(ident,error,kind):
    return dict(id=ident,error=str(error),warnings=[dict(type=kind,severity='high',confidence='confirmed',message=str(error))],starList=[],stars=0,transform=None)

def wcs_alignment(source,target):
    """Use existing celestial WCS; reject fields that need a nonlinear warp."""
    if not all(m.get('headers',{}).get('CTYPE1') and m.get('headers',{}).get('CTYPE2') for m in (source,target)):return None
    from Core.imaging_native import wcs_align
    w,h=source.get('width',1),source.get('height',1)
    try:found=wcs_align(source.get('headers',{}),target.get('headers',{}),w,h)
    except (TypeError,ValueError):found={'fallback':'value'}  # NaN or other value JSON cannot carry
    # Imaging.dll handles TAN/TAN-SIP (every WCS in the archives); astropy the rest
    if not isinstance(found,dict):return None if found is None else (*found,0)
    import numpy as np
    from Backend.Analysis.alignment import similarity
    from astropy.wcs import WCS
    from astropy.io import fits
    a=WCS(fits.Header(source.get('headers',{}))).celestial;b=WCS(fits.Header(target.get('headers',{}))).celestial
    if not a.has_celestial or not b.has_celestial:return None
    positions=np.array([[x,y] for y in (0,h/2,h-1) for x in (0,w/2,w-1)],float)
    mapped=b.all_world2pix(a.all_pix2world(positions,0),0)
    if not np.all(np.isfinite(mapped)):return None
    matrix=similarity(positions,mapped);fitted=positions@matrix[:2,:2].T+matrix[:2,2]
    rms=float(np.sqrt(np.mean(np.sum((fitted-mapped)**2,axis=1))))
    return (matrix,rms,0) if rms<=.5 else None

def align_safe(argument):
    from Backend.Analysis.alignment import register
    ident,source,target=argument
    try:
        aligned=register(source,target)
    except (ValueError,ArithmeticError):aligned=None
    if aligned is not None:return (*aligned,'stars')
    try:
        aligned=wcs_alignment(source,target)
        return (*aligned,'WCS') if aligned is not None else None
    except (ValueError,ArithmeticError):return None

class Quality:
    def __init__(self,catalog,jobs):
        self.catalog=catalog;self.store=catalog.store;self.jobs=jobs;self.results={}
        self.reports=self.store.folder/'Reports';self.history_path=self.reports/'history.json'
        self.history_guard=threading.RLock();self.history_entries=None
    @staticmethod
    def _ident(value):
        ident=str(value or '')
        if not re.fullmatch('[a-f0-9]{32}',ident):raise ValueError('Невалиден анализ.')
        return ident
    def _entries(self):
        with self.history_guard:
            if self.history_entries is None:
                data=read_json(self.history_path,None)
                rows=data.get('entries',[]) if isinstance(data,dict) else []
                self.history_entries=[e for e in rows if isinstance(e,dict) and isinstance(e.get('id'),str) and re.fullmatch('[a-f0-9]{32}',e.get('id',''))]
            return list(self.history_entries)
    def _store_entries(self,entries):
        with self.history_guard:
            self.history_entries=list(entries);atomic_json(self.history_path,dict(version=1,entries=self.history_entries))
    def _entry(self,result,name,auto=False):
        frames=result.get('frames') or []
        def values(key):return sorted({(row.get('meta') or {}).get(key) for row in frames if (row.get('meta') or {}).get(key)})
        return dict(id=result['id'],name=str(name).strip()[:160],auto=bool(auto),created=float(result.get('created') or time.time()),
            kind=result.get('kind','frames'),mode='quality',objects=values('object'),nights=values('night'),frames=len(frames),algorithm=result.get('algorithm',''))
    def _standard_review(self, result):
        settings = self.catalog.settings.value.get('preferences', {}).get('customization', {}).get('analysis', {})
        standard_review(result['frames'], settings)
        result['standardAlgorithm'] = STANDARD_VERSION

    def load(self,ident,compact=False):
        ident=self._ident(ident);result=self.results.get(ident)
        if result is None:
            path=self.reports/(ident+'.json')
            if not path.is_file():raise ValueError('Анализът не е намерен. Възможно е записът да е изтрит.')
            result=read_json(path,None)
            if not isinstance(result,dict) or not isinstance(result.get('frames'),list):raise ValueError('Файлът не съдържа анализ на качеството.')
            with self.store.db() as db:decisions={row['file']:row['decision'] for row in db.execute('SELECT file,decision FROM decisions')}
            for index,row in enumerate(result['frames'],1):
                row.setdefault('frameIndex',index)
                row['decision']=decisions.get(row.get('id'),row.get('decision'))
            if result.get('standardAlgorithm') != STANDARD_VERSION:
                self._standard_review(result)
            self.results[ident]=result
        if compact:return dict(result,frames=[{k:v for k,v in row.items() if k not in ('starList','noiseMap')} for row in result['frames']])
        return result
    def _remove_report(self, ident):
        with self.history_guard:
            for path in (self.reports / (ident + '.json'),):
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
            self.results.pop(ident, None)

    def history(self):
        entries=self._entries();valid=[e for e in entries if (self.reports/(e['id']+'.json')).is_file()]
        if len(valid)!=len(entries):self._store_entries(valid)
        return dict(entries=sorted(valid,key=lambda e:float(e.get('created') or 0),reverse=True))
    def save(self,ident,name):
        ident=self._ident(ident);name=str(name or '').strip()
        if not name:raise ValueError('Въведи име на записа.')
        entry=self._entry(self.load(ident),name,False)
        entries=[e for e in self._entries() if e.get('id')!=ident]
        entries.append(entry);self._store_entries(entries);return entry
    def autosave(self,result):
        ident=result['id'];frames=result.get('frames') or []
        objects=sorted({(row.get('meta') or {}).get('object') for row in frames if (row.get('meta') or {}).get('object')})
        nights=sorted({(row.get('meta') or {}).get('night') for row in frames if (row.get('meta') or {}).get('night')})
        name='Последен анализ · '+(' · '.join(objects[:2]) or 'Качество')+((' · '+nights[-1]) if nights else '')
        entries=[]
        for entry in self._entries():
            if entry.get('id')==ident:continue
            if entry.get('auto'):
                self._remove_report(entry['id'])
                continue
            entries.append(entry)
        entries.append(self._entry(result,name,True));self._store_entries(entries);return entries[-1]
    def delete(self,ident):
        ident=self._ident(ident);entries=[e for e in self._entries() if e.get('id')!=ident]
        self._store_entries(entries)
        self._remove_report(ident)
        return dict(deleted=True,id=ident)
    def run(self,ids,cancel,progress,force=False,kind='frames',detector=None):
        import numpy as np
        from Backend.Analysis.alignment import displayed_transform
        from Backend.Analysis.psf import detection_settings
        detector=detection_settings(detector);detector_key=json.dumps(detector,sort_keys=True,separators=(',',':'))
        records=sorted([self.catalog.record(i) for i in dict.fromkeys(ids)],key=lambda row:(row['meta'].get('observed',''),row['relative'],row['id']))
        needed=[];results={};signatures={}
        max_pixels = 0
        def told(low, high, number, count, text):
            """Part low–high of the bar, `number` of `count` frames through."""
            progress(low + (high - low) * number // max(1, count), 100, f'{text} · {number}/{count}')
        with self.store.db() as db:  # opened once: opening it takes longer than reading a frame's result
            for number, row in enumerate(records):
                told(0, 15, number, len(records), 'Преглед на готовите измервания')
                if hasattr(cancel, 'checkpoint'):
                    cancel.checkpoint()
                if cancel.is_set():
                    raise InterruptedError()
                try:
                    elsewhere = is_foreign(row['archive'])  # brought only if it is to be measured, when its turn comes
                    path=self.catalog.place(row['id']);stat=None if elsewhere else path.stat()
                    if stat and not row.get('shared') and (stat.st_size,stat.st_mtime_ns)!=(row['size'],row['mtime']):
                        self.catalog.put(row['archive'],path,metadata(path));row.update(self.catalog.record(row['id']))
                except (OSError,ValueError) as error:
                    results[row['id']]=unmeasured(row['id'],error,'unavailable');continue
                signature=f"{VERSION}:{kind}:{detector_key}:{row['size']}:{row['mtime']}";signatures[row['id']]=signature
                saved=db.execute('SELECT result FROM measurements WHERE file=? AND signature=?',(row['id'],signature)).fetchone()
                if saved and not force:results[row['id']]=json.loads(saved[0])
                else:
                    needed.append((row['id'],str(path),kind,{k:v for k,v in detector.items() if k!='profile'}))
                    size = int(row['meta'].get('width') or 1) * int(row['meta'].get('height') or 1)
                    # the budget is 32 bytes a pixel, for a colour picture; one plane needs less than half of it
                    max_pixels = max(max_pixels, size // 2 if row['meta'].get('headers', {}).get('NAXIS') == 2 else size)
        settings = self.catalog.settings
        memory = getattr(cancel, 'memory_mb', settings.value['memoryMb'])
        limit = getattr(cancel, 'workers', settings.value['workers'])
        workers = settings.core.astro_core_analysis_workers(limit, memory, min(max_pixels, 2**64 - 1))
        if not workers:
            raise ValueError(f'Най-големият кадър надхвърля бюджета от {memory} MiB. Освободи памет или увеличи лимита в настройките.')
        middle = 15 + 75 * 20 * len(needed) // max(1, 20 * len(needed) + len(records))  # a frame is measured as long as 20 are aligned
        away = set()  # did not come from the other computer: asked for again the next time
        def measured(argument):
            try:
                self.catalog.path(argument[0], cancel)
            except (OSError, ValueError) as error:
                away.add(argument[0])
                return unmeasured(argument[0], error, 'unavailable')
            return measure_safe(argument)
        for number,(argument,result) in enumerate(parallel(measured,needed,workers,cancel,source=lambda item:item[1]),1):
            ident=argument[0];results[ident]=result
            if ident not in away:
                with self.store.db() as db:db.execute('INSERT OR REPLACE INTO measurements VALUES(?,?,?)',(ident,signatures[ident],json.dumps(result,ensure_ascii=False,allow_nan=False)))
            told(15, middle, number, len(needed), 'Измерване на кадрите')
        ordered=[dict(results[r['id']],name=Path(r['relative']).name,meta=r['meta'],sourceSize=r['size'],sourceMtime=r['mtime'],decision=r.get('decision')) for r in records]
        for index,row in enumerate(ordered,1):row['frameIndex']=index
        good=[r for r in ordered if not r.get('error')]
        groups={}
        for r in good:groups.setdefault((r['meta']['object'],r['meta']['telescope'],r['meta']['filter'],r['width'],r['height']),[]).append(r)
        aligned = 0
        for group in groups.values():
            maximum_stars=max(r['stars'] for r in group)
            eligible=[r for r in group if r.get('fwhm') and r['stars']>=maximum_stars/2 and len(r['starList'])>=6]
            reference=min(eligible,key=lambda r:(r['fwhm']*(3-2*r['stars']/max(1,maximum_stars)),r['frameIndex'])) if eligible else max(group,key=lambda r:r['stars'])
            try:own_wcs=wcs_alignment(reference['meta'],reference['meta'])
            except (ValueError,ArithmeticError):own_wcs=None
            alignment_by_id={reference['id']:(np.eye(3),0,len(reference['starList']),'stars' if len(reference['starList'])>=10 else 'WCS')} if len(reference['starList'])>=10 or own_wcs else {}
            arguments=[(r['id'],dict(r['meta'],starList=r['starList']),dict(reference['meta'],starList=reference['starList'])) for r in group if r is not reference]
            for (ident,_,_),alignment in parallel(align_safe,arguments,workers,cancel):
                alignment_by_id[ident]=alignment;aligned+=1
                told(middle, 90, aligned, len(good), 'Подравняване на кадрите')
            aligned+=1  # the reference
            for r in group:
                r['weightedFwhm']=r['fwhm']*(3-2*r['stars']/reference['stars']) if r.get('fwhm') and reference['stars'] else None
                r['reference']=reference['id'];r['referenceFrame']=reference['frameIndex']
                if cancel.is_set():raise InterruptedError()
                alignment=alignment_by_id.get(r['id'])
                if alignment:
                    matrix,rms,matched,method=alignment;r.update(transform=matrix.tolist(),registrationRms=rms,matchedStars=matched,alignmentMethod=method,
                        **displayed_transform(matrix,r['width'],r['height']))
                else:r['alignmentNote']='Няма общо координатно решение. Възможен отделен панел на мозайка; качеството се оценява независимо. Не участва в общото покритие.'
        token=uuid.uuid4().hex;result=dict(id=token,kind=kind,frames=ordered,created=time.time(),algorithm=VERSION,detector=detector,
            limitations=['Облаци, следи, препятствия и отражения са евристични предложения, а не сигурна физична класификация.','Независим Gaussian PSF: съпоставяй еднакви входни пиксели, канал, прагове и единици. Отделни фитове и открити звезди могат да се различават.'])
        self._standard_review(result)
        progress(90, 100, 'Записване на доклада')
        if hasattr(cancel,'before_report_write'):
            cancel.before_report_write()
        self.results[token]=result;atomic_json(self.store.folder/'Reports'/(token+'.json'),result,'frames');self.autosave(result)
        return result
    def coverage(self,result_id,cancel,progress,ids=None):
        from Backend.Analysis.coverage_products import CoverageProducts
        if not hasattr(self,'coverage_products'):self.coverage_products=CoverageProducts(self)
        return self.coverage_products.build(result_id,cancel,progress,ids)

    def coverage_image(self,key):
        from Backend.Analysis.coverage_products import CoverageProducts
        return CoverageProducts(self).image(key)

    def attach_coverage(self,result_id,stack_id):
        import shutil
        from Backend.Foundation.runtime import within,digest
        result=self.results[result_id];saved=Path(result.get('coveragePath',''))
        if not saved.is_file() or saved.parent!=self.store.folder/'Coverage':raise ValueError('Първо създай маска на покритието.')
        row=self.catalog.record(stack_id)
        if self.catalog.settings.archive(row['archive']).get('type')!='stacks' or row['meta']['kind']!='stack':raise ValueError('Избери стак от архива на стакове.')
        stack=self.catalog.path(stack_id);root=self.catalog.root(row['archive'])
        target=within(root,(stack.parent/(stack.stem+'.'+result_id[:8]+'.coverage.fits')).relative_to(root).as_posix(),existing=False)
        owned=False
        try:
            with target.open('xb') as output,saved.open('rb') as source:owned=True;shutil.copyfileobj(source,output,4*1024*1024)
            if digest(target)!=digest(saved):raise OSError('Маската не съвпада.')
            atomic_json(target.with_suffix('.json'),dict(stackId=stack_id,resultId=result_id,sourceIds=[r['id'] for r in result['frames']],map='frame-count-and-exposure'))
        except BaseException:
            if owned:target.unlink(missing_ok=True)
            raise
        return dict(path=str(target))
