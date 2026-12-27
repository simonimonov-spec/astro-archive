"""A small neural network on NumPy: one hidden layer, an independent answer for each kind of trouble, several networks vote.
It runs on the processor, needs nothing installed and its file is a few dozen kilobytes.

Learning from the user keeps the taught network as the starting point and pays for every step away from it (L2-SP, Li,
Grandvalet & Davoine 2018, arXiv:1802.01483), so a few dozen examples correct it and do not erase it."""
from __future__ import annotations
import math
import numpy as np
from .look import NAMES,SCHEMA

KINDS=['cloud','trail','trailing','blur']
FORMAT='frame-inspector-look'
INPUTS=len(NAMES)+2   # and the halo and the number of stars against the series

def sigmoid(v):return 1/(1+np.exp(-np.clip(v,-40,40)))
class Net:
    def __init__(self,document):
        if not isinstance(document,dict) or document.get('format')!=FORMAT or document.get('schema')!=SCHEMA or document.get('kinds')!=KINDS:raise ValueError('Моделът е за друга версия на оценителя.')
        self.document=document;self.mid,self.scale,self.usual=(self.array(document[k],(n,)) for k,n in(('mid',INPUTS),('scale',INPUTS),('usual',INPUTS-1)));self.cuts=self.array(document['cuts'],(len(KINDS),))
        if (self.scale<=0).any() or not ((self.cuts>0)&(self.cuts<1)).all() or not 1<=len(document['nets'])<=16:raise ValueError('Повреден модел.')
        self.nets=[tuple(self.array(n[k],s) for k,s in zip('AaBb',((INPUTS,len(n['a'])),(len(n['a']),),(len(n['a']),len(KINDS)),(len(KINDS),)))) for n in document['nets']]
    @staticmethod
    def array(value,shape):
        a=np.array(value,float)
        if a.shape!=shape or not np.isfinite(a).all():raise ValueError('Повреден модел.')
        return a
    def standard(self,x):x=np.atleast_2d(np.asarray(x,float));return np.clip((np.where(np.isfinite(x),x,self.mid)-self.mid)/self.scale,-6,6)
    def __call__(self,x):z=self.standard(x);return np.mean([sigmoid(np.tanh(z@A+a)@B+b) for A,a,B,b in self.nets],0)
    def learned(self,x,y,weight,pull=.02,steps=120):
        """A new model from the examples ``x`` with answers ``y``. ``weight`` 0: nothing is known about that answer."""
        z=self.standard(x);nets=[]
        for net in self.nets:nets.append(descend(net,z,np.asarray(y,float),np.asarray(weight,float),pull,steps))
        return dict(self.document,nets=[dict(zip('AaBb',(np.round(p,5).tolist() for p in n))) for n in nets])

def descend(start,z,y,weight,pull,steps):
    """Minimises the weighted cross-entropy plus pull/2 * |p - start|^2."""
    from scipy.optimize import minimize
    shapes=[p.shape for p in start];ends=np.cumsum([p.size for p in start])[:-1];first=np.concatenate([p.ravel() for p in start])
    split=lambda p:[v.reshape(s) for v,s in zip(np.split(p,ends),shapes)]
    plus=(y*weight).sum(0);minus=((1-y)*weight).sum(0);v=weight*np.where(y>0,.5*(plus+minus)/np.maximum(plus,1),.5*(plus+minus)/np.maximum(minus,1));v=v/max(v.sum(),1e-9)
    def loss(p):
        A,a,B,b=split(p);h=np.tanh(z@A+a);o=h@B+b;g=v*(sigmoid(o)-y);back=(g@B.T)*(1-h*h);d=p-first
        return float((v*(np.logaddexp(0,o)-y*o)).sum()+pull/2*(d@d)),np.concatenate([(z.T@back).ravel(),back.sum(0),(h.T@g).ravel(),g.sum(0)])+pull*d
    return split(minimize(loss,first,jac=True,method='L-BFGS-B',options=dict(maxiter=steps)).x)

def entropy(p,y,weight):
    """The mean cost of the answers: smaller is better."""
    p=np.clip(p,1e-4,1-1e-4);v=np.asarray(weight,float);return float((-(y*np.log(p)+(1-y)*np.log(1-p))*v).sum()/max(v.sum(),1e-9))
