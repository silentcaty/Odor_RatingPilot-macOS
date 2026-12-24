"""Exercise the operator workflow off screen with an in-memory private repository."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from profiles import DEFAULT_CONFIG, import_record_profile, load_profile
from records import scan_real
from rating_stats import load_ratings

try:
    from record_browser import RecordBrowser
    from sync_dialog import SyncDialog, W
except ImportError as exc:
    if not str(exc.name).startswith("PyQt"):
        raise
    SyncDialog = None


class MemoryRepo:
    def __init__(self):
        self.files = {}
        self.writes = 0

    def versions(self):
        return [dict(id=k, name="相同表名", count=len(v)) for k, v in self.files.items()]

    def index(self, key):
        return {run: meta for run, (meta, _) in self.files.get(key, {}).items()}

    def upload(self, key, name, entries):
        self.writes += 1
        self.files.setdefault(key, {}).update(entries)
        return len(entries)

    def download(self, key, run, meta):
        return self.files[key][run][1]


def example(root, version, score, time):
    folder = root/version/"S1"/"run"
    folder.mkdir(parents=True)
    trial = dict(status="completed", channel=1, operator_label="样本", odor_intensity=score,
                 odor_pleasantness=2, odor_arousal=3, odor_familiarity=4, odor_ratings_confirmed=True)
    data = dict(profile_id=version, profile_name="相同表名", batch="I", started_at=time, participant="S1",
                status="completed", mode="dimensions", executed=True, trials=[trial])
    (folder/"session.json").write_text(json.dumps(data), encoding="utf-8")


class SharedMaterialTests(unittest.TestCase):
    def test_import_does_not_activate_or_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp).resolve()/"config.json"
            config.write_text("{}", encoding="utf-8")
            snapshot = dict(load_profile(DEFAULT_CONFIG, "original"), id="v12")
            self.assertTrue(import_record_profile(config, snapshot, "v12"))
            self.assertEqual(load_profile(config, "v12"), snapshot)
            self.assertFalse(import_record_profile(config, snapshot, "v12"))
            for profile, key in ((snapshot, "v13"), (dict(snapshot, name="新版本"), "v12"),
                                 (dict(snapshot, id="original"), "original"),
                                 (dict(snapshot, id="../v"), "../v"), (None, "v12")):
                with self.assertRaises(ValueError):
                    import_record_profile(config, profile, key)
            self.assertEqual(load_profile(config, "v12"), snapshot)
            self.assertEqual(config.read_text(), "{}")


@unittest.skipIf(SyncDialog is None, "Requires Qt")
class DialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = W.QApplication.instance() or W.QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.cloud = MemoryRepo()
        mock = patch("sync_dialog.DataRemote", return_value=self.cloud)
        self.addCleanup(mock.stop)
        mock.start()

    def wait(self, dialog):
        deadline = time.monotonic()+5
        while dialog.job and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.002)
        self.assertIsNone(dialog.job)
        self.assertIsNotNone(dialog.remote, dialog.status.text())

    def connect(self, site, version):
        dialog = SyncDialog(site, scan_real(site), version)
        self.addCleanup(dialog.close)
        self.assertFalse(dialog.go.isEnabled())
        dialog.token.setText("placeholder")
        dialog.connect_button.click()
        self.assertEqual(dialog.token.text(), "")
        self.wait(dialog)
        self.assertEqual(dialog.versions.currentData(), version)
        self.assertTrue(dialog.go.isEnabled())
        return dialog

    def test_same_name_versions_selection_consent_download_and_group_stats(self):
        a, b = self.root/"A", self.root/"B"
        example(a, "v1", 2, "2026-01-01")
        example(a, "v2", 7, "2026-01-02")
        dialog = self.connect(a, "v1")
        with patch("sync_dialog.confirm", return_value=False):
            dialog.go.click()
        self.assertFalse(self.cloud.files)
        with patch("sync_dialog.confirm", return_value=True):
            dialog.go.click()
        self.wait(dialog)
        self.assertEqual(list(self.cloud.files), ["v1"], dialog.status.text())
        receiving = self.connect(b, "v1")
        self.assertEqual(receiving.local["v1"], 0)
        # Even a newly arrived local run cannot be uploaded without confirmation.
        example(b, "v1", 6, "2026-01-03")
        with patch("sync_dialog.confirm", side_effect=AssertionError):
            receiving.go.click()
        self.wait(receiving)
        self.assertEqual(self.cloud.writes, 1)
        ratings = load_ratings(scan_real(b), "v1")
        self.assertEqual(len(ratings.participants), 2, receiving.status.text())
        self.assertEqual(ratings.summarize()[0].means[0], 4)
        with patch("sync_dialog.confirm", return_value=True):
            receiving.go.click()
        self.wait(receiving)
        self.assertEqual(len(self.cloud.files["v1"]), 2)
        self.assertEqual(len(scan_real(b)), 2)
        receiving.credentials_changed()
        self.assertFalse(receiving.go.isEnabled())

    def test_browser_allows_download_to_empty_directory_and_hides_sync_in_demo(self):
        browser = RecordBrowser(self.root)
        self.addCleanup(browser.close)
        self.assertFalse(browser.sync.isHidden())
        self.assertTrue(browser.sync.isEnabled())
        browser.category.setCurrentIndex(1)
        self.assertTrue(browser.sync.isHidden())


if __name__ == "__main__":
    unittest.main()
