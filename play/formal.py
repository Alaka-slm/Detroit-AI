"""Formal supervised observation and startup. B3 never opens a formal session."""
import argparse
from contextlib import ExitStack
from datetime import timedelta
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk

import cv2
import psutil

from adapt.menu import Source, LocalOCR, identify, frame, emergency
from adapt.saves import plain
from adapt.isolation import directory
from commentary.vivian import LIVE_OPTIONS, LIVE_THREADS, Resident
from .formal_policy import Cadence, resources
from .formal_control import Controller
from .formal_state import (LATCH, backup_check, connect, memory_counts, quota_status,
                           select, session_id)
from .subscription import guard
from qte.bench import monitor
from .recording import OPENING
from .vivian_output import Output
import wave


def wait_foreground(stop):
    end = time.monotonic()+45
    while not stop() and time.monotonic()<end:
        try:
            source = Source(30)
            if source.focused():
                return source
        except (RuntimeError, psutil.Error):
            pass
        time.sleep(.25)
    raise RuntimeError('未检测到前台游戏窗口')


def speech_worker(work, cancelled, settings, emit, output):
    resident = None
    try:
        while not cancelled():
            try:
                line,expires,still_current = work.get(timeout=.2)
            except queue.Empty:
                continue
            enabled,gain,_ = settings()
            if not enabled or not still_current() or time.monotonic()>=expires:
                continue
            if not resources(psutil.virtual_memory().available/2**20,psutil.cpu_percent(),
                             resident is not None).dynamic_voice:
                if resident:
                    resident.close()
                    resident = None
                continue
            try:
                if resident is None:
                    resident = Resident(LIVE_THREADS,options=LIVE_OPTIONS,gentle=True).__enter__()
                pcm,_ = resident.generate(line,max_tokens=160)
                enabled,gain,_ = settings()
                if not enabled or not still_current() or cancelled() or time.monotonic()>=expires:
                    continue
                output.play(pcm,gain,
                            lambda:cancelled() or not settings()[0] or
                            not still_current() or time.monotonic()>=expires)
            except Exception:
                emit(status='Vivian 动态播放暂不可用')
                return
    finally:
        if resident:
            resident.close()


def formal_run(mode, stopped, emit, settings, opening_confirmed=False):
    # Only invoked by the Phase 9-enabled panel. There is no game menu activation here.
    backup_check()
    quota,low = quota_status(stopped)
    guard(quota)
    if not low:
        raise RuntimeError('Terra Low 不可用')
    with Output() as output:
        emit(status='请切回游戏菜单',record='录像由用户手动操作')
        source = wait_foreground(stopped)
        with source:
            first=frame(source)
            if first.full_size!=(1920,1080):
                raise RuntimeError('需要 1920×1080 窗口捕获')
            if identify(LocalOCR('windows'),first)[0] not in ('main','pause'):
                raise RuntimeError('需要从主菜单或已暂停界面准备')
            if mode=='first' and opening_confirmed and settings()[0] and OPENING.is_file():
                with wave.open(str(OPENING),'rb') as wav:
                    if (wav.getnchannels(),wav.getsampwidth(),wav.getframerate())!=(1,2,24000):
                        raise ValueError('Vivian 开场白格式不符')
                    pcm=wav.readframes(wav.getnframes())
                emit(status='收到手动录像确认，Vivian 正在播报开场')
                output.play(pcm,settings()[1],lambda:stopped() or not source.focused())
            emit(status='请按所选模式核对游戏提示并进入可观察界面')
            observe(mode,stopped,emit,settings,output,source)


