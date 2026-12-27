"""Persistent controller lease for a verified foreground HWND."""
import ctypes
import threading
import time

from controller.actions import Command, Step, State, NEUTRAL
from controller.backends import Xbox, xbox_values
from controller.engine import Engine
from controller.xinput_reader import Packet, Gamepad
from play.formal_policy import Feedback

AXES = tuple(name for name,_ in Gamepad._fields_)


class ForegroundXbox(Xbox):
    def write(self, value):
        if value != NEUTRAL and not self.output_allowed():
            raise RuntimeError('output interlock')
        super().write(value)


class Controller:
    def __init__(self, source, emergency, latch):
        self.source = source
        self.emergency = emergency
        self.latch = latch
        self.lock = threading.RLock()
        self.halt = threading.Event()
        self.backend = ForegroundXbox(self.valid)
        self.engine = Engine(self.backend, self.visible, lambda: emergency() or latch.exists())
        getter = ctypes.WinDLL('xinput1_4').XInputGetState
        getter.argtypes = [ctypes.c_uint32,ctypes.POINTER(Packet)]
        getter.restype = ctypes.c_uint32
        self.get_state = getter

    def read(self, slot):
        packet = Packet()
        code = self.get_state(slot, ctypes.byref(packet))
        return code, tuple(getattr(packet.pad,k) for k in AXES)

    def visible(self):
        f = self.source.latest
        return (f is not None and time.perf_counter()-f.start<.20 and
                self.source.valid() and self.source.focused() and not self.source.closed.is_set())

    def valid(self):
        return self.visible() and not self.emergency() and not self.latch.exists()

    def __enter__(self):
        if not self.valid() or any(self.read(i)[0]!=1167 for i in range(4)):
            raise RuntimeError('foreground, emergency latch or occupied XInput slot')
        try:
            self.engine.arm()
            slots = [i for i in range(4) if self.read(i)==(0,xbox_values(NEUTRAL))]
            if len(slots)!=1:
                raise RuntimeError('cannot identify neutral Xbox slot')
            self.slot = slots[0]
            self.worker = threading.Thread(target=self.watch, daemon=True)
            self.worker.start()
            return self
        except BaseException:
            self.engine.stop('startup_failure')
            raise

    def watch(self):
        try:
            while not self.halt.wait(.005):
                with self.lock:
                    if self.emergency():
                        self.latch.touch()
                    if not self.engine.armed:
                        return
                    self.engine.tick()
                    if self.engine.armed:
                        self.engine.beat(self.source.latest.start)
        finally:
            with self.lock:
                if self.engine.armed:
                    self.engine.stop('watch_ended')

    def neutral(self):
        with self.lock:
            self.engine.cancel()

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
        if not 40<=ms<=150:
            raise ValueError('invalid pulse duration')
        with self.lock:
            now = time.perf_counter()
            if not self.valid() or not permitted() or now-frame.start>.10:
                raise RuntimeError('stale or unauthorized action')
            stamp = self.engine.wall_ms()
            report = Feedback(action_id,kind,scene,frame.number,now)
            self.engine.submit(Command(action_id,'normal',stamp,stamp+240,(Step(ms,state),)),now)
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
