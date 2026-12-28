"""Foreground-only, image guided stick leases. No simulation or game world data."""
import math
import time
import threading
from collections import deque
from pathlib import Path
import cv2
import numpy as np

from adapt.menu import frame, read, LocalOCR
from controller.actions import State, polar
from .formal_actions import DIRECTIONS, blocked, delta, ReflexWindow
from .formal_actions import SPATIAL_TASK
from .tutorial import (casual, corner, parse, right_stick, tutorial, Tutorials, extra_instruction,
                       subtitle, INSTRUCTIONS)
from .decision_events import urgent

clock=time.perf_counter
NAV=('WALK','APPROACH','EXPLORE')
# Recorded starts: the character needs 1.5 to 1.9 s of steady stick before moving.
MIN_WALK=3.2
START_GRACE=3.5
# Real walks never looked still for more than two samples (0.36 s) once under way.
STILL_SAMPLES=4
# Longest walk on one answer from the player, however long the next answer takes.
MAX_WALK=12.
GUIDE=('探索用 EXPLORE 或 WALK，direction 选当前画面可通行地面的屏幕方向。'
       '不需要看见最终目的地。接近可见地标用 APPROACH，给出初始方向和地标框。'
       '本地光流将持续执行数秒。若迷路，用 LOOK 环顾，比较未走过的方向。'
       'navigation 给出本地试过的方向、运动估计和受阻位置。镜头切换后重新判断，'
       '不要重复卡住的方向。MOVE 仅用于微调。没有新观察时不要重复解说目标。'+SPATIAL_TASK)


def thumb(f):
    return cv2.cvtColor(cv2.resize(f.image,(512,288),interpolation=cv2.INTER_AREA),cv2.COLOR_BGR2GRAY)


def tracks(a,b,mask):
    pts=cv2.goodFeaturesToTrack(a,200,.006,7,mask=mask)
    if pts is None:
        return np.empty((0,2)),np.empty((0,2))
    opts=dict(winSize=(19,19),maxLevel=3)
    q,ok,e=cv2.calcOpticalFlowPyrLK(a,b,pts,None,**opts)
    r,ok2,_=cv2.calcOpticalFlowPyrLK(b,a,q,None,**opts)
    good=((ok*ok2).ravel()>0)&(e.ravel()<24)&(np.linalg.norm((r-pts)[:,0],axis=1)<1.4)
    return pts[good,0],q[good,0]


def affine(x,y):
    if len(x)<5:
        return None,0
    mat,ok=cv2.estimateAffinePartial2D(x,y,ransacReprojThreshold=2.1)
    return (mat,int(ok.sum())) if mat is not None else (None,0)


def measure(a,b):
    # Central strip is a proxy for the actor, never world position.
    mask=np.zeros_like(a)
    mask[22:260,18:494]=255
    mask[22:78,315:]=0
    p,q=tracks(a,b,mask)
    bg=(p[:,0]<188)|(p[:,0]>324)
    mat,n=affine(p[bg],q[bg])
    diff=float(cv2.absdiff(a,b).mean())
    cut=diff>40 and (n<14 or n<.28*len(p))
    if mat is None or n<7:
        return dict(n=n,cut=cut,dx=0.,dy=0.,scale=1.,body=0.,spread=0.,actor_x=0.)
    dx,dy=mat@np.array([256,144,1])-np.array([256,144])
    residual=(q-p@mat[:,:2].T-mat[:,2])
    mask[:]=0
    mask[42:268,225:289]=255
    actor,nxt=tracks(a,b,mask)
    mid=nxt-actor@mat[:,:2].T-mat[:,2]
    return dict(n=n,cut=bool(cut),dx=round(float(dx),2),dy=round(float(dy),2),
                scale=round(math.hypot(*mat[:,0]),4),
                body=round(float(np.percentile(np.linalg.norm(mid,axis=1),75)),2) if len(mid)>4 else 0.,
                actor_x=round(float(np.median(mid[:,0])),2) if len(mid)>4 else 0.,
                spread=round(float(np.percentile(np.linalg.norm(residual[bg],axis=1),75)),2))