def observe(mode,stopped,emit,settings,output,source):
    work = queue.Queue(1)
    closing = threading.Event()
    controller = None
    stop = lambda: (stopped() or closing.is_set() or not source.focused()
                    or (controller is not None and controller.stopped()))
    try:
        ocr=LocalOCR('windows')
        until=time.monotonic()+90
        while not stop() and time.monotonic()<until:
            if identify(ocr,frame(source))[0]=='unknown':
                break
            closing.wait(.4)
        else:
            raise RuntimeError('未进入可观察画面或游戏失焦')
        # One lease for the whole foreground play session, including model waits.
        with ExitStack() as lifetime:
            controller = lifetime.enter_context(Controller(source, emergency, LATCH))
            uid = select(mode)
            journal,server = lifetime.enter_context(connect(uid,stop))
            worker = threading.Thread(target=speech_worker,args=(work,stop,settings,emit,output),daemon=True)
            worker.start()
            cadence = Cadence()
            epoch = 0
            previous = None
            last_voice = time.monotonic()-60
            began = time.monotonic()
            ocr = LocalOCR('windows')
            try:
                while not stop():
                    current = frame(source)
                    scene,_,words = identify(ocr,current)
                    emit(game=scene,quota=server.meta['quota'],elapsed=int(time.monotonic()-began))
                    if scene!='unknown':
                        raise RuntimeError('界面发生变化，需要核对后恢复')
                    policy = resources(psutil.virtual_memory().available/2**20,psutil.cpu_percent())
                    image = cv2.resize(current.image,(96,54),interpolation=cv2.INTER_AREA)
                    if previous is None or cv2.absdiff(image,previous).mean()>17:
                        epoch += 1
                        previous = image
                    if not cadence.ready(epoch,policy.decision_interval):
                        closing.wait(policy.ocr_interval)
                        continue
                    target=plain(directory('formal')/uid/'current.png')
                    target.write_bytes(cv2.imencode('.png',current.image)[1].tobytes())
                    view=dict(options=['OBSERVE','WAIT','STOP'],text=words[:500],
                              checkpoint=journal.restore_view(),
                              task='仅观察，给出当前目标、简短判断、可靠记忆和可选解说。')
                    cadence.sent(epoch)
                    journal.save(pending='等待本轮画面观察')
                    decision,lag=server.decide(view,time.perf_counter()+32,lambda *a,**kw:None,
                                               reserve=journal.reserve,image=target)
                    latest = frame(source,current.start)
                    now_small = cv2.resize(latest.image,(96,54),interpolation=cv2.INTER_AREA)
                    if cv2.absdiff(image,now_small).mean()>17:
                        journal.save(pending='本轮画面已变化，需重新观察')
                        continue
                    journal.save(goal=decision['goal'],last_decision=decision['memory'],pending='')
                    emit(goal=decision['goal'],decision=decision['memory'],latency=lag)
                    if decision['action']=='STOP':
                        break
                    now=time.monotonic()
                    if (decision['commentary'] and not words and settings()[0] and
                            now-last_voice>=settings()[2] and work.empty()):
                        work.put_nowait((decision['commentary'], now+18,
                                         lambda bound=now_small: source.latest is not None and
                                         cv2.absdiff(bound,cv2.resize(source.latest.image,(96,54),
                                                      interpolation=cv2.INTER_AREA)).mean()<=17))
                        last_voice=now
            finally:
                closing.set()
                try:
                    controller.neutral()
                    journal.save(pending=journal.data.get('pending') or '恢复时重新观察')
                finally:
                    worker.join()
    finally:
        closing.set()


