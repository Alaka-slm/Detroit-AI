"""Unified phase 8A lifecycle. The only permitted surface is the original simulator."""
import argparse
import hashlib
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack

from commentary.queue import Line
from controller.backends import Simulated
from controller.engine import Engine
from qte.channel import Channel,Context
from qte.decisions import Timer
from qte.detect import Detector
from vision.capture import emergency
from .core import Hub,ROOT,frame,latest,clock
from .harbor import Surface
from .subscription import Server,Pause,validate

SCENE='雾港电台'
DEST={'档案':'folio','镜片':'lens','向导':'guide'}


def signature(image):
    if image.shape!=(920,960,3):
        raise Pause('screen_shape')
    # Countdown in the first line is allowed to change. All option pixels must match.
    return hashlib.sha256(image[530:].tobytes()).hexdigest()[:20]


def parse(state,hits):
    if not state or not state.get('text'):
        raise Pause('ocr_failed')
    rows=sorted(state['text'],key=lambda row:row['box'][1])
    if len(rows)<3 or any((r['confidence'] or 0)<.75 for r in rows):
        raise Pause('ocr_low_confidence')
    text=[r['text'] for r in rows]
    if '任务结束' in text[2] and not hits and '交班记录' in text[0]:
        return text[:3],{}
    if ('请选择' not in text[0] or not 2<=len(hits)<=3 or len(rows)!=len(hits)+3
            or len({h.label for h in hits})!=len(hits)):
        raise Pause('uncertain_options')
    options={}
    for hit,row in zip(hits,rows[3:]):
        if not hit.accepted or hit.label not in 'ABXY' or abs(sum(hit.box[1::2])-sum(row['box'][1::2]))>42:
            raise Pause('badge_mismatch')
        options[hit.label]=row['text']
    return text[:3],options


def check_action(now,deadline,prior,current):
    if now>=deadline:
        raise Pause('late_decision')
    if prior!=current:
        raise Pause('scene_changed')


def outdated_departure(text):
    return any(word in text for word in ('先去','这就去','准备去','正在赶往','还在路上','马上出发'))


class Mock:
    meta={'model':'本地模拟','effort':'无','quota':{}}

    def decide(self,view,deadline,log):
        idx=int(view['round'])%len(view['options'])
        key=list(view['options'])[idx]
        result=dict(action=key,goal='完成雾港演练',memory='本轮为模拟操作',
                    commentary='这一步，我想先试试'+view['options'][key]+'。')
        log('mock',answer=result)
        return result,0.


