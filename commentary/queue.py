"""Bounded, scene-scoped commentary queue with dialogue and safety arbitration."""
import re
import threading
import time
from collections import Counter, deque
from dataclasses import dataclass

from .speech import sentences

PRIORITY = {"chat": 1, "explore": 2, "analysis": 3, "clue": 4, "choice": 5, "urgent": 6}
DENSITY = {"安静型": (4, 15), "自然型": (2, 12), "健谈型": (1, 7)}
EMOTION_SPEED = {"紧张":1.08, "惊讶":1.05, "沉思":.94, "遗憾":.94}


@dataclass(frozen=True)
class Line:
    text: str
    priority: str
    scene: str
    expires: float
    emotion: str = "平常"


@dataclass(frozen=True, eq=False)
class Prepared(Line):
    audio: object = None
    origin: str = "dynamic"
    offered: float = 0.


def normalize(text):
    return re.sub(r"[^\w]", "", text.casefold())


class SpeechQueue:
    def __init__(self, synth, player, emergency=lambda: False, played=lambda line: None):
        self.synth, self.player, self.emergency, self.played = synth, player, emergency, played
        self.cv = threading.Condition()
        self.pending = []
        self.current = None
        self.generation = 0
        self.scene = None
        self.dialogue = False
        self.enabled = True
        self.stopped = self.closed = False
        self.voice, self.gain, self.speed = "zf_001", .65, 1.
        self.density = "健谈型"
        self.history = {}
        self.active_since = time.monotonic()
        self.last_offer = -100.
        self.stats = Counter()
        self.latency, self.synthesis = deque(maxlen=4096), deque(maxlen=4096)
        self.error = ""
        self.thread = threading.Thread(target=self.run, daemon=True, name="commentary-audio")
        self.watchdog = threading.Thread(target=self.watch, daemon=True, name="commentary-F12")
        self.thread.start()
        self.watchdog.start()

    def watch(self):
        while True:
            with self.cv:
                if self.closed:
                    return
            if self.emergency():
                self.stop()
            time.sleep(.01)

    def stop(self):
        with self.cv:
            if not self.stopped:
                self.stopped = True
                self.cancel_all()

    def arm(self):
        with self.cv:
            if self.closed or self.emergency():
                raise ValueError("release F12 before enabling")
            self.stopped = False

    def cancel_all(self):
        self.stats["cancelled"] += len(self.pending)
        self.generation += 1
        self.pending.clear()
        self.cv.notify_all()

    def configure(self, *, voice, gain, speed, density, enabled):
        if density not in DENSITY or not 0 <= gain <= 1 or not .7 <= speed <= 1.4:
            raise ValueError("invalid audio settings")
        with self.cv:
            self.voice, self.gain, self.speed, self.density = voice, gain, speed, density
            if self.enabled and not enabled:
                self.cancel_all()
            self.enabled = enabled

    def context(self, scene, dialogue):
        with self.cv:
            if scene != self.scene:
                self.cancel_all()
                self.scene = scene
            if dialogue and not self.dialogue:
                self.generation += 1
                self.stats["dialogue_cancelled"] += sum(p < 4 for p, *_ in self.pending)
                self.pending = [item for item in self.pending if item[0] >= 4]
            self.dialogue = bool(dialogue)
            self.cv.notify_all()

    def expire(self, now):
        keep = [item for item in self.pending if item[3].expires > now]
        self.stats["expired"] += len(self.pending) - len(keep)
        self.pending = keep

    def submit(self, line, preview=False):
        now = time.monotonic()
        if line.priority not in PRIORITY or not 0 < len(line.text.strip()) <= 160:
            raise ValueError("invalid remark")
        with self.cv:
            self.expire(now)
            rank = PRIORITY[line.priority]
            floor, interval = DENSITY[self.density]
            if line.expires <= now or line.scene != self.scene or self.closed or self.stopped:
                self.stats["stale_rejected"] += 1
                return False
            if (not self.enabled or (self.dialogue and rank < 4)
                    or (not preview and (rank < floor or
                        (rank < 4 and now - self.last_offer < interval)))):
                self.stats["suppressed"] += 1
                return False
            key = normalize(line.text)
            self.history = {k: t for k, t in self.history.items() if now - t < 180}
            if not preview and (key in self.history or
                    any(item[2] == key for item in self.pending) or
                    (self.current and normalize(self.current.text) == key)):
                self.stats["duplicate"] += 1
                return False
            if rank >= 5 and not preview:
                self.stats["superseded"] += sum(item[0] <= 2 for item in self.pending)
                self.pending = [item for item in self.pending if item[0] > 2]
            self.pending.append((rank, now, key, line, preview))
            self.pending.sort(key=lambda item: (-item[0], item[1]))
            discarded = self.pending[6:]
            self.pending = self.pending[:6]
            self.stats["overflow"] += len(discarded)
            if any(item[3] is line for item in discarded):
                return False
            if rank >= 4 and self.current and rank > PRIORITY[self.current.priority]:
                self.generation += 1
                self.stats["preemptions"] += 1
            if rank < 4 and not preview:
                self.last_offer = now
            self.stats["accepted"] += 1
            self.stats["queue_peak"] = max(self.stats["queue_peak"], len(self.pending))
            self.cv.notify_all()
            return True

    def status(self):
        with self.cv:
            return dict(current=self.current.text if self.current else "",
                        pending=[item[3].text for item in self.pending],
                        dialogue=self.dialogue, stopped=self.stopped, error=self.error,
                        stats=dict(self.stats))

    def run(self):
        while True:
            with self.cv:
                self.cv.wait_for(lambda: self.closed or
                                 (self.pending and not self.stopped and not self.dialogue), .05)
                if self.closed:
                    return
                self.expire(time.monotonic())
                if not self.pending or self.stopped or self.dialogue:
                    continue
                _, submitted, key, line, preview = self.pending.pop(0)
                self.current = line
                token = self.generation
                voice = self.voice
                speed = min(1.4, max(.7, self.speed * EMOTION_SPEED.get(line.emotion, 1.)))

            def cancelled():
                with self.cv:
                    return (self.closed or token != self.generation or self.stopped
                            or self.dialogue or time.monotonic() >= line.expires)

            try:
                complete = True
                ready = isinstance(line, Prepared)
                for index, sentence in enumerate([line.text] if ready else sentences(line.text)):
                    if cancelled():
                        complete = False
                        break
                    start = time.monotonic()
                    samples, rate = line.audio if ready else self.synth.synthesize(sentence, voice, speed)
                    end = time.monotonic()
                    with self.cv:
                        self.synthesis.append(end - start)
                        fits = len(samples) / rate <= line.expires - end
                        if not fits:
                            self.stats["insufficient_time"] += 1
                        if index == 0 and fits and not cancelled():
                            self.latency.append(end - submitted)
                    if not fits or not self.player.play(samples, rate, self.gain, cancelled):
                        complete = False
                        break
                with self.cv:
                    self.stats["played" if complete else "interrupted"] += 1
                    if not complete:
                        self.stats["active_expired"] += int(time.monotonic() >= line.expires)
                    if complete and not preview:
                        self.history[key] = time.monotonic()
                if complete and not preview:
                    self.played(line)
            except Exception as exc:
                with self.cv:
                    self.error = str(exc)
                    self.stats["errors"] += 1
            finally:
                with self.cv:
                    self.current = None

    def close(self):
        with self.cv:
            self.closed = True
            self.cancel_all()
        self.watchdog.join()
        self.thread.join()
