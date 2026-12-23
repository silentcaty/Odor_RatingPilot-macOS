import copy
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from protocol import load_protocol
from settings import show_settings, write_defaults
from protocol_fixtures import write_test_protocol


class Dialog:
    edits = {}
    cancel = False

    def __init__(self, **kwargs):
        self.data = {}
        self.OK = not self.cancel

    def addText(self, *args, **kwargs):
        pass

    def addField(self, label, initial, **kwargs):
        self.data[label] = self.edits.get(label, initial)

    def show(self):
        pass


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = write_test_protocol(self.temp.name)

    def test_named_dialog_saves_milliseconds_and_seconds_without_subject_identity(self):
        cfg, _ = load_protocol(self.path)
        Dialog.cancel = False
        Dialog.edits = {"被试编号": "测试01", "delay：绿色前提前开阀（毫秒）": "1200",
                        "试次间隔，含评分（秒）": "15"}
        fake = types.SimpleNamespace(gui=types.SimpleNamespace(Dlg=Dialog))
        with patch.dict(sys.modules, {"psychopy": fake, "serial": None}):
            updated, odors, participant, room = show_settings(self.path, cfg)
        stored = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(stored["delay_ms"], 1200)
        self.assertEqual(stored["inter_trial_s"], 15)
        self.assertAlmostEqual(odors[0]["onset_delay_s"], 1.2)
        self.assertNotIn("participant", stored)
        self.assertEqual(participant, "测试01")
        self.assertEqual(room, "1")

    def test_cancel_does_not_write_settings(self):
        cfg, _ = load_protocol(self.path)
        before = self.path.read_bytes()
        Dialog.cancel = True
        Dialog.edits = {}
        try:
            with patch.dict(sys.modules, {"psychopy": types.SimpleNamespace(gui=types.SimpleNamespace(Dlg=Dialog))}):
                result = show_settings(self.path, cfg)
            self.assertIsNone(result)
            self.assertEqual(self.path.read_bytes(), before)
        finally:
            Dialog.cancel = False

    def test_write_defaults_keeps_other_configuration(self):
        cfg, _ = load_protocol(self.path)
        original = copy.deepcopy(cfg["grouping_draft"])
        cfg["delay_ms"] = 900
        write_defaults(self.path, cfg)
        stored = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(stored["grouping_draft"], original)
        self.assertEqual(stored["delay_ms"], 900)
        self.assertNotIn("config_path", stored)

    def test_forced_simulation_stays_simulated(self):
        cfg, _ = load_protocol(self.path)
        Dialog.cancel = False
        Dialog.edits = {"被试编号": "S01", "运行模式": "真实控制"}
        fake = types.SimpleNamespace(gui=types.SimpleNamespace(Dlg=Dialog))
        with patch.dict(sys.modules, {"psychopy": fake, "serial": None}):
            updated, _, _, _ = show_settings(self.path, cfg, forced_execute=False)
        self.assertFalse(updated["execute_hardware"])


if __name__ == "__main__":
    unittest.main()
