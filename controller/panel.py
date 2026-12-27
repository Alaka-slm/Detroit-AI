"""Dedicated Tk test window and optional local stdin/stdout JSON Lines bridge."""
import argparse
import json
import math
import multiprocessing as mp
import os
from queue import Empty, Full, Queue
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk
import uuid

from .actions import MAX_MESSAGE, decode, fields, integer
from .runtime import WindowTarget, run_worker, user32

DEMO = [
    {"op": "hold", "ms": 450, "state": {"buttons": ["A", "LB"], "lt": .5}},
    {"op": "move", "ms": 650, "state": {"left": {"angle": 55, "strength": .8}}},
    {"op": "spin", "ms": 1100, "side": "right", "angle": 0, "sweep": 360, "strength": .85},
    {"op": "tap", "ms": 80, "gap_ms": 85, "count": 4, "state": {"buttons": ["X"]}},
    {"op": "hold", "ms": 350, "state": {"rt": 1, "buttons": ["UP", "Y"]}},
]


def stdin_reader(incoming, urgent, gone, source):
    try:
        while True:
            line = source.readline(MAX_MESSAGE + 1)
            if not line:
                return
            when = time.perf_counter()
            try:
                obj = decode(line)
                typ = obj.get("type")
                if typ == "heartbeat":
                    fields(obj, ("type", "sent_ms"), ("sent_ms",))
                    sent = integer(obj["sent_ms"], 1, 2**53-1)
                    if not 0 <= time.time_ns()//1_000_000 - sent <= 200:
                        raise ValueError("heartbeat is stale or from the future")
                    incoming.put_nowait(("beat", None, when))
                elif typ == "action":
                    lane = urgent if obj.get("priority") == "qte" else incoming
                    lane.put_nowait(("action", obj, when))
                elif typ == "stop":
                    fields(obj, ("type",))
                    urgent.put_nowait(("stop", None, when))
                else:
                    raise ValueError("expected action, heartbeat or stop")
            except (ValueError, RecursionError, Full):
                return  # Invalid or flooded channel fails closed.
    finally:
        gone.set()