class Panel:
    def __init__(self, root, phase9):
        self.root,self.phase9=root,phase9
        self.data=queue.SimpleQueue()
        self.cancel=threading.Event()
        self.busy=None
        self.running=False
        self.latch = LATCH.exists()
        self.settings=(True,.35,30)
        self.preflight_ok=False
        self.began=None
        self.gpu=[]
        self.telemetry_stop=threading.Event()
        root.title('Detroit AI · 正式游玩控制台')
        root.geometry('780x570')
        root.option_add('*Font',('Microsoft YaHei UI',10))
        body=ttk.Frame(root,padding=24)
        body.pack(fill='both',expand=True)
        ttk.Label(body,text='自主游玩控制台',font=('Microsoft YaHei UI',18,'bold')).pack(anchor='w')
        self.values={}
        for key,label,initial in (
            ('readiness','就绪检查','正在查询'),('status','运行状态','准备模式' if not phase9 else '待机'),
            ('quota','额度窗口','正在查询'),('game','游戏状态','等待识别'),('goal','当前目标',''),
            ('decision','最近决策',''),('elapsed','运行时长','00:00:00'),('resource','系统资源',''),
            ('record','本地录像','手动控制')):
            row=ttk.Frame(body)
            row.pack(fill='x',pady=4)
            ttk.Label(row,text=label,width=12).pack(side='left')
            var=self.values[key]=tk.StringVar(value=initial)
            ttk.Label(row,textvariable=var,wraplength=560).pack(side='left')
        audio=ttk.Frame(body)
        audio.pack(fill='x',pady=14)
        self.voice=tk.BooleanVar(value=True)
        self.record_confirmed=tk.BooleanVar(value=False)
        self.gain=tk.DoubleVar(value=.35)
        self.rate=tk.IntVar(value=30)
        ttk.Checkbutton(audio,text='Vivian 语音',variable=self.voice).pack(side='left')
        ttk.Label(audio,text='音量').pack(side='left',padx=(18,4))
        ttk.Scale(audio,variable=self.gain,from_=0,to=1,length=130).pack(side='left')
        ttk.Label(audio,text='间隔（秒）').pack(side='left',padx=(18,4))
        ttk.Spinbox(audio,from_=15,to=90,textvariable=self.rate,width=6,state='readonly').pack(side='left')
        ttk.Checkbutton(body,text='我已开始录像，可以播放首次开场白',
                        variable=self.record_confirmed).pack(anchor='w',pady=(0,8))
        self.start_buttons={}
        row=ttk.Frame(body)
        row.pack(fill='x')
        for text,op in (('正式开始首次体验','first'),('恢复上次自主游玩','resume')):
            button=ttk.Button(row,text=text,command=lambda mode=op:self.start(mode),state='disabled')
            button.pack(side='left',padx=3)
            self.start_buttons[op]=button
        for text,cb in (('暂停自主游玩',self.pause),('紧急停止 F12',self.estop),('重新检查',self.check)):
            ttk.Button(row,text=text,command=cb).pack(side='left',padx=3)
        root.protocol('WM_DELETE_WINDOW',self.close)
        root.bind('<F12>',lambda _:self.estop())
        self.check()
        self.tick()

    def emit(self,**data):
        self.data.put(data)

    def check(self):
        if self.busy and self.busy.is_alive():
            return
        self.preflight_ok=False
        self.cancel.clear()
        def work():
            try:
                backup_check()
                counts=memory_counts()
                self.emit(readiness=f'备份核验通过 · 正式记忆 {sum(counts)} 行 · B3 等待第九阶段' if not self.phase9
                          else f'备份核验通过 · 正式记忆 {sum(counts)} 行')
            except Exception as exc:
                self.emit(readiness='检查待处理 · '+str(exc)[:90])
                return
            try:
                source=Source()
                self.emit(game='游戏窗口已核验' if source.focused() else '游戏窗口在后台，暂停状态未知')
            except (psutil.Error,RuntimeError):
                self.emit(game='未检测到游戏窗口')
            try:
                quota,low=quota_status(self.cancel.is_set)
                self.emit(quota=quota)
                guard(quota)
                self.preflight_ok=low
            except Exception as exc:
                self.emit(status='等待额度或连接 · '+str(exc)[:70])
        self.busy=threading.Thread(target=work,daemon=True)
        self.busy.start()

    def start(self,mode):
        if not self.phase9 or self.latch or not self.preflight_ok or self.busy.is_alive():
            return
        self.cancel.clear()
        self.running=True
        self.began=time.monotonic()
        self.telemetry_stop.clear()
        self.telemetry=threading.Thread(target=monitor,args=(self.telemetry_stop,self.gpu),daemon=True)
        self.telemetry.start()
        self.values['status'].set('正在准备正式观察')
        opening_confirmed=self.record_confirmed.get()
        self.record_confirmed.set(False)
        def work():
            try:
                formal_run(mode,lambda:self.cancel.is_set() or self.latch or emergency(),
                           self.emit,lambda:self.settings,opening_confirmed)
            except Exception as exc:
                self.emit(status='已停止观察 · '+str(exc)[:100])
            finally:
                self.telemetry_stop.set()
                self.telemetry.join(3)
                self.running=False
                self.emit(game='输入已停止，游戏暂停未确认')
        self.busy=threading.Thread(target=work,daemon=True)
        self.busy.start()

    def pause(self):
        self.cancel.set()
        self.values['status'].set('已请求停止自主游玩，游戏暂停需查看画面')

    def estop(self):
        if not self.latch:
            LATCH.parent.mkdir(parents=True,exist_ok=True)
            LATCH.touch()
        self.latch=True
        self.pause()
        self.values['status'].set('急停锁定')

    def close(self):
        self.cancel.set()
        if self.busy and self.busy.is_alive():
            self.root.after(100,self.close)
        else:
            self.root.destroy()

    def tick(self):
        if emergency() and not self.latch:
            self.estop()
        self.settings=(self.voice.get(),self.gain.get(),self.rate.get())
        while not self.data.empty():
            for k,v in self.data.get().items():
                if k=='quota':
                    credits=v.get('credits_available')
                    v=' · '.join(f"{v[k]['windowDurationMins']} 分钟剩余 {100-v[k]['usedPercent']}%"
                                 for k in ('primary','secondary') if v.get(k)
                                 and v[k].get('windowDurationMins') is not None
                                 and v[k].get('usedPercent') is not None) or '未知'
                    if credits is not None:
                        v+=' · '+('账号有额外用量积分' if credits else '账号无额外用量积分')
                if k=='elapsed':
                    v=str(timedelta(seconds=v))
                if k in self.values:
                    self.values[k].set(v)
        try:
            active=session_id() if self.phase9 else None
            valid_session=True
        except (OSError,ValueError,KeyError):
            active=None
            valid_session=False
            self.values['readiness'].set('正式会话索引损坏，需人工检查')
        for mode,button in self.start_buttons.items():
            allowed=(valid_session and self.phase9 and self.preflight_ok and not self.latch and not self.busy.is_alive()
                     and bool(active)==(mode=='resume'))
            button.configure(state='normal' if allowed else 'disabled')
        if self.running and self.began is not None:
            self.values['elapsed'].set(str(timedelta(seconds=int(time.monotonic()-self.began))))
        gpu = f' · GPU {self.gpu[-1][0]}% · 显存 {self.gpu[-1][1]} MiB' if self.running and self.gpu else ''
        self.values['resource'].set(f'CPU {psutil.cpu_percent():.0f}% · 可用内存 {psutil.virtual_memory().available/2**20:.0f} MiB'+gpu)
        self.root.after(500,self.tick)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--phase9',action='store_true')
    args=parser.parse_args()
    root=tk.Tk()
    Panel(root,args.phase9)
    root.mainloop()


if __name__=='__main__':
    main()
