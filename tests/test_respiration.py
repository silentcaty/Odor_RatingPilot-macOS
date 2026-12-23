"""Offline receive tests: fake devices only, no serial connections."""
import csv
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from respiration import MAX_LINE_BYTES, RespirationRecorder
from telemetry import RespirationProgress


class FakeDevice:
    timeout = 0

    def __init__(self, chunks=()):
        self.chunks = list(chunks)
        self.lock = threading.Lock()
        self.read_error = None
        self.calls = []

    @property
    def in_waiting(self):
        with self.lock:
            return len(self.chunks[0]) if self.chunks else 0

    def read(self, size):
        self.calls.append(('read', size))
        if self.read_error:
            raise self.read_error
        with self.lock:
            chunk = self.chunks.pop(0)
            result = chunk[:size]
            if chunk[size:]:
                self.chunks.insert(0, chunk[size:])
            return result

    def write(self, *args):
        raise AssertionError('Recorder must never write to serial')

    def close(self):
        raise AssertionError('Recorder must never close external serial')

    def append(self, data):
        with self.lock:
            self.chunks.append(data)


def wait_for(predicate, timeout=1.5):
    deadline = time.perf_counter()+timeout
    while not predicate():
        if time.perf_counter() >= deadline:
            raise AssertionError('Timed out waiting for recorder')
        time.sleep(.005)


class RespirationProgressTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.file = self.folder / "respiration" / "respiration.json"
        self.progress = RespirationProgress()

    def snapshot(self, count, state="running", **extra):
        self.file.write_text(json.dumps(dict(state=state, valid_samples=count, **extra)), encoding="utf-8")
        return self.progress.poll(self.folder)

    def test_live_count_only_includes_complete_finite_triples(self):
        device = FakeDevice([b"1,2,3\n4,5\nNaN,0,1\r\n6,7,8\n9,1"])
        recorder = RespirationRecorder(device, self.file.parent).start()
        self.addCleanup(recorder.stop)
        wait_for(lambda: self.progress.poll(self.folder) == ("采集中 · 2 点", "ok"))
        device.append(b",2\n")
        wait_for(lambda: self.progress.poll(self.folder) == ("采集中 · 3 点", "ok"))
        self.assertEqual(recorder.stop()["invalid_lines"], 2)
        self.assertEqual(self.progress.poll(self.folder), ("已停止 · 3 点", "ok"))

    def test_wait_stall_resume_and_errors_are_distinct(self):
        self.file.parent.mkdir()
        with patch("telemetry.time.monotonic") as clock:
            clock.return_value = 10
            self.assertEqual(self.snapshot(0, "waiting_for_data"), ("等待信号 · 0 点", "wait"))
            clock.return_value = 12
            self.assertEqual(self.snapshot(0, invalid_lines=8), ("无有效信号 · 0 点", "error"))
            self.assertEqual(self.snapshot(190000), ("采集中 · 190,000 点", "ok"))
            clock.return_value = 14
            self.assertEqual(self.snapshot(190000), ("信号中断 · 190,000 点", "error"))
            self.assertEqual(self.snapshot(190002), ("采集中 · 190,002 点", "ok"))
            self.assertEqual(self.snapshot(190002, "error", error="read"), ("采集异常 · 190,002 点", "error"))
            self.assertEqual(self.snapshot(0, "stopped"), ("无有效信号 · 0 点", "error"))

    def test_partial_metadata_does_not_reset_count(self):
        self.assertEqual(self.progress.poll(self.folder), ("", "idle"))
        self.file.parent.mkdir()
        with patch("telemetry.time.monotonic") as clock:
            clock.return_value = 0
            previous = self.snapshot(1234)
            self.file.write_text('{"state":', encoding="utf-8")
            clock.return_value = 0.5
            self.assertEqual(self.progress.poll(self.folder), previous)
            clock.return_value = 2.5
            self.assertEqual(self.snapshot(-1), ("状态未更新 · 1,234 点", "error"))
            self.assertEqual(self.snapshot(1300), ("采集中 · 1,300 点", "ok"))


class RespirationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)/'recording'

    def record(self, chunks, samples=None):
        device = FakeDevice(chunks)
        recorder = RespirationRecorder(device, self.folder, now=lambda: 12.5).start()
        self.addCleanup(recorder.stop)
        expected = sum(map(len, chunks))
        wait_for(lambda: recorder.status()['bytes_received'] == expected)
        if samples is not None:
            wait_for(lambda: recorder.status()['valid_samples'] == samples)
        result = recorder.stop()
        return recorder, device, result

    def rows(self):
        with (self.folder/'respiration.csv').open(encoding='utf-8-sig', newline='') as handle:
            return list(csv.DictReader(handle))

    def test_arbitrary_chunks_and_all_line_endings_preserve_every_byte(self):
        wire = b'-0.74,-1.49,25987\r\n1,2,3\n4,5,6\r7,8,9\r\n'
        chunks = [bytes([value]) for value in wire]
        recorder, device, status = self.record(chunks, samples=4)
        self.assertEqual(status['state'], 'stopped')
        self.assertEqual((self.folder/'raw.bin').read_bytes(), wire)
        self.assertEqual(status['invalid_lines'], 0)
        rows = self.rows()
        self.assertEqual([float(row['ch3']) for row in rows], [25987, 3, 6, 9])
        self.assertTrue(all(float(row['session_s']) == 12.5 for row in rows))
        self.assertTrue(all(call[0] == 'read' for call in device.calls))
        self.assertEqual(recorder.stop(), status)

    def test_one_read_keeps_shared_receive_time_and_offsets(self):
        recorder, _, status = self.record([b'1,2,3\n4,5,6\n'], samples=2)
        rows = self.rows()
        self.assertEqual(rows[0]['host_perf_counter_s'], rows[1]['host_perf_counter_s'])
        self.assertEqual(rows[0]['host_iso'], rows[1]['host_iso'])
        with (self.folder/'chunks.csv').open(encoding='utf-8-sig', newline='') as handle:
            chunks = list(csv.DictReader(handle))
        self.assertEqual(len(chunks), 1)
        self.assertEqual(int(chunks[0]['offset']), 0)
        self.assertEqual(int(chunks[0]['byte_count']), status['bytes_received'])

    def test_garbage_nonfinite_and_oversized_lines_recover_and_remain_in_raw(self):
        wire = b'noise\nNaN,1,2\n1,inf,3\n\xff,2,3\n' + b'x'*(MAX_LINE_BYTES+100) + b'\n1,2,3\n'
        _, _, status = self.record([wire], samples=1)
        self.assertEqual(status['invalid_lines'], 5)
        self.assertEqual((self.folder/'raw.bin').read_bytes(), wire)
        with (self.folder/'respiration_invalid.csv').open(encoding='utf-8-sig', newline='') as handle:
            invalid = list(csv.DictReader(handle))
        self.assertEqual(len(invalid), 5)
        self.assertIn('exceeds', invalid[-1]['reason'])
        self.assertEqual(len(invalid[-1]['raw_hex_prefix']), MAX_LINE_BYTES*2)

    def test_incomplete_final_line_is_retained_and_not_a_fake_sample(self):
        _, _, status = self.record([b'1,2,3\n4,5'], samples=1)
        self.assertEqual(status['partial_line_bytes'], 3)
        self.assertEqual(status['invalid_lines'], 1)
        self.assertEqual((self.folder/'raw.bin').read_bytes(), b'1,2,3\n4,5')

    def test_no_data_files_exist_before_start_returns_and_tail_flushes(self):
        device = FakeDevice()
        recorder = RespirationRecorder(device, self.folder).start()
        self.addCleanup(recorder.stop)
        self.assertEqual(recorder.status()['state'], 'waiting_for_data')
        for name in ('raw.bin', 'chunks.csv', 'respiration.csv', 'respiration.json'):
            self.assertTrue((self.folder/name).exists())
        device.append(b'1,2,3\n')
        wait_for(lambda: recorder.status()['valid_samples'] == 1)
        wait_for(lambda: len(self.rows()) == 1)
        self.assertEqual(recorder.stop()['state'], 'stopped')
        meta = json.loads((self.folder/'respiration.json').read_text(encoding='utf-8'))
        self.assertEqual(meta['units'], 'unknown/raw')
        self.assertEqual(meta['recorder_serial_writes'], 0)
        self.assertEqual(meta['serial_writes_scope'], 'recorder_only')
        self.assertNotIn('serial_writes', meta)

    def test_device_error_is_visible_and_files_close_without_touching_device(self):
        device = FakeDevice([b'1,2,3\n'])
        device.read_error = OSError('disconnected')
        recorder = RespirationRecorder(device, self.folder).start()
        wait_for(lambda: recorder.status()['error'] is not None)
        status = recorder.stop()
        self.assertEqual(status['state'], 'error')
        self.assertIn('disconnected', status['error'])
        meta = json.loads((self.folder/'respiration.json').read_text(encoding='utf-8'))
        self.assertIn('disconnected', meta['error'])
        self.assertEqual(recorder._files, [])

    def test_start_refuses_blocking_handles_and_existing_output(self):
        device = FakeDevice()
        device.timeout = None
        with self.assertRaises(ValueError):
            RespirationRecorder(device, self.folder).start()
        self.assertFalse(self.folder.exists())
        device.timeout = 0
        self.folder.mkdir()
        marker = self.folder/'raw.bin'
        marker.write_bytes(b'preserve')
        with self.assertRaises(FileExistsError):
            RespirationRecorder(device, self.folder).start()
        self.assertEqual(marker.read_bytes(), b'preserve')

    def test_stop_before_start_is_safe_and_does_not_create_files(self):
        recorder = RespirationRecorder(FakeDevice(), self.folder)
        self.assertEqual(recorder.stop()['state'], 'stopped')
        self.assertEqual(recorder.stop()['state'], 'stopped')
        self.assertFalse(self.folder.exists())

    def test_stop_timeout_is_bounded_even_if_a_driver_violates_timeout_zero(self):
        device = FakeDevice([b'1,2,3\n'])
        entered, release = threading.Event(), threading.Event()
        read = device.read
        def stalled(size):
            entered.set()
            release.wait(2)
            return read(size)
        device.read = stalled
        recorder = RespirationRecorder(device, self.folder).start()
        self.addCleanup(recorder.stop)
        self.addCleanup(release.set)
        self.assertTrue(entered.wait(1))
        started = time.perf_counter()
        result = recorder.stop(timeout=.01)
        self.assertLess(time.perf_counter()-started, .2)
        self.assertEqual(result['state'], 'stop_timeout')
        self.assertIn('did not stop', result['error'])
        release.set()
        recorder.stop()
        self.assertEqual((self.folder/'raw.bin').read_bytes(), b'1,2,3\n')
        self.assertEqual(recorder._files, [])

    def test_storage_initialization_failure_closes_open_files_before_any_read(self):
        device = FakeDevice([b'1,2,3\n'])
        recorder = RespirationRecorder(device, self.folder)
        original = recorder._open
        def fail_samples(name, mode, **kwargs):
            if name == 'respiration.csv':
                raise OSError('disk unavailable')
            return original(name, mode, **kwargs)
        with patch.object(recorder, '_open', side_effect=fail_samples):
            with self.assertRaisesRegex(OSError, 'disk unavailable'):
                recorder.start()
        self.assertEqual(recorder._files, [])
        self.assertEqual(device.calls, [])
        self.assertIn('disk unavailable', recorder.status()['error'])


if __name__ == '__main__':
    unittest.main()
