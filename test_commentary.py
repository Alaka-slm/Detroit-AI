import tempfile
import threading
import time
import unittest
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import numpy as np

from commentary.events import ChatSchedule, Dialogue
from commentary.memory import Memory, recover
from commentary.protocol import Ticket, route, validate
from commentary.queue import Line, SpeechQueue
from commentary.session import Session
from commentary.speech import sentences


def fact(key, category, text, kind="fact"):
    return dict(key=key, category=category, kind=kind, text=text, confidence=.9)


def response():
    return dict(action="OBSERVE", target="", goal="查看档案", authorize=False,
                commentary="这条线索还得再看看。", emotion="好奇", priority="clue",
                observe=True, updates=[fact("idea", "clue", "可能是值班员写的", "inference")])


class FakeSynth:
    def synthesize(self, text, voice, speed):
        return np.zeros(4800), 24000


class Player:
    def __init__(self):
        self.started = threading.Event()
        self.cancelled = threading.Event()
        self.ends = 0
        self.calls = 0

    def play(self, samples, rate, gain, cancelled):
        if cancelled():
            return False
        self.calls += 1
        self.started.set()
        end = time.monotonic() + .18
        while time.monotonic() < end:
            if cancelled():
                self.cancelled.set()
                return False
            time.sleep(.005)
        self.ends += 1
        return True


class MemoryTests(unittest.TestCase):
    def test_committed_choice_survives_ungraceful_process_exit(self):
        with tempfile.TemporaryDirectory(dir=".") as directory:
            path = Path(directory) / "interrupted.sqlite3"
            child = """
import os, sys
from commentary.memory import Memory
db = Memory(sys.argv[1], "interrupted")
db.save([dict(key="choose", category="choice", kind="fact", text="询问值班员",
              confidence=1)], "archive", "simulator", "choice-1", {"goal":"查线索"})
os._exit(23)
"""
            result = subprocess.run([sys.executable, "-c", child, str(path)],
                                    capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 23, result.stderr)
            memory = Memory(path, "interrupted")
            try:
                resumed = memory.restore()
                self.assertEqual(resumed["checkpoint"]["goal"], "查线索")
                self.assertEqual(resumed["entries"][0]["event"], "choice-1")
            finally:
                memory.close()

    def test_transaction_backup_and_recovery(self):
        with tempfile.TemporaryDirectory(dir=".") as directory:
            root = Path(directory)
            db = Memory(root / "memo.sqlite", "one")
            self.addCleanup(db.close)
            db.save([fact("one", "relationship", "她是值班员")], "room", "observation", "open",
                    {"goal": "找纸条"})
            with self.assertRaises(ValueError):
                db.save([fact("new", "goal", "无效"), fact("bad", "bad", "无效")],
                        "room", "user", "bad")
            with self.assertRaises(ValueError):
                db.save([fact("one", "relationship", "她也是管理员", "inference")],
                        "room", "model", "bad")
            with self.assertRaises(ValueError):
                db.save([fact("other", "story", "猜测")], "room", "model", "bad")
            db.save([fact("one", "relationship", "身份待核", "corrected")],
                    "room", "observation", "corrected")
            expected = db.restore()
            self.assertEqual(len(expected["entries"]), 1)
            self.assertEqual(db.db.execute("SELECT COUNT(*) FROM revision").fetchone()[0], 1)
            db.backup(root / "backup.sqlite")
            db.close()
            recover(root / "backup.sqlite", root / "restored.sqlite")
            with self.assertRaises(FileExistsError):
                recover(root / "backup.sqlite", root / "restored.sqlite")
            for filename in ("memo.sqlite", "restored.sqlite"):
                restored = Memory(root / filename, "one")
                self.assertEqual(restored.restore(), expected)
                restored.close()
            isolated = Memory(root / "memo.sqlite", "two")
            self.assertEqual(isolated.restore()["entries"], [])
            isolated.close()

    def test_session_commits_and_reopens(self):
        with tempfile.TemporaryDirectory(dir=".") as directory:
            path = Path(directory) / "db.sqlite3"
            session = Session(path, "test", FakeSynth(), lambda: False, audible=False)
            try:
                session.observe("room", {"status":"ok"})
                ticket = Ticket("room", 1, "clue", time.monotonic()+3)
                self.assertIsNotNone(session.request(ticket, {"visible":[]}, "纸条", "clue"))
                intent, (done, result) = session.accept(ticket, ticket, response(), .05)
                self.assertEqual(intent["action"], "OBSERVE")
                self.assertTrue(done.wait(2))
                self.assertEqual(result, [True])
                with self.assertRaises(ValueError):
                    session.accept(ticket, ticket, response(), .05)
            finally:
                session.close()
            session = Session(path, "test", FakeSynth(), lambda: False, audible=False)
            try:
                self.assertEqual(session.restored["checkpoint"]["goal"], "查看档案")
                self.assertEqual(session.restored["entries"][0]["kind"], "inference")
            finally:
                session.close()


