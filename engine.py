"""Own CLI script builder and owned-process driver. No Siril modules imported."""
from __future__ import annotations
import collections,math,os,queue,re,shutil,subprocess,threading,time
from pathlib import Path

# Rejection of outlying pixels. The two numbers of a method are the ones Siril's own "stack ... rej" command
# takes: low and high sigma, the shares for percentile clipping, and for GESDT the greatest share of
# outliers and the significance (Rosner 1983).
METHODS=[('auto','Според броя (препоръчано)'),('w','Winsorized sigma'),('s','Sigma'),('m','Медианна sigma'),
         ('l','Linear fit'),('g','GESDT · над 50'),('p','Процентно · до 6'),('none','Без · само средно')]
PAIRS=dict(p=('percentLow','percentHigh'),g=('outliers','significance'))
NORMALIZE=[('addscale','Additive + scale'),('add','Additive'),('mulscale','Multiplicative + scale'),('mul','Multiplicative'),('none','Без нормализация')]
FRAMING=[('max','Цялото поле'),('min','Само общото поле'),('current','Като референтния кадър'),('cog','Центърът на всички')]
TRANSFORMS=[('homography','Homography'),('affine','Affine'),('similarity','Similarity'),('shift','Само отместване')]
SPLITS=[('none','Без групи'),('count','Равни групи'),('size','По брой кадри')]
STACKING=dict(normalize='addscale',reject='auto',sigmaLow=3.,sigmaHigh=3.,percentLow=.2,percentHigh=.1,outliers=.3,significance=.05)

def stacks_key(key):return 's'+key[0].upper()+key[1:]

DEFAULTS=dict(executable='',parallel=1,cpu=max(1,os.cpu_count() or 1),memory=.8,combine=False,keep=True,
              archive='',pattern='{object}_{night}_{telescope}_{frames}x{exposure}_{filter}',
              split='none',groups=2,chunkSize=100,
              debayer=True,registration=True,transform='homography',framing='max',background=False,
              drizzle=False,scale=1.,pixfrac=1.,rejmap=True,dark='',flat='',bias='',aiFilter=False,aiPercent=10.,overlap=False,feather=0,
              **STACKING,**dict({stacks_key(k):v for k,v in STACKING.items()},sReject='none'))

MIN_CHUNK=10;MAX_CHUNK=100000;MIN_GROUP=5;MAX_GROUPS=64
MAX_PARALLEL=16
RANGES=dict(scale=(.5,3),pixfrac=(.1,1),memory=(.05,.95),aiPercent=(0,90),
            **{name(k):v for name in (str,stacks_key) for k,v in dict(sigmaLow=(.1,10),sigmaHigh=(.1,10),percentLow=(.01,1),percentHigh=(.01,1),outliers=(.01,.5),significance=(.001,.5)).items()})
WHOLE=dict(cpu=(1,os.cpu_count() or 1),parallel=(1,MAX_PARALLEL),groups=(2,MAX_GROUPS),chunkSize=(MIN_CHUNK,MAX_CHUNK),feather=(0,2000))
CHOICES=dict(reject=METHODS,sReject=METHODS,normalize=NORMALIZE,sNormalize=NORMALIZE,framing=FRAMING,transform=TRANSFORMS,split=SPLITS)

def migrate(values):
    """The settings saved by V-2.3 and older, under their present names."""
    v=dict(values)
    if 'mosaic' in v:v.setdefault('framing','max' if v['mosaic'] else 'current')
    if v.get('rejection') is False:v.setdefault('reject','none')
    if 'split' not in v and type(v.get('chunkSize')) is int:
        v['split']='size' if v['chunkSize'] else 'none'
        if not v['chunkSize']:v.pop('chunkSize')
    return {k:x for k,x in v.items() if k in DEFAULTS}

def settings(values):
    result=dict(DEFAULTS,**{k:v for k,v in values.items() if k in DEFAULTS})
    for key,default in DEFAULTS.items():
        if type(default) is bool and type(result[key]) is not bool:raise ValueError('Невалидна отметка: '+key)
    for key,(low,high) in {**RANGES,**WHOLE}.items():
        value=result[key]
        if type(value) not in (int,float) or not low<=value<=high:raise ValueError(f'Стойността „{key}“ трябва да е от {low:g} до {high:g}.')
        if key in WHOLE:
            if value!=int(value):raise ValueError('Изисква се цяло число: '+key)
            result[key]=int(value)
    for key,choices in CHOICES.items():
        if result[key] not in dict(choices):raise ValueError('Непознат избор: '+key)
    for key in ('executable','dark','flat','bias','archive','pattern'):
        if not isinstance(result[key],str) or len(result[key])>1024 or any(c in result[key] for c in '\r\n\x00"'):raise ValueError('Невалидна стойност за '+key)
    if result['drizzle'] and not result['registration']:raise ValueError('Drizzle изисква подравняване.')
    return result

