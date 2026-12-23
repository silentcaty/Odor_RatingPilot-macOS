"""File-lock regressions; no PsychoPy window or hardware is used."""
import csv
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from experiment import Session
import experiment
from hardware import ValveController
from protocol import load_protocol
from protocol_fixtures import write_test_protocol
from storage import atomic_write_text, move_exclusive
import test_protocol


class StorageTests(unittest.TestCase):
    def session(self, folder):
        config = write_test_protocol(folder)
        cfg, odors = load_protocol(config)
        session = Session(Path(folder)/"run", {"participant": "离线测试"}, cfg, odors, [], 42)
        session.responses.append({"question_key": "odor_intensity", "value": 3})
        return session

    def test_transient_lock_retries_without_truncating_old_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"responses.csv"
            path.write_text("old", encoding="utf-8")
            replace = Path.replace
            attempts = []
            def flaky(source, destination):
                attempts.append(source)
                self.assertEqual(path.read_text(encoding="utf-8"), "old")
                if len(attempts) < 3:
                    raise PermissionError("temporarily locked")
                return replace(source, destination)
            with patch.object(Path, "replace", flaky), patch("storage.time.sleep") as wait:
                self.assertEqual(atomic_write_text(path, "new"), path)
            self.assertEqual(path.read_text(encoding="utf-8"), "new")
            self.assertEqual(wait.call_count, 2)
            self.assertEqual(list(Path(folder).glob("*.recovery_*")), [])

    def test_locked_csv_continues_saving_new_answers_and_recovers_after_unlock(self):
        with tempfile.TemporaryDirectory() as folder:
            session = self.session(folder)
            valve = ValveController()
            session.save(valve)
            target = session.folder/"responses.csv"
            before = target.read_bytes()
            replace = Path.replace
            def locked(source, destination):
                if destination == target:
                    raise PermissionError("Excel lock")
                return replace(source, destination)
            with patch.object(Path, "replace", locked), patch("storage.time.sleep"), redirect_stdout(io.StringIO()):
                for value in (4, 5):
                    session.responses[0]["value"] = value
                    session.save(valve)
                    payload = json.loads((session.folder/"session.json").read_text(encoding="utf-8"))
                    self.assertEqual(payload["responses"][0]["value"], value)
                recovery = session.saved_paths["responses.csv"]
                with recovery.open(encoding="utf-8-sig", newline="") as handle:
                    self.assertEqual(list(csv.DictReader(handle))[0]["value"], "5")
                self.assertEqual(target.read_bytes(), before)
                self.assertEqual(len(list(session.folder.glob("responses.recovery_*.csv"))), 1)
            session.save(valve)
            self.assertEqual(session.saved_paths["responses.csv"], target)
            self.assertFalse(recovery.exists())
            self.assertIn(",5", target.read_text(encoding="utf-8-sig"))

    def test_locked_json_keeps_complete_parseable_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            session = self.session(folder)
            with patch.object(Path, "replace", side_effect=PermissionError("locked")), \
                    patch("storage.time.sleep"), redirect_stdout(io.StringIO()):
                session.save(ValveController())
            saved = session.saved_paths["session.json"]
            self.assertNotEqual(saved.name, "session.json")
            payload = json.loads(saved.read_text(encoding="utf-8"))
            self.assertEqual(payload["participant"], "离线测试")
            self.assertEqual(payload["responses"][0]["value"], 3)
            self.assertIn("saved_at", payload)

    def test_configuration_reports_failure_instead_of_claiming_it_was_applied(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"config.json"
            path.write_text('{"old": true}', encoding="utf-8")
            with patch.object(Path, "replace", side_effect=PermissionError("locked")), \
                    patch("storage.time.sleep"), self.assertRaisesRegex(PermissionError, "完整内容保留"):
                atomic_write_text(path, '{"new": true}')
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"old": True})
            self.assertEqual(len(list(Path(folder).glob("config.recovery_*.json"))), 1)

    def test_disk_failure_propagates_without_retries_or_destroying_existing_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"session.json"
            path.write_text("old", encoding="utf-8")
            with patch.object(Path, "replace", side_effect=OSError(28, "disk full")), \
                    patch("storage.time.sleep") as wait, self.assertRaises(OSError):
                atomic_write_text(path, "new", allow_recovery=True)
            wait.assert_not_called()
            self.assertEqual(path.read_text(encoding="utf-8"), "old")

    def test_csv_export_failure_still_preserves_authoritative_json(self):
        with tempfile.TemporaryDirectory() as folder:
            session = self.session(folder)
            with patch.object(experiment, "write_csv", side_effect=OSError(28, "disk full")), \
                    redirect_stdout(io.StringIO()):
                session.save(ValveController())
            payload = json.loads(session.saved_paths["session.json"].read_text(encoding="utf-8"))
            self.assertEqual(payload["responses"][0]["value"], 3)
            self.assertIn("responses.csv", session.export_errors)

    def test_open_reader_keeps_its_snapshot_and_new_readers_see_the_update(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"responses.csv"
            path.write_text("old", encoding="utf-8")
            with path.open(encoding="utf-8") as reader:
                saved = atomic_write_text(path, "new", allow_recovery=True)
                self.assertEqual(saved, path)
                self.assertEqual(saved.read_text(encoding="utf-8"), "new")
                self.assertEqual(reader.read(), "old")

    def test_create_only_cannot_replace_an_existing_config(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "中文 目录" / "config.json"
            atomic_write_text(path, "old", create_only=True)
            with self.assertRaises(FileExistsError):
                atomic_write_text(path, "new", create_only=True)
            self.assertEqual(path.read_text(encoding="utf-8"), "old")
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_move_rejects_existing_file_and_empty_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            for is_dir in (True, False):
                with self.subTest(is_dir=is_dir):
                    source, target = (Path(folder)/f"{name}_{is_dir}" for name in ("source", "target"))
                    if is_dir:
                        source.mkdir()
                        target.mkdir()
                    else:
                        source.write_bytes(b"source")
                        target.write_bytes(b"target")
                    with self.assertRaises(FileExistsError):
                        move_exclusive(source, target)
                    self.assertTrue(source.exists() and target.exists())
                    if not is_dir:
                        self.assertEqual(target.read_bytes(), b"target")


class FinalSaveTests(unittest.TestCase):
    def test_original_task_error_survives_final_save_error_and_cleanup_runs(self):
        helper = test_protocol.ProtocolTests()
        helper.setUp()
        self.addCleanup(helper.doCleanups)
        original_save = Session.save
        # Reuse the complete fake-task fixture, injecting an error during a page.
        def save(session, valve):
            if "error" in session.info:
                raise PermissionError("final save failure")
            return original_save(session, valve)
        controllers = []
        def controller(*args, **kwargs):
            valve = ValveController(*args, **kwargs)
            controllers.append(valve)
            return valve
        # run_fake_task supplies its own UI; fail in its presentation stage.
        with patch.object(Session, "save", save), \
                patch.object(experiment, "ValveController", side_effect=controller), \
                patch.object(experiment, "present_odor", side_effect=RuntimeError("original task failure")), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()), \
                self.assertRaisesRegex(RuntimeError, "original task failure"):
            helper.run_fake_task("dimensions")
        used = [valve for valve in controllers if valve.events]
        self.assertEqual(len(used), 1)
        self.assertTrue(used[0]._shutdown_done)


if __name__ == "__main__":
    unittest.main()
