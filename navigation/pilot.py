"""Navigator consumes only Frame, JSON plans, engine clock and public controller state."""
import json
import math
from collections import deque
from controller.actions import polar
from qte.channel import Channel,Context
from .plan import validate
from .sight import Sight
from .route import route
from .memory import Memory
from .interact import Interaction,aligned
from .recovery import Recovery


class Pilot:
    def __init__(self,engine):
        self.engine = engine
        self.channel = Channel(engine)
        self.scheduler = self.channel.reflex.scheduler
        self.sight = Sight()
        self.memory = Memory()
        self.interaction = Interaction()
        self.recovery = Recovery()
        self.steps = deque()
        self.epoch = 0
        self.issued = -1
        self.deadline = 0
        self.frame_no = -1
        self.view = None
        self.route = []
        self.velocity = (0.,0.)
        self.status = "idle"
        self.scan = self.loss = 0
        self.camera = "unknown"
        self.last_camera = None
        self.since = None
        self.waiting = None
        self.qte = False
        self.stopped = False
        self.step_start = None
        self.last_event = None
        self.segment = None
        self.last_plan_at = None
        self.issued_deadline = None
        self.adjustments = 0
        self.hidden_steps = 0

    def snapshot(self):
        v = self.view
        return dict(epoch=self.epoch,status=self.status,camera=self.camera,
                    heading=v.heading if v else None,visible=list(v.tags) if v else [],
                    prompt=v.prompt if v else None,ui=v.status if v else None,
                    **self.memory.compact())

    def submit(self,plan):
        e = self.engine
        if self.stopped or not e.armed or self.view is None:
            raise ValueError("cannot accept plan in this state")
        plan = json.loads(json.dumps(plan,allow_nan=False))
        wall = e.wall_ms()
        deadline = validate(plan,self.view.scene,self.epoch,wall,self.issued)
        if plan["steps"][0]["op"]=="STOP":
            self.interrupt("STOP")
            return
        if self.steps or self.qte or self.view.status or self.scheduler.owner=="qte":
            raise ValueError("cannot accept plan in this state")
        self.issued = plan["issued_ms"]
        self.deadline = e.clock()+(deadline-wall)/1000
        self.wall_deadline = deadline
        self.steps.extend(plan["steps"])
        self.status = "executing"
        self.adjustments = 0
        self.waiting = self.step_start = None
        self.last_plan_at = e.clock()
        self.epoch += 1
        self.memory.scenes[self.view.scene]["goal"] = next((s["target"] for s in self.steps if "target" in s),None)

    def release(self):
        self.engine.cancel()
        self.velocity = (0.,0.)
        self.route = []

    def interrupt(self,reason):
        self.release()
        self.interaction.pending = None
        self.steps.clear()
        self.status = reason
        self.epoch += 1
        self.step_start = self.last_camera = None
        self.recovery.last = None
        self.scan = self.loss = 0
        if self.waiting is None:
            self.waiting = self.engine.clock()
        if reason in ("human","STOP"):
            self.stopped = True
            self.engine.stop(reason)

    def finish(self):
        self.release()
        self.steps.popleft()
        self.step_start = None
        self.scan = self.loss = 0
        if not self.steps:
            self.status = "complete"
            self.memory.emit("exploration_complete",self.engine.clock())

    def drive(self,vector=(0.,0.),right=(0.,0.),button=None,immediate=False):
        e = self.engine
        now = e.clock()
        remaining = min(self.deadline-now,(self.wall_deadline-e.wall_ms())/1000)
        if remaining<.09:
            self.interrupt("expired")
            return
        if self.scheduler.owner=="qte":
            return
        if immediate or button or any(right):
            self.velocity = vector
        else:
            delta = tuple(a-b for a,b in zip(vector,self.velocity))
            factor = min(1,.36/max(.001,math.hypot(*delta)))
            self.velocity = tuple(a+factor*b for a,b in zip(self.velocity,delta))
        state = {}
        for name,(x,y) in (("left",self.velocity),("right",right)):
            if x or y:
                state[name] = dict(angle=math.degrees(math.atan2(y,x))%360,strength=min(1,math.hypot(x,y)))
        if button:
            state["buttons"] = [button]
        e.cancel()
        self.issued_deadline = self.deadline
        if not self.scheduler.submit("movement",dict(op="hold",ms=40 if button else 70,state=state),
                                     min(now+.19,self.deadline),"nav"):
            self.interrupt("refused")

    def look(self,now):
        if self.scan>=5 or self.recovery.turns>=10:
            self.memory.emit("lost",now)
            self.interrupt("replan")
            return
        self.last_camera = self.view.heading
        self.scan += 1
        self.recovery.turns += 1
        self.drive(right=(0,1) if self.scan==1 else (1,0))

    def update(self,frame):
        try:
            self._update(frame)
        except Exception:
            self.engine.stop("navigation_exception")
            self.steps.clear()
            raise

    def _update(self,frame):
        e = self.engine
        e.tick()
        if not e.armed:
            self.interrupt(e.reason)
            return
        if frame.number<=self.frame_no or not 0<=e.clock()-frame.start<.15:
            self.interrupt("stale_frame")
            return
        self.frame_no = frame.number
        previous = self.view
        v = self.view = self.sight.read(frame)
        now = e.clock()
        if not 0<=now-frame.start<.15:
            self.interrupt("stale_frame")
            return
        if v.status=="occluded":
            self.memory.emit("abnormal",now)
            self.interrupt("human" if self.waiting is not None and now-self.waiting>=3 else "occluded")
            return
        m = self.memory.update(v,now)
        if previous and v.scene!=previous.scene:
            self.channel.invalidate("scene")
            self.interrupt("scene")
            self.recovery = Recovery()
            self.qte = False
            return
        if v.status in ("dialogue","choice","cutscene","blocked"):
            if self.status!=v.status:
                self.interrupt(v.status)
            return
        if v.status=="qte":
            if not self.qte:
                self.interrupt("qte")
                self.qte = True
                self.last_event = str(frame.number)
            if len(v.qte)==1 and v.qte[0].label=="X":
                self.channel.ingest(Context(str(v.scene),self.last_event,frame.start+.35,
                                    mechanical=True),v.qte,frame.start)
            return
        if self.qte:
            self.qte = False
            self.channel.invalidate("ended")
            self.interrupt("replan")
            return
        if self.last_camera is not None:
            if self.scan>1:
                self.camera = "limited" if v.heading==self.last_camera else "rotating"
            self.last_camera = None
        if v.cut:
            self.release()
            self.recovery.last = None
            self.segment = None
            if self.steps and self.steps[0]["op"]=="EXPLORE_DIRECTION":
                self.interrupt("replan")
                return
            self.memory.emit("camera_cut",now,heading=v.heading)
            if not self.scan:
                self.camera = "changed"
            return
        if not self.steps:
            self.release()
            if self.waiting is not None and now-self.waiting>3:
                self.interrupt("human")
            return
        if len(m["history"])>=5 and len(set(m["history"][-5:]))<=2:
            self.memory.emit("lost",now,reason="loop")
            self.interrupt("replan")
            return
        if now>=self.deadline or e.wall_ms()>=self.wall_deadline:
            self.interrupt("expired")
            return
        s = self.steps[0]
        op = s["op"]
        point = v.tags.get("self")
        if self.step_start is None:
            self.step_start,self.segment = now,point
        if op in ("STOP","REPLAN"):
            self.interrupt("STOP" if op=="STOP" else "replan")
        elif op=="OBSERVE":
            self.finish()
        elif op=="WAIT":
            self.release()
            if now-self.step_start>=s["ms"]/1000:
                self.finish()
        elif op=="LOOK_AROUND":
            if self.scan>=5 or self.camera=="limited" and self.scan>=2:
                self.finish()
            else:
                self.look(now)
        elif op in ("INTERACT","INVESTIGATE"):
            result = self.interaction.check(s,v,m,now)
            if result in ("A","Y"):
                self.drive(button=result)
            elif result in ("confirmed","already_checked"):
                self.memory.emit("interaction",now,result=result,target=s["target"])
                self.finish()
            elif result=="waiting":
                self.release()
            elif result=="not_authorized_or_out_of_reach" and self.adjustments<2:
                self.release()
                self.adjustments += 1
                self.steps.appendleft(dict(op="APPROACH_TARGET",target=s["target"]))
                self.step_start = None
            else:
                self.interrupt(result)
        elif point is None:
            self.release()
            if previous and previous.tags.get("self") and self.hidden_steps<2 and not v.cut:
                self.hidden_steps += 1
                self.drive((0,.78) if self.hidden_steps==1 else (0,-.78),immediate=True)
                return
            self.look(now)
        elif op=="EXPLORE_DIRECTION":
            if not self.segment:
                self.segment = point
            if math.dist(self.segment,point)>=s["pixels"]:
                self.finish()
            else:
                self.steer(point,polar(s["angle"],s["strength"]),now,m)
        else:
            if op=="BACKTRACK":
                if len(m["history"])<2:
                    self.interrupt("replan")
                    return
                if "from_area" not in s:
                    s["from_area"] = v.zone
                if s["from_area"]!=v.zone:
                    self.finish()
                    return
                portal = m.get("return_gate")
                if portal and portal["heading"]!=v.heading:
                    self.interrupt("replan")
                    return
                anchor = portal["pixel"] if portal else point
                goal = min(v.doors,key=lambda p:math.dist(p,anchor),default=None)
                if goal:
                    if "cross" not in s:
                        s["cross"] = (goal[0]-point[0],goal[1]-point[1])
                    offset = s["cross"]
                    norm = max(1,math.hypot(*offset))
                    goal = tuple(round(a+12*b/norm) for a,b in zip(goal,offset))
            else:
                if aligned(v,s["target"]):
                    self.memory.emit("target_reached",now,target=s["target"])
                    self.finish()
                    return
                goal = v.tags.get(s["target"])
            if goal is None:
                self.loss += 1
                self.release()
                self.memory.emit("hesitation",now)
                if self.loss==1 and v.prompt==s.get("target"):
                    self.drive((.64,0),immediate=True)
                    return
                self.look(now)
                return
            self.loss = 0
            self.route = route(v.grid,point,goal)
            if not self.route:
                self.steer(point,(0.,0.),now,m,True)
                return
            dx,dy = self.route[-1][0]-point[0],point[1]-self.route[-1][1]
            dy /= .79
            speed = min(1.,max(.30,(math.dist(point,goal)-14)/39))
            norm = max(.1,math.hypot(dx,dy))
            self.steer(point,(speed*dx/norm,speed*dy/norm),now,m)

    def steer(self,point,vector,now,m,forced=False):
        rec = self.recovery
        rec.observe(point,self.velocity,now,self.memory.emit)
        if rec.wrong>=2:
            self.memory.emit("direction_mismatch",now)
        correction = rec.next(now,self.velocity, self.memory.emit,forced)
        if correction is None:
            self.drive(vector)
            return
        if len(m["blocked"])<rec.attempts:
            m["blocked"].append(dict(pixel=point,heading=self.view.heading,confidence=.6))
        if correction=="camera":
            self.look(now)
        elif correction in ("replan","human"):
            self.interrupt(correction)
        else:
            self.drive(correction,immediate=True)
