"""Display-only CFA interpolation and robust median/MAD/MTF stretching.

No source pixels are overwritten. Decimation happens after CFA reconstruction.
"""
from __future__ import annotations
import math

PATTERNS={'RGGB','BGGR','GRBG','GBRG'}

def bayer_info(header,shape,override=None):
    pattern=str(override or header.get('BAYERPAT',header.get('BAYERPATN',''))).upper().replace(' ','')
    if pattern not in PATTERNS:return None
    x=int(header.get('XBAYROFF',0))%2;y=int(header.get('YBAYROFF',0))%2
    # ROWORDER describes the sensor matrix convention. A bottom-up even-height
    # array begins on the opposite matrix row.
    if str(header.get('ROWORDER','TOP-DOWN')).upper()=='BOTTOM-UP':y=(y+shape[0]-1)%2
    effective=''.join(pattern[((row+y)%2)*2+(col+x)%2] for row in range(2) for col in range(2))
    return dict(pattern=pattern,effective=effective,x=x,y=y)

def demosaic(image,info,step=1):
    """Bilinear CFA interpolation in Imaging.dll (3×3 [1 2 1; 2 4 2; 1 2 1] mean of each colour).
    With step (one number or (rows, columns)) only those pixels are made: the full result [::step, ::step]."""
    from Core.imaging_native import demosaic as native
    return native(image,info['effective'],step)

def reduced(data,header,step):
    """The linear picture step times smaller, in colour when the header tells a CFA pattern. Each pixel is
    the mean of its block, so no star falls between the pixels shown and the noise goes down."""
    import numpy as np
    from Core.imaging_native import reduce
    info=bayer_info(header,data.shape) if data.ndim==2 else None
    if step>1:return reduce(data,step,info and info['effective'])
    return demosaic(data,info) if info else np.ascontiguousarray(data,dtype=np.float32)

def stretch(data,options=None):
    """0…1 picture and the levels used. Imaging.dll does the work: automatic (median/MAD + MTF),
    linear, manual percentiles with midtones, asinh, log, sqrt and square, gamma and negative."""
    from Core.imaging_native import stretch as native
    options=options or {};mode=int(options.get('mode',0));independent=bool(options.get('separateRgb',options.get('separate',False)))
    # Beta 1.3 UI: "fixed" reuses the black, white and midtones of another image (same stretch).
    fixed=options.get('fixed') or None
    if fixed is not None and (not isinstance(fixed,list) or not 0<len(fixed)<=3):raise ValueError('Невалидно разтягане.')
    if fixed:
        finite=lambda v:v if math.isfinite(v) else None  # Imaging.dll refuses a missing or infinite level
        try:fixed=[dict(black=finite(float(g['black'])),white=finite(float(g['white'])),midtones=finite(float(g['midtones'])) if mode==0 else None) for g in fixed]
        except (KeyError,TypeError,ValueError):raise ValueError('Невалидно разтягане.') from None
    settings=dict(mode=mode,fixed=fixed,gamma=float(options.get('gamma',1)),negative=bool(options.get('negative')))
    if mode==2:settings.update(blackPercent=float(options.get('blackPercent',0)),whitePercent=float(options.get('whitePercent',100)),
                               midtone=float(options.get('midtone',options.get('midtones',.5))))
    if mode==2 and not (0<=settings['blackPercent']<=100 and 0<=settings['whitePercent']<=100):
        raise ValueError('Percentiles must be in the range [0, 100]')  # as numpy did
    return native(data,independent,settings)
