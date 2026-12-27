"""Single ownership of OCR, narration, safety, visual frames and control."""
from contextlib import ExitStack
import json
from pathlib import Path
import queue
import threading
import time

import cv2
import numpy as np
import psutil
from PIL import Image, ImageDraw, ImageFont

from commentary.vivian import Resident
from commentary.session import Session
from controller.engine import Engine
from controller.backends import Simulated
from controller.actions import NEUTRAL
from navigation.pilot import Pilot
from navigation.plan import REQUIRED
from vision.capture import Frame, emergency
from vision.analysis import Fusion
from vision.ocr import LocalOCR
from qte.bench import monitor
from .ownership import bind

ROOT = Path(__file__).resolve().parents[1]/'phase8-results'
clock = time.perf_counter
FONT = ImageFont.truetype('C:/Windows/Fonts/msyh.ttc',25)


def card(lines):
    img = Image.new('RGB',(820, max(1,len(lines))*42+16),'#142333')
    draw = ImageDraw.Draw(img)
    for i,line in enumerate(lines):
        draw.text((16,9+42*i),line,font=FONT,fill='#f4f4e8')
    return cv2.cvtColor(np.asarray(img),cv2.COLOR_RGB2BGR)


def latest(q,x):
    try:
        q.put_nowait(x)
    except queue.Full:
        try:
            q.get_nowait()
        except queue.Empty:
            pass
        q.put_nowait(x)


def frame(number,img,at=None):
    return Frame(number,time.time_ns()//1000000,clock() if at is None else at,
                 img,(0,0),(img.shape[1],img.shape[0]),0.)


