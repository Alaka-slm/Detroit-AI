"""Optional CPU-only NanoDet proposals, separate from semantic authority."""
import cv2
import numpy as np
import onnxruntime as ort
from .saves import PRIVATE,digest,plain


class Nano:
    def __init__(self):
        p=plain(PRIVATE/'development'/'nanodet'/'nanodet.onnx')
        if digest(p)!='4b82da9944b88577175ee23a459dce2e26e6e4be573def65b1055dc2d9720186':
            raise ValueError('unexpected weights')
        opt=ort.SessionOptions()
        opt.log_severity_level=3
        opt.intra_op_num_threads=2
        opt.inter_op_num_threads=1
        self.s=ort.InferenceSession(str(p),opt,providers=['CPUExecutionProvider'])

    def detect(self,im):
        h,w=im.shape[:2]
        ratio=416/max(w,h)
        a,b=round(w*ratio),round(h*ratio)
        x,y=(416-a)//2,(416-b)//2
        rgb=np.zeros((416,416,3),np.float32)
        rgb[y:y+b,x:x+a]=cv2.resize(im,(a,b))[:,:,::-1]
        rgb=(rgb-np.float32([103.53,116.28,123.675]))/np.float32([57.375,57.12,58.395])
        out=self.s.run(None,{'input.1':rgb.transpose(2,0,1)[None]})
        props=[]
        for cls,reg in zip(out[:3],out[3:]):
            n=int(np.sqrt(cls.shape[1]))
            stride=416/n
            for j in np.flatnonzero(cls[0].max(1)>=.35):
                k=int(cls[0,j].argmax())
                raw=reg[0,j].reshape(4,8)
                prob=np.exp(raw-raw.max(axis=1,keepdims=True))
                dist=(prob@np.arange(8))/prob.sum(1)*stride
                cx,cy=(j%n+.5)*stride-.5-x,(j//n+.5)*stride-.5-y
                rect=([cx,cy,cx,cy]+dist*[-1,-1,1,1])/[a,b,a,b]
                props.append((float(cls[0,j,k]),k,np.clip(rect,0,1).tolist()))
        kept=[]
        for score,k,box in sorted(props,reverse=True):
            if not any(k==v['class'] and overlap(box,v['box'])>.6 for v in kept):
                kept.append(dict(score=score,**{'class':k},box=box))
        return kept


def overlap(a,b):
    l,t,r,d=a
    x,y,u,v=b
    inter=max(0,min(r,u)-max(x,l))*max(0,min(d,v)-max(t,y))
    return inter/max(1e-9,(r-l)*(d-t)+(u-x)*(v-y)-inter)
