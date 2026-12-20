"""Catalogue matching and projective geometry, independent of external tools; star matching and
resampling run in Imaging.dll."""
from __future__ import annotations
import numpy as np


def project(matrix,points):
    points=np.asarray(points,float);homogeneous=np.column_stack((points,np.ones(len(points))))@np.asarray(matrix,float).T
    with np.errstate(divide='ignore',invalid='ignore'):
        return homogeneous[:,:2]/homogeneous[:,2,None]


def similarity(source,target):
    a=source-source.mean(axis=0);b=target-target.mean(axis=0);u,_,vt=np.linalg.svd(a.T@b);rotation=vt.T@u.T
    if np.linalg.det(rotation)<0:vt[-1]*=-1;rotation=vt.T@u.T
    scale=np.sum(b*(a@rotation.T))/max(np.sum(a*a),1e-15)
    matrix=np.eye(3);matrix[:2,:2]=rotation*scale;matrix[:2,2]=target.mean(axis=0)-matrix[:2,:2]@source.mean(axis=0)
    return matrix


def register(source,target,min_pairs=10):
    """Matrix taking the source frame's pixels onto the target's, rms and matched stars, from their
    fitted stars; None when they do not match. Imaging.dll does the work (Rust/Imaging/src/align.rs)."""
    from Core.imaging_native import register as native
    points=[(s['x'],s['y']) for s in source['starList'][:256]];reference=[(s['x'],s['y']) for s in target['starList'][:256]]
    if min(len(points),len(reference))<min_pairs:return None
    return native(points,reference,source.get('width'),source.get('height'),min_pairs)


def displayed_transform(matrix,width,height):
    # Stored geometry is top-down array coordinates. Registration plots use the
    # FITS bottom-up origin and displacements opposite to the applied transform.
    flip=np.array([[1,0,0],[0,-1,height-1],[0,0,1.]])
    fit=flip@matrix@flip
    scale_x=np.hypot(fit[0,0],fit[0,1]);scale_y=np.hypot(fit[1,0],fit[1,1])
    return dict(shiftX=float(-fit[0,2]),shiftY=float(-fit[1,2]),rotation=float(np.degrees(np.arctan2(fit[0,1],fit[0,0]))),scale=float((scale_x+scale_y)/2))


def warp(image,matrix,output_shape,*,origin=(0,0),order=1,cval=0):
    """Inverse projective resampling (also affine) in Imaging.dll, as map_coordinates(prefilter=False)."""
    from Core.imaging_native import warp as native
    return native(image,np.linalg.inv(np.asarray(matrix,float)),output_shape,origin,order,cval)
