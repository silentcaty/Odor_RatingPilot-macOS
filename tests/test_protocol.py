import copy
import json
import math
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from protocol import CLOSE_COMMANDS, load_protocol, provisional_group, trial_order
from protocol_fixtures import write_test_protocol
from hardware import ValveController
from presentation import present_odor
from experiment import Session, UserAbort
from rating_state import RatingsState
import experiment


class FakeUI:
    def __init__(self):
        self.t = 0.0
        self.flips = []

    def now(self):
        return self.t

    def hold_until(self, deadline):
        self.t = max(self.t, deadline)

    def inter_odor_wait(self, deadline):
        self.waited_for_interval = True
        self.hold_until(deadline)

    def fixation(self, color):
        self.t = (math.floor(self.t*60+1e-8)+1)/60
        self.flips.append((color, self.t))
        return self.t

    def prepare_odor_ratings(self, trial):
        pass

    def begin_odor_ratings(self):
        return self.fixation("ratings")


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.config_path = write_test_protocol(temp.name)
        self.cfg, self.odors = load_protocol(self.config_path)

    def controller(self, ui):
        valve = ValveController(now=ui.now, wait=lambda s: ui.hold_until(ui.now()+s))
        valve.connect()
        valve.select_air(self.cfg["clean_air_channel"])
        self.addCleanup(valve.shutdown)
        return valve

    def temporary_protocol(self, mutate):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        cfg = copy.deepcopy(self.cfg)
        cfg.pop("config_path", None)
        mutate(cfg)
        (folder / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
        (folder / "odors.csv").write_text((self.config_path.parent / "odors.csv").read_text(encoding="utf-8"), encoding="utf-8")
        return folder / "config.json"

    def test_preview_never_needs_serial(self):
        ui = FakeUI()
        valve = ValveController(False, now=ui.now, wait=lambda s: ui.hold_until(ui.now()+s))
        with patch.dict(sys.modules, {"serial": None}):
            valve.connect()
            valve.select_air(self.cfg["clean_air_channel"])
            result = present_odor(ui, valve, self.odors[0], self.cfg)
            valve.shutdown()
        self.assertTrue(result["timing_pass"])
        self.assertTrue(all(not e["executed"] for e in valve.events))

    def test_lead_times_and_channel_bytes(self):
        for delay in (0.0, .35, 2.0):
            for channel, command in ((1, "0x01"), (10, "0x10"), (11, "0x11")):
                with self.subTest(delay=delay, channel=channel):
                    ui = FakeUI()
                    valve = self.controller(ui)
                    odor = dict(self.odors[0], onset_delay_s=delay, channel=channel)
                    row = present_odor(ui, valve, odor, self.cfg)
                    opened = [e["command_hex"] for e in valve.events if e["event"] == "open"]
                    self.assertEqual(opened, ["0x12", command, "0x12"])
                    self.assertLessEqual(abs(row["estimated_arrival_minus_green_s"]), 1/60+.00001)
                    self.assertTrue(row["timing_pass"])
                    self.assertAlmostEqual(row["valve_open_duration_s"],
                                           delay+self.cfg["green_s"]-row["estimated_arrival_minus_green_s"])

    def test_minimum_interval_independent_of_fast_ratings(self):
        ui = FakeUI()
        valve = self.controller(ui)
        first = present_odor(ui, valve, self.odors[0], self.cfg)
        second = present_odor(ui, valve, self.odors[1], self.cfg, first["green_off_s"])
        self.assertGreaterEqual(second["white_on_s"]-first["green_off_s"], self.cfg["inter_trial_s"])
        self.assertTrue(ui.waited_for_interval)
        self.assertGreater(second["inter_odor_wait_duration_s"], 0)
        self.assertLessEqual(second["yellow_on_s"]-second["white_on_s"], self.cfg["white_s"]+1/60+.0001)

    def test_green_transitions_to_ratings_without_white_or_post_odor_wait(self):
        ui = FakeUI()
        valve = self.controller(ui)
        row = present_odor(ui, valve, self.odors[0], self.cfg)
        self.assertEqual([phase for phase, _ in ui.flips], ["white", "yellow", "green", "ratings"])
        self.assertEqual(row["green_off_s"], row["odor_ratings_on_s"])
        self.assertLessEqual(row["rating_transition_s"], 1/60+.00001)

    def test_slow_ratings_do_not_add_another_interval(self):
        ui = FakeUI()
        valve = self.controller(ui)
        first = present_odor(ui, valve, self.odors[0], self.cfg)
        ui.hold_until(first["green_off_s"]+20)
        second = present_odor(ui, valve, self.odors[1], self.cfg, first["green_off_s"])
        self.assertEqual(second["inter_odor_wait_duration_s"], 0)

    def test_ten_seconds_of_ratings_leaves_five_seconds_of_rest(self):
        ui = FakeUI()
        valve = self.controller(ui)
        first = present_odor(ui, valve, self.odors[0], self.cfg)
        ui.hold_until(first["green_off_s"]+10)
        second = present_odor(ui, valve, self.odors[1], self.cfg, first["green_off_s"])
        self.assertAlmostEqual(second["inter_odor_wait_duration_s"], 5)

    def test_global_delay_milliseconds_and_channel_override(self):
        p = self.temporary_protocol(lambda c: c.update(delay_ms=1200))
        cfg, odors = load_protocol(p)
        self.assertAlmostEqual(odors[0]["onset_delay_s"], 1.2)
        self.assertEqual(odors[0]["effective_delay_ms"], 1200)
        self.assertFalse(odors[0]["delay_calibrated"])
        csv_path = p.parent/"odors.csv"
        csv_path.write_text(csv_path.read_text(encoding="utf-8").replace('A,O01,待填写实际气味01,1,',
                                                       'A,O01,待填写实际气味01,1,750'), encoding="utf-8")
        _, odors = load_protocol(p)
        self.assertAlmostEqual(odors[0]["onset_delay_s"], .75)
        self.assertTrue(odors[0]["delay_calibrated"])
        self.assertEqual(odors[1]["effective_delay_ms"], 1200)

    def test_real_mode_accepts_confirmed_measured_global_delay(self):
        p = self.temporary_protocol(lambda c: c.update(delay_ms=1200, delay_calibrated=True,
                                                       mapping_confirmed=True, fullscreen=True))
        cfg, odors = load_protocol(p, True)
        self.assertTrue(cfg["execute_hardware"])
        self.assertTrue(all(o["delay_calibrated"] for o in odors))

    def test_slow_serial_is_flagged(self):
        ui = FakeUI()
        valve = self.controller(ui)
        original = valve.open_channel
        def slow(channel, **kwargs):
            ui.t += .20
            return original(channel, **kwargs)
        valve.open_channel = slow
        row = present_odor(ui, valve, self.odors[0], self.cfg)
        self.assertFalse(row["timing_pass"])
        self.assertGreater(row["valve_open_lateness_s"], .1)

    def test_real_run_rejects_unverified_mapping_and_missing_delay(self):
        with self.assertRaisesRegex(ValueError, "mapping_confirmed"):
            load_protocol(self.config_path, True)
        p = self.temporary_protocol(lambda c: c.update(mapping_confirmed=True, fullscreen=True))
        with self.assertRaisesRegex(ValueError, "delay_ms"):
            load_protocol(p, True)

    def test_invalid_timing_and_numbers_fail_before_connect(self):
        for key, value in (("yellow_s", 1), ("white_s", -1), ("green_s", float("nan")), ("repeats", 1.5)):
            with self.subTest(key=key):
                p = self.temporary_protocol(lambda c: c.update({key: value}))
                with self.assertRaises(ValueError):
                    load_protocol(p)

    def test_air_channel_conflict_rejected(self):
        for channel in (None, 6, 13, "12", True):
            with self.subTest(channel=channel), self.assertRaisesRegex(ValueError, "清洁空气"):
                load_protocol(self.config_path, overrides={"clean_air_channel": channel})
        p = self.temporary_protocol(lambda c: c.pop("clean_air_channel"))
        with self.assertRaisesRegex(ValueError, "清洁空气"):
            load_protocol(p)

    def test_legacy_csv_cannot_rate_ch12(self):
        with (self.config_path.parent/"odors.csv").open("a", encoding="utf-8") as f:
            f.write("A,O12,非法占用空气,12,\n")
        with self.assertRaisesRegex(ValueError, "清洁空气"):
            load_protocol(self.config_path)

    def test_order_is_reproducible_complete_and_avoids_boundary_repeat(self):
        self.cfg["repeats"] = 3
        seed, order = trial_order(self.odors, "S01", "memory", self.cfg)
        self.assertEqual((seed, order), trial_order(self.odors, "S01", "memory", self.cfg))
        self.assertEqual(len(order), len(self.odors)*3)
        self.assertTrue(all(a["odor_id"] != b["odor_id"] for a,b in zip(order, order[1:])))

    def base_row(self):
        return dict(mode="memory", status="completed", timing_pass=True, odor_intensity=4,
                    odor_arousal=4, odor_pleasantness=6, odor_familiarity=6,
                    memory_kind="specific", memory_pleasantness=4)

    def test_four_provisional_groups(self):
        for positive in (True, False):
            for memory in (True, False):
                row = self.base_row()
                row.update(odor_pleasantness=6 if positive else 2,
                           memory_pleasantness=4 if positive else 2,
                           odor_familiarity=6 if memory else 2,
                           memory_kind="specific" if memory else "none")
                label, _ = provisional_group(row, self.cfg)
                self.assertIn("positive" if positive else "negative", label)
                self.assertIn("specific_memory" if memory else "low_familiar_no_memory", label)

    def test_uncertain_timeout_and_general_never_become_no_memory(self):
        for kind in ("", None, "uncertain", "general", "specific"):
            row = dict(self.base_row(), odor_familiarity=2, memory_kind=kind)
            label, _ = provisional_group(row, self.cfg)
            self.assertEqual(label, "")
        row = dict(self.base_row(), odor_familiarity=2, memory_kind="recognition")
        self.assertIn("low_familiar_no_memory", provisional_group(row, self.cfg)[0])

    def test_mismatch_missing_and_bad_timing_have_no_group(self):
        for changes in (dict(memory_pleasantness=1), dict(memory_pleasantness=None),
                        dict(odor_intensity=None), dict(timing_pass=False), dict(mode="dimensions")):
            self.assertEqual(provisional_group(dict(self.base_row(), **changes), self.cfg)[0], "")

    def test_partial_write_logs_failure_then_shutdown_closes(self):
        valve = ValveController(True)
        valve.device = Mock()
        valve.device.write.side_effect = [0, 1]
        with self.assertRaises(IOError):
            valve.close_all()
        self.assertEqual(valve.events[0]["status"], "failed")
        device = valve.device
        valve.shutdown()
        device.close.assert_called_once()
        self.assertEqual(device.write.call_args.args, (b"o",))

    def test_abort_during_green_can_close_in_finally(self):
        ui = FakeUI()
        original = ui.hold_until
        def abort(deadline):
            if ui.flips and ui.flips[-1][0] == "green":
                raise UserAbort()
            original(deadline)
        ui.hold_until = abort
        valve = ValveController(now=ui.now, wait=lambda s: original(ui.now()+s))
        valve.connect()
        valve.select_air(self.cfg["clean_air_channel"])
        with self.assertRaises(UserAbort):
            try:
                present_odor(ui, valve, self.odors[0], self.cfg)
            finally:
                valve.shutdown()
        self.assertEqual(valve.events[-1]["command_hex"], "0x21")

    def test_partial_answers_are_saved_and_unicode_roundtrips(self):
        with tempfile.TemporaryDirectory() as folder:
            session = Session(Path(folder)/"run", {"participant": "测试"}, self.cfg, self.odors, [], 42)
            session.trials.append({"status": "rating", "odor_intensity": 5})
            session.responses.append({"question_key": "memory_kind", "value": None, "timeout": True})
            session.save(ValveController())
            payload = json.loads((session.folder/"session.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["trials"][0]["odor_intensity"], 5)
            self.assertIsNone(payload["responses"][0]["value"])
            self.assertEqual(payload["participant"], "测试")

    def test_csv_saving_creates_missing_parent_directories(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"设备检查记录"/"nested"/"commands.csv"
            experiment.write_csv(path,[{"event":"open","channel":1}])
            self.assertTrue(path.is_file())
            self.assertIn("open",path.read_text(encoding="utf-8-sig"))

    def run_fake_task(self, mode, abort=False):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        output = Path(temp.name)/"session"
        config_path = write_test_protocol(temp.name)
        ui = FakeUI()
        ui.refresh_hz = 60
        ui.page = lambda *a, **k: None
        ui.close = lambda: None
        ui.question = lambda key, question, options, trial, smoke_value=None: dict(
            value=smoke_value if smoke_value else len(options)//2+1,
            first_choice_rt_s=.1, confirm_rt_s=.2, selection_count=1,
            timeout=False, page_on_s=ui.now())
        def ratings(trial, on_change):
            state = RatingsState([key for key, _, _ in experiment.ODOR_QUESTIONS], ui.now())
            on_change(state.snapshot())
            for key in state.rows:
                state.choose(key, 4, ui.now())
                on_change(state.snapshot())
            result = state.submit(ui.now(), "space")
            on_change(result)
            return result
        ui.odor_ratings = ratings
        if abort:
            original = ui.hold_until
            def hold(deadline):
                if ui.flips and ui.flips[-1][0] == "green":
                    raise UserAbort("test_abort")
                original(deadline)
            ui.hold_until = hold
        fake_psychopy = types.SimpleNamespace(gui=None, __version__="offline_fake")
        argv = ["task.py", "--config", str(config_path), "--simulate", "--participant", "TEST",
                "--output", str(output), "--smoke-memory-kind", "none"]
        with patch.dict(sys.modules, {"psychopy": fake_psychopy}), patch.object(sys, "argv", argv), \
                patch.object(experiment, "PsychoPyUI", return_value=ui):
            experiment.main(mode)
        return json.loads((output/"session.json").read_text(encoding="utf-8"))

    def test_full_tasks_preserve_all_trials_and_skip_memory_pages(self):
        for mode, responses_per_trial in (("dimensions", 4), ("memory", 5)):
            with self.subTest(mode=mode):
                data = self.run_fake_task(mode)
                self.assertEqual(data["status"], "completed")
                self.assertEqual(len(data["trials"]), len(self.odors))
                self.assertEqual(len(data["responses"]), len(self.odors)*responses_per_trial)
                self.assertTrue(all(t["status"] == "completed" for t in data["trials"]))
                self.assertEqual([c["command_hex"] for c in data["commands"][-3:]],
                                 [f'0x{CLOSE_COMMANDS[data["trials"][-1]["channel"]]:02X}', "0x12", "0x32"])
                self.assertEqual(sum(c["command_hex"] == "0x6F" for c in data["commands"]),1)
                self.assertEqual(data["config"]["rest_every"], 0)
                self.assertEqual(data["config"]["inter_trial_s"], 15)

    def test_task_abort_saves_status_and_allclose(self):
        data = self.run_fake_task("dimensions", abort=True)
        self.assertEqual(data["status"], "aborted")
        self.assertEqual(data["trials"][0]["status"], "aborted")
        self.assertIn("green_on_s", data["trials"][0])
        self.assertEqual(data["commands"][-1]["command_hex"],
                         f'0x{CLOSE_COMMANDS[data["trials"][0]["channel"]]:02X}')
        self.assertEqual(len(data["responses"]), 0)


if __name__ == "__main__":
    unittest.main()
