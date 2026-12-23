"""Optional recording integration; every device and recorder is a test double."""
import csv
import io
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
import experiment
from hardware import ValveController
from protocol_fixtures import write_test_protocol
from rating_state import RatingsState
from test_protocol import FakeUI


class RespirationIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.config = write_test_protocol(self.folder)
        cfg = json.loads(self.config.read_text(encoding="utf-8"))
        cfg.update(mapping_confirmed=True, delay_calibrated=True,
                   fullscreen=True, port="/dev/cu.FAKE_RESPIRATION_PORT")
        self.config.write_text(json.dumps(cfg), encoding="utf-8")

    def run_fake_task(self, *, record=False, start_error=None, stop_error=None,
                      running_error=None, abort_during_green=False,
                      stop_delay_s=0, close_active_error=None):
        output = self.folder / ("recorded" if record else "disabled")
        timeline, recorders = [], []
        wire = Mock()
        wire.write.side_effect = lambda data: (timeline.append(("write", data)) or 1)
        wire.close.side_effect = lambda: timeline.append(("serial_close",))
        fake_serial = types.SimpleNamespace(Serial=Mock(return_value=wire))
        ui = FakeUI()
        ui.refresh_hz = 60
        ui.page = lambda *a, **k: None
        ui.close = lambda: timeline.append(("ui_close",))
        original_hold = ui.hold_until
        aborted = []

        def hold(deadline):
            if abort_during_green and not aborted and ui.flips and ui.flips[-1][0] == "green":
                aborted.append(True)
                raise experiment.UserAbort("test abort during odor")
            original_hold(deadline)
        ui.hold_until = hold
        original_close_active = ValveController.close_active

        def close_active(valve):
            if close_active_error and aborted:
                raise close_active_error
            return original_close_active(valve)

        def ratings(trial, on_change):
            state = RatingsState([key for key, _, _ in experiment.ODOR_QUESTIONS], ui.now())
            for key in state.rows:
                state.choose(key, 4, ui.now())
            on_change(state.submit(ui.now(), "space"))
        ui.odor_ratings = ratings

        class Recorder:
            def __init__(self, device, folder, now, metadata):
                self.device, self.folder = device, folder
                self.now, self.metadata = now, metadata
                self.state = "created"
                self.markers = []
                recorders.append(self)

            def start(self):
                timeline.append(("recorder_start",))
                self.state = "running"
                if start_error:
                    raise start_error
                return self

            def status(self):
                return dict(state=self.state, error=running_error, valid_samples=0)

            def record_marker(self, record):
                self.markers.append(dict(record))

            def stop(self):
                timeline.append(("recorder_stop",))
                ui.t += stop_delay_s
                self.state = "stopped"
                if stop_error:
                    raise stop_error

        argv = ["task.py", "--config", str(self.config), "--execute", "--participant", "TEST",
                "--output", str(output)]
        argv.append("--record-respiration" if record else "--no-record-respiration")
        modules = dict(serial=fake_serial, psychopy=types.SimpleNamespace(__version__="offline_fake"),
                       respiration=types.SimpleNamespace(RespirationRecorder=Recorder) if record else None)
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.dict(sys.modules, modules), patch.object(sys, "argv", argv), \
                patch.object(experiment, "PsychoPyUI", return_value=ui), \
                patch.object(experiment, "trial_order", side_effect=lambda odors, *a: (42, [odors[0]])), \
                patch.object(ValveController, "close_active", close_active), \
                redirect_stdout(stdout), redirect_stderr(stderr):
            if start_error:
                with self.assertRaises(type(start_error)) as caught:
                    experiment.main("dimensions")
                self.assertIs(caught.exception, start_error)
            else:
                experiment.main("dimensions")
        if not record or start_error:
            self.assertNotIn(experiment.RESPIRATION_FOLDER_PREFIX, stdout.getvalue())
        data = json.loads((output / "session.json").read_text(encoding="utf-8"))
        return data, timeline, recorders, wire, ui, stderr.getvalue()

    def test_opt_out_does_not_load_recorder_or_add_respiration_data(self):
        data, timeline, recorders, wire, _, _ = self.run_fake_task()
        self.assertNotIn("respiration", data)
        self.assertEqual(recorders, [])
        self.assertEqual([x[1] for x in timeline if x[0] == "write"],
                         [b"o", b"\x12", b"\x32", b"\x01", b"\x21", b"\x12", b"\x32"])
        wire.close.assert_called_once()

    def test_real_signal_monitor_requires_recording_before_hardware_start(self):
        with patch.object(experiment, "ValveController") as controller, \
                redirect_stderr(io.StringIO()) as stderr, self.assertRaises(SystemExit):
            experiment.main("memory", ["--config", str(self.config), "--execute", "--participant", "TEST",
                                       "--no-record-respiration", "--signal", "--observer-screen", "1"])
        self.assertIn("真实呼吸波形需勾选同步采集呼吸信号", stderr.getvalue())
        controller.assert_not_called()

    def test_recording_shares_port_and_clock_and_preserves_commands_and_trial_timing(self):
        baseline, _, _, _, _, _ = self.run_fake_task()
        recorded, timeline, recorders, wire, ui, _ = self.run_fake_task(record=True)
        recorder = recorders[0]
        self.assertIs(recorder.device, wire)
        self.assertEqual(recorder.now, ui.now)
        self.assertEqual(recorder.folder, self.folder / "recorded" / "respiration")
        self.assertEqual(recorder.metadata["port"], "/dev/cu.FAKE_RESPIRATION_PORT")
        self.assertEqual(recorder.metadata["baud"], 115200)
        self.assertEqual(recorder.metadata["channel_mapping"], "unknown")
        self.assertEqual(recorder.metadata["protocol"], "observed_ascii_three_columns")
        self.assertTrue(recorder.metadata['controller_writes_may_occur'])
        self.assertEqual(recorded["commands"], baseline["commands"])
        for key in ("white_on_s", "yellow_on_s", "green_on_s", "green_off_s",
                    "valve_on_before_s", "valve_off_after_s", "timing_pass"):
            self.assertEqual(recorded["trials"][0][key], baseline["trials"][0][key])
        self.assertEqual(timeline[:3], [("write", b"o"), ("write", b"\x12"), ("recorder_start",)])
        self.assertLess(timeline.index(("recorder_stop",)), timeline.index(("serial_close",)))
        self.assertEqual(recorded["respiration"]["state"], "stopped")
        self.assertEqual(recorded["respiration"]["valid_samples"], 0)

    def test_phase_markers_share_trial_clock_and_command_timestamps(self):
        data, _, _, _, _, _ = self.run_fake_task(record=True)
        folder = self.folder / "recorded"
        with (folder/"events.csv").open(encoding="utf-8-sig", newline="") as f:
            events = list(csv.DictReader(f))
        self.assertEqual(len(events), len(data["events"]))
        self.assertEqual(events[-1]["status"], "completed")
        self.assertFalse((folder/"preview.jpg").exists())
        self.assertFalse((folder/"live.json").exists())
        phases = {e["phase"]:float(e["session_s"]) for e in events if e["event"] == "phase"}
        for name in ("white", "yellow", "green", "odor_ratings"):
            self.assertEqual(phases[name], data["trials"][0][name+"_on_s"])
        self.assertEqual([float(e["session_s"]) for e in events if e["event"] == "valve"],
                         [r["command_before_s"] for r in data["commands"]])

    def test_start_failure_still_stops_recording_and_releases_port_without_odor(self):
        error = OSError("test recorder startup failure")
        data, timeline, _, wire, _, _ = self.run_fake_task(record=True, start_error=error)
        self.assertEqual(data["status"], "error")
        self.assertIn("startup failure", data["error"])
        self.assertEqual(data["trials"], [])
        self.assertEqual([x[1] for x in timeline if x[0] == "write"], [b"o", b"\x12", b"\x32"])
        self.assertLess(timeline.index(("recorder_stop",)), timeline.index(("serial_close",)))
        wire.close.assert_called_once()

    def test_markers_backfill_startup_and_include_final_close_once(self):
        data, _, recorders, _, _, _ = self.run_fake_task(record=True, abort_during_green=True)
        markers = recorders[0].markers
        self.assertEqual(markers, data['commands'])
        self.assertEqual([row['event'] for row in markers], ['all_close', 'open', 'close', 'open', 'close'])
        self.assertEqual([row['channel'] for row in markers], [None, 12, 12, 1, 1])
        self.assertTrue(all(row['status'] == 'written' for row in markers))
        self.assertLess(markers[0]['command_before_s'], markers[1]['command_before_s'])

    def test_stop_failure_is_saved_and_does_not_prevent_valve_cleanup(self):
        data, timeline, _, wire, _, stderr = self.run_fake_task(
            record=True, stop_error=RuntimeError("test recorder stop failure"))
        self.assertEqual(data["status"], "completed")
        self.assertIn("stop failure", data["respiration_stop_error"])
        self.assertIn("退出呼吸采集失败", stderr)
        self.assertLess(timeline.index(("recorder_stop",)), timeline.index(("serial_close",)))
        wire.close.assert_called_once()

    def test_abort_closes_active_odor_before_waiting_for_recorder_and_has_no_duplicate_close(self):
        data, timeline, _, wire, _, _ = self.run_fake_task(
            record=True, abort_during_green=True, stop_delay_s=5)
        self.assertEqual(data["status"], "aborted")
        close_index = timeline.index(("write", b"\x21"))
        self.assertLess(close_index, timeline.index(("recorder_stop",)))
        self.assertLess(timeline.index(("recorder_stop",)), timeline.index(("serial_close",)))
        self.assertEqual([x[1] for x in timeline if x[0] == "write"], [b"o", b"\x12", b"\x32", b"\x01", b"\x21"])
        self.assertLess(data["commands"][-1]["command_before_s"] - data["trials"][0]["green_on_s"], .021)
        wire.close.assert_called_once()

    def test_failed_early_close_recovers_shutdown_before_waiting_for_recorder(self):
        data, timeline, _, wire, _, stderr = self.run_fake_task(
            record=True, abort_during_green=True, stop_delay_s=5,
            close_active_error=RuntimeError("test early close failed"))
        self.assertEqual(data["status"], "aborted")
        self.assertIn("test early close failed", data["respiration_pre_stop_close_error"])
        self.assertIn("立即尝试恢复关阀", stderr)
        self.assertLess(timeline.index(("write", b"\x21")), timeline.index(("recorder_stop",)))
        self.assertLess(timeline.index(("serial_close",)), timeline.index(("recorder_stop",)))
        self.assertEqual([x[1] for x in timeline if x[0] == "write"], [b"o", b"\x12", b"\x32", b"\x01", b"\x21"])
        wire.close.assert_called_once()

    def test_background_error_is_saved_and_warned_once(self):
        data, _, _, _, _, stderr = self.run_fake_task(record=True, running_error="test USB disconnected")
        self.assertEqual(data["respiration"]["error"], "test USB disconnected")
        self.assertEqual(stderr.count("呼吸采集警告"), 1)

    def test_status_exception_is_saved_and_warned_without_losing_session(self):
        session = experiment.Session(self.folder / "status_failure", {},
                                     {"clean_air_channel": None}, [], [], 42)
        session.respiration = Mock()
        session.respiration.status.side_effect = RuntimeError("test status failed")
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            session.save(ValveController())
            session.save(ValveController())
        data = json.loads((session.folder / "session.json").read_text(encoding="utf-8"))
        self.assertIn("test status failed", data["respiration"]["error"])
        self.assertEqual(stderr.getvalue().count("呼吸采集警告"), 1)

    def test_simulation_and_smoke_recording_are_rejected_before_any_device(self):
        for flag in ("--simulate", "--smoke-test"):
            with self.subTest(flag=flag), patch.object(sys, "argv", ["task.py", flag, "--record-respiration"]), \
                    patch.object(experiment, "ValveController") as controller, \
                    redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
                experiment.main("dimensions")
            self.assertEqual(caught.exception.code, 2)
            controller.assert_not_called()

    def test_configured_simulation_cannot_generate_recorded_data(self):
        argv = ["task.py", "--config", str(self.config), "--participant", "TEST", "--record-respiration"]
        with patch.object(sys, "argv", argv), \
                patch.dict(sys.modules, {"psychopy": types.SimpleNamespace(__version__="offline_fake")}), \
                patch.object(experiment, "ValveController") as controller, \
                redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            experiment.main("dimensions")
        self.assertEqual(caught.exception.code, 2)
        controller.assert_not_called()

    def test_plan_describes_recording_without_importing_psychopy_or_device(self):
        for flags, recording in ((["--record-respiration"], True), (["--execute"], True),
                                 (["--execute", "--no-record-respiration"], False), (["--simulate"], False)):
            with self.subTest(flags=flags), \
                    patch.dict(sys.modules, {"psychopy": None, "serial": None, "respiration": None}), \
                    patch.object(experiment, "ValveController") as controller, redirect_stdout(io.StringIO()) as out:
                experiment.main("dimensions", ["--config", str(self.config), "--plan", *flags])
                self.assertEqual("呼吸采集已选择" in out.getvalue(), recording)
                controller.assert_not_called()


if __name__ == "__main__":
    unittest.main()
