"""The production entry with isolated pixels, audio sink, SQLite and bus, never ViGEm."""
from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from commentary.memory import Memory
from controller.actions import NEUTRAL
from controller.backends import Simulated, xbox_values
from play import formal
from play.formal_actions import blocked, execute, repeated, signature
from play.formal_state import Journal, PERSONA
from play.formal_control import Controller
from play.subscription import guard, quota, remaining, Pause, Server, allocate
from vision.capture import Frame

GOOD=dict(ordinary=True,primary=dict(usedPercent=15),secondary=dict(usedPercent=2))
ROOT=Path(__file__).resolve().parent/'private-local'/'simulation'/'formal-loop'
PROMPT=(750,400,800,480)
CUES=('MOVE','LOOK','APPROACH','INTERACT','CHOOSE','QTE','MOVE','STOP')


class World(Simulated):
    def __init__(self,online=False):
        super().__init__()
        self.online=online
        self.closed=threading.Event()
        self.number=self.stage=self.opens=self.closes=0
        self.trace=[]
        self.image=None
        self.offset=0
        self.pushed=None
        self.render()
        self.in_focus=True

    def render(self):
        img=np.full((1080,1920,3),(40,55,74),np.uint8)
        if self.online:
            cv2.putText(img,'BEACON WALK',(110,135),0,2,(230,230,230),4)
            cv2.putText(img,'GOAL: Reach the glowing beacon',(110,235),0,1.6,(230,230,230),3)
            cv2.putText(img,'Left stick: move     You: blue circle',(110,310),0,1.3,(240,245,250),3)
            cv2.line(img,(200,650),(1700,650),(100,100,100),8)
            cv2.circle(img,(1500,650),120,(15,210,245),-1)
            cv2.circle(img,(420+min(self.stage,6)*180,650),82,(255,120,20),-1)
            if self.stage>=6:
                cv2.putText(img,'BEACON REACHED',(460,940),0,2,(220,240,240),5)
        else:
            for i in range(19):
                x=40+(i*95+self.stage*4+self.offset)%1805
                cv2.rectangle(img,(x,200),(x+47,898),(56,90,100),-1)
            cv2.putText(img,str(self.stage)+' '+CUES[self.stage],(90,140),0,2.8,(240,240,230),6)
            for i in range(6):
                cv2.circle(img,(900+35*(i%3),475+54*(i//3)),12,(200,180,80),4)
            if self.stage in (3,4,5,7):
                key={3:'X',4:'Y',5:'A',7:'A'}[self.stage]
                cv2.rectangle(img,(1440,432),(1536,518),(10,20,10),-1)
                cv2.putText(img,key,(1458,501),0,2.1,(250,250,240),6)
        self.image=img

    def open(self):
        self.opens+=1
        super().open()

    def close(self):
        self.closes+=1
        super().close()

    def write(self,value):
        super().write(value)
        if value==NEUTRAL:
            return
        op=next(iter(value.buttons),'LOOK' if any(value.right) else 'MOVE')
        self.trace.append(op)
        if self.online:
            if value.left[0]>.35:
                self.stage+=1
        elif self.stage<7 and op==('MOVE','LOOK','MOVE','X','Y','A','MOVE')[self.stage]:
            self.stage+=1
        self.render()

    def scroll(self):
        """The scenery moves past while either stick is held, as it does in the game."""
        now=time.perf_counter()
        if any((*self.state.left,*self.state.right)) and not self.online:
            if self.pushed is None:
                self.pushed=now-self.offset/50
            if int((now-self.pushed)*50)-self.offset>=4:
                self.offset=int((now-self.pushed)*50)
                self.render()
        else:
            self.pushed=None

    @property
    def latest(self):
        self.scroll()
        self.number+=1
        return Frame(self.number,0,time.perf_counter(),self.image,(0,0),(1920,1080),0)

    def valid(self):
        return not self.closed.is_set()

    def focused(self):
        return self.in_focus

    def __enter__(self):
        return self

    def __exit__(self,*a):
        self.closed.set()


class Offline:
    meta={'quota':GOOD}
    def __init__(self):
        self.views=[]

    def decide(self,view,deadline,log,*,reserve,image,contract):
        reserve()
        self.views.append(view)
        # Identify the visible cue in the PNG, never read the running world's stage.
        pic=cv2.imread(str(image))
        title=pic[:180]
        def same(i):
            w=World()
            w.stage=i
            w.render()
            return np.array_equal(w.image[:180],title)
        i=next(i for i in range(len(CUES)) if same(i))
        d=dict(action=CUES[i],scene={4:'dialogue',5:'mechanical'}.get(i,'explore'),
               direction='U',button={3:'X',4:'Y',5:'A'}.get(i,'NONE'),
               armed='A' if i==6 else 'NONE',confidence=.98,category='space',
               box=[440,400,560,560] if i==2 else list(PROMPT) if 3<=i<=5 else [],
               prior='confirmed' if i else 'unknown',goal='检查灯塔',memory='观察到 '+CUES[i],
               commentary='前面有点亮。')
        if d['action']=='STOP':
            d['category']='chapter'
            d['memory']='模拟全剧结束'
        return contract.parse(json.dumps(d)),.01


class NoOCR:
    def read(self,f):
        return [],0


@contextmanager
def sandbox(root,world,player,events):
    db=Memory(root/'simulation.sqlite3','simulation/audit')
    journal=Journal(db)
    def read(ctrl,slot):
        return (0,xbox_values(world.state)) if slot==0 and world.connected else (1167,())
    @contextmanager
    def connection(uid,stop):
        if player is not None:
            yield journal,player
        else:
            with Server(stop,workspace=root/'empty') as srv:
                srv.start(PERSONA,('low',))
                original=srv.decide
                def bounded(*args,**kw):
                    if journal.data['turn']>=3:
                        raise Pause('isolated_cap')
                    def reserve():
                        allocate(ROOT/'real-turns.sqlite3',cap=3)
                        return journal.reserve()
                    kw['reserve']=reserve
                    d,lag=original(*args,**kw)
                    events.append(dict(action=d['action'],scene=d['scene'],direction=d['direction'],
                                       confidence=d['confidence'],seconds=lag,model=srv.meta['model'],
                                       effort=srv.effort,feedback=args[0]['checkpoint'].get('feedback')))
                    print(events[-1],flush=True)
                    return d,lag
                srv.decide=bounded
                yield journal,srv
    with ExitStack() as s:
        s.callback(db.close)
        for key,value in dict(wait_foreground=lambda stop:world,
                session_id=lambda:'isolated',select=lambda mode:'isolated',connect=connection,
                Output=lambda:nullcontext(None),LATCH=root/'stop').items():
            s.enter_context(patch.object(formal,key,value))
        if player is not None:
            s.enter_context(patch.object(formal,'quota_status',return_value=(GOOD,True)))
            s.enter_context(patch.object(formal,'LocalOCR',return_value=NoOCR()))
        s.enter_context(patch.object(formal,'identify',side_effect=[('pause',None,''),('unknown',None,'')]))
        s.enter_context(patch('play.formal_control.ForegroundXbox',return_value=world))
        s.enter_context(patch.object(Controller,'read',read))
        yield journal


def run(world,player,events):
    ROOT.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        root=Path(tmp)
        with sandbox(root,world,player,events) as journal:
            try:
                formal.formal_run('resume',formal.emergency,lambda **kw:events.append(kw),
                                  lambda:(False,.35,15))
            except Pause as exc:
                if str(exc)!='isolated_cap':
                    raise
            return journal.mem.restore()


class LoopTests(unittest.TestCase):
    def test_local_objective_requires_explicit_safe_instruction(self):
        from play.tutorial import query_trigger
        self.assertEqual(query_trigger(dict(text='教学按住RT查询任务目标',keys=['RT'])),'RT')
        for text in ('按住RT','按住RT攻击','按住LT选择目标','按住RT查询任务目标或开枪'):
            self.assertIsNone(query_trigger(dict(text=text,keys=['RT'])))

    def test_shifted_icon_and_different_action(self):
        from play.formal_actions import matches, pulse
        world=World()
        world.stage=3
        world.render()
        before=world.latest
        moved=replace(before,image=np.roll(before.image,6,axis=1))
        box=[v/1000 for v in PROMPT]
        self.assertTrue(matches(before,moved,box))
        world.stage=4
        world.render()
        self.assertFalse(matches(before,world.latest,box))
        self.assertEqual(pulse('HOLD:RT').rt,1)
        self.assertEqual(pulse('LB+RB').buttons,{'LB','RB'})

    def test_no_false_running_when_capture_or_decisions_stop(self):
        import os
        from datetime import datetime
        from play.formal_status import check
        now=time.time()
        def event(age,**fields):
            at=datetime.fromtimestamp(now-age).astimezone().strftime('%Y%m%d-%H%M%S-%f%z')
            return dict(at=at,**fields)
        beat=dict(event='heartbeat',pid=os.getpid(),foreground=True,enabled=True,
                  connected=True,controller='armed',age_ms=22,server=True,turn=2)
        rows=[event(9,decision='a',turn=1),event(4,decision='b',turn=2,status='WALK'),
              event(3,frame=90,**beat),event(2,event='observation'),event(1,frame=130,**beat)]
        self.assertEqual(check(rows,now)['state'],'正在自主运行')
        for bad in (dict(frame=90),dict(connected=False),dict(server=False),dict(age_ms=400)):
            self.assertNotEqual(check(rows[:-1]+[rows[-1]|bad],now)['state'],'正在自主运行')
        self.assertNotEqual(check(rows[1:],now)['state'],'正在自主运行')
        self.assertNotEqual(check(rows,now+8)['state'],'正在自主运行')

    def test_gated_controller_neutralizes_loss_without_disconnecting_or_replaying(self):
        from controller.actions import State
        from play.formal_policy import Kind
        world=World()
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            root=Path(tmp)
            with sandbox(root,world,Offline(),[]), Controller(world,lambda:False,
                    root/'estop',gated=True) as pad:
                self.assertFalse(pad.valid())
                epoch=pad.focus_epoch
                self.assertTrue(pad.enable_output(epoch))
                pad.send('move',State(left=(0,1)),Kind.MOVEMENT,'explore',world.latest,
                         lambda:True,ms=600)
                world.in_focus=False
                deadline=time.monotonic()+1
                while pad.focus_epoch==epoch and time.monotonic()<deadline:
                    time.sleep(.005)
                self.assertFalse(pad.valid())
                self.assertTrue(world.connected)
                self.assertEqual(world.state,NEUTRAL)
                world.in_focus=True
                self.assertFalse(pad.enable_output(epoch))
                self.assertTrue(pad.enable_output(pad.focus_epoch))
                self.assertEqual(world.state,NEUTRAL)

    def test_halt_during_active_input(self):
        for fault in ('focus','F12','cancel'):
            w=World()
            with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
                root=Path(tmp)
                active=threading.Event()
                with sandbox(root,w,Offline(),[]), Controller(w,lambda:active.is_set() and fault=='F12',
                        root/'estop',lambda:active.is_set() and fault=='cancel') as pad:
                    from controller.actions import State
                    from play.formal_policy import Kind
                    pad.send('move',State(left=(0,1)),Kind.MOVEMENT,'explore',w.latest,lambda:True)
                    w.in_focus=fault!='focus'
                    active.set()
                    pad.worker.join(1)
                    self.assertTrue(pad.stopped())
                    self.assertFalse(w.connected)
                    self.assertEqual(w.state,NEUTRAL)
                    self.assertEqual((root/'estop').exists(),fault=='F12')

    def test_persistent_hint_is_not_a_new_decision(self):
        w=World()
        w.stage=4
        w.render()
        box=[v/1000 for v in PROMPT]
        prior=dict(box=box,pixels=signature(w.latest,box).tolist())
        self.assertTrue(repeated(w.latest,prior))
        w.stage=5
        w.render()
        self.assertFalse(repeated(w.latest,prior))

    def test_loop(self):
        w=World()
        player=Offline()
        events=[]
        result=run(w,player,events)
        self.assertEqual(w.stage,7,events)
        self.assertEqual(len(player.views),8)
        self.assertTrue(all(v['checkpoint'].get('feedback') or v['navigation']['active'] for v in player.views[1:]))
        self.assertEqual(w.trace[-2:],['MOVE','A'])
        self.assertEqual(w.trace.count('X'),1)
        self.assertEqual(w.trace.count('Y'),1)
        self.assertTrue(any('QTE抢占' in e.get('status','') for e in events))
        self.assertEqual((w.opens,w.closes,w.state),(1,1,NEUTRAL))
        self.assertGreater(len(result['entries']),1)
        self.assertEqual(result['checkpoint']['turn'],8)

    def test_quota_and_unknown(self):
        q=quota(dict(ordinaryUsageAllowed=True,rateLimitsByLimitId={'codex':GOOD}))
        self.assertEqual([remaining(q[k]) for k in ('primary','secondary')],[85,98])
        guard(q)
        for item in [None,{},dict(usedPercent=True),dict(usedPercent=95),dict(usedPercent=101)]:
            with self.assertRaises(Pause):
                guard(dict(q,secondary=item,credits_available=True))
        self.assertTrue(blocked('覆盖存档'))
        self.assertTrue(blocked('新故事'))
        with self.assertRaises(Pause):
            formal.formal_run('first',lambda:False,print,lambda:(True,.3,30))

    def test_expired_or_wrong_scene(self):
        w=World()
        f=w.latest
        d=dict(action='MOVE',scene='dialogue',confidence=1,box=[],direction='U')
        self.assertTrue(execute(d,f,w,None,None,lambda:False,None,{},print))
        f=replace(f,start=f.start-40)
        self.assertTrue(execute(dict(d,scene='explore'),f,w,None,None,lambda:False,None,{},print))
        self.assertFalse(w.trace)


if __name__=='__main__':
    import sys
    if sys.argv[1:]==['--online']:
        world=World(True)
        events=[]
        try:
            run(world,None,events)
        finally:
            print('outputs',world.trace,'stage',world.stage,'opens',world.opens,'closes',world.closes)
            (ROOT/'online.json').write_text(json.dumps(events,ensure_ascii=False,indent=2),encoding='utf8')
    else:
        unittest.main()
