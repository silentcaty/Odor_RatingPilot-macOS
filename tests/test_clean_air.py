"""CH12 continuous-air regressions. All serial ports and UI are simulated."""
import io
import shutil
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
import experiment
from hardware import ValveController
from presentation import present_odor
from protocol import CLOSE_COMMANDS, OPEN_COMMANDS, load_protocol
from profiles import CONFIG_TEMPLATE, load_profile, layout as box_layout
from protocol_fixtures import write_test_protocol
from rating_state import RatingsState
from test_protocol import FakeUI


class CleanAirTests(unittest.TestCase):
    def controller(self):
        ui = FakeUI()
        wire = Mock()
        wire.write.return_value = 1
        valve = ValveController(True, "/dev/cu.FAKE_ONLY", ui.now,
                                lambda seconds: ui.hold_until(ui.now()+seconds))
        with patch.dict(sys.modules, {"serial": types.SimpleNamespace(Serial=Mock(return_value=wire))}):
            valve.connect()
        self.addCleanup(valve.shutdown)
        valve.select_air(12)
        return ui, valve, wire

    def test_close_and_open_are_adjacent_with_no_sleep_in_both_directions(self):
        ui, valve, wire = self.controller()
        for destination in (1, 12, 11, 12):
            ui.hold_until(ui.now()+.1)
            with patch.object(valve, "wait", wraps=valve.wait) as wait:
                closed, opened = valve.switch_channel(destination)
            wait.assert_not_called()
            self.assertEqual(closed["command_after_s"], opened["command_before_s"])
            self.assertEqual(opened["command_gap_before_ms"], 0)
            self.assertEqual(valve.active_channel, destination)
        self.assertEqual([call.args[0] for call in wire.write.call_args_list],
                         [b"\x6f", b"\x12", b"\x32", b"\x01", b"\x21", b"\x12",
                          b"\x32", b"\x11", b"\x31", b"\x12"])

    def test_same_air_channel_does_not_close_or_reopen(self):
        _, valve, wire = self.controller()
        wire.reset_mock()
        self.assertEqual(valve.switch_channel(12), (None, None))
        wire.write.assert_not_called()

    def test_invalid_target_is_rejected_before_closing_clean_air(self):
        _, valve, wire = self.controller()
        wire.reset_mock()
        with self.assertRaises(ValueError):
            valve.switch_channel(13)
        wire.write.assert_not_called()
        self.assertEqual(valve.active_channel, 12)

    def test_failed_air_close_never_opens_odor_and_recovers_on_exit(self):
        _, valve, wire = self.controller()
        wire.reset_mock()
        wire.write.side_effect = [OSError("close failed"), 1]
        with self.assertRaisesRegex(OSError, "close failed"):
            valve.switch_channel(1)
        self.assertEqual([call.args[0] for call in wire.write.call_args_list], [b"\x32"])
        self.assertFalse(valve.state_known)
        valve.shutdown()
        self.assertEqual([call.args[0] for call in wire.write.call_args_list], [b"\x32", b"\x6f"])

    def test_failed_odor_open_does_not_leave_air_state_falsely_known(self):
        _, valve, wire = self.controller()
        wire.reset_mock()
        wire.write.side_effect = [1, OSError("open failed"), 1]
        with self.assertRaisesRegex(OSError, "open failed"):
            valve.switch_channel(1)
        self.assertFalse(valve.state_known)
        valve.shutdown()
        self.assertEqual([call.args[0] for call in wire.write.call_args_list],
                         [b"\x32", b"\x01", b"\x6f"])

    def test_air_continues_through_white_yellow_and_returns_before_ratings(self):
        for delay in (0, .8, 2):
            with self.subTest(delay=delay), tempfile.TemporaryDirectory() as folder:
                cfg, odors = load_protocol(write_test_protocol(folder))
                self.assertEqual(cfg["clean_air_channel"], 12)
                ui, valve, wire = self.controller()
                original_fixation = ui.fixation
                def fixation(color):
                    self.assertEqual(valve.active_channel, 1 if color == "green" else 12)
                    return original_fixation(color)
                ui.fixation = fixation
                row = present_odor(ui, valve, dict(odors[0], onset_delay_s=delay), cfg)
                self.assertTrue(row["timing_pass"])
                self.assertAlmostEqual(row["clean_air_off_before_s"], row["valve_target_s"])
                self.assertEqual(row["air_to_odor_gap_ms"], 0)
                self.assertEqual(row["odor_to_air_gap_ms"], 0)
                self.assertLessEqual(row["clean_air_on_after_s"], row["odor_ratings_on_s"])
                self.assertEqual(valve.active_channel, 12)
                valve.shutdown()
                self.assertEqual([call.args[0] for call in wire.write.call_args_list],
                                 [b"\x6f", b"\x12", b"\x32", b"\x01", b"\x21", b"\x12", b"\x32"])

    def test_abort_during_odor_closes_active_odor_and_releases_port(self):
        with tempfile.TemporaryDirectory() as folder:
            cfg, odors = load_protocol(write_test_protocol(folder))
        self.assertEqual(cfg["clean_air_channel"], 12)
        ui, valve, wire = self.controller()
        hold = ui.hold_until
        def interrupted(deadline):
            if ui.flips and ui.flips[-1][0] == "green":
                raise experiment.UserAbort("escape")
            hold(deadline)
        ui.hold_until = interrupted
        with self.assertRaises(experiment.UserAbort):
            try:
                present_odor(ui, valve, odors[0], cfg)
            finally:
                valve.shutdown()
        self.assertEqual(wire.write.call_args.args, (b"\x21",))
        wire.close.assert_called_once()

    def test_both_batch_mappings_reserve_ch12_and_match_twenty_one_odors(self):
        all_ids = []
        for batch, ids in (("I", list(range(1, 12))), ("II", list(range(13, 23)))):
            cfg, odors = load_protocol(CONFIG_TEMPLATE, execute_override=False, profile_id="original", overrides=dict(batch=batch))
            self.assertEqual(cfg["clean_air_channel"], 12)
            self.assertEqual([odor["odor_id"] for odor in odors],
                             [f"O{i:02d}" for i in ids])
            self.assertEqual([odor["channel"] for odor in odors], list(range(1, len(odors)+1)))
            all_ids.extend(odor["odor_id"] for odor in odors)
        self.assertEqual(len(set(all_ids)), 21)

    def test_full_layout_has_exact_names_and_correct_virtual_to_physical_channels(self):
        layout = [dict(row, batch=batch) for batch in ("I", "II")
                  for row in box_layout(load_profile(CONFIG_TEMPLATE, "original"), batch)]
        names = ["甜橙", "铃兰", "雪松", "苦艾酒", "蛋糕", "香蕉", "烤红薯", "爆玉米",
                 "皮革", "动物", "含羞草", "清洁空气", "丁醇", "湿润土壤", "根茎土壤",
                 "DMTS", "PEA", "alpha Pinene", "Geraniol", "鸢尾", "三甲氨", "机油",
                 "空瓶", "清洁空气"]
        self.assertEqual(len(layout), 24)
        for number, row in enumerate(layout, 1):
            self.assertEqual(row["operator_label"], names[number-1])
            self.assertEqual(row["batch"], "I" if number <= 12 else "II")
            self.assertEqual(row["bottle_id"], "ABCD"[(number-1)//6] + str((number-1)%6+1))
            self.assertEqual(int(row["channel"]), (number-1) % 12+1)
            role = "clean_air" if number in (12, 24) else "empty" if number == 23 else "odor"
            self.assertEqual(row["role"], role)
            self.assertEqual(row["material_number"], number - (number > 12) if role == "odor" else "")
            self.assertEqual(row["odor_id"], f"O{number:02d}" if role == "odor" else "")

    def test_only_odor_rows_enter_trials_and_empty_d5_is_excluded(self):
        layout = [dict(row, batch=batch) for batch in ("I", "II")
                  for row in box_layout(load_profile(CONFIG_TEMPLATE, "original"), batch)]
        odors = [row for batch in ("I", "II") for row in
                 load_protocol(CONFIG_TEMPLATE, execute_override=False, profile_id="original", overrides=dict(batch=batch))[1]]
        fields = ("batch", "odor_id", "operator_label", "channel", "bottle_id", "material_number")
        self.assertEqual([tuple(row[key] for key in fields) for row in odors],
                         [tuple(row[key] for key in fields) for row in layout if row["role"] == "odor"])
        _, second = load_protocol(CONFIG_TEMPLATE, execute_override=False, profile_id="original", overrides=dict(batch="II"))
        self.assertEqual([odor["channel"] for odor in second], list(range(1, 11)))
        self.assertFalse({12, 23, 24} & {int(odor["odor_id"][1:]) for odor in odors})

    def test_both_full_tasks_and_batches_keep_air_on_every_nonodor_page(self):
        for mode in ("dimensions", "memory"):
            for batch in ("I", "II"):
                with self.subTest(mode=mode, batch=batch), tempfile.TemporaryDirectory() as folder:
                    config = Path(folder)/"config.json"
                    cfg = json.loads(CONFIG_TEMPLATE.read_text(encoding="utf-8"))
                    cfg.update(active_profile="original", batch=batch, rest_every=2, rest_s=.1, repeats=1)
                    config.write_text(json.dumps(cfg), encoding="utf-8")
                    (config.parent/"profiles").mkdir()
                    shutil.copyfile(CONFIG_TEMPLATE.parent/"profiles/original.json", config.parent/"profiles/original.json")
                    output = Path(folder)/"run"
                    controllers = []
                    def factory(*args, **kwargs):
                        controller = ValveController(*args, **kwargs)
                        controllers.append(controller)
                        return controller
                    def assert_air():
                        self.assertEqual(controllers[-1].active_channel, 12)
                    ui = FakeUI()
                    ui.refresh_hz = 60
                    ui.close = Mock()
                    pages = []
                    def page(lines, **kwargs):
                        assert_air()
                        pages.append(lines[0])
                    ui.page = page
                    ui.prepare_odor_ratings = lambda trial: assert_air()
                    begin = ui.begin_odor_ratings
                    def begin_ratings():
                        assert_air()
                        return begin()
                    ui.begin_odor_ratings = begin_ratings
                    def ratings(trial, on_change):
                        assert_air()
                        state = RatingsState([key for key, _, _ in experiment.ODOR_QUESTIONS], ui.now())
                        for key in state.rows:
                            state.choose(key, 4, ui.now())
                        on_change(state.submit(ui.now(), "space"))
                    ui.odor_ratings = ratings
                    def question(key, question, options, trial, smoke_value=None):
                        assert_air()
                        return dict(value=1 if key == "memory_kind" else 4, timeout=False,
                                    page_on_s=ui.now(), first_choice_rt_s=.1, confirm_rt_s=.2,
                                    selection_count=1)
                    ui.question = question
                    argv = ["task", "--config", str(config), "--simulate", "--participant", "OFFLINE",
                            "--output", str(output)]
                    with patch.dict(sys.modules, {"serial": None, "psychopy": types.SimpleNamespace(__version__="fake")}), \
                            patch.object(experiment, "ValveController", side_effect=factory), \
                            patch.object(experiment, "PsychoPyUI", return_value=ui), \
                            patch.object(sys, "argv", argv), redirect_stdout(io.StringIO()):
                        experiment.main(mode)
                    saved = json.loads((output/"session.json").read_text(encoding="utf-8"))
                    self.assertEqual(saved["status"], "completed")
                    self.assertEqual(len(saved["trials"]), 11 if batch == "I" else 10)
                    expected = ["0x6F", "0x12"]
                    for trial in saved["trials"]:
                        expected.extend(["0x32", f'0x{OPEN_COMMANDS[trial["channel"]]:02X}',
                                         f'0x{CLOSE_COMMANDS[trial["channel"]]:02X}', "0x12"])
                        self.assertTrue(trial["timing_pass"])
                    expected.append("0x32")  # Close CH12 only when leaving the final page.
                    self.assertEqual([event["command_hex"] for event in saved["commands"]], expected)
                    self.assertTrue(any("休息" in page for page in pages))
                    self.assertIn("任务已完成", pages[-1])
                    self.assertTrue(controllers[-1]._shutdown_done)
                    ui.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
