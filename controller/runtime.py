"""Worker process owns all output. UI and external client each have a lease."""
import ctypes
from ctypes import wintypes as w
from dataclasses import asdict
import multiprocessing as mp
from queue import Empty, Full
import time

from .actions import parse_action
from .backends import KeyboardMouse, Simulated
from .resident_client import ResidentXbox
from .engine import Engine, LEASE, TICK

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.SetPropW.argtypes = (w.HWND, w.LPCWSTR, w.HANDLE)
user32.SetPropW.restype = w.BOOL
user32.GetPropW.argtypes = (w.HWND, w.LPCWSTR)
user32.GetPropW.restype = w.HANDLE
user32.GetAncestor.argtypes = (w.HWND, w.UINT)
user32.GetAncestor.restype = w.HWND


class WindowTarget:
    def __init__(self, root, receiver, pid, token):
        self.root = root
        self.receiver = receiver
        self.pid = pid
        self.token = token

    def valid(self):
        import win32process

        try:
            return all(user32.GetPropW(hwnd, self.token) == 1
                       and win32process.GetWindowThreadProcessId(hwnd)[1] == self.pid
                       for hwnd in (self.root, self.receiver))
        except Exception:
            return False

    def foreground(self):
        import win32gui

        return self.valid() and win32gui.GetForegroundWindow() == self.root


def emergency():
    import win32api

    return bool(win32api.GetAsyncKeyState(0x7B) & 0x8000)


def run_worker(mode, target, commands, urgent, feedback, safety, ready, stopped, ui_beat, external,
               arm_epoch):
    parent = mp.parent_process()
    def output_allowed():
        return (safety.value == 0 and time.perf_counter() - ui_beat.value < LEASE
                and parent.is_alive() and target.foreground())

    backend = {"sim": Simulated, "keys": lambda: KeyboardMouse(target),
               "xbox": lambda: ResidentXbox(lambda: output_allowed() and not emergency(),
                                             hwnd=target.root,fixture=target.token)}[mode]()
    engine = Engine(backend, output_allowed, emergency)
    feedback.cancel_join_thread()
    block_commands = False
    display_at = 0
    notice = ""

    def publish():
        snapshot = dict(backend=backend.name, connected=backend.connected, armed=engine.armed,
                        arm_epoch=arm_epoch.value,
                        sampled_ns=time.perf_counter_ns(),
                        reason=engine.reason, active=engine.active.command.id if engine.active else None,
                        step=engine.active.index + 1 if engine.active else None,
                        last_command=engine.last_command,
                        result=engine.last_result if engine.armed else "stopped",
                        notice=notice, latency_ms=engine.latency_ms, state=asdict(engine.state))
        snapshot["state"]["buttons"] = sorted(snapshot["state"]["buttons"])
        try:
            feedback.put_nowait(snapshot)
        except Full:
            pass

    try:
        ready.set()
        while safety.value != 2 and parent.is_alive():
            now = time.perf_counter()
            healthy = now - ui_beat.value < LEASE
            if (not healthy or safety.value != 0) and not block_commands:
                engine.stop("panel_timeout" if not healthy else "manual_stop_or_client_closed")
                block_commands = True
            if healthy and safety.value == 0:
                block_commands = False
                engine.tick()
                for _ in range(8):
                    if safety.value or time.perf_counter() - ui_beat.value >= LEASE:
                        break
                    try:
                        operation, payload, ts = urgent.get_nowait()
                    except Empty:
                        try:
                            operation, payload, ts = commands.get_nowait()
                        except Empty:
                            break
                    try:
                        if operation == "arm":
                            if payload != arm_epoch.value or time.perf_counter() - ts >= LEASE:
                                raise ValueError("arm request expired")
                            engine.arm()
                            notice = ""
                        elif operation == "beat":
                            if external:
                                engine.beat(ts)
                        elif operation == "action":
                            engine.submit(parse_action(payload), ts)
                            notice = ""
                    except ValueError as error:
                        notice = str(error)
                if not external:
                    engine.beat(ui_beat.value)
            if now >= display_at:
                publish()
                display_at = now + .04
            time.sleep(TICK)
    except Exception as error:
        notice = f"{type(error).__name__}: {error}"
        engine.stop("worker_error")
        publish()
        # Give the queue feeder a short opportunity to deliver the final snapshot.
        time.sleep(.05)
    finally:
        engine.stop("shutdown")
        stopped.set()
