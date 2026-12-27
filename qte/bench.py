"""Real-clock sampled simulation. Never instantiates a driver or accesses the desktop."""
import argparse
from collections import Counter
import json
from pathlib import Path
import shutil
import subprocess
import threading
import time
import cv2
import numpy as np
import psutil
from controller.actions import NEUTRAL
from controller.backends import Simulated, xbox_values
from controller.engine import Engine
from vision.capture import Frame, emergency
from .control import Reflex
from .detect import Detector
from .fixtures import Generator

clock = time.perf_counter
OUT = Path("phase5-results")


class Rig:
    def __init__(self, focused=lambda:True):
        self.stop = threading.Event()
        self.focused = focused
        self.pad = Simulated()
        self.engine = Engine(self.pad,focused,emergency)
        self.reflex = Reflex(self.engine)
        self.surface = None
        self.sample = None
        self.result = None
        self.reports = []
        self.seen = []
        self.sent = []
        self.fps = 30
        self.roi = (0,0,1,1)
        self.required_count = None
        self.detector = Detector()
        self.failure = ""
        self.frames = Counter()
        self.heartbeat = clock()
        self.workers = []

    def present(self, image, event, start=None):
        t = clock()
        self.surface = (image,event,t if start is None else start)
        self.heartbeat = t
        return t

    def sampler(self):
        next_at = clock()
        number = 0
        while not self.stop.is_set():
            now = clock()
            if now<next_at:
                time.sleep(next_at-now)
                continue
            next_at = max(next_at+1/self.fps,now+.001)
            surface = self.surface
            if surface:
                image,event,start = surface
                number += 1
                self.frames[self.fps] += 1
                self.sample = (Frame(number,time.time_ns()//1000000,clock(),image,(0,0),
                                     (image.shape[1],image.shape[0]),0),event,start)

    def detect(self):
        last = None
        while not self.stop.is_set():
            sample = self.sample
            if sample is None or sample is last:
                time.sleep(.001)
                continue
            last = sample
            frame,event,start = sample
            hits = self.detector.read(frame,self.roi)
            self.result = (frame,event,start,hits,clock())

    def control(self):
        last = None
        e = self.engine
        try:
            while not self.stop.is_set():
                e.tick()
                e.beat(self.heartbeat)
                if not e.armed:
                    self.failure = e.reason
                    self.stop.set()
                    break
                result = self.result
                if result is not None and result is not last:
                    last = result
                    frame,event,start,hits,done = result
                    if self.surface[1]==event:
                        verdict = self.reflex.react(hits,frame.start,"self-test",event,start+1.5,
                                                    mechanical=True,simultaneous=True,
                                                    required_count=self.required_count)
                        self.seen.append((event,frame.number,[h.label for h in hits if h.accepted],
                                          verdict,(done-frame.start)*1000))
                        if verdict=="issued":
                            self.sent.append(event)
                time.sleep(.002)
        finally:
            e.stop(self.failure or "end")

    def reader(self):
        prior = NEUTRAL
        while not self.stop.is_set():
            value = self.pad.state
            if prior!=value:
                self.reports.append((clock(),xbox_values(value)))
                prior = value
            time.sleep(.001)

    def guard(self,fn):
        try:
            fn()
        except Exception as exc:
            self.failure = repr(exc)
            self.stop.set()

    def __enter__(self):
        self.heartbeat = clock()
        self.engine.arm()
        for fn in (self.control,self.reader,self.detect,self.sampler):
            thread = threading.Thread(target=self.guard,args=(fn,),daemon=True)
            self.workers.append(thread)
            thread.start()
        return self

    def __exit__(self,*args):
        self.stop.set()
        for thread in self.workers:
            thread.join(1)
        self.engine.stop(self.failure or "end")


def check(labels,packets):
    """Independent oracle on sampled Xbox-format values, including releases and trajectories."""
    if not labels:
        return not any(any(p) for _,p in packets),None
    if not packets or any(packets[-1][1]):
        return False,None
    active = [(t,p) for t,p in packets if any(p)]
    if not active:
        return False,None
    onset = active[0][0]
    kind,sep,key = labels[0].partition(":")
    if sep and kind in ("L","R"):
        side = 3 if kind=="L" else 5
        axes = np.array([p[side:side+2] for _,p in active])
        if any(any(p[:side]+p[side+2:]) for _,p in active) or np.min(np.linalg.norm(axes,axis=1))<32000:
            return False,None
        angles = np.rad2deg(np.unwrap(np.arctan2(axes[:,1],axes[:,0])))
        if key in ("CW","CCW","ARC"):
            target = {"CW":-360,"CCW":360,"ARC":90}[key]
            ok = (abs(angles[0])<15 and abs(angles[-1]-target)<25 and
                  np.all(np.diff(angles)*np.sign(target)>0))
        else:
            target = {"N":90,"S":-90,"E":0,"W":180}[key]
            ok = len(active)==1 and abs(abs(angles[0]-target+180)%360-180)<2
        return bool(ok),onset if ok else None
    keys = labels if len(labels)>1 else (key if sep else kind).split("+")
    buttons = dict(A=4096,B=8192,X=16384,Y=32768,UP=1,DOWN=2,LEFT=4,RIGHT=8,
                   LS=64,RS=128,LB=256,RB=512,LT=0,RT=0)
    target = (sum(buttons[k] for k in keys),255*("LT" in keys),255*("RT" in keys),0,0,0,0)
    n = 3 if kind=="3X" else 1
    ok = len(packets)==2*n and all(p==(target if j%2==0 else (0,)*7)
                                    for j,(_,p) in enumerate(packets))
    if kind=="HOLD":
        ok = ok and packets[-1][0]-onset>=.05
    return ok,onset if ok else None


