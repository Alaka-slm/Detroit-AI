"""Screen-space observations. This module has no dependency on the simulator."""
from dataclasses import dataclass
import math
import cv2
import numpy as np
from vision.analysis import Motion
from qte.detect import Detector
from .palette import W,H,TAGS,BANNERS,HEADING,ZONES

STEP = 5


def token(pixel,colors):
    return next((k for k,v in colors.items() if tuple(pixel)==v),None)


def candidates(img,color):
    mask = cv2.inRange(img,color,color)
    contours,_ = cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    result = []
    for c in contours:
        x,y,w,h = cv2.boundingRect(c)
        if cv2.contourArea(c)>=5:
            result.append((x+w//2,y+h//2+33))
    return result


@dataclass
class View:
    scene: int
    zone: str
    heading: int
    status: str
    tags: dict
    doors: list
    prompt: str
    receipt: str
    flow: tuple
    tracks: int
    change: float
    cut: bool
    grid: object
    qte: list


class Sight:
    def __init__(self):
        self.detector = Detector()
        self.previous = None
        self.motion = Motion()
        self.heading = None

    def read(self,frame):
        img = frame.image
        if img.shape!=(H,W,3):
            raise ValueError("expected archive test surface")
        area = img[33:443]
        tags = {}
        for k,v in TAGS.items():
            locations = candidates(area,v)
            if k=="door":
                doors = locations
            elif len(locations)==1:
                tags[k] = locations[0]
        gray = cv2.cvtColor(cv2.resize(area,(320,205)),cv2.COLOR_BGR2GRAY)
        flow = (0.,0.)
        tracks = 0
        if self.previous is not None:
            pts = cv2.goodFeaturesToTrack(self.previous,72,.02,8)
            if pts is not None:
                end,ok,error = cv2.calcOpticalFlowPyrLK(self.previous,gray,pts,None,winSize=(13,13),maxLevel=2)
                valid = (ok.ravel()==1)&(error.ravel()<18)
                tracks = int(valid.sum())
                if tracks:
                    flow = tuple(float(v) for v in np.median((end-pts)[valid,0,:]*2,axis=0))
        self.previous = gray
        change,events = self.motion.observe(frame)
        heading = token(img[14,14],dict(enumerate(HEADING)))
        cut = self.heading is not None and (self.heading!=heading or "scene_cut" in events)
        self.heading = heading
        # Floor is predominantly blue. Raised obstacles and outside are excluded.
        b,g,r = cv2.split(img)
        mask = cv2.inRange(cv2.subtract(b,r),23,90)
        mask[:33] = 0
        mask[443:] = 0
        mask = cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((7,7),np.uint8))
        for x,y in doors:
            cv2.circle(mask,(x,y),7,255,-1)
        for x,y in tags.values():
            cv2.ellipse(mask,(x,y-6),(12,18),0,0,360,255,-1)
        # Door strips are traversable.
        mask[cv2.inRange(img,TAGS["door"],TAGS["door"])>0] = 255
        mask = cv2.erode(mask,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(17,15)))
        grid = mask[2::STEP,2::STEP]>0
        status = token(img[10,463],BANNERS)
        if heading is None or "black" in events:
            status = "occluded"
        qte = self.detector.read(frame,(0,.08,.2,.25)) if status=="qte" else []
        prompt = token(img[460,211],TAGS)
        if prompt:
            text = np.zeros((36,216),np.uint8)
            cv2.putText(text,"Y   TALK" if prompt=="guide" else "A   INSPECT",(0,25),0,.6,255,2)
            actual = cv2.cvtColor(img[443:479,234:450],cv2.COLOR_BGR2GRAY)
            if cv2.matchTemplate(actual,text,cv2.TM_CCOEFF_NORMED)[0,0]<.96:
                prompt = None
        return View(int(img[10,600,0]),token(img[10,70],ZONES),heading,status,tags,doors,
                    prompt,token(img[16,430],TAGS),flow,tracks,change,cut,grid,qte)
