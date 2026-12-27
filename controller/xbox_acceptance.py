"""Live Xbox 360 acceptance against a separate process polling XInput."""
import argparse
from collections import Counter
import json
import math
import multiprocessing as mp
import os
from queue import Empty, Queue
import statistics
import subprocess
import sys
import threading
import time
import tkinter as tk
import uuid

from .actions import NEUTRAL, parse_action
from .backends import Xbox, XBOX_MASKS
from .engine import Engine
from .runtime import WindowTarget, emergency, run_worker, user32

AXES = ("buttons", "lt", "rt", "lx", "ly", "rx", "ry")
ZERO = (0,) * len(AXES)


def emit(**record):
    print(json.dumps(record), flush=True)


class Reader:
    def __init__(self):
        self.queue = Queue()
        self.slot = None
        self.process = subprocess.Popen(
            [sys.executable, "-m", "controller.xinput_reader", "--seconds", "115"],
            stdout=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        with self.process.stdout as stream:
            for line in stream:
                self.queue.put(json.loads(line))

    def next(self, timeout):
        try:
            return self.queue.get(timeout=timeout)
        except Empty:
            if self.process.poll() is not None:
                raise RuntimeError("XInput reader exited")
            return None

    def expect(self, predicate, timeout=1):
        deadline = time.perf_counter() + timeout
        while time.perf_counter() < deadline:
            packet = self.next(max(0, min(.025, deadline-time.perf_counter())))
            if packet and predicate(packet):
                return packet
        raise AssertionError("XInput state was not observed before the deadline")

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
        self.process.wait(timeout=3)


def values(packet):
    return tuple(packet[k] for k in AXES)


class AuditedXbox(Xbox):
    def __init__(self, reader, output_allowed):
        super().__init__(output_allowed)
        self.reader = reader
        self.cleanup = None

    def close(self):
        if not self.connected:
            return
        cleanup = {"neutral_observed": False, "detached": False}
        slot = self.reader.slot
        started = time.perf_counter_ns()
        super().close()
        if slot is not None:
            def watch(packet):
                if packet["slot"] != slot or packet["read_ns"] < started:
                    return False
                if not packet["code"] and values(packet) == ZERO:
                    cleanup.update(neutral_observed=True, neutral_read_ns=packet["read_ns"])
                return packet["code"] == 1167

            packet = self.reader.expect(watch, timeout=3)
            cleanup.update(detached=True, detached_read_ns=packet["read_ns"])
            self.reader.slot = None
        self.cleanup = cleanup


class Harness:
    def __init__(self, root, reader):
        self.root, self.reader = root, reader
        self.label = tk.StringVar(value="专用测试窗口 · 请保持前台")
        tk.Label(root, textvariable=self.label, padx=28, pady=38).pack()
        root.title("Detroit AI | 实体 XInput 验收")
        root.update()
        self.closed = False
        root.protocol("WM_DELETE_WINDOW", self.cancel)
        receiver = root.winfo_id()
        hwnd = user32.GetAncestor(receiver, 2)
        token = "DetroitAIAccept_" + uuid.uuid4().hex
        for handle in set((hwnd, receiver)):
            if not user32.SetPropW(handle, token, 1):
                raise RuntimeError("could not identify test window")
        self.target = WindowTarget(hwnd, receiver, os.getpid(), token)
        self.backend = AuditedXbox(reader, lambda: self.target.foreground() and not emergency())
        self.engine = Engine(self.backend, self.target.foreground, emergency)
        self.counter = 0

    def cancel(self):
        self.closed = True
        self.engine.stop("window_closed")

    def enable(self, diagnostic=False):
        self.root.focus_force()
        deadline = time.perf_counter()+30
        while not self.target.foreground() and time.perf_counter() < deadline:
            self.root.update()
            time.sleep(.005)
        self.backend.cleanup = None
        self.engine.arm()
        packet = self.reader.expect(lambda p: not p["code"], timeout=.25)
        self.reader.slot = packet["slot"]
        neutral = values(packet) == ZERO
        if not neutral:
            emit(event="attach_transient", packet=packet)
            if not diagnostic:
                deadline = time.perf_counter() + .8
                while time.perf_counter() < deadline:
                    self.cycle()
                    if not self.engine.armed:
                        raise AssertionError(self.engine.reason)
                    self.backend.write(NEUTRAL)
                    observed = self.reader.next(.008)
                    if observed and observed["slot"] == self.reader.slot and not observed["code"] and (
                        values(observed) == ZERO
                    ):
                        neutral = True
                        break
                else:
                    raise AssertionError("repeated neutral writes did not clear the initial XInput state")
        self.engine.beat(time.perf_counter())
        emit(event="device_attached", slot=packet["slot"], neutral=neutral)

    def command(self, steps, ttl=2000):
        self.counter += 1
        wall = time.time_ns()//1_000_000
        received_ns = time.perf_counter_ns()
        self.engine.submit(parse_action(dict(type="action", id=f"xinput-{self.counter}",
                                             issued_ms=wall, expires_ms=wall+ttl, steps=steps)),
                           received_ns / 1_000_000_000)
        return received_ns

    def cycle(self, heartbeat=True):
        self.root.update()
        if self.closed:
            raise RuntimeError("test window closed")
        self.engine.tick()
        if heartbeat:
            self.engine.beat(time.perf_counter())
        time.sleep(.002)

    def drive(self, heartbeat=True, timeout=4):
        deadline = time.perf_counter()+timeout
        packets = []
        while self.engine.active and time.perf_counter() < deadline:
            self.cycle(heartbeat)
            while (packet := self.reader.next(0)) is not None:
                packets.append(packet)
            # A zero-wait dequeue does not wait for the final neutral packet.
        if self.engine.active:
            raise AssertionError("active action did not finish")
        return packets

    def normal(self, steps, ttl=2500):
        start = self.command(steps, ttl=ttl)
        slot = self.reader.slot
        packets = self.drive()
        assert self.engine.armed and self.engine.last_result == "completed", self.engine.reason
        live_packets = [p for p in packets if p["slot"] == slot and not p["code"] and p["read_ns"] >= start]
        if not live_packets or values(live_packets[-1]) != ZERO:
            live_packets.append(self.reader.expect(lambda p: p["slot"] == slot and not p["code"]
                                                  and p["read_ns"] >= start and values(p) == ZERO,
                                                  timeout=.1))
        return start, live_packets

    def validate(self):
        coverage = {}
        cases = [(name, {"buttons": [name]}, (mask, 0, 0, 0, 0, 0, 0))
                 for name, mask in XBOX_MASKS.items()]
        cases += [
            ("combo", {"buttons": ["A", "B", "X", "Y", "LB", "RB", "UP", "LEFT",
                                  "START", "BACK", "LS", "RS"]},
             (0xF3F5, 0, 0, 0, 0, 0, 0)),
            ("triggers", {"lt": .5, "rt": 1}, (0, 128, 255, 0, 0, 0, 0)),
            ("triggers_reversed", {"lt": 1, "rt": .25}, (0, 255, 64, 0, 0, 0, 0)),
            ("sticks_asymmetric", {"left": {"angle": 180, "strength": 1},
                                   "right": {"angle": 90, "strength": .5}},
             (0, 0, 0, -32768, 0, 0, 16384)),
            ("sticks_diagonal", {"left": {"angle": 45, "strength": .6},
                                 "right": {"angle": 270, "strength": 1}},
             (0, 0, 0, 13902, 13902, 0, -32768)),
        ]
        for name, state, expected in cases:
            _, packets = self.normal([hold(30, **state)])
            seen = [values(p) for p in packets]
            assert expected in seen and seen[-1] == ZERO, (name, expected, seen)
            coverage[name] = "verified"
        emit(event="control_coverage", cases=coverage)
        _, walking = self.normal([
            {"op": "move", "ms": 120, "state": {"left": {"angle": 90, "strength": .8}}},
            hold(120, left={"angle": 90, "strength": .8}, buttons=["LB"]),
            {"op": "move", "ms": 120, "state": {}},
        ])
        assert any(values(p) == (256, 0, 0, 0, 26214, 0, 0) for p in walking), walking
        assert len({p["ly"] for p in walking}) > 12
        _, camera = self.normal([{"op": "spin", "ms": 440, "side": "right",
                                  "angle": 0, "sweep": 360, "strength": .7}])
        assert all(any(x*p["rx"] > 7000 and y*p["ry"] > 7000 for p in camera)
                   for x, y in ((1, 1), (1, -1), (-1, 1), (-1, -1)))
        for start in range(4):
            _, taps = self.normal([{"op": "tap", "ms": 22, "gap_ms": 24, "count": 25,
                                   "state": {"buttons": ["X"]}}])
            masks = [p["buttons"] for p in taps]
            assert masks == [0x4000, 0]*25, (start, Counter(masks))
        emit(event="sequences", walking_frames=len(walking), camera_frames=len(camera),
             stable_interactions=100, missing_interactions=0)

    def latency(self):
        delays = []
        for _ in range(100):
            before, packets = self.normal([hold(16, buttons=["A"])])
            first = next(p for p in packets if p["buttons"] == 0x1000)
            delays.append((first["read_ns"] - before)/1_000_000)
        ordered = sorted(delays)
        emit(event="latency", n=len(delays), average_ms=statistics.mean(delays),
             p95_ms=ordered[math.ceil(len(delays)*.95)-1], maximum_ms=max(delays),
             raw_ms=delays, boundary="local Engine.submit receipt to separate XInput read")

    def stop_case(self, reason):
        self.label.set(f"停止测试 · {reason}")
        duration, ttl = 1500, 2000
        if reason == "action_timeout":
            ttl = 170
        demo = dict(buttons=["A", "LB"], left={"angle": 0, "strength": 1},
                    right={"angle": 270, "strength": 1}, lt=.5, rt=1)
        start = self.command([hold(duration, **demo)], ttl=ttl)
        initial = self.reader.expect(lambda p: not p["code"] and p["read_ns"] >= start
                                     and values(p) == (0x1100, 128, 255, 32767, 0, 0, -32768))
        assert initial["slot"] == self.reader.slot
        other = None
        if reason == "focus_lost":
            other = tk.Toplevel(self.root)
            other.title("Detroit AI | 专用失焦测试夹具")
            other.update()
            other.focus_force()
        try:
            if reason == "worker_error":
                try:
                    raise RuntimeError("injected driver-owner exception")
                except RuntimeError:
                    self.engine.stop("worker_error")
            else:
                self.drive(heartbeat=reason != "communication_timeout", timeout=5)
        finally:
            if other is not None:
                other.destroy()
        assert self.engine.reason == reason and not self.engine.armed, self.engine.reason
        assert self.backend.cleanup and all(self.backend.cleanup[k] for k in ("neutral_observed", "detached")), (
            reason, self.backend.cleanup)
        try:
            self.command([hold(20, buttons=["B"])])
        except ValueError as error:
            assert "locked" in str(error), str(error)
        else:
            raise AssertionError("stopped test accepted a new action")
        emit(event="safe_stop", reason=reason, **self.backend.cleanup)

    def interactive_f12(self):
        self.label.set("实体 F12 验收 · 请保持窗口前台")
        emit(event="awaiting_f12", seconds=30)
        deadline = time.perf_counter() + 30
        # Each bounded command drives a visibly non-neutral device between finite runs.
        while time.perf_counter() < deadline and self.engine.armed:
            starts = self.command([hold(900, buttons=["A", "LB"], lt=.5, rt=1,
                                        left={"angle": 0, "strength": .8},
                                        right={"angle": 90, "strength": .7})], ttl=1300)
            self.reader.expect(lambda p: not p["code"] and p["read_ns"] >= starts and p["buttons"] == 0x1100)
            self.drive(timeout=2)
        if self.engine.armed:
            self.engine.stop("manual_window_expired")
        assert self.engine.reason == "F12", self.engine.reason
        assert self.backend.cleanup and self.backend.cleanup["detached"]
        emit(event="safe_stop", reason="F12", **self.backend.cleanup)

    def wait_to_start_f12(self):
        chosen = False

        def select():
            nonlocal chosen
            chosen = True

        button = tk.Button(self.root, text="开始 F12 验收", command=select)
        button.pack(pady=(0, 18))
        self.label.set("点击下方按钮才会开始。开始后请留在窗口内按 F12。")
        emit(event="awaiting_f12_button", seconds=75)
        deadline = time.perf_counter() + 75
        while not chosen and not self.closed and time.perf_counter() < deadline:
            self.root.update()
            time.sleep(.01)
        if not chosen:
            raise RuntimeError("F12 acceptance was not manually started")
        button.destroy()

    def hard_exit(self):
        """Terminate only the dedicated output worker while its real device is active."""
        self.label.set("专用工作进程异常退出测试")
        self.root.focus_force()
        deadline = time.perf_counter() + 30
        while not self.target.foreground() and time.perf_counter() < deadline:
            self.cycle()
        assert self.target.foreground() and not self.closed
        ctx = mp.get_context("spawn")
        queues = [ctx.Queue(8), ctx.Queue(8), ctx.Queue(2)]
        commands, urgent, feedback = queues
        safety, epoch = ctx.RawValue("i", 0), ctx.RawValue("i", 1)
        ui_beat = ctx.RawValue("d", time.perf_counter())
        ready, stopped = ctx.Event(), ctx.Event()
        worker = ctx.Process(target=run_worker, args=(
            "xbox", self.target, commands, urgent, feedback, safety, ready, stopped,
            ui_beat, False, epoch), daemon=True)
        worker.start()

        def pump():
            self.root.update()
            assert self.target.foreground() and not self.closed and worker.is_alive()
            ui_beat.value = time.perf_counter()

        try:
            deadline = time.perf_counter()+5
            while not ready.is_set() and time.perf_counter() < deadline:
                pump()
                time.sleep(.005)
            assert ready.is_set()
            commands.put(("arm", 1, time.perf_counter()))
            deadline = time.perf_counter()+4
            connected_slot = None
            sent = False
            while time.perf_counter() < deadline:
                pump()
                packet = self.reader.next(.006)
                if packet and not packet["code"]:
                    connected_slot = packet["slot"]
                    if not sent and values(packet) == ZERO:
                        now = time.time_ns() // 1_000_000
                        commands.put(("action", dict(
                            type="action", id="hard-exit", issued_ms=now, expires_ms=now+3000,
                            steps=[hold(2000, buttons=["A"], lt=1,
                                        left={"angle": 0, "strength": .8})]), time.perf_counter()))
                        sent = True
                    elif sent and packet["buttons"] == 0x1000 and packet["lt"] == 255 and packet["lx"] > 0:
                        break
            else:
                raise AssertionError("production worker did not produce the active XInput report")
            assert connected_slot is not None
            started = time.perf_counter_ns()
            worker.terminate()
            worker.join(timeout=3)
            assert not worker.is_alive() and not stopped.is_set()
            detached = self.reader.expect(lambda p: p["slot"] == connected_slot
                                          and p["code"] == 1167 and p["read_ns"] >= started, timeout=3)
            emit(event="hard_exit", detached=True,
                 disconnect_observed_ms=(detached["read_ns"]-started)/1_000_000,
                 neutral_before_exit="not asserted: process was forcibly terminated")
        finally:
            safety.value = 2
            if worker.is_alive():
                worker.join(timeout=2)
            if worker.is_alive():
                worker.terminate()
                worker.join(timeout=2)
            for channel in queues:
                channel.cancel_join_thread()
                channel.close()


def hold(ms, **controls):
    return {"op": "hold", "ms": ms, "state": controls}


def main():
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--f12", action="store_true", help="wait for a physical F12 press")
    modes.add_argument("--diagnose", action="store_true", help="record raw packets without asserting their values")
    modes.add_argument("--hard-exit", action="store_true", help="check disconnection when output worker is terminated")
    modes.add_argument("--stops", action="store_true", help="run the automated stop cases only")
    args = parser.parse_args()
    reader = Reader()
    root = None
    test = None
    try:
        baseline = [reader.expect(lambda p: True) for _ in range(4)]
        if {p["slot"] for p in baseline} != set(range(4)) or any(p["code"] != 1167 for p in baseline):
            raise RuntimeError("isolated acceptance requires all four XInput slots vacant")
        root = tk.Tk()
        test = Harness(root, reader)
        if args.hard_exit:
            test.hard_exit()
            emit(event="acceptance", passed=True)
            return
        if args.f12:
            test.wait_to_start_f12()
        test.enable(diagnostic=args.diagnose)
        if args.diagnose:
            for step in (
                hold(80, buttons=["A"]),
                hold(80, lt=.5, rt=1, left={"angle": 0, "strength": 1}, right={"angle": 90, "strength": 1}),
                hold(80, left={"angle": 180, "strength": 1}, right={"angle": 270, "strength": 1}),
                hold(80, left={"angle": 45, "strength": .6}),
            ):
                test.command([step])
                packets = test.drive()
                emit(event="raw", requested=step["state"], packets=packets)
            test.engine.stop("diagnostic_end")
            emit(event="diagnostic_end", **test.backend.cleanup)
            return
        elif args.f12:
            test.interactive_f12()
        else:
            if not args.stops:
                test.validate()
                test.latency()
            for i, reason in enumerate(("focus_lost", "communication_timeout", "action_timeout", "worker_error")):
                if i:
                    test.enable()
                test.stop_case(reason)
            test.enable()
            test.stop_case("worker_error")
            emit(event="recovered_by_explicit_enable", passed=True)
        emit(event="acceptance", passed=True)
    finally:
        try:
            if test is not None:
                test.engine.stop("shutdown")
        finally:
            reader.close()
            if root is not None:
                root.destroy()


if __name__ == "__main__":
    main()
