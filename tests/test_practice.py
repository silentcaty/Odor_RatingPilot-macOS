"""Exercise the real scale/guide code with scripted stimuli, no GUI or serial."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import experiment
from protocol_fixtures import write_test_protocol
from test_rating_ui import Stim, scripted_ui


def choices(practice):
    if practice:
        yield {"keys": ["space"]}  # incomplete submission must stay on this page
    points = [(0, 2), (1, 4), (2, 6), (3, 7), (0, 5)] if practice else list(enumerate([1, 2, 3, 4]))
    for i, value in points:
        yield {"pos": (-.45 + (value-1)*1.04/6, [.25, .075, -.10, -.275][i]), "down": True}
        yield {}
    yield {"pos": (.51, -.411), "down": True} if practice else {"keys": ["space"]}


class PracticeTests(unittest.TestCase):
    def run_task(self, batch="I", flags=(), abort_at=None, mode="dimensions"):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        config = write_test_protocol(folder)
        (folder / "odors.csv").write_text(
            "batch,odor_id,operator_label,channel,onset_delay_ms\nI,A,示例,3,\nII,B,示例,4,\n",
            encoding="utf-8-sig")
        output = folder / "run"
        ui = scripted_ui([])
        ui.refresh_hz = 60
        ui.smoke = "--smoke-test" in flags
        ui.cross = Stim()
        ui.cues = {}
        ui.close = Mock()
        ui.core = types.SimpleNamespace(wait=Mock(side_effect=AssertionError("Unexpected input wait")))
        ui.event.getKeys = lambda: ui.input.get("keys", [])
        ui.keys = experiment.PsychoPyUI.keys.__get__(ui)
        ui.question = lambda *a: dict(value=4, timeout=False, confirmed=True)
        screens = {}

        def flip(stims, capture=None):
            ui.time += 1/60
            if capture:
                screens[capture] = [getattr(stim, "text", "") for stim in stims]
            if ui.smoke or stims[0] is ui.cross:
                ui.input = {}
            elif capture in ("practice_four_scales_initial", "four_scales_initial"):
                ui.choices = choices(capture.startswith("practice_"))
                ui.input = next(ui.choices)
            elif capture is None:
                ui.input = next(ui.choices)
                if abort_at == "practice_ratings" and ui.timeline.stage == abort_at:
                    ui.input = {"keys": ["escape"]}
            else:
                ui.input = {"keys": ["escape" if capture == abort_at else "space"]}
            return ui.time

        def hold(deadline):
            if abort_at and ui.timeline and ui.timeline.stage == abort_at:
                ui.input = {"keys": ["escape"]}
                ui.keys()
            ui.time = max(ui.time, deadline)

        ui.flip = flip
        ui.hold_until = ui.inter_odor_wait = hold
        fake = types.SimpleNamespace(__version__="test")
        args = ["--config", str(config), "--batch", batch, "--participant", "OFFLINE",
                "--output", str(output), "--simulate", *flags]
        with patch.dict(sys.modules, {"psychopy": fake, "serial": None}), \
                patch.object(experiment, "PsychoPyUI", return_value=ui), redirect_stdout(io.StringIO()):
            experiment.main(mode, args)
        ui.close.assert_called_once()
        return json.loads((output / "session.json").read_text(encoding="utf-8")), screens, output

    def test_practice_uses_air_only_and_formal_trial_starts_blank(self):
        data, screens, _ = self.run_task()
        practice = data["practice"]
        self.assertEqual(practice["status"], "completed")
        self.assertEqual(practice["submit_via"], "button")
        self.assertEqual(practice["selection_counts"]["odor_intensity"], 2)
        self.assertIn("练习预览 · 全程仅清洁空气", screens["practice_intro"])
        self.assertIn("先看看四条量表，按空格开始白、黄、绿十字练习", screens["practice_intro"])
        self.assertIn("练习", screens["practice_four_scales_initial"][0])
        self.assertIn("第 1 个气味", screens["four_scales_initial"][0])
        labels = [r["phase"] for r in data["events"] if r["event"] == "phase"]
        self.assertEqual(labels[:8], ["instructions", "rating_guide", "practice_intro",
                                     "practice_white", "practice_yellow", "practice_green",
                                     "practice_ratings", "practice_done"])
        for before, after in (("white", "yellow"), ("yellow", "green"), ("green", "ratings")):
            elapsed = practice[after+"_on_s"] - practice[before+"_on_s"]
            self.assertAlmostEqual(elapsed, data["config"][before+"_s"] + 1/60)
        events = [e for e in data["events"] if e["phase"].startswith("practice_")]
        self.assertTrue(all(e["trial"] == "" and e["channel"] == "" for e in events))
        self.assertTrue(any(e["label"] == "评分尚未填全" for e in events))
        self.assertTrue(any(e["phase"] == "practice_done" and e.get("key") == "space" for e in events))
        self.assertEqual([e["command_hex"] for e in data["commands"]],
                         ["0x6F", "0x12", "0x32", "0x03", "0x23", "0x12", "0x32"])
        self.assertGreater(data["commands"][2]["command_before_s"], practice["ended_s"])
        self.assertEqual(len(data["trials"]), 1)
        self.assertIsNone(data["trials"][0]["previous_trial_end_s"])
        self.assertEqual(data["trials"][0]["inter_odor_wait_duration_s"], 0)
        self.assertEqual([r["value"] for r in data["responses"]], [1, 2, 3, 4])
        self.assertTrue(all(r["trial"] == 1 and r["selection_count"] == 1 for r in data["responses"]))

    def test_escape_at_preview_green_ratings_or_done_never_starts_a_formal_trial(self):
        for stage in ("practice_intro", "practice_green", "practice_ratings", "practice_done"):
            with self.subTest(stage=stage):
                data, _, output = self.run_task(abort_at=stage)
                self.assertEqual(data["status"], "aborted")
                self.assertEqual(data["practice"]["status"], "aborted")
                self.assertEqual(data["trials"], [])
                self.assertEqual(data["responses"], [])
                self.assertFalse((output / "trials.csv").exists())
                self.assertFalse((output / "responses.csv").exists())
                self.assertEqual([r["command_hex"] for r in data["commands"]], ["0x6F", "0x12", "0x32"])
                self.assertTrue(any(e.get("key") == "escape" and e["phase"] == stage for e in data["events"]))

    def test_second_batch_and_cli_overrides(self):
        for batch, flags, enabled in (("II", (), False), ("I", ("--no-practice",), False),
                                      ("II", ("--practice",), True)):
            with self.subTest(batch=batch, flags=flags):
                data, screens, _ = self.run_task(batch, flags, mode="memory")
                self.assertEqual(data["practice"]["enabled"], enabled)
                self.assertEqual("practice_intro" in screens, enabled)
                self.assertEqual([e["phase"] for e in data["events"] if e["event"] == "phase"][:3],
                                 ["instructions", "memory_instructions", "rating_guide"])
                self.assertEqual(len(data["trials"]), 1)
                self.assertEqual(len(data["responses"]), 5)

    def test_default_follows_version_batch_order(self):
        cfg = dict(batch="首轮", material_profile={"batches": [{"batch": "首轮"}, {"batch": "复测"}]})
        self.assertTrue(experiment.practice_enabled(cfg))
        self.assertFalse(experiment.practice_enabled(dict(cfg, batch="复测")))

    def test_smoke_records_separate_practice_and_formal_screens(self):
        data, screens, _ = self.run_task(flags=["--smoke-test"])
        self.assertEqual(data["status"], "completed")
        self.assertEqual(data["practice"]["status"], "completed")
        self.assertEqual(len(data["responses"]), 4)
        for step in ("initial", "hover", "selected"):
            self.assertIn("practice_four_scales_" + step, screens)
            self.assertIn("four_scales_" + step, screens)
