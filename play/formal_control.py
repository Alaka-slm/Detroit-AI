"""Persistent controller lease for a verified foreground HWND."""
import ctypes
import threading
import time

from controller.actions import Command, Step, State, NEUTRAL
from controller.backends import xbox_values
from controller.resident_client import ResidentXbox
from controller.engine import Engine
from controller.xinput_reader import Packet, Gamepad
from play.formal_policy import Feedback
from play.formal_policy import Kind

AXES = tuple(name for name,_ in Gamepad._fields_)


class ForegroundXbox(ResidentXbox):
    def write(self, value):
        if value != NEUTRAL and not self.output_allowed():
            raise RuntimeError('output interlock')
        super().write(value)


class Controller:
    def __init__(self, source, emergency, latch, cancelled=lambda:False, *, gated=False):
        self.source = source
        self.emergency = emergency
        self.latch = latch
        self.cancelled = cancelled
        self.lock = threading.RLock()
        self.halt = threading.Event()
        self.gated = gated
        self.enabled = not gated
        self.focus_epoch = 0
        self.attaching = False
        self.backend = ForegroundXbox(self.backend_allowed,hwnd=getattr(source,'hwnd',None))
        self.engine = Engine(self.backend, self.alive if gated else self.foreground, self.emergency_latched,
                             keep_on_action_timeout=True)
        getter = ctypes.WinDLL('xinput1_4').XInputGetState
        getter.argtypes = [ctypes.c_uint32,ctypes.POINTER(Packet)]
        getter.restype = ctypes.c_uint32
        self.get_state = getter

    def read(self, slot):
        packet = Packet()
        code = self.get_state(slot, ctypes.byref(packet))
        return code, tuple(getattr(packet.pad,k) for k in AXES)

    def alive(self):
        return (not self.cancelled() and self.source.valid() and not self.source.closed.is_set())

    def foreground(self):
        return self.alive() and self.source.focused()

    def visible(self):
        f = self.source.latest
        return f is not None and time.perf_counter()-f.start<.20 and self.foreground()

    def valid(self):
        return self.enabled and self.visible() and not self.emergency_latched()

    def backend_allowed(self):
        return (self.visible() and not self.emergency_latched()) if self.attaching else self.valid()

    def lock_output(self):
        with self.lock:
            was_enabled=self.enabled
            self.enabled = False
            self.engine.cancel()
            if was_enabled:
                if getattr(self.backend,'resident',False):
                    self.backend.release()
                self.focus_epoch += 1

    def enable_output(self, epoch):
        with self.lock:
            if not self.gated or epoch != self.focus_epoch or not self.visible() or self.stopped() or self.emergency_latched():
                return False
            if getattr(self.backend,'resident',False):
                self.backend.acquire()
            self.enabled = True
            return True

    def emergency_latched(self):
        if self.emergency():
            self.latch.touch()
            return True
        return self.latch.exists()

    def __enter__(self):
        ready = self.backend_allowed
        self.attaching = self.gated
        resident = getattr(self.backend,'resident',False)
        if not ready() or (not resident and any(self.read(i)[0]!=1167 for i in range(4))):
            self.attaching = False
            raise RuntimeError('foreground, emergency latch or occupied XInput slot')
        try:
            self.engine.arm()
            deadline = time.perf_counter() + .25
            while True:
                candidates = (self.backend.slot,) if resident else range(4)
                slots = [i for i in candidates if self.read(i)==(0,xbox_values(NEUTRAL))]
                if slots or time.perf_counter()>=deadline or not ready():
                    break
                self.engine.tick()
                self.engine.beat(time.perf_counter())
                time.sleep(.005)
            if len(slots)!=1 or not self.engine.armed or not ready():
                raise RuntimeError(f'cannot identify neutral Xbox slot: {[self.read(i) for i in range(4)]}')
            self.slot = slots[0]
            self.worker = threading.Thread(target=self.watch, daemon=True)
            self.worker.start()
            return self
        except BaseException:
            self.engine.stop('startup_failure')
            raise
        finally:
            self.attaching = False

    def watch(self):
        next_slot_check = 0.
        try:
            while not self.halt.wait(.005):
                with self.lock:
                    if not self.engine.armed:
                        return
                    if self.gated and self.enabled and not self.foreground():
                        self.lock_output()
                    elif self.engine.active and not self.visible():
                        # A stale frame revokes movement immediately. A verified,
                        # focused window may legitimately sit without frame updates.
                        self.engine.cancel()
                    self.engine.tick()
                    if self.engine.armed:
                        now = time.perf_counter()
                        self.engine.beat(now)
                        if now >= next_slot_check:
                            next_slot_check = now + .05
                            if self.read(self.slot)[0] != 0:
                                self.engine.stop('device_lost')
        except Exception:
            with self.lock:
                if self.engine.armed:
                    self.engine.stop('device_watch_failed')
            raise
        finally:
            with self.lock:
                if self.engine.armed:
                    self.engine.stop('watch_ended')

    def neutral(self):
        with self.lock:
            self.engine.cancel()

    def stopped(self):
        with self.lock:
            return not self.engine.armed

    def pause_game(self, policy, observation, *, calibrated, still_allowed):
        """Issue START only when both the feature and this scene are verified."""
        from play.formal_policy import Kind
        return policy.request(
            neutral=self.neutral,
            send_start=lambda: self.send('pause',State(buttons=frozenset({'START'})),
                                          Kind.PAUSE,'play',observation,still_allowed),
            foreground=self.valid(), f12=self.emergency(), verified=calibrated,
            allowed=still_allowed(), frame=observation.number, now=time.perf_counter())

    def send(self, action_id, state, kind, scene, frame, permitted, ms=110):
        """Issue once and sample Windows feedback. The caller owns visual confirmation."""
        longer_stick_pulse = (kind==Kind.MOVEMENT and ms in (300,600,1800,3200)
                              and not state.buttons and not state.lt and not state.rt
                              and (any(state.left) ^ any(state.right))
                              and all(-1<=axis<=1 for axis in (*state.left,*state.right)))
        menu_hold = (kind==Kind.CONFIRM and scene=='main' and ms==1400
                     and state.buttons==frozenset({'A'}) and not any((*state.left,*state.right,state.lt,state.rt)))
        prompted_hold = (scene in ('explore','mechanical','dialogue') and
                         kind in (Kind.INTERACT,Kind.CHOICE,Kind.QTE) and ms in (1250,2200)
                         and not state.buttons.intersection({'START','BACK'}))
        if not 40<=ms<=150 and not longer_stick_pulse and not menu_hold and not prompted_hold:
            raise ValueError('invalid pulse duration')
        return self._send(action_id,state,kind,scene,frame,permitted,ms)

    def steer(self, ident, previous, value, frame, deadline):
        """One fresh visual sample buys at most 145 ms of stick output."""
        with self.lock:
            now=time.perf_counter()
            ms=min(145,int((deadline-now)*1000))
            if (ms<20 or not self.valid() or now-frame.start>.115 or not ident.startswith('nav-')
                    or value.buttons or value.lt or value.rt or frame.full_size!=(1920,1080)
                    or any(not -1<=x<=1 for x in (*value.left,*value.right))):
                return False
            stamp=self.engine.wall_ms()
            command=Command(ident,'normal',stamp,stamp+ms,(Step(ms,value),))
            self.engine.submit(command,now,renew=previous)
        expected=xbox_values(value)
        while self.valid() and time.perf_counter()-now<ms/1000:
            if self.read(self.slot)==(0,expected):
                return True
            if time.perf_counter()-now>=.012:
                break
            time.sleep(.002)
        return False

    def can_recover_stick(self, ident, epoch):
        """A neutral, expired lease may restart only under its original authority."""
        with self.lock:
            return (self.valid() and self.engine.armed and self.focus_epoch==epoch
                    and self.engine.active is None and self.engine.state==NEUTRAL
                    and self.engine.last_command==ident
                    and self.engine.last_result in ('action_timeout','completed')
                    and self.read(self.slot)==(0,xbox_values(NEUTRAL)))

    def calibration_pulse(self, action_id, state, frame, permitted, ms):
        if ms not in (300,600,1000) or state.buttons or state.lt or state.rt:
            raise ValueError('calibration accepts stick input only')
        if not (any(state.left) ^ any(state.right)) or any(
                not -1 <= axis <= 1 for axis in (*state.left,*state.right)):
            raise ValueError('calibration requires exactly one valid stick')
        return self._send(action_id,state,Kind.MOVEMENT,'calibration',frame,permitted,ms)

    def _send(self, action_id, state, kind, scene, frame, permitted, ms):
        with self.lock:
            now = time.perf_counter()
            if not self.valid() or not permitted() or now-frame.start>.10:
                raise RuntimeError('stale or unauthorized action')
            stamp = self.engine.wall_ms()
            report = Feedback(action_id,kind,scene,frame.number,now)
            priority = 'qte' if kind == Kind.QTE else 'normal'
            self.engine.submit(Command(action_id,priority,stamp,stamp+max(240,ms+90),(Step(ms,state),)),now)
            report.issued = True
        try:
            expected = xbox_values(state)
            end = now + ms/1000
            while self.valid() and time.perf_counter()<end:
                if self.read(self.slot)==(0,expected):
                    report.xinput_read=True
                    break
                time.sleep(.003)
        except BaseException:
            self.neutral()
            raise
        return report

    def __exit__(self,*_):
        self.halt.set()
        self.worker.join()
        with self.lock:
            if self.engine.armed:
                self.engine.stop('closed')