class AudioTests(unittest.TestCase):
    def setUp(self):
        self.player = Player()
        self.stop = threading.Event()
        self.played = []
        self.audio = SpeechQueue(FakeSynth(), self.player, self.stop.is_set, self.played.append)
        self.audio.context("room", False)
        self.addCleanup(self.audio.close)

    def line(self, text="这张桌子挺眼熟。", priority="chat", ttl=2):
        return Line(text, priority, "room", time.monotonic()+ttl)

    def wait_for(self, predicate):
        until = time.monotonic() + 2
        while not predicate() and time.monotonic() < until:
            time.sleep(.005)
        self.assertTrue(predicate())

    def test_dialogue_interrupts_and_defers(self):
        self.assertTrue(self.audio.submit(self.line()))
        self.assertTrue(self.player.started.wait(1))
        self.audio.context("room", True)
        self.assertTrue(self.player.cancelled.wait(.3))
        self.assertTrue(self.audio.submit(self.line("先问她。", "choice")))
        self.assertFalse(self.audio.submit(self.line("闲聊。")))
        time.sleep(.06)
        self.assertEqual(self.player.calls, 1)
        self.audio.context("room", False)
        self.wait_for(lambda: len(self.played) == 1)
        self.assertEqual(self.played[0].priority, "choice")

    def test_urgent_preemption_and_exact_dedup(self):
        self.audio.submit(self.line(priority="clue"))
        self.assertTrue(self.player.started.wait(1))
        self.assertFalse(self.audio.submit(self.line(priority="clue")))
        self.assertTrue(self.audio.submit(self.line("先停一下！", "urgent")))
        self.assertTrue(self.player.cancelled.wait(.3))
        self.wait_for(lambda: len(self.played) == 1)
        self.assertFalse(self.audio.submit(self.line("先停一下。", "urgent")))
        self.assertEqual(self.audio.status()["stats"]["duplicate"], 2)

    def test_f12_latches_and_clears_backlog(self):
        self.audio.submit(self.line(priority="clue"))
        self.assertTrue(self.player.started.wait(1))
        self.stop.set()
        self.assertTrue(self.player.cancelled.wait(.3))
        self.assertFalse(self.audio.submit(self.line("另一条。","urgent")))
        with self.assertRaises(ValueError):
            self.audio.arm()
        self.stop.clear()
        self.assertTrue(self.audio.stopped)
        self.audio.arm()
        self.assertFalse(self.audio.stopped)

    def test_expiry_queue_bound_and_scene_change(self):
        self.audio.context("room", True)
        for index in range(9):
            self.audio.submit(self.line(f"排队{index}。", "clue", .3 if index == 0 else 2))
        self.assertEqual(len(self.audio.status()["pending"]), 6)
        self.wait_for(lambda: self.audio.status()["stats"].get("expired") == 1)
        self.audio.context("other", False)
        self.assertEqual(self.audio.status()["pending"], [])
        self.assertFalse(self.audio.submit(self.line(priority="urgent")))
        self.assertEqual(self.player.calls, 0)

    def test_does_not_start_sentence_that_cannot_finish_in_time(self):
        self.assertTrue(self.audio.submit(self.line(priority="urgent", ttl=.12)))
        self.wait_for(lambda: self.audio.status()["stats"].get("insufficient_time") == 1)
        self.assertEqual(self.player.calls, 0)


class ProtocolTests(unittest.TestCase):
    def test_subscription_dispatch_consumes_only_explicit_budget(self):
        from commentary.codex_probe import SubscriptionClient
        with tempfile.TemporaryDirectory(dir=".") as directory, \
                patch("commentary.codex_probe.OUT", Path(directory)), \
                patch("commentary.codex_probe.subscription_environment", return_value=("codex", {})), \
                patch("commentary.codex_probe.call", return_value={"result":"valid"}) as call:
            client = SubscriptionClient(budget=1)
            self.assertEqual(client.request("原创测试")["result"], "valid")
            with self.assertRaises(RuntimeError):
                client.request("第二次请求")
            call.assert_called_once()

    def test_ticket_and_model_fact_rejection(self):
        current = Ticket("room", 2, "clue", 10)
        self.assertEqual(route(current, current, response(), now=8)[0]["action"], "OBSERVE")
        for changed, timestamp in ((current, 10), (Ticket("room", 3, "clue", 10), 8),
                                   (Ticket("room", 2, "new", 10), 8)):
            with self.assertRaises(ValueError):
                route(current, changed, response(), now=timestamp)
        data = response()
        data["updates"][0]["kind"] = "fact"
        with self.assertRaises(ValueError):
            validate(data)

    def test_ocr_gate_and_latency_backoff(self):
        dialogue = Dialogue()
        self.assertTrue(dialogue.update("room", {"subtitles":["一句话"]}, 1))
        self.assertTrue(dialogue.update("room", {}, 2))
        self.assertFalse(dialogue.update("room", {}, 2.3))
        self.assertTrue(dialogue.update("room", {"status":"no_signal"}, 3))
        self.assertFalse(dialogue.update("hall", {}, 3.1))
        schedule = ChatSchedule()
        self.assertFalse(schedule.admit(1, "clue", True, 0, True, "健谈型"))
        self.assertTrue(schedule.admit(1, "clue", True, 0, False, "健谈型"))
        self.assertFalse(schedule.admit(2, "other", True, 0, False, "健谈型"))
        schedule.finish(5, now=6, success=False)
        self.assertFalse(schedule.admit(20, "later", True, 0, False, "健谈型"))
        self.assertTrue(schedule.admit(37, "later", True, 0, False, "健谈型"))
        self.assertTrue(all(len(p) <= 52 for p in sentences("一个较长的句子" * 40)))
