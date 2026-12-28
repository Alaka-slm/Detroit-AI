"""Read the game's tutorial card and execute only clearly scoped controls."""
import re
import threading
import time
from dataclasses import replace
from difflib import SequenceMatcher
from uuid import uuid4

import cv2

from adapt.menu import crop, frame, read
from controller.actions import State
from .formal_policy import Kind
from .subscription import Pause


INSTRUCTIONS = ('按下','按住','连按','连续按','短按','摇杆','操作杆')
VERBS = ('移动','互动','查看','查询','检视','调查','选择','攻击','躲避','闪避','奔跑','跳跃',
         '蹲下','推开','拉开','抓住','扫描','切换','确认','取消','瞄准','射击','攀爬','隐藏')
HURRY = ('限时','倒计时','剩余时间','快速','迅速','立即','立刻','马上','尽快')
INTERACT = '用右操作杆互动'
# The same notice in the full-screen text, where its two lines are read separately.
INTERACT_LINES = re.compile(r'(?<![一-龥])(教学\|?)?用?\|?(右(操作杆|摇杆)|鼠标)\|?互动(?![一-龥])')
# A button letter next to a short word is a choice or an action waiting for a press.
KEY_LABEL = re.compile(r'(^|\|)[ABXY][.:：·]?[一-龥]{1,6}(?=\||$)')


def subtitle(ocr, picture):
    """Spoken-line text from the centred strip at the bottom of the screen."""
    strip = crop(picture.image, (.18, .80, .82, .955))
    items = ocr.read(replace(picture, image=strip, origin=(0,0)))[0]
    width = strip.shape[1]
    lines = [i['text'] for i in items
             if abs((i['box'][0]+i['box'][2])/2/width-.5)<.14
             and len(re.findall(r'[一-龥]', i['text']))>=4]
    return ''.join(lines)


# Where the game shows its button prompts.
PANEL = (.61, .075, .975, .24)


def corner(ocr, picture):
    """The untouched text of that area."""
    return read(ocr, replace(picture, image=crop(picture.image, PANEL)))[0]


def tutorial(ocr, picture):
    return parse(corner(ocr, picture))


def parse(text):
    text = text.upper().replace('|', '')
    instruction = re.sub(r'[^A-Z0-9一-龥+]', '', text).strip('一')
    if not any(word in instruction for word in ('教学','操作杆','摇杆','鼠标','按住','连按','连续按','短按')):
        return {}
    keys = re.findall(r'LT|RT|LB|RB|LS|RS|[ABXY]', instruction)
    mode = 'tap' if any(k in instruction for k in ('按下','短按')) else 'unknown'
    if '按住' in instruction:
        mode = 'hold'
    elif '连按' in instruction or '连续按' in instruction:
        mode = 'repeat'
    elif '操作杆' in instruction or '摇杆' in instruction or re.search('用鼠标互动?$', instruction):
        mode = 'stick'
    return dict(text=instruction[:120], keys=keys, mode=mode)


def query_trigger(card):
    text = card.get('text','')
    if not re.fullmatch(r'(教学)?按住(RT|LT)(以|来)?(查询|查看|显示|检视)(你的|当前)?(任务)?目标[。！]?', text):
        return None
    keys=card.get('keys',[])
    return keys[0] if len(keys)==1 and keys[0] in text else None


def core(card):
    return re.sub('^教学','',card.get('text','')).strip('一')


def casual(card):
    """Only the notice that something nearby can be used. Ignoring it has no consequence.

    Everything else, including anything that cannot be told apart, counts as urgent.
    """
    if not card or card.get('keys') or card.get('mode') in ('tap','hold','repeat'):
        return False
    text = re.sub('[0OI]','',core(card)).replace('右摇杆','右操作杆').replace('鼠标','右操作杆').strip('一')
    return ('互' in text and set(text)&set('左右上下')=={'右'} and len(text)<=len(INTERACT)
            and not any(h in text for h in HURRY)
            and not any(v in text for v in VERBS if v!='互动')
            and SequenceMatcher(None,text,INTERACT,autojunk=False).ratio()>=.83)


def right_stick(card, words=''):
    """Would turning the view with the right stick answer something on screen?"""
    return bool(casual(card) or card.get('mode')=='stick'
                or re.search(r'右\|?(操作杆|摇杆)|用\|?鼠标', words))


def readable(card):
    """A header or a scrap of misread text says nothing about what to press."""
    if card.get('mode')=='stick' and re.search('(操作杆|摇杆|鼠标)$', core(card)):
        # Only the first line was read. What to do with the stick is still missing.
        return False
    return bool(card.get('keys') or card.get('mode') in ('tap','hold','repeat','stick'))


def compatible_wording(a, b):
    """Facts that change the required input must agree, however similar the text."""
    if any(h in a for h in HURRY)!=any(h in b for h in HURRY):
        return False
    for find in (lambda t:set(re.findall(r'LT|RT|LB|RB|LS|RS|[ABXY]',t)),
                 lambda t:set(t.replace('按下','').replace('一下',''))&set('左右上下'),
                 lambda t:{v for v in VERBS if v in t}):
        x,y = find(a),find(b)
        if x and y and x!=y:
            return False
    return True