class Panel:
    def __init__(self, root, args):
        self.root = root
        self.args = args
        self.closing = False
        self.snapshot = {}
        self.pending_arm = False
        self.stopping = False
        self.demo_sent = False
        self.events = 0
        self.demo_active_seen = False
        self.smoke_pass = False
        self.freeze_beat = False
        self.focus_fixture = None
        self.incoming = Queue(24)
        self.incoming_urgent = Queue(8)
        self.gone = threading.Event()
        context = mp.get_context("spawn")
        self.commands = context.Queue(24)
        self.urgent = context.Queue(8)
        self.feedback = context.Queue(2)
        self.safety = context.RawValue("i", 0)
        self.epoch = context.RawValue("i", 0)
        self.ui_beat = context.RawValue("d", time.perf_counter())
        self.ready = context.Event()
        self.stopped = context.Event()

        root.title("Detroit AI | 控制器测试")
        root.geometry("720x540")
        root.minsize(700, 510)
        self.caption = tk.StringVar(value="正在启动安全控制进程…")
        self.detail = tk.StringVar(value="")
        ttk.Label(root, text="控制器测试", font=("Segoe UI", 19, "bold")).pack(pady=(15, 5))
        ttk.Label(root, textvariable=self.caption).pack()
        self.surface = tk.Canvas(root, width=680, height=330, bg="#172536", highlightthickness=0,
                                 takefocus=True)
        self.surface.pack(pady=10)
        for event in ("<KeyPress>", "<KeyRelease>", "<ButtonPress>", "<ButtonRelease>"):
            self.surface.bind(event, self.count_event, add="+")
        ttk.Label(root, textvariable=self.detail).pack()
        bar = ttk.Frame(root)
        bar.pack(pady=10)
        self.arm_button = ttk.Button(bar, text="手动启用", command=self.manual_arm)
        self.arm_button.pack(side="left", padx=4)
        self.demo_button = ttk.Button(bar, text="运行组合演示", command=self.demo)
        self.demo_button.pack(side="left", padx=4)
        ttk.Button(bar, text="停止 · F12", command=self.stop).pack(side="left", padx=4)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.update_idletasks()
        receiver = self.surface.winfo_id()
        hwnd = user32.GetAncestor(receiver, 2)
        token = "DetroitAI_" + uuid.uuid4().hex
        for handle in (hwnd, receiver):
            if not handle or not user32.SetPropW(handle, token, 1):
                raise ctypes_error()
        self.target = WindowTarget(hwnd, receiver, os.getpid(), token)
        self.worker = context.Process(target=run_worker, args=(
            args.mode, self.target, self.commands, self.urgent, self.feedback, self.safety, self.ready,
            self.stopped, self.ui_beat, args.jsonl, self.epoch), daemon=True)
        self.worker.start()
        if args.jsonl:
            threading.Thread(target=stdin_reader,
                             args=(self.incoming, self.incoming_urgent, self.gone, sys.stdin.buffer),
                             daemon=True).start()
        root.after(20, self.refresh)
        if args.smoke:
            root.after(150, self.smoke)
            root.after(6500, self.close)

    def count_event(self, _):
        self.events += 1

    def send(self, operation, payload=None, received=None):
        lane = self.urgent if operation == "action" and payload.get("priority") == "qte" else self.commands
        try:
            lane.put_nowait((operation, payload, time.perf_counter() if received is None else received))
            return True
        except Full:
            self.stop()
            return False

    def manual_arm(self):
        if (self.closing or self.gone.is_set() or self.pending_arm or self.stopping
                or self.snapshot.get("armed") or not self.ready.is_set()):
            return
        self.surface.focus_set()
        self.epoch.value += 1
        self.pending_arm = True
        self.safety.value = 0
        self.send("arm", self.epoch.value)

    def demo(self):
        now = time.time_ns() // 1_000_000
        if self.snapshot.get("armed") and not self.args.jsonl:
            self.send("action", dict(type="action", id="demo", issued_ms=now, expires_ms=now+4000,
                                     steps=DEMO))

    def stop(self):
        if self.safety.value == 0:
            self.epoch.value += 1
            self.safety.value = 1
            self.stopping = True
        self.pending_arm = False

    def refresh(self):
        if not self.freeze_beat:
            self.ui_beat.value = time.perf_counter()
        if self.gone.is_set():
            self.stop()
        for _ in range(8):
            try:
                operation, payload, ts = self.incoming_urgent.get_nowait()
            except Empty:
                try:
                    operation, payload, ts = self.incoming.get_nowait()
                except Empty:
                    break
            if operation == "stop":
                self.stop()
                break
            if self.safety.value == 0:
                self.send(operation, payload, ts)
        changed = False
        while True:
            try:
                self.snapshot = self.feedback.get_nowait()
                changed = True
            except Empty:
                break
        if changed and self.snapshot["arm_epoch"] == self.epoch.value:
            self.pending_arm = False
            if not self.snapshot["armed"]:
                self.stopping = False
        if self.worker.exitcode is not None:
            self.caption.set("控制进程已退出 · 安全锁")
        elif changed:
            self.draw()
            if self.args.jsonl:
                try:
                    print(json.dumps(self.snapshot), flush=True)
                except OSError:
                    self.gone.set()
                    self.stop()
        arm_allowed = (self.ready.is_set() and self.worker.is_alive() and not self.gone.is_set()
                       and not any((self.pending_arm, self.stopping, self.snapshot.get("armed"))))
        self.arm_button.configure(state="normal" if arm_allowed else "disabled")
        self.demo_button.configure(state="normal" if (
            self.snapshot.get("armed") and not self.args.jsonl and not self.stopping) else "disabled")
        if not self.closing:
            self.root.after(20, self.refresh)

    def draw(self):
        frame = self.snapshot
        state = frame["state"]
        locked = "已启用" if frame["armed"] else "安全锁"
        connection = "连接" if frame["connected"] else "断开"
        latency = frame["latency_ms"]
        delay = "—" if latency is None else f"{latency:.2f} ms"
        step = frame["step"] or "—"
        self.caption.set(f"{frame['backend']}  |  {connection}  |  {locked} · {frame['reason']}")
        action = frame["active"] or "空闲"
        notice = frame["notice"] or f"窗口键鼠消息：{self.events}"
        self.detail.set(f"动作：{action}  步骤：{step}  指令延迟：{delay}  ·  {notice}")
        cv = self.surface
        cv.delete("all")
        for x, label, axes in ((184, "左摇杆", state["left"]), (496, "右摇杆", state["right"])):
            cv.create_oval(x-62, 40, x+62, 164, outline="#678096", width=2)
            cv.create_line(x-62, 102, x+62, 102, fill="#3a5167")
            cv.create_line(x, 40, x, 164, fill="#3a5167")
            px, py = x + axes[0]*60, 102 - axes[1]*60
            cv.create_oval(px-8, py-8, px+8, py+8, fill="#58e4ae", outline="")
            cv.create_text(x, 187, text=f"{label}  {math.hypot(*axes):.0%}", fill="white")
            cv.create_text(x, 207, text=f"X {axes[0]:+.2f}  Y {axes[1]:+.2f}", fill="#adbfce")
        for x, label, val in ((60, "LT", state["lt"]), (372, "RT", state["rt"])):
            cv.create_rectangle(x, 231, x+248, 247, fill="#2a4054", outline="")
            cv.create_rectangle(x, 231, x+248*val, 247, fill="#56c2fa", outline="")
            cv.create_text(x+124, 265, text=f"{label}  {val:.0%}", fill="white")
        cv.create_text(340, 302, text="按键   " + ("  ".join(state["buttons"]) or "—"), fill="white")

    def smoke(self):
        check = self.args.smoke_check
        if not self.demo_sent:
            if not self.target.foreground():
                self.surface.focus_force()
            elif self.snapshot.get("armed"):
                self.demo_sent = True
                if check == "ttl":
                    now = time.time_ns()//1_000_000
                    self.send("action", dict(type="action", id="timeout", issued_ms=now,
                                             expires_ms=now+400, steps=[
                                                 {"op": "hold", "ms": 2000,
                                                  "state": {"buttons": ["A"], "rt": 1}},
                                             ]))
                else:
                    self.demo()
            else:
                self.manual_arm()
        elif self.snapshot.get("active") and not self.demo_active_seen:
            self.demo_active_seen = True
            if check == "focus":
                self.focus_fixture = tk.Toplevel(self.root)
                self.focus_fixture.title("Detroit AI | 失焦测试")
                self.focus_fixture.update()
                self.focus_fixture.focus_force()
            elif check == "lease":
                self.freeze_beat = True
        elif self.demo_active_seen:
            if check == "demo":
                self.smoke_pass = self.snapshot.get("result") == "completed" and (
                    self.args.mode == "sim" or self.events > 0)
            else:
                reason = {"focus": "focus_lost", "lease": "panel_timeout", "ttl": "action_timeout"}[check]
                value = self.snapshot["state"]
                self.smoke_pass = (self.snapshot["reason"] == reason and not self.snapshot["armed"]
                                   and not self.snapshot["connected"] and self.snapshot["active"] is None
                                   and not value["buttons"] and value["left"] == (0, 0)
                                   and value["right"] == (0, 0) and not value["lt"] and not value["rt"])
            if self.smoke_pass:
                self.close()
                return
        self.root.after(80, self.smoke)

    def close(self):
        self.closing = True
        self.safety.value = 2
        # Do not block the Tk loop while the worker safely disconnects.
        self.root.after(20, self.finish)
        self.close_at = time.perf_counter()

    def finish(self):
        if self.worker.is_alive() and time.perf_counter()-self.close_at < 2:
            self.root.after(20, self.finish)
            return
        if self.worker.is_alive():
            self.worker.terminate()
        self.worker.join(timeout=.5)
        for queue in (self.commands, self.urgent, self.feedback):
            queue.cancel_join_thread()
            queue.close()
        if self.args.smoke:
            print(json.dumps(dict(smoke=self.args.mode, check=self.args.smoke_check,
                                  final_reason=self.snapshot.get("reason"), passed=self.smoke_pass,
                                  key_mouse_messages=self.events, clean_exit=self.stopped.is_set())))
        self.root.destroy()


def ctypes_error():
    import ctypes

    return ctypes.WinError(ctypes.get_last_error())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("sim", "keys", "xbox"), default="sim")
    parser.add_argument("--jsonl", action="store_true")
    parser.add_argument("--smoke", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--smoke-check", choices=("demo", "focus", "lease", "ttl"), default="demo",
                        help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.smoke and (args.mode == "xbox" or args.jsonl):
        parser.error("smoke cannot arm an Xbox device or external control")
    root = tk.Tk()
    panel = Panel(root, args)
    try:
        root.mainloop()
    finally:
        panel.safety.value = 2
        panel.worker.join(timeout=2)
    if args.smoke and not (panel.smoke_pass and panel.stopped.is_set()):
        sys.exit(1)


if __name__ == "__main__":
    mp.freeze_support()
    main()
