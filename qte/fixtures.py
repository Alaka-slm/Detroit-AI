"""Random synthetic surfaces. Truth is available only to the evaluator."""
import random
import cv2
import numpy as np
from .detect import LABELS,badge


class Generator:
    def __init__(self,seed=509):
        self.r = random.Random(seed)
        rng = np.random.default_rng(seed)
        self.backgrounds = []
        for i in range(12):
            base = rng.integers(15,215,(8+i*4,14+i*5),dtype=np.uint8)
            bg = cv2.resize(base,(1280,720))
            bg = cv2.cvtColor(bg,cv2.COLOR_GRAY2BGR)
            for _ in range(i*10):
                point = (self.r.randrange(1280), self.r.randrange(720))
                color = tuple(self.r.randrange(256) for _ in range(3))
                cv2.circle(bg,point,self.r.randrange(8,62),color,self.r.choice([-1,2,5]))
            self.backgrounds.append(bg)

    def render(self,labels,negative=False):
        r = self.r
        bg = r.choice(self.backgrounds).copy()
        if negative:
            labels = r.choice([(),("?",),("ZZ",),("P",),("8",),("NO",)])
        sizes = []
        for j,k in enumerate(labels):
            d = r.randint(56,136)
            lo,hi = j*1280//len(labels),(j+1)*1280//len(labels)
            x,y = r.randint(lo+20,hi-d-20),r.randint(20,700-d)
            alpha = r.uniform(.68,1.)
            gain = r.uniform(.72,1.06)
            tile = cv2.resize(badge(k),(d,d),interpolation=cv2.INTER_LINEAR)
            piece = bg[y:y+d,x:x+d]
            mix = cv2.addWeighted(tile,alpha*gain,piece,1-alpha,0)
            inside = tile.max(axis=2)>0
            piece[inside] = mix[inside]
            sizes.append((x,y,d,round(alpha,3),round(gain,3)))
        return bg,sizes

    def cases(self,n,neg):
        samples = [(self.r.choice(LABELS),) for _ in range(n)]
        for i in range(0,n,10):
            samples[i] = self.r.choice([("A","X"),("LB","B"),("LT","RT")])
        samples += [()] * neg
        self.r.shuffle(samples)
        return samples
