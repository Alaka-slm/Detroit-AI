"""Safety and timing rules independent of Windows and the selected backend."""
from dataclasses import dataclass
import time

from .actions import NEUTRAL

LEASE = .400
TICK = .005
MAX_SCHEDULER_DELAY = .100


@dataclass
class Running:
    command: object
    expires: float
    started_ns: int
    index: int = 0
    prior: object = NEUTRAL


class Engine:
    def __init__(self, backend, foreground, emergency, clock=time.perf_counter,
                 wall_ms=lambda: time.time_ns() // 1_000_000, *, keep_on_action_timeout=False):
        self.backend = backend
        self.foreground = foreground
        self.emergency = emergency
        self.clock = clock
        self.wall_ms = wall_ms
        self.keep_on_action_timeout = keep_on_action_timeout
        self.armed = False
        self.reason = "manual_arm_required"
        self.active = None
        self.state = NEUTRAL
        self.latency_ms = None
        self.last_command = None
        self.last_result = "idle"
        self.last_tick = clock()
        self.lease = None
        self.last_issued = -1
        self.armed_at = None

    def arm(self):
        if self.armed:
            return
        if self.emergency() or not self.foreground():
            raise ValueError("arm requires foreground and released F12")
        self.backend.open()
        self.armed = True
        self.reason = "armed"
        self.last_tick = self.clock()
        self.armed_at = self.last_tick
        self.lease = self.last_tick + LEASE
        self._check(self.last_tick)

    def beat(self, received):
        now = self.clock()
        if self._check(now) and self.armed_at <= received <= now:
            self.lease = max(self.lease, received + LEASE)
            pulse = getattr(self.backend,'pulse',None)
            if pulse is not None:
                pulse(self.output_deadline())

    def stop(self, reason):
        self.armed = False
        self.reason = reason
        self.active = None
        self.state = NEUTRAL
        self.lease = None
        try:
            self.backend.close()
        except Exception:
            self.reason += ":cleanup_failed"
            raise

    def _check(self, now):
        if not self.armed:
            return False
        if self.emergency():
            self.stop("F12")
        elif not self.foreground():
            self.stop("focus_lost")
        elif now >= self.lease:
            self.stop("communication_timeout")
        elif now - self.last_tick > MAX_SCHEDULER_DELAY:
            self.stop("scheduler_overrun")
        elif self.active and now >= self.active.expires:
            if not self.keep_on_action_timeout:
                self.stop("action_timeout")
            else:
                self.active = None
                self.last_result = "action_timeout"
                if self.state != NEUTRAL:
                    self._write_backend(NEUTRAL)
        return self.armed

    def _write_backend(self, value):
        try:
            prepare = getattr(self.backend,'prepare',None)
            if prepare is not None:
                prepare(self.output_deadline())
            self.backend.write(value)
        except Exception:
            self.stop("device_write_failed")
            raise
        self.state = value

    def output_deadline(self):
        if self.active is None or self.active.index>=len(self.active.command.steps):
            return None
        step = self.active.command.steps[self.active.index]
        return min(self.active.expires,self.active.started_ns/1e9+step.duration/1000)

    def _write(self, value):
        active = self.active
        if value != self.state and self._check(self.clock()) and self.active is active:
            self._write_backend(value)

    def cancel(self):
        """Release the current sequence without rearming a safety stop."""
        if self._check(self.clock()) and self.active:
            active = self.active
            self._write(NEUTRAL)
            if self.armed and self.active is active:
                self.active = None
                self.last_result = "cancelled"

    def submit(self, command, received, *, renew=None):
        now = self.clock()
        if not self._check(now):
            raise ValueError("controller locked")
        wall = self.wall_ms()
        if not self.armed_at <= received <= now or now - received >= LEASE:
            raise ValueError("command was queued before arming or is stale")
        if not command.issued_ms <= wall < command.expires_ms:
            raise ValueError("expired or future command")
        if command.issued_ms <= self.last_issued:
            raise ValueError("command timestamp must strictly increase")
        if renew is not None:
            # Only the current owner of a live, short stick lease may steer in place.
            if (not self.active or self.active.command.id != renew or
                    self.active.command.priority != 'normal' or command.priority != 'normal' or
                    not renew.startswith('nav-') or not command.id.startswith('nav-') or
                    any(len(c.steps)!=1 or c.steps[0].duration>150 or c.steps[0].kind!='hold'
                        or c.steps[0].target.buttons or c.steps[0].target.lt or c.steps[0].target.rt
                        for c in (command,self.active.command))):
                raise ValueError('lost stick lease')
        elif self.active and (self.active.command.priority == "qte" or command.priority != "qte"):
            raise ValueError("busy")
        elif self.active:
            self._write(NEUTRAL)
            if not self.armed:
                raise ValueError("controller locked during interruption")
        self.last_issued = command.issued_ms
        self.active = Running(command, now+(command.expires_ms-wall)/1000, round(now*1_000_000_000))
        self.last_command = command.id
        self.last_result = "running"
        self.tick()
        self.latency_ms = (self.clock() - received)*1000

    def tick(self):
        now = self.clock()
        if not self._check(now):
            return
        self.last_tick = now
        active = self.active
        if active is None:
            return
        steps = active.command.steps
        now_ns = round(now*1_000_000_000)
        while active.index < len(steps):
            step = steps[active.index]
            duration_ns = step.duration * 1_000_000
            elapsed = now_ns - active.started_ns
            if elapsed < duration_ns:
                self._write(step.sample(active.prior, max(0, elapsed/duration_ns)))
                return
            active.prior = step.sample(active.prior, 1)
            active.started_ns += duration_ns
            active.index += 1
        self._write(NEUTRAL)
        if self.armed and self.active is active:
            self.active = None
            self.last_result = "completed"
