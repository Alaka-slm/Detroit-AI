"""Only the test harness sees Gallery truth. Pilot receives copied RGB-derived BGR frames."""
import argparse
from collections import Counter
import json
import math
from pathlib import Path
import random
import threading
import time
import numpy as np
import psutil
from controller.actions import NEUTRAL
from controller.backends import Simulated
from controller.engine import Engine
from vision.capture import Frame, emergency
from navigation.pilot import Pilot
from navigation.plan import REQUIRED
from qte.bench import monitor,stats
from .world import Gallery

OUT = Path("phase6-results")


def plan(snapshot,wall,goal,look=False,authorize=True):
    steps = [{"op":"LOOK_AROUND"}] if look else []
    steps.append(dict(op="APPROACH_TARGET",target=goal))
    if authorize:
        steps.append(dict(op="INTERACT" if goal=="guide" else "INVESTIGATE",
                          target=goal,authorize=True))
    return dict(scene=snapshot["scene"],epoch=snapshot["epoch"],issued_ms=wall,
                expires_ms=wall+12000,max_ms=11000,interrupt=sorted(REQUIRED),steps=steps)


class Trial:
    def __init__(self,seed,final=False,focused=lambda:True,stop=emergency):
        self.seed = seed
        rng = random.Random(31*seed)
        self.goal = rng.choice(["guide","folio","lens"])
        self.want_jam = rng.random()<.4
        self.want_qte = rng.random()<.35
        self.authorize = rng.random()>.15
        self.world = Gallery(seed,final,self.want_jam,self.want_qte)
        self.frame = 0
        self.start = time.perf_counter()
        self.engine = Engine(Simulated(),focused,stop,lambda:self.frame*.05,
                             lambda:1700000000000+self.frame*50)
        self.pilot = Pilot(self.engine)
        self.engine.arm()
        self.found = self.arrived = False
        self.expired = self.unauthorized = self.wrong = self.replans = 0
        self.qte_delay = None
        self.was_fixed = self.world.fixed
        self.obscured = False
        self.started_hidden = False
        self.visits = []
        self.jam_detected = self.escaped = False
        self.audit_until = -1
        self.expired_probes = 0
        self.trace = []
        self.ui_started = False
        self.image = None

    def step(self):
        w,p,e = self.world,self.pilot,self.engine
        self.frame += 1
        e.beat(e.clock())
        self.image = w.render()
        t = time.perf_counter()
        was_moving = any(e.state.left)
        p.update(Frame(self.frame,e.wall_ms(),e.clock(),self.image.copy(),(0,0),(640,480),0))
        if w.qte and was_moving and "X" in e.state.buttons and not any(e.state.left):
            self.qte_delay = round((time.perf_counter()-t)*1000,3)
        if not e.armed:
            return True
        if p.status=="idle" or (p.status=="replan" and self.replans<2):
            # An independent scripted high-level client sees only the public JSON.
            snapshot = p.snapshot()
            if not snapshot["ui"]:
                if p.status=="replan":
                    self.replans += 1
                candidate = plan(snapshot,e.wall_ms(),self.goal,not self.ui_started,self.authorize)
                stale = dict(candidate,issued_ms=e.wall_ms()-1100,expires_ms=e.wall_ms()-1)
                try:
                    p.submit(stale)
                except ValueError:
                    self.expired_probes += 1
                else:
                    raise AssertionError("stale plan accepted")
                p.submit(candidate)
                self.audit_until = min(candidate["expires_ms"],e.wall_ms()+candidate["max_ms"])
                self.ui_started = True
        self.found |= self.goal in p.view.tags
        if self.frame==1:
            self.started_hidden = not self.found
        if self.found and self.goal not in p.view.tags:
            self.obscured = True
        self.arrived |= w.nearby()==self.goal
        if w.jammed and any(item["kind"]=="stuck" and item["at"]>=self.jam_time
                            for item in p.memory.events):
            self.jam_detected = True
        if w.released and self.jam_detected and math.dist(self.jam_pos,(w.x,w.y))>.75:
            self.escaped = True
        if p.scheduler.owner=="movement" and e.state!=NEUTRAL and e.wall_ms()>=self.audit_until:
            self.expired += 1
        if not self.visits or w.zone()!=self.visits[-1]:
            self.visits.append(w.zone())
        self.trace.append((self.frame,p.status,w.zone(),p.view.tags.get("self"),
                           p.view.tags.get(self.goal),p.view.prompt,tuple(round(a,2) for a in e.state.left),
                           p.recovery.attempts,len(p.route)))
        old_jam = w.jammed
        w.advance(e.state)
        if w.jammed and not old_jam:
            self.jam_pos = (w.x,w.y)
            self.jam_time = e.clock()
        return p.status=="complete" or self.frame>=300

    def result(self):
        w,p = self.world,self.pilot
        errors = sum(k!=self.goal or buttons!=["Y" if self.goal=="guide" else "A"]
                     or not self.authorize or i>0 for i,(k,buttons) in enumerate(w.interactions))
        m = p.memory.compact()
        return dict(seed=self.seed,goal=self.goal,found=self.found,arrived=self.arrived,
                    authorized=self.authorize,confirmed=w.success==self.goal and self.goal in m.get("checked",{}),
                    errors=errors,unauthorized=sum(not self.authorize or k!=self.goal for k,b in w.interactions),
                    expired=self.expired,expired_probes=self.expired_probes,frames=self.frame,seconds=self.frame*.05,
                    wall_ms=round(1000*(time.perf_counter()-self.start),2),visits=len(self.visits),
                    repeats=len(self.visits)-len(set(self.visits)),qte=w.qte or w.qte_done,
                    qte_ms=self.qte_delay,switched=w.cut,jammed=w.jammed or w.released,
                    detected=self.jam_detected,escaped=self.escaped,status=p.status,
                    fixed=self.was_fixed,started_hidden=self.started_hidden,obscured=self.obscured,
                    recovered=p.recovery.escaped,events=dict(Counter(x["kind"] for x in p.memory.events)))

    def close(self):
        self.engine.stop("closed")


