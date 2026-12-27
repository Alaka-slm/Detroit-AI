"""Independent held-out measurement. Restore no tag colours or synthetic heading."""
import json
import cv2
import numpy as np
from navlab.world import Gallery
from navigation.sight import Sight
from .core import ROOT,frame


def paint(g):
    canvas=np.full((480,640,3),(47,48,53),np.uint8)
    floor=np.int32([g.project(x,y) for x,y in [(-10,-6),(10,-6),(10,6),(-10,6)]])
    cv2.fillConvexPoly(canvas,floor,(116,148,174))
    for j in range(-11,12):
        cv2.line(canvas,g.project(-10,.5*j),g.project(10,.5*j),(97,128,154),1)
    for box in g.boxes:
        g.box(canvas,box,(76,106,119),(41,67,84))
    for name,(x,y) in dict(g.items,self=(g.x,g.y)).items():
        a,b=g.project(x,y)
        cv2.ellipse(canvas,(a,b),(9,4),0,0,360,(64,71,85),-1)
        if name in ('self','guide'):
            coat=(81,63,39) if name=='self' else (49,75,139)
            cv2.rectangle(canvas,(a-5,b-19),(a+5,b-4),coat,-1)
            cv2.circle(canvas,(a,b-22),5,(119,177,216),-1)
            cv2.ellipse(canvas,(a,b-23),(5,5),0,180,360,(35,42,57),-1)
            for k in (-3,3):
                cv2.line(canvas,(a+k,b-5),(a+k,b),(27,41,50),3)
        elif name=='folio':
            cv2.rectangle(canvas,(a-7,b-9),(a+6,b),(117,155,206),-1)
            cv2.line(canvas,(a-3,b-7),(a-3,b),(44,58,73),2)
        else:
            cv2.circle(canvas,(a,b-4),6,(128,144,115),-1)
            cv2.circle(canvas,(a+2,b-6),2,(203,207,198),-1)
    yy,xx=np.indices(canvas.shape[:2])
    return np.clip(canvas*(.86+.12*np.cos((xx+yy)/155))[:,:,None],0,255).astype('uint8')


def run():
    rows=[]
    folder=ROOT/'untagged'
    folder.mkdir(exist_ok=True,parents=True)
    for seed in range(81000,81024):
        g=Gallery(seed,True)
        g.zoom=1
        marked,plain=Sight(),Sight()
        for i in range(4):
            g.x-=g.side*.25
            g.t+=1
            a,b=g.render(),paint(g)
            if seed==81000 and i==0:
                cv2.imwrite(str(folder/'comparison.png'),np.hstack((a,b)))
            for label,reader,pic in [('control',marked,a),('plain',plain,b)]:
                view=reader.read(frame(i,pic))
                rows.append(dict(seed=seed,mode=label,self_found='self' in view.tags,
                                 guide='guide' in view.tags,items=sum(k in view.tags for k in ['lens','folio']),
                                 blocked=view.status=='occluded',tracks=view.tracks))
    (folder/'rows.json').write_text(json.dumps(rows))
    for label in ('control','plain'):
        group=[r for r in rows if r['mode']==label]
        print(label,len(group),{k:sum(r[k] for r in group) for k in ('self_found','guide','items','blocked','tracks')})


if __name__=='__main__':
    run()
