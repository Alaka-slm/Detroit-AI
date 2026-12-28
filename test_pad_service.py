"""No real device or game input. Verify resident and client safety boundaries."""
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from queue import SimpleQueue

from controller.actions import State, NEUTRAL
from controller.backends import Simulated
from controller.pad_service import Owner, MAX_STATE_NS, ZERO
from controller.resident_client import ResidentXbox


class ResidentTests(unittest.TestCase):
    def setUp(self):
        self.rows=[]
        self.pad=Simulated()
        self.front=True
        patches=[
            patch('controller.pad_service.Xbox',return_value=self.pad),
            patch('controller.pad_service.xinput',return_value=lambda _: (0,ZERO)),
            patch('controller.pad_service.emergency',return_value=False),
            patch('controller.pad_service.LATCH',SimpleNamespace(exists=lambda:False)),
            patch('controller.pad_service.Target',return_value=SimpleNamespace(foreground=lambda:self.front)),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.pad.open()
        self.owner=Owner(False,lambda event,**kw:self.rows.append((event,kw)),
                         SimpleNamespace(queue=SimpleQueue()))
        self.owner.slot=0

    def req(self,op,client='one',**kwargs):
        return self.owner.dispatch(client,dict(op=op,**kwargs))

    def packet(self,**kwargs):
        now=time.perf_counter_ns()
        return dict(issued=now,deadline=now+1_000_000_000,
                    buttons=['A'],lt=.5,rt=1,left=[.75,0],right=[0,-.2]) | kwargs

    def test_output_requires_fresh_lease_and_loses_focus(self):
        self.req('acquire',hwnd=42)
        with self.assertRaisesRegex(ValueError,'busy'):
            self.req('acquire',client='other',hwnd=42)
        report=self.packet()
        self.req('state',**report)
        self.assertEqual(self.pad.state,State(frozenset({'A'}),(.75,0),(0,-.2),.5,1))
        self.assertLessEqual(self.owner.action_deadline,report['issued']+MAX_STATE_NS)
        with self.assertRaisesRegex(ValueError,'stale'):
            self.req('state',**report)
        self.front=False
        self.owner.service_tick()
        self.assertEqual(self.pad.state,NEUTRAL)
        self.assertTrue(self.pad.connected)
        with self.assertRaisesRegex(ValueError,'revoked'):
            self.req('state',**self.packet())
        self.front=True
        self.req('acquire',client='other',hwnd=42)

    def test_expiry_independent_of_client_and_watchdog(self):
        self.req('acquire',hwnd=42)
        with self.assertRaisesRegex(ValueError,'stale'):
            self.req('state',**self.packet(issued=time.perf_counter_ns()-70_000_000))
        self.req('state',**self.packet())
        self.owner.action_deadline=time.perf_counter_ns()-1
        self.owner.service_tick()
        self.assertEqual(self.pad.state,NEUTRAL)
        self.assertEqual(self.owner.owner,'one')
        self.req('state',**self.packet())
        self.owner.watch_deadline=time.perf_counter()-1
        self.owner.service_tick()
        self.assertEqual(self.pad.state,NEUTRAL)
        self.assertIsNone(self.owner.owner)
        self.assertTrue(self.pad.connected)
        self.assertIn(('neutral',{'reason':'instruction_expired'}),self.rows)
        self.assertIn(('neutral',{'reason':'client_heartbeat_timeout'}),self.rows)

    def test_client_backend_restores_neutral_and_releases(self):
        requests=[]
        class Wire:
            def request(self,op,**kwargs):
                requests.append((op,kwargs))
                return {'slot':0}
            def close(self):
                pass
        with patch('controller.resident_client.Client',return_value=Wire()):
            proxy=ResidentXbox(lambda:True,hwnd=42)
            proxy.open()
            deadline=time.perf_counter()+.12
            proxy.prepare(deadline)
            proxy.write(State(left=(.4,0)))
            proxy.last_sent=0
            proxy.pulse(deadline)
            proxy.write(NEUTRAL)
            proxy.close()
        self.assertEqual([op for op,_ in requests],['acquire','state','state','neutral','release'])
        self.assertEqual(requests[1][1]['deadline'],int(deadline*1e9))
        self.assertFalse(proxy.connected)


if __name__=='__main__':
    unittest.main()

