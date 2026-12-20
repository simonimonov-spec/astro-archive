"""Python adapter for Imaging.dll: FITS pixels, colour interpolation, display stretch, 8-bit picture, histogram.

Pixels go to and from the DLL as float32 numpy buffers; commands and results as JSON."""
import ctypes
from functools import lru_cache
import json
from pathlib import Path
import numpy as np
from Core.native import CoreError, _bind, _check_file

Reply=ctypes.CFUNCTYPE(ctypes.c_uint8,ctypes.c_void_p,ctypes.c_size_t)
Poll=ctypes.CFUNCTYPE(ctypes.c_uint8)
FLOATS=ctypes.POINTER(ctypes.c_float)
SIZE=ctypes.c_size_t


@lru_cache(maxsize=1)
def _load():
    path=Path(__file__).resolve().parents[1]/'Rust'/'Imaging.dll'
    _check_file(path)
    dll=ctypes.CDLL(str(path))
    if _bind(dll,'astro_imaging_abi',[],ctypes.c_uint32)() != 10:
        raise CoreError('Несъвместима версия на Imaging.dll.')
    text=[ctypes.c_char_p,SIZE]
    return dict(
        workers=_bind(dll,'astro_imaging_workers',[ctypes.c_uint32],None),
        request=_bind(dll,'astro_imaging_request',text+[Reply,Poll],ctypes.c_uint8),
        read=_bind(dll,'astro_imaging_read',text+[FLOATS,SIZE,Reply],ctypes.c_uint8),
        demosaic=_bind(dll,'astro_imaging_demosaic',[FLOATS,SIZE,SIZE,ctypes.c_char_p,SIZE,SIZE,FLOATS,Reply],ctypes.c_uint8),
        stretch=_bind(dll,'astro_imaging_stretch',text+[FLOATS,SIZE,FLOATS,SIZE,Reply],ctypes.c_uint8),
        palette=_bind(dll,'astro_imaging_palette',[FLOATS,SIZE,ctypes.c_uint32,ctypes.POINTER(ctypes.c_uint8),Reply],ctypes.c_uint8),
        bytes=_bind(dll,'astro_imaging_bytes',[FLOATS,SIZE,ctypes.POINTER(ctypes.c_uint8),Reply],ctypes.c_uint8),
        stars=_bind(dll,'astro_imaging_stars',text+[FLOATS,SIZE,Reply],ctypes.c_uint8),
        offset=_bind(dll,'astro_imaging_offset',[FLOATS,FLOATS,SIZE,SIZE,Reply],ctypes.c_uint8),
        shift=_bind(dll,'astro_imaging_shift',[FLOATS,SIZE,SIZE,SIZE,ctypes.c_int64,ctypes.c_int64,FLOATS,Reply],ctypes.c_uint8),
        coverage=_bind(dll,'astro_imaging_coverage',text+[FLOATS,SIZE,FLOATS,SIZE,ctypes.POINTER(ctypes.c_uint32),ctypes.POINTER(ctypes.c_double),SIZE,
            ctypes.POINTER(ctypes.c_double),ctypes.POINTER(ctypes.c_uint32),SIZE,Reply],ctypes.c_uint8),
        quality=_bind(dll,'astro_imaging_quality',text+[FLOATS,SIZE,Reply],ctypes.c_uint8),
        green=_bind(dll,'astro_imaging_green',[FLOATS,SIZE,SIZE,ctypes.c_char_p,FLOATS,Reply],ctypes.c_uint8),
        background=_bind(dll,'astro_imaging_background',[FLOATS,SIZE,SIZE,Reply],ctypes.c_uint8),
        warp=_bind(dll,'astro_imaging_warp',[FLOATS,SIZE,SIZE,ctypes.POINTER(ctypes.c_double),ctypes.c_double,ctypes.c_double,ctypes.c_uint32,ctypes.c_double,FLOATS,SIZE,SIZE,Reply],ctypes.c_uint8),
        histogram=_bind(dll,'astro_imaging_histogram',text+[FLOATS,SIZE,ctypes.POINTER(ctypes.c_int64),SIZE,Reply],ctypes.c_uint8))


_ACTIVE=Poll(lambda:1)