def stats(values):
    if not values:
        return {}
    return {k:round(float(v),3) for k,v in zip(("mean","p50","p95","p99","max"),
            [np.mean(values),*np.percentile(values,[50,95,99]),max(values)])}


def summarize(rows):
    pos = [r for r in rows if r["truth"]]
    neg = [r for r in rows if not r["truth"]]
    return dict(positive=len(pos),negative=len(neg),recognized=sum(r["recognized"] for r in pos),
                missed=sum(not r["detected"] for r in pos),
                correct=sum(r["correct"] for r in pos),false=sum(not r["correct"] for r in neg),
                duplicate=sum(r["issued"]>1 for r in rows),
                latency_ms=stats([r["ms"] for r in pos if r["correct"]]),
                capture_to_detect_ms=stats([v for r in rows for v in r["detect_ms"]]))


def monitor(stop,gpu):
    exe = shutil.which("nvidia-smi")
    while exe and not stop.is_set():
        try:
            out = subprocess.check_output([exe,"--query-gpu=utilization.gpu,memory.used",
                    "--format=csv,noheader,nounits"],creationflags=subprocess.CREATE_NO_WINDOW,timeout=2)
            gpu.append(list(map(int,out.decode().splitlines()[0].split(","))))
        except (ValueError,OSError,subprocess.SubprocessError):
            return
        stop.wait(5)


def run(n,negative,seed,challenge=False):
    OUT.mkdir(exist_ok=True)
    g = Generator(seed)
    rows,gpu = [],[]
    process = psutil.Process()
    peak = 0
    process.cpu_percent()
    blank = np.full((720,1280,3),55,np.uint8)
    name = OUT/f"sim-{seed}-{n}"
    start = clock()
    with name.with_suffix(".jsonl").open("w",encoding="utf8") as log, Rig() as rig:
        threading.Thread(target=monitor,args=(rig.stop,gpu),daemon=True).start()
        for j,truth in enumerate(g.cases(n,negative)):
            fps = (15,30,60)[3*j//(n+negative)]
            rig.fps = fps
            distractor = None
            if challenge and not truth and j%3:
                pool = "012345679CEFGHIJKMNQSTUVWZ" if j%3==1 else "abcdegfhijklmnpqrstuvwxz+-=/<>%$#@*"
                distractor = g.r.choice(list(pool)+["BR","BL","SR","AA","TT","QQ"])
                img,metadata = g.render([distractor])
            else:
                img,metadata = g.render(truth,not truth)
            moving = j%4==0
            second = np.roll(img,9,axis=1) if moving else img
            event = str(j)
            a,b,c = len(rig.seen),len(rig.sent),len(rig.reports)
            t = rig.present(img,event)
            duration = max(2.1/fps,.145 if truth else .055)+g.r.random()*.017
            if truth and (truth[0].startswith("3X:") or truth[0].endswith(("CW","ARC"))):
                duration = .150+1/fps
            time.sleep(duration*.48)
            rig.present(second,event,t)
            time.sleep(max(0,t+duration-clock()))
            end = rig.present(blank,"gap-"+event)
            time.sleep(1/fps+.025)
            if rig.stop.is_set():
                raise RuntimeError(rig.failure or "stopped")
            hits = [r for r in rig.seen[a:] if r[0]==event]
            packets = rig.reports[c:]
            issued = rig.sent[b:].count(event)
            ok,onset = check(truth,packets)
            ok = ok and issued==int(bool(truth))
            if truth and truth[0].startswith("HOLD:"):
                ok = ok and bool(packets) and packets[-1][0]>=end
            if truth:
                rig.reflex.emit("success" if ok else "failure",clock(),event=event)
            record = dict(event=event,fps=fps,truth=truth,moving=moving,params=metadata,distractor=distractor,
                recognized=any(tuple(r[2])==truth for r in hits),detected=any(r[2] for r in hits),
                issued=issued,correct=ok,ms=round((onset-t)*1000,3) if onset else None,
                detect_ms=[round(r[4],3) for r in hits],samples=len(hits))
            if not ok:
                record.update(hits=hits,reports=[(round((ts-t)*1000,2),p) for ts,p in packets])
            rows.append(record)
            log.write(json.dumps(record)+"\n")
            peak=max(peak,process.memory_info().rss)
            if j%100==99:
                log.flush()
                print(j+1,summarize(rows),flush=True)
    summary = dict(seed=seed,challenge=challenge,seconds=round(clock()-start,3),cpu_one_core=process.cpu_percent(),
                   peak_mib=round(peak/2**20,2),gpu=gpu,frames=dict(rig.frames),
                   total=summarize(rows),rates={f:summarize([r for r in rows if r["fps"]==f])
                                                 for f in (15,30,60)})
    name.with_suffix(".json").write_text(json.dumps(summary,indent=2))
    print(json.dumps(summary))


if __name__=="__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--events",type=int,default=1000)
    p.add_argument("--negative",type=int,default=350)
    p.add_argument("--seed",type=int,default=509)
    p.add_argument("--challenge",action="store_true")
    args = p.parse_args()
    run(args.events,args.negative,args.seed,args.challenge)
