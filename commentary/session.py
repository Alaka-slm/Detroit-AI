"""Asynchronous glue for the phase 4–6 consumers and phase 7 persistence."""
import hashlib
import json
import queue
import threading
import time
from pathlib import Path

from .events import ChatSchedule, Dialogue, EventReader
from .memory import Memory
from .protocol import prompt, route
from .queue import SpeechQueue, normalize
from .speech import WavePlayer
from .vivian import Resident
from .live import VivianQueue, AUTOMATIC
from .device import Device


class Session:
    def __init__(self, path, run, synth, emergency, audible=True):
        self.path, self.run = Path(path), run
        self.work = queue.Queue(maxsize=32)
        self.ready = threading.Event()
        self.persistence_error = ""
        self.restored = {}
        self.scene = None
        self.ticket = None
        self.dialogue = Dialogue()
        self.scheduler = ChatSchedule()
        self.reader = EventReader()
        self.last_visual = None
        self.next_space_save = 0.
        self.worker = threading.Thread(target=self.persist, name="commentary-memory")
        self.worker.start()
        self.ready.wait()
        if self.persistence_error:
            self.worker.join()
            raise RuntimeError(self.persistence_error)
        self.device = None
        try:
            if isinstance(synth, Resident):
                self.device = Device() if audible else None
                self.audio = VivianQueue(synth, self.device or WavePlayer(self.path.parent, False),
                                         emergency, self.remember_line)
            else:
                self.audio = SpeechQueue(synth, WavePlayer(self.path.parent, audible), emergency, self.remember_line)
        except BaseException:
            if self.device:
                self.device.close()
            self.work.put(None)
            self.worker.join()
            raise
        if getattr(synth, "voices", None):
            self.audio.voice = next(iter(synth.voices))
        now = time.monotonic()
        for item in self.restored["entries"]:
            if item["category"] == "commentary":
                self.audio.history[normalize(item["text"])] = now

    def persist(self):
        try:
            memory = Memory(self.path, self.run)
            self.restored = memory.restore()
        except Exception as exc:
            self.persistence_error = str(exc)
            self.ready.set()
            return
        self.ready.set()
        next_summary = time.monotonic() + 60

        def snapshot():
            try:
                self.restored = memory.restore()
                summary = self.path.with_suffix(".summary.json")
                pending = summary.with_suffix(".pending")
                pending.write_text(json.dumps(self.restored, ensure_ascii=False, indent=2),
                                   encoding="utf8")
                pending.replace(summary)
                memory.backup(self.path.with_suffix(".backup.sqlite3"))
            except Exception as exc:
                self.persistence_error = str(exc)

        try:
            while True:
                try:
                    work = self.work.get(timeout=.5)
                except queue.Empty:
                    work = ()
                if work is None:
                    snapshot()
                    return
                if work:
                    entries, scene, source, event, checkpoint, done, result = work
                    try:
                        memory.save(entries, scene, source, event, checkpoint)
                        self.restored = memory.restore()
                        result.append(True)
                    except Exception as exc:
                        self.persistence_error = str(exc)
                        result.append(False)
                    finally:
                        if done:
                            done.set()
                if time.monotonic() >= next_summary:
                    snapshot()
                    next_summary = time.monotonic() + 60
        finally:
            memory.close()

    def save(self, entries, scene, source, event, checkpoint=None):
        """Returns a commit receipt. Check it off the control thread."""
        done, result = threading.Event(), []
        data = json.loads(json.dumps([entries, scene, source, event, checkpoint], allow_nan=False))
        try:
            self.work.put_nowait((*data, done, result))
        except queue.Full as exc:
            raise RuntimeError("memory queue full; update was not accepted") from exc
        return done, result

    def remember_line(self, line):
        self.save([dict(key=f"spoken-{time.time_ns()}", category="commentary", kind="fact",
                        text=line.text, confidence=1.)],
                  line.scene, "observation", "playback_completed")

    def observe(self, scene, vision_state, pilot=None):
        """Consume a latest-state snapshot off the control thread."""
        now = time.monotonic()
        if scene != self.scene:
            self.scene = scene
            self.ticket = None
            self.last_visual = None
            self.next_space_save = 0.
        if pilot is not None and not pilot.engine.armed:
            self.audio.stop()
            self.ticket = None
        self.audio.context(scene, self.dialogue.update(scene, vision_state, now))
        events = self.reader.drain(pilot) if pilot is not None else []
        if isinstance(self.audio, VivianQueue) and pilot is not None:
            for event in events:
                source,kind = event["source"],event["kind"]
                if kind in AUTOMATIC.get(source, ()) and "at" in event:
                    age = pilot.engine.clock()-event["at"]
                    # Pilot timestamps may use a simulation clock, unlike speech expiry.
                    if -.001 <= age <= .8 and str(getattr(pilot.memory,"scene",None))==str(scene):
                        identity = (event["at"],event.get("event"),event.get("target"))
                        self.audio.react(kind,identity,scene,now-max(0.,age),source)
        if vision_state.get("status") in (None, "ok"):
            self.remember_observation(scene, vision_state, pilot, now)
        return events

    def remember_observation(self, scene, state, pilot, now):
        names = tuple(str(name)[:80] for name in state.get("names", [])[:6])
        subtitles = tuple(str(line)[:240] for line in state.get("subtitles", [])[:4])
        key = (names, subtitles)
        if any(key) and key != self.last_visual:
            observed = "；".join(names + subtitles)
            identifier = hashlib.sha256(f"{scene}:{observed}".encode()).hexdigest()[:24]
            self.save([dict(key=f"ocr-{identifier}", category="story", kind="unverified",
                            text=f"字幕候选：{observed}", confidence=.6)],
                      scene, "ocr", f"ocr-{identifier}")
            self.last_visual = key
        if pilot is not None and now >= self.next_space_save:
            observed = pilot.snapshot()
            if observed.get("area"):
                compact = {k: observed[k] for k in ("area", "visits", "edges", "pending", "checked") if k in observed}
                identifier = hashlib.sha256(scene.encode()).hexdigest()[:24]
                self.save([dict(key=f"space-{identifier}", category="space", kind="unverified",
                                text=json.dumps(compact, ensure_ascii=False)[:1200], confidence=.65)],
                          scene, "navigation", f"frame-{pilot.frame_no}", {"area": observed["area"]})
                self.next_space_save = now + 5.

    def remember_choice(self, scene, event, selected):
        """Record confirmed issuance promptly; record observed consequences separately."""
        identifier = hashlib.sha256(f"{scene}:{event}".encode()).hexdigest()[:24]
        return self.save([dict(key=f"choice-{identifier}",category="choice",kind="fact",
                               text=f"已发出选项：{selected}。结果待确认。",confidence=1.)],
                         scene, "observation", event, {"last_choice":event})

    def request(self, ticket, observation, event, priority="chat", *, decision=False):
        status = self.audio.status()
        now = time.monotonic()
        if ticket.scene != self.scene or now >= ticket.deadline or self.audio.stopped:
            return None
        question = prompt(observation, self.restored, event)
        if decision:
            if self.ticket is not None and now < self.ticket.deadline:
                return None
            self.ticket = ticket
            self.scheduler.inflight = ticket.deadline
            return question
        if isinstance(self.audio, VivianQueue) and (status["waiting"] or status["synthesizing"]
                or (priority in ("chat","explore","analysis") and now < self.audio.next_chat)):
            return None
        if self.scheduler.admit(now, (ticket.scene, ticket.event), self.audio.enabled,
                                len(status["pending"]), status["dialogue"], self.audio.density, priority):
            self.ticket = ticket
            if isinstance(self.audio, VivianQueue) and priority in ("chat","explore","analysis"):
                self.scheduler.next = max(self.scheduler.next, now+22)
            return question
        return None

    def accept(self, ticket, current, response, elapsed):
        if ticket is not self.ticket or self.audio.stopped or self.scene != ticket.scene:
            raise ValueError("unknown or cancelled request")
        self.ticket = None
        try:
            intent, line, updates = route(ticket, current, response)
            checkpoint = {"event": ticket.event}
            if intent["goal"].strip():
                checkpoint["goal"] = intent["goal"].strip()
            receipt = self.save(updates, ticket.scene, "model", ticket.event,
                                checkpoint)
            if line:
                self.audio.submit(line)
        except Exception:
            self.scheduler.finish(elapsed, success=False)
            raise
        self.scheduler.finish(elapsed)
        return intent, receipt

    def close(self):
        self.audio.close()
        if self.device:
            self.device.close()
        self.work.put(None)
        self.worker.join()