def set_workers(count):
    """Threads per imaging call from the resource mode (0 = every core)."""
    try:_load()['workers'](max(0,int(count)))
    except (CoreError,OSError):pass  # a missing DLL is reported when an image is opened


def _call(name,*buffers,payload=None):
    """Run one DLL function; its JSON replies are returned, an error reply raises ValueError."""
    replies=[]
    @Reply
    def reply(pointer,length):
        replies.append(json.loads(ctypes.string_at(pointer,length)));return 1
    head=()
    if payload is not None:
        raw=json.dumps(payload,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()
        head=(raw,len(raw))
    code=_load()[name](*head,*buffers,*((reply,_ACTIVE) if name=='request' else (reply,)))
    errors=[r['error'] for r in replies if isinstance(r,dict) and 'error' in r]
    if code or errors:raise ValueError(errors[0] if errors else 'Неуспешна заявка към Imaging.dll.')
    return replies


def _floats(array):return array.ctypes.data_as(FLOATS)


def describe_fits(path):
    """Headers, axes and (unless tile-compressed) where the stored values start: raw =
    {offset, bitpix, bzero, bscale, blank} with the header values as written."""
    (found,)=_call('request',payload=dict(op='describe',path=str(path)))
    return found


def read_fits(path):
    """(float32 pixels in astropy's shape, primary header pairs, image header pairs), or None
    for a tile-compressed image, which is still read with astropy."""
    (found,)=_call('request',payload=dict(op='describe',path=str(path)))
    if found['compressed']:return None
    data=np.empty(tuple(reversed(found['axes'])),dtype=np.float32)
    _call('read',_floats(data),data.size,payload=dict(path=str(path)))
    return data,found['primary'],found['image']


def demosaic(image,effective,step=1):
    """height × width CFA floats -> height × width × 3, only every step-th row and column (step is
    one number or (rows, columns)): the same as the full result [::rows, ::columns]
    (see Rust/Imaging/src/display.rs)."""
    image=np.ascontiguousarray(image,dtype=np.float32)
    rows,columns=(step,step) if isinstance(step,int) else step
    out=np.empty((-(-image.shape[0]//rows),-(-image.shape[1]//columns),3),dtype=np.float32)
    _call('demosaic',_floats(image),image.shape[0],image.shape[1],effective.encode('ascii'),rows,columns,_floats(out))
    return out


def to_bytes(values):
    """0…1 floats -> uint8 of the same shape, as (clip(values, 0, 1) * 255).astype(uint8)."""
    values=np.ascontiguousarray(values,dtype=np.float32)
    out=np.empty(values.shape,dtype=np.uint8)
    _call('bytes',_floats(values),values.size,out.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)))
    return out


def palette_bytes(values,palette):
    """A 2-D 0…1 picture in false colour (1: blue-green-red ramp, 2: x, x, √x) as uint8 RGB."""
    values=np.ascontiguousarray(values,dtype=np.float32)
    out=np.empty(values.shape+(3,),dtype=np.uint8)
    _call('palette',_floats(values),values.size,int(palette),out.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)))
    return out


def histogram(values,bins,channels=1,range=None,statistics=False):
    """Counts (channels × bins, int64) of the finite values of each channel, and a dict with the
    edges used (low, high), finite, minimum, maximum and, with statistics, mean and median.
    range: None as np.histogram's default, (low, high), or 'finite' (minimum to maximum, or minimum + 1)."""
    values=np.ascontiguousarray(values,dtype=np.float32)
    out=np.zeros((channels,bins),dtype=np.int64)
    (found,)=_call('histogram',_floats(values),values.size,out.ctypes.data_as(ctypes.POINTER(ctypes.c_int64)),out.size,
                   payload=dict(bins=bins,channels=channels,range=list(range) if isinstance(range,tuple) else range,statistics=statistics))
    return out,found


def stretch(data,separate,options):
    """0…1 float32 picture and the levels used for each stretched part."""
    data=np.ascontiguousarray(data,dtype=np.float32)
    out=np.empty(data.shape[:2]+(3,) if separate and data.ndim==3 else data.shape,dtype=np.float32)
    (result,)=_call('stretch',_floats(data),data.size,_floats(out),out.size,
                    payload=dict(shape=list(data.shape),separate=bool(separate),options=options))
    return out,result['levels']


