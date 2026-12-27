"""Bounded B2 menu hardware probes. No game launch or arbitrary input facility."""
import json
import time
import sys
import threading
from pathlib import Path
import cv2
from vision.capture import Source,GAME,emergency
from vision.ocr import LocalOCR
from controller.actions import State,Command,Step,NEUTRAL
from controller.backends import xbox_values
from controller.engine import Engine
from controller.xbox_acceptance import Reader,AuditedXbox,ZERO,values
from .menu import OUT,clock,frame,save,identify,highlight,buttons,TABS,title_is,classify,MAIN
from .saves import stamp

LOCK=OUT/'F12.lock'


class Evidence(Reader):
    def __init__(self):
        self.seen=[]
        super().__init__()

    def next(self,timeout):
        packet=super().next(timeout)
        if packet and not packet['code']:
            self.seen.append((packet['read_ns']/1e9,values(packet)))
        return packet

PLANS={'right':('main','RIGHT'),'left':('main','LEFT'),'stick':('main','LX'),
       'camera':('main','RX'),'options':('main','A'),'back':('options','B'),
       'stop_test':('main','RX'),'focus_test':('main','RX')}
OPEN={'video':'影像','audio':'音讯','language':'语言','difficulty':'难度','controls':'操作方式'}
PLANS.update({name:('options','A') for name in OPEN})
PLANS.update(next_tab=('options','RIGHT'),prev_tab=('options','LEFT'))
PLANS.update({name+'_back':(name,'B') for name in OPEN})
PLANS['scroll_video']=('video','DOWN')
PLANS['keyboard_back']=('keyboard','B')


def permits(op,scene,selected,text):
    if op not in PLANS or PLANS[op][0]!=scene or classify(text) in ('sensitive','loading','pause'):
        return False
    if scene=='main':
        if selected not in MAIN or '返回桌面' not in text:
            return False
        if op=='options':
            return selected=='选项' and '选项' in text
        if op in ('right','stick'):
            return selected!='特别收录'
        if op=='left':
            return selected!='继续'
        return op in ('camera','stop_test','focus_test')
    if scene=='options' and selected in TABS:
        if op in OPEN:
            return selected==OPEN[op] and '选择' in text
        if op=='next_tab':
            return selected!=TABS[-1]
        if op=='prev_tab':
            return selected!=TABS[0]
        return op=='back' and '返回' in text
    if op=='scroll_video':
        return '返回' in text
    return op.endswith('_back') and '返回' in text


def target(button):
    if button=='LX':
        return State(left=(.82,0))
    if button=='RX':
        return State(right=(.68,0))
    return State(buttons=frozenset([button]))


def signature(im):
    return cv2.resize(im,(96,54),interpolation=cv2.INTER_AREA)


def changed(before,after):
    diff=cv2.absdiff(before,after)
    return (diff.mean()>13 or diff[20:38,24:79].mean()>19 or diff[40:45].mean()>13
            or diff[23:32,36:60].mean()>16)


def check(s,ocr,op):
    a=frame(s)
    scene,sel,text=identify(ocr,a)
    b=frame(s,a.start)
    hints=buttons(b.image) if scene!='main' else {}
    if 'B' in hints and title_is(b.image,'settings',(.91,.89,.943,.935)):
        text+='|返回'
    if scene=='video' and ('B' not in hints or not title_is(b.image,'graphics',(.063,.275,.166,.376))):
        save(b.image,'video_stop')
        cv2.imwrite(str(OUT/'preview.jpg'),cv2.resize(b.image,(960,540)))
        raise RuntimeError(('not the video settings page',hints))
    keyboard_return=(op=='keyboard_back' and scene=='keyboard' and 'Esc' in text and
                     title_is(b.image,'afterback',(.069,.272,.35,.38)))
    controls_open=(op in ('controls','audio') and scene=='options' and OPEN[op] in text and
                   ('Esc' in text or (op=='audio' and 'B' in hints))
                   and title_is(b.image,'settings',(.063,.275,.166,.376)))
    if (not permits(op,scene,sel,text) or highlight(b.image,scene)!=sel or
        (scene=='options' and not title_is(b.image,'settings',(.063,.275,.166,.376))) or
        (scene!='main' and not (keyboard_return or controls_open) and PLANS[op][1] in ('A','B') and PLANS[op][1] not in hints) or
        clock()-a.start>.36 or changed(signature(a.image),signature(b.image))):
        save(a.image,'locked')
        cv2.imwrite(str(OUT/'preview.jpg'),cv2.resize(a.image,(960,540)))
        print('locked',scene,sel,text[:210],round(clock()-a.start,3),flush=True)
        raise RuntimeError('unverified menu')
    latest=frame(s,b.start)
    if (clock()-a.start>.40 or changed(signature(b.image),signature(latest.image)) or
            changed(signature(a.image),signature(latest.image)) or
            highlight(latest.image,scene)!=sel):
        raise RuntimeError('unstable observation')
    return latest,scene,sel,text


