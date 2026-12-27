"""One resident producer; preloaded event audio never waits for inference."""
import threading
import time
from collections import deque

from .queue import DENSITY, PRIORITY, Prepared, SpeechQueue, normalize
from .reactions import load_bank
from .speech import sentences
from .vivian import RATE

URGENT = {'near_timeout', 'sudden', 'failure'}
AUTOMATIC = {'navigation': {'lost','escaped','new_clue'}, 'qte': {'sudden','near_timeout'}}


class VivianQueue(SpeechQueue):
    def __init__(self, synth, player, emergency=lambda:False, played=lambda line:None, bank=None):
        self.bank = load_bank() if bank is None else bank
        self.seen = {}
        self.cool = {}
        self.next_sound = 0.
        self.job = self.busy = None
        self.scope = 0
        self.timing = deque(maxlen=512)
        self.next_chat = 0.
        super().__init__(synth,player,emergency,played)
        self.voice = 'Vivian'
        self.worker = threading.Thread(target=self.prepare, daemon=True, name='Vivian-CPU')
        self.worker.start()

    def configure(self, **settings):
        if settings['voice'] != 'Vivian' or settings['speed'] != 1.:
            raise ValueError('Vivian uses native pacing only')
        super().configure(**settings)

    def cancel_all(self):
        self.scope += 1
        self.job = None
        super().cancel_all()

    def status(self):
        with self.cv:
            state = super().status()
            state['synthesizing'] = self.busy.text if self.busy else ''
            state['waiting'] = self.job[0].text if self.job else ''
            return state

    def react(self, kind, event_id, scene, observed, source):
        """Only accept fresh, explicitly tagged observations, with dedup across types."""
        now = time.monotonic()
        with self.cv:
            if (not event_id or scene != self.scene or not 0 <= now-observed <= .8 or
                kind not in self.bank or self.dialogue or self.stopped or not self.enabled or
                (source not in ('simulator','confirmed') and kind not in AUTOMATIC.get(source,()))):
                self.stats['unmatched'] += 1
                return False
            self.seen = {k:t for k,t in self.seen.items() if t>now}
            key = scene,source,event_id
            if key in self.seen or now < self.cool.get(kind,0.) or now < self.next_sound:
                self.stats['cooldown'] += 1
                return False
            self.seen[key] = now + 180
            rank = 'urgent' if kind in URGENT else ('clue' if kind=='new_clue' else 'analysis')
            for text, samples in self.bank[kind]:
                line = Prepared(text,rank,scene,now+len(samples)/RATE+.65,
                                audio=(samples,RATE),origin=kind,offered=observed)
                if super().submit(line):
                    self.cool[kind] = now+22
                    self.next_sound = now+max(3.,len(samples)/RATE+.5)
                    self.stats['cache_accepted'] += 1
                    return True
            return False

    def submit(self, line, preview=False):
        now = time.monotonic()
        rank = PRIORITY[line.priority]
        with self.cv:
            if (self.closed or self.stopped or not self.enabled or self.scene!=line.scene
                or not 0 < len(line.text.strip()) <= 160 or line.expires <= now):
                self.stats['stale_rejected'] += 1
                return False
            if not preview:
                if (rank < DENSITY[self.density][0] or (rank < 4 and now<self.next_chat)
                    or now-self.history.get(normalize(line.text),-1000)<180
                    or any(x and normalize(x.text)==normalize(line.text) for x in
                        (self.busy,self.current,self.job[0] if self.job else None))
                    or (self.job and PRIORITY[self.job[0].priority] > rank)):
                    self.stats['throttled'] += 1
                    return False
            if self.job:
                self.stats['replaced'] += 1
            if rank >= 5:
                self.scope += 1
                if self.current and PRIORITY[self.current.priority] < rank:
                    self.generation += 1
                self.pending = [item for item in self.pending if item[0]>=rank]
            self.job = (line,preview,self.scope,now)
            if rank < 4 and not preview:
                self.next_chat = now+max(14,DENSITY[self.density][1])
            self.cv.notify_all()
            return True

    def prepare(self):
        while True:
            with self.cv:
                self.cv.wait_for(lambda:self.closed or self.job is not None)
                if self.closed:
                    return
                line,preview,scope,submitted = self.job
                self.busy, self.job = line,None
            try:
                for part in sentences(line.text):
                    with self.cv:
                        if scope != self.scope or time.monotonic()>=line.expires:
                            self.stats['stale_generation'] += 1
                            break
                    begin = time.monotonic()
                    samples,rate = self.synth.synthesize(part,'Vivian',1.)
                    end = time.monotonic()
                    with self.cv:
                        self.timing.append((part,end-begin,len(samples)/rate,end-submitted))
                        if not preview and PRIORITY[line.priority]<4:
                            self.next_chat = max(self.next_chat,begin+1.25*(end-begin))
                        self.cv.wait_for(lambda:scope!=self.scope or not self.dialogue,
                                         max(0,line.expires-end))
                        if scope!=self.scope or time.monotonic()+len(samples)/rate>line.expires:
                            self.stats['stale_generation'] += 1
                            break
                        ready = Prepared(part,line.priority,line.scene,line.expires,line.emotion,
                                         (samples,rate),'dynamic',submitted)
                        if not super().submit(ready,preview):
                            break
            except Exception as exc:
                with self.cv:
                    self.error = str(exc)
                    self.stats['errors'] += 1
            finally:
                with self.cv:
                    self.busy = None
                    self.cv.notify_all()

    def close(self):
        super().close()
        self.worker.join()
