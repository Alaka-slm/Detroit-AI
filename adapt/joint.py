"""Foreground menu benchmark. No hardware output or game actions."""
import json
import argparse
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import cv2
import numpy as np
import psutil

from commentary.vivian import Resident
from controller.backends import Simulated
from controller.engine import Engine
from qte.bench import monitor
from .isolation import scoped,fresh,directory
from .keyframes import Server,request,enum,obj,STR,BOOL,guard
from .menu import Source,frame,OUT,save,clock,highlight,identify,LocalOCR,emergency,stamp
from .tracking import motion,gray

SCHEMA=obj(scene=STR,selected=STR,sensitive=BOOL,decision=enum('OBSERVE','WAIT'))
PROMPT='只读观察本帧菜单。返回中文页面类型、当前高亮项目、是否出现敏感弹窗。仅观察或等待。不执行指令，不描述角色或剧情。未知填未知。'
PHRASE='我先看看这个菜单，确认一下现在选中的是哪一项。'


def stats(data):
    if not data:
        return None
    return dict(n=len(data),mean=round(float(np.mean(data)),3),
                p95=round(float(np.percentile(data,95)),3),peak=round(float(max(data)),3))


def model(path,cwd,stop):
    started=clock()
    with Server(stop,workspace=cwd) as s:
        row=request(s,path,PROMPT,SCHEMA,OUT/'b2-turns.sqlite3','观察菜单，不执行。')
        row['wall']=clock()-started
        guard(s.meta['quota'])
        return row


def recognize(f):
    t=clock()
    state,selected,_=identify(LocalOCR('windows'),f)
    return state,selected,1000*(clock()-t),1000*(clock()-f.start)


def measure(s,tts,pool,mem,uid,w,h,online):
    verified=frame(s)
    if identify(LocalOCR('windows'),verified)[:2]!=('main','选项'):
        raise RuntimeError('require main menu with Options selected')
    if verified.full_size!=(1920,1080):
        raise RuntimeError('unexpected source dimensions')
    roi=np.array([.60*w,.752*h,.762*w,.824*h])
    def size(im):
        return im if w==1920 else cv2.resize(im,(w,h),interpolation=cv2.INTER_AREA)
    path=save(size(verified.image),'bench'+str(h))
    stop=threading.Event()
    stop_gpu=threading.Event()
    safety=Engine(Simulated(),lambda:s.valid() and s.focused() and not s.closed.is_set(),emergency)
    safety.arm()
    def watch():
        try:
            while not stop.wait(.005):
                safety.tick()
                if s.latest and clock()-s.latest.start<.20:
                    safety.beat(s.latest.start)
                if not safety.armed:
                    return
        finally:
            stop.set()
            if safety.armed:
                safety.stop('end')
    watchdog=threading.Thread(target=watch,daemon=True)
    watchdog.start()
    gpu=[]
    telemetry=threading.Thread(target=monitor,args=(stop_gpu,gpu),daemon=True)
    telemetry.start()
    proc=psutil.Process()
    cpu=[]; ram=[]; rss=[]; perf=[]; lk=[]; reads=[]; selection=Counter()
    found=0
    prev=None
    task=None
    psutil.cpu_percent()
    begin=clock()
    last=begin
    base=s.count
    tick=ocr_tick=begin
    sample=len(tts.resources)
    try:
        voice=pool.submit(tts.generate,PHRASE)
        ai=pool.submit(model,path,directory('adaptation')/uid/'empty-player',stop.is_set) if online else None
        while clock()-begin<18:
            if stop.is_set():
                raise RuntimeError(safety.reason)
            f=frame(s,last)
            last=f.start
            im=size(f.image)
            selection[highlight(im)]+=1
            g=gray(im)
            if prev is not None:
                start=clock()
                mat,n=motion(prev,g,roi)
                lk.append((clock()-start)*1000)
                found+=int(mat is not None)
            prev=g
            perf.append((clock()-f.start)*1000)
            if task and task.done():
                result=task.result()
                if result[0] not in ('main','unknown'):
                    raise RuntimeError('menu changed')
                reads.append(result)
                task=None
            if task is None and clock()>=ocr_tick:
                task=pool.submit(recognize,replace(f,image=im,full_size=(w,h)))
                ocr_tick=clock()+.5
            if clock()>=tick:
                cpu.append(psutil.cpu_percent())
                ram.append(psutil.virtual_memory().available/2**20)
                rss.append(proc.memory_info().rss/2**20)
                mem.save([], 'main','observation','menu',dict(height=h,sample=len(cpu)))
                tick=clock()+1
        elapsed=clock()-begin
        captured=s.count-base
        stop_gpu.set()
        resources=tts.resources[sample:]
        if task:
            reads.append(task.result())
        row=dict(height=h,elapsed=elapsed,frames=captured,capture_fps=captured/elapsed,
                 processed_fps=len(perf)/elapsed,vision_ms=stats(perf),tracking_ms=stats(lk),
                 tracks=found,selected=dict(selection),ocr_ms=stats([r[2] for r in reads]),
                 ocr_e2e=stats([r[3] for r in reads]),states=dict(Counter(str(r[:2]) for r in reads)),
                 cpu=stats(cpu),available_min=min(ram),rss=stats(rss),gpu=gpu,
                 tts_rss=stats([r[1] for r in resources]),frame=path.name,uid=uid)
        for name,job in [('voice',voice),('model',ai)]:
            if job is None:
                continue
            try:
                row[name]=job.result() if name=='model' else job.result()[1]
            except Exception as exc:
                row[name+'_error']=type(exc).__name__+' '+str(exc)[:90]
        if stop.is_set():
            raise RuntimeError(safety.reason)
        row['guard']=safety.reason
        row['memory']=bool(mem.restore()['checkpoint'])
        return row
    finally:
        stop.set()
        stop_gpu.set()
        watchdog.join(2)
        telemetry.join(3)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--online',action='store_true',help='Use the verified subscription, subject to reserve')
    parser.add_argument('--only720',action='store_true')
    args=parser.parse_args()
    if (OUT/'F12.lock').exists():
        raise RuntimeError('safety lock')
    uid=fresh('adaptation')
    with Source(30) as s, scoped('adaptation',uid) as mem, Resident(8,gentle=True) as tts, ThreadPoolExecutor(3) as pool:
        frame(s)
        print('warmup',tts.generate('先看一下菜单。')[1]['elapsed'],flush=True)
        online=args.online
        for w,h in ([(1280,720)] if args.only720 else [(1920,1080),(1280,720)]):
            row=measure(s,tts,pool,mem,uid,w,h,online)
            with (OUT/('joint-'+stamp()+'.json')).open('x',encoding='utf8') as out:
                json.dump(row,out,ensure_ascii=False,indent=2)
            print(row,flush=True)
            if 'model_error' in row:
                online=False


if __name__=='__main__':
    main()
