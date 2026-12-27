import threading
import time
import unittest

import numpy as np

from commentary.live import VivianQueue
from commentary.queue import Line
from commentary.reactions import cue, records
from test_commentary import Player


class Blocked:
    def __init__(self):
        self.started = threading.Event()
        self.gate = threading.Event()

    def synthesize(self, text, voice, speed):
        assert voice=='Vivian' and speed==1.
        self.started.set()
        self.gate.wait(2)
        return np.zeros(4800), 24000


class VivianTests(unittest.TestCase):
    def setUp(self):
        self.synth, self.player = Blocked(), Player()
        self.stop = threading.Event()
        self.played = []
        bank = {'sudden':[('哎！',np.zeros(4800))], 'funny':[('哈！',np.zeros(4800))]}
        self.q = VivianQueue(self.synth,self.player,self.stop.is_set,self.played.append,bank)
        self.q.context('room',False)

    def tearDown(self):
        self.synth.gate.set()
        self.q.close()

    def offer(self, ttl=6):
        return self.q.submit(Line('这扇门刚刚开了。','analysis','room',time.monotonic()+ttl))

    def react(self,event='1',scene='room',kind='sudden',source='qte',age=0):
        return self.q.react(kind,event,scene,time.monotonic()-age,source)

    def test_cache_never_waits_for_inference(self):
        self.assertTrue(self.offer())
        self.assertTrue(self.synth.started.wait(.5))
        self.assertTrue(self.react())
        self.assertTrue(self.player.started.wait(.3))
        self.assertFalse(self.react())
        self.assertFalse(self.react('2'))
        self.stop.set()
        self.assertTrue(self.player.cancelled.wait(.4))
        self.assertTrue(self.q.stopped)
        self.stop.clear()
        self.assertFalse(self.react('3'))
        self.q.arm()
        self.synth.gate.set()
        self.q.worker.join(.05)
        self.assertEqual(self.player.calls,1)

    def test_scope_and_observation(self):
        self.assertFalse(self.react(age=2))
        self.assertFalse(self.react(scene='old'))
        self.assertFalse(self.react(source='model'))
        self.assertFalse(self.react(kind='funny'))
        self.assertTrue(self.offer())
        self.assertTrue(self.synth.started.wait(.5))
        self.q.context('elsewhere',False)
        self.q.context('room',False)
        self.synth.gate.set()
        time.sleep(.06)
        self.assertFalse(self.player.calls)
        self.assertEqual(self.q.stats['stale_generation'],1)

    def test_silent_prefetch_and_expiry(self):
        self.q.context('room',True)
        self.assertFalse(self.react())
        self.assertTrue(self.offer())
        self.assertTrue(self.synth.started.wait(.5))
        self.synth.gate.set()
        self.assertFalse(self.player.started.wait(.1))
        self.q.context('room',False)
        self.assertTrue(self.player.started.wait(.4))
        self.q.context('room',True)
        self.assertTrue(self.player.cancelled.wait(.3))

    def test_drop_expired(self):
        self.assertTrue(self.offer(.1))
        self.assertTrue(self.synth.started.wait(.5))
        self.synth.gate.set()
        self.assertFalse(self.player.started.wait(.3))
        self.assertFalse(self.offer(-1))

    def test_voice_and_bank(self):
        with self.assertRaises(ValueError):
            self.q.configure(voice='other',speed=1.,enabled=True,gain=.3,density='健谈型')
        items = list(records())
        self.assertEqual(len(set(t for k,g,t in items)),30)
        self.assertEqual(len(set(g for k,g,t in items)),11)
        self.assertEqual(len(cue(np.r_[np.zeros(24000),np.ones(1200)])),1200+1080)
