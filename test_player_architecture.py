"""Offline only. No real game, device, voice, model or formal memory access."""
import json
import queue
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import cv2

from play import formal
from play.decision_events import Gate, Observation
from play.formal_control import Controller
from play.player_backend import backend
from play.player_cost import Meter,usage_delta,price,FIELDS
from play.player_request import restore_box
from play.subscription import Server,Pause
from test_formal_loop import World,NoOCR,GOOD,sandbox
from controller.actions import NEUTRAL
from controller.backends import Simulated
from vision.capture import Frame


def answer(action='WALK',confidence=.96):
    return dict(goal='探索通路',scene='explore',memory='可见通路',confidence=confidence,
                commentary='',direction='U',category='space',action=action,box=[],
                button='NONE',armed='NONE',prior='unknown')


class Scroll(World):
    def __init__(self):
        super().__init__()
        rng=np.random.default_rng(98)
        self.texture=cv2.GaussianBlur(rng.integers(0,255,(288,512,3),dtype=np.uint8),(5,5),1)
        self.body=self.texture[:,220:292].copy()
        self.speed=0
        self.begin=time.perf_counter()
        self.cache=-1
        self.lock=threading.Lock()

    def write(self,value):
        Simulated.write(self,value)
        self.trace.append((time.perf_counter(),value))
        if any(value.left) and not self.speed:
            self.speed=time.perf_counter()

    @property
    def latest(self):
        with self.lock:
            t=time.perf_counter()
            k=int((t-self.begin)*30)
            if k!=self.cache:
                self.cache=k
                x=int((t-self.speed)*48) if self.speed else 0
                img=np.roll(self.texture,x,axis=1)
                img[:,220:292]=self.body
                image=cv2.resize(img,(1920,1080))
                self.picture=Frame(k,0,t,image,(0,0),(1920,1080),0)
            return self.picture


class Script:
    meta={'quota':GOOD}
    def __init__(self,delay=0):
        self.delay=delay
        self.views=[]
        self.end=None

    def decide(self,view,deadline,log,*,reserve,image,contract):
        n=reserve()
        self.views.append((view['reason'],view['image'],image is not None))
        log('request',n=n,model='offline',effort='low')
        d=answer(confidence=.95 if self.delay else .6)
        if self.delay and n==2:
            self.begin=time.perf_counter()
            time.sleep(self.delay)
            self.end=time.perf_counter()
        if n>2:
            raise AssertionError('unexpected third request')
        log('reply',n=n,usage=dict(zip(FIELDS,(150,50,30,7))),elapsed=.1,answer=d)
        return d,.1


def exercise(world,player,events,ticks,limit=14):
    start=time.perf_counter()
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
        root=Path(tmp)
        with sandbox(root,world,player,events) as journal, Controller(world,lambda:False,root/'stop') as pad:
            original=pad.steer
            def sample(*args):
                result=original(*args)
                if result:
                    ticks.append(time.perf_counter())
                return result
            pad.steer=sample
            def stop():
                return player.end is not None or time.perf_counter()-start>limit
            formal.run_loop(world,pad,journal,player,NoOCR(),stop,lambda **x:events.append(x),
                            lambda:(False,.3,30),queue.Queue(1))


