"""Offline regression suite. No game, network, real input, or desktop capture."""
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch, Mock

import cv2
import numpy as np

from vision.analysis import Fusion, Motion, SCENES, classify, close_text
from vision.benchmark import distance
from vision.capture import Source, crop_bounds
from vision.live import Router, blank, demo_frame, status_of, watch
from vision.ocr import LocalOCR
from vision.samples import fixture, SCREENS


def rows(index, frame):
    return [dict(text=text, box=[x,y,x+90,y+32], confidence=.95,
                 frame=frame.number, time_ms=frame.time_ms) for text,x,y in SCREENS[index]]


class VisionTests(unittest.TestCase):
    def test_capture_callback_latest_focus_and_reconfigure(self):
        src = Source.__new__(Source)
        src.hwnd = 1
        src.require_focus = True
        src.focused = Mock(return_value=True)
        src.valid = Mock(return_value=True)
        src.closed = threading.Event()
        src.count = src.last = 0
        src.configure(15,(0,0,1,1))
        capture = Mock()
        callbacks = {}
        capture.event.side_effect = lambda fn: callbacks.update({fn.__name__:fn})
        image = np.zeros((720,1280,4),np.uint8)
        image[:,:,:3] = (30,70,180)
        frame = Mock(width=1280,height=720,frame_buffer=image)
        with patch("vision.capture.WindowsCapture",return_value=capture), src:
            push = callbacks["on_frame_arrived"]
            push(frame,Mock())
            self.assertEqual(src.latest.image.shape,(720,1280,3))
            self.assertEqual(list(src.latest.image[0,0]),[30,70,180])
            src.last = 0
            src.configure(10,(0,.75,1,.25))
            push(frame,Mock())
            self.assertEqual(src.latest.number,2)
            self.assertEqual(src.latest.origin,(0,540))
            self.assertEqual(src.latest.image.shape,(180,1280,3))
            src.last = 0
            src.focused.return_value = False
            push(frame,Mock())
            self.assertIsNone(src.latest)
            self.assertEqual(src.count,2)
            src.valid.return_value = False
            push(frame,Mock())
            self.assertTrue(src.closed.is_set())

    def test_roi_and_dynamic_rate(self):
        for w,h in ((1280,720),(1920,1080)):
            self.assertEqual(crop_bounds((0,.75,1,.25), w,h), (0,h*3//4,w,h))
        src = Source.__new__(Source)
        src.configure(12, (0,0,1,1))
        src.configure(25, (.1,.25,.5,.5))
        self.assertEqual(src.config, (25,(.1,.25,.5,.5)))
        for invalid in [(31,(0,0,1,1)),(0,(0,0,1,1)),(1,(.5,0,.6,1)),(1,(0,0,0,1))]:
            with self.assertRaises(ValueError):
                src.configure(*invalid)

    def test_ocr_roi_offset(self):
        f = demo_frame(2, (.2,.7,.6,.3))
        model = LocalOCR.__new__(LocalOCR)
        model.name = "rapid"
        model.model = lambda *a, **kw: ([([[1,2],[101,2],[101,32],[1,32]],"测试",.95)],None)
        result, _ = model.read(f)
        self.assertEqual(result[0]["box"], [257,506,357,536])
        self.assertEqual(result[0]["time_ms"], f.time_ms)

    def test_states(self):
        self.assertEqual(len(set(SCENES)),12)
        for index, expected in enumerate(("main_menu","settings","exploration","timed_choice",
                                          "exploration","dialogue")):
            f = fixture(index)
            r = Fusion().update(f, rows(index, f))
            self.assertEqual(r["scene"], expected)
            self.assertEqual(r["timed_event"], index==3)
        for word, scene in (("暂停","paused"), ("选择难度","settings"),
                            ("SHADER COMPILATION PROCESS 98%","loading"), ("?", "unknown")):
            self.assertEqual(classify([dict(text=word, box=[2,3,30,40])],(1280,720))[0], scene)

    def test_fusion_and_timeline(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            path = Path(tmp)/"test.jsonl"
            fusion = Fusion(path)
            f = fixture(2)
            text = rows(2,f)
            r = fusion.update(f,text+[dict(text[0], confidence=.7)])
            self.assertEqual(len(r["text"]),3)
            self.assertEqual(r["names"],["林晓"])
            self.assertIn("new_prompt",r["text_events"])
            self.assertIn("new_subtitle",r["text_events"])
            f = replace(f, number=20, time_ms=f.time_ms+400)
            r = fusion.update(f,rows(2,f))
            self.assertEqual(r["text_events"],[])
            self.assertTrue(all(row["reads"]==2 for row in r["text"]))
            fusion.update(f,[])
            self.assertTrue(fusion.current)
            fusion.update(f,[])
            self.assertFalse(fusion.current)
            logs = [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]
            self.assertEqual([e["event"] for e in logs],["start","end"])
            self.assertEqual(logs[1]["end_ms"]-logs[0]["start_ms"],400)

    def test_changed_options_and_numeric_integrity(self):
        fusion = Fusion()
        f = fixture(3)
        text = rows(3,f)
        text[2]["box"][1] -= 1
        r = fusion.update(f,text)
        self.assertEqual(r["options"],["询问路线","原地等待"])
        self.assertNotIn("options_changed",fusion.update(f,text)["text_events"])
        self.assertIn("options_changed",fusion.update(f,rows(5,f))["text_events"])
        self.assertFalse(close_text("还剩下最后的15秒","还剩下最后的14秒"))
        self.assertEqual(distance("你好世界","您好世"),2)

    def test_motion_and_signal(self):
        motion = Motion()
        f = fixture(0)
        uniform = np.full_like(f.image, 205)
        motion.observe(replace(f,image=uniform))
        _,events = motion.observe(replace(f,image=uniform,start=f.start+3.1))
        self.assertTrue({"repeated","static_or_frozen"}.issubset(events))
        _,events = motion.observe(replace(f,image=uniform*0,start=f.start+4))
        self.assertTrue({"black","scene_cut","lower_region_changed"}.issubset(events))
        _,events = motion.observe(replace(f,image=uniform,start=f.start+5))
        self.assertIn("revisited",events)
        self.assertEqual(status_of(False,f,f.start,[]),"unfocused")
        self.assertEqual(status_of(True,f,f.start+3,[]),"no_signal")
        self.assertEqual(status_of(True,f,f.start,["black"]),"black")

    def test_camera_translation(self):
        motion = Motion()
        f = fixture(0)
        tiny = np.random.default_rng(7).integers(60,150,(90,160,3),dtype=np.uint8)
        def upscale(img):
            return cv2.resize(img,(1280,720),interpolation=cv2.INTER_NEAREST)
        motion.observe(replace(f,image=upscale(tiny)))
        _, events = motion.observe(replace(f,image=upscale(np.roll(tiny,6,axis=1))))
        self.assertIn("camera_motion",events)

    def test_model_dedup_and_safety(self):
        r = Router()
        state = dict(blank(), scene="dialogue", options=["A"], status="ok",
                     events=[], text_events=["options_changed"], ocr_frame=1)
        self.assertTrue(r.check(state,1))
        self.assertFalse(r.check(state,8))
        state["options"]=["B"]
        self.assertTrue(r.check(state,9))
        for status in ("unfocused","black","no_signal","static_or_frozen","stopped"):
            self.assertFalse(r.check(dict(state,status=status),60))

    def test_stop_without_keys(self):
        stop, reason = threading.Event(), []
        with patch("vision.live.emergency",return_value=True):
            watch(stop,reason)
        self.assertTrue(stop.is_set())
        self.assertEqual(reason,["F12"])


if __name__ == "__main__":
    unittest.main()
