"""Bounded simulation-only arbitration. No model, device or window I/O."""
from dataclasses import dataclass
from collections import deque
import math
from controller.actions import parse_action
from controller.backends import Simulated
from .detect import KEYS, ANGLES, TRAJECTORIES, LABELS

RANK = {"optional":1, "movement":2, "decision":3, "qte":4}


def compile_step(labels):
    if not labels or any(x not in LABELS for x in labels):
        raise ValueError("unknown prompt")
    if len(labels)>1 and (any(k not in KEYS for k in labels) or len(set(labels))!=len(labels)):
        raise ValueError("ambiguous combination")
    kind,sep,key = labels[0].partition(":")
    if sep and kind in ("L","R"):
        side = "left" if kind=="L" else "right"
        if key in TRAJECTORIES:
            return dict(op="spin",ms=120,side=side,angle=0,sweep=TRAJECTORIES[key],strength=1)
        return dict(op="hold",ms=40,state={side:dict(angle=ANGLES[key],strength=1)})
    keys = labels if len(labels)>1 else (key if sep else kind).split("+")
    state = {"buttons":[k for k in keys if k not in ("LT","RT")]}
    for k in keys:
        if k in ("LT","RT"):
            state[k.lower()] = 1
    if kind=="3X":
        return dict(op="tap",ms=20,count=3,gap_ms=18,state=state)
    return dict(op="hold",ms=800 if kind=="HOLD" else 30,state=state)


@dataclass(frozen=True)
class Intent:
    scene: str
    event: str
    purpose: str
    labels: tuple
    issued: float
    expires: float

    def permits(self, scene,event,purpose,labels,now):
        return (bool(purpose) and (scene,event,purpose,labels)==
                (self.scene,self.event,self.purpose,self.labels) and
                self.issued<=now<self.expires<=self.issued+5)


class Scheduler:
    def __init__(self,engine):
        if type(engine.backend) is not Simulated:
            raise ValueError("simulation only")
        self.engine = engine
        self.rank = 0

    @property
    def owner(self):
        if not self.engine.armed:
            return "safety"
        if not self.engine.active:
            return "idle"
        return next(k for k,v in RANK.items() if v==self.rank)

    def submit(self,owner,step,deadline,ident):
        e = self.engine
        e.tick()
        now = e.clock()
        wall = e.wall_ms()
        ttl = min(5000,math.floor((deadline-now)*1000))
        if not e.armed or ttl<=0 or wall<=e.last_issued:
            return False
        cmd = parse_action(dict(type="action",id=ident,priority="qte" if owner=="qte" else "normal",
                                issued_ms=wall,expires_ms=wall+ttl,steps=[step]))
        if e.active:
            if RANK[owner]<=self.rank:
                return False
            e.cancel()
        e.submit(cmd,now)
        self.rank = RANK[owner]
        return True


class Reflex:
    def __init__(self,engine):
        self.scheduler = Scheduler(engine)
        self.events = deque(maxlen=256)
        self.recent = deque(maxlen=3)
        self.last = None
        self.used = set()
        self.scene = None
        self.failure = ""
        self.serial = 0
        self.approved = False

    def emit(self,kind,now,**data):
        self.events.append(dict(kind=kind,at=now,**data))

    def react(self,hits,frame_time,scene,event,deadline,*,mechanical=False,
              purpose="",intent=None,simultaneous=False,required_count=None):
        """Trusted context is external. Unknown or competing prompts never default to mechanical."""
        e = self.scheduler.engine
        e.tick()
        now = e.clock()
        self.approved = False
        if not e.armed:
            return e.reason
        if not scene or not event or not 0<=now-frame_time<.150 or not now<deadline:
            e.cancel()
            self.failure = "stale"
            return self.failure
        if scene!=self.scene:
            if self.scene is not None:
                e.cancel()
            self.scene,self.last = scene,None
        labels = tuple(h.label for h in hits)
        identity = (scene,event,labels)
        if not labels or any(not h.accepted for h in hits):
            if self.scheduler.owner=="qte":
                e.cancel()
            self.last = None
            if labels:
                self.failure = "low_confidence"
            return "low_confidence" if labels else "clear"
        if required_count is not None and len(labels)!=required_count:
            e.cancel()
            self.failure = "incomplete_group"
            return self.failure
        if (scene,event) in self.used and identity!=self.last:
            e.cancel()
            return "changed_or_replayed"
        if identity==self.last:
            return "duplicate"
        self.emit("sudden",now,event=event,labels=labels)
        if self.scheduler.owner=="qte":
            e.cancel()
        if not mechanical:
            if not intent or not intent.permits(scene,event,purpose,labels,now):
                e.cancel()
                self.failure = "pending_decision"
                return self.failure
            deadline = min(deadline,intent.expires)
        if len(labels)>1 and not simultaneous:
            e.cancel()
            self.failure = "pending_decision"
            return self.failure
        try:
            step = compile_step(labels)
            self.serial += 1
            duration = (step["ms"]+step.get("gap_ms",0))*step.get("count",1)
            if deadline-now < (duration+15)/1000:
                raise ValueError("insufficient_time")
            if not self.scheduler.submit("qte",step,deadline,"reflex-"+str(self.serial)):
                return "busy"
        except ValueError as exc:
            self.failure = str(exc)
            self.emit("failure",now,reason=self.failure)
            return self.failure
        self.last = identity
        self.used.add((scene,event))
        self.approved = True
        self.recent.append(now)
        if len(self.recent)==3 and now-self.recent[0]<1:
            self.emit("streak",now)
        if deadline-now<.2:
            self.emit("near_timeout",now)
        return "issued"
