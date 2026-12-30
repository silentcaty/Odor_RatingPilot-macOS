"""Registration stays local, survives a batch change and is cleared between people."""
import io
import json
import os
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
from participant import LOCAL_FILE, normalize_participant, read_participant, save_participant

try:
    from workbench import C, W, Workbench
except ImportError as exc:
    if not str(exc.name).startswith("PyQt"):
        raise
    Workbench = None


class ParticipantTests(unittest.TestCase):
    def test_optional_fields_age_and_wrong_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            save_participant(folder, normalize_participant("S01"))
            self.assertIsNone(read_participant(folder, "S01"))
            info = normalize_participant(" S01 ", age=" 21 ")
            self.assertEqual(info, dict(participant="S01", name="", age=21, gender=""))
            save_participant(folder, info)
            self.assertEqual(read_participant(folder, "S01"), info)
            with self.assertRaises(ValueError):
                read_participant(folder, "S02")
        for age in ("-1", "0", "3.5", "121", "十八"):
            with self.assertRaisesRegex(ValueError, "年龄"):
                normalize_participant("S01", age=age)
        with self.assertRaisesRegex(ValueError, "编号"):
            normalize_participant(" ")

    def test_invalid_pipe_stops_before_startup(self):
        raw = json.dumps(normalize_participant("S02", name="示例")).encode()
        with patch.object(sys, "stdin", types.SimpleNamespace(buffer=io.BytesIO(raw))), \
                patch.object(sys, "stderr", io.StringIO()), patch.object(experiment, "Session") as session, \
                self.assertRaises(SystemExit):
            experiment.main("dimensions", ["--config", str(ROOT/"config/defaults.json"), "--simulate",
                                           "--participant=S01", "--participant-stdin"])
        session.assert_not_called()


