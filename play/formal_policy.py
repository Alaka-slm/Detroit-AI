"""Formal-play resource and safety rules, independent of the simulator."""
from dataclasses import dataclass
from enum import Enum
import math
import time


@dataclass(frozen=True)
class Resources:
    fps: int
    ocr_interval: float
    decision_interval: int
    dynamic_voice: bool
    debug: bool


def resources(free_mib, cpu, voice_loaded=False):
    # The measured resident footprint is about 3.8 GiB. Preserve 1.8 GiB
    # through cold start and use a lower threshold once already loaded.
    voice = free_mib >= (1800 if voice_loaded else 5800) and cpu < 85
    if free_mib < 1600 or cpu >= 90:
        return Resources(30, 1.5, 45, False, False)
    if free_mib < 3000 or cpu >= 78:
        return Resources(30, 1., 35, False, False)
    return Resources(30, .55, 22, voice, free_mib >= 4000)


class Kind(Enum):
    QTE = 'qte'
    MOVEMENT = 'movement'
    CHOICE = 'choice'
    CONFIRM = 'confirm'
    SAVE = 'save'
    INTERACT = 'interact'
    PAUSE = 'pause'


@dataclass
class Feedback:
    action_id: str
    kind: Kind
    scene: str
    baseline: int
    sent_at: float
    issued: bool = False
    xinput_read: bool = False
    visible: bool = False
    attempts: int = 1

    def acknowledge(self, *, frame, at, expected, scene, trusted):
        if (trusted and self.issued and frame > self.baseline and at > self.sent_at
                and at - self.sent_at <= 2.0 and expected
                and (scene == self.scene or self.kind == Kind.PAUSE)):
            self.visible = True
        return self.visible

    def may_retry(self, *, scene, frame, at, fresh, safe):
        return (self.issued and self.kind == Kind.MOVEMENT and self.attempts == 1
                and not self.visible and fresh and safe and scene == self.scene
                and frame > self.baseline and at - self.sent_at >= 2.0)

    def status(self):
        return {'issued': self.issued, 'xinput_read': self.xinput_read,
                'visual_confirmed': self.visible, 'attempts': self.attempts}


class PauseControl:
    def __init__(self):
        self.pending = False
        self.attempted = False
        self.status = '输入已停止，游戏暂停未确认'
        self.deadline = 0
        self.baseline = 0

    def request(self, *, neutral, send_start, foreground, f12, verified, allowed, frame, now):
        neutral()
        if self.attempted:
            return False
        self.status = '输入已停止，游戏暂停未确认'
        if f12 or not (foreground and verified and allowed):
            return False
        self.pending = True
        self.attempted = True
        self.baseline = frame
        self.deadline = now + 2.
        try:
            send_start()
        except Exception:
            self.pending = False
            raise
        return True

    def observe(self, *, now, frame, scene, trusted, foreground, f12):
        if not self.pending:
            return self.status
        if f12 or not foreground or now > self.deadline:
            self.pending = False
        elif trusted and frame > self.baseline and scene == 'pause':
            self.pending = False
            self.status = '画面已确认游戏暂停'
        return self.status


def safe_template(image, box):
    """Store only a small, tightly cropped hint. Runtime never promotes it to QTE."""
    import cv2
    if len(box)!=4 or not all(math.isfinite(x) and 0<=x<=1 for x in box):
        raise ValueError('invalid box')
    h,w=image.shape[:2]
    l,t,r,b = [round(x*s) for x,s in zip(box,(w,h,w,h))]
    if not 12<=r-l<=128 or not 12<=b-t<=96 or r-l>3*(b-t):
        raise ValueError('use the icon bounds only')
    return cv2.imencode('.png', image[t:b,l:r])[1].tobytes()


class Cadence:
    def __init__(self):
        self.last_at = float('-inf')
        self.last_key = None

    def ready(self, key, interval, now=None):
        now = time.monotonic() if now is None else now
        return key != self.last_key and now - self.last_at >= interval

    def sent(self, key, now=None):
        self.last_key = key
        self.last_at = time.monotonic() if now is None else now
