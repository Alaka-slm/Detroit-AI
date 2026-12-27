"""Re-evaluate legacy samples. All truth comparisons stay on this side of the boundary."""
import json
import time
import cv2
import numpy as np
from vision.ocr import LocalOCR
from vision.capture import Frame
from navlab.world import Gallery
from play.natural import paint
from .evaluate import OUT, stats, pixels, iou, center, cached_view
from .nano import Nano
from .panel import files


def audit():
    nano=Nano()
    hits=[0,0]
    people=0
    first=[]
    for seed in range(81000,81024):
        g=Gallery(seed,True)
        g.zoom=1
        for f in range(4):
            g.x-=g.side*.25
            g.t+=1
            im=paint(g)
            boxes=[pixels(im,t['box']) for t in nano.detect(im) if t['class']==0]
            people+=len(boxes)
            for j,pos in enumerate(((g.x,g.y),g.items['guide'])):
                x,y=g.project(*pos)
                truth=[x-9,y-27,x+9,y]
                hits[j]+=int(any(iou(t,truth)>=.5 for t in boxes))
                if seed==81000 and f==0:
                    view=cached_view('legacy',im)
                    pred=[pixels(im,t['box']) for t in view['targets'] if t['kind']=='person']
                    first.append(min(float(np.linalg.norm(np.subtract(center(t),center(truth)))) for t in pred))
    im=cv2.imread(str(files('pause')[0]))
    proposals=nano.detect(im)
    return dict(legacy_frames=96,nano_hits=hits,nano_people=people,legacy_terra_center_error=first,
                pause_nano=proposals)


def roi_probe():
    im=cv2.imread(str(files('pause')[0]))
    roi=im[265:430,94:343].copy()
    ocr=LocalOCR('windows')
    times=[]
    matches=0
    for i in range(10):
        f=Frame(i,0,time.perf_counter(),roi,(94,265),im.shape[1::-1],0)
        items,ms=ocr.read(f)
        times.append(ms)
        matches+=int(any('暂停' in v['text'].replace(' ','') for v in items))
    return dict(windows_pause_roi=stats(times),pause_matches=matches)


if __name__=='__main__':
    import sys
    import threading
    import os
    roi='--roi' in sys.argv
    if roi:
        timeout=threading.Timer(20,lambda:os._exit(124))
        timeout.daemon=True
        timeout.start()
    values=roi_probe() if roi else audit()
    print(values,flush=True)
    (OUT/('roi.json' if roi else 'audit.json')).write_text(json.dumps(values,indent=2))
