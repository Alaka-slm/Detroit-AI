"""Original marker-free station waiting room. Only observe() and move() face the player."""
import math
import cv2
import numpy as np
from PIL import Image,ImageDraw,ImageOps

W,H=960,540


def draw_room(variant):
    im=Image.new('RGB',(W,H),'#c8bba2')
    d=ImageDraw.Draw(im)
    def rect(box,c):
        d.rectangle(box,c)
    def line(p,c,w=1):
        d.line(p,c,w)
    def poly(p,c):
        d.polygon(p,c)
    def oval(b,c):
        d.ellipse(b,c)
    # Plaster, baseboard, rafters and perspective parquet.
    rect((0,316,W,H),'#967459')
    for j in range(-18,19):
        line((480+32*j,316,480+100*j,540),'#624e42',2)
        line((482+32*j,316,482+100*j,540),'#bc9677')
    for y in (328,347,373,410,466,536):
        line((0,y,W,y),'#634f42',2)
    poly([(0,0),(960,0),(825,51),(122,51)],'#8c8274')
    poly([(0,0),(122,51),(122,316),(0,395)],'#958e7e')
    poly([(960,0),(825,51),(825,316),(960,395)],'#a89b86')
    rect((117,45,829,56),'#624f3c')
    rect((119,220,826,319),'#59685e')
    for x in range(120,828,18):
        line((x,220,x,315),'#46544e')
    for y in (217,311):
        rect((118,y,828,y+7),'#403e34')
        line((118,y,828,y),'#a88459',2)
    # Morning light from a broad window.
    rect((163,80,388,224),'#594637')
    rect((171,87,380,215),'#d5e5df')
    for x,y,r in [(198,180,27),(264,183,24),(338,187,31),(295,197,25)]:
        oval((x-r,y-r,x+r,y+r),'#97aaa0')
    for x in (172,240,312,378):
        line((x,86,x,218),'#725d49',5)
    for y in (99,136,211):
        line((169,y,380,y),'#796449',4)
    rect((155,215,395,225),'#88705a')
    rect((160,74,390,96),'#a98764')
    for y in range(77,97,5):
        line((160,y,390,y),'#695341')
    poly([(124,337),(345,337),(606,540),(245,540)],'#bd9974')
    for x in (154,239,324):
        line((x,337,x+165,540),'#92755a',4)
    # Wooden door with inset panels, wall clock and landscape print.
    rect((654,78,793,321),'#433831')
    rect((663,86,783,317),'#805638')
    for y,h in [(97,102),(212,89)]:
        rect((674,y,772,y+h),'#543d2b')
        rect((678,y+4,769,y+h-4),'#916746')
        rect((683,y+8,765,y+h-9),'#80573c')
    oval((677,201,688,212),'#e4c183')
    oval((523,76,577,130),'#453f33')
    oval((527,80,573,126),'#ece2cf')
    line((538,95,550,103,558,89),'#373632',2)
    rect((431,128,513,192),'#483d32')
    rect((435,132,509,188),'#fff0ce')
    rect((440,137,504,183),'#a1b9bc')
    poly([(440,167),(460,147),(492,180),(504,164),(504,183),(440,183)],'#65736a')
    # Bench with cushion, side table and potted plant.
    for x in (151,372):
        rect((x,277,x+11,355),'#48362c')
    d.rounded_rectangle((145,247,393,302),10,'#6d4931')
    for x in (151,230,309):
        d.rounded_rectangle((x,251,x+76,297),8,'#8b684d')
    rect((136,302,400,322),'#533a2b')
    d.rounded_rectangle((136,292,400,309),6,'#a37b54')
    for x in (807,908):
        rect((x,275,x+10,377),'#564231')
    rect((798,267,929,293),'#684d35')
    rect((792,261,935,271),'#906b47')
    for j in range(11):
        x=861+int(43*math.cos(j*1.7))
        y=209-int(35*math.sin(j*.91))
        line((859,245,x,y),'#46503a',3)
        oval((x-13,y-8,x+13,y+8),['#566748','#718656','#384e3c'][j%3])
    poly([(837,225),(882,225),(876,260),(843,260)],'#9e6347')
    rect((833,222,885,230),'#c38a67')
    def person(x,y,s,back):
        def pts(*a):
            return tuple(round((x if i%2==0 else y)+v*s) for i,v in enumerate(a))
        c,shade=('#424d51','#2a343d') if back else ('#875f46','#694836')
        if variant==2:
            c,shade=('#776351','#554638') if back else ('#44535a','#303d45')
        oval(pts(-36,-6,36,5),'#5b4a3d')
        for side in (-1,1):
            z=side*14
            line(pts(z,-100,z+side*4,-8),'#30343b',round(21*s))
            oval(pts(z-10,-13,z+12,0),'#262321')
            line(pts(side*28,-145,side*40,-83),shade,round(15*s))
            oval(pts(side*40-6,-88,side*40+6,-68),'#bf8d70')
        rect(pts(-10,-178,10,-150),'#bb8668')
        poly([pts(a,b) for a,b in [(-32,-153),(-9,-165),(10,-165),(32,-153),(30,-83),(-31,-83)]],c)
        line(pts(-28,-138,0,-132,28,-138),shade,2)
        line(pts(0,-131,0,-85),shade,2)
        oval(pts(-20,-208,20,-165),'#c99171')
        oval(pts(-22,-213,21,-172 if back else -190),'#352d28')
        if back:
            rect(pts(-18,-190,18,-175),'#352d28')
            line(pts(-16,-163,0,-157,16,-163),'#a6a092',3)
        else:
            for a in [-8,7]:
                oval(pts(a,-186,a+2,-184),'#373332')
            line(pts(-5,-174,4,-174),'#744836',2)
        return pts(-47,-213,47,0)
    back=im.copy()
    other=person(566,353,1,False)
    actor=np.any(np.array(im)!=np.array(back),axis=2)
    # A leather travel case with handle, brass catches, shadows and piping.
    x=691 if variant!=2 else 645
    oval((x-65,412,x+69,425),'#6a5341')
    d.rounded_rectangle((x-20,320,x+20,351),6,None,'#3e3128',6)
    d.rounded_rectangle((x-59,337,x+59,417),8,'#482f25')
    d.rounded_rectangle((x-55,340,x+55,412),7,'#995e38','#cf9a65',2)
    for k in (-34,34):
        rect((x+k-5,338,x+k+5,414),'#593b29')
        rect((x+k-6,355,x+k+6,364),'#d4ad68')
    line((x-56,353,x+56,353),'#573926',2)
    hero=person(273 if variant!=2 else 354,523,1.56,True)
    truth=dict(player_candidate=hero,person=other,item=(x-59,320,x+59,417),door=(654,78,793,321))
    if variant==1:
        im=ImageOps.mirror(im)
        truth={k:(W-r,y,W-l,b) for k,(l,y,r,b) in truth.items()}
    rng=np.random.default_rng(857+variant)
    y,x=np.ogrid[:H,:W]
    light=.89+.22*np.exp(-((x-245-variant*180)**2+(y-120)**2)/115000)
    noise=rng.normal(0,2,(H,W))+rng.normal(0,1.4,(1,W))
    pic=np.clip(np.array(im)*light[:,:,None]+noise[:,:,None],0,255).astype('uint8')
    if variant==1:
        actor=actor[:,::-1]
    return cv2.cvtColor(pic,cv2.COLOR_RGB2BGR),truth,actor


