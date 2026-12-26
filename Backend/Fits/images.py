"""Single FITS/ordinary-image boundary shared by archive, preview and analysis."""
from __future__ import annotations
import datetime as dt, math, re
from pathlib import Path

FITS={'.fit','.fits','.fts','.fz'}  # .fz: tile-compressed, "name.fit.fz" (Backend/Fits/packing.py)
IMAGES=FITS|{'.png','.jpg','.jpeg','.tif','.tiff'}
METADATA_VERSION=5
METADATA_FIELDS=('metadataVersion','object','telescope','night','observed','filter','exposure','totalExposure','frames','framesKnown','frameCountRecorded','kind','width','height','headers','missingFields')

def numbered(path,number):
    """"name (2).fit" beside "name.fit"; a compressed frame keeps both parts: "name (2).fit.fz"."""
    path=Path(path);stem,suffix=path.stem,path.suffix
    if suffix.lower()=='.fz' and Path(stem).suffix.lower() in FITS:stem,suffix=Path(stem).stem,Path(stem).suffix+suffix
    return path.with_name(f'{stem} ({number}){suffix}')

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
    """Catalogue metadata of an image file: FITS headers or the size and EXIF date of a picture,
    exposure, frames, night, kind, telescope, the companion file and missingFields.
    Storage.dll reads it (Rust/Storage/src/meta.rs); Tools/check_metadata.py keeps the Python
    version it replaced and compares the two. FileNotFoundError for a missing file, else
    ValueError for a file that cannot be read."""
    from Core.storage_native import metadata as native
    return native(Path(argument))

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
