"""Bounded corrective maneuvers. The caller supplies only measured pixel displacement."""
import math


class Recovery:
    def __init__(self):
        self.last = None
        self.still = self.wrong = self.attempts = 0
        self.since = None
        self.until = 0
        self.vector = (0.,0.)
        self.detected = self.escaped = 0
        self.replanning = None
        self.turns = 0

    def observe(self,point,previous,now,emit):
        if self.last is not None and math.hypot(*previous)>.25:
            dx,dy = point[0]-self.last[0],self.last[1]-point[1]
            self.still = self.still+1 if math.hypot(dx,dy)<1.5 else 0
            self.wrong = self.wrong+1 if dx*previous[0]+dy*previous[1]<-1 else 0
            if self.since is not None and self.still==0 and now>=self.until and self.wrong==0:
                self.escaped += 1
                self.since = None
                emit("escaped",now)
        self.last = point

    def next(self,now,previous,emit,forced=False):
        if self.since is not None and now-self.since>3:
            self.attempts = 5
            return "human"
        if now<self.until:
            return self.vector
        if self.still<3 and self.wrong<2 and not forced:
            return None
        self.detected += 1
        self.attempts += 1
        self.since = self.since if self.since is not None else now
        self.still = self.wrong = 0
        emit("stuck",now,level=self.attempts)
        if self.attempts==1:
            self.until,self.vector = now+.1,(0.,0.)
        elif self.attempts==2:
            self.until,self.vector = now+.16,(-previous[0]*.8,-previous[1]*.8)
        elif self.attempts==3:
            self.last = None
            return "camera"
        elif self.attempts==4:
            self.until,self.vector = now+.2,(previous[1]*.7,-previous[0]*.7)
        elif self.attempts==5:
            self.replanning = now
            return "replan"
        else:
            return "human"
        return self.vector