class Run:
    def __init__(self,real=False,folder=None,focus=lambda:True,stop=emergency,
                 gain=.34,interval=22,pace=15,announce=lambda **fields:None):
        self.real=real
        self.folder=folder or ROOT/('player' if real else 'demo-'+str(time.time_ns()))
        self.focus,self.stop,self.announce=focus,stop,announce
        self.gain,self.interval,self.pace=gain,interval,pace
        self.h=None
        self.cancel=threading.Event()
        self.reason='paused'
        self.spoken=-100.
        self.detector=Detector()
        self.duplicates=[]
        self.failures=0
        self.done=False

    def pause(self,reason='paused'):
        self.reason=reason
        self.cancel.set()
        if self.h:
            self.h.latch.set()
            self.h.neutral(reason)
            self.h.audio.stop()

    def check(self):
        if self.cancel.is_set():
            raise Pause(self.reason)
        if self.stop():
            raise Pause('F12')
        if not self.focus():
            raise Pause('focus_lost')
        self.h.check()

    def telemetry(self):
        h=self.h
        if clock()>=self.next_telemetry:
            sample=h.sample()
            h.log('sample',**sample)
            self.announce(stats=sample,elapsed=clock()-h.started,
                          memory=len(h.session.restored.get('entries',[])))
            self.next_telemetry=clock()+1

    def shot(self):
        self.check()
        img=self.world.render()
        self.h.number+=1
        self.announce(image=img)
        self.telemetry()
        return img

    def badges(self,img):
        return sorted(self.detector.read(frame(self.h.number,img[480:])),key=lambda h:h.box[1])

    def observe(self):
        h=self.h
        with h.audio.cv:
            h.audio.cancel_all()
        t=clock()
        img=self.shot()
        token=h.number
        digest=signature(img)
        badges=self.badges(img)
        region=img[480:].copy()
        region[150:,:94]=0
        latest(h.ocrq,(token,frame(token,region)))
        while clock()-t<6:
            self.check()
            if h.ocr_result and h.ocr_result[0]==token:
                break
            time.sleep(.02)
        else:
            raise Pause('ocr_timeout')
        state=h.ocr_result[1]
        text,options=parse(state,badges)
        # New dialogue is read from the rendered, OCR-verified question line.
        dialogue='：' in text[2] or ':' in text[2]
        visual=dict(status='ok',ui='dialogue' if dialogue else 'exploration',
                    subtitles=[text[2]] if dialogue else [],timed_event=state['timed_event'])
        h.session.observe(SCENE,visual)
        self.silence_until=clock()+2.2 if dialogue or state['timed_event'] else t
        h.log('gate',dialogue=dialogue,timed=state['timed_event'],quiet_for=max(0.,self.silence_until-clock()))
        self.announce(vision=' · '.join(text),action='观察文字和按键')
        timer=Timer().read(SCENE,digest,t,text=text[0])
        timed=timer.seconds is not None
        if len(options)==2 and not timed:
            raise Pause('uncertain_timer')
        deadline=t+min(30.,timer.seconds if timed else 30.)
        return digest,text,options,deadline,timed

    def store(self,key,text,event,kind='unverified',category='story',source='ocr',**checkpoint):
        done,ok=self.h.session.save([dict(key=key,text=text,kind=kind,category=category,
            confidence=1. if kind=='fact' else .85)],SCENE,source,event,checkpoint)
        if not done.wait(3) or not ok[0]:
            raise Pause('memory_commit_failed')

    def wait(self,end,watch=None):
        while clock()<end:
            self.check()
            if watch:
                watch()
            self.telemetry()
            time.sleep(min(.08,max(.001,end-clock())))

    def press(self,prior,options,choice,deadline):
        h=self.h
        img=self.shot()
        start=clock()
        hits=self.badges(img)
        check_action(clock(),deadline,prior,signature(img))
        with h.lock:
            engine=h.engine=Engine(Simulated(),self.focus,h.halted)
            engine.arm()
            try:
                ch=Channel(engine)
                ch.ingest(Context(SCENE,prior,deadline),hits,start,options={k:(k,) for k in options})
                if not ch.answer(SCENE,prior,choice):
                    raise Pause('choice_refused')
                if engine.backend.state.buttons!=frozenset([choice]):
                    raise Pause('controller_mismatch')
                self.check()
                self.world.advance(engine.backend.state)
                h.log('press',event=prior,key=choice,option=options[choice],ms=(clock()-start)*1000)
            finally:
                h.neutral('choice_end')

    def travel(self,target):
        h=self.h
        self.announce(action='导航并执行已选交互')
        def notify(p,f):
            self.check()
            self.announce(image=f.image,action='处理机械提示' if p.qte else '跟踪目标并移动')
            if p.qte:
                h.audio.react('sudden',str(f.number),SCENE,time.monotonic(),'qte')
            self.telemetry()
        try:
            result=h.walk(self.world,target,notify=notify)
            self.failures=0 if result=='complete' else self.failures+1
            if result in ('communication_timeout','scheduler_overrun','action_timeout','focus_lost','F12','frozen','human','emergency'):
                raise Pause(result)
            if self.failures>=2:
                raise Pause('navigation_repeated_failure')
        finally:
            self.world.release()

    def cycle(self,player,pool):
        h=self.h
        digest,text,options,deadline,timed=self.observe()
        event='view-'+digest
        restored=h.session.restored
        count=restored.get('checkpoint',{}).get('completed',0)
        if options and restored.get('checkpoint',{}).get('issued_view')==digest:
            raise Pause('repeated_scene')
        self.store(event,' '.join(text[1:]),event,visible=text,options=options,stage='observed')
        if not options:
            self.store('ending',text[1],event,category='chapter',stage='finished',completed=count,resume=None)
            self.announce(action='交班完成',goal=text[1])
            h.log('finish',completed=count,ending=text[1])
            self.done=True
            return
        self.duplicates=(self.duplicates+[digest])[-3:]
        if self.duplicates.count(digest)>=3:
            raise Pause('repeated_scene')
        brief=[dict(kind=e['kind'],text=e['text'][:110]) for e in restored.get('entries',[])
               if e['category'] in ('story','choice','stance')][-7:]
        view=dict(round=count+1,screen=text,options=options,previous_goal=restored.get('checkpoint',{}).get('goal'),
                  memory=brief,remaining_s=round(deadline-clock(),1) if timed else None)
        self.announce(action='等待本轮独立判断',meta=player.meta)
        future=pool.submit(player.decide,view,deadline,h.log)
        while not future.done():
            self.check()
            check_action(clock(),deadline,digest,signature(self.shot()))
            if clock()>self.silence_until and not timed:
                h.audio.context(SCENE,False)
            time.sleep(.12)
        response,delay=future.result()
        decision=validate(json.dumps(response),options)
        self.check()
        key=decision['action']
        self.announce(latency=delay,meta=player.meta,goal=decision['goal'],reason=decision['memory'],
                      action=options[key])
        self.press(digest,options,key,deadline)
        self.store('choice-'+digest,'本轮已发出：'+options[key],event,'fact','choice','observation',
                   completed=count+1,goal=decision['goal'],stage='issued',issued_view=digest,
                   last_choice=options[key],options={})
        if decision['memory'].strip():
            self.store('thought-'+digest,decision['memory'],event,'inference','stance','model',stage='issued')
        h.audio.context(SCENE,clock()<self.silence_until)
        now=time.monotonic()
        if decision['commentary'] and now-self.spoken>=self.interval:
            line=Line(decision['commentary'],'analysis',SCENE,now+22)
            accepted=h.audio.submit(line)
            if accepted:
                self.spoken=now
            h.log('offer',event=event,accepted=accepted,text=line.text)
        # Travel is authorised solely by the selected, OCR-read option.
        dest=DEST.get(options[key][-2:])
        if dest:
            self.travel(dest)
            if outdated_departure(decision['commentary']):
                # Invalidate unplayed departure remarks without cutting a QTE reaction.
                with h.audio.cv:
                    h.audio.scope+=1
                    h.audio.job=None
                    h.audio.pending=[item for item in h.audio.pending
                                     if getattr(item[3],'origin','')!='dynamic']
                    h.audio.cv.notify_all()
                h.log('withdraw_departure',event=event)
        # Fixed simulation dwell, independent of synthesis or playback readiness.
        def monitor():
            if clock()>=self.silence_until:
                h.audio.context(SCENE,False)
        self.wait(clock()+self.pace,monitor)

    def execute(self):
        self.folder.mkdir(exist_ok=True,parents=True)
        self.next_telemetry=0.
        result='stopped'
        with ExitStack() as resources:
            h=resources.enter_context(Hub(self.folder,self.gain,self.focus,
                  lambda:self.cancel.is_set() or self.stop()))
            self.h=h
            try:
                if h.session.restored.get('checkpoint',{}).get('stage')=='finished':
                    self.done=True
                    return 'finished'
                self.world=Surface(self.folder/'sim-private.json')
                resources.callback(self.world.close)
                player=Mock()
                if self.real:
                    player=resources.enter_context(Server(lambda:self.cancel.is_set() or h.halted()))
                    player.start()
                h.log('player',real=self.real,meta=player.meta)
                self.announce(meta=player.meta)
                pool=resources.enter_context(ThreadPoolExecutor(1))
                while not self.done:
                    self.cycle(player,pool)
                if self.real:
                    h.log('final_quota',quota=player.refresh())
                result='finished'
            except Exception as exc:
                if isinstance(exc,(Pause,InterruptedError)):
                    result=str(exc)
                else:
                    result=type(exc).__name__
                if self.cancel.is_set():
                    result=self.reason
                h.log('pause',reason=result)
                self.announce(action='安全暂停 · '+result)
            finally:
                h.neutral('shutdown')
                h.audio.stop()
                if not self.done:
                    receipt=h.session.save([],SCENE,'observation','pause',dict(resume=result))
                    receipt[0].wait(3)
                self.h=None
        return result


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--subscription',action='store_true')
    args=parser.parse_args()
    print(Run(args.subscription).execute(),flush=True)
