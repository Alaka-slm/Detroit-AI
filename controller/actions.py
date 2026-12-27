"""Validate JSON commands and turn them into bounded controller steps."""
from dataclasses import dataclass
import json
import math

BUTTONS = frozenset("A B X Y LB RB UP DOWN LEFT RIGHT START BACK LS RS".split())
MAX_MESSAGE = 8192
MAX_DURATION = 5000


def integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"expected integer {low}–{high}")
    return value


def number(value, low, high):
    if type(value) not in (float, int) or not low <= value <= high:
        raise ValueError(f"expected number {low}–{high}")
    return value


def fields(obj, allowed, required=()):
    if not isinstance(obj, dict) or obj.keys() - set(allowed) or set(required) - obj.keys():
        raise ValueError("invalid or missing fields")


def polar(angle, strength):
    radians = math.radians(angle)
    return math.cos(radians) * strength, math.sin(radians) * strength


def stick(obj):
    fields(obj, ("angle", "strength"), ("angle", "strength"))
    return polar(number(obj["angle"], 0, 360), number(obj["strength"], 0, 1))


@dataclass(frozen=True)
class State:
    buttons: frozenset = frozenset()
    left: tuple = (0.0, 0.0)
    right: tuple = (0.0, 0.0)
    lt: float = 0.0
    rt: float = 0.0


NEUTRAL = State()


def state(obj):
    fields(obj, ("buttons", "left", "right", "lt", "rt"))
    buttons = obj.get("buttons", [])
    if (not isinstance(buttons, list) or len(buttons) > len(BUTTONS)
            or any(type(button) is not str or button not in BUTTONS for button in buttons)
            or len(set(buttons)) != len(buttons)):
        raise ValueError("invalid buttons")
    buttons = frozenset(buttons)
    if {"UP", "DOWN"} <= buttons or {"LEFT", "RIGHT"} <= buttons:
        raise ValueError("opposite D-pad directions")
    return State(buttons, stick(obj["left"]) if "left" in obj else NEUTRAL.left,
                 stick(obj["right"]) if "right" in obj else NEUTRAL.right,
                 number(obj.get("lt", 0), 0, 1), number(obj.get("rt", 0), 0, 1))


@dataclass(frozen=True)
class Step:
    duration: int
    target: State
    kind: str = "hold"
    spin: tuple = ()

    def sample(self, prior, progress):
        if self.kind == "hold":
            return self.target
        if self.kind == "spin":
            side, angle, sweep, power = self.spin
            axes = polar(angle + sweep * progress, power)
            return State(self.target.buttons, axes if side == "left" else self.target.left,
                         axes if side == "right" else self.target.right,
                         self.target.lt, self.target.rt)
        eased = progress * progress * (3 - 2 * progress)
        left = tuple(a+(b-a)*eased for a, b in zip(prior.left, self.target.left))
        right = tuple(a+(b-a)*eased for a, b in zip(prior.right, self.target.right))
        return State(self.target.buttons, left, right, self.target.lt, self.target.rt)


@dataclass(frozen=True)
class Command:
    id: str
    priority: str
    issued_ms: int
    expires_ms: int
    steps: tuple


def parse_action(obj):
    fields(obj, ("type", "id", "priority", "issued_ms", "expires_ms", "steps"),
           ("type", "id", "issued_ms", "expires_ms", "steps"))
    if obj["type"] != "action":
        raise ValueError("expected action")
    id_ = obj["id"]
    if not isinstance(id_, str) or not 1 <= len(id_) <= 48 or not all(
        ch.isascii() and (ch.isalnum() or ch in "-_") for ch in id_
    ):
        raise ValueError("invalid command id")
    priority = obj.get("priority", "normal")
    if priority not in ("normal", "qte"):
        raise ValueError("invalid priority")
    issued = integer(obj["issued_ms"], 1, 2**53-1)
    expires = integer(obj["expires_ms"], issued + 1, issued + 6000)
    steps = obj["steps"]
    if not isinstance(steps, list) or not 1 <= len(steps) <= 32:
        raise ValueError("expected 1–32 steps")
    compiled = []
    for step in steps:
        fields(step, ("op", "ms", "state", "count", "gap_ms", "side", "angle", "sweep", "strength"),
               ("op", "ms"))
        op = step["op"]
        duration = integer(step["ms"], 10, MAX_DURATION)
        target = state(step.get("state", {}))
        common = ("op", "ms", "state")
        if op in ("hold", "move"):
            fields(step, common)
            compiled.append(Step(duration, target, op))
        elif op == "tap":
            fields(step, (*common, "count", "gap_ms"), ("count", "gap_ms"))
            count = integer(step["count"], 1, 25)
            gap = integer(step["gap_ms"], 10, 1000)
            for _ in range(count):
                compiled.extend((Step(duration, target), Step(gap, NEUTRAL)))
        elif op == "spin":
            fields(step, (*common, "side", "angle", "sweep", "strength"),
                   ("side", "angle", "sweep", "strength"))
            if step["side"] not in ("left", "right"):
                raise ValueError("invalid stick side")
            spin_data = (step["side"], number(step["angle"], 0, 360),
                         number(step["sweep"], -1440, 1440), number(step["strength"], 0, 1))
            compiled.append(Step(duration, target, op, spin_data))
        else:
            raise ValueError("unknown operation")
    if len(compiled) > 64 or sum(s.duration for s in compiled) > MAX_DURATION:
        raise ValueError("sequence exceeds limits")
    return Command(id_, priority, issued, expires, tuple(compiled))


def decode(line):
    if len(line) > MAX_MESSAGE:
        raise ValueError("JSON line too long")

    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("duplicate JSON field")
        return result

    def invalid(_):
        raise ValueError("non-finite JSON constant")

    obj = json.loads(line.decode("utf-8"), object_pairs_hook=unique, parse_constant=invalid)
    if not isinstance(obj, dict):
        raise ValueError("expected JSON object")
    return obj
