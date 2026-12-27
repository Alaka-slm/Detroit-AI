"""Windows-only diagnostics. Capture and input are bound to windows owned by this process."""
import argparse
import ctypes
import json
import math
from pathlib import Path
import statistics
import time
import uuid

import numpy as np
import psutil
import pythoncom
import win32api
import win32con as c
import win32gui as gui
import win32ui

user = ctypes.windll.user32
user.PrintWindow.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint)
user.SetProcessDpiAwarenessContext.argtypes = (ctypes.c_void_p,)
COLORS = ((220, 36, 70), (53, 195, 85), (15, 95, 231), (240, 211, 19))
SIZES = ((1280, 720), (1920, 1080))


def emit(**record):
    print(json.dumps(record), flush=True)


def monitors():
    records = []
    for handle, _, _ in win32api.EnumDisplayMonitors():
        info = win32api.GetMonitorInfo(handle)
        mode = win32api.EnumDisplaySettings(info["Device"], c.ENUM_CURRENT_SETTINGS)
        x, y = ctypes.c_uint(), ctypes.c_uint()
        result = ctypes.windll.shcore.GetDpiForMonitor(
            ctypes.c_void_p(int(handle)), 0, ctypes.byref(x), ctypes.byref(y)
        )
        records.append(dict(device=info["Device"], bounds=info["Monitor"], work=info["Work"],
                            primary=bool(info["Flags"] & 1),
                            pixels=[mode.PelsWidth, mode.PelsHeight], hz=mode.DisplayFrequency,
                            scale_percent=x.value * 100 / 96 if result == 0 else None))
    slots = []
    get_state = ctypes.windll.xinput1_4.XInputGetState
    get_state.argtypes = (ctypes.c_uint, ctypes.c_void_p)
    get_state.restype = ctypes.c_uint
    pythoncom.CoInitialize()
    try:
        for index in range(4):
            buffer = ctypes.create_string_buffer(16)
            slots.append(get_state(index, buffer))
    finally:
        pythoncom.CoUninitialize()
    emit(event="display_and_xinput", monitors=records, xinput_status=slots)
    return records


