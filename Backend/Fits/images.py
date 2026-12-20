"""Single FITS/ordinary-image boundary shared by archive, preview and analysis."""
from __future__ import annotations
from Backend.Foundation.branding import companion as companion_path
import datetime as dt, math, re
from pathlib import Path

FITS={'.fit','.fits','.fts'}
IMAGES=FITS|{'.png','.jpg','.jpeg','.tif','.tiff'}
METADATA_VERSION=4
METADATA_FIELDS=('metadataVersion','object','telescope','night','observed','filter','exposure','totalExposure','frames','framesKnown','frameCountRecorded','kind','width','height','headers','missingFields')

def finite(value,default=None):
    try:
        value=float(value)
        return value if math.isfinite(value) else default
    except (TypeError,ValueError):return default

def missing_fields(meta):
    missing=[]
    for key in ('object','telescope','night'):
        if not meta.get(key) or str(meta[key]).startswith('Неизвест'):missing.append(key)
    if finite(meta.get('totalExposure')) is None:missing.append('totalExposure')
    if meta.get('framesKnown') is False:missing.append('frames')
    if not meta.get('width') or not meta.get('height'):missing.append('dimensions')
    return missing

def image_hdu(hdus):
    """Select the first nonempty image HDU, never a binary/ASCII table HDU."""
    from astropy.io import fits
    image_types=(fits.PrimaryHDU,fits.ImageHDU,fits.CompImageHDU)
    selected=next((hdu for hdu in hdus if isinstance(hdu,image_types)
        and hdu.header.get('NAXIS',0)>=2
        and all(int(hdu.header.get(f'NAXIS{axis}',0))>0 for axis in (1,2))),None)
    if selected is None:raise ValueError('FITS файлът няма изображение.')
    return selected

def edit_header(path,operations):
    """Change a FITS file's headers in place, as fits.open(mode='update') did. ``operations``:
    dict(op='set', hdu='image'|'primary', key=..., value=str|int|float|bool),
    dict(op='remove', hdu=..., key=...), dict(op='history', hdu=..., text=...) and
    dict(op='checksums') (CHECKSUM and DATASUM again where the file had them).
    Archive.dll writes it (Rust/Archive/src/fitsedit.rs); astropy only for tile-compressed images
    and headers with non-ASCII bytes."""
    from Core.archive_native import fits_edit
    when=dt.datetime.now().isoformat()[:19]
    result=fits_edit(path,[dict(o,when=when) if o['op']=='checksums' else o for o in operations])
    if result.get('fallback'):_astropy_edit(path,operations)

_PSEUDO_ZERO={'int8':-128,'uint16':1<<15,'uint32':1<<31,'uint64':1<<63}

def write_fits(output,hdus):
    """Write [(data, header pairs or None, name or None), ...] to the open binary file ``output``
    as fits.HDUList([PrimaryHDU(data, Header(header)), ImageHDU(data, name=name), ...]).writeto did.
    Archive.dll makes the headers (Rust/Archive/src/fitsedit.rs new_headers), numpy writes the
    pixels big-endian; astropy only for cards it alone handles (HIERARCH, odd values).
    Joined COMMENT/HISTORY values (several cards) are written one card per line."""
    import numpy as np
    from Core.archive_native import fits_new_headers
    hdus=[(d,None if h is None else list(dict(h).items()),n) for d,h,n in hdus]
    try:result=fits_new_headers([dict(dtype=d.dtype.name,shape=list(d.shape),header=h,name=n) for d,h,n in hdus])
    except (TypeError,ValueError):result={'fallback':'value'}  # NaN or other value JSON cannot carry
    if 'fallback' in result:
        from astropy.io import fits
        lines=lambda h:[(k,line) for k,v in h for line in (v.split('\n') if k in ('COMMENT','HISTORY','') and isinstance(v,str) else [v])]
        fits.HDUList([fits.PrimaryHDU(d,fits.Header(lines(h)) if h is not None else None) if i==0 else fits.ImageHDU(d,fits.Header(lines(h)) if h is not None else None,name=n)
            for i,(d,h,n) in enumerate(hdus)]).writeto(output)
        return
    for (data,_,_),text in zip(hdus,result['headers']):
        output.write(text.encode('ascii'))
        zero=_PSEUDO_ZERO.get(data.dtype.name)
        raw=np.ascontiguousarray(data-zero,dtype=f'>i{data.dtype.itemsize}') if zero is not None else np.ascontiguousarray(data,dtype=data.dtype.newbyteorder('>'))
        output.write(raw.data);output.write(b'\0'*(-raw.nbytes%2880))

def _astropy_edit(path,operations):
    from astropy.io import fits
    with fits.open(path,mode='update',memmap=False,do_not_scale_image_data=True) as hdus:
        image=image_hdu(hdus).header
        for o in operations:
            if o['op']=='checksums':
                for hdu in hdus:
                    if 'CHECKSUM' in hdu.header:hdu.add_checksum()
                continue
            header=hdus[0].header if o.get('hdu')=='primary' else image
            if o['op']=='set':header[o['key']]=o['value']
            elif o['op']=='remove':header.remove(o['key'],ignore_missing=True)
            elif o['op']=='history':header['HISTORY']=o['text']

