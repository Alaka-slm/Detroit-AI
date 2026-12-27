"""One authorized press, followed by a visible receipt, never an implicit retry."""
import math


def aligned(v,target):
    if v.prompt!=target or target not in v.tags or "self" not in v.tags:
        return False
    x,y = v.tags["self"]
    def distance(key):
        a,b = v.tags[key]
        return math.hypot(a-x,(b-y)/.79)
    d = distance(target)
    return d<=18 and all(distance(k)>d+5 for k in v.tags if k not in (target,"self"))
class Interaction:
    def __init__(self):
        self.pending = None

    def check(self,step,v,m,now):
        target = step["target"]
        if self.pending:
            key,started = self.pending
            if v.status=="success" and v.receipt==key==target:
                m["investigated"][key] = dict(at=round(now,3),confidence=.98)
                self.pending = None
                return "confirmed"
            return "failed" if now-started>.55 else "waiting"
        if target in m["investigated"]:
            return "already_checked"
        if (step.get("authorize") is not True or not aligned(v,target) or v.status is not None):
            return "not_authorized_or_out_of_reach"
        self.pending = target,now
        return "Y" if step["op"]=="INTERACT" else "A"
