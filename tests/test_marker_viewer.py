"""Marker labels preserve channel, command timing, failure status and append order."""
from contextlib import closing
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from respiration_viewer import CsvTail, parse_marker_row, marker_style, time_bounds


class MarkerViewerTests(unittest.TestCase):
    def test_startup_and_no_signal_markers_still_fit_the_time_axis(self):
        markers = [dict(session_s=.1), dict(session_s=5)]
        minimum, maximum = time_bounds([(1, 0, 0, 0), (4, 0, 0, 0)], markers, full=True)
        self.assertLess(minimum, .1)
        self.assertGreater(maximum, 5)
        minimum, maximum = time_bounds([], [dict(session_s=40)], full=False)
        self.assertLess(minimum, 40)
        self.assertGreater(maximum, 40)

    def test_labels_distinguish_command_open_close_all_and_failed(self):
        def row(event, channel=3, status='written'):
            return parse_marker_row(dict(session_s='1.234567', event=event, channel=str(channel), status=status))
        self.assertEqual(marker_style(row('open'))[0], 'CMD CH3 开')
        self.assertEqual(marker_style(row('close'))[0], 'CMD CH3 关')
        self.assertEqual(marker_style(row('all_close'))[0], 'CMD ALL 全关')
        self.assertIn('写入失败', marker_style(row('open', status='failed'))[0])
        self.assertIn('模拟', marker_style(row('close', status='simulated'))[0])
        self.assertIn('未确认写入', marker_style(row('open', status='started'))[0])
        self.assertEqual(marker_style(row('open', 12, 'simulated'))[0], '[模拟] CMD CH12 开')
        for channel in (0, 13, 20):
            with self.assertRaises(ValueError):
                row('close', channel, 'simulated')

    def test_append_uses_original_command_time_not_file_arrival_time(self):
        with tempfile.TemporaryDirectory() as folder, closing(CsvTail(row_parser=parse_marker_row)) as tail:
            path = Path(folder) / 'markers.csv'
            path.write_text('marker_index,session_s,event,channel,status\n0,2.0,close,12,written\n1,2.0002,open,', encoding='utf-8')
            tail.bind(path)
            tail.poll()
            self.assertEqual(len(tail.rows), 1)
            with path.open('a', encoding='utf-8') as stream:
                stream.write('3,written\n2,5.0,close,3,failed\n')
            tail.poll()
            tail.poll()
            self.assertEqual([row['session_s'] for row in tail.rows], [2, 2.0002, 5])
            self.assertEqual([row['channel'] for row in tail.rows], [12, 3, 3])
            self.assertEqual(tail.rows[-1]['status'], 'failed')

    def test_unknown_channel_time_or_event_is_not_silently_drawn(self):
        with tempfile.TemporaryDirectory() as folder, closing(CsvTail(row_parser=parse_marker_row)) as tail:
            path = Path(folder) / 'markers.csv'
            path.write_text('session_s,event,channel,status\nNaN,open,3,written\n1,open,21,written\n1,feedback,3,written\n1,all_close,,written\n', encoding='utf-8')
            tail.bind(path)
            tail.poll()
            self.assertEqual(tail.invalid_rows, 3)
            self.assertEqual(len(tail.rows), 1)
            self.assertEqual(tail.rows[0]['channel'], 'ALL')
