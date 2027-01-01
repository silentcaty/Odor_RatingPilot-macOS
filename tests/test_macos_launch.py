"""Exercise the portable entry points without a GUI or serial devices."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("check_lab", ROOT / "macos" / "check.py")
check_lab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_lab)


class PortableEntryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="气味 迁移_", dir=ROOT / "tests")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for name in ("app", "config/profiles", "macos"):
            (self.root / name).mkdir(parents=True)
        (self.root / "app" / "workbench.py").touch()
        (self.root / "config" / "config.json").write_text("{}", encoding="utf-8")
        (self.root / "run.py").write_text(
            "import json, sys\nprint(json.dumps(sys.argv[1:]))\n", encoding="utf-8")

    def copy_clean_checkout(self):
        config = self.root / "config/config.json"
        config.unlink()
        for path in ("run.py", "app/profiles.py", "app/release_profiles.py", "app/storage.py", "app/protocol.py", "app/serial_ports.py",
                     "config/defaults.json", "config/profiles/original.json", "config/profiles/demo20.json"):
            shutil.copyfile(ROOT/path, self.root/path)
        return config

    def offline(self, *args):
        return subprocess.run([sys.executable, "-B", "-X", "utf8", *args], cwd=self.root,
                              capture_output=True, encoding="utf-8", errors="replace", timeout=30)

    def test_clean_start_initializes_once_but_imports_do_not(self):
        config = self.copy_clean_checkout()
        result = self.offline("-c", "import sys, run; sys.path.insert(0, 'app'); import profiles, protocol")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(config.exists())
        result = self.offline("run.py", "list")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("* original", result.stdout)
        self.assertIn("demo20", result.stdout)
        self.assertIn("预实验 V1.0", result.stdout)
        saved = json.loads(config.read_bytes())
        self.assertEqual(saved, json.loads((self.root/"config/defaults.json").read_bytes()))
        self.assertEqual((saved["active_profile"], saved["batch"]), ("original", "I"))
        self.assertFalse(saved["execute_hardware"] or saved["delay_calibrated"] or saved["mapping_confirmed"])
        self.assertIsNone(saved["port"])
        saved.update(port="/dev/cu.usbmodem55", active_profile="demo20")
        before = json.dumps(saved).encode("utf-8")
        config.write_bytes(before)
        result = self.offline("run.py", "list")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("* demo20", result.stdout)
        self.assertEqual(config.read_bytes(), before)

    def test_environment_check_can_be_first_launch(self):
        config = self.copy_clean_checkout()
        check_lab.check_paths(self.root)
        self.assertTrue(config.is_file())
        before = config.stat().st_mtime_ns
        check_lab.check_paths(self.root)
        self.assertEqual(config.stat().st_mtime_ns, before)

    def test_update_dispatch_does_not_initialize_local_settings(self):
        config = self.copy_clean_checkout()
        (self.root/"macos/update.py").write_text("import sys\nprint(sys.argv[1:])", encoding="utf-8")
        result = self.offline("run.py", "update", "--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--help", result.stdout)
        self.assertFalse(config.exists())

    def test_path_probe_leaves_results_and_new_package_unchanged(self):
        (self.root / "data").mkdir()
        saved = self.root / "data" / "原始记录.csv"
        saved.write_bytes(b"sample")
        files = set(self.root.rglob("*"))
        check_lab.check_paths(self.root)
        self.assertEqual(set(self.root.rglob("*")), files)
        self.assertEqual(saved.read_bytes(), b"sample")

    def test_missing_profile_folder_fails(self):
        (self.root / "config" / "profiles").rename(self.root / "wrong")
        with self.assertRaises(FileNotFoundError):
            check_lab.check_paths(self.root)

    def test_protocol_errors_are_reported(self):
        (self.root / "run.py").write_text(
            "import sys\nif '--plan' in sys.argv: sys.exit('bad profile')", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "bad profile"):
            check_lab.check_protocol(self.root)

    def launch(self, *args, python=sys.executable):
        script = self.root / "macos" / "launch.sh"
        shutil.copy2(ROOT / "macos" / "launch.sh", script)
        return subprocess.run(
            [str(script), *args], env=dict(os.environ, ODOR_PYTHON=python),
            cwd=ROOT / "tests", capture_output=True, encoding="utf-8", errors="replace", timeout=30)

    @unittest.skipUnless(sys.platform == "darwin", "Requires macOS Finder launcher permissions")
    def test_finder_launcher_finds_its_project_from_another_directory(self):
        sys.path.insert(0, str(ROOT / "app"))
        self.addCleanup(sys.path.pop, 0)
        from desktop_entry import ensure_launcher
        shutil.copy2(ROOT / "macos/launch.sh", self.root / "macos/launch.sh")
        bundle = ensure_launcher(self.root)
        result = subprocess.run([str(bundle / "Contents/MacOS/OdorRatingPilot")],
                                env=dict(os.environ, ODOR_PYTHON=sys.executable),
                                cwd=self.root.parent, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), ["console"])

    def test_launcher_preserves_arguments_and_dispatches_self_check(self):
        args = ["dimensions", "--participant", "中文 编号", "--plan"]
        result = self.launch(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), args)
        (self.root / "macos" / "check.py").write_text("raise SystemExit(9)", encoding="utf-8")
        self.assertEqual(self.launch("--check").returncode, 9)

    def test_launcher_invalid_override_is_not_ignored(self):
        result = self.launch(python=str(self.root / "missing-python"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ODOR_PYTHON", result.stderr)
