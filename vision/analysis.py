"""Low-cost frame comparison, tentative scene labels, and timed text events."""
from collections import deque
import json
import re
from difflib import SequenceMatcher

import cv2
import numpy as np

SCENES = ("main_menu", "settings", "loading", "cutscene", "exploration", "dialogue",
          "timed_choice", "investigation", "qte", "paused", "chapter_end", "unknown")


def normalized(text):
    return re.sub(r"\s+", "", text).casefold()


class Motion:
    def __init__(self):
        self.last = None
        self.since = None
        self.history = deque(maxlen=45)

    def observe(self, frame):
        tiny = cv2.resize(frame.image, (160, 90), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(tiny, cv2.COLOR_BGR2GRAY)
        black = np.mean(gray < 10) > .99
        delta = 0.
        events = []
        signature = cv2.resize(gray, (24, 14), interpolation=cv2.INTER_AREA)
        if self.last is not None:
            diff = cv2.absdiff(self.last, gray)
            delta = float(diff.mean())/255
            if delta >= .15:
                events.append("scene_cut")
            elif delta > .008:
                (dx, dy), quality = cv2.phaseCorrelate(self.last.astype("float32"), gray.astype("float32"))
                if quality > .35 and 1 < np.hypot(dx, dy) < 55:
                    events.append("camera_motion")
            if delta < .002:
                events.append("repeated")
            elif any(cv2.absdiff(signature, old).mean() < 1.0 for old in self.history):
                events.append("revisited")
            if np.mean(diff[61:] > 30) > .012:
                events.append("lower_region_changed")
        if self.since is None or delta >= .002:
            self.since = frame.start
        if frame.start-self.since >= 3:
            events.append("static_or_frozen")
        if black:
            events.append("black")
        self.history.append(signature)
        self.last = gray
        return round(delta, 5), events


def classify(items, size):
    texts = [i["text"] for i in items]
    joined = normalized("|".join(texts))
    timed = bool(re.search(r"剩余\d+秒|timeleft\d+|倒计时", joined))
    roles = {"names": [], "subtitles": [], "options": [], "prompts": [], "objectives": []}
    choice = "请选择" in joined or "chooseanoption" in joined
    for item in items:
        text = item["text"]
        s = normalized(text)
        y = item["box"][1] / size[1]
        if re.match(r"目标|任务|objective", s):
            roles["objectives"].append(text)
        elif re.match(r"按|长按|点击|press|hold|tap", s):
            roles["prompts"].append(text)
        elif choice and .2 < y < .58 and not re.search(r"剩余|timeleft", s):
            roles["options"].append(text)
        elif .69 < y < .94 and not re.search(r"返回|退出|^back$|^exit$", s):
            match = re.match(r"^([\w ·]{1,20})[：:]\s*(.+)$", text)
            if match:
                roles["names"].append(match[1])
                roles["subtitles"].append(match[2])
            elif len(s) >= 5:
                roles["subtitles"].append(text)
    if re.search(r"shadercompilation|compilationprocess|加载中|loading", joined.replace("|", "")):
        scene = "loading"
    elif "主菜单" in joined or "mainmenu" in joined or (
        ("newstory" in joined or "newgame" in joined or "chapters" in joined)
        and ("options" in joined or "settings" in joined or "extras" in joined)):
        scene = "main_menu"
    elif re.search(r"选择难度|休闲模式|高手模式|分辨率|显示模式|音量|resolution|graphics|languages|subtitles|brightness|audio", joined):
        scene = "settings"
    elif choice:
        scene = "timed_choice" if timed else "dialogue"
    elif "暂停" in joined or "paused" in joined:
        scene = "paused"
    elif roles["objectives"] and roles["prompts"]:
        scene = "exploration"
    else:
        scene = "unknown"
    if scene in ("main_menu", "settings", "loading", "paused"):
        roles = {key: [] for key in roles}
    return scene, timed, roles


def close_text(a, b):
    a, b = normalized(a), normalized(b)
    return a == b or (min(len(a), len(b)) >= 8 and
                      re.findall(r"\d+", a) == re.findall(r"\d+", b) and
                      SequenceMatcher(None, a, b).ratio() >= .85)


def reading_order(items, height):
    # OCR boxes for words on the same line can differ by a few pixels.
    rows = []
    for item in sorted(items, key=lambda r: r["box"][1]):
        if not rows or item["box"][1]-rows[-1][0]["box"][1] > height*.012:
            rows.append([])
        rows[-1].append(item)
    return [item for row in rows for item in sorted(row, key=lambda r: r["box"][0])]


class Fusion:
    def __init__(self, timeline=None):
        self.recent = []
        self.roles = {}
        self.timeline = timeline
        self.previous = None
        self.current = None
        self.misses = 0
        self.last_seen = 0

    def record(self, event):
        if self.timeline:
            with self.timeline.open("a", encoding="utf8") as log:
                log.write(json.dumps(event, ensure_ascii=False)+"\n")

    def finish(self):
        if self.current:
            self.record(dict(event="end", start_ms=self.current["start_ms"], end_ms=self.last_seen))
        self.current = None
        self.misses = 0

    def update(self, frame, items):
        unique = []
        for item in sorted(items, key=lambda row: -(row["confidence"] or 0)):
            def matches(other):
                return (abs(other["box"][1]-item["box"][1]) < 22
                        and abs(other["box"][0]-item["box"][0]) < 48
                        and close_text(other["text"], item["text"]))
            if any(matches(row) for row in unique):
                continue
            prior = next((old for old in self.recent if matches(old)), None)
            merged = dict(item, reads=1)
            if prior and frame.time_ms-prior["time_ms"] <= 1800:
                merged["reads"] += prior["reads"]
                if (prior["confidence"] or 0) > (item["confidence"] or 0):
                    merged["text"] = prior["text"]
                    merged["confidence"] = prior["confidence"]
            unique.append(merged)
        unique = reading_order(unique, frame.full_size[1])
        self.recent = unique
        scene, timed, roles = classify(unique, frame.full_size)
        changes = []
        for key, event in (("options", "options_changed"), ("prompts", "new_prompt"),
                           ("objectives", "objective_changed")):
            if roles[key] != self.roles.get(key, []) and (roles[key] or key == "options"):
                changes.append(event)
        line = " ".join(roles["subtitles"])
        if line:
            if not self.current or not close_text(self.current["text"], line) or roles["names"] != self.current["names"]:
                self.finish()
                self.current = dict(event="start", start_ms=frame.time_ms, text=line,
                                    names=roles["names"], frame=frame.number)
                self.record(self.current)
                changes.append("new_subtitle")
            self.last_seen = frame.time_ms
            self.misses = 0
        elif self.current:
            self.misses += 1
            if self.misses >= 2:
                self.finish()
        self.roles = roles
        if self.previous != scene:
            changes.append("scene_label_changed")
        self.previous = scene
        scores = [row["confidence"] for row in unique if row["confidence"] is not None]
        return dict(scene=scene, timed_event=timed, **roles, text=unique, text_events=changes,
                    ocr_confidence=sum(scores)/len(scores) if scores else None,
                    scene_confidence=.65 if scene != "unknown" else 0.,
                    ocr_frame=frame.number, ocr_time_ms=frame.time_ms)
