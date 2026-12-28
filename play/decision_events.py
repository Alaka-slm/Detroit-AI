"""State transitions for one player. No game input or storage dependencies."""
from dataclasses import dataclass
from difflib import SequenceMatcher
import re
import cv2
import numpy as np


def clean(s):
    return re.sub(r'[^a-zA-Z0-9一-龥]', '', s)[:400]


def similar(a,b):
    return a==b or bool(a and b and SequenceMatcher(None,a,b,autojunk=False).ratio()>=.82)


def urgent(text):
    return any(k in text for k in ('限时选择','倒计时','剩余时间','对话选项','立即选择','限时决定'))


@dataclass
class Observation:
    image: object
    text: str
    hint: str
    urgent: bool
    camera: int

    @classmethod
    def from_frame(cls,frame,text,card,camera):
        im=cv2.resize(frame.image,(160,90),interpolation=cv2.INTER_AREA)
        return cls(cv2.cvtColor(im,cv2.COLOR_BGR2GRAY),clean(text),clean(card.get('text','')),urgent(text),camera)

    def compare(self,other):
        diff=cv2.absdiff(self.image,other.image)
        # Exclude the central actor and HUD from the background comparison.
        bg=np.hstack((diff[24:75,4:56],diff[24:75,104:156]))
        moved=float((bg>20).mean())>.12 and float(bg.mean())>5
        actor=float((diff[22:82,57:103]>32).mean())>.20
        scene=self.camera!=other.camera or moved
        new_text=not similar(self.text,other.text)
        hint=not similar(self.hint,other.hint)
        return scene,actor,new_text,hint


class Gate:
    """One recovery request using changed diagnostic data, then a local lock."""
    def __init__(self):
        self.last=None
        self.when=-1e6
        self.misses=0
        self.decision=None
        self.repeat=False
        self.wait=False
        self.failure=''
        self.last_urgent=None
        self.called=False
        self.issued=False
        self.progress=False
        self.recent=[]

    def record(self,d,issued,progress,reason):
        prior=self.decision
        self.repeat=bool(prior and prior['scene']==d['scene'] and
                         similar(prior['goal'],d['goal']) and prior['action']==d['action'])
        self.decision=d
        self.wait=d['action'] in ('WAIT','OBSERVE') and d['scene']!='explore'
        self.failure=reason
        self.issued=issued
        self.progress=progress
        self.misses=0 if progress else self.misses+1
        self.called=False

    def route(self,obs,now,*,driving=False,feedback=False):
        if self.last is None:
            return ('urgent' if obs.urgent else 'initial','full')
        scene,actor,text,hint=obs.compare(self.last)
        # Countdown ticks alone do not start a second decision.
        if obs.urgent and (not self.last.urgent or self.last_urgent!=re.sub(r'\d+','',obs.text)):
            return 'urgent','full'
        if obs.urgent and self.last.urgent and not scene:
            return None
        if now-self.when<.8:
            return None
        # An OCR label blinking off and on is not a succession of new events.
        duplicate=any(now-at<12 and not any(obs.compare(old)) for at,old in self.recent[:-1])
        if duplicate and not scene and not feedback:
            text=hint=False
        if self.misses>=2 and not (scene or text or hint or driving):
            return ('fault','none')
        if hint and obs.hint:
            return 'tutorial','crop'
        if scene:
            return 'scene','full'
        if text or hint:
            return ('new_text','json') if obs.text and not hint and not actor else ('prompt_change','full')
        if driving:
            return None
        if feedback and (actor or (cv2.absdiff(obs.image,self.last.image)>35).sum()>=35):
            return 'action_feedback','full'
        if self.wait:
            return None
        if self.misses==1 and not self.called:
            return 'executor_review','json'
        if self.progress and not self.called and self.decision['action'] in ('EXPLORE','WALK','APPROACH'):
            return 'plan_complete','json'
        return None

    def mark(self,obs,now):
        self.recent=(self.recent+[(now,obs)])[-8:]
        self.last=obs
        self.when=now
        self.called=True
        if obs.urgent:
            self.last_urgent=re.sub(r'\d+','',obs.text)

