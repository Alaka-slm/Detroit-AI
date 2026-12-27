"""Driver-free regression and timing checks: python test_controller.py [--benchmark]."""
import math
from io import BytesIO
from queue import Queue
import statistics
import sys
from threading import Event
import time
import unittest

from controller.actions import BUTTONS, NEUTRAL, decode, parse_action, polar, state
from controller.backends import Simulated, Xbox, xbox_values
from controller.engine import Engine, TICK


class Fixture:
    def __init__(self, *, persistent=False):
        self.t = 0
        self.foreground = True
        self.emergency = False
        self.pad = Simulated()
        self.engine = Engine(self.pad, lambda: self.foreground, lambda: self.emergency,
                             lambda: self.t / 1000, lambda: 10000+self.t,
                             keep_on_action_timeout=persistent)

    def advance(self, ms, beat=True):
        for tick in range(self.t+1, self.t+ms+1):
            self.t = tick
            if beat and tick % 50 == 0:
                self.engine.beat(tick/1000)
            self.engine.tick()

    def command(self, steps, priority="normal", ttl=500):
        now = 10000+self.t
        return parse_action(dict(type="action", id=f"c{self.t}", steps=steps,
                                 priority=priority, issued_ms=now, expires_ms=now+ttl))

    def submit(self, steps, **kwargs):
        self.engine.submit(self.command(steps, **kwargs), self.t / 1000)


def hold(ms=100, **controls):
    return {"op": "hold", "ms": ms, "state": controls}


