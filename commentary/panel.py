"""Preview Mandarin voices and run an original scripted commentary demo."""
import threading
import time
import tkinter as tk
from tkinter import ttk

from vision.capture import emergency
from .bench import SAMPLES, STORY
from .queue import Line
from .live import VivianQueue
from .vivian import Resident
from .device import Device

VOICE_NAMES = {"Vivian · 普通话":"Vivian"}
COLORS = {"background":"#111b24", "text":"#e4edf3", "accent":"#8de1c7"}


class Panel:
    def __init__(self, root, factory=lambda: Resident(8, gentle=True)):
        self.root, self.factory = root, factory
        self.audio = None
        self.device = self.synth = None
        self.closed = threading.Event()
        self.error = ""
        self.demo_index = None
        self.next_demo = 0.
        self.dialogue_until = 0.
        self.voice = tk.StringVar(value=next(iter(VOICE_NAMES)))
        self.gain = tk.DoubleVar(value=.65)
        self.rate = tk.DoubleVar(value=1.)
        self.density = tk.StringVar(value="健谈型")
        self.frequency = tk.IntVar(value=22)
        self.enabled = tk.BooleanVar(value=True)
        self.status = tk.StringVar(value="正在加载本地语音…")
        self.playing = tk.StringVar(value="—")
        self.pending = tk.StringVar(value="—")
        root.title("中文实况解说 · 灯塔档案馆")
        root.configure(bg=COLORS["background"])
        root.minsize(620, 410)
        body = ttk.Frame(root, padding=20)
        body.pack(fill="both", expand=True)
        style = ttk.Style(root)
        style.configure("Title.TLabel", font=("Microsoft YaHei", 17, "bold"))
        ttk.Label(body, text="中文实况解说", style="Title.TLabel").grid(
            row=0, column=0, columnspan=4, sticky="w", pady=(0,16))
        ttk.Label(body, text="试听音色").grid(row=1, column=0, sticky="w")
        ttk.Combobox(body, values=tuple(VOICE_NAMES), textvariable=self.voice,
                     state="readonly", width=19).grid(row=1, column=1, sticky="ew")
        ttk.Label(body, text="解说密度").grid(row=1, column=2, padx=12, sticky="e")
        ttk.Combobox(body, values=("安静型","自然型","健谈型"), textvariable=self.density,
                     state="readonly", width=10).grid(row=1, column=3, sticky="ew")
        ttk.Label(body,text="原生语速 · 不变调").grid(row=3,column=1,sticky="w")
        for row, label, variable, low, high in ((2, "播放音量", self.gain, 0., 1.),):
            ttk.Label(body, text=label).grid(row=row, column=0, sticky="w", pady=5)
            ttk.Scale(body, variable=variable, from_=low, to=high).grid(row=row,column=1, sticky="ew")
            value = tk.StringVar()
            variable.trace_add("write", lambda *_, v=variable, label=value: label.set(f"{v.get():.2f}"))
            value.set(f"{variable.get():.2f}")
            ttk.Label(body,textvariable=value).grid(row=row,column=2,sticky="w",padx=12)
        ttk.Label(body,text="演练间隔").grid(row=4,column=0,sticky="w")
        ttk.Spinbox(body, from_=14, to=30, textvariable=self.frequency, width=5,
                    state="readonly").grid(row=4,column=1,sticky="w")
        ttk.Checkbutton(body,text="启用解说",variable=self.enabled).grid(row=4,column=3,sticky="w")
        ttk.Separator(body).grid(row=5,column=0,columnspan=4,sticky="ew",pady=12)
        for row, label, variable in ((6,"状态",self.status),(7,"正在播放",self.playing),(8,"待播队列",self.pending)):
            ttk.Label(body,text=label).grid(row=row,column=0,sticky="nw",pady=4)
            ttk.Label(body,textvariable=variable,wraplength=450).grid(row=row,column=1,columnspan=3,sticky="w",pady=4)
        buttons = ttk.Frame(body)
        buttons.grid(row=9,column=0,columnspan=4,sticky="ew",pady=(16,0))
        for label, action in (("试听",self.preview),("模拟解说",self.demo),("静音",self.mute),
                              ("停止 · F12",self.stop),("重新启用",self.arm)):
            ttk.Button(buttons,text=label,command=action).pack(side="left",padx=(0,6))
        body.columnconfigure(1, weight=1)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.loader = threading.Thread(target=self.load)
        self.loader.start()
        root.after(40,self.tick)

    def load(self):
        try:
            self.synth = self.factory().__enter__()
            self.device = Device()
            self.audio = VivianQueue(self.synth, self.device, emergency)
        except Exception as exc:
            self.error = str(exc)
            if self.device:
                self.device.close()
                self.device = None
            if self.synth:
                self.synth.close()
                self.synth = None

    def settings(self):
        self.audio.configure(voice=VOICE_NAMES[self.voice.get()], gain=self.gain.get(),
                             speed=self.rate.get(), density=self.density.get(), enabled=self.enabled.get())

    def preview(self):
        if self.audio:
            self.settings()
            self.demo_index = None
            self.audio.context("试听", False)
            self.audio.submit(Line(SAMPLES["chat"],"clue","试听",time.monotonic()+35), preview=True)

    def demo(self):
        if self.audio and not self.audio.stopped:
            self.demo_index = 0
            self.next_demo = self.dialogue_until = 0
            self.audio.context("灯塔档案馆", False)

    def mute(self):
        self.enabled.set(False)
        if self.audio:
            self.settings()

    def stop(self):
        self.demo_index = None
        if self.audio:
            self.audio.stop()

    def arm(self):
        if self.audio:
            try:
                self.audio.arm()
                self.enabled.set(True)
            except ValueError as exc:
                self.status.set(str(exc))

    def tick(self):
        if self.audio:
            self.settings()
            now = time.monotonic()
            if self.audio.stopped:
                self.demo_index = None
            if self.demo_index is not None:
                if now >= self.next_demo:
                    if self.demo_index >= len(STORY):
                        self.demo_index = None
                    else:
                        kind, line = STORY[self.demo_index]
                        self.demo_index += 1
                        self.next_demo = now + self.frequency.get()
                        rank = {"clue":"clue","chapter_end":"choice","choice":"choice",
                                "failure":"urgent","explore":"chat"}.get(kind,"explore")
                        if kind in ("dialogue", "choice"):
                            self.dialogue_until = now + 3.
                        self.audio.context("灯塔档案馆", now < self.dialogue_until)
                        if kind != "dialogue":
                            reaction = "new_clue" if kind=="clue" else kind
                            if reaction in self.audio.bank:
                                self.audio.react(reaction,str(now),"灯塔档案馆",now,"simulator")
                            self.audio.submit(Line(line,rank,"灯塔档案馆",now+24))
                self.audio.context("灯塔档案馆", now < self.dialogue_until)
            info = self.audio.status()
            self.status.set(info["error"] or ("已停止" if info["stopped"] else
                ("对白避让中" if info["dialogue"] else ("语音已启用" if self.enabled.get() else "已静音"))))
            self.playing.set(info["current"] or "—")
            labels = (["合成中 · "+info["synthesizing"]] if info["synthesizing"] else [])
            if info["waiting"]:
                labels.append("待合成 · "+info["waiting"])
            self.pending.set("\n".join(labels+info["pending"]) or "—")
        elif self.error:
            self.status.set(self.error)
        self.root.after(40,self.tick)

    def close(self):
        self.closed.set()
        self.loader.join()
        if self.audio:
            self.audio.stop()
        if self.synth:
            self.synth.close()
        if self.audio and not self.audio.closed:
            self.audio.close()
        if self.device:
            self.device.close()
        self.root.destroy()


if __name__ == "__main__":
    window = tk.Tk()
    Panel(window)
    window.mainloop()
