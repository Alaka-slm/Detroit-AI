"""Back-to-back synthetic stages with no neutral image between them."""
import json
import time
import numpy as np
from .bench import Rig, OUT, check, stats
from .fixtures import Generator
from .detect import KEYS


def main():
    g = Generator(480)
    sequence = []
    prior = None
    for i in range(100):
        label = g.r.choice([k for k in KEYS if k!=prior])
        sequence.append(label)
        prior = label
    events = []
    with Rig() as rig:
        rig.fps = 60
        for i,label in enumerate(sequence):
            image,_ = g.render([label])
            t = rig.present(image,f"step{i}")
            events.append((t,label))
            time.sleep(.085)
            if rig.stop.is_set():
                raise RuntimeError(rig.failure)
        end = rig.present(np.zeros_like(image),"clear")
        time.sleep(.06)
        packets = rig.reports.copy()
        sent = rig.sent.copy()
    results = []
    for i,(t,label) in enumerate(events):
        until = events[i+1][0] if i+1<len(events) else end
        reports = [p for p in packets if t<=p[0]<until]
        ok,ts = check((label,),reports)
        correct = ok and sent.count(f"step{i}")==1
        results.append(dict(stage=i,expected=label,correct=correct,
                            window_ms=round((until-t)*1000,3),
                            latency_ms=round((ts-t)*1000,3) if correct else None))
    summary = dict(correct=sum(r["correct"] for r in results),count=len(results),
                   duration_ms=stats([r["window_ms"] for r in results]),
                   latency_ms=stats([r["latency_ms"] for r in results if r["correct"]]))
    OUT.mkdir(exist_ok=True)
    (OUT/"sequence.json").write_text(json.dumps(dict(summary=summary,stages=results),indent=2))
    print(json.dumps(summary))


if __name__=="__main__":
    main()