def metadata(argument):
    path=Path(argument);stat=path.stat();h={};width=height=0
    if path.suffix.lower() in FITS:
        from Core.archive_native import fits_header
        # Archive.dll reads only the headers (same values as astropy, see Workspace/fits-header-parity.py).
        primary,image=fits_header(path)
        # Image extensions may keep observation metadata in the primary HDU.
        combined=dict(primary);combined.update(image)
        h={k:v for k,v in combined.items() if isinstance(v,(str,int,float,bool))}
        width=int(h.get('NAXIS1',0));height=int(h.get('NAXIS2',0))
        if isinstance(h.get('PSUTF8'),str) and len(h['PSUTF8'])<32000:
            import base64,json
            try:
                unicode_values=json.loads(base64.urlsafe_b64decode(h['PSUTF8']))
                if isinstance(unicode_values,dict):h.update({k:v for k,v in unicode_values.items() if k in ('OBJECT','TELESCOP','FILTER','DETECTOR','PSTSCOPS') and isinstance(v,str)})
            except (ValueError,TypeError):pass
    else:
        from PIL import Image
        with Image.open(path) as image:
            width,height=image.size;exif=image.getexif();stamp=exif.get(36867) or exif.get(306)
            if isinstance(stamp,str) and len(stamp)>=19:
                try:h['DATE']=dt.datetime.strptime(stamp[:19],'%Y:%m:%d %H:%M:%S').isoformat()
                except ValueError:pass
    exposure=next((v for k in ('EXPTIME','EXPOSURE') if (v:=finite(h.get(k))) is not None and v>=0),None)
    frame_count=next((int(v) for k in ('NCOMBINE','STACKCNT','STACKNUM','NFRAMES','NIMAGES') if (v:=finite(h.get(k))) is not None and v>=1 and v.is_integer()),None)
    frames=frame_count or 1
    total=next((v for k in ('TOTEXP','TOTALEXP','EXPTOT','TEXPTIME') if (v:=finite(h.get(k))) is not None and v>=0),None)
    # Total exposure has precedence. EXPTIME convention is recorded as an assumption.
    assumed=total is None and frames>1
    if total is None and exposure is not None:total=exposure*frames
    observed=str(h.get('DATE-OBS',h.get('DATE-BEG','')))
    night=observed[:10]
    if observed:
        try:
            stamp=dt.datetime.fromisoformat(observed.replace('Z','+00:00'))
            night=(stamp-dt.timedelta(hours=12)).date().isoformat()
        except ValueError:pass
    kind='stack' if frames>1 or 'stack' in path.stem.lower() else 'frame' if path.suffix.lower() in FITS else 'photo'
    calibration=str(h.get('IMAGETYP',h.get('FRAME',''))).lower()
    for name in ('dark','flat','bias'):
        if name in calibration:kind=name
    frames_known=kind!='stack' or frame_count is not None
    if not frames_known and not any(finite(h.get(k)) is not None and finite(h[k])>=0 for k in ('TOTEXP','TOTALEXP','EXPTOT','TEXPTIME')):total=None
    telescope=str(h.get('TELESCOP',h.get('INSTRUME','Неизвестен телескоп')))
    # The portable companion is also used by formats without a FITS header.
    from Backend.Foundation.runtime import read_json
    side=companion_path(path)
    try:side_mtime=side.stat().st_mtime_ns
    except FileNotFoundError:side_mtime=0;extra={}
    else:extra=read_json(side,{})
    result=dict(object=str(h.get('OBJECT','Неизвестен обект')),telescope=telescope,night=str(h.get('PSNIGHT',night)),
        observed=observed,filter=str(h.get('FILTER','')),exposure=exposure,totalExposure=total,frames=frames,
        kind=kind,width=width,height=height,headers=h,exposureAssumed=assumed,
        size=stat.st_size,mtime=stat.st_mtime_ns,metadataVersion=METADATA_VERSION,framesKnown=frames_known,frameCountRecorded=frame_count is not None,
        sensor=str(h.get('DETECTOR',h.get('CAMERA',h.get('INSTRUME','')))),resolution=f'{width} × {height}',
        created=str(h.get('DATE',dt.datetime.fromtimestamp(getattr(stat,'st_birthtime',stat.st_mtime),dt.timezone.utc).isoformat())),
        sourceStackCount=int(v) if (v:=finite(h.get('PSSTKCNT'))) is not None and v>=0 else None,telescopes=str(h.get('PSTSCOPS',telescope)).split(';'))
    result['companionMtime']=side_mtime
    for key in ('object','telescope','night','observed','created','filter','sensor','exposure','totalExposure','frames','sourceStackCount','telescopes','sourceFiles','sourceNights','kind','provenanceOverride','sourceStacks','combination','processing','tag','manual','manualSort'):
        if key in extra:result[key]=extra[key]
    if 'tag' in result:  # Beta 1.3 UI: ignore a malformed hand-edited data tag
        from Backend.Archive.tags import normalize
        try:result['tag']=normalize(result['tag'],stack=result.get('kind')=='stack')
        except (ValueError,TypeError,AttributeError):result['tag']=None
        if result['tag'] is None:result.pop('tag')
    if 'frames' in extra:result['framesKnown']=True;result['frameCountRecorded']=True
    result['missingFields']=missing_fields(result);return result

