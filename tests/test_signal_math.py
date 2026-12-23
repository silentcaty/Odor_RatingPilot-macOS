"""Clock, extrema and gap regressions for the display-only waveform helpers."""
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from signal_math import auto_limits, compact, ticks


class CompactTests(unittest.TestCase):
    def test_empty_and_sparse_samples_keep_duplicate_timestamps_and_exact_half_second(self):
        self.assertEqual(compact([], 0, 12, 400), [])
        rows = [(time, i, i, i) for i, time in enumerate((1, 1, 1.5, 2, 2.5001, 3))]
        self.assertEqual(compact(rows, 0, 5, 400), [rows[:4], rows[4:]])

    def test_single_receive_time_retains_three_distinct_pairs_of_extrema(self):
        rows = [(3., 0, 0, 0), (3., 0, 0, 8), (3., -4, 0, 0), (3., 0, -6, 0),
                (3., 0, 1, 0), (3., 0, 0, -13), (3., 7, 0, 0), (3., 0, 20, 0),
                (3., 1, 0, 0), (3., 2, 0, 0)]
        expected = [rows[i] for i in (0, 1, 2, 3, 5, 6, 7, 9)]
        self.assertEqual(compact(rows, 3, 3, 1), [expected])

    def test_long_signal_retains_each_pixel_peak_and_sample_order(self):
        rows = [(i * .001, math.sin(i * .33), math.cos(i * .05), i % 73) for i in range(20000)]
        rows.append((20., -30., -40., -50.))
        original = list(rows)
        segments = compact(rows, 0, 20, 200)
        self.assertEqual(len(segments), 1)
        points = segments[0]
        self.assertLessEqual(len(points), 200 * 8)
        self.assertEqual(points, sorted(points))
        self.assertEqual(rows, original)
        self.assertEqual(points[-1], rows[-1])
        kept = set(points)
        buckets = {}
        for row in rows:
            buckets.setdefault(min(199, int(row[0] * 10)), []).append(row)
        for bucket in buckets.values():
            self.assertIn(bucket[0], kept)
            self.assertIn(bucket[-1], kept)
            for ch in (1, 2, 3):
                self.assertIn(min(bucket, key=lambda r: r[ch]), kept)
                self.assertIn(max(bucket, key=lambda r: r[ch]), kept)

    def test_dense_breaks_do_not_bridge_missing_data_inside_the_same_pixel(self):
        rows = [(i / 100, i, -i, i) for i in range(30)] + [(1 + i / 100, i, -i, i) for i in range(30)]
        self.assertEqual(compact(rows, 0, 10, 1), [[rows[0], rows[29]], [rows[30], rows[59]]])


class AxisTests(unittest.TestCase):
    def test_integer_seconds_and_fixed_clock_alignment_while_scrolling(self):
        self.assertEqual(ticks(0, 12, 680), [float(i) for i in range(13)])
        self.assertEqual(ticks(0, 20, 680), [float(i) for i in range(0, 21, 2)])
        self.assertEqual(ticks(1.75, 21.75, 680), [float(i) for i in range(2, 21, 2)])
        self.assertEqual(ticks(0, 4, 680), [i / 2 for i in range(9)])

    def test_ticks_are_bounded_and_separated_on_small_and_large_windows(self):
        for width in (310, 680, 1000, 1900):
            for duration in (4, 12, 20, 30, 60, 120):
                start = 3817.29
                times = ticks(start, start + duration, width)
                self.assertGreaterEqual(len(times), 2)
                self.assertTrue(all(start <= t <= start + duration for t in times))
                self.assertTrue(all((b - a) * width / duration >= 56 for a, b in zip(times, times[1:])))
                if duration >= 10:
                    self.assertTrue(all(t.is_integer() for t in times))
        self.assertEqual(ticks(0, 0, 640), [])
        self.assertEqual(ticks(0, 10, 0), [])

    def test_limits_pad_per_input_range_even_with_large_offset(self):
        for low, high in ((-1, 1), (0, 100), (-119.25, -18.2), (-.02, 0), (12101.005, 12101.015)):
            a, b = auto_limits(low, high)
            self.assertEqual((a, b), auto_limits(high, low))
            for pad in (low - a, b - high):
                self.assertGreaterEqual(pad / (high - low), .09999)
                self.assertLessEqual(pad / (high - low), .112)

    def test_constant_and_extreme_values_never_create_a_zero_or_infinite_span(self):
        for v in (0, -1, .0001, 12000, 1e-80):
            low, high = auto_limits(v, v)
            self.assertLess(low, v)
            self.assertGreater(high, v)
        for v in (math.inf, math.nan, 1.79e308, 1e-310):
            low, high = auto_limits(-v, v)
            self.assertGreater(high, low)
            self.assertTrue(math.isfinite(high - low))
            self.assertTrue(math.isfinite(1 / (high - low)))