class Landmark:
    def __init__(self,box):
        self.rect=np.array(box)*[512,288,512,288]
        self.width=self.rect[2]-self.rect[0]
        self.ratio=1.
        self.gap=None

    def update(self,a,b):
        x,y,r,d=self.rect.astype(int)
        mask=np.zeros_like(a)
        mask[max(0,y):max(0,d),max(0,x):max(0,r)]=255
        p,q=tracks(a,b,mask)
        mat,n=affine(p,q)
        if n<5 or not .83<math.hypot(*mat[:,0])<1.22:
            return False
        scale=math.hypot(*mat[:,0])
        cx,cy=mat@np.array([(x+r)/2,(y+d)/2,1])
        self.ratio*=scale
        w=self.width*self.ratio
        h=(self.rect[3]-self.rect[1])*scale
        self.rect=np.array([cx-w/2,cy-h/2,cx+w/2,cy+h/2])
        self.gap=round(math.hypot(cx-256,cy-182),1)
        return 5<cx<507 and 4<cy<284


class Navigator:
    def __init__(self,source,pad,stop,emit,folder=None,ocr_factory=LocalOCR):
        self.source,self.pad,self.stop,self.emit=source,pad,stop,emit
        self.folder=Path(folder) if folder else None
        self.ocr_factory=ocr_factory
        self.history=deque(maxlen=18)
        self.worker=None
        self.cancel=threading.Event()
        self.result=None
        self.fault=None
        self.alert=None
        self.track={}
        self.revision=0
        self.turn_update=None
        self.steer_results={}
        self.views=deque(maxlen=16)
        self.mapping={}
        self.tutorials=Tutorials()
        self.thinking=threading.Event()
        self.progress_at=None
        self.phase='idle'
        # The picture and text behind the start and the latest check, for later review.
        self.readings={}
        # Notices walked past on this walk. They are recorded and otherwise ignored.
        self.passed=[]
        self.notice_at=None
        self.prompt_folder=self.folder

    def active(self):
        return self.worker is not None and self.worker.is_alive()

    def healthy(self):
        """Under way, with visible progress within the last second."""
        return (self.active() and self.phase=='walk' and not self.alert and self.progress_at is not None
                and clock()-self.progress_at<1.)

    def alerted(self):
        if self.alert:
            return dict(dialogue='dialogue',interact='look_would_interact').get(self.alert[0],'prompt')
        return None

    def notice(self,card,raw,f):
        """Note text, time and picture once each time the notice appears."""
        now=clock()
        if self.notice_at is None or now-self.notice_at>1.5:
            row=dict(text=card['text'],raw=raw,at=round(now-self.started,2) if self.started else 0.,file=None)
            if self.prompt_folder:
                self.prompt_folder.mkdir(parents=True,exist_ok=True)
                row['file']=f'prompt-{self.uid}-{f.number}.jpg'
                small=cv2.resize(f.image,(1280,720),interpolation=cv2.INTER_AREA)
                (self.prompt_folder/row['file']).write_bytes(cv2.imencode('.jpg',small)[1].tobytes())
            self.passed.append(row)
            self.emit(event='prompt_passed',id=self.uid,**row)
        self.notice_at=clock()

    def renew(self,turn,direction,seen,seconds=None):
        """A fresh answer from the player extends the walk without letting go of the stick."""
        self.turn_update=(turn,DIRECTIONS[direction],max(MIN_WALK,seconds or 7.6),seen.start+18)
        self.thinking.clear()

    def context(self):
        return dict(active=self.active(),motion=self.track,attempts=list(self.history)[-6:],
                    camera=self.revision,avoid=self.avoid(),observed_mapping=self.mapping)

    def avoid(self):
        return [v['direction'] for v in list(self.history)[-5:] if v['camera']==self.revision
                and v['reason'] in ('stalled','recovery_scan','revisited')]

    def halt(self):
        self.thinking.clear()
        if self.worker:
            self.cancel.set()
            self.worker.join()
            self.worker=None
        if self.fault:
            raise self.fault

    def start(self,d,seen,uid,bank=None,seconds=None):
        self.halt()
        self.result=self.track={}
        self.alert=self.turn_update=None
        self.steer_results={}
        self.readings={}
        self.passed=[]
        self.notice_at=None
        self.looking=d['action']=='LOOK'
        self.cancel.clear()
        self.start_time=clock()
        self.progress_at=None
        self.phase='observe'
        self.uid='nav-'+str(uid)
        self.seconds=seconds or (7.6 if d['confidence']>=.8 else 4.6)
        if d['action']!='LOOK':
            self.seconds=max(MIN_WALK,self.seconds)
        self.limit=min(seen.start+18,d.get('valid_until',float('inf')))
        self.deadline=min(self.limit,self.start_time+self.seconds)
        self.worker=threading.Thread(target=self._run,args=(d,seen,bank or {}),daemon=True)
        self.worker.start()

    def watch(self):
        try:
            ocr=self.ocr_factory('windows')
            while not self.cancel.is_set() and not self.stop():
                f=self.source.latest
                if f is None:
                    return
                self.alert=self.inspect(ocr,f)
                if self.alert:
                    return
                # Look again sooner while a prompt is still too unclear to sort.
                self.cancel.wait(.12 if self.tutorials.unclear is None else .04)
        except Exception as e:
            self.alert=('ocr_error',str(e))

    def inspect(self,ocr,f):
        """Read one picture. Return why to stop at once, or None to carry on."""
        raw=corner(ocr,f)
        card=parse(raw)
        line=subtitle(ocr,f)
        self.readings['last']=dict(frame=f,corner=raw,card=card,line=line,words='')
        if line:
            return 'dialogue',line[:100]
        words=read(ocr,f)[0]
        self.readings['last']=dict(frame=f,corner=raw,card=card,line=line,words=words)
        self.checked=f.start
        if urgent(words) or blocked(words) or self.tutorials.changes(self.card,card):
            return 'prompt',card
        if extra_instruction(words,card,self.shown_text+self.tutorials.texts()):
            return 'instruction',words[:100]
        if self.looking and right_stick(card,words):
            return 'interact',card
        if casual(card):
            self.notice(card,raw,f)
        return None

    def snapshot(self,f,k):
        if self.folder:
            path=self.folder/(self.uid+'-'+str(k)+'.jpg')
            cv2.imwrite(str(path),cv2.resize(f.image,(768,432),interpolation=cv2.INTER_AREA))

    def _run(self,d,seen,bank):
        self.started=None
        self.ticks=0
        self.phase='observe'
        self.checked=clock()
        self.detail={}
        self.last_frame=None
        watcher=None
        why='cancelled'
        try:
            f=frame(self.source)
            ocr=self.ocr_factory('windows')
            # Prompts in the frame that produced this plan were already considered.
            before=tutorial(ocr,seen)
            self.shown_text=[t for t in [before.get('text',''),*read(ocr,seen)[0].split('|')]
                             if any(k in t for k in INSTRUCTIONS)]
            raw=corner(ocr,f)
            self.card=parse(raw)
            words=read(ocr,f)[0]
            self.readings['start']=dict(frame=f,corner=raw,card=self.card,line='',words=words)
            if blocked(words) or urgent(words):
                why='sensitive_screen'
                return
            if subtitle(ocr,f):
                why='dialogue'
                return
            if (self.tutorials.changes(before,self.card)
                    or extra_instruction(words,self.card,self.shown_text+self.tutorials.texts())):
                why='new_instruction'
                return
            if casual(self.card):
                self.notice(self.card,raw,f)
            if self.looking and (right_stick(self.card,words) or self.tutorials.interact_near()):
                # The same stick answers the prompt. Turning the view would press it.
                why='look_would_interact'
                return
            if delta(seen,f)>17:
                why='view_changed'
                return
            self.deadline=min(self.limit,clock()+self.seconds)
            if d['action']!='LOOK' and self.deadline-clock()<MIN_WALK-.1:
                why='too_late'
                return
            self.checked=clock()
            watcher=threading.Thread(target=self.watch,daemon=True)
            watcher.start()
            why=self.drive(d,seen,bank)
        except Exception as exc:
            why='fault'
            self.fault=exc
            self.emit(event='nav_fault',error=repr(exc))
        finally:
            self.cancel.set()
            self.pad.neutral()
            end=clock()
            duration=end-(self.started or end)
            if self.last_frame:
                self.snapshot(self.last_frame,'end')
            if watcher:
                watcher.join(.8)
            if why=='cut':
                self.revision+=1
                self.mapping.clear()
            elif self.detail.get('moving',0)>=3 and not self.detail.get('recoveries'):
                self.mapping[d['direction']]=dict(background_x=self.detail.get('flow_x'),
                    background_y=self.detail.get('flow_y'),first_ms=self.detail.get('first_motion_ms'),
                    landmark_ratio=self.detail.get('size'),confidence='relative_only')
            self.result=dict(id=self.uid,reason=why,action=d['action'],direction=d['direction'],
                camera=self.revision-int(why=='cut'),ms=round(1000*duration),ticks=self.ticks,
                hz=round(self.ticks/max(.01,duration),1),xinput_read=self.ticks>0,
                visual_confirmed=False,change=round(delta(seen,self.last_frame),2) if self.last_frame else 0,
                **self.detail)
            self.history.append(self.result)
            self.emit(event='nav_end',feedback=self.result,alert=self.alert)

    def drive(self,d,seen,bank):
        f=frame(self.source)
        if delta(seen,f)>17:
            return 'stale'
        anchor=Landmark(d['box']) if d['action']=='APPROACH' and d['box'] else None
        if anchor:
            self.emit(event='landmark_start',id=self.uid,box=d['box'],skill=d.get('skill','ApproachTarget'))
        prev=thumb(f)
        if anchor and not anchor.update(thumb(seen),prev):
            return 'target_lost'
        check=ReflexWindow(bank,d,f,self.uid,self.deadline) if d.get('armed','NONE')!='NONE' else None
        direction=d['direction']
        angle=DIRECTIONS.get(direction,90)
        if direction in self.avoid() and not anchor and not d.get('spatial'):
            angle=next((x for x in (angle+45,angle-45,angle+90,angle-90)
                       if (x%360) not in [DIRECTIONS.get(k) for k in self.avoid()]),angle)
        power=.68 if d['confidence']<.70 else .86
        look=d['action']=='LOOK'
        speed=.62 if look else power
        current=angle
        previous=None
        ref=f
        last=f
        mark=f.start
        still=0
        start_angle=angle
        next_tick=clock()
        self.phase='look' if look else 'walk'
        settling=clock()
        latest=settling+MAX_WALK
        walked=0
        self.snapshot(f,0)
        self.detail=dict(moving=0,turning=0,recoveries=0,moving_ms=0,outages_ms=[])
        dropped=False
        focus_epoch=self.pad.focus_epoch
        recovered_lease=False
        last_write=None
        initial=prev
        tried=[a for im,a in self.views if cv2.absdiff(im,prev).mean()<8]
        if not anchor and d['action']=='EXPLORE' and angle in tried and not d.get('spatial'):
            angle=current=next((a for a in ((angle+45)%360,(angle-45)%360,(angle+90)%360,(angle-90)%360)
                                if a not in tried),angle)
        self.views.append((prev,angle))
        if d.get('probe'):
            speed=min(.52,speed)
            power=speed
        self.detail['actual_direction']=min(DIRECTIONS,key=lambda k:abs((DIRECTIONS[k]-angle+180)%360-180))
        applied_turn=None
        crossing=False
        while not self.cancel.is_set() and not self.stop():
            wait=next_tick-clock()
            if wait>0 and self.cancel.wait(wait):
                break
            if self.alert or clock()-self.checked>.85:
                return self.alerted() or 'ocr_timeout'
            if (self.deadline-clock()<.3 and self.thinking.is_set() and not crossing
                    and d.get('skill')!='Turn' and self.healthy()):
                # The player is still thinking and the way is clear, so keep going.
                self.deadline=max(self.deadline,min(self.limit,latest,clock()+.6))
            if clock()+.025>=self.deadline:
                return 'expired'
            f=frame(self.source,last.start,timeout=.18)
            self.last_frame=f
            if f.full_size!=seen.full_size or f.image[::16,::16].std()<5:
                return 'blocked'
            if check and check.check(f):
                self.alert=('qte',check.key)
                return 'qte'
            if delta(last,f)>25:
                return 'cut'
            now=clock()
            if self.turn_update is not None and self.phase=='walk':
                update=self.turn_update
                self.turn_update=None
                if isinstance(update,tuple):
                    applied_turn,angle,seconds,self.limit=update
                    self.deadline=max(self.deadline,min(self.limit,now+seconds))
                    latest=now+MAX_WALK
                    self.detail['renewed']=self.detail.get('renewed',0)+1
                else:
                    angle=update
                anchor=None
                speed=power
                if abs((angle-current+180)%360-180)>50:
                    # Turning round takes as long as setting off.
                    settling=now
                    walked=still=0
            if f.start-ref.start>=.18:
                now_im=thumb(f)
                v=measure(prev,now_im)
                if v['cut']:
                    return 'cut'
                if anchor:
                    if not anchor.update(prev,now_im):
                        return 'target_lost'
                    self.detail['tracked']=self.detail.get('tracked',0)+1
                    v.update(size=round(anchor.ratio,3),distance_px=anchor.gap)
                    self.detail.update(size=v['size'],distance_px=anchor.gap)
                    near=anchor.ratio>1.65 or (anchor.ratio>1.22 and anchor.gap<38)
                    cx=(anchor.rect[0]+anchor.rect[2])/1024
                    angle=start_angle+max(-32,min(32,(.5-cx)*65))
                    speed=max(.42,min(power,1.75-anchor.ratio+.15))
                    if near:
                        if (d.get('skill')!='PassThrough' or abs(cx-.5)>.18 or self.detail['moving']<2):
                            return 'near'
                        # One bounded threshold probe. Crossing still requires a later scene check.
                        crossing=True
                        self.deadline=min(self.deadline,now+.75)
                        anchor=None
                        self.detail['crossing_probe']=True
                        speed=.54
                bg=math.hypot(v['dx'],v['dy'])
                if v['n']<7:
                    label='unknown'
                else:
                    if look:
                        label='camera' if bg>1 else 'limited'
                    elif bg>1.35 or abs(v['scale']-1)>.006 or v['spread']>1.5:
                        label='translation_candidate' if v['body']>.85 or v['spread']>.8 or abs(v['scale']-1)>.005 else 'pan_uncertain'
                    else:
                        label='turn_or_animation' if v['body']>.65 else 'stationary'
                progress=label=='translation_candidate'
                if progress and self.phase=='walk':
                    # The first shifts can be the camera settling, not steps.
                    if now-settling>1.2:
                        walked+=1
                        self.progress_at=now
                    if self.started:
                        self.detail['moving_ms']+=round(1000*max(0,min(.30,f.start-max(ref.start,self.started))))
                    for axis in ('x','y'):
                        k='flow_'+axis
                        self.detail[k]=round(self.detail.get(k,0)+v['d'+axis],2)
                self.detail['moving']+=int(progress and self.phase=='walk')
                self.detail['turning']+=int(label=='turn_or_animation')
                if progress and self.started:
                    self.detail.setdefault('first_motion_ms',round((now-self.started)*1000))
                self.track=dict(state=label,phase=self.phase,angle=round(current),frame=f.number,**v)
                self.emit(event='motion',id=self.uid,**self.track)
                if d.get('skill')=='Turn' and self.detail['turning']>=2 and (progress or self.detail['turning']>=4):
                    return 'turned'
                if crossing and label in ('unknown','stationary'):
                    return 'passage_probe'
                if self.phase=='walk':
                    still=0 if progress else still+1
                    # Setting off is never "stuck". Once walking, a wall stops it at once.
                    if ((walked>=3 and still>=STILL_SAMPLES) or
                            (walked<3 and now-settling>=START_GRACE and still>=STILL_SAMPLES)):
                        return 'lost_features' if label=='unknown' else 'stalled'
                    if self.started and now-self.started>2 and progress and cv2.absdiff(initial,now_im).mean()<4:
                        return 'revisited'
                prev,ref=now_im,f
            if self.stop() or self.cancel.is_set() or self.alert:
                break
            current+=max(-12,min(12,(angle-current+180)%360-180))
            axes=polar(current,speed)
            value=State(right=axes) if look else State(left=axes)
            # Frame acquisition and optical flow can use up the remaining lease.
            if self.deadline-clock()<.025:
                return 'expired'
            try:
                if not self.pad.steer(self.uid,previous,value,f,self.deadline):
                    if self.deadline-clock()<.020:
                        return 'expired'
                    if self.stop() or not self.pad.valid():
                        return 'interlock'
                    if clock()-f.start>.115:
                        return 'stale_frame'
                    return 'xinput_unconfirmed'
            except ValueError as error:
                if str(error)=='lost stick lease':
                    if (not recovered_lease and not self.cancel.is_set() and not self.stop()
                            and self.pad.can_recover_stick(self.uid,focus_epoch)):
                        # The watchdog already centered the device. Revalidate
                        # the next frame, without reattaching or replaying input.
                        recovered_lease=True
                        previous=None
                        self.detail['lease_recoveries']=1
                        dropped=True
                        self.emit(event='stick_lease_recovery',id=self.uid,
                                  gap_ms=round(1000*(clock()-last_write)) if last_write else None)
                        last=f
                        continue
                    if last_write is not None:
                        self.detail['outages_ms'].append(round(1000*(clock()-last_write)))
                    return 'lease_lost'
                raise
            wrote=clock()
            if dropped and last_write is not None:
                # From the last confirmed push to the next one.
                self.detail['outages_ms'].append(round(1000*(wrote-last_write)))
            dropped=False
            if last_write is not None:
                self.detail['max_tick_gap_ms']=max(self.detail.get('max_tick_gap_ms',0),
                                                   round(1000*(wrote-last_write)))
            last_write=wrote
            if not self.started:
                self.started=clock()
                self.emit(event='input',action=d['action'],id=self.uid,direction=direction,
                          left=value.left,right=value.right,xinput=True,deadline_ms=round((self.deadline-now)*1000))
            previous=self.uid
            self.ticks+=1
            if applied_turn is not None:
                self.detail['actual_direction']=min(DIRECTIONS,key=lambda k:abs((DIRECTIONS[k]-angle+180)%360-180))
                self.detail['steered']=True
                self.steer_results.setdefault(applied_turn,self.detail['moving'])
            if self.folder:
                self.emit(event='stick',id=self.uid,frame=f.number,phase=self.phase,
                          left=[round(x,3) for x in value.left],right=[round(x,3) for x in value.right])
                if f.start-mark>=.55:
                    self.snapshot(f,self.ticks)
                    mark=f.start
            last=f
            next_tick=max(next_tick+.05,clock()+.002)
        return self.alerted() or 'interrupted'

