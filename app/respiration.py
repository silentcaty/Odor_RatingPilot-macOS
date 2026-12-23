"""Receive-only recording from an existing, nonblocking serial connection.

Channel names and units deliberately remain unknown. CSV times are host receive
times shared by every line completed in the same chunk, not sample timestamps.
This module never opens, closes, writes to, or configures the serial device.
"""
from __future__ import annotations

import csv
from datetime import datetime
import json
import math
from pathlib import Path
import queue
import threading
import time


SAMPLE_FIELDS = ('sample_index', 'host_iso', 'host_perf_counter_s', 'session_s',
                 'ch1', 'ch2', 'ch3')
CHUNK_FIELDS = ('host_iso', 'host_perf_counter_s', 'session_s', 'offset', 'byte_count')
MARKER_FIELDS = ('marker_index', 'session_s', 'event', 'channel', 'status',
                 'command_before_s', 'command_after_s', 'command_hex',
                 'bytes_written', 'error', 'flush_completed', 'marker_source')
MAX_PENDING_MARKERS = 4096
MAX_LINE_BYTES = 4096
READ_BYTES = 65536


class RespirationRecorder:
    def __init__(self, device, folder, now=time.perf_counter, metadata=None):
        self.device = device
        self.folder = Path(folder)
        self.now = now
        self.metadata = dict(metadata or {})
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._files = []
        self._pending = bytearray()
        self._oversized = False
        self._after_cr = False
        self._last_stamp = None
        self._marker_queue = queue.Queue(maxsize=MAX_PENDING_MARKERS)
        self._marker_accept_lock = threading.Lock()
        self._marker_sequence = 0
        self._stats = dict(state='new', error=None, bytes_received=0,
                           valid_samples=0, invalid_lines=0, chunks=0,
                           partial_line_bytes=0, unread_bytes_at_stop=None,
                           markers_enqueued=0, markers_written=0,
                           markers_dropped=0, marker_error=None)

    def status(self):
        with self._lock:
            result = dict(self._stats)
        if result['state'] == 'running' and result['bytes_received'] == 0:
            result['state'] = 'waiting_for_data'
        result['folder'] = str(self.folder)
        return result

    def _update(self, **values):
        with self._lock:
            self._stats.update(values)

    def _error(self, exc):
        with self._lock:
            message = repr(exc)
            if self._stats['error']:
                message = self._stats['error'] + '; ' + message
            self._stats.update(state='error', error=message)

    def _save_metadata(self):
        payload = dict(self.metadata)
        # The externally owned controller may write to this same serial port.
        # This counter describes the receiver, never the whole connection.
        payload.pop('serial_writes', None)
        payload.update(self.status())
        payload.update(format='three comma-separated finite ASCII numbers; CR/LF/CRLF',
                       channel_mapping='unconfirmed', units='unknown/raw',
                       timestamp_kind='host_receive',
                       timestamp_note='Lines completed in one read share its receive timestamp. No device sample clock is present.',
                       marker_timestamp_kind='host_command_before_s',
                       marker_note='Command write events, not valve acknowledgements or nasal odor arrival. ALL is one all-close command.',
                       recorder_serial_writes=0, serial_writes_scope='recorder_only',
                       controller_writes_may_occur=self.metadata.get(
                           'controller_writes_may_occur',
                           False if self.metadata.get('mode') == 'receive_only' else None),
                       serial_configuration_changed=False)
        self._metadata_file.seek(0)
        self._metadata_file.write(json.dumps(payload, ensure_ascii=False, indent=2))
        self._metadata_file.truncate()
        self._metadata_file.flush()

    def start(self):
        if self._thread is not None:
            if self._thread.is_alive():
                return self
            raise RuntimeError('A stopped recorder cannot be restarted.')
        # A nonblocking handle prevents stop() from waiting on read timeouts.
        # Never change the timeout of a handle owned by the valve controller.
        if getattr(self.device, 'timeout', None) != 0:
            raise ValueError('RespirationRecorder requires an existing serial handle with timeout=0.')
        if self._stats['state'] != 'new':
            raise RuntimeError('A recorder can only be started once.')
        try:
            self.folder.mkdir(parents=True, exist_ok=False)
            self._raw = self._open('raw.bin', 'xb')
            self._chunk_file = self._open('chunks.csv', 'x', encoding='utf-8-sig', newline='')
            self._sample_file = self._open('respiration.csv', 'x', encoding='utf-8-sig', newline='')
            self._invalid_file = self._open('respiration_invalid.csv', 'x', encoding='utf-8-sig', newline='')
            self._marker_file = self._open('markers.csv', 'x', encoding='utf-8-sig', newline='')
            self._metadata_file = self._open('respiration.json', 'x+', encoding='utf-8')
            self._chunks = csv.DictWriter(self._chunk_file, fieldnames=CHUNK_FIELDS)
            self._samples = csv.DictWriter(self._sample_file, fieldnames=SAMPLE_FIELDS)
            self._invalid = csv.writer(self._invalid_file)
            self._markers = csv.DictWriter(self._marker_file, fieldnames=MARKER_FIELDS)
            self._chunks.writeheader()
            self._samples.writeheader()
            self._invalid.writerow(['host_iso', 'session_s', 'reason', 'raw_hex_prefix'])
            self._markers.writeheader()
            self._update(state='running', started_at=datetime.now().astimezone().isoformat())
            self._flush()
            self._save_metadata()
            self._thread = threading.Thread(target=self._run, name='respiration-receiver', daemon=True)
            self._thread.start()
        except BaseException as exc:
            self._error(exc)
            self._close_files()
            raise
        return self

    def _open(self, name, mode, **kwargs):
        handle = (self.folder/name).open(mode, **kwargs)
        self._files.append(handle)
        return handle

    def _marker_error(self, message):
        # Keep recording respiratory bytes if only the marker output fails.
        with self._lock:
            self._stats['markers_dropped'] += 1
            if self._stats['marker_error'] != message:
                self._stats['marker_error'] = message
                old = self._stats['error']
                self._stats['error'] = (old + '; ' if old else '') + message
            self._stats['state'] = 'error'

    def record_marker(self, event):
        """Enqueue a host command record; never write files or touch serial.

        Command start time is copied, never replaced with enqueue/flush time.
        Full queues and late callbacks are reported as incomplete marker data.
        """
        # Accepting and stop.set share one short lock; no marker can be
        # accepted after the receiver's final drain has become eligible.
        with self._marker_accept_lock:
            if self._thread is None or self._stop.is_set() or not self._thread.is_alive():
                self._marker_error('Marker rejected: receiver is not running.')
                return False
            marker = {key: event.get(key, '') for key in MARKER_FIELDS}
            marker.update(session_s=event['command_before_s'],
                          marker_source='host_command',
                          channel='ALL' if event['event'] == 'all_close' else event.get('channel', ''))
            with self._lock:
                marker['marker_index'] = self._marker_sequence
                self._marker_sequence += 1
            try:
                self._marker_queue.put_nowait(marker)
            except queue.Full:
                self._marker_error('Marker queue full; command marker dropped.')
                return False
            with self._lock:
                self._stats['markers_enqueued'] += 1
        return True

    def _drain_markers(self, limit=512):
        for _ in range(limit):
            try:
                marker = self._marker_queue.get_nowait()
            except queue.Empty:
                break
            try:
                self._markers.writerow(marker)
            except Exception as exc:
                self._marker_error('Marker file write failed: ' + repr(exc))
            else:
                with self._lock:
                    self._stats['markers_written'] += 1

    def _flush(self):
        for handle in self._files:
            handle.flush()

    def _close_files(self):
        for handle in reversed(self._files):
            try:
                handle.close()
            except Exception as exc:
                self._error(exc)
        self._files = []

    def _invalid_line(self, reason, line, stamp):
        self._invalid.writerow([stamp['host_iso'], stamp['session_s'], reason, line.hex()])
        with self._lock:
            self._stats['invalid_lines'] += 1

    def _line(self, stamp):
        line = bytes(self._pending)
        self._pending.clear()
        if self._oversized:
            self._oversized = False
            self._invalid_line('line_exceeds_4096_bytes; remainder retained in raw.bin', line, stamp)
            return
        if not line.strip():
            return
        try:
            values = [float(value) for value in line.decode('ascii').strip().split(',')]
            if len(values) != 3 or not all(math.isfinite(value) for value in values):
                raise ValueError('Expected three finite values')
        except (UnicodeError, ValueError):
            self._invalid_line('not_three_finite_ascii_numbers', line, stamp)
            return
        with self._lock:
            index = self._stats['valid_samples']
        self._samples.writerow(dict(stamp, sample_index=index,
                                   ch1=values[0], ch2=values[1], ch3=values[2]))
        with self._lock:
            self._stats['valid_samples'] += 1

    def _consume(self, chunk):
        received = time.perf_counter()
        stamp = dict(host_iso=datetime.now().astimezone().isoformat(timespec='microseconds'),
                     host_perf_counter_s=format(received, '.9f'),
                     session_s=format(self.now(), '.9f'))
        self._last_stamp = stamp
        with self._lock:
            offset = self._stats['bytes_received']
        self._raw.write(chunk)
        with self._lock:
            self._stats['bytes_received'] += len(chunk)
            self._stats['chunks'] += 1
        self._chunks.writerow(dict(stamp, offset=offset, byte_count=len(chunk)))
        for value in chunk:
            if value == 10 and self._after_cr:
                self._after_cr = False
                continue
            self._after_cr = value == 13
            if value in (10, 13):
                self._line(stamp)
            elif not self._oversized:
                if len(self._pending) < MAX_LINE_BYTES:
                    self._pending.append(value)
                else:
                    self._oversized = True

    def _run(self):
        last_flush = time.perf_counter()
        serial_failed = False
        try:
            while not self._stop.is_set():
                self._drain_markers()
                chunk = b''
                if not serial_failed:
                    try:
                        available = self.device.in_waiting
                        if available:
                            chunk = self.device.read(min(READ_BYTES, available))
                    except Exception as exc:
                        # A read failure ends respiratory reception, but the
                        # writer remains available for close/recovery markers.
                        self._error(exc)
                        serial_failed = True
                if chunk:
                    self._consume(chunk)
                else:
                    self._stop.wait(.005)
                if time.perf_counter()-last_flush >= .2:
                    self._flush()
                    self._save_metadata()
                    last_flush = time.perf_counter()
            # Drain only the queue observed when stopping. A continuously
            # streaming device must not make shutdown wait for future data.
            remaining = 0 if serial_failed else self.device.in_waiting
            deadline = time.perf_counter() + .25
            while remaining > 0 and time.perf_counter() < deadline:
                chunk = self.device.read(min(READ_BYTES, remaining))
                if not chunk:
                    break
                self._consume(chunk)
                remaining -= len(chunk)
            self._update(unread_bytes_at_stop=None if serial_failed else self.device.in_waiting)
        except Exception as exc:
            self._error(exc)
        finally:
            try:
                # Include final close/recovery, even after a serial read error.
                self._drain_markers(limit=MAX_PENDING_MARKERS)
                pending = bytes(self._pending)
                if pending or self._oversized:
                    self._invalid_line('unfinished_line_at_stop' if not self._oversized else
                                       'oversized_unfinished_line_at_stop', pending, self._last_stamp)
                self._update(partial_line_bytes=len(pending),
                             ended_at=datetime.now().astimezone().isoformat())
                with self._lock:
                    if self._stats['error'] is None:
                        self._stats['state'] = 'stopped'
                self._flush()
                self._save_metadata()
            except Exception as exc:
                self._error(exc)
                try:
                    self._save_metadata()
                except Exception:
                    pass
            finally:
                self._close_files()

    def stop(self, timeout=1.0):
        """Stop within a bounded wait; never close the externally owned device.

        Bytes already read remain in raw.bin. The bounded final queue drain can
        leave newly arriving bytes in the serial device, reported in status.
        """
        with self._marker_accept_lock:
            self._stop.set()
        if self._thread is not None:
            self._thread.join(max(0.0, timeout))
            if self._thread.is_alive():
                self._update(state='stop_timeout', error='Receive thread did not stop within %.3f s.' % timeout)
        elif self._stats['state'] == 'new':
            self._update(state='stopped')
        return self.status()