class Window:
    def __init__(self, width, height, x, y, borderless=False):
        self.width, self.height = width, height
        self.events = []
        self.held = set()
        self.stopped = None
        self.closed = False
        self.armed = False
        self.pattern = 0
        self.brushes = [gui.CreateSolidBrush(win32api.RGB(*rgb)) for rgb in COLORS]
        self.name = "DetroitAIProbe" + uuid.uuid4().hex
        wc = gui.WNDCLASS()
        wc.hInstance = win32api.GetModuleHandle(None)
        wc.lpszClassName = self.name
        wc.lpfnWndProc = self.message
        gui.RegisterClass(wc)
        style = c.WS_POPUP if borderless else c.WS_OVERLAPPED | c.WS_CAPTION | c.WS_SYSMENU
        self.hwnd = gui.CreateWindow(self.name, "Detroit AI — dedicated test window",
                                     style, x, y, width, height, 0, 0, wc.hInstance, None)
        gui.ShowWindow(self.hwnd, c.SW_SHOWNOACTIVATE if borderless else c.SW_SHOWNORMAL)
        gui.UpdateWindow(self.hwnd)

    def paint(self, dc):
        w, h = self.width, self.height
        rects = ((0, 0, w//2, h//2), (w//2, 0, w, h//2),
                 (0, h//2, w//2, h), (w//2, h//2, w, h))
        for index, rect in enumerate(rects):
            gui.FillRect(dc, rect, self.brushes[(index + self.pattern) % len(COLORS)])

    def message(self, hwnd, msg, wp, lp):
        if msg == c.WM_PAINT:
            dc, paint = gui.BeginPaint(hwnd)
            try:
                self.paint(dc)
            finally:
                gui.EndPaint(hwnd, paint)
            return 0
        if msg in (0x317, 0x318):  # WM_PRINT, WM_PRINTCLIENT
            self.paint(wp)
            return 0
        if msg == c.WM_ACTIVATE and wp & 0xffff == c.WA_INACTIVE and self.armed:
            self.stop("focus_lost")
        if msg in (c.WM_KEYDOWN, c.WM_KEYUP, c.WM_LBUTTONDOWN, c.WM_LBUTTONUP):
            if wp == c.VK_F12:
                return 0  # The global polling path handles F12 independently.
            self.events.append((msg, wp, lp, time.perf_counter_ns()))
            return 0
        if msg == c.WM_CLOSE:
            self.closed = True
            self.stop("window_closed")
            return 0
        return gui.DefWindowProc(hwnd, msg, wp, lp)

    def send(self, msg, wp, lp):
        # WM messages are addressed to our own window, never injected into the desktop.
        gui.SendMessage(self.hwnd, msg, wp, lp)

    def down(self, press, release, wp, lp, release_wp):
        if not self.safe():
            return False
        self.held.add((release, release_wp, lp))
        self.send(press, wp, lp)
        return True

    def release(self):
        for msg, wp, lp in tuple(self.held):
            self.send(msg, wp, lp)
            self.held.remove((msg, wp, lp))

    def stop(self, reason):
        if self.stopped is None:
            self.stopped = reason
        self.release()

    def safe(self):
        if self.stopped or self.closed:
            return False
        if win32api.GetAsyncKeyState(c.VK_F12) & 0x8000:
            self.stop("global_F12")
        elif gui.GetForegroundWindow() != self.hwnd:
            self.stop("focus_lost")
        return self.stopped is None

    def close(self):
        try:
            self.release()
        finally:
            gui.DestroyWindow(self.hwnd)
            for brush in self.brushes:
                gui.DeleteObject(brush)
            gui.UnregisterClass(self.name, win32api.GetModuleHandle(None))


def capture(window, seconds):
    w, h = window.width, window.height
    process = psutil.Process()
    root_dc = gui.GetDC(window.hwnd)
    window_dc = win32ui.CreateDCFromHandle(root_dc)
    memory_dc = window_dc.CreateCompatibleDC()
    bitmap = win32ui.CreateBitmap()
    bitmap.CreateCompatibleBitmap(window_dc, w, h)
    memory_dc.SelectObject(bitmap)
    expected = []
    for phase in range(len(COLORS)):
        pattern = np.empty((h, w, 3), dtype=np.uint8)
        for index in range(len(COLORS)):
            r, g, b = COLORS[(index + phase) % len(COLORS)]
            top, left = (index // 2) * (h // 2), (index % 2) * (w // 2)
            pattern[top:top+h//2, left:left+w//2] = (b, g, r)
        expected.append(pattern)
    timings, invalid = [], 0
    rss_peak = process.memory_info().rss
    before = process.cpu_times()
    start = time.perf_counter()
    try:
        while time.perf_counter() - start < seconds:
            gui.PumpWaitingMessages()
            if window.closed or win32api.GetAsyncKeyState(c.VK_F12) & 0x8000:
                break
            window.pattern = len(timings) % len(COLORS)
            t = time.perf_counter()
            if not user.PrintWindow(window.hwnd, memory_dc.GetSafeHdc(), 1):
                raise ctypes.WinError()
            pixels = np.frombuffer(bitmap.GetBitmapBits(True), dtype=np.uint8).reshape(h, w, 4)
            timings.append((time.perf_counter() - t) * 1000)
            invalid += not np.array_equal(pixels[:, :, :3], expected[window.pattern])
            if len(timings) % 10 == 0:
                rss_peak = max(rss_peak, process.memory_info().rss)
        rss_peak = max(rss_peak, process.memory_info().rss)
        elapsed = time.perf_counter() - start
        after = process.cpu_times()
        emit(event="capture", width=w, height=h, frames=len(timings), invalid_frames=invalid,
             status="complete" if elapsed >= seconds else "interrupted",
             average_fps=round(len(timings)/elapsed, 2),
             p95_ms=round(sorted(timings)[math.ceil(.95*len(timings))-1], 3) if timings else None,
             cpu_percent_one_core=round(100*(after.user+after.system-before.user-before.system)/elapsed, 2),
             sampled_peak_rss_mib=round(rss_peak/2**20, 2))
    finally:
        memory_dc.DeleteDC()
        gui.DeleteObject(bitmap.GetHandle())
        gui.ReleaseDC(window.hwnd, root_dc)


def input_probe(window, mode):
    emit(event="awaiting_focus", mode=mode)
    deadline = time.monotonic() + 15
    while gui.GetForegroundWindow() != window.hwnd and time.monotonic() < deadline:
        gui.PumpWaitingMessages()
        if window.closed or win32api.GetAsyncKeyState(c.VK_F12) & 0x8000:
            window.stop("closed_or_F12_before_arm")
            break
        time.sleep(.005)
    if not window.safe():
        emit(event="input_skipped", reason=window.stopped)
        return
    window.armed = True
    try:
        timings = {"keyboard": [], "mouse": []}
        for _ in range(20):
            for label, press, release, wp, lp in (
                ("keyboard", c.WM_KEYDOWN, c.WM_KEYUP, ord("A"), 1),
                ("mouse", c.WM_LBUTTONDOWN, c.WM_LBUTTONUP, c.MK_LBUTTON, 10 | (10 << 16)),
            ):
                start = time.perf_counter_ns()
                if not window.down(press, release, wp, lp, wp if label == "keyboard" else 0):
                    emit(event="input_interrupted", reason=window.stopped)
                    return
                msg, _, _, received = window.events[-1]
                if msg != press:
                    raise RuntimeError("test window did not acknowledge input")
                window.release()
                if window.events[-1][0] != release:
                    raise RuntimeError("test window did not acknowledge release")
                timings[label].append((received-start)/1e6)
        emit(event="input_latency", samples_per_type=20,
             median_ms={k: round(statistics.median(v), 4) for k, v in timings.items()})
        if not window.down(c.WM_KEYDOWN, c.WM_KEYUP, ord("A"), 1, ord("A")):
            emit(event="input_interrupted", reason=window.stopped)
            return
        if mode == "exception":
            raise RuntimeError("injected test exception")
        if mode == "focus":
            x, y, _, _ = gui.GetWindowRect(window.hwnd)
            other = Window(320, 200, x+20, y+20)
            try:
                gui.PumpWaitingMessages()
                if gui.GetForegroundWindow() != other.hwnd:
                    emit(event="focus_fixture_not_foreground")
                window.safe()
                delivered = window.down(c.WM_KEYDOWN, c.WM_KEYUP, ord("B"), 1, ord("B"))
                emit(event="focus_gate", other_is_foreground=gui.GetForegroundWindow() == other.hwnd,
                     subsequent_press_delivered=delivered)
            finally:
                other.close()
            window.stop("focus_test_finished")
            return
        emit(event="awaiting_stop", mode=mode, timeout_seconds=35)
        deadline = time.monotonic() + 35
        while time.monotonic() < deadline:
            gui.PumpWaitingMessages()
            if not window.safe():
                break
            time.sleep(.005)
        window.stop("timeout")
    except RuntimeError as error:
        if str(error) != "injected test exception":
            raise
        window.stop("exception")
    finally:
        window.release()
        emit(event="release", reason=window.stopped,
             remaining=len(window.held),
             received_key_up=bool(window.events and window.events[-1][0] == c.WM_KEYUP))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("test", choices=["display", "capture", "input", "exchange"])
    parser.add_argument("--seconds", type=float, default=3)
    parser.add_argument("--mode", choices=["focus", "f12", "exception"], default="exception")
    parser.add_argument("--request", type=Path)
    args = parser.parse_args()
    if args.test == "exchange":
        if args.request is None:
            emit(event="ready", state="idle", allowed_command="acknowledge")
        else:
            request = json.loads(args.request.read_text(encoding="utf-8"))
            if request != {"command": "acknowledge", "expected_state": "idle"}:
                parser.error("command rejected")
            emit(event="acknowledged", state="acknowledged")
        return
    if not user.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
        raise RuntimeError("Per-Monitor V2 DPI context unavailable")
    displays = monitors()
    if args.test == "display":
        return
    if not displays:
        raise RuntimeError("no display visible to this process")
    if args.test == "input":
        monitor = next((m for m in displays if m["primary"]), displays[0])
        x, y, _, _ = monitor["work"]
        window = Window(640, 360, x+40, y+40)
        try:
            input_probe(window, args.mode)
        finally:
            window.close()
        return
    if not 0.5 <= args.seconds <= 30:
        parser.error("duration must be 0.5–30 seconds")
    for width, height in SIZES:
        available = [m for m in displays if m["bounds"][2]-m["bounds"][0] >= width
                     and m["bounds"][3]-m["bounds"][1] >= height]
        if not available:
            emit(event="capture_skipped", width=width, height=height, reason="monitor_too_small")
            continue
        x, y, _, _ = available[0]["bounds"]
        window = Window(width, height, x, y, borderless=True)
        try:
            capture(window, args.seconds)
        finally:
            window.close()


if __name__ == "__main__":
    main()
