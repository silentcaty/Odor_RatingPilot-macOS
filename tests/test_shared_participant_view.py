"""Only show personal details for the explicitly selected, locally saved run."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from records import export_index

try:
    from record_browser import C, W, RecordBrowser
except ImportError as exc:
    if not str(exc.name).startswith("PyQt"):
        raise
    RecordBrowser = None


@unittest.skipIf(RecordBrowser is None, "Requires Qt")
class ParticipantViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = W.QApplication.instance() or W.QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        for run, origin in (("local", ""), ("old", ""), ("remote", "a"*32)):
            folder = self.root / "v1" / "S1" / run
            folder.mkdir(parents=True)
            data = dict(profile_id="v1", participant="S1", mode="dimensions", batch="I",
                        executed=True, status="completed", sync_origin=origin)
            (folder / "session.json").write_text(json.dumps(data), encoding="utf-8")
        self.file = self.root / "v1" / "S1" / "local" / "participant.local.json"
        self.file.write_text(json.dumps(dict(participant="S1", name="测试姓名", age=23, gender="女")),
                             encoding="utf-8")
        self.browser = RecordBrowser(self.root)
        self.addCleanup(self.browser.deleteLater)

    def details(self, run):
        browser = self.browser
        browser.table.selectRow(next(i for i, r in enumerate(browser.filtered) if r.folder.name == run))
        labels = {}

        def capture(dialog):
            labels.update((item.text(), item.textFormat()) for item in dialog.findChildren(W.QLabel))

        with patch.object(W.QDialog, "exec", capture):
            browser.participant_info.click()
        self.assertIn("S1", labels)
        self.assertTrue(all(mode == C.Qt.TextFormat.PlainText for mode in labels.values()))
        return "\n".join(labels)

    def test_local_details_only_on_request(self):
        browser = self.browser
        with patch("record_browser.read_participant") as read:
            browser.reload()
            self.assertNotIn("测试姓名", browser.detail.text())
            export_index(self.root / "index.csv", browser.filtered)
            self.assertNotIn("测试姓名", (self.root / "index.csv").read_text(encoding="utf-8-sig"))
            read.assert_not_called()
        text = self.details("local")
        for field in ("姓名", "测试姓名", "年龄", "23 岁", "性别", "女"):
            self.assertIn(field, text)
        browser.search.setText("测试姓名")
        self.assertFalse(browser.participant_info.isEnabled())

    def test_same_id_does_not_fill_old_or_downloaded_record(self):
        for run, note in (("old", "本机没有"), ("remote", "同步记录不含")):
            text = self.details(run)
            self.assertNotIn("测试姓名", text)
            self.assertIn(note, text)

    def test_read_errors_never_show_private_text(self):
        for error in (ValueError("测试姓名"), OSError("测试姓名")):
            with patch("record_browser.read_participant", side_effect=error):
                text = self.details("local")
                self.assertNotIn("测试姓名", text)
                self.assertIn("无法读取", text)
