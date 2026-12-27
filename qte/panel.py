"""Foreground-only dashboard for original synthetic prompts and memory reports."""
import tkinter as tk
import random
import time
import cv2
import numpy as np
import win32gui
from PIL import Image, ImageTk
from .bench import Rig, check
from .fixtures import Generator
from .detect import LABELS
from .decisions import Timer
from controller.backends import XBOX_MASKS


def describe(report):
    mask,lt,rt,lx,ly,rx,ry = report
    parts = [k for k,bit in XBOX_MASKS.items() if mask&bit]
    if lt:
        parts.append("LT")
    if rt:
        parts.append("RT")
    if lx or ly:
        parts.append(f"L({lx},{ly})")
    if rx or ry:
        parts.append(f"R({rx},{ry})")
    return "+".join(parts) or "归零"


class Dashboard:
    def __init__(self):
        root = self.root = tk.Tk()
        root.title("QTE / 本地模拟实验室")
        root.configure(bg="#101a28")
        root.resizable(False,False)
        self.status = tk.StringVar(value="安全锁已开启 · 请手动开始模拟")
        self.details = tk.StringVar(value="仅内存模拟   /   不连接系统手柄")
        tk.Label(root,textvariable=self.status,bg="#101a28",fg="#85e8d0",font=("Microsoft YaHei",14),
                 anchor="w").pack(fill="x",padx=18,pady=10)
        self.view = tk.Label(root,bg="#18293b",borderwidth=0)
        self.view.pack()
        self.show(np.full((720,1280,3),35,np.uint8))
        tk.Label(root,textvariable=self.details,bg="#101a28",fg="white",justify="left",
                 anchor="w",height=4,font=("Microsoft YaHei",11)).pack(fill="x",padx=18)
        tk.Button(root,text="手动开始模拟",command=self.start).pack(side="left",padx=18,pady=10)
        tk.Button(root,text="停止  F12",command=self.stop).pack(side="right",padx=18)
        self.generator = Generator()
        self.timer = Timer()
        self.rig = None
        self.serial = 0
        self.failure = "—"
        self.latency = "—"
        root.protocol("WM_DELETE_WINDOW",self.close)
        root.after(30,self.loop)

    def show(self,image):
        rgb = cv2.cvtColor(cv2.resize(image,(800,450)),cv2.COLOR_BGR2RGB)
        self.photo = ImageTk.PhotoImage(Image.fromarray(rgb))
        self.view.configure(image=self.photo)

    def start(self):
        if self.rig:
            return
        hwnd = win32gui.GetAncestor(self.root.winfo_id(),2)
        try:
            self.rig = Rig(lambda:win32gui.GetForegroundWindow()==hwnd).__enter__()
            self.at = 0
        except ValueError as err:
            self.status.set(str(err))

    def stop(self):
        if self.rig:
            self.rig.__exit__(None,None,None)
            self.status.set("已锁定 · "+(self.rig.failure or "手动停止"))
            self.details.set("已归零   /   禁止自动执行   /   再次启动需手动启用")
            self.rig = None

    def close(self):
        self.stop()
        self.root.destroy()

    def update(self):
        rig = self.rig
        if rig.stop.is_set():
            self.stop()
            return
        now = time.perf_counter()
        if now-self.at>1.35:
            if self.at:
                ok,_ = check(self.labels,rig.reports[self.index:])
                rig.reflex.emit("success" if ok else "failure",now,event=str(self.serial))
                if not ok:
                    self.failure = "未读到完整预期动作"
            self.at = now
            self.latency = "—"
            self.index = len(rig.reports)
            self.serial += 1
            self.labels = random.choice([("A","X"),(random.choice(LABELS),),(random.choice(LABELS),)])
            self.img,_ = self.generator.render(self.labels)
            rig.required_count = len(self.labels)
        age = now-self.at
        image = self.img.copy() if age<.66 else np.full_like(self.img,35)
        image = np.roll(image,int(age*20),axis=1)
        bar = image[4:12,40:1240]
        bar[:] = 0
        bar[:,:max(0,int(1200*(1-age/.66)))] = (50,220,75)
        event = str(self.serial)
        timer = self.timer.read("self-test",event,now,bar)
        rig.present(image,event,self.at)
        shown = image.copy()
        result = rig.result
        hits = result[3] if result and result[1]==event else []
        for hit in hits:
            x,y,r,b = hit.box
            cv2.rectangle(shown,(x,y),(r,b),(40,230,160) if hit.accepted else (25,80,250),3)
        self.show(shown)
        desc = "  ".join(f"{h.label} {h.score:.2f}  {h.box}" for h in hits) or "等待提示"
        remaining = f"{timer.seconds:.2f} s" if timer.seconds is not None else "—"
        packets = rig.reports[self.index:]
        actions = [(t,p) for t,p in packets if any(p)]
        if actions:
            self.latency = f"{(actions[0][0]-self.at)*1000:.1f} ms"
        action = describe(actions[-1][1]) if actions else "—"
        if actions and not any(packets[-1][1]):
            action += " → 归零"
        owner = rig.reflex.scheduler.owner
        self.status.set(f"模拟 #{event}   ·   控制权 {owner}   ·   剩余 {remaining}")
        allowed = (rig.engine.armed and len(hits)==len(self.labels) and all(h.accepted for h in hits)
                   and age<.66 and ("self-test",event) not in rig.reflex.used)
        self.details.set(f"类型 / 匹配分 / 区域   {desc}\n"
                         f"自动执行许可   {'机械练习' if allowed else '关闭'}     首次读回   {self.latency}\n"
                         f"实际读回   {action}   最近失败   {self.failure}")

    def loop(self):
        try:
            if self.rig:
                self.update()
        except Exception as exc:
            self.stop()
            self.status.set("异常锁定 "+str(exc))
        self.root.after(35,self.loop)


if __name__=="__main__":
    app = Dashboard()
    try:
        app.root.mainloop()
    finally:
        app.stop()
