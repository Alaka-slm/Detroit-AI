"""Offline regression tests. No speaker, model request or OS-level input."""
import json
import tempfile
from pathlib import Path
import unittest
import numpy as np

from play.main import check_action,parse,signature,outdated_departure
from play.harbor import Harbor,effect
from play.subscription import allocate,guard,validate,Pause,quota
from play.core import frame
from qte.detect import Detector
from controller.actions import State


class Phase8(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir='.')
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)

    def test_hard_cap_across_restarts(self):
        for i in range(10):
            self.assertEqual(i+1,allocate(self.root/'limit.db',200))
        with self.assertRaises(Pause):
            allocate(self.root/'limit.db',200)

    def test_quota(self):
        for value in [{},{'ordinary':False,'primary':{'usedPercent':8}},
                      {'secondary':{'usedPercent':96}},{'primary':{'usedPercent':95}}]:
            with self.assertRaises(Pause):
                guard(value)
        guard(quota({'ordinaryUsageAllowed':True,'rateLimits':{'primary':{'usedPercent':20},'secondary':{'usedPercent':20}}}))

    def test_invalid(self):
        data=dict(action='B',goal='查找',memory='猜想',commentary='')
        self.assertEqual(validate(json.dumps(data),'AB'),data)
        for value in ('{','null',json.dumps(dict(data,tool='file')),json.dumps(dict(data,action='X'))):
            with self.assertRaises(Pause):
                validate(value,'AB')

    def test_deadline_and_redraw(self):
        im=np.zeros((920,960,3),np.uint8)
        first=signature(im)
        im[485,30]=1
        check_action(1,2,first,signature(im))
        im[650,30]=1
        with self.assertRaises(Pause):
            check_action(1,2,first,signature(im))
        with self.assertRaises(Pause):
            check_action(2,2,first,first)

    def test_story_branches(self):
        self.assertNotEqual(effect([{}]*7,'A',True),effect([{}]*7,'B',True))
        self.assertNotEqual(effect([],'A',True),effect([],'A',False))
        history=[dict(key='B',result='上一条观察')]*2
        self.assertNotEqual(effect(history,'A',True),effect(history,'X',True))

    def test_interrupted_leg_not_reissued(self):
        path=self.root/'sim.json'
        sim=Harbor(path)
        sim.advance(State(buttons=frozenset('A')))
        self.assertIsNotNone(sim.travel)
        resumed=Harbor(path)
        self.assertIsNone(resumed.travel)
        self.assertEqual(len(resumed.state['history']),1)
        self.assertIn('未取得',resumed.state['history'][0]['result'])

    def test_unreadable(self):
        for value in [None,{'text':[]}]:
            with self.assertRaises(Pause):
                parse(value,[])

    def test_departure_after_arrival(self):
        self.assertTrue(outdated_departure('先去看看档案里有没有乘船记录。'))
        self.assertFalse(outdated_departure('渡船已经靠岸，再问问诊所需要什么。'))

    def test_timed_out_press_does_not_enter_next_page(self):
        sim=Harbor(self.root/'sim.json')
        for _ in range(5):
            sim.commit('A',True)
        sim.state['deadline']=1
        sim.advance(State(buttons=frozenset('A')))
        self.assertEqual(len(sim.state['history']),6)
        self.assertEqual(sim.state['history'][-1]['key'],'-')

    def test_visual_badges(self):
        sim=Harbor(self.root/'sim.json')
        hits=Detector().read(frame(1,sim.screen()[480:]))
        self.assertEqual([x.label for x in sorted(hits,key=lambda h:h.box[1]) if x.accepted],list('ABX'))


if __name__=='__main__':
    unittest.main()
