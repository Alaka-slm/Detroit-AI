"""Route an already detected frame, without treating a glyph as a story decision."""
from dataclasses import dataclass
from .control import Reflex
from .decisions import Decisions, Timer


@dataclass(frozen=True)
class Context:
    scene: str
    event: str
    deadline: float
    purpose: str = ""
    mechanical: bool = False
    simultaneous: bool = False
    required_count: int | None = None


class Tracker:
    """Conservative fallback for synthetic streams lacking explicit event identifiers."""
    def __init__(self):
        self.scene = None
        self.sequence = 0
        self.labels = ()
        self.absent_since = None

    def observe(self,scene,hits,at):
        if self.scene!=scene:
            self.labels = ()
            self.absent_since = None
            self.scene = scene
        if not hits:
            if self.absent_since is None:
                self.absent_since = at
            if at-self.absent_since >= .08:
                self.labels = ()
            return None
        self.absent_since = None
        if not all(hit.accepted for hit in hits):
            return None
        labels = tuple(hit.label for hit in hits)
        if labels!=self.labels:
            self.sequence += 1
            self.labels = labels
        return f"visual-{self.sequence}"


class Channel:
    """Only the control thread calls these methods. Poll outbox from that same thread."""
    def __init__(self,engine):
        self.reflex = Reflex(engine)
        self.decisions = Decisions()
        self.timer = Timer()
        self.engine = engine
        self.visible = ()
        self.frame_time = -1
        self.context = None
        self.status = "idle"

    def tick(self,scene):
        self.engine.tick()
        self.decisions.tick(scene,self.engine.clock())
        if not self.engine.armed or (self.context and self.context.scene!=scene):
            self.invalidate("locked" if not self.engine.armed else "scene_changed")
        elif self.context and (self.engine.clock()>=self.context.deadline
                               or self.engine.clock()-self.frame_time>=.15):
            self.invalidate("stale")

    def invalidate(self,reason):
        self.engine.cancel()
        if self.context and self.context.event in self.decisions.open:
            self.decisions._close(self.context.event,self.engine.clock(),reason)
        self.context = None
        self.visible = ()
        self.status = reason

    def ingest(self,context,hits,frame_time,*,options=None,confidence=1.,intent=None):
        now = self.engine.clock()
        self.tick(context.scene)
        if not self.engine.armed:
            return self.status
        if self.context and self.context.event!=context.event:
            self.invalidate("event_changed")
        if not 0<=now-frame_time<.15 or not now<context.deadline:
            self.invalidate("stale")
            return self.status
        if not hits:
            self.invalidate("disappeared")
            return self.status
        if (context.scene,context.event) in self.decisions.closed:
            return "closed"
        if context.event in self.decisions.open and not options:
            self.invalidate("options_changed")
            return self.status
        self.context = context
        self.visible = tuple(hits)
        self.frame_time = frame_time
        if options:
            if self.reflex.scheduler.owner in ("movement","optional"):
                self.engine.cancel()
            self.decisions.request(context.scene,context.event,options,context.deadline,
                                   now,context.purpose,confidence)
            self.status = "pending_decision"
        else:
            self.status = self.reflex.react(hits,frame_time,context.scene,context.event,
                context.deadline,mechanical=context.mechanical,purpose=context.purpose,
                intent=intent,simultaneous=context.simultaneous,required_count=context.required_count)
        return self.status

    def answer(self,scene,event,choice):
        if not self.context or (scene,event)!=(self.context.scene,self.context.event):
            return False
        ok = self.decisions.dispatch(self.reflex.scheduler,scene,event,choice,self.visible,self.frame_time)
        if ok:
            self.status = "decision_issued"
        return ok

    def timed(self,scene,event,hits,frame_time,options,goal="",track=None,text=""):
        """Text must belong to this same frame. Unknown timing never grants permission."""
        estimate = self.timer.read(scene,event,frame_time,track,text)
        if estimate.seconds is None or estimate.confidence < .6:
            self.invalidate("uncertain_timer")
            return estimate
        context = Context(scene,event,frame_time+estimate.seconds,goal)
        self.ingest(context,hits,frame_time,options=options,confidence=estimate.confidence)
        return estimate
