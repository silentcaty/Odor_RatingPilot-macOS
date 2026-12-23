"""Host command markers: fake valves and serial only, no physical hardware."""
import csv
import json
from pathlib import Path
import queue
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from hardware import ValveController
from respiration import RespirationRecorder
from test_respiration import FakeDevice, wait_for
from test_protocol import FakeUI


class MarkerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name) / 'respiration'

    def marker_rows(self):
        with (self.folder / 'markers.csv').open(encoding='utf-8-sig', newline='') as handle:
            return list(csv.DictReader(handle))

    def test_original_command_times_channels_status_and_final_close_are_saved(self):
        ui = FakeUI()
        valve = ValveController(False, now=ui.now, wait=lambda s: ui.hold_until(ui.now()+s))
        valve.connect()
        recorder = RespirationRecorder(FakeDevice([b'1,2,3\r\n']), self.folder, now=lambda: 999).start()
        self.addCleanup(recorder.stop)
        valve.marker_sink = recorder.record_marker
        for record in valve.events:
            valve.publish_marker(record)
        valve.open_channel(12)
        valve.switch_channel(3)
        valve.close_active()
        valve.shutdown()
        recorder.stop()
        rows = self.marker_rows()
        self.assertEqual([r['channel'] for r in rows], ['ALL', '12', '12', '3', '3'])
        self.assertEqual([r['event'] for r in rows], ['all_close', 'open', 'close', 'open', 'close'])
        self.assertEqual([int(r['marker_index']) for r in rows], list(range(5)))
        self.assertTrue(all(r['status'] == 'simulated' for r in rows))
        self.assertTrue(all(r['marker_source'] == 'host_command' for r in rows))
        self.assertEqual([float(r['session_s']) for r in rows], [r['command_before_s'] for r in valve.events])
        self.assertTrue(all(float(r['session_s']) != 999 for r in rows))
        meta = json.loads((self.folder / 'respiration.json').read_text(encoding='utf-8'))
        self.assertEqual(meta['markers_written'], 5)
        self.assertEqual(meta['markers_dropped'], 0)
        self.assertIn('not valve acknowledgements', meta['marker_note'])

    def test_real_mode_failure_is_captured_without_masquerading_as_success(self):
        ui = FakeUI()
        wire = Mock()
        wire.write.return_value = 1
        serial = types.SimpleNamespace(Serial=Mock(return_value=wire))
        valve = ValveController(True, '/dev/cu.FAKE', ui.now, lambda s: ui.hold_until(ui.now()+s))
        captured = []
        valve.marker_sink = captured.append
        with patch.dict(sys.modules, {'serial': serial}):
            valve.connect()
        valve.open_channel(10)
        original = OSError('USB write test failure')
        wire.write.side_effect = [original, 1]
        with self.assertRaises(OSError) as caught:
            valve.close_channel(10)
        self.assertIs(caught.exception, original)
        valve.shutdown()
        self.assertEqual([r['status'] for r in captured], ['written', 'written', 'failed', 'written'])
        self.assertEqual(captured[2]['channel'], 10)
        self.assertEqual(captured[2]['bytes_written'], 0)
        self.assertIn('test failure', captured[2]['error'])
        self.assertEqual(captured[3]['event'], 'all_close')
        self.assertIn('command_after_s', captured[2])

    def test_callback_failure_does_not_block_close_and_is_recorded(self):
        ui = FakeUI()
        valve = ValveController(False, now=ui.now, wait=lambda s: ui.hold_until(ui.now()+s))
        valve.connect()
        valve.open_channel(2)
        valve.marker_sink = Mock(side_effect=RuntimeError('marker enqueue test failure'))
        valve.shutdown()
        self.assertEqual(valve.events[-1]['event'], 'close')
        self.assertEqual(valve.events[-1]['channel'], 2)
        self.assertEqual(valve.events[-1]['status'], 'simulated')
        self.assertEqual(valve.marker_error_count, 1)
        self.assertIn('enqueue test failure', valve.marker_last_error)
        self.assertIn('marker_error', valve.events[-1])

    def test_callback_failure_cannot_replace_original_serial_exception(self):
        ui = FakeUI()
        wire = Mock()
        wire.write.return_value = 1
        valve = ValveController(True, '/dev/cu.FAKE', ui.now, lambda s: ui.hold_until(ui.now()+s))
        with patch.dict(sys.modules, {'serial': types.SimpleNamespace(Serial=Mock(return_value=wire))}):
            valve.connect()
        valve.marker_sink = Mock(side_effect=RuntimeError('test callback failure'))
        original = OSError('test serial failure')
        wire.write.side_effect = [original, 1]
        with self.assertRaises(OSError) as caught:
            valve.open_channel(3)
        self.assertIs(caught.exception, original)
        valve.shutdown()
        self.assertEqual(valve.events[-1]['event'], 'all_close')
        self.assertEqual(valve.marker_error_count, 2)
        wire.close.assert_called_once()

    def test_enqueuing_never_calls_file_writer_or_serial_from_control_thread(self):
        recorder = RespirationRecorder(FakeDevice(), self.folder).start()
        self.addCleanup(recorder.stop)
        writers = []
        actual = recorder._markers.writerow
        def writer(row):
            writers.append(threading.current_thread().name)
            return actual(row)
        with patch.object(recorder._markers, 'writerow', side_effect=writer):
            self.assertTrue(recorder.record_marker(dict(event='open', channel=7, status='written',
                                                       command_before_s=2, command_after_s=2.1)))
            wait_for(lambda: recorder.status()['markers_written'] == 1)
        recorder.stop()
        self.assertEqual(writers, ['respiration-receiver'])
        row = self.marker_rows()[0]
        self.assertEqual(row['channel'], '7')

    def test_marker_write_error_is_explicit_but_respiration_keeps_receiving(self):
        device = FakeDevice()
        recorder = RespirationRecorder(device, self.folder).start()
        self.addCleanup(recorder.stop)
        with patch.object(recorder._markers, 'writerow', side_effect=OSError('marker storage failed')):
            recorder.record_marker(dict(event='close', channel=8, status='written', command_before_s=2))
            wait_for(lambda: recorder.status()['markers_dropped'] == 1)
            device.append(b'1,2,3\n')
            wait_for(lambda: recorder.status()['valid_samples'] == 1)
        status = recorder.stop()
        self.assertIn('marker storage failed', status['error'])
        self.assertEqual(status['markers_written'], 0)
        self.assertEqual((self.folder / 'raw.bin').read_bytes(), b'1,2,3\n')

    def test_serial_read_failure_keeps_writer_alive_for_recovery_close(self):
        device = FakeDevice([b'1,2,3\n'])
        device.read_error = OSError('test read failure')
        recorder = RespirationRecorder(device, self.folder).start()
        self.addCleanup(recorder.stop)
        wait_for(lambda: recorder.status()['error'] is not None)
        self.assertTrue(recorder.record_marker(dict(event='all_close', channel=None,
                                                    status='written', command_before_s=4)))
        recorder.stop()
        rows = self.marker_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['channel'], 'ALL')
        self.assertEqual(rows[0]['session_s'], '4')
        self.assertEqual(recorder.status()['markers_dropped'], 0)
        self.assertEqual(recorder.status()['state'], 'error')

    def test_bounded_queue_overflow_reports_loss_and_preserves_accepted_marker(self):
        device = FakeDevice([b'1,2,3\n'])
        entered, release = threading.Event(), threading.Event()
        original_read = device.read
        def blocking(size):
            entered.set()
            release.wait(1)
            return original_read(size)
        device.read = blocking
        recorder = RespirationRecorder(device, self.folder)
        recorder._marker_queue = queue.Queue(maxsize=1)
        recorder.start()
        self.addCleanup(recorder.stop)
        self.addCleanup(release.set)
        self.assertTrue(entered.wait(1))
        marker = dict(event='open', channel=1, status='written', command_before_s=3)
        self.assertTrue(recorder.record_marker(marker))
        self.assertFalse(recorder.record_marker(marker))
        self.assertEqual(recorder.status()['markers_dropped'], 1)
        release.set()
        recorder.stop()
        self.assertEqual(len(self.marker_rows()), 1)
        self.assertIn('queue full', recorder.status()['error'])

    def test_concurrent_stop_cannot_finish_before_an_accepted_marker_is_enqueued(self):
        recorder = RespirationRecorder(FakeDevice(), self.folder).start()
        entered, release, stopping, stopped = [threading.Event() for _ in range(4)]
        self.addCleanup(recorder.stop)
        self.addCleanup(release.set)
        original_put = recorder._marker_queue.put_nowait
        accepted = []
        def gated_put(marker):
            entered.set()
            release.wait(1)
            original_put(marker)
        def produce():
            accepted.append(recorder.record_marker(dict(event='close', channel=4,
                                                         status='written', command_before_s=5)))
        def stop():
            stopping.set()
            recorder.stop()
            stopped.set()
        with patch.object(recorder._marker_queue, 'put_nowait', side_effect=gated_put):
            producer = threading.Thread(target=produce, daemon=True)
            producer.start()
            self.assertTrue(entered.wait(1))
            stopper = threading.Thread(target=stop, daemon=True)
            stopper.start()
            self.assertTrue(stopping.wait(1))
            self.assertFalse(stopped.wait(.02))
            release.set()
            producer.join(1)
            stopper.join(1)
        self.assertTrue(stopped.is_set())
        self.assertEqual(accepted, [True])
        self.assertEqual(len(self.marker_rows()), 1)
        self.assertEqual(recorder.status()['markers_enqueued'], 1)
        self.assertEqual(recorder.status()['markers_written'], 1)
        self.assertEqual(recorder.status()['markers_dropped'], 0)


if __name__ == '__main__':
    unittest.main()