def probe(s,ocr,op,row):
    if LOCK.exists():
        raise RuntimeError('manual F12 reset required')
    check(s,ocr,op)
    reader=Evidence()
    stop=threading.Event()
    fault=threading.Event()
    focus_fault=threading.Event()
    def key():
        if emergency():
            LOCK.touch()
            return True
        return fault.is_set()
    def valid():
        f=s.latest
        cause=('injected_focus' if focus_fault.is_set() else 'foreground' if not s.focused()
               else 'target' if not s.valid() or s.closed.is_set() else
               'frame_gap' if f is None or clock()-f.start>.20 else '')
        if cause:
            row['guard']=cause
        return not cause
    class GuardedXbox(AuditedXbox):
        def write(self,state):
            if state!=NEUTRAL and (not valid() or key() or LOCK.exists()):
                raise RuntimeError('output interlock')
            super().write(state)
    pad=GuardedXbox(reader,lambda:valid() and not key())
    engine=Engine(pad,valid,key)
    lock=threading.RLock()
    def supervise():
        while not stop.wait(.003):
            with lock:
                if engine.armed:
                    engine.tick()
    watcher=threading.Thread(target=supervise,daemon=True)
    try:
        if any(reader.next(2)['code']!=1167 for _ in range(4)):
            raise RuntimeError('other XInput device present')
        if Path(s.process.exe())!=GAME or not valid():
            raise RuntimeError('identity or focus')
        engine.arm()
        watcher.start()
        p=reader.expect(lambda x:not x['code'] and values(x)==ZERO,timeout=.32)
        reader.slot=p['slot']
        row['slot']=reader.slot
        for _ in range(145 if op in ('scroll_video','keyboard_back','controls','audio') else 35):
            with lock:
                engine.beat(clock())
                if not engine.armed:
                    raise RuntimeError(engine.reason)
            time.sleep(.06)
        f,scene,sel,text=check(s,ocr,op)
        row.update(before=sel,scene=scene,ocr=text)
        required_hint='B' if op=='audio' else 'A'
        if op in ('controls','audio') and required_hint not in buttons(f.image):
            # The keyboard UI may ignore the first hot-plug input. Navigate
            # categories only. Never send A until the Xbox hint is visible.
            row['tabs']=[]
            for idx in range(4):
                if sel==OPEN[op] and required_hint in buttons(f.image):
                    break
                left,right=('难度','操作方式') if op=='controls' else ('影像','音讯')
                if scene!='options' or sel not in (left,right):
                    raise RuntimeError('unexpected category')
                side='prev_tab' if sel==right else 'next_tab'
                f,scene,current,text=check(s,ocr,side)
                if current!=sel or clock()-f.start>.10 or not valid() or Path(s.process.exe())!=GAME:
                    raise RuntimeError('tab changed')
                with lock:
                    engine.beat(clock())
                    ms=time.time_ns()//1000000
                    engine.submit(Command(side,'normal',ms,ms+240,(Step(120,target(PLANS[side][1])),)),clock())
                start=clock()
                while clock()-start<.85:
                    with lock:
                        engine.beat(clock())
                        if not engine.armed:
                            raise RuntimeError(engine.reason)
                        if engine.active and (highlight(s.latest.image,scene)!=sel or changed(signature(f.image),signature(s.latest.image))):
                            engine.cancel()
                    time.sleep(.009)
                f=frame(s)
                sel=highlight(f.image,'options')
                row['tabs'].append([side,sel,list(buttons(f.image))])
                if idx>=1 and sel==current:
                    break
            f,scene,sel,text=check(s,ocr,op)
            if required_hint not in buttons(f.image):
                raise RuntimeError('no Xbox hint')
        if op=='scroll_video':
            row['pages']=[]
            for idx in range(18):
                if idx:
                    f,scene,sel,text=check(s,ocr,op)
                if clock()-f.start>.15 or Path(s.process.exe())!=GAME or not valid():
                    raise RuntimeError('stale scroll')
                with lock:
                    engine.beat(clock())
                    ms=time.time_ns()//1000000
                    engine.submit(Command('down','normal',ms,ms+210,(Step(90,target('DOWN')),)),clock())
                start=clock()
                while clock()-start<.38:
                    with lock:
                        engine.beat(clock())
                        if not engine.armed:
                            raise RuntimeError(engine.reason)
                        if engine.active and changed(signature(f.image),signature(s.latest.image)):
                            engine.cancel()
                    time.sleep(.008)
                current=frame(s)
                if not title_is(current.image,'graphics',(.063,.275,.166,.376)):
                    raise RuntimeError('page changed')
                if idx in (4,7,10,13,16,17):
                    row['pages'].append(save(current.image,'quality'+str(idx)).name)
            return
        if Path(s.process.exe())!=GAME or not valid() or clock()-f.start>.100:
            raise RuntimeError('stale approval')
        action=target(PLANS[op][1])
        before=signature(f.image)
        with lock:
            engine.beat(clock())
            ms=time.time_ns()//1000000
            t=clock()
            engine.submit(Command(op,'normal',ms,ms+240,(Step(105,action),)),t)
        times=[]
        last=f.number
        first=None
        while clock()-t<1.4:
            now=clock()
            if op in ('stop_test','focus_test') and now-t>.040 and 'fault' not in row:
                row['fault']=now
                (fault if op=='stop_test' else focus_fault).set()
            with lock:
                if not engine.armed:
                    break
                engine.beat(clock())
                new=s.latest
                if new and new.number!=last:
                    last=new.number
                    selected=highlight(new.image,scene)
                    if selected!=sel or changed(before,signature(new.image)):
                        if first is None:
                            first=(new.start-t)*1000
                        engine.cancel()
                if not engine.active and not times:
                    times.append(clock())
            time.sleep(.004)
        row.update(visual_change_ms=first,reason=engine.reason,neutral=engine.state==NEUTRAL)
        if engine.armed:
            row['connected_frame']=save(f.image,op+'_connected').name
            after=frame(s)
            row['post']=save(after.image,op+'_post').name
            row['after']=highlight(after.image)
            row['ocr_after']=identify(ocr,after)[2][:225]
    finally:
        stop.set()
        if watcher.is_alive():
            watcher.join(4)
        with lock:
            if engine.armed:
                engine.stop('complete')
        row['cleanup']=pad.cleanup
        row['released']=not pad.connected and engine.state==NEUTRAL
        reader.close()
        if 't' in locals():
            pressed=next((ts for ts,v in reader.seen if ts>=t and v==xbox_values(action)),None)
            if pressed is not None:
                row['xinput_ms']=(pressed-t)*1000
                neutral=next((ts for ts,v in reader.seen if ts>pressed and v==ZERO),None)
                if neutral:
                    row['neutral_ms']=(neutral-row.get('fault',t))*1000
    if s.focused() and not emergency():
        after=frame(s,clock()+.55)
        row['detached_frame']=save(after.image,op+'_detached').name
        cv2.imwrite(str(OUT/'preview.jpg'),cv2.resize(after.image,(960,540)))


def main(op):
    if op not in PLANS:
        raise ValueError(op)
    OUT.mkdir(exist_ok=True,parents=True)
    row={'op':op,'at':stamp()}
    ocr=LocalOCR('windows')
    try:
        with Source(30) as s:
            # Warm OCR before the hardware lease begins.
            identify(ocr,frame(s))
            probe(s,ocr,op,row)
    finally:
        print(row,flush=True)
        with (OUT/'pad.jsonl').open('a',encoding='utf8') as stream:
            print(json.dumps(row,ensure_ascii=False),file=stream)


if __name__=='__main__':
    main(sys.argv[1])