def same_prompt(a, b):
    """The same sentence, allowing for a few misread or missing characters."""
    if not a or not b:
        return not a and not b
    x,y = identity(a),identity(b)
    if x==y:
        return True
    if x.startswith('objective:') and y.startswith('objective:'):
        return False
    if casual(a) and casual(b):
        # Mouse or stick, the game asks for the same thing.
        return True
    if casual(a)!=casual(b) and readable(a) and readable(b):
        other = core(b if casual(a) else a)
        if '互' not in other or abs(len(core(a))-len(core(b)))>1:
            # Another action or extra words could be an urgent demand.
            return False
    modes = {a.get('mode','unknown'),b.get('mode','unknown')}-{'unknown'}
    return (len(modes)<2 and compatible_wording(core(a),core(b))
            and SequenceMatcher(None,core(a),core(b),autojunk=False).ratio()>=.68)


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
    """Remember prompts already on screen, so a re-read is not a new event.

    The game loop calls update(). The walking watcher only calls changes(), which
    never learns an urgent prompt. The loop must still see it and show it to the player.
    """
    def __init__(self, clock=time.monotonic):
        self.done=set()
        self.seen=set()
        self.last=''
        self.status='none'
        self.clock=clock
        self.known=[]
        self.unclear=None
        self.lock=threading.RLock()

    def recall(self,card):
        now=self.clock()
        self.known=[e for e in self.known if e['gone'] is None or now-e['gone']<e['keep']]
        for e in reversed(self.known):
            if same_prompt(e['card'],card) and readable(e['card'])==readable(card):
                return e
        return None

    def observe(self,card):
        """Return (kind, remembered prompt). Kinds: none, persistent, unclear, new."""
        now=self.clock()
        e=self.recall(card) if card else None
        kind='persistent' if e else 'new'
        if not card or readable(card) or e:
            self.unclear=None
        else:
            # A scrap is taken as a misread of the prompt just seen, but not for ever.
            # A real new prompt gives a readable reading long before this runs out.
            self.unclear=now if self.unclear is None else self.unclear
            recent=self.known[-1] if self.known else None
            if now-self.unclear<(3.5 if recent else .25):
                kind,e='unclear',recent
        for old in self.known:
            if old is not e and old['gone'] is None:
                old['gone']=now
        if e:
            e['gone']=None
            self.known.remove(e)
            self.known.append(e)
        return ('none' if not card else kind),e

    def key(self,card):
        with self.lock:
            e=self.recall(card) if card else None
            return e['key'] if e else identity(card)

    def shown(self,card):
        """The first clean reading of this prompt, for stable comparisons."""
        with self.lock:
            e=self.recall(card) if card else None
            if card and not e and not readable(card) and self.status=='unclear' and self.known:
                e=self.known[-1]
            return e['card'] if e else card

    def texts(self):
        with self.lock:
            return [e['card']['text'] for e in self.known]

    def learn(self,card):
        # A button prompt that returns is a new request. A stick hint is not.
        held=card.get('keys') or card.get('mode') in ('tap','hold','repeat')
        self.known.append(dict(key=identity(card),card=card,gone=None,keep=3. if held else 12.))

    def interact_near(self,seconds=1.5):
        """Was the notice on screen just now? One failed reading does not remove it."""
        with self.lock:
            now=self.clock()
            return any(casual(e['card']) and (e['gone'] is None or now-e['gone']<seconds) for e in self.known)

    def update(self,card):
        with self.lock:
            kind,e=self.observe(card)
            key=e['key'] if e else identity(card)
            if card and kind=='new':
                self.learn(card)
            if casual(card):
                kind='casual'
            if key.startswith('objective:'):
                kind=('completed' if key in self.done else 'persistent' if key in self.seen else
                      'immediate' if query_trigger(card) else 'information')
            self.status=kind
            self.last=key
            return kind

    def benign(self,card):
        key=self.key(card)
        return key.startswith('objective:') and (key in self.done or key in self.seen or not query_trigger(card))

    def changes(self,initial,card):
        with self.lock:
            kind,_=self.observe(card)
            if not card or self.benign(card):
                return False
            if query_trigger(card):
                return True
            if casual(card):
                if kind=='new':
                    self.learn(card)
                return False
            return kind=='new' and not (initial and readable(initial)==readable(card) and same_prompt(initial,card))


def covered(line,text):
    """Is this OCR line a part of an instruction that is already known?"""
    a,b=(re.sub(r'[^A-Z0-9一-龥+]','',t.upper()) for t in (line,text))
    if not a or not compatible_wording(a,b):
        return False
    blocks=SequenceMatcher(None,a,b,autojunk=False).get_matching_blocks()
    return sum(m.size for m in blocks)>=.68*len(a)


def extra_instruction(words,card,known=()):
    # A second prompt outside a repeated objective remains actionable.
    if identity(card).startswith('objective:'):
        words=re.sub(r'(按住)?\|?(RT|LT)\|?(以|来)?\|?(查询|查看|显示|检视)[你的当前亻丿小任务|]*目标','',words,count=1)
    if KEY_LABEL.search(words):
        return True
    words=INTERACT_LINES.sub('',words)
    texts=[t for t in (card.get('text',''),*known) if t]
    return any(any(k in line for k in INSTRUCTIONS) and not any(covered(line,t) for t in texts)
               for line in words.split('|'))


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
