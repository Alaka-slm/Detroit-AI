"""Session-local landmark graph. No surveyed world coordinates."""
from collections import Counter,deque
import math


class Memory:
    def __init__(self):
        self.scenes = {}
        self.events = deque(maxlen=256)
        self.scene = None

    def emit(self,kind,now,**data):
        self.events.append(dict(kind=kind,at=round(now,3),**data))

    def update(self,v,now):
        self.scene = v.scene
        m = self.scenes.setdefault(v.scene,dict(goal=None,area=None,visits=Counter(),edges=set(),
                  directions=set(),known={},blocked=[],investigated={},history=[],passes=0))
        if v.zone and m["area"]!=v.zone:
            if m["area"]:
                m["edges"].add((m["area"],v.zone))
                if v.doors and "self" in v.tags:
                    m["return_gate"] = dict(heading=v.heading,confidence=.76,
                        pixel=min(v.doors,key=lambda p:math.dist(p,v.tags["self"])))
                if any(k not in m["investigated"] for k in m["known"] if k in ("folio","lens")):
                    self.emit("possible_omission",now)
            m["area"] = v.zone
            m["visits"][v.zone]+=1
            m["history"].append(v.zone)
        if v.heading is not None:
            m["directions"].add(v.heading)
        for k,record in m["known"].items():
            if k not in v.tags:
                record["confidence"] = max(.15,record["confidence"]-.06)
        for k,pos in v.tags.items():
            if k=="self":
                continue
            if k not in m["known"]:
                self.emit("new_person" if k=="guide" else "new_clue",now,target=k)
            m["known"][k] = dict(pixel=pos,seen=round(now,3),confidence=.94,heading=v.heading)
        if v.doors:
            m["doors"] = dict(pixels=v.doors,confidence=.78,heading=v.heading)
        return m

    def compact(self):
        if self.scene is None:
            return {}
        m = self.scenes[self.scene]
        return dict(scene=self.scene,area=m["area"],goal=m["goal"],visits=dict(m["visits"]),
                    edges=sorted(m["edges"]),seen=sorted(m["directions"]),
                    unseen=sorted(set(range(4))-m["directions"]),known=m["known"],
                    pending=sorted(set(m["known"])-set(m["investigated"])),
                    checked=m["investigated"],blocked=m["blocked"][-5:],doors=m.get("doors"),
                    area_score=.95 if m["area"] else 0.,edge_score=.85)
