"""Foreground trace and guarded handoff for the Windows game window."""
import ctypes
from ctypes import wintypes
import os
import threading
import time

import psutil
import win32gui
import win32process

from adapt.menu import frame
from play.subscription import Pause


class LastInput(ctypes.Structure):
    _fields_ = [('size',wintypes.UINT),('tick',wintypes.DWORD)]


def input_tick():
    info=LastInput(ctypes.sizeof(LastInput),0)
    return info.tick if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)) else None


def foreground():
    hwnd=win32gui.GetForegroundWindow()
    try:
        pid=win32process.GetWindowThreadProcessId(hwnd)[1]
        proc=psutil.Process(pid)
        return hwnd,pid,proc.create_time(),proc.name(),win32gui.GetClassName(hwnd)
    except (psutil.Error,win32gui.error):
        return hwnd,None,None,None,None


class FocusTrace:
    def __init__(self,source,emit):
        self.source=source
        self.emit=emit
        self.done=threading.Event()
        self.lock=threading.RLock()
        self.helpers=set()
        self.last=None
        self.changed=0.
        self.generation=0
        self.recovery=None
        self.stage='initial'
        self.parent=os.getpid()

    def register_helper(self,hwnd):
        """Only a verified no-activate project helper can trigger restoration."""
        _,pid=win32process.GetWindowThreadProcessId(hwnd)
        self.helpers.add((hwnd,pid,psutil.Process(pid).create_time()))

    def mark(self,stage):
        with self.lock:
            self.stage=stage
            self.sample()
            self.emit(stage=stage,parent_pid=self.parent)

    def sample(self):
        with self.lock:
            row=foreground()
            tick=input_tick()
            if self.last!=row:
                self.recovery=(row,tick) if (self.last and self.last[0]==self.source.hwnd
                              and row[:3] in self.helpers and tick is not None and tick==self.tick) else None
                self.last=row
                self.changed=time.monotonic()
                self.generation+=1
                self.emit(event='foreground',stage=self.stage,hwnd=row[0],pid=row[1],
                          executable=row[3],window_class=row[4],
                          origin='game' if row[0]==self.source.hwnd else
                          'project_helper' if row[:3] in self.helpers else 'external_or_unknown')
            elif self.recovery and tick!=self.recovery[1]:
                self.recovery=None
            self.tick=tick
            return self.generation

    def restore_owned_focus(self):
        with self.lock:
            self.sample()
            claim=self.recovery
            self.recovery=None
            if (not claim or self.last!=claim[0] or input_tick()!=claim[1]
                    or time.monotonic()-self.changed>2 or not self.source.valid()
                    or win32gui.IsIconic(self.source.hwnd)):
                return
            try:
                if foreground()==claim[0] and input_tick()==claim[1]:
                    win32gui.SetForegroundWindow(self.source.hwnd)
            except win32gui.error:
                pass
            self.sample()
            self.emit(event='project_focus_restore',confirmed=self.source.focused())

    def wait(self,stop,*,timeout=None):
        self.mark('waiting_for_handoff')
        started=time.monotonic()
        deadline=None if timeout is None else time.monotonic()+timeout
        while not stop() and self.source.valid() and not self.source.closed.is_set():
            if deadline is not None and time.monotonic()>=deadline:
                raise Pause('等待接管：尚未检测到持续三秒的游戏前台和有效画面')
            generation=self.sample()
            if not self.source.focused():
                self.restore_owned_focus()
            elif time.monotonic()-max(started,self.changed)>=3:
                try:
                    current=frame(self.source,timeout=.3)
                except (RuntimeError,TimeoutError):
                    continue
                if generation==self.sample() and self.source.focused() and current.full_size==(1920,1080):
                    if current.image[::24,::24].std()>=5:
                        self.mark('foreground_verified')
                        return current
            self.done.wait(.04)
        raise Pause('接管已停止或游戏窗口已关闭')

    def watch(self):
        while not self.done.wait(.02):
            self.sample()

    def __enter__(self):
        self.sample()
        self.worker=threading.Thread(target=self.watch,daemon=True)
        self.worker.start()
        return self

    def __exit__(self,*_):
        self.done.set()
        self.worker.join()
