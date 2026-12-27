"""Read-only adapters for phase 4–6 outputs and bounded chat scheduling."""
import json
import time

IMPORTANT_UI = {"dialogue", "choice", "cutscene", "timed_choice", "对话选择", "过场动画"}
EVENT_PRIORITY = {
    "sudden": "urgent", "failure": "urgent", "missed_choice": "choice",
    "choice": "choice", "chapter_end": "choice", "new_clue": "clue", "new_person": "analysis",
    "target_reached": "explore", "possible_omission": "analysis", "lost": "explore",
    "stuck": "explore", "escaped": "explore", "exploration_complete": "explore",
    "near_timeout": "urgent", "streak": "explore",
}


class Dialogue:
    def __init__(self, grace=1.25):
        self.until = float("-inf")
        self.scene = None
        self.grace = grace

    def update(self, scene, state, now):
        if scene != self.scene:
            self.scene, self.until = scene, float("-inf")
        ui = state.get("ui") or state.get("scene")
        # A non-OK capture does not establish that speakers are silent.
        if (state.get("status") not in (None, "ok") or ui in IMPORTANT_UI
                or state.get("subtitles") or state.get("timed_event")):
            self.until = now + self.grace
            return True
        return now < self.until


class EventReader:
    def __init__(self):
        self.seen = set()

    def drain(self, pilot):
        result = []
        visible_keys = set()
        for source, collection in (
            ("navigation", pilot.memory.events),
            ("qte", pilot.channel.reflex.events),
            ("decision", pilot.channel.decisions.log),
        ):
            for item in list(collection):
                key = (source, json.dumps(item, sort_keys=True))
                visible_keys.add(key)
                if key not in self.seen and item["kind"] in EVENT_PRIORITY:
                    result.append(dict(item, source=source, priority=EVENT_PRIORITY[item["kind"]]))
        self.seen = visible_keys
        return result


class ChatSchedule:
    """Admit meaningful opportunities without requiring a model poll loop."""
    def __init__(self):
        self.next = 0.
        self.inflight = None
        self.last_key = None
        self.rtt = 3.

    def admit(self, now, key, speech, pending, dialogue, density, priority="chat"):
        from .queue import DENSITY, PRIORITY
        floor, interval = DENSITY[density]
        rank = PRIORITY[priority]
        if self.inflight is not None and now < self.inflight:
            return False
        if (not key or key == self.last_key or not speech or dialogue or pending >= 2
                or rank < floor or (rank < 4 and now < self.next)):
            return False
        self.inflight = now + 15
        self.last_key = key
        self.next = now + max(interval, self.rtt * 1.5)
        return True

    def finish(self, elapsed, now=None, success=True):
        self.inflight = None
        self.rtt = .8 * self.rtt + .2 * max(0., elapsed)
        if not success:
            self.next = max(self.next, (time.monotonic() if now is None else now) + 30)
