"""Run with python -m vision.live --demo --panel. Game capture is opt-in."""
import argparse
import json
import queue
import threading
import time
from collections import deque
from contextlib import nullcontext
from dataclasses import replace

import psutil
import win32gui

from .analysis import Fusion, Motion, normalized
from .capture import Source, emergency, crop_bounds
from .ocr import LocalOCR
from .samples import fixture, SCREENS
from .benchmark import OUT, stats


def blank():
    return dict(scene="unknown", timed_event=False, names=[], subtitles=[], options=[],
                objectives=[], prompts=[], text=[], text_events=[], ocr_confidence=None,
                scene_confidence=0., ocr_frame=None, ocr_time_ms=None, ocr_ms=None)


class Router:
    """Hints only. No network, no controller. Suppress identical semantics for 30 s."""
    def __init__(self):
        self.sent = {}
        self.last = -100.

    def check(self, state, now):
        if state["status"] != "ok" or state["ocr_frame"] is None:
            return False
        if not state["text_events"] and "scene_cut" not in state["events"]:
            return False
        key = tuple([state["scene"]] + [normalized(t) for role in
              ("names","subtitles","options","objectives","prompts") for t in state[role]])
        if state["scene"] == "unknown" and len(key) == 1:
            key += tuple(normalized(r["text"]) for r in state["text"])
        self.sent = {k:t for k,t in self.sent.items() if now-t < 30}
        if key in self.sent or now-self.last < 2 or state["scene"] == "loading":
            return False
        self.sent[key] = self.last = now
        return True


def worker(engine, requests, responses, stop):
    try:
        model = LocalOCR(engine)
        while not stop.is_set():
            try:
                generation, frame = requests.get(timeout=.1)
            except queue.Empty:
                continue
            if stop.is_set():
                break
            items, cost = model.read(frame)
            responses.put((generation, frame, items, cost))
    except Exception as exc:
        responses.put(exc)


def watch(stop, reason):
    while not stop.wait(.01):
        if emergency():
            reason.append("F12")
            stop.set()


def status_of(focused, frame, now, events):
    if not focused:
        return "unfocused"
    if not frame or now-frame.start > 2:
        return "no_signal"
    if "black" in events:
        return "black"
    if "static_or_frozen" in events:
        return "static_or_frozen"
    return "ok"


def demo_frame(index, roi):
    f = fixture(index)
    x, y, right, bottom = crop_bounds(roi, *f.full_size)
    return replace(f, origin=(x, y), image=f.image[y:bottom, x:right])


def write_state(path, state):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf8")
    try:
        tmp.replace(path)
    except PermissionError:
        # A Windows reader can briefly deny replacement. Never block the capture loop.
        return False
    return True


