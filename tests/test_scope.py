"""Render and drive the operator display with deterministic clocks and no serial I/O."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"app"))
try:
    import observer
    from observer import C, G, W
    from monitor_ui import FAIL, GREEN, YELLOW, phase_tone
    from scope import WINDOWS, guides, number, style_of
    from PyQt6.QtTest import QTest
except ImportError as exc:
    if not str(exc.name).startswith("PyQt6"):
        raise
    observer = None


@unittest.skipIf(observer is None, "Qt offscreen unavailable")
class ScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = W.QApplication.instance() or W.QApplication([])
            observer.prepare_fonts()

    def setUp(self):
        self.source = observer.DemoFeed()
        self.source.poll()
        self.win = observer.SignalWindow(self.source)
        self.win.all_inputs.click()  # Exercise the full three-input layout.
        self.addCleanup(self.win.close)
        self.win.resize(1030, 465)
        self.win.show()
        self.paint()

    def paint(self):
        self.app.processEvents()
        result = self.win.grab().toImage()
        self.assertFalse(result.isNull())
        return result

    def test_phase_colors_and_bounded_labels_on_small_screens(self):
        win = self.win
        self.assertEqual(phase_tone("yellow"), YELLOW)
        self.assertEqual(phase_tone("green"), GREEN)
        for a, b in zip(YELLOW, GREEN):
            self.assertNotEqual(a, b)
        for name in ("green", "yellow"):
            self.assertTrue(any(e.get("phase") == name for _,e in win._label_boxes))
        for w, h in [(420,245), (760,370), (1000,620)]:
            win.resize(w,h)
            self.paint()
            for i, (rect, row) in enumerate(win._label_boxes):
                self.assertGreaterEqual(rect.left(), win.left)
                self.assertLessEqual(rect.right(), win.right)
                self.assertFalse(any(rect.intersects(r) for r,_ in win._label_boxes[i+1:]))
                if row.get("phase") in ("green", "yellow"):
                    self.assertEqual(style_of(row)[0], phase_tone(row["phase"]))

    def test_dense_simultaneous_events_in_log_and_select_for_detail(self):
        win = self.win
        for i in range(125):
            self.source.events.rows.append(dict(event="phase", phase="memory_kind",
                                               session_s=23.3+i*.00001, label="记忆类型"))
        win.events_button.click()
        self.paint()
        self.assertEqual(win.log.count(), len(win._visible))
        self.assertGreaterEqual(win.log.count(), 125)
        self.assertLess(len(win._label_boxes), 15)
        row = win.log.item(5)
        QTest.mouseClick(win.log.viewport(), C.Qt.MouseButton.LeftButton, pos=win.log.visualItemRect(row).center())
        self.paint()
        self.assertEqual(win.selected_time, row.data(C.Qt.ItemDataRole.UserRole)["session_s"])
        self.assertIsNotNone(win.frozen)
        self.assertTrue(win.windowFlags() & C.Qt.WindowType.WindowDoesNotAcceptFocus)
        self.assertTrue(all(w.focusPolicy()==C.Qt.FocusPolicy.NoFocus for w in win.findChildren(W.QToolButton)))
        self.assertEqual(win.log.focusPolicy(), C.Qt.FocusPolicy.NoFocus)

    def test_time_and_amplitude_independent_with_reset_and_boundaries(self):
        win = self.win
        win.shorter.click()
        self.paint()
        self.assertLess(win.seconds, 20)
        win.longer.click()
        self.paint()
        self.assertEqual(win.seconds, 20)
        before = win.ranges.copy()
        win.controls[1][2].click()
        self.paint()
        self.assertEqual(win.ranges[0], before[0])
        self.assertLess(win.ranges[1][1]-win.ranges[1][0], before[1][1]-before[1][0])
        self.assertEqual(win.ranges[2], before[2])
        for _ in range(len(WINDOWS)):
            win.longer.click()
        self.paint()
        self.assertEqual(win.seconds, WINDOWS[-1])
        self.assertFalse(win.longer.isEnabled())
        self.assertEqual(win.ranges[1],win.manual[1])
        win.controls[1][1].click()
        self.paint()
        self.assertIsNone(win.manual[1])
        self.assertTrue(win.controls[1][1].isChecked())

    def test_identical_command_times_preserve_selected_event_and_failure_guide(self):
        win = self.win
        commands = [
            dict(session_s=23., event="valve", event_index=41, label="CH12 关", command="close"),
            dict(session_s=23., event="valve", event_index=42, label="CH3 开 · 失败", status="failed"),
            dict(session_s=23., event="valve", event_index=43, label="全部关闭", command="all_close"),
        ]
        self.source.events.rows.extend(commands)
        win.events_button.click()
        self.paint()
        self.assertEqual(list(guides(commands, win._start, win.x_at)), [(win.x_at(23.), FAIL)])
        for index, event in enumerate(reversed(commands)):
            item = win.log.item(index)
            QTest.mouseClick(win.log.viewport(), C.Qt.MouseButton.LeftButton, pos=win.log.visualItemRect(item).center())
            self.paint()
            self.assertEqual(win.selected_time, 23.)
            self.assertEqual(win.events_at(23.)[1], event)
        win.pause.click()
        self.paint()
        self.assertIsNone(win.selected_event)
        self.assertEqual(win.events_at(23.)[1], commands[-1])

    def test_frozen_zoom_holds_pointer_time_and_ignores_scroll_at_both_limits(self):
        win = self.win
        win.pause.click()
        self.paint()
        win.selected_time = win.position + 11.
        anchor = .4
        pivot = win.position + win.seconds * anchor
        # Wheel input can arrive more than once between paint events.
        win.scale_time(-1, anchor)
        win.scale_time(-1, anchor)
        self.paint()
        self.assertAlmostEqual(win.position + win.seconds * anchor, pivot)
        self.assertIsNotNone(win.selected_time)
        marker_x = win.x_at(win.selected_time)
        win.shorter.click()
        self.paint()
        self.assertEqual(win.x_at(win.selected_time), marker_x)
        for direction, limit in ((-1, WINDOWS[0]), (1, WINDOWS[-1])):
            for _ in WINDOWS:
                win.scale_time(direction)
            self.paint()
            self.assertEqual(win.seconds, limit)
            win.selected_time = win.position + 1.
            before = (win.position, win.selected_time)
            win.scale_time(direction, .15)
            self.paint()
            self.assertEqual((win.position, win.selected_time), before)

    def test_narrow_vertical_range_keeps_distinct_readings_and_exact_hover_details(self):
        win = self.win
        limits = (12001., 12001.01)
        values = (limits[0], 12001.005, limits[1])
        self.assertEqual([float(number(v, limits)) for v in values], list(values))
        self.assertNotEqual(number(1e-14, (0., 2e-14)), "0")
        self.source.live.update(session_s=30., synthetic=False)
        self.source.samples.rows.append((30., 12001.005, 0., 0.))
        win.set_limits(0, *limits)
        for width, height in ((420, 245), (760, 370)):
            win.resize(width, height)
            self.paint()
            self.assertIn("12001.005", win.axis_tip(0))
            self.assertIn("12001.01", win.axis_tip(0))
            point = C.QPoint(win.left-12, win.top+12)
            tip = G.QHelpEvent(C.QEvent.Type.ToolTip, point, win.mapToGlobal(point))
            with patch.object(W.QToolTip, "showText") as show:
                self.app.sendEvent(win, tip)
                self.assertEqual(show.call_args.args[1], win.axis_tip(0))

    def test_frozen_keeps_samples_and_markers_after_live_ring_rollover(self):
        src = self.source
        src.live.update(session_s=30., synthetic=False)
        src.samples.rows.extend([(14.,0.,2.,3.),(14.02,3.,4.,0.),(27.,0.,1.,2.)])
        self.paint()
        win = self.win
        win.pause.click()
        self.paint()
        expected = list(win._rows)
        src.events.rows.clear()
        src.samples.rows.clear()
        src.live["session_s"] = 77.
        src.samples.rows.append((77.,10.,20.,30.))
        win.zoom(0,1.2)
        self.paint()
        self.assertEqual(win._rows, expected)
        self.assertEqual(len(win._segments), 2)
        self.assertEqual(win._now,30.)
        self.assertTrue(win._visible)
        win.pan(0.)
        self.paint()
        self.assertTrue(all(e["session_s"]<=20 for e in win._visible))
        self.assertTrue(all(t<=20 for t in win._times))
        win.pause.click()
        self.paint()
        self.assertEqual(win._now,77.)
        self.assertEqual(win._times,[77.])
        self.assertFalse(win._visible)

    def test_wheel_and_drag_stay_in_monitor_and_do_not_change_source(self):
        win = self.win
        before = list(self.source.events.rows)
        def wheel(point):
            event = G.QWheelEvent(C.QPointF(point), C.QPointF(win.mapToGlobal(point)),
                                  C.QPoint(), C.QPoint(0,120), C.Qt.MouseButton.NoButton,
                                  C.Qt.KeyboardModifier.NoModifier, C.Qt.ScrollPhase.NoScrollPhase, False)
            self.app.sendEvent(win, event)
        def drag(point, delta):
            QTest.mousePress(win, C.Qt.MouseButton.LeftButton, pos=point)
            end = point+delta
            self.app.sendEvent(win, G.QMouseEvent(C.QEvent.Type.MouseMove, C.QPointF(end),
                                                  C.Qt.MouseButton.NoButton, C.Qt.MouseButton.LeftButton, C.Qt.KeyboardModifier.NoModifier))
            QTest.mouseRelease(win, C.Qt.MouseButton.LeftButton, pos=end)
            self.paint()
        wheel(C.QPoint(300, win.top+24))
        self.assertIsNotNone(win.manual[0])
        self.assertIsNone(win.manual[1])
        old_low, old_high = win.manual[0]
        drag(C.QPoint(win.left-10, win.top+18), C.QPoint(0, 17))
        self.assertGreater(win.manual[0][0],old_low)
        self.assertAlmostEqual(win.manual[0][1]-win.manual[0][0], old_high-old_low)
        wheel(C.QPoint(300, win.bottom+9))
        self.paint()
        self.assertLess(win.seconds,20)
        old_start = win._start
        drag(C.QPoint(300, win.top+15), C.QPoint(80,0))
        self.assertLess(win._start, old_start)
        self.assertIsNotNone(win.frozen)
        self.assertEqual(list(self.source.events.rows), before)

    def test_standalone_demo_does_not_open_serial_or_session(self):
        with patch.dict(sys.modules, {"serial":None}), patch.object(observer.CsvTail, "poll",
                side_effect=AssertionError("demo must not read streams")):
            src = observer.DemoFeed()
            src.poll()
            self.assertTrue(src.synthetic)
            self.assertTrue(list(src.signal_rows(5., 15., 200)))
            self.assertFalse(src.samples.rows)
            self.assertFalse(src.events.handle)
            self.assertTrue(any(e.get("phase")=="green" for e in src.events.rows))
            src.close()
