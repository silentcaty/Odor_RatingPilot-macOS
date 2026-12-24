"""Two complete example batches using an in-memory wire and virtual clock."""
import csv
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
import experiment
from rating_state import RatingsState
from respiration import RespirationRecorder
from test_protocol import FakeUI
from test_respiration import FakeDevice, wait_for


class BatchWorkflowTests(unittest.TestCase):
    def test_twenty_ratings_and_synchronized_capture_in_two_independent_sessions(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config = root/"config"/"config.json"
            (config.parent/"profiles").mkdir(parents=True)
            shutil.copyfile(ROOT/"config/profiles/demo20.json", config.parent/"profiles/demo20.json")
            settings = json.loads((ROOT/"config/defaults.json").read_text(encoding="utf-8-sig"))
            settings.update(active_profile="demo20", batch="I", repeats=1, port="/dev/cu.IN_MEMORY",
                            randomize=False, fullscreen=True, yellow_s=2, delay_ms=500)
            config.write_text(json.dumps(settings), encoding="utf-8")
            for batch, numbers in (("I", list(range(1, 12))), ("II", list(range(12, 21)))):
                with self.subTest(batch=batch):
                    self.check_batch(config, root/batch, batch, numbers)

    def test_real_data_uses_readable_names_with_unique_material_ids(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)/"data"
        for n, key in enumerate(("original", "v20260102_123456_12345678", "demo20"), 1):
            cfg = dict(execute_hardware=True, batch="II",
                       material_profile=dict(id=key, name="同名版本 / 复测"))
            path = experiment.session_directory(root, "S01", "memory", cfg, "20260103_120000")
            suffix = f" ({n})" if n > 1 else ""
            self.assertEqual(path, root / ("同名版本 _ 复测_2026-01-03" + suffix) / "S01" / "20260103_120000_memory_batchII")
            later = experiment.session_directory(root, "S02", "dimensions", cfg, "20260104_080000")
            self.assertEqual(later.parents[1], path.parents[1])
        cfg.pop("material_profile")
        self.assertEqual(experiment.session_directory(root, "S01", "memory", cfg, "now"),
                         root / "unversioned" / "S01" / "now_memory_batchII")
        for key in ("..", "../test", "A/B", "aux"):
            cfg["material_profile"] = {"id": key}
            with self.assertRaises(ValueError):
                experiment.session_directory(root, "S01", "memory", cfg, "now")

    def test_simulation_and_smoke_test_do_not_enter_real_version_folders(self):
        root = Path("data")
        cfg = dict(execute_hardware=False, batch="I", material_profile={"id": "original"})
        for test, expected in ((False, "演示"), (True, "自动界面检查")):
            path = experiment.session_directory(root, "CON", "dimensions", cfg, "now", smoke_test=test)
            self.assertEqual(path, root / expected / "_CON" / "now_dimensions_batchI")

    def check_batch(self, config, output, batch, numbers):
        wire = FakeDevice()
        wire.write = Mock(return_value=1)
        wire.flush = Mock()
        wire.close = Mock()
        ui = FakeUI()
        ui.refresh_hz = 60
        ui.close = lambda: None
        output_log = io.StringIO()
        def page(*a, **kw):
            if kw["capture"] == "instructions":
                self.assertIn(experiment.RESPIRATION_FOLDER_PREFIX + str(output.resolve()),
                              output_log.getvalue().splitlines())
            # The page appears on the next simulated display refresh.
            ui.timeline.phase(kw["capture"], ui.fixation(kw["capture"]))
        ui.page = page

        recorders = []
        def capture(*args, **kwargs):
            recorder = RespirationRecorder(*args, **kwargs)
            recorders.append(recorder)
            return recorder

        def ratings(trial, on_change):
            ui.t += .1
            wire.append(b"1.5,2.5,3.5\n")
            wait_for(lambda: recorders[0].status()["valid_samples"] >= trial)
            state = RatingsState([key for key, _, _ in experiment.ODOR_QUESTIONS], ui.now())
            for key in state.rows:
                state.choose(key, 4, ui.now())
            on_change(state.submit(ui.now(), "space"))
        ui.odor_ratings = ratings
        serial = types.SimpleNamespace(Serial=Mock(return_value=wire))
        with patch.dict(sys.modules, {"serial":serial, "psychopy":types.SimpleNamespace(__version__="offline")}), \
                patch("respiration.RespirationRecorder", side_effect=capture), \
                patch.object(experiment, "PsychoPyUI", return_value=ui), redirect_stdout(output_log):
            # Real execution with neither a monitor nor a recording flag still captures respiration.
            experiment.main("dimensions", ["--config", str(config), "--batch", batch, "--execute",
                            "--confirm-mapping", "--confirm-delay", "--participant", "FAKE",
                            "--output", str(output)])
        serial.Serial.assert_called_once()
        wire.close.assert_called_once()
        session = json.loads((output/"session.json").read_text(encoding="utf-8"))
        self.assertEqual(session["airflow_l_min"], 3)
        self.assertTrue(all(t["airflow_l_min"] == 3 for t in session["trials"]))
        with (output/"trials.csv").open(encoding="utf-8-sig") as stream:
            self.assertEqual({float(r["airflow_l_min"]) for r in csv.DictReader(stream)}, {3})
        self.assertEqual(session["status"], "completed")
        self.assertEqual(session["respiration"]["valid_samples"], len(numbers))
        self.assertIn(f"本批呼吸有效采样点：{len(numbers)}", output_log.getvalue().splitlines())
        self.assertEqual(session["annotated_samples"], len(numbers))
        self.assertEqual([t["material_number"] for t in session["trials"]], numbers)
        self.assertEqual(len(session["responses"]), 4*len(numbers))
        cmds = [(row["event"],row["channel"]) for row in session["commands"]]
        expected = [("all_close", None), ("open", 12)]
        for ch in range(1, len(numbers)+1):
            expected += [("close", 12), ("open", ch), ("close", ch), ("open", 12)]
        self.assertEqual(cmds, expected + [("close", 12)])
        with (output/"respiration"/"annotated.csv").open(encoding="utf-8-sig", newline="") as f:
            annotated = list(csv.DictReader(f))
        self.assertEqual([int(r["material_number"]) for r in annotated], numbers)
        self.assertTrue(all(r["phase"]=="odor_ratings" and r["marker_indices"] for r in annotated))
        with (output/"respiration"/"markers.csv").open(encoding="utf-8-sig", newline="") as f:
            markers = list(csv.DictReader(f))
        self.assertEqual([float(r["session_s"]) for r in markers],
                         [r["command_before_s"] for r in session["commands"]])
