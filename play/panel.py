"""Local Mandarin spectator console. Only the independent simulator is selectable."""
import threading
import tkinter as tk
from tkinter import ttk
import win32gui
from PIL import Image,ImageTk
import cv2
from .main import Run
from .core import emergency

BG='#0b131d'
PANEL='#14212e'
SOFT='#93abc0'
TEXT='#ecf3f7'
MINT='#70e4bc'
GOLD='#f6cb83'
RED='#ff8682'


class Console:
    def __init__(self,root):
        self.root=root
        self.run=self.worker=None
        self.live={}
        self.lock=threading.Lock()
        self.result=None
        self.closing=False
        self.latched=False
        self.latency=None
        self.meta={}
        self.text={}
        root.title('雾港电台   |   自主实况控制台')
        root.configure(bg=BG)
        root.geometry('1140x760')
        root.minsize(980,738)
        style=ttk.Style()
        style.theme_use('clam')
        style.configure('TScale',background=PANEL,troughcolor=BG,bordercolor=PANEL)
        root.columnconfigure(0,weight=3)
        root.columnconfigure(1,weight=2)
        root.rowconfigure(1,weight=1)
        top=tk.Frame(root,bg=BG)
        top.grid(row=0,column=0,columnspan=2,sticky='ew',padx=20,pady=14)
        self.label(top,'雾港电台',19,bold=True).pack(side='left')
        self.label(top,'  /  自主实况     08 A',11,color=SOFT).pack(side='left')
        self.value(top,'status','待机',MINT,13).pack(side='right')
        self.label(top,'独立模拟环境   ·   内存手柄       ',10,color=SOFT).pack(side='right')
        left=tk.Frame(root,bg=PANEL)
        left.grid(row=1,column=0,sticky='nsew',padx=(20,7))
        right=tk.Frame(root,bg=PANEL)
        right.grid(row=1,column=1,sticky='nsew',padx=(7,20))
        self.label(left,'现场画面',12,bold=True).pack(anchor='w',padx=18,pady=(14,6))
        self.screen=tk.Label(left,bg=BG,text='等待启动    /    只接收原创场景画面',fg=SOFT,
                            font=('Microsoft YaHei UI',11),width=1,height=1)
        self.screen.pack(fill='both',expand=True,padx=14,pady=(0,8))
        self.value(left,'vision','尚未读取画面',SOFT,10,490).pack(anchor='w',padx=16,pady=(0,12))
        for key,title,default in [
            ('model','玩家模型','尚未连接'),('goal','当前目标','等待首次观察'),
            ('action','正在执行','输入已归零'),('reason','最近判断','尚无记录'),
            ('speech','Vivian  ·  正在播放','安静'),('quota','订阅额度','尚未读取')]:
            self.label(right,title,9,color=SOFT).pack(anchor='w',padx=18,pady=(9,1))
            self.value(right,key,default,MINT if key=='speech' else TEXT,11,365).pack(anchor='w',padx=18)
        self.gain=tk.DoubleVar(value=.34)
        self.interval=tk.DoubleVar(value=22)
        self.value(right,'level','',SOFT,10).pack(anchor='w',padx=18,pady=(12,0))
        for var,low,high in ((self.gain,0,1),(self.interval,14,45)):
            ttk.Scale(right,variable=var,from_=low,to=high).pack(fill='x',padx=18,pady=3)
        self.value(right,'memory','记忆库待连接',GOLD,10,365).pack(anchor='w',padx=18,pady=5)
        strip=tk.Frame(root,bg=BG)
        strip.grid(row=2,column=0,columnspan=2,sticky='ew',padx=20,pady=(12,5))
        self.value(strip,'metrics','CPU   —      GPU   —      内存   —      显存   —',SOFT,10).pack(side='left')
        self.value(strip,'time','运行  00:00  ·  响应  —',TEXT,10).pack(side='right')
        controls=tk.Frame(root,bg=BG)
        controls.grid(row=3,column=0,columnspan=2,sticky='ew',padx=20,pady=14)
        self.mode=ttk.Combobox(controls,state='readonly',values=['本地模拟决策','真实订阅决策'],width=16)
        self.mode.current(0)
        self.mode.pack(side='left',padx=(0,12))
        for name,cb,color in [('启动自主游玩',self.start,MINT),('暂停',self.pause,SOFT),
                              ('恢复',self.resume,SOFT),('手动解锁',self.unlock,GOLD),
                              ('紧急停止  F12',self.stop,RED)]:
            tk.Button(controls,text=name,command=cb,bg=color,fg=BG,relief='flat',padx=14,pady=7,
                      font=('Microsoft YaHei UI',10,'bold')).pack(side='left',padx=4)
        self.label(controls,'失焦即停',9,color=SOFT).pack(side='right')
        root.bind('<F12>',lambda _:self.stop())
        root.protocol('WM_DELETE_WINDOW',self.close)
        root.update_idletasks()
        self.hwnd=win32gui.GetAncestor(root.winfo_id(),2)
        root.after(90,self.tick)

    def label(self,parent,text,size,color=TEXT,bold=False):
        return tk.Label(parent,text=text,bg=parent['bg'],fg=color,anchor='w',
                        font=('Microsoft YaHei UI',size,'bold' if bold else 'normal'))

    def value(self,parent,key,text,color,size,wrap=0):
        self.text[key]=tk.StringVar(value=text)
        label=self.label(parent,'',size,color)
        label.configure(textvariable=self.text[key],wraplength=wrap,justify='left')
        return label

    def update(self,**data):
        with self.lock:
            self.live.update(data)

    def focused(self):
        return win32gui.GetForegroundWindow()==self.hwnd

    def busy(self):
        return self.worker is not None

    def start(self,resume=False):
        if self.busy() or self.latched or emergency() or not self.focused():
            return
        real=self.mode.current()==1
        if resume and (not self.run or self.run.real!=real or self.run.done):
            self.text['status'].set('没有待恢复的同模式任务')
            return
        folder=self.run.folder if resume else None
        self.live.clear()
        self.mode.configure(state='disabled')
        self.text['status'].set('正在加载')
        self.text['quota'].set('检查订阅上限' if real else '模拟决策不消耗额度')
        self.text['model'].set('等待确认 Terra' if real else '本地模拟')
        self.text['action'].set('加载视觉和语音')
        self.text['reason'].set('等待本轮判断')
        self.text['goal'].set('等待画面')
        self.run=Run(real,folder,self.focused,emergency,self.gain.get(),self.interval.get(),announce=self.update)
        self.result=None
        self.latency=None
        self.worker=threading.Thread(target=self.work)
        self.worker.start()

    def work(self):
        try:
            self.result=self.run.execute()
        except Exception as exc:
            self.result=type(exc).__name__

    def pause(self):
        if self.busy():
            self.run.pause()
            self.text['status'].set('正在保存')

    def resume(self):
        self.start(True)

    def stop(self):
        self.latched=True
        if self.busy():
            self.run.pause('F12')
        self.text['status'].set('急停锁定')

    def unlock(self):
        if not self.busy() and not emergency() and self.focused():
            self.latched=False
            self.text['status'].set('已解锁，等待手动恢复')

    def close(self):
        self.closing=True
        self.pause()

    def tick(self):
        if self.closing and not self.busy():
            self.root.destroy()
            return
        if emergency():
            self.stop()
        if self.busy() and not self.focused() and not self.run.cancel.is_set():
            self.run.pause('focus_lost')
        t=self.text
        t['level'].set(f'应用音量  {self.gain.get():.0%}    /    解说间隔  {self.interval.get():.0f} 秒')
        if self.busy():
            self.run.interval=self.interval.get()
            hub=self.run.h
            if hub:
                hub.audio.gain=self.gain.get()
        with self.lock:
            data,self.live=self.live,{}
        for key in ('vision','action','goal','reason'):
            if key in data:
                t[key].set(data[key])
        if 'image' in data:
            im=Image.fromarray(cv2.cvtColor(data['image'],cv2.COLOR_BGR2RGB))
            im.thumbnail((max(1,self.screen.winfo_width()-6),max(1,self.screen.winfo_height()-6)))
            self.photo=ImageTk.PhotoImage(im)
            self.screen.configure(image=self.photo)
        if 'meta' in data:
            m=data['meta']
            t['model'].set(f"{m['model']}   /   {m['effort']}")
            q=m.get('quota',{})
            if q:
                t['quota'].set('    '.join(f"{w['windowDurationMins']//60} 小时已用 {w['usedPercent']}%"
                              for k,w in q.items() if k in ('primary','secondary')))
        if 'latency' in data:
            self.latency=data['latency']
        if 'stats' in data:
            if not self.latched and not self.run.cancel.is_set():
                t['status'].set('运行中')
            s=data['stats']
            t['memory'].set(f"记忆摘要 {data['memory']} 条    待写 {s['db_q']} 条")
            t['speech'].set(s['audio']['current'] or ('正在合成' if s['audio']['synthesizing'] else '安静'))
            gpu,vram=s['gpu'] or ('—','—')
            t['metrics'].set(f"进程 CPU {s['cpu']+s['voice_cpu']:.0f}%     内存 {s['rss']+s['voice_rss']:.0f} MiB     整卡 GPU {gpu}%     显存 {vram} MiB")
            sec=int(data['elapsed'])
            lag=f'{self.latency:.2f} 秒' if self.latency else '—'
            t['time'].set(f'运行  {sec//60:02d}:{sec%60:02d}  ·  响应  {lag}')
        if self.worker and not self.worker.is_alive():
            self.worker.join()
            self.worker=None
            self.mode.configure(state='readonly')
            status={'finished':'已交班','F12':'急停锁定','paused':'已暂停','focus_lost':'失焦暂停',
                    'quota_reserve':'额度预留，已暂停','call_cap':'轮次已用完','quota_unknown':'额度未知，已暂停',
                    'timeout':'响应超时','late_decision':'决定过期','MemoryError':'可用内存不足'}
            t['status'].set(status.get(self.result,'已停止 · '+str(self.result)))
            t['speech'].set('已停止')
            t['action'].set('控制器已释放')
        self.root.after(90,self.tick)


if __name__=='__main__':
    root=tk.Tk()
    Console(root)
    root.mainloop()