def detect_stars(image,background,noise,options,saturation=None):
    """Stars found and fitted on a 2-D image (list of dicts as psf.fit_star made them, brightest
    integral first) and the number of candidate peaks (see Rust/Imaging/src/stars.rs)."""
    image=np.ascontiguousarray(image,dtype=np.float32)
    (found,)=_call('stars',_floats(image),image.size,payload=dict(height=image.shape[0],width=image.shape[1],
        background=float(background),noise=float(noise),sigma=float(options['sigma']),radius=int(options['radius']),
        roundness=float(options['roundness']),maxStars=int(options['maxStars']),saturation=None if saturation is None else float(saturation)))
    return found['stars'],found['candidates']


def phase_offset(reference,image):
    """Whole-pixel (dy, dx) that moves a 2-D image onto a reference of the same size, by phase
    correlation (see Rust/Imaging/src/phase.rs)."""
    reference=np.ascontiguousarray(reference,dtype=np.float32);image=np.ascontiguousarray(image,dtype=np.float32)
    if reference.shape!=image.shape or reference.ndim!=2:raise ValueError('Различни размери на кадрите.')
    (found,)=_call('offset',_floats(reference),_floats(image),image.shape[0],image.shape[1])
    return found['dy'],found['dx']


def shift_pixels(data,dy,dx):
    """A 2-D or height × width × channels image moved by whole pixels; NaN and uncovered pixels 0."""
    data=np.ascontiguousarray(data,dtype=np.float32)
    out=np.empty_like(data)
    _call('shift',_floats(data),data.shape[0],data.shape[1],data.shape[2] if data.ndim==3 else 1,int(dy),int(dx),_floats(out))
    return out


def coverage_add(data,plane,inverse,origin,preview,preview_origin,exposure,counts,seconds,total,contributions):
    """Add one frame to a coverage in place: counts (uint32) and seconds (float64) on the full grid
    through ``inverse`` + ``origin``, the preview sum (float64) and contributions (uint32) through
    ``preview`` + ``preview_origin`` (see Rust/Imaging/src/coverage.rs)."""
    data=np.ascontiguousarray(data,dtype=np.float32);plane=np.ascontiguousarray(plane,dtype=np.float32)
    for grid,kind in ((counts,np.uint32),(seconds,np.float64),(total,np.float64),(contributions,np.uint32)):
        if grid.dtype!=kind or not grid.flags.c_contiguous:raise ValueError('Невалиден буфер за покритието.')
    if counts.shape!=seconds.shape or total.shape!=contributions.shape or plane.shape!=data.shape[:2]:raise ValueError('Различни размери за покритието.')
    pointer=lambda grid,kind:grid.ctypes.data_as(ctypes.POINTER(kind))
    _call('coverage',_floats(data),data.size,_floats(plane),plane.size,pointer(counts,ctypes.c_uint32),pointer(seconds,ctypes.c_double),counts.size,
          pointer(total,ctypes.c_double),pointer(contributions,ctypes.c_uint32),total.size,
          payload=dict(height=data.shape[0],width=data.shape[1],channels=data.shape[2] if data.ndim==3 else 1,fullWidth=counts.shape[1],previewWidth=total.shape[1],
                       inverse=[float(v) for v in np.asarray(inverse,float).ravel()],origin=[float(origin[0]),float(origin[1])],
                       preview=[float(v) for v in np.asarray(preview,float).ravel()],previewOrigin=[float(preview_origin[0]),float(preview_origin[1])],exposure=float(exposure)))


def frame_statistics(image,grid=False):
    """Pixel statistics of a 2-D image (validPixels, invalidPixels, mean, stdDev, minimum, maximum)
    and with ``grid`` the noise map of a stack (see Rust/Imaging/src/quality.rs)."""
    image=np.ascontiguousarray(image,dtype=np.float32)
    (found,)=_call('quality',_floats(image),image.size,payload=dict(op='stats',height=image.shape[0],width=image.shape[1],grid=bool(grid)))
    return found


