"""Physical mounting details must follow the saved material through every analysis view."""
import csv
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"app"))
from profiles import from_materials, layout
from rating_stats import CHECK_BOTTLE, export_stats, load_ratings
from records import read_record
from test_rating_stats import trial

try:
    from qt_compat import C, W
    from rating_analysis import BOTTLE, CODE, RatingAnalysis
except ImportError as exc:
    if not str(exc.name).startswith("PyQt"):
        raise
    W = None


def sheet(count=18):
    # Non-contiguous codes. The first odor of batch II is the 12th row, with code O13.
    rows = [dict(odor_id=f"O{i+int(i >= 12):02d}", operator_label=f"示例{i}") for i in range(1, count+1)]
    return dict(from_materials(rows), id="v1", name="示例", schema=3)


class LocationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.records = []

    def save(self, subject, batch, trials, **kwargs):
        folder = self.root/subject/str(len(self.records))
        folder.mkdir(parents=True)
        data = dict(executed=True, mode="dimensions", status="completed", profile_id="v1",
                    participant=subject, batch=batch, trials=trials, **kwargs)
        (folder/"session.json").write_text(json.dumps(data), encoding="utf-8")
        self.records.append(read_record(folder))

    def reverse_batches(self):
        profile = sheet()
        for batch in ("II", "I"):
            items = [r for r in layout(profile, batch) if r["role"] == "odor"]
            scores = [trial((7 if r["material_number"] == 12 else 1, 3, 5, 6),
                            channel=r["channel"], material_number=r["material_number"],
                            operator_label="", concentration="", unit="") for r in reversed(items)]
            self.save("S", batch, scores, odor_manifest=items)

    def test_manifest_reverse_order_and_export(self):
        self.reverse_batches()
        data = load_ratings(self.records, "v1")
        rows = data.summarize()
        self.assertEqual([r.bottle_id for r in rows],
                         "A1 A2 A3 A4 A5 A6 B1 B2 B3 B4 B5 C1 C2 C3 C4 C5 C6 D1".split())
        self.assertEqual([r.channel for r in rows], list(range(1, 12))+list(range(1, 8)))
        out = self.root/"stats.csv"
        export_stats(out, data)
        with out.open(encoding="utf-8-sig", newline="") as stream:
            row = list(csv.DictReader(stream))[11]
        self.assertEqual([row[k] for k in ("材料序号", "材料编号", "批次", "瓶位", "通道", "强度均值")],
                         ["12", "O13", "II", "C1", "CH1", "7.0"])

    def test_only_use_the_saved_profile_and_check_its_identity(self):
        profile = sheet()
        for key in ("old", "different"):
            name = "示例12" if key == "old" else "另一种气味"
            self.save(key, "II", [trial(material_number=None, operator_label=name)],
                      config={"material_profile": profile})
        self.save("unknown", "II", [trial(material_number=12, odor_id="O13", operator_label="示例12")])
        data = load_ratings(self.records, "v1")
        old, = data.summarize(["old"])
        self.assertEqual((old.number, old.odor_id, old.bottle_id), (12, "O13", "C1"))
        self.assertEqual(data.summarize(["different"])[0].bottle_id, CHECK_BOTTLE)
        self.assertEqual(data.summarize(["unknown"])[0].bottle_id, "")

    def test_legacy_custom_box_is_not_replaced_by_current_wiring(self):
        profile = sheet()
        profile.update(schema=2, batches=[dict(batch="I", left="C", right="D")])
        self.save("S", "I", [trial(material_number=None, operator_label="示例12")],
                  config={"material_profile": profile})
        row, = load_ratings(self.records, "v1").summarize()
        self.assertEqual((row.odor_id, row.bottle_id), ("O13", "C1"))

    def test_conflicting_positions_follow_selection_without_changing_means(self):
        self.save("A", "I", [trial(box_id="A", slot=1, odor_id="A01")])
        self.save("B", "I", [trial((7, 6, 5, 4), bottle_id="C1", odor_id="O01")])
        self.save("bad", "I", [trial(bottle_id="A2"), trial(channel=12)])
        data = load_ratings(self.records, "v1")
        both, = data.summarize(["A", "B"])
        self.assertEqual((both.bottle_id, both.odor_id, both.n, both.means[0]),
                         (CHECK_BOTTLE, "A01 / O01", 2, 4))
        self.assertEqual(data.summarize(["A"])[0].bottle_id, "A1")
        self.assertEqual(data.summarize(["B"])[0].bottle_id, "C1")
        self.assertEqual(data.summarize(["bad"])[0].bottle_id, CHECK_BOTTLE)
        self.assertEqual(data.skipped_trials, 1)

    def test_missing_details_and_conflicting_manifest_do_not_drop_scores(self):
        self.save("missing", "I", [trial()])
        self.save("wrong", "I", [trial(box_id="A", slot=1)],
                  odor_manifest=[dict(channel=1, bottle_id="B1", odor_id="M001")])
        data = load_ratings(self.records, "v1")
        row, = data.summarize(["missing"])
        self.assertEqual((row.bottle_id, row.odor_id, row.channel), ("", "", 1))
        row, = data.summarize()
        self.assertEqual((row.bottle_id, row.odor_id, row.trials), (CHECK_BOTTLE, "M001", 2))

    def test_copy_with_extra_metadata_does_not_count_twice(self):
        for extra in ({}, dict(box_id="E", slot=1, odor_id="M023")):
            self.save("A", "III", [trial(material_number=23, **extra)], started_at="2026-02-01T09:00:00")
        for records in (self.records, self.records[::-1]):
            data = load_ratings(records, "v1")
            row, = data.summarize()
            self.assertEqual((row.bottle_id, row.odor_id, row.trials, data.skipped_runs),
                             ("E1", "M023", 1, 1))

    @unittest.skipIf(W is None, "Requires Qt")
    def test_sorted_rows_keep_their_positions_in_every_view_and_fit(self):
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            self.app = W.QApplication.instance() or W.QApplication([])
        self.reverse_batches()
        dialog = RatingAnalysis(self.records, "v1", False, self.root)
        def dispose():
            dialog.close()
            dialog.deleteLater()
            # There is no outer Qt event loop in this test. Destroy the dialog
            # here on its UI thread, before running any background sync tests.
            C.QCoreApplication.sendPostedEvents(dialog, C.QEvent.Type.DeferredDelete)

        self.addCleanup(dispose)
        dialog.resize(760, 530)
        dialog.show()
        self.app.processEvents()
        table = dialog.table
        self.assertEqual(table.box_breaks, {6, 11, 17})
        dialog.order.setCurrentIndex(1)
        for view in range(5):
            dialog.views.button(view).click()
            self.app.processEvents()
            self.app.processEvents()
            self.assertEqual(table.box_breaks, set())
            cols = [table.horizontalHeader().logicalIndex(i) for i in range(4)]
            self.assertEqual([table.horizontalHeaderItem(c).text() for c in cols], ["序号", "编号", "批次", "瓶位"])
            self.assertEqual([table.item(0, c).text() for c in cols], ["12", "O13", "II", "C1"])
            self.assertIn("CH1", table.item(0, BOTTLE).toolTip())
            self.assertFalse(table.isColumnHidden(CODE))
            self.assertEqual((table.horizontalScrollBar().maximum(), table.verticalScrollBar().maximum()), (0, 0))
        dialog.order.setCurrentIndex(0)
        self.assertEqual(table.item(0, BOTTLE).text(), "A1")
        self.assertEqual(table.item(17, BOTTLE).text(), "D1")
        dialog.zoom.set_percent(100)
        self.assertGreater(table.verticalScrollBar().maximum(), 0)
        dialog.fit.click()
        self.assertEqual(table.verticalScrollBar().maximum(), 0)
