"""Interactive development-only viewer. No desktop capture or system input."""
import random
import time
import tkinter as tk
import cv2
import win32gui
from PIL import Image, ImageTk
from .evaluate import Trial
from .world import Gallery


class Panel:
    def __init__(self):
        root = self.root = tk.Tk()
        root.title("灯塔档案馆 · 导航实验室")
        root.configure(bg="#0f1923")
        root.resizable(False,False)
        self.trial = None
        self.status = tk.StringVar(value="安全锁已开启   /   内存模拟")
        self.detail = tk.StringVar(value="点击开始以运行一次随机任务。")
        tk.Label(root,textvariable=self.status,anchor="w",bg="#0f1923",fg="#7ce5c7",
                 font=("Microsoft YaHei",14)).pack(fill="x",padx=18,pady=12)
        row = tk.Frame(root,bg="#0f1923")
        row.pack()
        self.canvas = tk.Label(row,borderwidth=0)
        self.canvas.pack(side="left")
        tk.Label(row,textvariable=self.detail,anchor="nw",justify="left",bg="#182a38",fg="#dfebf3",
                 width=38,height=22,padx=15,pady=12,font=("Microsoft YaHei",10)).pack(side="left",fill="y")
        self.draw(Gallery(1004).render())
        tk.Button(root,text="开始随机练习",command=self.start).pack(side="left",padx=15,pady=10)
        tk.Button(root,text="停止   F12",command=self.stop).pack(side="right",padx=15)
        root.protocol("WM_DELETE_WINDOW",self.close)
        root.after(30,self.loop)

    def draw(self,image):
        self.photo = ImageTk.PhotoImage(Image.fromarray(cv2.cvtColor(image,cv2.COLOR_BGR2RGB)))
        self.canvas.configure(image=self.photo)

    def start(self):
        if self.trial:
            return
        root = win32gui.GetAncestor(self.root.winfo_id(),2)
        try:
            self.trial = Trial(random.randrange(1000,4000),focused=lambda:
                         win32gui.IsWindow(root) and win32gui.GetForegroundWindow()==root)
            self.last = time.perf_counter()
        except ValueError as exc:
            self.status.set(str(exc))

    def stop(self,reason="手动停止"):
        if self.trial:
            self.trial.close()
            self.trial = None
        self.status.set(f"{reason}   /   已锁定并归零")

    def close(self):
        self.stop()
        self.root.destroy()

    def display(self):
        t = self.trial
        p = t.pilot
        v = p.view
        img = t.image.copy()
        for k,pt in v.tags.items():
            x,y = pt
            cv2.circle(img,pt,11,(120,226,211),1)
            cv2.putText(img,k,(x+11,y-7),0,.4,(246,245,235),1)
        for a,b in zip(p.route,p.route[1:]):
            cv2.line(img,a,b,(92,221,253),2)
        snap = p.snapshot()
        self.draw(img)
        self.status.set(f"灯塔档案馆   /   {t.goal}    ·    {p.status}    ·    帧 {t.frame}")
        self.detail.set("\n".join([
            "观察  /  屏幕像素", f"区域    {v.zone}     镜头    {p.camera}",
            f"光流    {v.flow[0]:.1f}, {v.flow[1]:.1f}   ·   特征 {v.tracks}",
            f"提示    {v.prompt or '—'}    画面变化 {v.change:.3f}",
            "","控制  /  仅内存",f"归属    {p.scheduler.owner}",
            "左摇杆    %.2f，%.2f"%t.engine.state.left,
            f"恢复次数    {p.recovery.attempts}     授权    {'有' if t.authorize else '无'}",
            "","临时空间记忆",f"已观察方向    {snap['seen']}",
            "区域    "+" → ".join(snap["visits"]),
            "候选    "+", ".join(snap["pending"]),
            "已调查    "+", ".join(snap["checked"]),
            "","最近事件",*[e["kind"] for e in list(p.memory.events)[-4:]]]))

    def loop(self):
        try:
            if self.trial:
                now = time.perf_counter()
                if now-self.last>.10:
                    self.stop("调度超时")
                else:
                    self.last = now
                    done = self.trial.step()
                    if self.trial.pilot.view:
                        self.display()
                    if done:
                        self.stop(self.trial.pilot.status)
        except Exception as error:
            self.stop(str(error))
        self.root.after(38,self.loop)


if __name__=="__main__":
    panel = Panel()
    try:
        panel.root.mainloop()
    finally:
        if panel.trial:
            panel.trial.close()
