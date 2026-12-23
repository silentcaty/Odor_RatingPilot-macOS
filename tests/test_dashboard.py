"""Read-only live dashboard, exercise labels, isolation and layout."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"app"))
try:
    import dashboard
    from dashboard import C, W, G, Dashboard, SubjectWindow
    from scope import SignalWindow, style_of, GREEN, YELLOW, WHITE
    from observer import SessionFeed, main, prepare_fonts
    from PyQt6.QtTest import QTest
except ImportError as exc:
    if not str(exc.name).startswith("PyQt6"):
        raise
    dashboard = None


@unittest.skipIf(dashboard is None, "Requires PyQt6")
class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = W.QApplication.instance() or W.QApplication([])
            prepare_fonts()

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.feed = SessionFeed(self.root)
        self.addCleanup(self.feed.close)
        self.feed.live = dict(total=11, session_s=10, status="running", synthetic=True)
        self.panel = Dashboard(SubjectWindow(self.feed), SignalWindow(self.feed))
        self.addCleanup(self.panel.close)

    def test_every_rating_word_comes_from_scale_and_no_mouse_leak(self):
        from protocol import ODOR_QUESTIONS
        for name, (_, _, choices) in zip(dashboard.DIMENSIONS, ODOR_QUESTIONS):
            for score, meaning in enumerate(choices, 1):
                self.assertEqual(dashboard.input_label(dict(label=name, key="鼠标", value=str(score))),
                                 f"{name} {score}（{meaning}）")
        self.assertEqual(dashboard.input_label(dict(label="选择强度", key="鼠标", value=3)), "强度 3（有点弱）")
        self.assertNotIn("非常强", dashboard.input_label(dict(label="强度", value=0)))
        self.assertIn("空格键", dashboard.input_label(dict(label="提交四项评分", key="space")))

    def test_trial_boundary_reselection_and_last_four_scores(self):
        def row(name, value, trial, phase="odor_ratings", key="鼠标"):
            return dict(event="input", phase=phase, session_s=1, label=name, key=key, value=value, trial=trial)
        events = [row("强度", 7, "", "practice_ratings"), row("熟悉度", 1, "1"), row("强度", 3, "2")]
        events.extend(row("愉悦度", 1+i%7, "2") for i in range(29))
        events.extend([row("按键", "", "2", key="space"), row("提交四项评分", "", "2", key="space")])
        current, recent = dashboard.feedback(events, events[-1])
        self.assertEqual(current, {"强度": 3, "愉悦度": 1})
        self.assertEqual(recent[0]["label"], "提交四项评分")
        self.assertFalse(any(i["label"] == "按键" for i in recent))
        self.assertEqual(dashboard.feedback(events, {"phase":"white","trial":"3"}), ({}, []))
        self.assertEqual(dashboard.feedback(events, {"phase":"end"})[0], current)
        self.assertEqual(dashboard.feedback(events[:1], {"phase":"practice_done"})[0], {"强度":7})
        self.assertEqual(dashboard.feedback(events[:1], {"phase":"white","trial":"1"}), ({}, []))

    def test_combined_one_window_no_focus_splitter_and_restore(self):
        panel = self.panel
        panel.open_on(self.app.primaryScreen(), True)
        self.app.processEvents()
        self.assertTrue(panel.isFullScreen())
        self.assertTrue(panel.windowFlags() & C.Qt.WindowType.WindowDoesNotAcceptFocus)
        self.assertTrue(panel.testAttribute(C.Qt.WidgetAttribute.WA_ShowWithoutActivating))
        for child in (panel.subject, panel.signal, panel.split.handle(1), panel.expand, panel.signal.pause):
            self.assertFalse(child.isWindow())
            self.assertEqual(child.focusPolicy(), C.Qt.FocusPolicy.NoFocus)
        panel.expand.click()
        self.app.processEvents()
        self.assertFalse(panel.isFullScreen())
        panel.resize(1440, 900)
        self.app.processEvents()
        default = panel.split.sizes()
        self.assertGreater(default[0], 400)
        self.assertGreater(default[1], 350)
        panel.split.moveSplitter(605, 1)
        self.app.processEvents()
        self.assertNotEqual(default, panel.split.sizes())
        self.assertTrue(panel.split.manual)
        panel.signal.pause.click()
        self.assertIsNotNone(panel.signal.frozen)
        QTest.mouseDClick(panel.split.handle(1), C.Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertEqual(default, panel.split.sizes())
        self.assertIsNotNone(panel.signal.frozen)
        panel.dismiss.click()
        self.assertFalse(panel.isVisible())

    def test_preview_is_inside_pane_and_proportional_for_different_ratios(self):
        for w,h in [(420,215), (680,460), (800,260), (1440,488), (2560,700), (1200,980)]:
            for size in (C.QSize(1920,1080), C.QSize(1280,800), C.QSize(1024,768)):
                area, image, panel = dashboard.preview_layout(w,h,size)
                self.assertTrue(area.contains(image))
                self.assertTrue(C.QRect(0,0,w,h).contains(panel))
                self.assertFalse(area.intersects(panel))
                self.assertLess(abs(image.height()-image.width()*size.height()/size.width()), 1.1)

    def test_single_screen_windowed_and_combined_snapshot(self):
        self.panel.open_on(self.app.primaryScreen(), False)
        self.app.processEvents()
        self.assertFalse(self.panel.isFullScreen())
        self.assertFalse(self.panel.expand.isVisible())
        out = self.root/"shots"
        self.assertEqual(main(["--folder", str(self.root), "--combined","--snapshot", str(out)]), 0)
        image = G.QImage(str(out/"dashboard.png"))
        self.assertEqual(image.size(), C.QSize(1440, 900))

    def test_practice_color_and_markers(self):
        from telemetry import PHASES
        for cue, tone in (("white", WHITE), ("yellow", YELLOW), ("green", GREEN)):
            phase = "practice_"+cue
            row = dict(phase=phase,event="phase",label=PHASES[phase])
            self.assertEqual(style_of(row)[0], tone)
            self.assertIn("练习", row["label"])
