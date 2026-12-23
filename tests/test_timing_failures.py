"""Detect serial and frame stalls with a virtual clock; never opens hardware."""
import math
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from hardware import ValveController
from presentation import present_odor


class FrameUI:
    def __init__(self, rating_flip_delay=0):
        self.t = 0.0
        self.rating_flip_delay = rating_flip_delay

    def now(self):
        return self.t

    def hold_until(self, deadline):
        self.t = max(self.t, deadline)

    def inter_odor_wait(self, deadline):
        self.hold_until(deadline)

    def fixation(self, color):
        self.t = (math.floor(self.t * 60 + 1e-8) + 1) / 60
        return self.t

    def begin_odor_ratings(self):
        self.t += self.rating_flip_delay
        return self.fixation("ratings")


class TimingFailureTests(unittest.TestCase):
    def present(self, close_write_delay=0, rating_flip_delay=0):
        ui = FrameUI(rating_flip_delay)

        class FakeSerial:
            def __init__(self, *args, **kwargs):
                pass

            def write(self, command):
                if command == b"!":  # CH1 close, 0x21.
                    ui.t += close_write_delay
                return len(command)

            def flush(self):
                pass

            def close(self):
                pass

        cfg = dict(white_s=2, yellow_s=2, green_s=3, inter_trial_s=15,
                   clean_air_channel=None, timing_tolerance_s=.05)
        valve = ValveController(True, "/dev/cu.OFFLINE_FAKE", ui.now,
                                lambda seconds: ui.hold_until(ui.now() + seconds))
        with patch.dict(sys.modules, {"serial": types.SimpleNamespace(Serial=FakeSerial)}):
            valve.connect()
            self.addCleanup(valve.shutdown)
            result = present_odor(ui, valve, dict(onset_delay_s=1, channel=1), cfg)
        self.assertEqual([event["command_hex"] for event in valve.events],
                         ["0x6F", "0x01", "0x21"])
        return result, valve.events

    def test_normal_frame_quantization_passes(self):
        result, _ = self.present()
        self.assertTrue(result["timing_pass"])
        self.assertLessEqual(result["green_visual_duration_error_s"], 1 / 60 + 1e-8)
        self.assertAlmostEqual(result["valve_close_completion_lateness_s"], 0)

    def test_slow_close_write_fails_even_when_close_started_on_time(self):
        result, events = self.present(close_write_delay=.5)
        self.assertAlmostEqual(result["valve_close_lateness_s"], 0)
        self.assertAlmostEqual(result["valve_close_completion_lateness_s"], .5)
        self.assertAlmostEqual(events[-1]["write_duration_ms"], 500)
        self.assertGreater(result["green_visual_duration_s"], 3.5)
        self.assertFalse(result["timing_pass"])

    def test_rating_flip_stall_fails_with_on_time_close(self):
        result, _ = self.present(rating_flip_delay=.2)
        self.assertAlmostEqual(result["valve_close_completion_lateness_s"], 0)
        self.assertGreater(result["green_visual_duration_error_s"], .2)
        self.assertFalse(result["timing_pass"])

    def test_small_close_write_delay_within_tolerance_still_passes(self):
        result, _ = self.present(close_write_delay=.01)
        self.assertAlmostEqual(result["valve_close_completion_lateness_s"], .01)
        self.assertTrue(result["timing_pass"])


if __name__ == "__main__":
    unittest.main()