class Tests(unittest.TestCase):
    def test_async_scroll(self):
        player=Script(5.1)
        events,ticks=[],[]
        world=Scroll()
        exercise(world,player,events,ticks)
        self.assertIsNotNone(player.end)
        during=[t for t in ticks if player.begin<t<player.end]
        hz=len(during)/(player.end-player.begin)
        self.assertGreater(hz,15)
        self.assertLess(hz,30)
        self.assertFalse(any(v==NEUTRAL for t,v in world.trace if player.begin<t<player.end))
        self.assertEqual(world.state,NEUTRAL)
        result=next(e['feedback'] for e in events if e.get('event')=='nav_end')
        self.assertGreater(result['moving_ms'],4000)
        print('ASYNC',player.views,len(during),round(hz,2),'Hz max gap ms',
              round(max(np.diff([player.begin]+during+[player.end]))*1000,1),result,flush=True)

    def test_two_rejections(self):
        events=[]
        player=Script()
        world=World()
        with self.assertRaisesRegex(Pause,'连续两轮'):
            exercise(world,player,events,[])
        self.assertFalse(world.trace)
        self.assertEqual(player.views,[('initial','full',True),('executor_review','json',False)])
        self.assertEqual([x['progress'] for x in events if x.get('event')=='model_outcome'],[False,False])
        self.assertTrue(any(e.get('repeat') for e in events))

    def test_long_wait_expires_safely(self):
        player=Script(14)
        events,ticks=[],[]
        world=Scroll()
        exercise(world,player,events,ticks,limit=22)
        self.assertIsNotNone(player.end)
        result=next(e['feedback'] for e in events if e.get('event')=='nav_end')
        self.assertEqual(result['reason'],'expired')
        # It outlives its own 7.6 s plan while the player thinks, but never the hard limit.
        self.assertGreater(result['ms'],10500)
        self.assertLess(result['ms'],12300)
        self.assertEqual(world.state,NEUTRAL)
        self.assertGreater(player.end-world.trace[-1][0],2)
        self.assertTrue(any(e.get('event')=='model_outcome' and e['executed'] and e['progress']
                            for e in events))
        print('LONG_WAIT',result,'neutral before reply',round(player.end-world.trace[-1][0],2))

    def test_urgent_interrupt(self):
        srv=Server()
        srv.thread='test'
        srv.effort='low'
        srv.meta={'quota':GOOD}
        srv.refresh=lambda deadline:GOOD
        def start(*a):
            srv.interrupt.set()
            return {'turn':{'id':'running'}}
        srv.rpc=start
        calls=[]
        srv.send=calls.append
        srv.inbox.put(dict(method='turn/completed',params={'turn':{'status':'interrupted','id':'running'}}))
        meter=Meter(lambda **row:None)
        with self.assertRaisesRegex(Pause,'superseded'):
            srv.decide(dict(options=['WAIT']),time.perf_counter()+1,meter.logger('test','json'),reserve=lambda:1)
        self.assertEqual([r['method'] for r in calls],['turn/interrupt'])
        self.assertEqual(calls[0]['params']['turnId'],'running')
        self.assertFalse(meter.pending)

    def test_oscillating_ocr_and_idle_animation(self):
        g=Gate()
        f=World().latest
        first=Observation.from_frame(f,'物品',{},0)
        other=Observation.from_frame(f,'',{},0)
        g.mark(first,0)
        g.record(answer(),False,False,'rejected')
        g.mark(other,1)
        g.record(answer(),False,False,'rejected')
        first.image[40:60,65:94]=255
        self.assertEqual(g.route(first,2),('fault','none'))
        self.assertEqual(g.route(Observation.from_frame(f,'限时选择',{},0),2),('urgent','full'))

    def test_routing(self):
        g=Gate()
        f=World().latest
        obs=lambda text='',card={}:Observation.from_frame(f,text,card,0)
        g.mark(obs(),0)
        g.record(answer('WAIT')|{'scene':'dialogue'},False,False,'dialogue')
        self.assertIsNone(g.route(obs(),90))
        self.assertEqual(g.route(obs('新字幕'),2)[1],'json')
        self.assertEqual(g.route(obs('',{'text':'教学按住RT'}),2)[1],'crop')
        self.assertEqual(g.route(obs('限时选择10'),.02),('urgent','full'))
        g.mark(obs('限时选择10'),.02)
        self.assertIsNone(g.route(obs('限时选择9'),1))
        self.assertEqual(g.route(obs('对话选项变化'),.04)[0],'urgent')
        self.assertTrue(np.allclose(restore_box({'box':[0,0,1,1]},'crop')['box'],[.6,.045,.99,.32]))

    def test_usage(self):
        base=dict(zip(FIELDS,[1000,800,100,40]))
        nxt=dict(zip(FIELDS,[1500,1100,160,50]))
        self.assertIsNone(price(usage_delta({'total':base},None)[0]))
        diff,_=usage_delta({'total':nxt},base)
        self.assertEqual(list(diff.values()),[500,300,60,10])
        self.assertAlmostEqual(price(diff),.000515)
        self.assertIsNone(price(usage_delta({'total':base},nxt)[0]))
        self.assertEqual(usage_delta({'total':nxt,'last':base},base)[0],base)
        events=[]
        meter=Meter(lambda **x:events.append(x))
        log=meter.logger('initial','full')
        log('request',n=1,model='fixture',effort='low')
        for _ in range(2):
            log('reply',n=1,elapsed=5,usage=diff)
        meter.finish(1,True,True,'observed')
        self.assertEqual(meter.tokens,560)
        self.assertAlmostEqual(meter.usd,.000515)
        self.assertEqual(len([e for e in events if e.get('event')=='model_outcome']),1)

    def test_server_events(self):
        srv=Server()
        srv.thread='t'
        srv.effort='low'
        srv.meta={'quota':GOOD}
        srv.refresh=lambda deadline:GOOD
        srv.rpc=lambda *args:{'turn':{'id':'one'}}
        for n in [80,150,150]:
            srv.inbox.put(dict(method='thread/tokenUsage/updated',params=dict(threadId='t',turnId='one',
                tokenUsage={'last':dict(zip(FIELDS,(n,50,30,10)))})))
        srv.inbox.put(dict(method='item/completed',params={'item':{'type':'agentMessage',
                    'text':json.dumps(dict(action='WAIT',goal='看',memory='',commentary=''))}}))
        srv.inbox.put(dict(method='turn/completed',params={'turn':{'status':'completed','id':'one'}}))
        meter=Meter(lambda **row:None)
        srv.decide(dict(options=['WAIT']),time.perf_counter()+1,meter.logger('test','json'),reserve=lambda:1)
        self.assertEqual(meter.tokens,180)
        with self.assertRaisesRegex(Pause,'timeout'):
            srv.decide(dict(options=['WAIT']),time.perf_counter()+.5,meter.logger('timeout','json'),reserve=lambda:2)
        self.assertEqual(meter.unknown,1)

    def test_backend_off(self):
        with self.assertRaises(Pause):
            backend(lambda:False,Path.cwd(),name='openai_api')

    def test_log_replay(self):
        path=Path('private-local/formal/handoff-20261228-125807-304678+0800.jsonl')
        if not path.is_file():
            self.skipTest('private log unavailable')
        rows=[json.loads(line) for line in path.read_text('utf8').splitlines()]
        tail=rows[next(i for i,r in enumerate(rows) if 'decision' in r and r['turn']==54):]
        self.assertFalse(any(r.get('event')=='input' for r in tail))
        g=Gate()
        obs=Observation.from_frame(World().latest,'',{},0)
        requests=[]
        for r in tail:
            if 'decision' not in r:
                continue
            route=g.route(obs,r['elapsed'])
            if not route or route[0]=='fault':
                continue
            requests.append(route)
            g.mark(obs,r['elapsed'])
            g.record(dict(goal=r['goal'],action=r['status'].split()[-1],scene=r['game']),False,False,'replay')
        self.assertEqual(requests,[('initial','full'),('executor_review','json')])
        print('REPLAY',sum('decision' in r for r in tail),requests,'assuming unchanged frames')