def frame_spatial(image,background,noise):
    """backgroundVariation, darkFraction and track (a long bright trail) of a 2-D image."""
    image=np.ascontiguousarray(image,dtype=np.float32)
    (found,)=_call('quality',_floats(image),image.size,payload=dict(op='spatial',height=image.shape[0],width=image.shape[1],
        background=float(background),noise=float(noise)))
    return found


def cfa_green(image,effective):
    """Green plane (float32, same shape) of a CFA image: measured green sites kept, the others the
    mean of their finite green 4-neighbours (see Rust/Imaging/src/plane.rs)."""
    image=np.ascontiguousarray(image,dtype=np.float32)
    out=np.empty(image.shape,dtype=np.float32)
    _call('green',_floats(image),image.shape[0],image.shape[1],effective.encode('ascii'),_floats(out))
    return out


def background(image):
    """(sky median, noise) of a 2-D image; ValueError when it has too few valid pixels."""
    image=np.ascontiguousarray(image,dtype=np.float32)
    (found,)=_call('background',_floats(image),image.shape[0],image.shape[1])
    return found['median'],found['noise']


def register(source,target,width=None,height=None,min_pairs=10):
    """3×3 matrix taking source star positions ([(x, y)...], brightest first) onto target ones, rms and
    matched count; None when the frames do not match (see Rust/Imaging/src/align.rs)."""
    payload=dict(source=[[float(x),float(y)] for x,y in source[:256]],target=[[float(x),float(y)] for x,y in target[:256]],minPairs=int(min_pairs))
    if width is not None:payload['width']=float(width)
    if height is not None:payload['height']=float(height)
    (found,)=_call('request',payload=dict(op='register',**payload))
    return None if found is None else (np.array(found['matrix'],float),found['rms'],found['matched'])


def wcs_align(source,target,width,height):
    """(3×3 matrix, rms) taking the source frame onto the target through their celestial WCS
    (gnomonic, with SIP), None when it is not linear to 0.5 px, or {"fallback": reason} for a WCS
    left to astropy (see Rust/Imaging/src/wcs.rs)."""
    (found,)=_call('request',payload=dict(op='wcsalign',source=source,target=target,width=width,height=height))
    if 'fallback' in found:return found
    return None if found['matrix'] is None else (np.array(found['matrix'],float),found['rms'])


def review(frames,settings):
    """Standard review of measured frames: per frame {warnings, standardStatus, recommended, statusText},
    in order (see Rust/Imaging/src/review.rs)."""
    (found,)=_call('request',payload=dict(op='review',frames=frames,settings=settings))
    return found['rows']


def _sky(op,image,sky,**more):
    payload=dict(op=op,image=np.asarray(image,float).reshape(-1,2).tolist(),sky=np.asarray(sky,float).reshape(-1,2).tolist(),**more)
    (found,)=_call('request',payload=payload)
    if found is None:return None
    kept=np.zeros(len(payload['image']),bool);nearest=np.zeros(len(payload['image']),int)
    kept[found['kept']]=True;nearest[found['kept']]=found['nearest']
    return np.array(found['matrix'],float),kept,nearest


def sky_match(image,sky,expected=None):
    """Plate solving: (3×2 affine map picture pixels → tangent plane, kept mask, nearest catalogue
    index) from triangle shapes, or None (see Rust/Imaging/src/sky.rs)."""
    return _sky('skymatch',image,sky,expected=float(expected) if expected else None)


def sky_refine(image,sky,matrix):
    """As sky_match, the fit of a known map again on every star landing on a catalogue star."""
    return _sky('skyrefine',image,sky,matrix=np.asarray(matrix,float).tolist())


def warp(image,inverse,shape,origin=(0,0),order=1,cval=0):
    """float32 image of `shape`: each output pixel + origin taken through `inverse` into `image`,
    as scipy's map_coordinates(order, mode='constant', cval, prefilter=False)."""
    image=np.ascontiguousarray(image,dtype=np.float32);inverse=np.ascontiguousarray(inverse,dtype=np.float64)
    out=np.empty(tuple(shape),dtype=np.float32)
    _call('warp',_floats(image),image.shape[0],image.shape[1],inverse.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
          float(origin[0]),float(origin[1]),int(order),float(cval),_floats(out),out.size,out.shape[1])
    return out