def allocation(options,count):
    """A fixed batch budget: no worker inherits the full machine allocation."""
    o=settings(options)
    workers=max(1,min(o['parallel'],o['cpu'],MAX_PARALLEL,max(1,count),math.floor(o['memory']/.05+1e-9)))
    base,extra=divmod(o['cpu'],workers)
    return [dict(cpu=base+(slot<extra),memory=o['memory']/workers) for slot in range(workers)]

def isolated_config(folder):
    """Use a workspace-owned init file; concurrent CLIs never write shared prefs."""
    target=Path(folder)/'siril-worker.ini'
    if not target.exists():
        base=Path(os.environ.get('LOCALAPPDATA',str(Path.home()/'.config')))/'siril'
        source=next((base/name for name in ('config.1.4.ini','config1.4.ini','config.ini') if (base/name).is_file() and not (base/name).is_symlink() and (base/name).stat().st_size<=2_000_000),None)
        if source:shutil.copyfile(source,target)
        else:target.write_text('[core]\n',encoding='utf-8')
    return target

def as_stacks(options):
    """The options for stacking stacks: their own rejection and normalization, and nothing that only frames need.

    The satellites are already rejected inside each group. With a few stacks a 3 sigma limit could reject
    nothing anyway: the greatest deviation among n values is (n-1)/sqrt(n) sigma, so it passes 3 from n = 11."""
    o=settings(options);o.update({k:o[stacks_key(k)] for k in STACKING})
    o.update(debayer=False,drizzle=False,background=False,dark='',flat='',bias='',registration=True,scale=1.,aiFilter=False,split='none')
    return o

def as_frames(options):
    """The options for stacking frames: smoothing and matching the seams is for stacks only."""
    return dict(settings(options),overlap=False,feather=0)

def rejection(o,count):
    """(Siril's letter, low, high) for ``count`` images; the method by their number follows Siril's manual:
    percentile clipping up to 6 images, GESDT for more than 50, winsorized sigma between them."""
    kind=o['reject']
    if kind=='auto':kind='p' if count<=6 else 'w' if count<=50 else 'g'
    if kind=='none' or count<3:return 'n',None,None
    low,high=PAIRS.get(kind,('sigmaLow','sigmaHigh'));return kind,o[low],o[high]

def heading(o):return ['requires 1.4.0','setext fit','set32bits',f"setcpu {o['cpu']}",f"setmem {o['memory']:g}"]

def align_plan(options,cfa=False):
    """From the work copies to an aligned sequence: (commands, its name, the sequence with the star measurements).
    Fixed commands; the only paths in them are our ASCII workspace names."""
    o=settings(options);lines=['cd source']
    # RGB stacks are never debayered again. CFA drizzle receives CFA originals.
    direct_debayer=cfa and o['debayer'] and not o['drizzle'] and not any(o[k] for k in ('dark','flat','bias'))
    lines+=['convert light -out=..'+(' -debayer' if direct_debayer else ''),'cd ..'];sequence='light'
    calibration=[f'-{key}=master-{key}' for key in ('dark','flat','bias') if o[key]]
    if calibration or cfa and o['debayer'] and not o['drizzle'] and not direct_debayer:
        flags=calibration+(['-cfa'] if cfa else [])+(['-debayer'] if cfa and o['debayer'] and not o['drizzle'] else [])
        lines+=['calibrate light '+' '.join(flags)];sequence='pp_light'
    if o['background']:lines+=['seqsubsky '+sequence+' 1 -prefix=bkg_'];sequence='bkg_'+sequence
    if not o['registration']:return lines,sequence,sequence
    flags=['-interp=lanczos4','-framing='+o['framing'],f"-scale={o['scale']:g}"]
    if o['drizzle']:flags+=['-drizzle',f"-pixfrac={o['pixfrac']:g}",'-kernel=square']
    # In Siril 1.4 framing belongs to SEQAPPLYREG, not REGISTER.
    lines+=['register '+sequence+' -2pass -transf='+o['transform'],'seqapplyreg '+sequence+' -filter-included '+' '.join(flags)]
    return lines,'r_'+sequence,sequence

