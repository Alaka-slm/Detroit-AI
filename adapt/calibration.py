"""Opt-in synthetic micro-motion test. No device backend, no simulator object access."""
import cv2
import numpy as np


def correlate(im,patch,point):
    h,w=patch.shape[:2]
    x,y=np.rint(point-[w/2,h/2]).astype(int)
    a,b=max(0,x-15),max(0,y-15)
    region=im[b:y+h+15,a:x+w+15]
    if region.shape[0]<h or region.shape[1]<w:
        raise ValueError('out of view')
    scores=cv2.matchTemplate(region,patch,cv2.TM_CCOEFF_NORMED)
    _,quality,_,(u,v)=cv2.minMaxLoc(scores)
    if quality<.72:
        raise ValueError('lost')
    return np.array([u+a+w/2,v+b+h/2])


def experiment(im,view,step,gain):
    """The step callable is supplied only by the offline evaluator and returns BGR pixels."""
    patches=[]
    pos=[]
    for target in view['targets']:
        if target['kind']!='person' or not target['box'] or target['confidence']<.75:
            continue
        l,t,r,b=np.rint(np.array(target['box'])*(list(im.shape[1::-1])*2)).astype(int)
        patches.append(im[t:b,l:r].copy())
        pos.append(np.array([(l+r)/2,(t+b)/2]))
    if len(pos)!=2:
        return 'ambiguous',None
    def tick(vector):
        nxt=step(vector)
        pos[:]=[correlate(nxt,p,c) for p,c in zip(patches,pos)]
    initial=np.array(pos)
    try:
        tick((gain,0.))
        right=np.array(pos)
        tick((-gain,0.))
        evidence=np.minimum(right[:,0]-initial[:,0],right[:,0]-np.array(pos)[:,0])
        if np.count_nonzero(evidence>=3)!=1:
            return 'ambiguous',None
        j=int(evidence.argmax())
        for _ in range(12):
            toward=pos[1-j]-pos[j]
            if np.linalg.norm(toward)<50:
                return 'too_close',j
            unit=toward/np.linalg.norm(toward)
            tick((unit[0]*gain,-unit[1]*gain))
            if np.linalg.norm(pos[j]-initial[j])>=28:
                return 'complete',j
        return 'stalled',j
    except ValueError:
        return 'lost',None
    finally:
        step((0.,0.))
