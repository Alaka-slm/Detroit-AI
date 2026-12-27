"""Lantern Archive: CPU-rendered orthographic 3D gallery. No game assets."""
import math
import random
import cv2
import numpy as np
from navigation.palette import W,H,TAGS,BANNERS,ZONES,HEADING
from qte.detect import badge


def rotate(x,y,k):
    return ((x,y),(-y,x),(-x,-y),(y,-x))[k%4]


class Gallery:
    def __init__(self,seed,final=False,jam=False,qte=False):
        self.r = r = random.Random(seed)
        self.t = 0
        self.yaw = r.randrange(4)
        self.fixed = r.random()<.25
        self.zoom = 1 if self.fixed else 1.62
        self.switch = r.choice([True,False])
        self.cut = False
        self.pan = 0
        self.side = r.choice([-1,1])
        self.x,self.y = self.side*r.uniform(7.3,8.8),r.uniform(-2.6,2.6)
        self.gaps = [r.uniform(-1.65,1.65) for _ in range(2)]
        self.boxes = []
        self.doors = []
        for x,gap in zip((-3.4,3.4),self.gaps):
            self.boxes.extend([(x-.18,-6,x+.18,gap-2,1.1),(x-.18,gap+2,x+.18,6,1.1)])
            self.doors.append((x,gap))
        # Lateral furniture and a central island, with both bypasses open.
        for side in (-1,1):
            x = side*r.uniform(4.9,5.8)
            y = r.choice([-1,1])*r.uniform(2.35,3.35)
            self.boxes.append((x-.65,y-1,x+.65,y+1,r.uniform(.55,1.3)))
            if final:
                self.boxes.append((side*7.5-.9,-5.55,side*7.5+.9,-4.55,.7))
        x,y = r.uniform(-.45,.45),r.uniform(-1.2,1.2)
        self.boxes.append((x-1,y-1.1,x+1,y+1.1,1.15))
        self.items = {"folio":(-self.side*r.uniform(7.6,8.65),r.uniform(-2.8,-1.4)),
                      "lens":(-self.side*r.uniform(7.6,8.65),r.uniform(1.5,3)),
                      "guide":(-self.side*6.95,0.)}
        self.lock_at = r.randint(8,13) if jam else None
        self.jammed = self.released = False
        self.axis = None
        self.qte_at = r.randint(20,28) if qte else None
        self.qte = self.qte_done = False
        self.success = None
        self.interactions = []
        self.collision = False
        self.banner = ""
        self.scene = 0
        self.cache = {}
        self.moves = 0
        self.turns = 0

    def zone(self):
        return "west" if self.x < -3.4 else "east" if self.x>3.4 else "hall"

    def nearby(self):
        d,k = min((math.dist((self.x,self.y),p),k) for k,p in self.items.items())
        return k if d<1.08 else None

    def advance(self,state):
        self.t += 1
        self.items["guide"] = (-self.side*6.95,.73*math.sin(self.t*.075))
        if self.qte:
            if "X" in state.buttons:
                self.qte_done = True
                self.qte = False
            return
        if self.banner:
            return
        if "A" in state.buttons or "Y" in state.buttons:
            name = self.nearby()
            self.interactions.append((name,sorted(state.buttons)))
            if name and ("Y" if name=="guide" else "A") in state.buttons:
                self.success = name
        if not self.fixed:
            if state.right[1]>.5:
                self.zoom = 1
            if abs(state.right[0])>.5:
                self.yaw = (self.yaw+(1 if state.right[0]>0 else -1))%4
                self.turns += 1
        dx,dy = rotate(state.left[0],-state.left[1],-self.yaw)
        if math.hypot(dx,dy)<.01:
            return
        self.moves += 1
        if self.moves==self.lock_at:
            self.jammed = True
            self.axis = dx,dy
        if self.jammed:
            if dx*self.axis[0]+dy*self.axis[1] >= -.04:
                return
            self.jammed,self.released = False,True
        self.collision = False
        for vx,vy in ((dx*.355,0),(0,dy*.355)):
            x,y = self.x+vx,self.y+vy
            if abs(x)>9.65 or abs(y)>5.65 or any(
                    a-.23<x<c+.23 and b-.23<y<d+.23 for a,b,c,d,_ in self.boxes):
                self.collision = True
            else:
                self.x,self.y = x,y
        if self.switch and not self.cut and abs(self.x)<3.15:
            self.yaw = (self.yaw+self.r.choice([1,2,3]))%4
            self.zoom,self.fixed,self.cut = 1,True,True
        if self.moves==self.qte_at:
            self.qte = True

    def project(self,x,y,z=0):
        u,v = rotate(x,y,self.yaw)
        scale = 23*self.zoom
        return (round(W/2+scale*(u+self.side*2.7*(self.zoom-1))),
                round(252+scale*(.79*v-.613*z)))

    def box(self,img,box,top,front):
        a,b,c,d,z = box
        corners = [(a,b),(c,b),(c,d),(a,d)]
        high = [self.project(x,y,z) for x,y in corners]
        low = [self.project(x,y) for x,y in corners]
        cv2.fillConvexPoly(img,cv2.convexHull(np.int32(low+high)),front)
        cv2.fillConvexPoly(img,np.int32(high),top)
        cv2.polylines(img,[np.int32(high)],True,(53,68,87),1)

    def background(self):
        key = self.yaw,self.zoom
        if key in self.cache:
            return self.cache[key].copy()
        img = np.full((H,W,3),(30,23,19),np.uint8)
        for a,b,k in [(-10,-3.4,"west"),(-3.4,3.4,"hall"),(3.4,10,"east")]:
            cv2.fillConvexPoly(img,np.int32([self.project(x,y) for x,y in
                              [(a,-6),(b,-6),(b,6),(a,6)]]),ZONES[k])
        for x in range(-10,11):
            cv2.line(img,self.project(x,-6),self.project(x,6),(97,77,57))
        for y in range(-6,7):
            cv2.line(img,self.project(-10,y),self.project(10,y),(97,77,57))
        for x,y in self.doors:
            cv2.line(img,self.project(x,y-1.8),self.project(x,y+1.8),TAGS["door"],3)
        for i,box in enumerate(self.boxes):
            self.box(img,box,(60,129,177) if i>=4 else (87,131,157),(42,72,99))
            if i>=4:
                a,b,c,d,z = box
                self.box(img,(a+.15,b+.15,c-.15,d-.15,z+.06),(83,149,189),(59,96,132))
        self.cache[key] = img
        return img.copy()

    def render(self):
        img = self.background()
        points = dict(self.items,self=(self.x,self.y))
        for key,(x,y) in sorted(points.items(),key=lambda item:self.project(*item[1])[1]):
            foot = self.project(x,y)
            head = self.project(x,y,.95)
            cv2.ellipse(img,foot,(10,5),0,0,360,(81,63,47),-1)
            if key in ("self","guide"):
                cv2.line(img,foot,head,(38,48,55),8)
                cv2.circle(img,head,5,(142,193,222),-1)
            else:
                self.box(img,(x-.22,y-.22,x+.22,y+.22,.45),(42,91,111),(30,51,69))
            cv2.circle(img,foot,6,(25,30,32),-1)
            cv2.circle(img,foot,4,TAGS[key],-1)
        # The HUD is painted last, independently of depth-sorted objects.
        cv2.rectangle(img,(0,0),(W-1,32),(35,27,22),-1)
        cv2.rectangle(img,(8,7),(26,25),HEADING[self.yaw],-1)
        cv2.putText(img,["N","W","S","E"][self.yaw],(31,23),0,.52,(210,200,176),1)
        cv2.rectangle(img,(65,6),(83,25),ZONES[self.zone()],-1)
        cv2.putText(img,self.zone().upper(),(91,23),0,.46,(208,192,157),1)
        cv2.putText(img,"ARCHIVE  /  "+str(self.scene),(249,22),0,.46,(210,200,176),1)
        cv2.rectangle(img,(593,6),(616,24),(70+30*(self.scene%5),81,104),-1)
        near = self.nearby()
        if near:
            cv2.rectangle(img,(192,443),(450,478),(39,35,28),-1)
            cv2.circle(img,(211,460),8,TAGS[near],-1)
            cv2.putText(img,"Y   TALK" if near=="guide" else "A   INSPECT",
                        (234,468),0,.6,(226,231,235),2)
        status = self.banner or ("qte" if self.qte else "success" if self.success else "")
        if status:
            cv2.rectangle(img,(460,5),(574,26),BANNERS[status],-1)
            cv2.putText(img,status.upper(),(468,21),0,.42,(246,246,246),1)
        if self.success:
            cv2.circle(img,(430,16),7,TAGS[self.success],-1)
        if self.qte:
            img[50:147,12:109] = badge("X")
        return img
