"""Single-slot keyframe consumer. No autonomous uploads; caller supplies an approved provider."""
from concurrent.futures import ThreadPoolExecutor
from queue import Empty
from time import monotonic
import cv2


class Review:
    def __init__(self,tracker,provider,choose,ttl=15):
        self.tracker=tracker
        self.provider=provider
        self.choose=choose
        self.ttl=ttl
        self.job=None
        self.executor=ThreadPoolExecutor(1,thread_name_prefix='keyframe')
        self.closed=False

    def poll(self):
        t=self.tracker
        if self.closed:
            return 'closed'
        if self.job is not None:
            if not self.job.done():
                return 'waiting'
            job,self.job=self.job,None
            result=job.result()
            if (not t.lost or self.epoch!=t.generation or monotonic()>self.deadline or
                    t.prev.shape!=self.ref.shape or cv2.norm(t.prev,self.ref,cv2.NORM_INF)>2):
                return 'stale'
            target=self.choose(result) if not result.get('review',True) else None
            if target and t.seed(self.image,t.last,target,self.epoch):
                return 'reacquired'
            return 'uncertain'
        if not t.lost:
            return 'tracking'
        try:
            epoch,frame,reason,im=t.requests.get_nowait()
        except Empty:
            return 'idle'
        if epoch!=t.generation or reason=='obscured':
            return 'skipped'
        self.epoch=epoch
        self.image=im
        self.ref=cv2.cvtColor(im,cv2.COLOR_BGR2GRAY)
        self.deadline=monotonic()+self.ttl
        self.job=self.executor.submit(self.provider,im.copy())
        return 'requested'

    def close(self):
        self.closed=True
        self.executor.shutdown(wait=False,cancel_futures=True)
