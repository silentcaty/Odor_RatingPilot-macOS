"""Back-buffer and host-side timing regressions, without a display or serial device."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from experiment import FIXATION_COLORS, PsychoPyUI, UserAbort
from hardware import ValveController
from presentation import present_odor
from timing_review import timing_review


class Screen:
    """Leave the visible image untouched until the exchange, like a double buffer."""
    size = (1280, 800)
    front = back = callback = None
    swap_delay = .006

    def __init__(self, ui):
        self.ui = ui
        self.frames = []

    def clearBuffer(self):
        self.back = None

    def callOnFlip(self, callback):
        assert self.callback is None
        self.callback = callback

    def flip(self):
        self.ui.t += self.swap_delay
        self.front = self.back
        self.frames.append(self.front)
        self.clearBuffer()
        callback, self.callback = self.callback, None
        callback()
        self.ui.t += .0002


class CueTiming(unittest.TestCase):
    cfg = dict(white_s=2, yellow_s=2, green_s=3, clean_air_channel=12,
               inter_trial_s=15, timing_tolerance_s=.05)

    def setUp(self):
        ui = self.ui = PsychoPyUI.__new__(PsychoPyUI)
        ui.t = 0.
        ui.now = lambda: ui.t
        ui.win = Screen(ui)
        ui.cross, ui.banner, ui.mouse = Mock(), Mock(), Mock()
        ui.cues = {k: k for k in FIXATION_COLORS}
        ui.timeline = SimpleNamespace(view=False, frame=None, phase=Mock())
        ui.hold_until = self.wait
        ui.begin_odor_ratings = lambda: ui.flip([Mock()], rating_record=self.row)
        self.row = {}
        self.green_draw = .003

        def draw():
            ui.win.back = ui.cross.fillColor
            ui.t += self.green_draw if ui.win.back == FIXATION_COLORS["green"] else .002
        ui.cross.draw.side_effect = draw
        self.valve = ValveController(now=ui.now, wait=self.advance)
        self.valve.connect()
        self.valve.select_air(12)
        self.addCleanup(self.valve.shutdown)

    def advance(self, seconds):
        self.ui.t += seconds

    def wait(self, deadline):
        self.ui.t = max(self.ui.t, deadline)

    def run_trial(self, delay=.5):
        return present_odor(self.ui, self.valve, dict(onset_delay_s=delay, channel=1),
                            self.cfg, record=self.row)

    def test_preview_and_visible_frame_only_change_on_swap(self):
        ui = self.ui
        ui.prepare_fixation("yellow", self.row)()
        reveal = ui.prepare_fixation("green", self.row)
        self.assertEqual(ui.timeline.frame, "yellow")
        self.assertEqual(ui.win.front, FIXATION_COLORS["yellow"])
        self.assertEqual(ui.win.back, FIXATION_COLORS["green"])
        self.assertIsNone(ui.win.callback)
        self.assertNotIn("green_on_s", self.row)
        ui.t += .5
        stamp = reveal()
        self.assertEqual(ui.win.front, FIXATION_COLORS["green"])
        self.assertEqual(ui.timeline.frame, "green")
        self.assertEqual(ui.cross.draw.call_count, 2)
        self.assertEqual(ui.banner.draw.call_count, 2)
        self.assertEqual(self.row["green_on_s"], stamp)
        self.assertGreater(self.row["green_flip_return_s"], stamp)

    def test_full_order_and_timing_stay_anchored_to_callbacks(self):
        r = self.run_trial()
        self.assertTrue(r["timing_pass"])
        self.assertEqual(self.ui.win.frames, [*FIXATION_COLORS.values(), None])
        self.assertEqual(r["green_off_s"], r["ratings_on_s"])
        self.assertAlmostEqual(r["valve_on_before_s"], r["green_target_s"] - .5)
        self.assertLess(r["valve_on_after_s"], r["green_draw_end_s"])
        self.assertEqual(r["valve_off_before_s"], r["green_on_s"] + 3)
        for phase in ("white", "yellow", "green", "ratings"):
            timestamps = [r[phase + "_" + k + "_s"] for k in
                          ("draw_start", "draw_end", "flip_request", "on", "flip_return")]
            self.assertEqual(sorted(timestamps), timestamps)
        for phase in ("yellow", "green"):
            self.assertLess(r[phase + "_draw_end_s"], r[phase + "_target_s"])
            self.assertEqual(r[phase + "_flip_request_s"], r[phase + "_target_s"])
        self.assertEqual(r["air_to_odor_gap_ms"], 0)
        self.assertEqual(r["odor_to_air_gap_ms"], 0)
        self.assertEqual(self.valve.active_channel, 12)

    def test_zero_lead_draws_before_switch_but_never_shows_green_before_open(self):
        r = self.run_trial(0.)
        self.assertLess(r["green_draw_end_s"], r["valve_on_switch_start_s"])
        self.assertAlmostEqual(r["valve_on_before_s"], r["green_target_s"])
        self.assertGreaterEqual(r["green_flip_request_s"], r["valve_on_after_s"])

    def test_full_lead_switches_immediately_after_yellow(self):
        r = self.run_trial(self.cfg["yellow_s"])
        self.assertLess(r["valve_open_lateness_s"], .001)
        self.assertGreaterEqual(r["green_draw_start_s"], r["valve_on_switch_end_s"])

    def test_escape_before_swap_does_not_publish_green_or_queue_callback(self):
        def stop(deadline):
            if self.valve.active_channel == 1:
                raise UserAbort()
            self.wait(deadline)
        self.ui.hold_until = stop
        with self.assertRaises(UserAbort):
            self.run_trial()
        self.assertEqual(self.ui.timeline.frame, "yellow")
        self.assertIsNone(self.ui.win.callback)
        self.assertIn("green_draw_end_s", self.row)
        self.assertNotIn("green_on_s", self.row)
        self.assertNotIn("green_flip_request_s", self.row)
        self.valve.shutdown()
        self.assertIsNone(self.valve.active_channel)

    def test_resize_invalidates_only_the_prepared_frame(self):
        reveal = self.ui.prepare_fixation("green", self.row)
        self.ui.win.size = (990, 610)
        self.ui.win.clearBuffer()
        reveal()
        self.assertEqual(self.ui.win.frames, [FIXATION_COLORS["green"]])
        self.assertLessEqual(self.row["green_redraw_end_s"], self.row["green_flip_request_s"])

    def test_wake_delay_is_separate_from_swap_delay(self):
        def pause(deadline):
            self.wait(deadline)
            if self.ui.win.back == FIXATION_COLORS["green"]:
                self.advance(.058)
        self.ui.hold_until = pause
        r = self.run_trial()
        self.assertFalse(r["timing_pass"])
        self.assertAlmostEqual(r["green_lateness_s"], .064)
        detail = " ".join(timing_review(r, self.cfg).breakdown)
        self.assertIn("等待超出 58 ms", detail)
        self.assertIn("提交到刷新回调 6 ms", detail)
        for bad in (None, float("nan"), -1, True, "unknown", r["green_on_s"] + 1):
            self.assertFalse(timing_review(dict(r, green_flip_request_s=bad), self.cfg).breakdown)

    def test_slow_draw_does_not_get_reported_as_late_waking(self):
        self.green_draw = .580
        r = self.run_trial()
        detail = " ".join(timing_review(r, self.cfg).breakdown)
        self.assertIn("开始等待时已晚 80 ms", detail)
        self.assertIn("等待超出 0 ms", detail)
        self.assertIn("绘制用时 580 ms", detail)

    def test_late_flip_is_separate_from_late_request(self):
        self.ui.win.swap_delay = .067
        r = self.run_trial()
        self.assertEqual(r["green_flip_request_s"], r["green_target_s"])
        self.assertAlmostEqual(r["green_on_s"] - r["green_target_s"], .067)
        detail = " ".join(timing_review(r, self.cfg).breakdown)
        self.assertIn("提交到刷新回调 67 ms", detail)
        self.assertIn("等待超出 0 ms", detail)

    def test_adapts_to_coarse_wakeups_without_a_long_busy_wait(self):
        ui = self.ui
        ui.keys = Mock()
        ui.core = SimpleNamespace(wait=lambda duration, **kw: self.advance(.015625))
        def now():
            self.advance(.00001)
            return ui.t
        def yield_thread(seconds):
            self.assertEqual(seconds, 0)
            self.advance(.0001)
        ui.now = now
        target = ui.t + .100
        with patch("experiment.time.sleep", side_effect=yield_thread) as yielded:
            _, last_keys, reached = PsychoPyUI.hold_until(ui, target)
        yielded.assert_called()
        self.assertLessEqual(target - last_keys, .002)
        self.assertGreaterEqual(reached, target)
        self.assertLess(reached - target, .0001)

    def test_wait_keeps_only_last_poll_and_checks_escape_at_boundary(self):
        ui = self.ui
        ui.keys = Mock()
        ui.core = SimpleNamespace(wait=lambda duration, **kw: self.advance(duration))
        def now():
            self.advance(.00001)
            return ui.t
        ui.now = now
        ui.hold_until = PsychoPyUI.hold_until.__get__(ui)
        r = self.run_trial()
        for phase, target in (("yellow", "yellow_target_s"), ("green", "green_target_s"),
                              ("valve_on", "valve_target_s"), ("valve_off", "close_target_actual_green_s")):
            self.assertLess(r[phase + "_last_poll_s"], r[target])
            self.assertGreaterEqual(r[phase + "_deadline_seen_s"], r[target])
            self.assertGreaterEqual(r[phase + "_wait_end_s"], r[phase + "_deadline_seen_s"])
        ui.keys.side_effect = UserAbort()
        with self.assertRaises(UserAbort):
            ui.hold_until(ui.t)

    def test_write_and_flush_have_independent_stamps_including_failed_flush(self):
        valve = ValveController(True, "FAKE_ONLY", self.ui.now, self.advance)
        def write(command):
            self.advance(.001)
            return 1
        valve.device = SimpleNamespace(write=write, flush=lambda: self.advance(.002))
        result = valve.close_all()
        self.assertAlmostEqual(result["write_end_s"] - result["write_start_s"], .001)
        self.assertAlmostEqual(result["flush_end_s"] - result["flush_start_s"], .002)
        self.assertAlmostEqual(result["write_duration_ms"], 3)
        valve.device.flush = Mock(side_effect=OSError("flush"))
        with self.assertRaises(OSError):
            valve.open_channel(1)
        self.assertIn("flush_end_s", valve.events[-1])
        self.assertEqual(valve.events[-1]["status"], "failed")
        self.assertFalse(valve.events[-1]["flush_completed"])
        valve.device.write = Mock(side_effect=OSError("write"))
        with self.assertRaisesRegex(OSError, "write"):
            valve.close_all()
        self.assertIn("write_end_s", valve.events[-1])
        self.assertNotIn("flush_start_s", valve.events[-1])