def stack_plan(options,sequence,count,groups=False):
    """The stacking command alone; it runs again on an aligned sequence that was kept. ``groups``: the inputs are the
    stacks of our groups, each counted by its frames, so that unequal groups give the mean of all frames."""
    o=settings(options);kind,low,high=rejection(o,count);whole=o['registration'] and o['framing']=='max'
    flags=['rej',kind]+([f'{low:g}',f'{high:g}'] if kind!='n' else [])+['-nonorm' if o['normalize']=='none' else '-norm='+o['normalize'],'-filter-included','-32b','-out=result']
    if whole:flags.append('-maximize')
    if whole and o['overlap'] and o['normalize']!='none':flags.append('-overlap_norm')
    if o['feather']:flags.append(f"-feather={o['feather']}")
    if groups:flags.append('-weight=nbstack')
    if kind!='n' and o['rejmap']:flags.append('-rejmap')
    return 'stack '+sequence+' '+' '.join(flags)

ALIGN_KEYS=('debayer','registration','transform','framing','background','drizzle','scale','pixfrac','dark','flat','bias')
def align_key(o):return repr([o[k] for k in ALIGN_KEYS])
def stack_key(o,count):return stack_plan(dict(o,cpu=1),'x',count)

def registration(folder,sequence):
    """Siril's own measurements of the frames, by number: the "R" lines of its sequence file hold FWHM, weighted FWHM,
    roundness, quality, background, number of stars and the matrix onto the reference frame."""
    path=next((p for p in (Path(folder)/(sequence+'_.seq'),Path(folder)/(sequence+'.seq')) if p.is_file()),None);numbers=[];rows=[]
    if path is None:return {}
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        if line.startswith('I '):numbers.append(int(line.split()[1]))
        elif re.match(r'R[0-9*]+ ',line):
            v=line.split();fwhm,weighted,roundness,_,background,stars=map(float,v[1:7])
            row=dict(fwhm=fwhm,wfwhm=weighted,roundness=roundness,background=background,stars=int(stars)) if fwhm>0 else {}
            if 'H' in v and len(v)>=v.index('H')+10:
                h=[float(x) for x in v[v.index('H')+1:v.index('H')+10]]
                if any(h):row['rotation']=math.degrees(math.atan2(h[3],h[0]))
            rows.append(row)
    return dict(zip(numbers,rows)) if len(rows)==len(numbers) else {}

def turned(width,height):
    """Pixels of the box around a frame turned by 45 degrees: the most that field rotation can need."""
    return (width+height)**2/2

def space(width,height,cfa,size,counts,options):
    """(bytes with the aligned frames kept, bytes without): the greatest use of the work folder that stacking groups of
    ``counts`` frames can reach. ``size``: bytes of one source frame. Siril writes 16 bit integers when it converts
    and 32 bit floats after that."""
    o=settings(options);channels=3 if cfa else 1;pixels=width*height
    result=(turned(width,height) if o['framing']=='max' else pixels)*o['scale']**2*channels*4
    aligned=result if o['registration'] else 0
    copies=size+pixels*channels*2+pixels*channels*4*(any(o[k] for k in ('dark','flat','bias'))+o['background'])
    order=sorted(counts,reverse=True);workers=min(o['parallel'],len(order));running=sum(order[:workers])
    frames=running*(copies+aligned)+len(order)*result
    merging=len(order)*result*3 if len(order)>1 else 0
    return (max(frames+sum(order[workers:])*aligned,sum(order)*aligned+merging),max(frames,merging))

def included(folder,sequence,count):
    """Read Siril file numbers; registration may omit failed original numbers."""
    import shlex
    def read(name):
        paths=[p for p in (Path(folder)/(name+'.seq'),Path(folder)/(name+'_.seq')) if p.is_file()]
        if len(paths)!=1 or paths[0].stat().st_size>128*1024**2:raise ValueError('Липсва еднозначна последователност за проверка на използваните кадри.')
        flags={};expected=None;selected=None
        for line in paths[0].read_text(encoding='utf-8-sig').splitlines():
            if line.startswith('S '):
                parts=shlex.split(line)
                if expected is not None or len(parts)<5:raise ValueError('Нееднозначен S запис.')
                expected=int(parts[3]);selected=int(parts[4])
            elif line.startswith('I '):
                p=line.split();number=int(p[1]);flag=int(p[2])
                if number in flags or flag not in (0,1):raise ValueError('Нееднозначни I записи.')
                flags[number]=bool(flag)
        if expected!=len(flags) or sum(flags.values())!=selected or not flags or set(flags)-set(range(1,count+1)):raise ValueError('Последователността не съвпада с подадените кадри. Прибирането е спряно за проверка.')
        return flags
    flags=read(sequence)
    if len(flags)!=count:
        if len(read('light'))!=count:raise ValueError('Липсва пълна първоначална последователност за връзката с отказаните кадри.')
    return [i for i,flag in flags.items() if flag]

