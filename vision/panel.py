"""Read-only, click-through desktop overlay, no keyboard hooks or focus requests."""
import shutil
import subprocess
import threading
import uuid

import cv2
from PIL import Image, ImageDraw, ImageFont, ImageWin
import win32api
import win32con as c
import win32gui as gui


class Panel:
    def __init__(self, stop):
        self.gpu = "GPU / VRAM  —"
        self.dib = None
        wc = gui.WNDCLASS()
        wc.hInstance = win32api.GetModuleHandle(None)
        wc.lpszClassName = "Perception"+uuid.uuid4().hex
        wc.lpfnWndProc = self.message
        gui.RegisterClass(wc)
        self.wc = wc
        self.font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 15)
        self.small = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 13)
        style = c.WS_EX_TOOLWINDOW | c.WS_EX_LAYERED | c.WS_EX_TRANSPARENT | 0x08000000
        self.hwnd = gui.CreateWindowEx(style, wc.lpszClassName, "只读视觉监视器", c.WS_POPUP,
            win32api.GetSystemMetrics(0)-450, 14, 436, 552, 0, 0, wc.hInstance, None)
        gui.SetLayeredWindowAttributes(self.hwnd, 0, 243, c.LWA_ALPHA)
        gui.SetWindowPos(self.hwnd, c.HWND_TOPMOST, 0, 0, 0, 0,
                         c.SWP_NOACTIVATE | c.SWP_NOMOVE | c.SWP_NOSIZE | c.SWP_SHOWWINDOW)
        threading.Thread(target=self.telemetry, args=(stop,), daemon=True).start()

    def telemetry(self, stop):
        exe = shutil.which("nvidia-smi")
        while exe and not stop.is_set():
            try:
                row = subprocess.check_output([exe, "--query-gpu=utilization.gpu,memory.used,memory.total",
                    "--format=csv,noheader,nounits"], timeout=2, creationflags=subprocess.CREATE_NO_WINDOW)
                load, used, total = map(int, row.decode().strip().splitlines()[0].split(","))
                self.gpu = f"GPU {load}%    VRAM {used}/{total} MiB  ·  整卡"
            except (OSError, ValueError, IndexError, subprocess.SubprocessError):
                self.gpu = "GPU / VRAM  —"
            stop.wait(3)

    def message(self, hwnd, msg, wp, lp):
        if msg == c.WM_MOUSEACTIVATE:
            return c.MA_NOACTIVATE
        if msg == c.WM_NCHITTEST:
            return c.HTTRANSPARENT
        if msg == c.WM_PAINT:
            dc, paint = gui.BeginPaint(hwnd)
            try:
                if self.dib:
                    self.dib.draw(dc, (0, 0, 436, 552))
            finally:
                gui.EndPaint(hwnd, paint)
            return 0
        return gui.DefWindowProc(hwnd, msg, wp, lp)

    def draw(self, f, state):
        img = Image.new("RGB", (436, 552), "#101c27")
        draw = ImageDraw.Draw(img)
        draw.text((12, 8), "视觉监视  /  "+state["status"]+"    ·    F12 停止", "#8be7cf", self.font)
        if f is not None:
            h, w = f.image.shape[:2]
            scale = min(412/w, 232/h)
            view = cv2.resize(f.image, (max(1, round(w*scale)), max(1, round(h*scale))))
            img.paste(Image.fromarray(cv2.cvtColor(view, cv2.COLOR_BGR2RGB)), (12, 36))
            for item in state["text"]:
                draw.rectangle([round((v-f.origin[i%2])*scale)+(12,36)[i%2]
                                for i,v in enumerate(item["box"])], outline="#35f5a9", width=2)
        lines = [f'{state["scene"]}    #{state["frame"]}    {state["fps"]:.1f} fps',
                 f'视觉 {state["visual_ms"]:.1f} ms    OCR {state["ocr_ms"] or "—"} ms    #{state["ocr_frame"]}',
                 f'CPU {state["cpu_one_core"]}% (单核)    RSS {state["rss_mib"]} MiB', self.gpu]
        for i, line in enumerate(lines):
            draw.text((12, 275+23*i), line, "#eef5ff", self.font)
        draw.line((12, 371, 424, 371), fill="#43617c")
        for i, row in enumerate(state["text"][:7]):
            score = row["confidence"]
            draw.text((12, 381+23*i), (f"{score:.2f}  " if score is not None else "·  ")+row["text"][:29],
                      "#cee4ff", self.small)
        self.dib = ImageWin.Dib(img)
        gui.InvalidateRect(self.hwnd, None, False)
        gui.UpdateWindow(self.hwnd)

    def close(self):
        gui.DestroyWindow(self.hwnd)
        gui.UnregisterClass(self.wc.lpszClassName, self.wc.hInstance)
