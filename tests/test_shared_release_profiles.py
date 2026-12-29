"""Fresh launch, in-place upgrades and migration without a network or devices."""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "tools")]
import package_lab
import profiles as p


KEY = "v20261223_204002_40150c71"


class ReleaseProfileTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.config = self.root / "config/config.json"
        self.path = p.profile_path(self.config, KEY)
        self.path.parent.mkdir(parents=True)
        for name in ("defaults.json", "profiles/original.json", "profiles/demo20.json"):
            shutil.copyfile(ROOT / "config" / name, self.config.parent / name)
        p.ensure_local_config(self.config)

    def install(self):
        self.assertEqual(p.install_release_profiles(self.config), [])

    def test_offline_install_keeps_physical_layout_and_existing_selection(self):
        p.activate_profile(self.config, "demo20")
        before = self.config.read_bytes()
        self.install()
        profile = p.load_profile(self.config, KEY)
        self.assertTrue(p.is_release_profile(profile))
        self.assertEqual(profile["name"], "预实验 V1.0")
        self.assertFalse(profile["notes"] or profile["based_on"])
        self.assertEqual([sum(r["role"] == "odor" for r in p.layout(profile, b))
                          for b in ("I", "II")], [11, 7])
        self.assertEqual(p.layout(profile, "II")[0]["odor_id"], "O13")
        # Check every bottle against the reviewed public table, including all empty slots.
        layout = json.dumps([profile["boxes"], profile["batches"]], ensure_ascii=False,
                            sort_keys=True, separators=(",", ":")).encode()
        self.assertEqual(hashlib.sha256(layout).hexdigest(),
                         "375bd3d56e3dc5f9c5a0d003f3f7ccb732c82a5db0c200cfefc1ac164f3726fc")
        with patch.object(p, "atomic_write_text", side_effect=AssertionError("unexpected rewrite")):
            self.install()
        self.assertEqual(before, self.config.read_bytes())
        self.assertEqual(len(p.list_profiles(self.config)[0]), 3)

    def test_delete_active_restart_restore_and_migrate(self):
        self.install()
        profile = p.load_profile(self.config, KEY)
        p.activate_profile(self.config, KEY)
        p.move_profile(self.config, profile)
        self.assertEqual(p.active_profile_id(self.config), "original")
        self.install()
        self.assertFalse(self.path.exists())
        self.assertEqual(p.load_profile(self.config, KEY, deleted=True), profile)
        exported = package_lab.portable_config(self.root)
        self.assertFalse(any("已删除" in n or n.endswith(KEY + ".json") for n in exported))
        copy_root = self.root / "migration"
        for name, content in exported.items():
            path = copy_root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        copied_config = copy_root / "config/config.json"
        self.assertEqual(p.install_release_profiles(copied_config), [])
        self.assertFalse(p.profile_path(copied_config, KEY).exists())
        self.assertEqual(package_lab.portable_config(copy_root), exported)
        p.move_profile(self.config, profile, restore=True)
        self.install()
        self.assertEqual(p.load_profile(self.config, KEY), profile)
        self.assertEqual(p.active_profile_id(self.config), "original")

    def test_existing_user_metadata_and_conflicting_ids_are_never_replaced(self):
        self.install()
        release = p.load_profile(self.config, KEY)
        saved = dict(release, notes="本地备注", based_on="parent")
        self.assertFalse(p.import_record_profile(self.config, saved, KEY))
        self.assertEqual(p.load_profile(self.config, KEY), release)
        self.path.write_text(json.dumps(saved), encoding="utf-8")
        self.install()
        self.assertEqual(p.load_profile(self.config, KEY), saved)
        changed = copy.deepcopy(saved)
        changed["boxes"][0]["slots"][0]["concentration"] = "9%"
        with self.assertRaisesRegex(ValueError, "同 ID"):
            p.import_record_profile(self.config, changed, KEY)
        self.path.write_text(json.dumps(changed), encoding="utf-8")
        self.install()
        self.assertFalse(p.is_release_profile(changed))
        self.assertEqual(p.load_profile(self.config, KEY), changed)
        self.path.write_bytes(b"broken")
        self.install()
        self.assertEqual(self.path.read_bytes(), b"broken")

    def test_same_name_has_independent_id_and_install_failure_is_recoverable(self):
        saved = p.save_profile(self.config, dict(p.from_materials([dict(operator_label="测试")]),
                                                  name="预实验 V1.0"))
        with patch.object(p, "atomic_write_text", side_effect=PermissionError("read-only")):
            self.assertTrue(p.install_release_profiles(self.config))
        self.assertFalse(self.path.exists())
        self.install()
        self.assertEqual(p.load_profile(self.config, saved["id"]), saved)
        self.assertEqual(len(p.materials(p.load_profile(self.config, KEY))), 18)
