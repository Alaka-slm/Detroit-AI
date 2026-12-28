"""One in-flight player turn. Keep SQLite, observation and safety on their owner thread."""
import time
from concurrent.futures import ThreadPoolExecutor, wait
import cv2

from adapt.menu import frame,read
from .formal_actions import Contract, blocked
from .decision_events import urgent
from .subscription import Pause,guard

ROI=(.60,.045,.99,.32)


def prepare_image(target,seen,mode):
    if mode=='json':
        return None
    img=seen.image
    if mode=='crop':
        h,w=img.shape[:2]
        x,y,r,b=ROI
        img=img[round(y*h):round(b*h),round(x*w):round(r*w)]
    target.write_bytes(cv2.imencode('.png',img)[1].tobytes())
    return target


def restore_box(d,mode):
    if mode=='crop' and d['box']:
        x,y,r,b=ROI
        d=dict(d,box=[off+size*val for val,off,size in zip(d['box'],(x,y,x,y),(r-x,b-y,r-x,b-y))])
    return d


def decide(server,view,reason,mode,target,seen,journal,meter,source,stop,ocr,nav,emit):
    image=prepare_image(target,seen,mode)
    guard(server.meta['quota'])
    if stop():
        raise Pause('cancelled')
    deadline=time.perf_counter()+(9 if reason=='urgent' else 24)
    interrupt=getattr(server,'interrupt',None)
    if interrupt is not None:
        interrupt.clear()
    n=journal.reserve()
    log=meter.logger(reason,mode)
    superseded=False
    # A clear walk may continue until this answer arrives, up to the walk's own limit.
    if nav.active():
        nav.thinking.set()
    with ThreadPoolExecutor(max_workers=1,thread_name_prefix='player-decision') as pool:
        future=pool.submit(server.decide,view,deadline,log,reserve=lambda:n,image=image,contract=Contract)
        while not wait([future],timeout=.16).done:
            meter.display()
            if superseded:
                continue
            try:
                if stop() or time.perf_counter()>=deadline:
                    superseded=True
                else:
                    latest=frame(source,timeout=.22)
                    text=read(ocr,latest)[0]
                    superseded=blocked(text) or (reason!='urgent' and urgent(text))
            except (RuntimeError,TimeoutError):
                superseded=True
            if superseded:
                nav.cancel.set()
                if interrupt is not None:
                    interrupt.set()
                emit(event='cancel_turn',turn=n)
        try:
            d,lag=future.result()
        except Pause as exc:
            if str(exc)=='superseded' and superseded:
                return None,0.
            raise
        finally:
            if interrupt is not None:
                interrupt.clear()
    guard(server.meta['quota'])
    if superseded or stop() or time.perf_counter()>=deadline:
        meter.finish(n,False,False,'stale')
        return None,lag
    return restore_box(d,mode),lag