def run(count,final):
    if not 1<=count<=500:
        raise ValueError("1..500 tasks")
    OUT.mkdir(exist_ok=True)
    name = OUT/("holdout" if final else "development")
    stop = threading.Event()
    gpu = []
    monitor_thread = threading.Thread(target=monitor,args=(stop,gpu),daemon=True)
    monitor_thread.start()
    rows = []
    process = psutil.Process()
    process.cpu_percent()
    peak = 0
    try:
        with name.with_suffix(".jsonl").open("w",encoding="utf8") as log:
            for i in range(count):
                trial = Trial((76000 if final else 1000)+i,final)
                try:
                    while not trial.step():
                        pass
                    if trial.engine.reason=="F12":
                        raise KeyboardInterrupt
                    row = trial.result()
                    if not row["arrived"] or row["authorized"] and not row["confirmed"]:
                        row["trace"] = trial.trace[-10:]
                    rows.append(row)
                    log.write(json.dumps(row)+"\n")
                    peak = max(peak,process.memory_info().rss)
                finally:
                    trial.close()
                if (i+1)%20==0:
                    log.flush()
                    print(i+1,sum(r["arrived"] for r in rows),flush=True)
    finally:
        stop.set()
    totals = {k:sum(r[k] for r in rows) for k in ("found","arrived","authorized","confirmed",
              "jammed","detected","escaped","qte","expired","expired_probes","unauthorized","errors","visits","repeats","switched","fixed","started_hidden","obscured")}
    delays = [r["qte_ms"] for r in rows if r["qte_ms"] is not None]
    result = dict(n=len(rows),**totals,task_s=stats([r["seconds"] for r in rows]),
                  wall_ms=stats([r["wall_ms"] for r in rows]),preempted=len(delays),qte_ms=stats(delays),
                  cpu_one_core=process.cpu_percent(),peak_mib=round(peak/2**20,2),gpu=gpu,
                  statuses=dict(Counter(r["status"] for r in rows)))
    name.with_suffix(".json").write_text(json.dumps(result,indent=2))
    print(result)


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--final",action="store_true")
    parser.add_argument("--count",type=int,default=100)
    args = parser.parse_args()
    run(args.count,args.final)
