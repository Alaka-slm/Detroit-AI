import json
import unittest
from unittest.mock import patch
import numpy as np
from controller.actions import NEUTRAL
from controller.engine import Engine
from controller.backends import Xbox
from qte.bench import check, Rig
from qte.control import Reflex, Intent, Scheduler, compile_step
from qte.decisions import Decisions, Timer
from qte.channel import Channel, Context, Tracker
from qte.detect import Detector, LABELS, Hit
from qte.fixtures import Generator
from test_controller import Fixture, hold
from vision.capture import Frame


def hit(label,accepted=True):
    return Hit(label,(0,0,70,70),.97 if accepted else .5,.76,accepted)


class QteTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.f.engine.arm()
        self.r = Reflex(self.f.engine)

    def fire(self,k="A",event="first",**kwargs):
        return self.r.react([hit(k)],self.f.engine.clock(),"practice",event,2,**kwargs)

    def test_ALL_templates_detected_and_compilable(self):
        d,g = Detector(),Generator(801)
        for key in LABELS:
            with self.subTest(key=key):
                image,coords = g.render([key])
                x,y,diam,*_ = coords[0]
                frame = Frame(1,0,0,image[y-12:y+diam+12,x-12:x+diam+12],(x-12,y-12),(1280,720),0)
                candidates = [h for h in d.read(frame) if h.accepted]
                self.assertEqual([h.label for h in candidates],[key])
                self.assertLess(abs(candidates[0].box[0]-x),5)
                self.assertTrue(compile_step((key,)))

    def test_react_priority_and_never_resume(self):
        q = self.r.scheduler
        for owner in ("optional","movement","decision"):
            self.assertTrue(q.submit(owner,hold(400,buttons=["X"]),2,owner))
            self.f.advance(5)
        self.assertFalse(q.submit("movement",hold(),2,"old"))
        self.assertEqual(self.fire(mechanical=True),"issued")
        self.assertEqual(self.f.pad.state.buttons,{"A"})
        self.f.advance(40)
        self.assertEqual(self.f.pad.state,NEUTRAL)
        self.assertEqual(q.owner,"idle")
        self.assertEqual(self.fire(mechanical=True),"duplicate")

    def test_story_pending_and_intent_scope(self):
        for action in ("是否攻击","是否开枪","是否救人","服从命令","故意放弃","未知"):
            self.assertEqual(self.fire(purpose=action),"pending_decision")
        intent = Intent("practice","first","已决定的操作",("A",),0,.4)
        for changed in (dict(event="second"),dict(k="B"),dict(purpose="另一个目标")):
            args = dict(purpose=intent.purpose,intent=intent)
            args.update(changed)
            self.assertEqual(self.fire(**args),"pending_decision")
        self.assertEqual(self.f.pad.state,NEUTRAL)
        self.assertEqual(self.fire(intent=intent,purpose=intent.purpose),"issued")
        self.f.advance(450)
        self.assertFalse(intent.permits("practice","first",intent.purpose,("A",),.45))

    def test_confidence_and_group(self):
        for hits,status in [([hit("A",False)],"low_confidence"),
                            ([hit("A"),hit("X")],"pending_decision")]:
            self.assertEqual(self.r.react(hits,0,"s","1",2,mechanical=True),status)
        self.assertEqual(self.fire(mechanical=True,required_count=2),"incomplete_group")
        self.assertEqual(self.f.pad.state,NEUTRAL)

    def test_stages_release_and_streak(self):
        self.assertEqual(self.fire("HOLD:RT",mechanical=True),"issued")
        self.f.advance(80)
        self.assertEqual(self.f.pad.state.rt,1)
        self.r.react([], .08,"practice","first",1)
        self.assertEqual(self.f.pad.state,NEUTRAL)
        self.assertEqual(self.fire("B","stage2",mechanical=True),"issued")
        self.f.advance(12)
        self.assertEqual(self.fire("Y","stage3",mechanical=True),"issued")
        self.assertEqual(self.f.pad.state.buttons,{"Y"})
        self.assertIn("streak",[item["kind"] for item in self.r.events])
        self.f.advance(60)
        self.assertEqual(self.f.pad.state,NEUTRAL)

    def test_safety_latched(self):
        self.fire("HOLD:LT",mechanical=True)
        self.f.emergency = True
        self.assertEqual(self.fire("B","2",mechanical=True),"F12")
        self.f.emergency = False
        self.assertFalse(self.f.engine.armed)
        self.assertEqual(self.f.pad.state,NEUTRAL)
        self.f.engine.arm()
        self.f.foreground = False
        self.assertEqual(self.fire("B","2",mechanical=True),"focus_lost")
        self.f.foreground = True
        self.f.engine.arm()
        self.f.advance(410,beat=False)
        self.assertEqual(self.r.scheduler.owner,"safety")
        self.assertEqual(self.f.engine.reason,"communication_timeout")
        with self.assertRaises(ValueError):
            Scheduler(Engine(Xbox(),lambda:True,lambda:False))

    def test_timer_and_text(self):
        timer = Timer()
        bar = np.zeros((8,100,3),np.uint8)
        bar[:,:80] = (45,200,75)
        self.assertIsNone(timer.read("a","b",0,bar).seconds)
        bar[:,60:] = 0
        self.assertAlmostEqual(timer.read("a","b",1,bar).seconds,3)
        self.assertIsNone(timer.read("other","b",1.5,bar).seconds)
        self.assertEqual(timer.read("other","b",2,text="剩 余 1 5 秒").seconds,15)
        self.assertIsNone(timer.read("other","b",3,np.zeros_like(bar)).seconds)

    def test_urgent_order_duplicate_and_timeout(self):
        d = Decisions()
        options = {"安慰":("A",),"询问":("B",)}
        self.assertTrue(d.request("s","1",options,10,0))
        self.assertTrue(d.request("s","2",options,2,1))
        self.assertEqual(json.loads(d.next_json(1))["event"],"2")
        self.assertTrue(d.request("s","2",options,30,1))
        self.assertIsNone(d.resolve("s","2","询问",2))
        self.assertIn("missed_choice",[x["kind"] for x in d.log])
        self.assertIsNone(d.resolve("s","1","未知",3))
        intent = d.resolve("s","1","安慰",3)
        self.assertEqual(intent.labels,("A",))
        self.assertIsNone(d.resolve("s","1","安慰",3.1))
        self.assertFalse(d.request("s","1",options,10,4))

    def test_changed_options_and_scene(self):
        d = Decisions()
        d.request("old","x",{"观察":("X",)},5,0)
        d.tick("new",1)
        d.request("new","x",{"观察":("Y",)},5,1)
        self.assertIsNone(d.resolve("old","x","观察",2))
        self.assertFalse(d.request("new","x",{"观察":("A",)},5,2))
        self.assertIsNone(d.resolve("new","x","观察",3))

    def test_decision_requires_current_order_and_matching_choice(self):
        d = Decisions()
        d.request("s","1",{"观察":("X",),"等待":("B",)},2,0)
        q = self.r.scheduler
        self.assertFalse(d.dispatch(q,"s","1","等待",[hit("B"),hit("X")],0))
        self.assertTrue(d.dispatch(q,"s","1","等待",[hit("X"),hit("B")],0))
        self.assertEqual(q.owner,"decision")
        self.assertEqual(self.f.pad.state.buttons,{"B"})
        self.assertFalse(d.dispatch(q,"s","1","观察",[hit("X"),hit("B")],0))

    def test_expiry_and_stale_frames(self):
        self.f.advance(200)
        self.assertEqual(self.r.react([hit("A")],0,"s","e",1,mechanical=True),"stale")
        self.assertEqual(self.r.react([hit("A")],.2,"s","e",.21,mechanical=True),"insufficient_time")
        self.assertEqual(self.f.pad.state,NEUTRAL)

    def test_oracle_rejects_partial_and_duplicate(self):
        packets = [(0,(4096,0,0,0,0,0,0)),(.03,(0,)*7)]
        self.assertFalse(check(("A","B"),packets)[0])
        self.assertFalse(check(("A",),packets*2)[0])
        self.assertFalse(check(("3X:A",),packets)[0])
        self.assertFalse(check(("A",),packets[:1])[0])

    def test_exception_closes_simulator(self):
        with patch("qte.bench.emergency",return_value=False):
            with self.assertRaises(RuntimeError):
                with Rig() as rig:
                    raise RuntimeError("injected")
        self.assertFalse(rig.pad.connected)
        self.assertEqual(rig.pad.state,NEUTRAL)

    def test_visual_identity_across_movement_dropout_and_stages(self):
        tracker = Tracker()
        key = tracker.observe("s",[hit("A")],0)
        self.assertIsNone(tracker.observe("s",[],.02))
        moved = Hit("A",(200,200,260,260),.93,.8,True)
        self.assertEqual(tracker.observe("s",[moved],.06),key)
        other = tracker.observe("s",[hit("B")],.07)
        self.assertNotEqual(key,other)
        tracker.observe("s",[],.08)
        tracker.observe("s",[],.18)
        self.assertNotEqual(tracker.observe("s",[hit("B")],.19),other)

    def test_channel_story_never_chosen_by_mechanical_hint(self):
        ch = Channel(self.f.engine)
        ctx = Context("screen","evt",2,"了解情况",True,True)
        options = {"询问":("X",),"等待":("B",)}
        self.assertEqual(ch.ingest(ctx,[hit("X"),hit("B")],0,options=options),"pending_decision")
        self.assertEqual(self.f.pad.state,NEUTRAL)
        self.assertIn("询问",ch.decisions.next_json(0))
        self.assertFalse(ch.answer("screen","earlier","询问"))
        self.assertTrue(ch.answer("screen","evt","等待"))
        self.assertEqual(self.f.pad.state.buttons,{"B"})
        ch.tick("following")
        self.assertEqual(self.f.pad.state,NEUTRAL)

    def test_channel_disappearance_invalidates_choice_and_hold(self):
        ch = Channel(self.f.engine)
        ctx = Context("s","e",2)
        ch.ingest(ctx,[hit("A")],0,options={"确定":("A",)})
        ch.ingest(ctx,[],.0)
        self.assertFalse(ch.answer("s","e","确定"))
        ch.ingest(Context("s","next",2,mechanical=True),[hit("HOLD:A")],0)
        self.f.advance(160)
        ch.tick("s")
        self.assertEqual(self.f.pad.state,NEUTRAL)

    def test_near_timeout_emits_without_blocking(self):
        self.r.react([hit("A")],0,"s","e",.12,mechanical=True)
        self.assertIn("near_timeout",[x["kind"] for x in self.r.events])
        for i in range(500):
            self.r.emit("success",i)
        self.assertEqual(len(self.r.events),256)

    def test_dispatch_logs_model_timeout(self):
        ch = Channel(self.f.engine)
        for ms in (0,50,100,150):
            if ms:
                self.f.advance(50)
            ch.timed("a","e",[hit("B")],ms/1000,{"等待":("B",)},text="剩余0.2秒")
            if not ms:
                self.assertTrue(ch.decisions.next_json(0))
        self.f.advance(55)
        ch.tick("a")
        missed = [e for e in ch.decisions.log if e["kind"]=="missed_choice"]
        self.assertEqual(missed[0]["wait_ms"],205)
        self.assertFalse(ch.answer("a","e","等待"))
        self.assertEqual(self.f.pad.state,NEUTRAL)

    def test_timer_high_frame_rate(self):
        timer = Timer()
        bar = np.zeros((10,1000,3),np.uint8)
        bar[:,:800] = (40,200,50)
        estimates = []
        for n in range(8):
            bar[:,800-5*n:] = 0
            estimates.append(timer.read("s","e",n/60,bar).seconds)
        self.assertTrue(any(t is not None for t in estimates))


if __name__=="__main__":
    unittest.main()