class Hub:
    def __init__(self, folder, gain=.32, focus=lambda:True, stop=emergency):
        self.folder = Path(folder)
        self.folder.mkdir(exist_ok=True,parents=True)
        self.focus,self.stop = focus,stop
        self.gain = gain
        self.exit = ExitStack()
        self.finish = threading.Event()
        self.latch = threading.Event()
        self.ocrq = queue.Queue(1)
        self.ocr_result = None
        self.gpu = []
        self.lock = threading.RLock()
        self.number = 0
        self.engine = None
        self.last = self.last_image = None
        self.process = psutil.Process()
        self.process.cpu_percent()
        self.log_lock = threading.Lock()
        self.started = clock()

    def log(self,kind,**fields):
        with self.log_lock, (self.folder/'events.jsonl').open('a',encoding='utf8') as log:
            log.write(json.dumps(dict(at=round(clock()-self.started,4),kind=kind,**fields),
                                 ensure_ascii=False,default=str)+'\n')

    def __enter__(self):
        try:
            self.ocr = LocalOCR()
            self.voice = self.exit.enter_context(Resident(8,gentle=True))
            self.voice_job = bind(self.voice.p)
            self.session = Session(self.folder/'memory.sqlite3','work',self.voice,self.halted)
            self.exit.callback(self.session.close)
            self.audio = self.session.audio
            self.audio.gain = self.gain
            self.audio.player.on_start = self.say
            self.threads = [threading.Thread(target=func,args=args,daemon=True)
                            for func,args in [(self.read,()),(self.guard,()),(monitor,(self.finish,self.gpu))]]
            for t in self.threads:
                t.start()
            self.started = clock()
            self.log('ready',gain=self.gain,backend='Simulated',voice='Vivian')
            return self
        except BaseException:
            self.finish.set()
            self.exit.close()
            raise

    def say(self):
        line = self.audio.current
        self.log('speech',text=line.text,origin=line.origin,lag=time.monotonic()-line.offered,
                 gain=self.audio.gain,seconds=len(line.audio[0])/line.audio[1])

    def halted(self):
        if self.stop() or not self.focus():
            self.latch.set()
        return self.latch.is_set()

    def guard(self):
        while not self.finish.wait(.008):
            with self.lock:
                if self.engine and self.engine.armed:
                    self.engine.tick()
                if self.halted():
                    if self.engine and self.engine.armed:
                        self.engine.stop('emergency')
                    self.audio.stop()

    def check(self):
        if self.halted() or self.audio.stopped:
            raise InterruptedError('safety')
        if self.session.persistence_error or self.audio.error or self.voice.p.poll() is not None:
            raise RuntimeError(self.session.persistence_error or self.audio.error or 'Vivian offline')

    def read(self):
        fusion = Fusion()
        while not self.finish.is_set():
            try:
                token,roi = self.ocrq.get(timeout=.2)
            except queue.Empty:
                continue
            try:
                items, ms = self.ocr.read(roi)
                state = fusion.update(roi,items)
                lines = [x['text'] for x in state['text']]
                self.ocr_result = token, state, lines
                self.log('ocr',token=token,lines=lines,ms=round(ms,2),scene=state['scene'])
            except Exception as exc:
                self.ocr_result = token,None,[]
                self.log('ocr_error',error=type(exc).__name__)

    def capture(self,world,overlay=None,token=None):
        self.number += 1
        at = clock()
        img = world.render()
        if overlay is not None:
            # A single synthetic framebuffer, split into the fixed navigation viewport and HUD.
            surface = np.zeros((480+len(overlay),820,3),np.uint8)
            surface[:480,:640],surface[480:] = img,overlay
            img = surface[:480,:640]
            latest(self.ocrq,(token,frame(self.number,surface[480:],at)))
        self.last_image = img
        return frame(self.number,img,at)

    def observe(self,token,world,overlay,timeout=6):
        self.capture(world,overlay,token)
        end = clock()+timeout
        while clock()<end:
            self.check()
            result = self.ocr_result
            if result and result[0]==token:
                if result[1] is None or not result[2]:
                    raise ValueError('OCR failed')
                return result[1:]
            time.sleep(.02)
        raise TimeoutError('OCR timeout')

    def neutral(self,reason):
        with self.lock:
            if self.engine:
                self.engine.stop(reason)
                assert self.engine.backend.state == NEUTRAL

    def walk(self,world,target,authorize=True,limit=260,notify=lambda *args:None):
        self.check()
        with self.lock:
            e = self.engine = Engine(Simulated(),self.focus,self.halted)
            p = Pilot(e)
            e.arm()
        start = clock()
        result = 'limit'
        retries = 0
        delays = []
        qte = []
        still = None
        previous = None
        try:
            for i in range(limit):
                self.check()
                f = self.capture(world)
                if previous is not None and np.array_equal(previous,f.image):
                    if still is None and any(e.state.left):
                        still = clock()
                    if still is not None and clock()-still>.85:
                        result='frozen'
                        break
                else:
                    still=None
                previous=f.image
                with self.lock:
                    e.beat(e.clock())
                    p.update(f)
                    if not e.armed:
                        result = e.reason
                        if result in ('F12','focus_lost','emergency'):
                            self.latch.set()
                        break
                    if p.status=='complete':
                        result = 'complete'
                        break
                    if p.status in ('idle','replan') and not p.view.status:
                        if retries>=4:
                            result = 'replan'
                            break
                        steps = []
                        if not retries and target not in p.view.tags:
                            steps.append({'op':'LOOK_AROUND'})
                        steps.append(dict(op='APPROACH_TARGET',target=target))
                        if authorize:
                            steps.append(dict(op='INTERACT' if target=='guide' else 'INVESTIGATE',
                                              target=target,authorize=True))
                        now = e.wall_ms()
                        p.submit(dict(scene=p.view.scene,epoch=p.epoch,issued_ms=now,
                                      expires_ms=now+12000,max_ms=11000,interrupt=sorted(REQUIRED),steps=steps))
                        retries += 1
                    if p.status in ('failed','expired','refused','human','stale_frame'):
                        result = p.status
                        break
                    if p.view.status=='qte' and 'X' in e.state.buttons:
                        qte.append((clock()-f.start)*1000)
                    if e.state!=NEUTRAL:
                        delays.append((clock()-f.start)*1000)
                    world.advance(e.state)
                notify(p,f)
                time.sleep(max(.001,.05-(clock()-f.start)))
            if not e.armed and e.reason not in ('human','closed'):
                self.log('control_lock',reason=e.reason)
        finally:
            self.neutral('walk_end')
        self.last = p.snapshot() if p.view else {}
        self.log('walk',target=target,result=result,seconds=clock()-start,frames=i+1,
                 qte=qte,latencies=delays,attempts=retries,neutral=e.backend.state==NEUTRAL)
        return result

    def sample(self):
        proc = self.process
        r = self.voice.resources[-1] if self.voice.resources else (0,0,0,0)
        voice = psutil.Process(self.voice.p.pid)
        return dict(cpu=proc.cpu_percent()/psutil.cpu_count(),rss=proc.memory_info().rss/2**20,
                    threads=proc.num_threads(),handles=proc.num_handles(),voice_threads=voice.num_threads(),
                    voice_handles=voice.num_handles(),voice_cpu=r[3],voice_rss=r[1],free=r[2],
                    gpu=self.gpu[-1] if self.gpu else None,frames=self.number,
                    ocr_q=self.ocrq.qsize(),db_q=self.session.work.qsize(),audio=self.audio.status())

    def __exit__(self,*exc):
        self.neutral('close')
        self.finish.set()
        for t in self.threads:
            t.join(3)
        self.audio.stop()
        self.exit.close()
        self.voice_job.Close()
        self.log('closed',code=self.voice.p.poll(),threads_alive=sum(t.is_alive() for t in self.threads),
                 stats=self.audio.status(),synthesis=list(self.audio.timing))