class NotEnoughMemory(RuntimeError):pass

def failure(code,lines):
    """The error for a failed run, from the last lines of Siril's log: the first one that names a failure."""
    told=next((l for l in lines if re.search(r'not enough|abort|fail|error|could not|cannot',l,re.I) and not re.search(r'\b0 failed|script execution',l,re.I)),lines[-1] if lines else '')
    memory=re.search(r'not enough memory.*?\(([\d.]+\s\w+) required.*?([\d.]+\s\w+) considered',told,re.I)
    if memory:return NotEnoughMemory(f'Паметта не стига: Siril иска поне {memory[1]}, а има {memory[2]}. Затвори други програми или увеличи „Дял от свободната RAM“.')
    return RuntimeError(f'Siril приключи с грешка ({code}). Виж дневника.'+(' '+told if told else ''))

class Engine:
    def __init__(self):self.process=None;self.lock=threading.RLock();self.stopped=False
    def stop(self):
        with self.lock:
            self.stopped=True;p=self.process
            if p and p.poll() is None:
                p.terminate()
                try:p.wait(timeout=3)
                except subprocess.TimeoutExpired:p.kill();p.wait(timeout=3)
    def run(self,executable,folder,commands,cancel,log,status,progress):
        executable=Path(executable)
        if not executable.is_file() or executable.name.lower()!='siril-cli.exe':raise ValueError('Посочи отделно инсталирания siril-cli.exe от Настройки.')
        folder=Path(folder);script=folder/'commands.ssf';script.write_text('\n'.join(commands)+'\n',encoding='utf-8');config=isolated_config(folder)
        environment=dict(os.environ,LC_ALL='C',LANG='C');messages=queue.Queue(maxsize=512);reader_stop=threading.Event()
        with self.lock:
            if cancel.is_set():raise InterruptedError('Задачата е спряна преди стартирането на Siril.')
            self.stopped=False
            self.process=subprocess.Popen([str(executable),'-i',str(config),'-d',str(folder),'-s',str(script)],cwd=str(folder),stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,encoding='utf-8',errors='replace',env=environment,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),bufsize=1)
            process=self.process
        log('Siril PID '+str(process.pid)+' · '+script.name);status('green','Siril е включен · изпълнява скрипта')
        def enqueue(line):
            while not reader_stop.is_set():
                try:messages.put(line,timeout=.15);return
                except queue.Full:pass
        def drain():
            pending=''
            try:
                while True:
                    char=process.stdout.read(1)
                    if not char:break
                    if char in '\r\n':
                        if pending:enqueue(pending);pending=''
                    elif len(pending)<16000:pending+=char
                if pending:enqueue(pending)
            finally:enqueue(None)
        reader=threading.Thread(target=drain,daemon=True);reader.start();error=False;finished=False;last=0;recent=collections.deque(maxlen=12)
        try:
            with (folder/'siril.log').open('a',encoding='utf-8') as transcript:
                while not finished or process.poll() is None:
                    if cancel.is_set() or self.stopped:raise InterruptedError('Siril е спрян. Работните копия и дневникът са запазени.')
                    try:line=messages.get(timeout=.15)
                    except queue.Empty:continue
                    if line is None:finished=True;continue
                    line=re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]','',line);transcript.write(line+'\n');transcript.flush();log(line)
                    if line.startswith('log:') and not error:recent.append(line[4:].strip())
                    if re.search(r'status:\s*error|script execution failed|error in line',line,re.I):
                        error=True;status('yellow','Siril работи, но съобщава проблем')
                    elif re.search(r'\bwarning\b',line,re.I):status('yellow','Siril работи с предупреждения')
                    match=re.search(r'(?:progress:\s*)?(\d+(?:\.\d+)?)\s*%',line)
                    if match and time.monotonic()-last>.2:progress(min(99,float(match[1])),100,'Siril · '+line[:100]);last=time.monotonic()
                code=process.wait()
                if code or error:raise failure(code,list(recent))
        finally:
            reader_stop.set()
            if process.poll() is None:self.stop()
            reader.join(timeout=2)
            if not reader.is_alive():process.stdout.close()
            with self.lock:self.process=None
            status('red','Siril е изключен · процесът е приключил')