class PersistentLeaseTests(unittest.TestCase):
    def test_normal_completion_qte_wait_cancel_and_timeout_use_one_device(self):
        from unittest.mock import patch

        f = Fixture(persistent=True)
        e = f.engine
        with patch.object(f.pad,"open",wraps=f.pad.open) as opened, patch.object(
                f.pad,"close",wraps=f.pad.close) as closed:
            e.arm()
            f.submit([hold(200, buttons=["A"], lt=.6, rt=1.)])
            f.advance(10)
            f.submit([hold(20, buttons=["X"])], priority="qte")
            f.advance(5000)
            self.assertEqual(f.pad.state, NEUTRAL)
            self.assertIsNone(e.active)
            f.submit([hold(200, buttons=["A"], rt=1.)])
            e.cancel()
            self.assertEqual(f.pad.state, NEUTRAL)
            # Simulate an active deadline reached before the sequence finishes.
            f.advance(2)
            f.submit([hold(200, buttons=["B"], lt=1., rt=1.,
                           left={"angle": 45, "strength": .5}, right={"angle": 45, "strength": .5})])
            e.active.expires = e.clock() + .005
            f.advance(20)
            self.assertEqual(e.last_result, "action_timeout")
            self.assertEqual(f.pad.state, NEUTRAL)
            self.assertTrue(f.pad.connected)
            f.submit([hold(30, buttons=["X"])])
            f.advance(31)
            opened.assert_called_once()
            closed.assert_not_called()
            f.emergency = True
            f.advance(1)
            self.assertEqual(e.reason, "F12")
            self.assertFalse(f.pad.connected)
            closed.assert_called_once()

    def test_persistent_device_still_disconnects_for_safety_faults(self):
        from unittest.mock import patch

        for fault in ("focus_lost", "communication_timeout", "device_write_failed"):
            with self.subTest(fault=fault):
                f = Fixture(persistent=True)
                f.engine.arm()
                f.submit([hold(100, buttons=["A"])])
                if fault=="focus_lost":
                    f.foreground=False
                    f.advance(1)
                elif fault=="communication_timeout":
                    f.advance(500,beat=False)
                else:
                    with patch.object(f.pad,"write",side_effect=OSError("device gone")):
                        with self.assertRaises(OSError):
                            f.engine.cancel()
                self.assertEqual(f.engine.reason,fault)
                self.assertFalse(f.pad.connected)
                self.assertEqual(f.pad.state,NEUTRAL)


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.e = self.f.engine
        self.e.arm()

    def test_button_masks_endpoints_and_combined_outputs(self):
        self.assertEqual(set(BUTTONS), set("A B X Y LB RB UP DOWN LEFT RIGHT START BACK LS RS".split()))
        single_masks = {xbox_values(state({"buttons": [b]}))[0] for b in BUTTONS}
        self.assertEqual(len(single_masks), len(BUTTONS))
        self.f.submit([hold(buttons=["A", "B", "LB", "RIGHT", "START"],
                            left={"angle": 180, "strength": 1},
                            right={"angle": 90, "strength": 1}, lt=.5, rt=1)])
        self.assertEqual(xbox_values(self.f.pad.state), (0x3118, 128, 255, -32768, 0, 0, 32767))
        self.f.advance(101)
        self.assertEqual(self.f.pad.state, NEUTRAL)

    def test_stick_direction_strength_smoothing_and_rotation(self):
        for degrees in range(360):
            for magnitude in (0, .25, .5, 1):
                x, y = polar(degrees, magnitude)
                self.assertAlmostEqual(math.hypot(x, y), magnitude)
                if magnitude:
                    self.assertAlmostEqual(x/magnitude, math.cos(math.radians(degrees)))
                    self.assertAlmostEqual(y/magnitude, math.sin(math.radians(degrees)))
        self.f.submit([dict(op="move", ms=100, state={"left": {"angle": 0, "strength": 1}}),
                       dict(op="spin", ms=100, side="right", angle=0, sweep=360, strength=.5)])
        self.f.advance(50)
        self.assertAlmostEqual(self.f.pad.state.left[0], .5)
        self.f.advance(75)
        self.assertAlmostEqual(self.f.pad.state.right[1], .5)
        self.f.advance(25)
        self.assertAlmostEqual(self.f.pad.state.right[0], -.5)
        self.f.advance(51)
        self.assertEqual(self.f.pad.state, NEUTRAL)

    def test_25_taps_preserve_on_off_order(self):
        self.f.submit([dict(op="tap", ms=10, count=25, gap_ms=10, state={"buttons": ["X"]})], ttl=1000)
        for _ in range(25):
            self.assertEqual(self.f.pad.state.buttons, {"X"})
            self.f.advance(11)
            self.assertEqual(self.f.pad.state, NEUTRAL)
            self.f.advance(9)
        self.f.advance(1)
        self.assertEqual(self.e.last_result, "completed")

    def test_qte_interrupts_and_never_resumes_prior_action(self):
        self.f.submit([hold(200, buttons=["A"], rt=1)])
        self.f.advance(10)
        with self.assertRaisesRegex(ValueError, "busy"):
            self.f.submit([hold(buttons=["B"])])
        self.f.submit([hold(30, buttons=["Y"])], priority="qte")
        self.assertEqual(self.f.pad.state.buttons, {"Y"})
        self.assertEqual(self.f.pad.state.rt, 0)
        self.f.advance(31)
        self.assertEqual(self.f.pad.state, NEUTRAL)
        self.assertIsNone(self.e.active)

    def test_f12_while_active_latches_and_resets_all_controls(self):
        self.f.submit([hold(200, buttons=["Y"], lt=.7, rt=1,
                            left={"angle": 30, "strength": .6}, right={"angle": 295, "strength": 1})])
        self.f.emergency = True
        self.f.advance(1)
        self.assertEqual(self.e.reason, "F12")
        self.assertEqual(self.f.pad.state, NEUTRAL)
        self.assertFalse(self.f.pad.connected)
        with self.assertRaises(ValueError):
            self.e.arm()
        self.f.emergency = False
        self.f.advance(10)
        with self.assertRaisesRegex(ValueError, "locked"):
            self.f.submit([hold()])
        self.e.arm()
        self.assertTrue(self.e.armed)
        self.assertEqual(self.f.pad.state, NEUTRAL)

    def test_focus_loss_latches_even_after_focus_returns(self):
        self.f.submit([hold(buttons=["A"])])
        self.f.foreground = False
        self.f.advance(1)
        self.f.foreground = True
        self.f.advance(1)
        self.assertEqual(self.e.reason, "focus_lost")
        self.assertFalse(self.e.armed)
        self.assertEqual(self.f.pad.state, NEUTRAL)

    def test_communication_timeout_cannot_be_revived_by_late_heartbeat(self):
        self.f.submit([hold(800, buttons=["A"])], ttl=1000)
        self.f.advance(401, beat=False)
        self.e.beat(self.f.t/1000)
        self.assertEqual(self.e.reason, "communication_timeout")
        self.assertFalse(self.e.armed)
        self.assertEqual(self.f.pad.state, NEUTRAL)

    def test_action_timeout_is_distinct_from_communication_timeout(self):
        self.f.submit([hold(800, rt=1)], ttl=100)
        self.f.advance(101)
        self.assertEqual(self.e.reason, "action_timeout")
        self.assertFalse(self.e.armed)
        self.assertEqual(self.f.pad.state, NEUTRAL)

    def test_reject_expired_future_queued_and_replayed_commands(self):
        expired = self.f.command([hold()], ttl=10)
        self.f.advance(11)
        with self.assertRaisesRegex(ValueError, "expired"):
            self.e.submit(expired, self.f.t/1000)
        self.e.stop("test")
        self.e.arm()
        valid = self.f.command([hold(10, buttons=["A"])])
        with self.assertRaisesRegex(ValueError, "before arming"):
            self.e.submit(valid, 0)
        self.e.submit(valid, self.f.t/1000)
        self.f.advance(11)
        with self.assertRaisesRegex(ValueError, "strictly increase"):
            self.e.submit(valid, self.f.t/1000)
        self.f.t -= 1
        future = self.f.command([hold()])
        self.f.t -= 1
        with self.assertRaisesRegex(ValueError, "future"):
            self.e.submit(future, self.f.t/1000)

    def test_suspended_scheduler_and_exception_cleanup(self):
        self.f.submit([hold(250, buttons=["B"], rt=.8)])
        self.f.t += 101
        self.e.tick()
        self.assertEqual(self.e.reason, "scheduler_overrun")
        self.assertEqual(self.f.pad.state, NEUTRAL)
        self.e.arm()
        self.f.submit([hold(buttons=["Y"], lt=1)])
        try:
            raise RuntimeError("injected failure")
        except RuntimeError:
            self.e.stop("worker_error")
        self.assertEqual(self.f.pad.state, NEUTRAL)
        self.assertFalse(self.f.pad.connected)

    def test_schema_rejects_invalid_and_oversize_input(self):
        for line in (b'{"n":NaN}', b'{"n":1,"n":2}', b"[]", b" "*8193):
            with self.subTest(line=line[:16]), self.assertRaises(ValueError):
                decode(line)
        for step in (hold(buttons=["UP", "DOWN"]), hold(ms=True), hold(lt=1.1),
                     hold(left={"angle": -1, "strength": 1}),
                     dict(op="tap", ms=1000, gap_ms=1000, count=25)):
            with self.subTest(step=step), self.assertRaises(ValueError):
                self.f.command([step])

    def test_local_json_bridge_routes_qte_and_only_accepts_known_messages(self):
        import json
        from controller.panel import stdin_reader

        normal, urgent, closed = Queue(), Queue(), Event()
        messages = [
            {"type": "heartbeat", "sent_ms": time.time_ns()//1_000_000},
            {"type": "action", "priority": "qte"},
            {"type": "stop"},
            {"type": "arm"},  # Only the panel can arm, so this ends the channel.
            {"type": "action"},
        ]
        stdin_reader(normal, urgent, closed, BytesIO(
            b"".join(json.dumps(message).encode("ascii") + b"\n" for message in messages)))
        self.assertEqual(normal.get_nowait()[0], "beat")
        self.assertTrue(normal.empty())
        self.assertEqual(urgent.get_nowait()[0], "action")
        self.assertEqual(urgent.get_nowait()[0], "stop")
        self.assertTrue(closed.is_set())

    def test_xbox_adapter_writes_one_report_per_state_without_importing_driver(self):
        class Pad:
            def __init__(self):
                self.report = None
                self.reset()

            def reset(self):
                self.values = [0] * 7

            def press_button(self, button):
                self.values[0] |= button

            def left_trigger(self, value):
                self.values[1] = value

            def right_trigger(self, value):
                self.values[2] = value

            def left_joystick(self, x, y):
                self.values[3:5] = x, y

            def right_joystick(self, x, y):
                self.values[5:7] = x, y

            def update(self):
                self.report = tuple(self.values)

        class Module:
            class XUSB_BUTTON:
                XUSB_GAMEPAD_A = 0x1000
                XUSB_GAMEPAD_LEFT_THUMB = 0x0040
                XUSB_GAMEPAD_DPAD_UP = 1

        adapter = Xbox()
        pad = Pad()
        adapter.pad, adapter.module = pad, Module()
        adapter.write(state(dict(buttons=["A", "LS", "UP"], rt=1,
                                 right={"angle": 270, "strength": 1})))
        self.assertEqual(pad.report, (0x1041, 0, 255, 0, 0, 0, -32768))
        adapter.close()
        self.assertEqual(pad.report, (0,)*7)
        self.assertFalse(adapter.connected)


def benchmark():
    pad = Simulated()
    engine = Engine(pad, lambda: True, lambda: False)
    engine.arm()
    delays = []
    durations = []
    for i in range(100):
        wall = time.time_ns()//1_000_000
        received = time.perf_counter()
        time.sleep(TICK)  # One scheduler interval from receipt to dispatch.
        engine.submit(parse_action(dict(type="action", id=str(i), issued_ms=wall,
                                        expires_ms=wall+300, steps=[hold(15, buttons=["A"])])), received)
        if pad.state.buttons != {"A"} or not engine.armed:
            raise AssertionError(f"simulated press {i} dropped")
        pressed = time.perf_counter()
        delays.append(engine.latency_ms)
        while pad.state.buttons:
            time.sleep(TICK)
            engine.tick()
            if not engine.armed:
                raise AssertionError(engine.reason)
        durations.append((time.perf_counter()-pressed)*1000)
        engine.beat(time.perf_counter())
    engine.stop("benchmark_finished")
    for name, values in (("receipt_to_state_ms", delays), ("hold_15ms_actual_ms", durations)):
        print(f"{name} n={len(values)} mean={statistics.mean(values):.3f} "
              f"p95={sorted(values)[math.ceil(.95*len(values))-1]:.3f} max={max(values):.3f}")


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] == "--benchmark":
        benchmark()
    else:
        unittest.main(verbosity=2)
