"""Standalone experiment setup, using only a fake PsychoPy dialog."""
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from protocol import load_protocol
from protocol_fixtures import write_test_protocol
from settings import show_settings


class Dialog:
    def __init__(self, **kwargs):
        self.data = {}
        self.controls = {}
        self.OK = True

    def addText(self, *args, **kwargs):
        pass

    def addField(self, label, initial, **kwargs):
        self.data[label] = initial
        field = self.controls[label] = Mock()
        field.text.return_value = field.currentText.return_value = initial
        return field

    def show(self):
        pass


class ParticipantSettingsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = write_test_protocol(folder.name)
        self.cfg, _ = load_protocol(self.path)
        self.details = {}

    def setup_dialog(self, before_show, **kwargs):
        fake = types.SimpleNamespace(gui=types.SimpleNamespace(Dlg=Dialog))
        with patch.dict(sys.modules, {"psychopy": fake, "serial": None}):
            return show_settings(self.path, self.cfg, before_show=before_show,
                                 participant_details=self.details, forced_execute=False, **kwargs)

    def test_retry_keeps_private_values_out_of_defaults_and_debug_handlers(self):
        def enter(dlg):
            self.assertEqual(self.details, {})
            self.assertEqual(dlg.data["气流量（L/min）"], "3")
            dlg.data["气流量（L/min）"] = "4.25"
            for label in ("被试编号", "姓名", "年龄（周岁）", "性别"):
                dlg.controls[label].blockSignals.assert_called_once_with(True)
            dlg.controls["被试编号"].text.return_value = " P99 "
            dlg.controls["姓名"].text.return_value = " 示例甲 "
            dlg.controls["年龄（周岁）"].text.return_value = "3.5"
            dlg.controls["性别"].currentText.return_value = "女"

        def correct(dlg):
            self.assertEqual(self.details, {})
            self.assertEqual(dlg.data["气流量（L/min）"], "4.25")
            self.assertEqual(dlg.data["被试编号"], "P99")
            self.assertEqual(dlg.data["姓名"].strip(), "示例甲")
            self.assertEqual(dlg.data["性别"], "女")
            self.assertEqual(dlg.data["年龄（周岁）"], "3.5")
            dlg.controls["年龄（周岁）"].text.return_value = "25"

        edits = iter([enter, correct])
        cfg, _, participant, room = self.setup_dialog(lambda dlg: next(edits)(dlg))
        self.assertEqual((participant, room), ("P99", "1"))
        self.assertEqual(cfg["airflow_l_min"], 4.25)
        self.assertEqual(self.details, dict(participant="P99", name="示例甲", age=25, gender="女"))
        for key in self.details:
            self.assertNotIn(key, cfg)
        stored = self.path.read_text(encoding="utf-8")
        self.assertNotIn("示例甲", stored)
        self.assertNotIn("P99", stored)

    def test_optional_fields_and_parameter_only_mode(self):
        self.setup_dialog(None, participant="TEST")
        self.assertEqual(self.details, dict(participant="TEST", name="", age=None, gender=""))
        self.details.clear()

        def check(dlg):
            self.assertFalse(set(dlg.controls) & {"被试编号", "姓名", "年龄（周岁）", "性别"})

        self.setup_dialog(check, include_identity=False)
        self.assertEqual(self.details, {})

    def test_cancel_discards_private_input(self):
        before = self.path.read_bytes()

        def cancel(dlg):
            dlg.controls["姓名"].text.return_value = "示例乙"
            dlg.OK = False

        self.assertIsNone(self.setup_dialog(cancel))
        self.assertEqual(self.details, {})
        self.assertEqual(self.path.read_bytes(), before)
