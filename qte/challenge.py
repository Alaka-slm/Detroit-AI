"""Extra negative glyphs, plus offline visual replay, independent of real-time metrics."""
from collections import Counter
import json
import time
from .bench import OUT, stats
from .fixtures import Generator
from .detect import Detector
from vision.capture import Frame


def run():
    OUT.mkdir(exist_ok=True)
    detector = Detector()
    g = Generator(883)
    hard = []
    for k in list("012345679CEFGHIJKMNQSTUVWZ")*10:
        img,meta = g.render([k])
        x,y,w,*_ = meta[0]
        hits = detector.read(Frame(1,0,0,img[y-15:y+w+15,x-15:x+w+15],(x-15,y-15),(1280,720),0))
        hard.append(any(h.accepted for h in hits))
    print("calibration negatives",len(hard),sum(hard),flush=True)
    summary = dict(calibration=dict(count=len(hard),false=sum(hard)))
    for seed in (509,1207,8123):
        g = Generator(seed)
        totals = Counter()
        costs = []
        for j,truth in enumerate(g.cases(1000,350)):
            if not truth and seed==8123:
                k = g.r.choice(list("abcdegfhijklmnpqrstuvwxz+-=/<>%$#@*")+["QQ","AA","22","TT","BR"])
                img,_ = g.render([k])
            else:
                img,_ = g.render(truth,not truth)
            g.r.random()
            frame = Frame(j,0,0,img,(0,0),(1280,720),0)
            start = time.perf_counter()
            hits = detector.read(frame)
            costs.append((time.perf_counter()-start)*1000)
            labels = tuple(h.label for h in hits if h.accepted)
            if truth:
                totals["correct"] += int(labels==truth and len(hits)==len(truth))
                totals["missing"] += int(not labels)
                totals["wrong"] += int(bool(labels) and labels!=truth)
            else:
                totals["false"] += int(bool(labels))
        summary[seed] = dict(totals,detect_ms=stats(costs))
        print(seed,summary[seed],flush=True)
    (OUT/"challenge.json").write_text(json.dumps(summary,indent=2))


if __name__=="__main__":
    run()
