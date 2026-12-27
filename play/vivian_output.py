"""One Windows render process for both loudspeakers and OBS app capture."""
import base64
import contextlib
import json
import queue
import subprocess
import sys
import threading
import time
import uuid

import numpy as np
import psutil
import win32con
import win32gui
import win32process

from commentary.device import Device
from play.ownership import bind

CLASS='DetroitVivianAudio'
TITLE='Vivian Local Commentary'
RATE=24000


def child(title):
    wc=win32gui.WNDCLASS()
    wc.lpszClassName=CLASS
    wc.lpfnWndProc={win32con.WM_CLOSE:lambda *_:0}
    wc.hInstance=win32gui.GetModuleHandle(None)
    win32gui.RegisterClass(wc)
    hwnd=win32gui.CreateWindowEx(win32con.WS_EX_NOACTIVATE,
        CLASS,title,win32con.WS_OVERLAPPEDWINDOW,24,24,260,90,0,0,wc.hInstance,None)
    win32gui.ShowWindow(hwnd,win32con.SW_SHOWNOACTIVATE)
    pending=queue.Queue(1)
    stop=threading.Event()
    exit_signal=threading.Event()

    def receive():
        try:
            for line in sys.stdin.buffer:
                row=json.loads(line)
                if row.get('stop') is True:
                    stop.set()
                else:
                    stop.clear()
                    pending.put_nowait(row)
        finally:
            stop.set()
            exit_signal.set()

    threading.Thread(target=receive,daemon=True).start()
    with contextlib.closing(Device()) as device:
        print(json.dumps({'hwnd':hwnd}),flush=True)
        while not exit_signal.is_set():
            win32gui.PumpWaitingMessages()
            try:
                row=pending.get(timeout=.05)
            except queue.Empty:
                continue
            pcm=base64.b64decode(row['pcm'],validate=True)
            if not 0<len(pcm)<=RATE*2*60 or len(pcm)%2:
                raise ValueError('invalid Vivian audio')
            result=device.play(np.frombuffer(pcm,'<i2').astype('f')/32768,RATE,
                               float(row['gain']),stop.is_set)
            print(json.dumps({'done':result,'id':row['id']}),flush=True)


class Output:
    def __enter__(self):
        if win32gui.FindWindow(CLASS,TITLE):
            raise RuntimeError('已有 Vivian 播放进程，请结束该项目会话后重试')
        self.title=TITLE
        self.conn=subprocess.Popen([sys.executable,'-m','play.vivian_output',self.title],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,creationflags=subprocess.CREATE_NO_WINDOW)
        self.job=None
        self.events=queue.Queue()
        try:
            self.job=bind(self.conn)
            threading.Thread(target=self.read,daemon=True).start()
            self.hwnd=self.events.get(timeout=7)['hwnd']
            if not self.valid():
                raise RuntimeError('Vivian process window mismatch')
            return self
        except BaseException:
            self.__exit__()
            raise

    def valid(self):
        try:
            owner=win32process.GetWindowThreadProcessId(self.hwnd)[1]
            owned=owner==self.conn.pid or psutil.Process(owner).ppid()==self.conn.pid
            return (self.conn.poll() is None and win32gui.GetClassName(self.hwnd)==CLASS
                    and win32gui.GetWindowText(self.hwnd)==self.title
                    and owned)
        except (win32gui.error,psutil.Error):
            return False

    def read(self):
        try:
            for line in self.conn.stdout:
                self.events.put(json.loads(line))
        finally:
            self.events.put({'closed':True})

    def send(self,row):
        self.conn.stdin.write((json.dumps(row)+'\n').encode('ascii'))
        self.conn.stdin.flush()

    def play(self,pcm,gain,cancelled):
        if cancelled():
            return False
        note=uuid.uuid4().hex
        self.send({'pcm':base64.b64encode(pcm).decode('ascii'),'gain':gain,'id':note})
        cancelled_sent=False
        end=time.monotonic()+len(pcm)/(RATE*2)+4
        while self.valid() and time.monotonic()<end:
            if cancelled() and not cancelled_sent:
                self.send({'stop':True})
                cancelled_sent=True
            try:
                data=self.events.get(timeout=.03)
            except queue.Empty:
                continue
            if data.get('id')==note:
                return data['done']
            if data.get('closed'):
                break
        raise RuntimeError('Vivian playback unavailable')

    def __exit__(self,*_):
        with contextlib.suppress(OSError):
            self.conn.stdin.close()
        try:
            self.conn.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.conn.terminate()
            self.conn.wait(timeout=3)
        finally:
            if self.job:
                self.job.Close()
            self.conn.stdout.close()


if __name__=='__main__':
    child(sys.argv[1])
