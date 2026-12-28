"""Read the game's tutorial card and execute only clearly scoped controls."""
import re
import time
from dataclasses import replace
from uuid import uuid4

import cv2

from adapt.menu import crop, frame, read
from controller.actions import State
from .formal_policy import Kind
from .subscription import Pause


def tutorial(ocr, picture):
    panel = crop(picture.image, (.61, .075, .975, .24))
    text = read(ocr, replace(picture, image=panel))[0].upper().replace('|', '')
    instruction = re.sub(r'[^A-Z0-9一-龥+]', '', text).strip('一')
    if not any(word in instruction for word in ('教学','操作杆','摇杆','按住','连按','连续按','短按')):
        return {}
    keys = re.findall(r'LT|RT|LB|RB|LS|RS|[ABXY]', instruction)
    mode = 'tap' if any(k in instruction for k in ('按下','短按')) else 'unknown'
    if '按住' in instruction:
        mode = 'hold'
    elif '连按' in instruction or '连续按' in instruction:
        mode = 'repeat'
    elif '操作杆' in instruction or '摇杆' in instruction:
        mode = 'stick'
    return dict(text=instruction[:120], keys=keys, mode=mode)


def query_trigger(card):
    text = card.get('text','')
    if not re.fullmatch(r'(教学)?按住(RT|LT)(以|来)?(查询|查看|显示|检视)(你的|当前)?(任务)?目标[。！]?', text):
        return None
    keys=card.get('keys',[])
    return keys[0] if len(keys)==1 and keys[0] in text else None


def identity(card):
    """No noisy match can grant a button press. Only query_trigger can do so."""
    if not card:
        return ''
    text=card['text']
    keys=card.get('keys',[])
    if (len(keys)==1 and keys[0] in ('LT','RT') and '目标' in text
            and re.fullmatch(r'(教学)?(按住)?(RT|LT)(以|来)?(查询|查看|显示|检视)[你的当前亻丿小任务]*目标',text)):
        return 'objective:'+keys[0]
    return 'prompt:'+text


class Tutorials:
    def __init__(self):
        self.done=set()
        self.seen=set()
        self.last=''
        self.status='none'

    def classify(self,card):
        key=identity(card)
        if not key:
            return 'none'
        if key in self.done:
            return 'completed'
        if key.startswith('objective:'):
            if key in self.seen:
                return 'persistent'
            return 'immediate' if query_trigger(card) else 'information'
        return 'persistent' if key==self.last else 'new'

    def update(self,card):
        self.status=self.classify(card)
        self.last=identity(card)
        return self.status

    def benign(self,card):
        key=identity(card)
        return key.startswith('objective:') and (key in self.done or key in self.seen or not query_trigger(card))

    def changes(self,initial,card):
        if not card or self.benign(card):
            return False
        return bool(query_trigger(card) or identity(initial)!=identity(card))


def extra_instruction(words,card):
    # A second prompt outside a repeated objective remains actionable.
    text=words.replace('|','')
    if identity(card).startswith('objective:'):
        text=re.sub(r'(按住)?(RT|LT)(以|来)?(查询|查看|显示|检视)[你的当前亻丿小任务]*目标','',text,count=1)
    return any(k in text for k in ('按下','按住','连按','短按','摇杆','操作杆'))


def query_objectives(card, source, pad, ocr, journal, stopped, emit):
    key = query_trigger(card)
    if not key or journal.data.get('unresolved') or stopped():
        return False
    initial = frame(source)
    check = frame(source,initial.start)
    if tutorial(ocr, check) != card:
        return False
    ident = 'objective-' + uuid4().hex
    value = State(rt=1) if key=='RT' else State(lt=1)
    def allowed():
        now = source.latest
        return (not stopped() and now is not None and now.full_size==check.full_size
                and time.perf_counter()-check.start < .65
                and cv2.absdiff(now.image[90:265],check.image[90:265]).mean()<8)
    if not allowed():
        return False
    journal.begin_action(ident,pending='查看当前任务目标')
    lines = []
    original=read(ocr,check)[0]
    from .decision_events import urgent
    from .formal_actions import blocked
    if blocked(original) or urgent(original) or extra_instruction(original,card):
        return False
    try:
        now=frame(source)
        if not allowed() or stopped():
            return False
        report = pad.send(ident,value,Kind.INTERACT,'explore',now,allowed,ms=2200)
        if not report.xinput_read:
            raise Pause('任务键未回读')
        while not stopped() and time.perf_counter()-report.sent_at < 1.95:
            current = frame(source)
            if current.full_size!=check.full_size:
                break
            if current.start-report.sent_at < .38:
                time.sleep(.02)
                continue
            observed = read(ocr,current)[0]
            if blocked(observed) or urgent(observed):
                break
            if observed and observed!=original and observed not in lines:
                lines.append(observed[:260])
            time.sleep(.12)
    finally:
        pad.neutral()
    journal.feedback(report)
    evidence=[s for s in lines if any(w in s for w in ('寻找','抵达','到达','前往','调查','找到','检查','离开','保护','跟随','查看','进入'))
              and not any(w in s for w in ('教学','查询你的任务目标','按住'))]
    journal.save(objective_text=evidence[-2:] or journal.data.get('objective_text',[]),
                 pending='核对任务文本' if evidence else '目标未读清，不重复按键')
    emit(event='tutorial',key=key,mode='hold',observed=lines[-2:],released=True,verified=bool(evidence))
    return 'read' if evidence else 'attempted'
