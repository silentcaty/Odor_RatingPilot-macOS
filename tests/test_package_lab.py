"""Test with disposable inputs, independent of lab settings and participant files."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import BadZipFile, ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "tools"))
import package_lab
from profiles import blank_profile
from protocol import load_protocol
from protocol_fixtures import write_test_protocol


class PortablePackageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "气味 评分"
        for name in (*package_lab.REQUIRED, "docs/入门.md", "docs/演示.png",
                     "app/example.py", "tests/example.py"):
            file = self.root / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(b"example")
        self.version = self.root / "VERSION"
        self.version.write_text("5.0.1\n", encoding="utf-8")
        self.profiles = self.root / "config/profiles"
        self.profiles.mkdir(parents=True)
        self.template = self.profiles.parent / "defaults.json"
        self.template.write_bytes((ROOT / "config/defaults.json").read_bytes())
        self.config = write_test_protocol(self.profiles.parent)
        settings = json.loads(self.config.read_text(encoding="utf-8"))
        settings.update(active_profile="original", batch="II", execute_hardware=True, mapping_confirmed=True,
                        delay_calibrated=True, port="COM8", config_path=str(self.config),
                        participant="PRIVATE")
        self.config.write_text(json.dumps(settings), encoding="utf-8")
        for version in ("A", "original"):
            profile = blank_profile(20)
            profile.update(schema=3, name="测试 " + version, id=version)
            for box in profile["boxes"]:
                for slot in box["slots"]:
                    if slot["role"] == "odor":
                        slot["operator_label"] = "材料 " + slot["odor_id"]
            profile["boxes"][3]["slots"][2].update(operator_label="甜橙", concentration="0.1", unit="%")
            (self.profiles / f"{version}.json").write_text(json.dumps(profile), encoding="utf-8")

    def test_only_allowlisted_materials_and_clean_settings_round_trip(self):
        for name in ("archive/old.py", "data/session.json", "设备检查记录/notes.md",
                     "config/profiles/original.recovery_1.json", "config/profiles/已删除/old.json",
                     "config/local.json", "tests/cache/a.py",
                     "macos/python_path.txt", "macos/my_setup.command", "docs/private.csv",
                     ".venv/run.py", "app/__pycache__/session.pyc", "releases/older.zip"):
            file = self.root / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(b"PRIVATE")
        before = self.config.read_bytes()
        output = package_lab.build_package(self.root)
        self.assertTrue(output.parent.samefile(self.root / "releases"))
        self.assertEqual(before, self.config.read_bytes())
        self.assertEqual(output.name, "Odor_RatingPilot-macOS_v5.0.1.zip")
        dest = self.root / "另一台 电脑"
        with ZipFile(output) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.read("Odor_RatingPilot-macOS/VERSION"), self.version.read_bytes())
            expected = (*package_lab.REQUIRED, "docs/入门.md", "docs/演示.png", "app/example.py",
                        "tests/example.py", "config/config.json", "config/defaults.json", "config/profiles/A.json",
                        "config/profiles/original.json")
            self.assertCountEqual(archive.namelist(), ["Odor_RatingPilot-macOS/" + x for x in expected])
            archive.extractall(dest)
        moved = dest / "Odor_RatingPilot-macOS/config/config.json"
        self.assertEqual((moved.parent / "profiles/original.json").read_bytes(),
                         (self.profiles / "original.json").read_bytes())
        settings = json.loads(moved.read_text(encoding="utf-8"))
        self.assertFalse(settings["execute_hardware"])
        self.assertFalse(settings["mapping_confirmed"])
        self.assertFalse(settings["delay_calibrated"])
        self.assertIsNone(settings["port"])
        self.assertNotIn("config_path", settings)
        self.assertNotIn("participant", settings)
        self.assertEqual(settings["batch"], "II")
        cfg, odors = load_protocol(moved)
        self.assertEqual(cfg["active_profile"], "original")
        self.assertEqual(cfg["batch"], "II")
        self.assertEqual(cfg["clean_air_channel"], 12)
        self.assertEqual(len(odors), 9)
        self.assertEqual(odors[-1]["channel"], 9)
        self.assertEqual(odors[-1]["box_id"], "D")
        self.assertEqual(odors[-1]["slot"], 3)
        self.assertEqual(odors[-1]["bottle_id"], "D3")
        self.assertEqual(odors[-1]["material_number"], 20)
        self.assertEqual(odors[-1]["odor_id"], "M020")
        self.assertEqual(odors[-1]["operator_label"], "甜橙")
        self.assertEqual(odors[-1]["concentration"], "0.1")
        self.assertEqual(len(load_protocol(moved, overrides={"batch": "I"})[1]), 11)

    def test_clean_checkout_packages_template_without_creating_local_settings(self):
        self.config.unlink()
        settings = json.loads(self.template.read_bytes())
        settings.update(execute_hardware=True, mapping_confirmed=True, delay_calibrated=True,
                        port="COM8", participant="PRIVATE")
        self.template.write_text(json.dumps(settings), encoding="utf-8")
        with ZipFile(package_lab.build_package(self.root)) as archive:
            config = archive.read("Odor_RatingPilot-macOS/config/config.json")
            self.assertEqual(config, archive.read("Odor_RatingPilot-macOS/config/defaults.json"))
            self.assertNotIn(b"PRIVATE", config)
            data = json.loads(config)
            self.assertEqual((data["active_profile"], data["batch"]), ("original", "I"))
            self.assertIsNone(data["port"])
            self.assertFalse(data["execute_hardware"] or data["mapping_confirmed"] or data["delay_calibrated"])
        self.assertFalse(self.config.exists())

    def test_release_rebuild_ignores_file_timestamps(self):
        first = package_lab.build_package(self.root, self.root / "first.zip", reproducible=True)
        with ZipFile(first) as archive:
            self.assertTrue(all(entry.date_time == (1980, 1, 1, 0, 0, 0)
                                for entry in archive.infolist()))
        second = package_lab.build_package(self.root, self.root / "second.zip", reproducible=True)
        self.assertEqual(first.read_bytes(), second.read_bytes())

    def test_both_zip_types_keep_finder_launchers_executable(self):
        for release in (True, False):
            with ZipFile(package_lab.build_package(self.root, reproducible=release)) as archive:
                for entry in archive.infolist():
                    launcher = entry.filename.endswith((".command", "/macos/launch.sh"))
                    self.assertEqual((entry.external_attr >> 16) & 0o777,
                                     0o755 if launcher else 0o644, entry.filename)

    def test_repeat_packaging_keeps_each_version_and_material_revision(self):
        first = package_lab.build_package(self.root)
        before = first.read_bytes()
        settings = json.loads(self.config.read_text(encoding="utf-8"))
        settings.update(active_profile="A")
        self.config.write_text(json.dumps(settings), encoding="utf-8")
        second = package_lab.build_package(self.root)
        self.assertEqual(second.name, "Odor_RatingPilot-macOS_v5.0.1_2.zip")
        self.assertEqual(package_lab.build_package(self.root).name, "Odor_RatingPilot-macOS_v5.0.1_3.zip")
        self.version.write_bytes(b"5.10.0\r\n")
        next_version = package_lab.build_package(self.root)
        self.assertEqual(next_version.name, "Odor_RatingPilot-macOS_v5.10.0.zip")
        self.assertEqual(first.read_bytes(), before)
        with ZipFile(second) as archive:
            packed = json.loads(archive.read("Odor_RatingPilot-macOS/config/config.json"))
            self.assertEqual(packed["active_profile"], "A")

    def test_invalid_version_is_rejected_before_writing_even_for_explicit_paths(self):
        target = self.root / "自定义.zip"
        for bad in ("", "5.0", "v5.0.1", "5.0.1 ", "5.0.1-beta", "５.０.１", "01.0.1",
                    "1.00.1", "1.0.01", "5.0.1\n6.0.1", "../5.0.1"):
            with self.subTest(version=bad):
                self.version.write_text(bad, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "VERSION"):
                    package_lab.build_package(self.root, target)
                self.assertFalse(target.exists())

    def test_mismatched_version_fails_archive_check(self):
        target = self.root / "错误版本.zip"
        with patch.object(ZipFile, "read", return_value=b"1.0.0"), self.assertRaisesRegex(BadZipFile, "VERSION"):
            package_lab.build_package(self.root, target)
        self.assertFalse(target.exists())

    def test_custom_path_is_never_overwritten(self):
        target = self.root / "实验室 发布包.zip"
        package_lab.build_package(self.root, target)
        before = target.read_bytes()
        with self.assertRaises(FileExistsError):
            package_lab.build_package(self.root, target)
        self.assertEqual(target.read_bytes(), before)

    def test_missing_entry_or_selected_version_blocks_packing(self):
        target = self.root / "unsafe.zip"
        for name, error in (("VERSION", FileNotFoundError),
                            ("macos/launch.sh", FileNotFoundError),
                            ("macos/update.py", FileNotFoundError),
                            ("04_获取新版.command", FileNotFoundError),
                            ("config/defaults.json", FileNotFoundError),
                            ("config/profiles/original.json", ValueError)):
            path = self.root / name
            before = path.read_bytes()
            path.unlink()
            with self.assertRaises(error):
                package_lab.build_package(self.root, target)
            self.assertFalse(target.exists())
            path.write_bytes(before)

    def test_corruption_in_inactive_version_blocks_packing(self):
        (self.profiles / "A.json").write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "A.json"):
            package_lab.build_package(self.root)

    def test_active_timing_error_blocks_packing(self):
        settings = json.loads(self.config.read_text(encoding="utf-8"))
        settings.update(delay_ms=3000, yellow_s=1)
        self.config.write_text(json.dumps(settings), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "延迟"):
            package_lab.build_package(self.root)

    def test_failed_archive_check_does_not_leave_an_apparent_release(self):
        target = self.root / "broken.zip"
        with patch.object(ZipFile, "testzip", return_value="run.py"), self.assertRaises(BadZipFile):
            package_lab.build_package(self.root, target)
        self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
