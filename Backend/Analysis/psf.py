"""Independent Gaussian PSF measurements in native pixel units.

The plane, its background and the star finding and fitting run in Imaging.dll; the rest is header arithmetic. No executable,
Siril import, sequence file, reference result or external star list is read.
"""
from __future__ import annotations
import math

FWHM_FACTOR=math.sqrt(8*math.log(2))
DETECTION=dict(sigma=1.,radius=5,roundness=.5,maxStars=2000,profile='Gaussian')


def detection_settings(value=None):
    if value is None:return dict(DETECTION)
    if not isinstance(value,dict) or set(value)-{'sigma','radius','roundness','maxStars'}:raise ValueError('Невалидни настройки за откриване на звезди.')
    result=dict(DETECTION,**value)
    for key,low,high in [('sigma',.05,10),('radius',3,20),('roundness',0,.95),('maxStars',20,2000)]:
        number=result[key]
        if type(number) not in (int,float) or not math.isfinite(number) or not low<=number<=high:raise ValueError('Невалидна настройка: '+key)
        if key in ('radius','maxStars'):
            if number!=int(number):raise ValueError('Изисква се цяло число: '+key)
            result[key]=int(number)
        else:result[key]=float(number)
    return result


def angular_scale(header):
    """Arcseconds per native pixel; WCS first (a CD matrix replaces CDELT, which may then hold 1), then
    the sensor geometry: XPIXSZ already includes the binning (MaxIm DL, SharpCap), PIXSIZE does not."""
    try:
        # First column of the linear transform. PC acts before CDELT.
        units={'deg':3600.,'rad':180*3600/math.pi,'arcmin':60.,'arcsec':1.}
        unit=lambda i:units[str(header.get(f'CUNIT{i}','deg')).strip().lower()]
        if any(k in header for k in ('CD1_1','CD1_2','CD2_1','CD2_2')):
            x,y=float(header.get('CD1_1',0)),float(header.get('CD2_1',0))
        else:
            x=float(header.get('PC1_1',1))*float(header.get('CDELT1',0))
            y=float(header.get('PC2_1',0))*float(header.get('CDELT2',0))
        value=math.hypot(x*unit(1),y*unit(2))
        if math.isfinite(value) and value>0:return value
    except (ValueError,TypeError,KeyError,OverflowError):pass
    try:
        # MaxIm-style XPIXSZ is the effective pixel width after binning.
        pixel=float(header['XPIXSZ']) if header.get('XPIXSZ') else float(header.get('PIXSIZE',0))*max(1,float(header.get('XBINNING',1)))
        focal=float(header.get('FOCALLEN',header.get('FOCAL',0)))
        if pixel>0 and focal>0:
            value=206.264806247*pixel/focal
            if math.isfinite(value) and value>0:return value
    except (ValueError,TypeError,OverflowError):pass
    return None


def analysis_plane(data,header):
    """(float32 plane, channel name, pixels to take the noise from): colour images give their green, CFA
    images their measured green sites with the others interpolated in Imaging.dll (Rust/Imaging/src/plane.rs).
    The noise of a CFA image comes from one of its two green sites: interpolated ones, means of four, show half."""
    import numpy as np
    from Backend.Imaging.display import bayer_info
    if data.ndim==3:
        plane=data[...,1 if data.shape[-1]>=3 else 0].astype(np.float32,copy=False)
        return plane,'Green' if data.shape[-1]>=3 else 'Mono',plane
    info=bayer_info(header,data.shape)
    if not info:plane=data.astype(np.float32,copy=False);return plane,'Mono',plane
    from Core.imaging_native import cfa_green
    return cfa_green(data,info['effective']),'CFA Green',data[::2,info['effective'].index('G')::2]


def background_statistics(image):
    """(sky median, noise) from robust second differences; Imaging.dll does the work."""
    from Core.imaging_native import background
    return background(image)


def saturation_level(header,image=None,maximum=None):
    for key in ('SATURATE','SATLEVEL'):
        try:
            value=float(header.get(key,0))
            if math.isfinite(value) and value>0:return value
        except (ValueError,TypeError):pass
    try:
        bits=int(header.get('BITPIX',0));scale=float(header.get('BSCALE',1));offset=float(header.get('BZERO',0))
        if bits in (8,16,32) and scale>0:
            limit=((2**bits-1) if bits==8 else (2**(bits-1)-1))*scale+offset
            # A repeated plateau near full scale can be a lower-bit ADC shifted into a 16-bit word.
            if bits==16 and image is not None and maximum is not None and 0<limit-maximum<=63*scale:
                import numpy as np
                if np.count_nonzero(image==maximum)>=16:return float(maximum)
            return limit
    except (ValueError,TypeError,OverflowError):pass
    return None


def detect_stars(image,background,noise,options=None,*,saturation=None):
    """Smoothed local maxima above the threshold, each sized by its radial profile and fitted with a
    rotated elliptical Gaussian plus local sky; (stars brightest integral first, candidate count).
    Imaging.dll does the work (Rust/Imaging/src/stars.rs; against SciPy see Workspace/stars-parity.py)."""
    from Core.imaging_native import detect_stars as native
    return native(image,background,noise,dict(DETECTION,**(options or {})),saturation)