@unittest.skipIf(Workbench is None, "Requires Qt")
class RegistrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = W.QApplication.instance() or W.QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = self.root / "config.json"
        (self.root/"profiles").mkdir()
        shutil.copyfile(ROOT/"config/profiles/original.json", self.root/"profiles/original.json")
        raw = json.loads((ROOT/"config/defaults.json").read_text(encoding="utf-8-sig"))
        raw.update(active_profile="original", batch="I")
        self.config.write_text(json.dumps(raw), encoding="utf-8")
        self.win = win = Workbench(self.config)
        self.addCleanup(win.deleteLater)
        win.subject.setText("S01")
        win.subject_name.setText(" 测试甲 ")
        win.subject_age.setText("23")
        win.subject_gender.setCurrentText("女")

    def test_two_batches_and_new_id(self):
        win = self.win
        self.assertEqual(win.airflow.text(), "3")
        win.airflow.setText("4.5")
        with patch("workbench.confirm", return_value=True):
            win.advance_batch()
        self.assertEqual(win.airflow.text(), "4.5")
        self.assertEqual((win.subject.text(), win.batch.currentText()), ("S01", "II"))
        self.assertEqual(self.details(), ("测试甲", "23", "女"))
        win.advance_batch()
        self.assertEqual((win.subject.text(), self.details()), ("", ("", "", "未填写")))
        win.subject.setText("S02")
        win.subject_name.setText("测试乙")
        win.subject.setText("S03")
        self.assertEqual(self.details(), ("测试乙", "", "未填写"))

    def details(self):
        w = self.win
        return w.subject_name.text().strip(), w.subject_age.text(), w.subject_gender.currentText()

    def test_name_entered_before_typing_id(self):
        win = self.win
        win.subject.clear()
        win.subject_name.setText("测试乙")
        for character in "S02":
            win.subject.insert(character)
        self.assertEqual(win.subject_name.text(), "测试乙")
        win.subject.editingFinished.emit()
        win.subject.setText("S03")
        self.assertEqual(self.details(), ("测试乙", "23", "女"))
        win.subject.selectAll()
        win.subject.backspace()
        win.subject.editingFinished.emit()
        self.assertEqual(self.details(), ("测试乙", "23", "女"))
        win.subject.insert("S05")
        with patch.object(win, "launch") as launch:
            win.run_task()
        self.assertEqual(launch.call_args.kwargs["participant_details"],
                         normalize_participant("S05", "测试乙", 23, "女"))

    def test_explicit_reset_and_finished_single_batch_clear_only_registration(self):
        w = self.win
        w.room.setCurrentIndex(1)
        w.airflow.setText("4.5")
        with patch("workbench.confirm", return_value=False):
            w.clear_registration.click()
        self.assertEqual((w.subject.text(), self.details()), ("S01", ("测试甲", "23", "女")))
        with patch("workbench.confirm", return_value=True):
            w.clear_registration.click()
        self.assertEqual((w.subject.text(), self.details()), ("", ("", "", "未填写")))
        w.next_batch.setChecked(False)
        for widget, value in ((w.subject, "S02"), (w.subject_name, "甲"), (w.subject_age, "26")):
            widget.insert(value)
        w.subject_gender.setCurrentIndex(1)
        w.advance_batch()
        for widget in (w.subject, w.subject_name, w.subject_age):
            self.assertFalse(widget.isUndoAvailable())
            self.assertEqual(widget.text(), "")
        self.assertEqual(w.subject_gender.currentIndex(), 0)
        self.assertEqual((w.room.currentText(), w.airflow.text()), ("2", "4.5"))

    def test_bad_age_is_rejected_before_launch(self):
        self.win.subject_age.setText("22.2")
        with patch.object(W.QMessageBox, "warning") as warning, patch.object(self.win, "launch") as launch:
            self.win.run_task()
        launch.assert_not_called()
        self.assertIn("年龄", warning.call_args.args[-1])

    def test_invalid_flow_never_launches(self):
        for value in ("", "0", "-1", "nan", "inf", "异常"):
            self.win.airflow.setText(value)
            with patch.object(W.QMessageBox, "warning") as warning, patch.object(self.win, "launch") as launch:
                self.win.run_task()
            launch.assert_not_called()
            self.assertIn("气流量", warning.call_args.args[-1])

    def test_console_pipe_to_early_exit_and_retry(self):
        win = self.win
        with patch.object(C.QProcess, "start") as start, patch.object(C.QProcess, "write") as write, \
                patch.object(C.QProcess, "closeWriteChannel") as close:
            win.run_task()
        close.assert_called_once()
        argv = start.call_args.args[1]
        self.assertNotIn("测试甲", str(argv))
        self.assertNotIn("测试甲", self.config.read_text(encoding="utf-8"))
        args = argv[argv.index("dimensions")+1:]
        self.assertIn("--simulate", args)
        self.assertEqual(float(args[args.index("--airflow-l-min")+1]), 3.)
        self.assertIn("--participant-stdin", args)
        ui = Mock(refresh_hz=60)
        ui.now.return_value = 0.0
        ui.page.side_effect = experiment.UserAbort("模拟退出")
        output = self.root / "run"
        stream = types.SimpleNamespace(buffer=io.BytesIO(write.call_args.args[0]))
        with patch.dict(sys.modules, {"psychopy": types.SimpleNamespace(__version__="test"), "serial": None}), \
                patch.object(sys, "stdin", stream), patch.object(sys, "stdout", io.StringIO()) as log, \
                patch.object(experiment, "PsychoPyUI", return_value=ui):
            experiment.main("dimensions", args + ["--output", str(output)])
            self.assertNotIn("测试甲", log.getvalue())
        self.assertEqual(json.loads((output/"session.json").read_text(encoding="utf-8"))["airflow_l_min"], 3.)
        self.assertEqual(read_participant(output, "S01"), normalize_participant("S01", "测试甲", 23, "女"))
        for path in output.iterdir():
            if path.is_file() and path.name != LOCAL_FILE:
                self.assertNotIn("测试甲", path.read_text(encoding="utf-8-sig"))
        with patch.object(W.QMessageBox, "warning"):
            win.finished(1)
        self.assertEqual(self.details(), ("测试甲", "23", "女"))
