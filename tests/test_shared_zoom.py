"""Keyboard, wheel and full-list analysis checks using only fabricated sessions."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"app"))
from test_rating_stats import trial

try:
    from qt_compat import C, G, W
    from workbench import Workbench
    from rating_analysis import RatingAnalysis
    from record_browser import RecordBrowser
except ImportError as exc:
    if not str(exc.name).startswith("PyQt"):
        raise
    W = None


@unittest.skipIf(W is None, "Requires Qt")
class ZoomTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = W.QApplication.instance() or W.QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def flush(self):
        for _ in range(3):
            self.app.processEvents()

    def show(self, win, width=1000, height=700):
        self.addCleanup(win.deleteLater)
        self.addCleanup(win.close)
        win.resize(width, height)
        win.show()
        self.flush()
        return win

    def press(self, target, key, shift=False):
        flags = C.Qt.KeyboardModifier.ControlModifier
        if shift:
            flags |= C.Qt.KeyboardModifier.ShiftModifier
        for event in (C.QEvent.Type.KeyPress, C.QEvent.Type.KeyRelease):
            self.app.sendEvent(target, G.QKeyEvent(event, key, flags))
        self.flush()

    def wheel(self, target, delta=0, pixels=0, zoom=True):
        flags = C.Qt.KeyboardModifier
        pos = C.QPoint(10, 10)
        event = G.QWheelEvent(C.QPointF(pos), C.QPointF(target.mapToGlobal(pos)),
                              C.QPoint(0, pixels), C.QPoint(0, delta), C.Qt.MouseButton.NoButton,
                              flags.ControlModifier if zoom else flags.NoModifier,
                              C.Qt.ScrollPhase.ScrollUpdate, False)
        self.app.sendEvent(target, event)
        self.flush()

    def analysis(self, n=18, subjects=13, parent_zoom=100):
        for who in range(subjects):
            participant = f"S{who+1:02d}"
            for offset in range(0, n, 11):
                batch = "I"*(offset//11+1)
                folder = self.root/"v1"/participant/batch
                folder.mkdir(parents=True)
                samples = [trial((i % 7 + 1, 3, 2, 6), material_number=i+1,
                                 operator_label=f"材料{i+1}", channel=i-offset+1)
                           for i in range(offset, min(offset+11, n))]
                data = dict(profile_id="v1", profile_name="示例", status="completed",
                            executed=True, participant=participant, mode="dimensions",
                            batch=batch, trials=samples, airflow_l_min=3)
                (folder/"session.json").write_text(json.dumps(data), encoding="utf-8")
        self.browser = self.show(RecordBrowser(self.root))
        self.browser.zoom.set_percent(parent_zoom)
        return self.show(RatingAnalysis(self.browser.records, "v1", False, self.root, self.browser))

    def test_shortcuts_in_registration_and_sheet_leave_fields_untouched(self):
        (self.root/"profiles").mkdir()
        shutil.copyfile(ROOT/"config/profiles/original.json", self.root/"profiles/original.json")
        cfg = self.root/"config.json"
        raw = json.loads((ROOT/"config/defaults.json").read_text(encoding="utf-8-sig"))
        raw.update(active_profile="original", batch="I")
        cfg.write_text(json.dumps(raw), encoding="utf-8")
        w = self.show(Workbench(cfg))
        w.tabs.setCurrentIndex(1)
        w.subject_age.setText("23")
        w.subject_name.setText("示例")
        w.subject_gender.setCurrentIndex(1)
        w.subject.setText("S07")
        w.subject.setFocus()
        self.press(w.subject, C.Qt.Key.Key_Minus)
        self.assertEqual(w.zoom.percent, 90)
        self.wheel(w.mode, 60)
        self.assertEqual(w.zoom.percent, 90)
        self.wheel(w.mode, 60)
        self.assertEqual(w.zoom.percent, 100)
        self.assertEqual(w.mode.currentIndex(), 0)
        self.wheel(w.subject_gender, pixels=40)
        self.assertEqual(w.zoom.percent, 110)
        self.press(w.subject, C.Qt.Key.Key_Plus, shift=True)
        self.assertEqual(w.zoom.percent, 120)
        w.tabs.setCurrentIndex(0)
        self.press(w.editor.table, C.Qt.Key.Key_Equal)
        self.assertEqual(w.zoom.percent, 130)
        self.press(w.editor.table.viewport(), C.Qt.Key.Key_0)
        self.assertEqual(w.zoom.percent, 100)
        self.assertEqual((w.subject.text(), w.subject_name.text(), w.subject_age.text(),
                          w.subject_gender.currentIndex()), ("S07", "示例", "23", 1))

    def test_fit_includes_last_row_in_overview_and_all_four_dimensions(self):
        a = self.analysis(parent_zoom=140)
        t = a.table
        self.assertEqual((len(a.selected), len(t.rows), sum(x.trials for x in t.rows)), (13, 18, 234))
        for width, height in [(1453, 794), (760, 530), (1024, 650)]:
            a.resize(width, height)
            for view in (0, 1, 2, 3, 4, 0):
                with self.subTest(size=(width, height), view=view):
                    a.views.button(view).click()
                    self.flush()
                    self.assertTrue(a.fit.isChecked())
                    self.assertEqual(t.verticalScrollBar().maximum(), 0)
                    self.assertEqual(t.horizontalScrollBar().maximum(), 0)
                    self.assertLessEqual(t.rowViewportPosition(17)+t.rowHeight(17), t.viewport().height())
                    self.assertTrue(t.horizontalHeader().isVisible())
                    self.assertEqual(t.dimension, view-1)
                    self.assertGreaterEqual(t.rowHeight(0), 18)
        self.assertEqual(a.people.verticalScrollBar().maximum(), 0)

    def test_fitting_twice_with_a_shorter_list_still_fits_the_detail_chart(self):
        a = self.analysis(n=11, subjects=2)
        a.resize(760, 530)
        a.views.button(1).click()
        a.fit.click()
        self.flush()
        self.assertTrue(a.fit.isChecked())
        self.assertIsNone(a.table.requested_percent)
        self.assertEqual(a.table.verticalScrollBar().maximum(), 0)
        self.assertEqual(a.table.horizontalScrollBar().maximum(), 0)

    def test_normal_scroll_manual_zoom_reset_and_window_isolation(self):
        a = self.analysis()
        a.checks["S03"].click()
        a.order.setCurrentIndex(1)
        selected, rows = list(a.selected), list(a.table.rows)
        initial = a.zoom.percent
        self.wheel(a.table.viewport(), 120)
        self.assertFalse(a.fit.isChecked())
        self.assertGreater(a.zoom.percent, initial)
        self.assertEqual(self.browser.zoom.percent, 100)
        self.press(a.order, C.Qt.Key.Key_0)
        self.assertEqual(a.scale_label.text(), "100%")
        self.assertEqual(a.table.rowHeight(0), 78)
        self.wheel(a.table.viewport(), -120, zoom=False)
        self.assertGreater(a.table.verticalScrollBar().value(), 0)
        self.assertEqual(a.zoom.percent, 100)
        a.smaller.click()
        self.assertEqual(a.zoom.percent, 90)
        a.larger.click()
        self.assertEqual(a.zoom.percent, 100)
        self.wheel(a.airflow, 240)
        self.assertEqual(a.zoom.percent, 120)
        self.assertEqual(a.airflow.currentIndex(), 0)
        a.scale_label.click()
        self.assertEqual(a.zoom.percent, 100)
        a.fit.click()
        self.flush()
        self.assertEqual(a.table.verticalScrollBar().maximum(), 0)
        self.assertEqual(a.selected, selected)
        self.assertEqual(a.table.rows, rows)
        self.assertEqual(a.order.currentIndex(), 1)
        a.close()
        self.wheel(self.browser.search, -120)
        self.assertEqual(self.browser.zoom.percent, 90)
        self.assertEqual(a.zoom.percent, initial)
        a.show()
        self.press(a.table, C.Qt.Key.Key_0)
        self.assertEqual(a.zoom.percent, 100)

    def test_full_image_ignores_view_zoom_and_scroll(self):
        a = self.analysis(n=20, subjects=2)
        self.assertEqual(a.table.verticalScrollBar().maximum(), 0)
        for view in (0, 2):
            a.views.button(view).click()
            self.flush()
            full = self.root/f"full-{view}.png"
            other = self.root/f"other-{view}.png"
            a.render_chart(full)
            a.zoom.set_percent(150)
            self.flush()
            a.table.verticalScrollBar().setValue(145)
            a.render_chart(other)
            self.assertEqual(full.read_bytes(), other.read_bytes())
            self.assertGreater(G.QImage(str(full)).height(), 20*42)
            a.fit.click()

    def test_very_long_list_stays_readable_and_empty_filters_recover(self):
        a = self.analysis(n=22, subjects=2)
        a.resize(760, 530)
        self.flush()
        self.assertGreater(a.table.verticalScrollBar().maximum(), 0)
        self.assertEqual(a.table.rowHeight(0), 18)
        self.assertFalse(a.smaller.isEnabled())
        a.select_all(False)
        self.flush()
        self.assertTrue(a.empty.isVisible())
        self.assertFalse(a.image.isEnabled())
        self.assertFalse(a.export.isEnabled())
        a.select_all(True)
        a.resize(1220, 865)
        self.flush()
        self.assertEqual(a.table.verticalScrollBar().maximum(), 0)
        self.assertEqual(len(a.table.rows), 22)
