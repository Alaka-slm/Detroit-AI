"""Generic image-only LK tracking. No tags, fixture geometry, controller or tool calls."""
from dataclasses import dataclass
from queue import Queue, Empty
import time
import cv2
import numpy as np


@dataclass(frozen=True)
class Screen:
    width:int
    height:int
    dpi:int=96
    origin:tuple=(0,0)

    def __post_init__(self):
        if min(self.width,self.height,self.dpi)<=0:
            raise ValueError('invalid screen')

    def pixel(self,p):
        if len(p)!=2 or not all(0<=v<=1 for v in p):
            raise ValueError('outside frame')
        return tuple(min(n-1,round(v*n)) for v,n in zip(p,(self.width,self.height)))

    def logical(self,p):
        return tuple((v+o)*96/self.dpi for v,o in zip(self.pixel(p),self.origin))

    def normalized(self,p):
        result=tuple((v*self.dpi/96-o)/n for v,o,n in zip(p,self.origin,(self.width,self.height)))
        self.pixel(result)
        return result


def gray(im):
    return cv2.cvtColor(im,cv2.COLOR_BGR2GRAY)


def patch(im,box):
    x,y,r,b=np.rint(box).astype(int)
    return im[max(0,y):max(0,b),max(0,x):max(0,r)]


def motion(a,b,roi=None):
    mask=None
    origin=np.zeros(2)
    scale=1
    if roi is not None:
        x,y,r,d=np.rint(roi).astype(int)
        x,y=max(0,x-32),max(0,y-32)
        origin=np.array([x,y])
        a,b=a[y:d+32,x:r+32],b[y:d+32,x:r+32]
        mask=np.zeros_like(a)
        patch(mask,roi-np.tile(origin,2))[:]=255
    elif min(a.shape)>=400:
        scale=2
        a,b=(cv2.resize(v,None,fx=.5,fy=.5,interpolation=cv2.INTER_AREA) for v in (a,b))
    pts=cv2.goodFeaturesToTrack(a,110 if roi is None else 60,.009,5,mask=mask)
    if pts is None or len(pts)<4:
        return None,0
    params=dict(winSize=(17,17),maxLevel=2)
    dst,ok,err=cv2.calcOpticalFlowPyrLK(a,b,pts,None,**params)
    back,ok2,_=cv2.calcOpticalFlowPyrLK(b,a,dst,None,**params)
    keep=(ok*ok2).ravel().astype(bool)&(err.ravel()<23)&(np.linalg.norm((back-pts)[:,0],axis=1)<1.6)
    if keep.sum()<4:
        return None,0
    mat,good=cv2.estimateAffinePartial2D(pts[keep],dst[keep],ransacReprojThreshold=2.5)
    if mat is None or good.sum()<4 or not .86<np.linalg.norm(mat[0,:2])<1.16:
        return None,0
    mat[:,2]=mat[:,2]*scale+origin-mat[:,:2]@origin
    return mat,int(good.sum())


class Tracker:
    def __init__(self):
        self.requests=Queue(1)
        self.generation=0
        self.box=None
        self.prev=None
        self.lost=True
        self.last=-1
        self.last_request=-1e9
        self.reason='initial'
        self.stall=0

    def seek(self,im,frame,why,now):
        if not self.lost or why=='cut':
            self.generation+=1
            self.last_request=-1e9
        self.lost=True
        self.reason=why
        self.box=None
        if now-self.last_request>=1.5:
            self.last_request=now
            try:
                self.requests.get_nowait()
            except Empty:
                pass
            self.requests.put_nowait((self.generation,frame,why,im.copy()))
        elif not self.requests.empty():
            # Refresh an unsent request without increasing the request rate.
            try:
                self.requests.get_nowait()
            except Empty:
                pass
            else:
                self.requests.put_nowait((self.generation,frame,why,im.copy()))
        return {'status':why,'box':None,'review':True}

    def seed(self,im,frame,target,generation=0):
        if generation!=self.generation or frame<self.last or not self.lost:
            return False
        if target['confidence']<.75 or target['review'] or not target['box']:
            return False
        h,w=im.shape[:2]
        box=np.asarray(target['box'])*[w,h,w,h]
        if not np.all(np.isfinite(box)) or min(box)<0 or max(box[::2])>w or max(box[1::2])>h:
            return False
        if min(box[2:]-box[:2])<12:
            return False
        ref=patch(gray(im),box)
        if ref.std()<6:
            return False
        self.template=cv2.resize(ref,(56,56))
        self.prev=gray(im)
        self.last=frame
        self.box=box
        self.anchor=box.copy()
        self.lost=False
        self.stall=0
        self.reason=''
        return True

    def update(self,im,frame,driving=False,now=None):
        if frame<=self.last:
            raise ValueError('out-of-order frame')
        self.last=frame
        now=time.monotonic() if now is None else now
        current=gray(im)
        prev=self.prev
        self.prev=current
        if prev is None or prev.shape!=current.shape:
            return self.seek(im,frame,'cut' if prev is not None else 'initial',now)
        delta=float(cv2.absdiff(prev,current).mean()/255)
        if current.std()<4:
            return self.seek(im,frame,'obscured',now)
        mat,n=motion(prev,current)
        if delta>.12 or (delta>.058 and n<16):
            return self.seek(im,frame,'cut',now)
        if self.lost:
            return self.seek(im,frame,'reobserve',now)
        local,count=motion(prev,current,self.box)
        if local is None:
            return self.seek(im,frame,'lost',now)
        box=cv2.transform(self.box.reshape(1,2,2),local).flatten()
        h,w=current.shape
        limits=np.array([w,h,w,h])
        if min(box[2:]-box[:2])<10 or min(box)<-2 or max(box-limits)>2:
            return self.seek(im,frame,'out_of_view',now)
        box=np.clip(box,0,limits)
        chip=cv2.resize(patch(current,box),(56,56))
        quality=float(cv2.matchTemplate(chip,self.template,cv2.TM_CCOEFF_NORMED)[0,0])
        if not quality>=.66:
            return self.seek(im,frame,'appearance',now)
        # A low-speed approach can be subpixel on one frame. Test net progress.
        if not driving or np.linalg.norm(box-self.anchor)>=1.2:
            self.anchor=box.copy()
            self.stall=0
        else:
            self.stall+=1
        if self.stall>=5:
            return self.seek(im,frame,'possible_obstacle_or_lock',now)
        self.box=box
        camera=None
        if mat is not None:
            offset=mat@np.array([w/2,h/2,1])-[w/2,h/2]
            camera=[*offset.tolist(),float(np.linalg.norm(mat[0,:2]))]
        return dict(status='tracked',box=(box/limits).tolist(),review=False,quality=quality,
                    change=delta,features=count,camera=camera,background_features=n)


def correction(state,scale_goal):
    """Image servo suggestion for a simulator, never a device command."""
    if state['review'] or not state['box']:
        return 0.,0.
    l,t,r,b=state['box']
    dx=(l+r)/2-.5
    if abs(dx)>.023:
        return float(np.clip(dx*10,-1,1)),0.
    if r-l<scale_goal:
        return 0.,float(np.clip((scale_goal-r+l)*90,.28,1))
    return 0.,0.
