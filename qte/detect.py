"""An original circular prompt vocabulary. All coordinates are physical pixels."""
from dataclasses import dataclass
from functools import lru_cache
import cv2
import string
import numpy as np
from vision.capture import crop_bounds

KEYS = "A B X Y LB RB LT RT LS RS UP DOWN LEFT RIGHT".split()
ANGLES = {"E":0, "N":90, "W":180, "S":270}
TRAJECTORIES = {"ARC":90, "CW":-360, "CCW":360}
LABELS = (KEYS + ["HOLD:"+k for k in KEYS] + ["3X:"+k for k in KEYS] +
          [side+":"+d for side in "LR" for d in (*ANGLES,*TRAJECTORIES)] +
          ["A+B","X+Y","LB+RB","LT+RT"])
RING = (248,215,29)


@lru_cache(maxsize=128)
def badge(label):
    img = np.zeros((97,97,3),np.uint8)
    cv2.circle(img,(48,48),47,(17,14,12),-1)
    cv2.circle(img,(48,48),44,RING,6,cv2.LINE_AA)
    first,sep,last = label.partition(":")
    main = last if sep else first
    def title(s, y, limit, size, stroke):
        font = cv2.FONT_HERSHEY_DUPLEX
        scale = min(size,limit/cv2.getTextSize(s,font,1,stroke)[0][0])
        (w,h),_ = cv2.getTextSize(s,font,scale,stroke)
        cv2.putText(img,s,(48-w//2,y+h//2),font,scale,(250,250,250),stroke,cv2.LINE_AA)
    if sep:
        title(first,28,49,.61,1)
    if first in ("L","R") and sep:
        if last in ANGLES:
            a = np.deg2rad(ANGLES[last])
            v = np.rint([np.cos(a)*17,-np.sin(a)*17]).astype(int)
            cv2.arrowedLine(img,tuple((48,56)-v),tuple((48,56)+v),(255,255,255),4,cv2.LINE_AA,tipLength=.39)
        else:
            title(last,57,58,.93,2)
    else:
        title(main,57 if sep else 48,63,1.31 if sep else 1.55,2)
    return img


@dataclass(frozen=True)
class Hit:
    label: str
    box: tuple
    score: float
    threshold: float
    accepted: bool


def feature(tile):
    gray = cv2.cvtColor(cv2.resize(tile,(48,48),interpolation=cv2.INTER_AREA),cv2.COLOR_BGR2GRAY)
    v = gray[7:41,7:41].astype(np.float32)
    v[~MASK] = 0
    v[MASK] -= v[MASK].mean()
    return v.ravel()/max(1.,cv2.norm(v))


Y,X = np.ogrid[:34,:34]
MASK = (Y-16.5)**2+(X-16.5)**2 < 18.5**2


class Detector:
    def __init__(self, labels=LABELS):
        self.labels = list(labels)
        negatives = [c for c in string.ascii_uppercase+string.digits+"?!" if c not in self.labels]
        negatives += [k[::-1] for k in KEYS if len(k)>1 and k[::-1] not in self.labels]
        self.bank = np.stack([feature(badge(k)) for k in self.labels+negatives+["ZZ","NO"]])

    def read(self, frame, roi=(0,0,1,1)):
        h,w = frame.image.shape[:2]
        x0,y0,x1,y1 = crop_bounds(roi,w,h)
        img = frame.image[y0:y1,x0:x1]
        # Cyan dominance isolates the ring before any template evaluation.
        blue,green,red = cv2.split(img)
        dominance = cv2.min(cv2.subtract(green,red),cv2.subtract(blue,red))
        contours = []
        for threshold in (52,22):
            mask = cv2.threshold(dominance,threshold,255,cv2.THRESH_BINARY)[1]
            contours.extend(cv2.findContours(mask,cv2.RETR_LIST,cv2.CHAIN_APPROX_SIMPLE)[0])
        hits = []
        for c in contours:
            x,y,a,b = cv2.boundingRect(c)
            if not (43 <= a <= 170 and abs(a-b)<=max(2,a*.045)):
                continue
            if not .71 < cv2.contourArea(c)/(a*b) < .83:
                continue
            if cv2.contourArea(c,oriented=True)<0:
                continue
            pad = round(a*.096)
            x,y,a,b = x-pad,y-pad,a+2*pad,b+2*pad
            if min(x,y)<0 or x+a>img.shape[1] or y+b>img.shape[0]:
                continue
            patch = img[y:y+b,x:x+a]
            # Match at the fitted scale and adjacent borders for raster rounding.
            scores = self.bank @ feature(patch)
            if min(x,y)>2 and x+a+2<img.shape[1] and y+b+2<img.shape[0]:
                for t in (1,-1,-2,2):
                    scores = np.maximum(scores,self.bank @ feature(img[y-t:y+b+t,x-t:x+a+t]))
            i = int(scores.argmax())
            if i>=len(self.labels) or scores[i]<.67:
                continue
            best = float(scores[i])
            margin = best-float(np.partition(scores,-2)[-2])
            threshold = .875 + max(0,72-a)*.001 + max(0,55-patch.std())*.001
            px,py = frame.origin[0]+x0+x,frame.origin[1]+y0+y
            hits.append(Hit(self.labels[i],(px,py,px+a,py+b),round(best,4),
                            round(float(threshold),4),bool(best>=threshold and margin>.012)))
        unique = []
        for hit in sorted(hits,key=lambda h:-h.score):
            match = next((h for h in unique if max(abs(x-y) for x,y in zip(h.box,hit.box))<9),None)
            if match is None:
                unique.append(hit)
            elif hit.label!=match.label and hit.accepted:
                unique[unique.index(match)] = Hit(match.label,match.box,match.score,match.threshold,False)
        return sorted(unique,key=lambda hit:hit.box[0])