class Room:
    def __init__(self,variant=0):
        self.base,self.truth,self.actor=draw_room(variant)
        self.back=cv2.inpaint(self.base,self.actor.astype('uint8'),3,cv2.INPAINT_TELEA)
        self.walk=0
        self.pan=0.
        self.zoom=1.
        self.blocked=False
        self.cover=False

    def move(self,turn,forward):
        if not self.blocked:
            self.pan+=float(np.clip(turn,-1,1))*11
            self.zoom*=1+.018*float(np.clip(forward,-1,1))

    def matrix(self):
        z=self.zoom
        return np.float32([[z,0,W/2*(1-z)-self.pan*z],[0,z,H*.64*(1-z)]])

    def observe(self):
        source=self.base
        if self.walk:
            source=self.back.copy()
            source[np.roll(self.actor,self.walk,axis=1)]=self.base[self.actor]
        im=cv2.warpAffine(source,self.matrix(),(W,H),borderMode=cv2.BORDER_REPLICATE)
        if self.cover:
            cv2.rectangle(im,(594,0),(795,H),(68,65,60),-1)
            cv2.line(im,(607,0),(607,H),(84,80,73),5)
        return im

    def score_box(self,key):
        box=np.float32(self.truth[key]).reshape(1,2,2)
        if key=='person':
            box[:,:,0]+=self.walk
        return cv2.transform(box,self.matrix()).flatten().tolist()
