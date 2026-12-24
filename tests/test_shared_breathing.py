"""Read-only respiratory display, using synthetic serial blocks and no hardware."""
import math
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"app"))
from signal_math import breathing_trace, received_rate

try:
    import observer
    from qt_compat import W
    from scope import trace_point
except ImportError as exc:
    if not str(exc.name).startswith("PyQt"):
        raise
    observer = None


def blocks():
    # A device streams 80 rows every 240 ms, read in two quick chunks.
    rows = [(0., 1., 0., 3.)]
    for i in range(1, 21):
        for j in range(80):
            t = .24*i - (.004 if j < 40 else 0.)
            value = math.sin((80*(i-1)+j+1)*.003*math.pi) + (-1)**j*.15
            rows.append((t, 1., value, 3.))
    return rows


class SignalMathTests(unittest.TestCase):
    def test_batched_reads_become_a_smooth_trace_without_changing_samples(self):
        rows = blocks()
        before = rows.copy()
        line, = breathing_trace(rows, 0., 5., 1500)
        self.assertEqual(len(line), len(rows))
        self.assertAlmostEqual(received_rate(rows), 1000/3)
        self.assertIsNone(received_rate(rows[:81]))
        for i, (timestamp, value) in enumerate(line):
            self.assertAlmostEqual(timestamp, i*.003)
            self.assertLessEqual(timestamp, rows[i][0])
            if .1 < timestamp < 4.7:
                self.assertAlmostEqual(value, math.sin(timestamp*math.pi), delta=.015)
        self.assertEqual(rows, before)

    def test_individual_times_are_preserved_and_gaps_are_never_bridged(self):
        rows = [(t, 0., v, 0.) for t, v in [(0., 3.), (.01, 3.), (.019, 3.),
                                             (.52, -6.), (.521, -6.), (.538, -6.)]]
        lines = breathing_trace(rows, 0, 1, 420)
        expected = [(r[0], r[2]) for r in rows]
        self.assertEqual(lines, [expected[:3], expected[3:]])
        self.assertEqual(breathing_trace([], 0, 1, 420), [])
        self.assertIsNone(received_rate([]))
        self.assertEqual(breathing_trace(rows[:1], 0, 1, 420), [[expected[0]]])
        self.assertEqual(breathing_trace(rows, .01, .52, 420), [expected[1:3], expected[3:4]])

    def test_no_timing_assumption_for_first_block_or_after_a_dropout(self):
        rows = [(1., 0., v, 0.) for v in range(8)] + [(2., 0., -5., 0.)]*6
        self.assertEqual(breathing_trace(rows, 0, 3, 100), [[(1., 7.)], [(2., -5.)]])
        self.assertEqual(received_rate(rows), 6.)
        dense, = breathing_trace(blocks(), 0, 5, 50)
        self.assertLess(len(dense), 150)
        self.assertEqual(dense[-1][0], 4.8)


@unittest.skipIf(observer is None, "Qt offscreen unavailable")
class InputTwoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = W.QApplication.instance() or W.QApplication([])
            observer.prepare_fonts()

    def setUp(self):
        self.src = observer.DemoFeed()
        self.src.live.update(session_s=4.8, synthetic=False)
        self.rows = blocks()
        self.src.samples.rows.extend(self.rows)
        self.event = dict(session_s=2.023456, event="phase", phase="green", label="绿十字")
        self.src.events.rows.append(self.event.copy())
        self.win = observer.SignalWindow(self.src)
        self.addCleanup(self.win.close)
        self.win.resize(1050, 500)
        self.win.show()
        self.paint()

    def paint(self):
        self.app.processEvents()
        self.assertFalse(self.win.grab().isNull())

    def test_only_input_two_is_flipped_and_smoothed_by_default(self):
        win = self.win
        self.assertEqual(win.channels, (1,))
        self.assertEqual(win.channel_at(win.top+1), 1)
        self.assertEqual(win.channel_at(win.bottom-1), 1)
        self.assertFalse(win.controls[0][1].isVisible())
        self.assertTrue(win.smooth.isChecked())
        self.assertTrue(win.invert.isChecked())
        self.assertGreater(len(win._breath[0]), len(set(win._times)))
        self.assertLess(win.map_value(1, -.5), win.map_value(1, .5))
        self.assertIn("平滑值", win.axis_tip(1))
        self.assertIn("最近接收记录", win.axis_tip(1))
        win.all_inputs.click()
        self.paint()
        self.assertEqual(win.channels, (0, 1, 2))
        for i in (0, 2):
            self.assertGreater(win.map_value(i, -.5), win.map_value(i, .5))
            self.assertTrue(win.controls[i][1].isVisible())
        win.invert.click()
        self.paint()
        self.assertGreater(win.map_value(1, -.5), win.map_value(1, .5))
        self.assertIsNotNone(win._breath)
        self.assertEqual(list(self.src.samples.rows), self.rows)

    def test_freeze_select_marker_and_recover_raw_receipt_times(self):
        win = self.win
        win.events_button.click()
        self.paint()
        win.locate(win.log.item(0))
        self.paint()
        stamp = self.event["session_s"]
        self.assertEqual(win.selected_time, stamp)
        self.assertEqual(win._reading2[0], stamp)
        self.assertNotEqual(win.display_sample[0], stamp)
        self.src.samples.rows.clear()
        win.smooth.click()
        self.paint()
        self.assertIsNone(win._breath)
        self.assertEqual(win._times, [r[0] for r in self.rows])
        self.assertEqual(win._rows, self.rows)
        self.assertEqual(win._visible, [self.event])
        self.assertEqual(win.selected_time, stamp)
        self.assertTrue(win.invert.isChecked())
        self.assertEqual(win.display_sample[2], self.rows[640][2])
        self.assertNotIn("平滑值", win.axis_tip(1))

    def test_no_cursor_value_in_a_break(self):
        lines = [[(.1, 0.), (.2, 3.)], [(.71, 1.)]]
        self.assertIsNone(trace_point(lines, .3, True))
        self.assertAlmostEqual(trace_point(lines, .15, True)[1], 1.5)
        self.assertIsNone(trace_point(lines, 1.3, False))

    def test_toolbar_controls_never_overlap_across_both_layouts(self):
        win = self.win
        for w in (420, 500, 760, 770, 880, 1440):
            win.resize(w, 245)
            for _ in range(2):
                win.all_inputs.click()
                self.paint()
                buttons = [b.geometry() for b in win.findChildren(W.QToolButton) if b.isVisible()]
                for i, rect in enumerate(buttons):
                    self.assertTrue(win.rect().contains(rect))
                    self.assertFalse(any(rect.intersects(r) for r in buttons[i+1:]))