def _stored(path,dtype):
    """(np.array(hdu.data, dtype=dtype), headers) as astropy gives them, or None for a
    tile-compressed image: Imaging.dll finds the values, numpy scales them as
    ImageHDU._scale_data does (Workspace/stored-parity.py)."""
    import numpy as np
    from Core.imaging_native import describe_fits
    found=describe_fits(path)
    if found['compressed']:return None
    raw_info=found['raw'];bitpix=raw_info['bitpix'];blank=raw_info['blank']
    bzero=0 if raw_info['bzero'] is None else raw_info['bzero'];bscale=1 if raw_info['bscale'] is None else raw_info['bscale']
    shape=tuple(reversed(found['axes']))
    raw=np.fromfile(path,dtype={8:'>u1',16:'>i2',32:'>i4',64:'>i8',-32:'>f4',-64:'>f8'}[bitpix],count=math.prod(shape),offset=raw_info['offset']).reshape(shape)
    data=raw
    if not (bzero==0 and bscale==1 and blank is None):
        target=None  # ImageHDU._dtype_for_bitpix (uint=True)
        if bscale==1 and bitpix==8 and bzero==-128:target=np.dtype('int8')
        elif bscale==1 and bitpix in (16,32,64) and bzero==1<<(bitpix-1):target=np.dtype(f'uint{bitpix}')
        elif bitpix>16:target=np.dtype('float64')
        elif bitpix>0:target=np.dtype('float32')
        if not (bzero==0 and bscale==1) and target is not None and target.kind=='u':
            data=np.array(raw,dtype=target);data-=np.uint64(1<<(bitpix-1))
        else:
            blanks=None
            if blank is not None and bitpix>0:
                blanks=raw.flat==blank
                if blanks.sum()<len(blanks)/8:blanks=np.where(blanks)
            data=np.array(raw,dtype=target) if target is not None else raw
            if bscale!=1:np.multiply(data,bscale,data)
            if bzero!=0:data+=bzero
            if blank:data.flat[blanks]=np.nan
    header=dict(found['primary']);header.update(dict(found['image']))
    return np.array(data,dtype=dtype,copy=True),header

def pixels(path,edge=None,dtype='float32'):
    import numpy as np
    path=Path(path)
    if path.suffix.lower() in FITS:
        native=None
        if dtype=='float32':
            # Imaging.dll reads the pixels on all cores (same values as astropy, see Workspace/render-parity.py).
            from Core.imaging_native import read_fits
            native=read_fits(path)
        if native:
            data,primary,image=native;header=dict(primary);header.update(dict(image))
        elif dtype!='float32' and (native:=_stored(path,dtype)):
            data,header=native
        else:  # tile-compressed images: astropy
            from astropy.io import fits
            # Copy the selected data and close handles before any later archive move.
            with fits.open(path,mode='readonly',memmap=False) as hdus:
                hdu=image_hdu(hdus)
                if hdu.data is None or hdu.data.ndim<2:raise ValueError('FITS файлът няма изображение.')
                data=np.array(hdu.data,dtype=dtype,copy=True);header=dict(hdus[0].header);header.update(dict(hdu.header))
        data=np.squeeze(data)
        if data.ndim==3 and data.shape[0] in (1,3,4):data=np.moveaxis(data,0,-1)
    else:
        from PIL import Image
        with Image.open(path) as image:data=np.array(image.convert('RGB') if image.mode in ('P','CMYK','YCbCr') else image,dtype=dtype)
        header={}
    if data.ndim not in (2,3):raise ValueError('Неподдържани размери на изображението.')
    shape=data.shape
    if edge and max(shape[:2])>edge:
        step=max(1,math.ceil(max(shape[:2])/edge));data=data[::step,::step].copy()
    return data,header,shape

def gray(data):
    import numpy as np
    return np.mean(data[...,:3],axis=-1,dtype=np.float32) if data.ndim==3 else data

def component(text):
    value=re.sub(r'[<>:"/\\|?*\x00-\x1f]','_',str(text)).strip(' .')[:110] or 'Неизвестно'
    if value.upper() in {'CON','PRN','AUX','NUL',*[f'COM{i}' for i in range(10)],*[f'LPT{i}' for i in range(10)]}:value='_'+value
    return value
