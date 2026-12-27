"""HWND-only Windows Graphics Capture. Never falls back to desktop capture."""
import ctypes
import os
import threading
import time
from pathlib import Path
from dataclasses import dataclass

import cv2
import psutil
import win32gui
import win32process
import win32api
from windows_capture import WindowsCapture

GAME = Path(r"D:\steam\steamapps\common\Detroit Become Human\DetroitBecomeHuman.exe")
user = ctypes.windll.user32
user.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
user.SetProcessDpiAwarenessContext(-4)
cv2.setNumThreads(1)


def find_game():
    candidates = []

    def inspect(hwnd, _):
        if win32gui.IsWindowVisible(hwnd) and win32gui.GetWindowText(hwnd) == "Detroit: Become Human":
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            if Path(psutil.Process(pid).exe()) == GAME:
                candidates.append(hwnd)
    win32gui.EnumWindows(inspect, None)
    if len(candidates) != 1:
        raise RuntimeError(f"expected one verified game window, found {len(candidates)}")
    return candidates[0]


@dataclass(frozen=True)
class Frame:
    number: int
    time_ms: int
    start: float
    image: object
    origin: tuple
    full_size: tuple
    copy_ms: float


def crop_bounds(roi, width, height):
    x, y, w, h = roi
    if not (0 <= x < 1 and 0 <= y < 1 and 0 < w <= 1-x+1e-9 and 0 < h <= 1-y+1e-9):
        raise ValueError("ROI must be a normalized rectangle within the frame")
    a, b, c, d = round(x*width), round(y*height), round((x+w)*width), round((y+h)*height)
    if c <= a or d <= b:
        raise ValueError("empty pixel ROI")
    return a, b, c, d


class Source:
    def __init__(self, fps=15, roi=(0, 0, 1, 1), fixture=None):
        self.hwnd = find_game() if fixture is None else fixture
        self.pid = win32process.GetWindowThreadProcessId(self.hwnd)[1]
        if fixture is not None and (self.pid != os.getpid() or
                                    not win32gui.GetClassName(fixture).startswith("DetroitAIProbe")):
            raise ValueError("only a local dedicated test window is allowed")
        self.process = psutil.Process(self.pid)
        self.cls = win32gui.GetClassName(self.hwnd)
        self.configure(fps, roi)
        self.latest = None
        self.closed = threading.Event()
        self.error = None
        self.count = 0
        self.last = 0
        self.control = None

    def configure(self, fps, roi):
        if not 1 <= fps <= 30:
            raise ValueError("fps must be between 1 and 30")
        crop_bounds(roi, 1280, 720)
        self.config = (fps, tuple(roi))

    def valid(self):
        try:
            return (win32gui.IsWindow(self.hwnd) and win32gui.GetClassName(self.hwnd) == self.cls
                    and win32process.GetWindowThreadProcessId(self.hwnd)[1] == self.pid
                    and self.process.is_running())
        except (psutil.Error, win32gui.error):
            return False

    def focused(self):
        return win32gui.GetForegroundWindow() == self.hwnd and not win32gui.IsIconic(self.hwnd)

    def __enter__(self):
        if not self.valid():
            raise RuntimeError("target changed")
        capture = WindowsCapture(window_hwnd=self.hwnd, cursor_capture=False,
                                 minimum_update_interval=33, secondary_window=False)

        @capture.event
        def on_frame_arrived(frame, capture_control):
            try:
                t = time.perf_counter()
                fps, roi = self.config
                if self.closed.is_set() or not self.valid():
                    self.closed.set()
                    capture_control.stop()
                    return
                if t - self.last < 1/fps - .001:
                    return
                a, b, c, d = crop_bounds(roi, frame.width, frame.height)
                image = cv2.cvtColor(frame.frame_buffer[b:d, a:c], cv2.COLOR_BGRA2BGR)
                self.count += 1
                self.latest = Frame(self.count, time.time_ns()//1_000_000, t, image, (a, b),
                                    (frame.width, frame.height), (time.perf_counter()-t)*1000)
                self.last = t
            except Exception as error:
                self.error = str(error)
                self.closed.set()
                capture_control.stop()

        @capture.event
        def on_closed():
            self.closed.set()

        self.capture = capture
        self.control = capture.start_free_threaded()
        return self

    def __exit__(self, *_):
        self.closed.set()
        if self.control and not self.control.is_finished():
            self.control.stop()


def emergency():
    return bool(win32api.GetAsyncKeyState(0x7B) & 0x8000)


if __name__ == "__main__":
    import json
    out = Path("phase4-results")
    out.mkdir(exist_ok=True)
    with Source() as src:
        start = time.perf_counter()
        while time.perf_counter()-start < 4 and not src.closed.is_set() and not emergency():
            time.sleep(.02)
        f = src.latest
        if f is None:
            raise RuntimeError(src.error or "no WGC frames")
        print(json.dumps(dict(n=f.number, size=f.full_size, focused=src.focused(),
                              mean=float(f.image.mean()), std=float(f.image.std()))))
        cv2.imwrite(str(out/"window.png"), f.image)
