"""Regression coverage for the formal boundary and durable decisions."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from adapt.isolation import scoped, fresh
from adapt.saves import ROOT
from play.formal_policy import Feedback, Kind, PauseControl, Cadence, resources, safe_template
from play.formal_state import Journal
from play.subscription import guard, Pause


class FormalSafety(TestCase):
    def test_resume_retains_pending_and_refuses_repeat(self):
        with TemporaryDirectory(dir=ROOT) as home, patch('adapt.isolation.PRIVATE',Path(home)):
            uid=fresh('formal')
            with scoped('formal',uid) as memory:
                journal=Journal(memory)
                journal.save(goal='目标',pending='待确认',adaptation={'speed': 'unknown'})
                journal.begin_action('choice')
                self.assertEqual(journal.reserve(),1)
            with scoped('formal',uid) as memory:
                journal=Journal(memory)
                self.assertEqual(journal.data['actions']['choice'],'pending_reobserve')
                self.assertEqual(journal.restore_view()['pending'],'待确认')
                self.assertEqual(journal.reserve(),2)
                with self.assertRaises(RuntimeError):
                    journal.begin_action('choice')

    def test_feedback_separate_acks_and_retry(self):
        for kind in Kind:
            f=Feedback('id',kind,'scene',12,50,True,True)
            self.assertFalse(f.visible)
            self.assertFalse(f.acknowledge(frame=12,at=51,expected=True,scene='scene',trusted=True))
            self.assertFalse(f.acknowledge(frame=13,at=51,expected=True,scene='scene',trusted=False))
            self.assertEqual(f.may_retry(scene='scene',frame=14,at=52.1,fresh=True,safe=True),
                             kind==Kind.MOVEMENT)
            self.assertTrue(f.acknowledge(frame=13,at=51,expected=True,scene='scene',trusted=True))
            self.assertFalse(f.may_retry(scene='scene',frame=14,at=53,fresh=True,safe=True))

    def test_pause_expiry_and_confirmation(self):
        for expiry in (False,True):
            pause=PauseControl()
            neutral,start=Mock(),Mock()
            args=dict(neutral=neutral,send_start=start,foreground=True,verified=True,
                      allowed=True,frame=17,now=10)
            self.assertFalse(pause.request(**args,f12=True))
            start.assert_not_called()
            self.assertFalse(pause.request(**(args | {'verified':False}),f12=False))
            self.assertTrue(pause.request(**args,f12=False))
            self.assertFalse(pause.request(**args,f12=False))
            start.assert_called_once()
            self.assertIn('未确认',pause.observe(now=10.1,frame=17,scene='pause',
                                                  trusted=True,foreground=True,f12=False))
            result=pause.observe(now=13 if expiry else 11,frame=18,scene='pause',
                                 trusted=True,foreground=True,f12=False)
            self.assertIn('未确认' if expiry else '已确认',result)

    def test_quota_windows(self):
        for p,s in [(95,10),(10,95),(float('nan'),5),(False,90),(-1,5)]:
            with self.assertRaises(Pause):
                guard({'ordinary': True,'primary':{'usedPercent':p},'secondary':{'usedPercent':s}})
        guard({'ordinary':True,'primary':{'usedPercent':94.9}})

    def test_resources_and_cadence(self):
        self.assertFalse(resources(4910,45).dynamic_voice)
        self.assertTrue(resources(5900,45).dynamic_voice)
        self.assertFalse(resources(1200,45,True).dynamic_voice)
        self.assertFalse(resources(5900,95).dynamic_voice)
        self.assertEqual(resources(1200,99).fps,30)
        c=Cadence()
        self.assertTrue(c.ready(1,22,10))
        c.sent(1,10)
        self.assertFalse(c.ready(1,22,80))
        self.assertFalse(c.ready(2,22,20))
        self.assertTrue(c.ready(2,22,32))

    def test_template_rejects_large_crop(self):
        image=np.zeros((1080,1920,3),np.uint8)
        self.assertTrue(safe_template(image,(.5,.5,.52,.52)).startswith(b'\x89PNG'))
        for box in ((0,0,1,1),(.5,.5,.51,float('inf'))):
            with self.assertRaises(ValueError):
                safe_template(image,box)
