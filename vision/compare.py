"""Offline comparison against a manually transcribed, authorized setup frame."""
import json
import time
import re

import cv2
from .benchmark import OUT, stats, distance
from .capture import Frame
from .ocr import LocalOCR
from .analysis import Fusion

REFERENCE = ("我希望能专注在游戏剧情，并搭配简单的操作方式。"
             "挑战难度较低，且角色较不易死亡。选择难度休闲模式高手模式继续")


def han(s):
    return "".join(re.findall("[一-鿿]", s))


def compare():
    rows = []
    for engine in ("windows", "rapid"):
        model = LocalOCR(engine)
        for label in ("startup", "loading"):
            image = cv2.imread(str(OUT/f"{label}.png"))
            h, w = image.shape[:2]
            times = []
            for i in range(4 if label == "startup" else 1):
                f = Frame(i, time.time_ns()//1_000_000, time.perf_counter(), image, (0,0), (w,h), 0)
                items, ms = model.read(f)
                times.append(ms)
            result = Fusion().update(f, items)
            lines = [r["text"] for r in result["text"]]
            row = dict(engine=engine, label=label, scene=result["scene"], lines=lines, ms=stats(times))
            if label == "startup":
                row.update(characters=len(han(REFERENCE)), edits=distance(han(REFERENCE), han("".join(lines))))
            rows.append(row)
            print(json.dumps(row), flush=True)
    (OUT/"compare.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf8")


if __name__ == "__main__":
    compare()
