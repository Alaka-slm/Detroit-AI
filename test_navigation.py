"""Simulation-only regression tests. No external calls or system input."""
import ast
import json
from pathlib import Path
import unittest
import numpy as np
import cv2
from controller.actions import NEUTRAL
from navlab.evaluate import Trial, plan
from navigation.plan import validate
from navigation.route import route
from navigation.recovery import Recovery
from navigation.sight import Sight
from vision.capture import Frame


class NavigationTests(unittest.TestCase):
    def setUp(self):
        self.focus = True
        self.stop = False
        self.t = Trial(1000,focused=lambda:self.focus,stop=lambda:self.stop)
        self.t.step()
        self.p = self.t.pilot
        self.e = self.t.engine

    def tearDown(self):
        self.t.close()

    def send(self,*steps):
        self.p.interrupt("test")
        self.t.frame += 1
        self.e.tick()
        msg = plan(self.p.snapshot(),self.e.wall_ms(),"folio")
        msg["steps"] = list(steps)
        self.p.submit(msg)
        return msg

    def tick(self,n=1):
        for _ in range(n):
            self.t.frame += 1
            self.e.beat(self.e.clock())
            self.p.update(Frame(self.t.frame,self.e.wall_ms(),self.e.clock(),self.t.world.render(),
                                (0,0),(640,480),0))
            self.t.world.advance(self.e.state)

    def test_no_simulator_dependency(self):
        for path in Path("navigation").glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf8"))):
                if isinstance(node,ast.ImportFrom):
                    self.assertFalse((node.module or "").startswith("navlab"))
                if isinstance(node,ast.Import):
                    self.assertFalse(any(a.name.startswith("navlab") for a in node.names))

    def test_interrupt_and_no_resume(self):
        self.p.interrupt("test")
        self.t.world.zoom = 1
        self.tick(2)
        self.send(dict(op="EXPLORE_DIRECTION",angle=37,strength=.85,pixels=100))
        self.tick(2)
        self.assertTrue(any(self.e.state.left))
        self.t.world.qte = True
        self.tick()
        self.assertEqual(self.e.state.buttons,{"X"})
        self.assertEqual(self.e.state.left,(0,0))
        self.tick(2)
        self.assertFalse(self.p.steps)
        self.assertEqual(self.e.state,NEUTRAL)

    def test_f12_and_focus(self):
        self.stop = True
        self.t.world.qte = True
        self.tick()
        self.assertFalse(self.e.armed)
        self.assertEqual(self.e.reason,"F12")
        self.stop = False
        self.e.arm()
        self.focus = False
        self.tick()
        self.assertEqual(self.e.reason,"focus_lost")
        self.assertEqual(self.e.state,NEUTRAL)

    def test_scene_and_replay(self):
        old = self.send(dict(op="WAIT",ms=550))
        self.t.world.scene += 1
        self.tick()
        self.assertFalse(self.p.steps)
        self.assertEqual(self.e.state,NEUTRAL)
        with self.assertRaises(ValueError):
            self.p.submit(old)
        self.assertEqual(len(self.p.memory.scenes),2)

    def test_dialogue_and_cutscene(self):
        for label in ("choice","dialogue","cutscene","blocked"):
            self.t.world.banner = ""
            self.tick()
            self.send(dict(op="WAIT",ms=500))
            self.t.world.banner = label
            self.tick()
            self.assertEqual(self.p.status,label)
            self.assertFalse(self.p.steps)
            self.assertEqual(self.e.state,NEUTRAL)

    def test_camera_change_drops_screen_direction(self):
        self.send(dict(op="EXPLORE_DIRECTION",angle=120,strength=.5,pixels=50))
        self.t.world.yaw = (self.t.world.yaw+1)%4
        self.tick()
        self.assertEqual(self.p.status,"replan")
        self.assertEqual(self.e.state,NEUTRAL)

    def test_unknown_and_unauthorized(self):
        wall = self.e.wall_ms()+1
        msg = plan(self.p.snapshot(),wall,"guide")
        for bad in (dict(steps=[dict(op="INTERACT",target="guide")]),
                    dict(steps=[dict(op="ATTACK")]),dict(interrupt=[]),dict(max_ms=20000),
                    dict(epoch=msg["epoch"]+1)):
            with self.assertRaises(ValueError):
                validate(dict(msg,**bad),msg["scene"],msg["epoch"],wall,-1)

    def test_deadline_and_model_wait(self):
        self.p.interrupt("test")
        self.t.frame += 1
        self.e.tick()
        msg = plan(self.p.snapshot(),self.e.wall_ms(),"folio")
        msg.update(steps=[dict(op="WAIT",ms=2000)],max_ms=150)
        self.p.submit(msg)
        self.tick(4)
        self.assertEqual(self.p.status,"expired")
        self.tick(65)
        self.assertFalse(self.e.armed)
        self.assertEqual(self.e.state,NEUTRAL)

    def test_stop_preempts_active_plan(self):
        self.t.frame += 1
        msg=plan(self.p.snapshot(),self.e.wall_ms(),"lens")
        msg["steps"]=[dict(op="STOP")]
        self.p.submit(msg)
        self.assertFalse(self.e.armed)

    def test_real_pixels_flow_and_covered_view(self):
        sight = Sight()
        img = self.t.world.render()
        frame = lambda im:Frame(1,0,0,im,(0,0),(640,480),0)
        sight.read(frame(img))
        shifted = np.roll(img,8,axis=1)
        v = sight.read(frame(shifted))
        self.assertGreater(v.tracks,10)
        self.assertAlmostEqual(v.flow[0],8,delta=2)
        self.assertEqual(sight.read(frame(np.zeros_like(img))).status,"occluded")

    def test_detour_and_no_path(self):
        grid = np.ones((40,60),bool)
        grid[:25,20:23] = False
        self.assertTrue(route(grid,(50,100),(220,110)))
        grid[:,20:23] = False
        self.assertFalse(route(grid,(50,100),(220,110)))

    def test_recovery_limit(self):
        r = Recovery()
        events = []
        outcomes = [r.next(n*.35,(.8,0),lambda k,t,level:events.append(level),True)
                    for n in range(6)]
        self.assertEqual(events,[1,2,3,4,5,6])
        self.assertEqual(outcomes[1],(-.8*.8,0.))
        self.assertEqual(outcomes[2],"camera")
        self.assertEqual(outcomes[-2:],["replan","human"])

    def test_format_and_investigation_memory(self):
        self.t.world.zoom = 1
        self.tick(2)
        snapshot = json.loads(json.dumps(self.p.snapshot()))
        self.assertNotIn("world",snapshot)
        m = self.p.memory.scenes[snapshot["scene"]]
        m["investigated"]["folio"] = {}
        self.send(dict(op="INVESTIGATE",target="folio",authorize=True))
        self.tick()
        self.assertEqual(self.e.state,NEUTRAL)
        self.assertEqual(self.t.world.interactions,[])

    def test_feedback_adjustment_and_backtrack(self):
        self.p.interrupt("test")
        w = self.t.world
        w.x,w.y,w.yaw,w.zoom,w.fixed = -3.58,w.gaps[0],0,1,True
        w.switch = False
        w.lock_at = w.qte_at = None
        self.tick(2)
        self.send(dict(op="EXPLORE_DIRECTION",angle=0,strength=.65,pixels=20))
        self.tick(8)
        self.assertEqual(self.p.view.zone,"hall")
        self.assertEqual(self.e.state,NEUTRAL)
        self.send(dict(op="BACKTRACK"))
        self.tick(12)
        self.assertEqual(self.p.view.zone,"west")
        self.assertEqual(self.p.status,"complete")
        self.assertGreaterEqual(self.p.snapshot()["visits"]["west"],2)

    def test_observation_and_wait(self):
        self.send(dict(op="OBSERVE"),dict(op="WAIT",ms=150))
        self.tick(6)
        self.assertEqual(self.p.status,"complete")
        self.assertEqual(self.e.state,NEUTRAL)

    def test_scene_lock_on_frozen_input(self):
        self.p.update(Frame(1,self.e.wall_ms(),self.e.clock(),self.t.image,(0,0),(640,480),0))
        self.assertEqual(self.p.status,"stale_frame")
        self.assertFalse(self.p.steps)
        self.assertEqual(self.e.state,NEUTRAL)

    def test_control_fault_latches(self):
        self.t.frame += 1
        with self.assertRaises(ValueError):
            self.p.update(Frame(2,self.e.wall_ms(),self.e.clock(),self.t.image[:8],(0,0),(640,8),0))
        self.assertFalse(self.e.armed)
        self.assertEqual(self.e.reason,"navigation_exception")


if __name__=="__main__":
    unittest.main()
