"""Operator analysis using fabricated files and an off-screen Qt window."""
import csv
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from test_rating_stats import trial

try:
    from rating_analysis import RatingAnalysis, G, W
    from record_browser import RecordBrowser
except ImportError as exc:
    if not str(exc.name).startswith("PyQt6"):
        raise
    RatingAnalysis = None


@unittest.skipIf(RatingAnalysis is None, "Requires PyQt6 offscreen")
class AnalysisTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = W.QApplication.instance() or W.QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for version, subject, score in (("v1", "S1", 2), ("v1", "S2", 4), ("v2", "S3", 6)):
            run = self.root/version/subject/"run"
            run.mkdir(parents=True)
            data = dict(status="completed", profile_id=version, profile_name="同名", batch="I",
                        participant=subject, executed=True, mode="dimensions",
                        trials=[trial((score, 1, 4, 7)),
                                trial((5, 2, 3, 4), channel=2, material_number=2, operator_label="茶")])
            (run/"session.json").write_text(json.dumps(data), encoding="utf-8")
        self.browser = RecordBrowser(self.root)
        self.addCleanup(self.browser.deleteLater)

    def page(self):
        view = RatingAnalysis(self.browser.records, "v1", False, self.root, self.browser)
        self.addCleanup(view.deleteLater)
        view.show()
        self.app.processEvents()
        return view

    def test_record_search_prefers_matching_version_but_does_not_drop_other_people(self):
        self.browser.search.setText("S1")
        self.assertEqual(len(self.browser.filtered), 1)
        with patch("record_browser.RatingAnalysis") as view:
            self.browser.analyze.click()
            view.return_value.exec.assert_called_once()
            records, version, demo, root, parent = view.call_args.args
        self.assertEqual((len(records), version, demo, root, parent), (3, "v1", False, self.root, self.browser))
        self.browser.category.setCurrentIndex(1)
        self.assertFalse(self.browser.analyze.isEnabled())

    def test_selection_group_means_sort_dimension_and_empty_filters(self):
        view = self.page()
        self.assertEqual(view.selected, ["S1", "S2"])
        self.assertEqual(view.table.item(0, 2).text(), "3.00")
        view.checks["S1"].click()
        self.assertEqual(view.table.item(0, 2).text(), "4.00")
        view.order.setCurrentIndex(1)
        self.assertEqual(view.table.rows[0].name, "茶")
        for i in range(1, 5):
            view.views.button(i).click()
            self.assertEqual(view.table.dimension, i-1)
            self.assertEqual(view.table.item(0, 4).text(), "—")
        view.select_all(False)
        self.assertFalse(view.export.isEnabled() or view.image.isEnabled())
        self.assertTrue(view.empty.isVisible())
        view.select_all(True)
        self.assertTrue(view.export.isEnabled())
        view.versions.setCurrentIndex(view.versions.findData("v2"))
        self.assertEqual(view.selected, ["S3"])
        view.tasks.setCurrentIndex(2)
        self.assertEqual(view.selected, [])
        self.assertFalse(view.export.isEnabled())

    def test_export_follows_selection_and_preserves_existing_files(self):
        view = self.page()
        view.checks["S2"].click()
        csv_path, image_path = self.root/"统计.csv", self.root/"图.png"
        with patch.object(W.QFileDialog, "getSaveFileName", side_effect=[(str(csv_path), ""), (str(image_path), "")]):
            view.export.click()
            view.image.click()
        with csv_path.open(encoding="utf-8-sig") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual((len(rows), int(rows[0]["有效人数"]), float(rows[0]["强度均值"])), (2, 1, 2))
        self.assertNotIn("S1", csv_path.read_text(encoding="utf-8-sig"))
        self.assertFalse(G.QImage(str(image_path)).isNull())
        with self.assertRaises(FileExistsError):
            view.render_chart(image_path)