def run(args):
    OUT.mkdir(exist_ok=True)
    timeline = OUT/f"subtitles-{time.time_ns()}.jsonl"
    fusion, motion, router = Fusion(timeline), Motion(), Router()
    stop = threading.Event()
    reason = []
    requests, responses = queue.Queue(1), queue.Queue(1)
    threading.Thread(target=watch, args=(stop,reason), daemon=True).start()
    reader = threading.Thread(target=worker, args=(args.engine, requests, responses, stop), daemon=True)
    reader.start()
    panel = None
    process = psutil.Process()
    initial_focus = win32gui.GetForegroundWindow()
    focus_changes = 0
    state = blank()
    info = blank()
    generation = count = accepted = dropped = writes_failed = 0
    busy = False
    accepted_at = 0.
    prev_status = None
    last_shape = None
    last_submit = last_draw = last_write = last_frame = -100.
    f = demo = None
    changes = []
    motion_events = []
    delta = cpu = visual = peak = 0.
    frame_times, costs, durations, ages = (deque(maxlen=n) for n in (120, 5000, 5000, 5000))
    labels = set()
    try:
        if args.panel:
            from .panel import Panel
            panel = Panel(stop)
        with (nullcontext(None) if args.demo else Source(args.fps, args.roi)) as src:
            start = metrics = time.perf_counter()
            process.cpu_percent()
            while not stop.is_set():
                now = time.perf_counter()
                if args.seconds and now-start >= args.seconds:
                    reason.append("duration")
                    break
                if panel:
                    win32gui.PumpWaitingMessages()
                    focus_changes += int(win32gui.GetForegroundWindow() == panel.hwnd)
                if src and (src.closed.is_set() or not src.valid()):
                    reason.append(src.error or "target_closed")
                    break
                focused = not src or src.focused()
                if not focused:
                    src.latest = None
                if args.demo:
                    index = int((now-start)/2.5) % len(SCREENS)
                    if demo is None or demo.number != index+1:
                        demo = demo_frame(index, args.roi)
                    if now-last_frame >= 1/args.fps:
                        f = replace(demo, number=count+1, start=now, time_ms=time.time_ns()//1_000_000)
                        last_frame = now
                else:
                    f = src.latest
                new = f is not None and f.number != count
                if new:
                    count = f.number
                    frame_times.append(f.start)
                    shape = (f.full_size, f.origin, f.image.shape)
                    if shape != last_shape:
                        motion = Motion()
                    delta, motion_events = motion.observe(f)
                    visual = (time.perf_counter()-f.start)*1000
                    costs.append(visual)
                status = status_of(focused, f, now, motion_events)
                invalid = status in ("unfocused","no_signal","black")
                if (invalid and status != prev_status) or (new and
                        (shape != last_shape or "scene_cut" in motion_events)):
                    generation += 1
                    fusion.finish()
                    fusion = Fusion(timeline)
                    info = blank()
                    last_submit = -100.
                if new:
                    last_shape = shape
                changes = []
                if not responses.empty():
                    answer = responses.get_nowait()
                    if isinstance(answer, Exception):
                        raise answer
                    rev, source, items, ms = answer
                    busy = False
                    age = now-source.start
                    if not invalid and rev == generation and age <= args.max_age and not stop.is_set():
                        info = fusion.update(source, items)
                        info["ocr_ms"] = round(ms, 2)
                        changes = info["text_events"]
                        durations.append(ms)
                        ages.append(age*1000)
                        accepted_at = source.start
                        accepted += 1
                        labels.add(info["scene"])
                    else:
                        dropped += 1
                if info["ocr_frame"] is not None and now-accepted_at > args.max_age:
                    info = blank()
                    fusion.finish()
                    fusion = Fusion(timeline)
                if new and not invalid and not busy:
                    interval = args.interval if status == "ok" else max(1.5, args.interval)
                    if now-last_submit >= interval:
                        requests.put_nowait((generation,f))
                        busy = True
                        last_submit = now
                if now-metrics >= .5:
                    metrics = now
                    cpu = process.cpu_percent()
                if new or changes or status != prev_status or now-last_write >= .25:
                    rss = round(process.memory_info().rss/2**20, 1)
                    peak = max(rss, peak)
                    while frame_times and now-frame_times[0] > 1:
                        frame_times.popleft()
                    state = dict(info, time_ms=time.time_ns()//1_000_000, frame=count,
                        frame_time_ms=f.time_ms if f else None, size=f.full_size if f else None,
                        origin=f.origin if f else None, status=status, focused=focused,
                        events=motion_events if new else [], change=delta, text_events=changes,
                        fps=len(frame_times), visual_ms=round(visual,2), cpu_one_core=cpu,
                        rss_mib=rss, engine=args.engine, demo=args.demo)
                    state["needs_model"] = router.check(state, now)
                    if changes or state["needs_model"] or status != prev_status or now-last_write >= .125:
                        writes_failed += int(not write_state(OUT/"latest.json", state))
                        last_write = now
                    if panel and now-last_draw >= .15:
                        panel.draw(None if invalid else f, state)
                        last_draw = now
                prev_status = status
                stop.wait(.008)
            elapsed = time.perf_counter()-start
    finally:
        stop.set()
        fusion.finish()
        state.update(blank())
        state.update(status="stopped", needs_model=False, events=[], time_ms=time.time_ns()//1_000_000)
        write_state(OUT/"latest.json",state)
        if panel:
            panel.close()
        reader.join(timeout=.5)
    result = dict(reason=reason, engine=args.engine, demo=args.demo, frames=count,
                  seconds=round(elapsed,2), fps=round(count/max(elapsed,.001),2),
                  visual_ms=stats(costs), ocr_ms=stats(durations), result_age_ms=stats(ages),
                  peak_mib=peak, accepted=accepted, dropped=dropped, labels=sorted(labels),
                  panel_focus_samples=focus_changes, same_foreground=initial_focus == win32gui.GetForegroundWindow(),
                  gpu=panel.gpu if panel else None, write_failures=writes_failed,
                  timeline=timeline.name if timeline.exists() else None)
    (OUT/("demo-run.json" if args.demo else "live-run.json")).write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
    print(json.dumps(result))


def main():
    import argparse
    p = argparse.ArgumentParser()
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--game", action="store_true")
    mode.add_argument("--demo", action="store_true")
    p.add_argument("--panel", action="store_true")
    p.add_argument("--engine", choices=["windows","rapid"], default="windows")
    p.add_argument("--fps", type=float, default=15)
    p.add_argument("--roi", nargs=4, type=float, default=(0,0,1,1))
    p.add_argument("--seconds", type=float, default=30)
    p.add_argument("--interval", type=float, default=.45)
    p.add_argument("--max-age", type=float, default=3.)
    args = p.parse_args()
    if not (1 <= args.fps <= 30 and args.seconds >= 0 and args.interval >= .15 and args.max_age > 0):
        p.error("invalid time limits or capture rate")
    run(args)


if __name__ == "__main__":
    main()
