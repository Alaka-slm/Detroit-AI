"""Monotonic deadlines and an explicit text-only handoff. No model calls."""
from collections import deque
from dataclasses import dataclass
import json
import math
import re
import cv2
import numpy as np
from .control import Intent
from .detect import LABELS


@dataclass(frozen=True)
class Estimate:
    seconds: float | None
    confidence: float
    fraction: float | None = None


class Timer:
    """Calibrated green progress track or countdown from an existing OCR snapshot."""
    def __init__(self):
        self.previous = None
        self.prediction = None

    def read(self,scene,event,now,track=None,text=""):
        fraction = None
        estimate = None
        if track is not None and track.size:
            mask = cv2.inRange(track,(0,145,0),(125,255,130))
            cols = (mask>0).mean(axis=0)>.65
            if cols.any() and cols[0] and np.count_nonzero(np.diff(cols))<=1:
                fraction = float(cols.mean())
                if self.previous:
                    old_scene,old_event,at,prior = self.previous
                    dt = now-at
                    if (old_scene,old_event)==(scene,event) and .03<=dt<=2 and prior-fraction>.01:
                        estimate = fraction*dt/(prior-fraction)
                if (not self.previous or self.previous[:2]!=(scene,event)
                        or now-self.previous[2]>=.03 and
                        (abs(self.previous[3]-fraction)>.01 or now-self.previous[2]>=2)):
                    self.previous = (scene,event,now,fraction)
            else:
                self.previous = None
        value = re.search(r"(?:剩余|倒计时|timeleft)[:：]?(\d{1,3}(?:\.\d+)?)秒?",re.sub(r"\s+","",text.lower()))
        if value:
            seconds = float(value[1])
            if estimate is not None and abs(estimate-seconds)>max(1,seconds*.25):
                return Estimate(min(estimate,seconds),.25,fraction)
            return Estimate(seconds,.85,fraction)
        if estimate is not None:
            self.prediction = (scene,event,now,now+estimate)
        elif fraction is not None and self.prediction:
            s,e,at,deadline = self.prediction
            if (s,e)==(scene,event) and 0<=now-at<=.2:
                estimate = max(0,deadline-now)
        else:
            self.prediction = None
        return Estimate(estimate,.65 if estimate is not None else 0.,fraction)


class Decisions:
    def __init__(self):
        self.scene = None
        self.open = {}
        self.closed = set()
        self.log = deque(maxlen=512)
        self.outbox = {}

    def _close(self,event,now,reason):
        item = self.open.pop(event)
        self.outbox.pop(event,None)
        self.closed.add((self.scene,event))
        sent = item.get("sent")
        self.log.append(dict(kind=reason,scene=self.scene,event=event,at=now,
                             submitted=sent is not None,
                             wait_ms=None if sent is None else round((now-sent)*1000,1)))

    def tick(self,scene,now):
        for event,item in list(self.open.items()):
            if scene!=self.scene:
                self._close(event,now,"scene_changed")
            elif now>=item["deadline"]:
                self._close(event,now,"missed_choice")
        self.scene = scene

    def request(self,scene,event,options,deadline,now,goal="",confidence=1.):
        """options maps semantic choices to explicit tuples of permitted controls."""
        self.tick(scene,now)
        if (not scene or not event or (scene,event) in self.closed or not options
                or not math.isfinite(deadline) or deadline<=now or not 0<=confidence<=1):
            return False
        if any(not k or not v or any(label not in LABELS for label in v) for k,v in options.items()):
            return False
        options = {k:tuple(v) for k,v in options.items()}
        old = self.open.get(event)
        if old:
            if old["options"]!=options or old["goal"]!=goal:
                self._close(event,now,"options_changed")
                return False
            old["deadline"] = min(deadline,old["deadline"])
            old["confidence"] = min(confidence,old["confidence"])
            return True
        item = dict(scene=scene,event=event,options=options,goal=goal,deadline=deadline,
                    confidence=confidence)
        self.open[event] = self.outbox[event] = item
        self.log.append(dict(kind="sudden",scene=scene,event=event,at=now))
        return True

    def next_json(self,now):
        self.tick(self.scene,now)
        if not self.outbox:
            return None
        item = min(self.outbox.values(),key=lambda x:x["deadline"])
        item["sent"] = now
        del self.outbox[item["event"]]
        return json.dumps(dict(priority="urgent",scene=self.scene,event=item["event"],
            options=list(item["options"]),goal=item["goal"],confidence=item["confidence"],
            remaining_ms=int((item["deadline"]-now)*1000)),ensure_ascii=False,separators=(",",":"))

    def resolve(self,scene,event,choice,now):
        self.tick(self.scene,now)
        item = self.open.get(event)
        if (scene!=self.scene or not item or choice not in item["options"] or item["confidence"]<.6):
            self.log.append(dict(kind="rejected",scene=scene,event=event,at=now))
            return None
        self._close(event,now,"decided")
        return Intent(scene,event,choice,item["options"][choice],now,min(now+5,item["deadline"]))

    def dispatch(self,scheduler,scene,event,choice,visible,frame_time):
        """Execute only the externally selected option, while the same UI is still visible."""
        from .control import compile_step
        now = scheduler.engine.clock()
        self.tick(self.scene,now)
        item = self.open.get(event)
        if (not item or scene!=self.scene or not 0<=now-frame_time<.15
                or not scheduler.engine.armed or scheduler.owner=="qte"
                or not visible or not all(h.accepted for h in visible)
                or any(len(v)!=1 for v in item["options"].values())
                or tuple(h.label for h in visible)!=tuple(v[0] for v in item["options"].values())
                or len(set(h.label for h in visible))!=len(visible)):
            return False
        if choice not in item["options"] or item["options"][choice][0] not in LABELS:
            return False
        step = compile_step(item["options"][choice])
        if step["op"]!="hold" or step["ms"]>50 or item["deadline"]-now<(step["ms"]+15)/1000:
            return False
        intent = self.resolve(scene,event,choice,now)
        if not intent:
            return False
        try:
            issued = scheduler.submit("decision",step,intent.expires,"chosen")
        except ValueError:
            issued = False
        self.log.append(dict(kind="issued" if issued else "failure",scene=scene,event=event,at=now))
        return issued
