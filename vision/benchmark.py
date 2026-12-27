import json
import re
from pathlib import Path
import time

import cv2
import numpy as np
import psutil
import win32gui

from .analysis import Motion, Fusion
from .capture import Source, Frame, emergency
from .ocr import LocalOCR
from .samples import SCREENS, fixture

OUT = Path("phase4-results")


def stats(values):
    if not values:
        return None
    return {name:round(float(n), 3) for name, n in zip(("mean", "p95", "max"),
            (np.mean(values), np.percentile(values, 95), max(values)))}


def distance(a, b):
    row = list(range(len(b)+1))
    for i, c in enumerate(a, 1):
        prev, row = row, [i]
        for j, d in enumerate(b, 1):
            row.append(min(row[-1]+1, prev[j]+1, prev[j-1]+(c != d)))
    return row[-1]


def score(engine):
    model = LocalOCR(engine)
    rows = []
    for width in (1280, 1920):
        for i, texts in enumerate(SCREENS):
            f = fixture(i, width)
            result, ms = model.read(f)
            ordered = sorted(result, key=lambda r: (round(r["box"][1]/(width/1280*45)), r["box"][0]))
            def han(s):
                return "".join(re.findall("[一-鿿]", s))
            reference = han("".join(row[0] for row in texts))
            predicted = han("".join(row["text"] for row in ordered))
            rows.append(dict(width=width, sample=i, ms=round(ms, 2), characters=len(reference),
                             errors=distance(reference, predicted), reference=reference, detected=predicted,
                             lines=[r["text"] for r in ordered]))
    chars = sum(r["characters"] for r in rows)
    errors = sum(r["errors"] for r in rows)
    return dict(engine=engine, characters=chars, edits=errors, accuracy=1-errors/chars,
                times={w:stats([r["ms"] for r in rows if r["width"] == w]) for w in (1280, 1920)},
                samples=rows)


def capture(seconds, fps, window=None, snapshot=False):
    motion = Motion()
    process = psutil.Process()
    copies, costs = [], []
    peak = 0
    changes = 0
    last = 0
    with Source(fps, fixture=window.hwnd if window else None) as src:
        start = time.perf_counter()
        process.cpu_percent()
        paint_at = start
        while time.perf_counter()-start < seconds and not src.closed.is_set() and not emergency():
            now = time.perf_counter()
            if window and now >= paint_at:
                window.pattern = (window.pattern+1) % 4
                win32gui.InvalidateRect(window.hwnd, None, False)
                win32gui.UpdateWindow(window.hwnd)
                win32gui.PumpWaitingMessages()
                paint_at = now + 1/30
            f = src.latest
            if f is not None and f.number != last:
                last = f.number
                change, _ = motion.observe(f)
                changes += int(change >= .002)
                copies.append(f.copy_ms)
                costs.append((time.perf_counter()-f.start)*1000)
                peak = max(peak, process.memory_info().rss)
            time.sleep(.004)
        elapsed = time.perf_counter()-start
        cpu = process.cpu_percent()
        results = dict(seconds=round(elapsed, 2), target=fps, received=src.count, consumed=len(costs),
                       fps=round(len(costs)/elapsed, 2), changed=changes, copy_ms=stats(copies),
                       visual_ms=stats(costs), cpu_one_core=cpu, peak_mib=round(peak/2**20, 2),
                       focused=src.focused(), error=src.error)
        if last and f is not None:
            results.update(size=f.full_size, mean=round(float(f.image.mean()), 2))
            if not window and snapshot and src.valid() and src.focused() and not emergency():
                cv2.imwrite(str(OUT/"window.png"), f.image)
                cv2.imwrite(str(OUT/"preview.jpg"), cv2.resize(f.image, (960, 540)))
        return results


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("rapid", "windows", "game", "fixture", "file"))
    parser.add_argument("--seconds", type=float, default=8)
    parser.add_argument("--fps", type=float, default=15)
    parser.add_argument("--label", default="window")
    parser.add_argument("--snapshot", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", args.label) or not 0 < args.seconds <= 3600:
        parser.error("invalid label or duration")
    OUT.mkdir(exist_ok=True)
    if args.mode == "game":
        results = capture(args.seconds, args.fps, snapshot=args.snapshot)
    elif args.mode == "fixture":
        from phase2_probe import Window
        results = []
        for w, h in ((1280, 720), (1920, 1080)):
            window = Window(w, h, 0, 0, borderless=True)
            try:
                results.append(capture(args.seconds, args.fps, window))
            finally:
                window.close()
            if emergency():
                break
    elif args.mode == "file":
        image = cv2.imread(str(OUT/"window.png"))
        h, w = image.shape[:2]
        f = Frame(1,time.time_ns()//1_000_000,time.perf_counter(),image,(0,0),(w,h),0)
        items, cost = LocalOCR().read(f)
        results = Fusion().update(f, items)
        results["ocr_ms"] = cost
    else:
        results = score(args.mode)
    filename = OUT / f"{args.mode}-{args.label}.json"
    filename.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf8")
    if isinstance(results, dict):
        results = {k:v for k,v in results.items() if k not in ("samples","text")}
    print(json.dumps(results))


if __name__ == "__main__":
    main()
