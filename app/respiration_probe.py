"""Receive-only serial diagnostic. Never imports the valve controller or writes to serial."""
import argparse
import csv
import json
import math
from datetime import datetime
import time

from profiles import ROOT
from serial_ports import resolve_port, serial_options


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', help='留空时仅自动选择唯一匹配的嗅觉仪')
    parser.add_argument('--baud', type=int, default=115200)
    parser.add_argument('--seconds', type=float, default=12)
    args = parser.parse_args(argv)
    if args.baud <= 0 or not math.isfinite(args.seconds) or args.seconds <= 0:
        parser.error('波特率与采集秒数必须是大于 0 的有限数值。')
    import serial
    from serial.tools import list_ports
    ports = list_ports.comports()
    try:
        args.port = resolve_port(args.port, ports)
    except ValueError as exc:
        parser.error(str(exc))
    output = ROOT / '设备检查记录' / ('respiration_probe_' + datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
    output.mkdir(parents=True, exist_ok=False)
    meta = dict(port=args.port, baud=args.baud, framing='8-N-1', flow_control=False,
                serial_writes=0, dtr_requested=False, rts_requested=False,
                timestamp_note='Host receive times; not device sample timestamps.',
                ports=[dict(device=p.device, description=p.description, hwid=p.hwid) for p in ports])
    device = serial.Serial(port=None, baudrate=args.baud, bytesize=8, parity='N', stopbits=1,
                           timeout=0.05, xonxoff=False, rtscts=False, dsrdtr=False, **serial_options())
    device.dtr = False
    device.rts = False
    device.port = args.port
    received = bytearray()
    started = time.perf_counter()
    try:
        device.open()
        meta['opened'] = True
        started = time.perf_counter()
        with (output / 'raw.bin').open('wb') as raw, (output / 'chunks.csv').open('w', encoding='utf-8-sig', newline='') as handle:
            writer = csv.writer(handle)
            writer.writerow(['host_iso', 'host_perf_counter_s', 'elapsed_s', 'offset', 'byte_count', 'hex'])
            while time.perf_counter() - started < args.seconds:
                chunk = device.read(max(1, min(device.in_waiting, 65536)))
                stamp = time.perf_counter()
                if chunk:
                    writer.writerow([datetime.now().astimezone().isoformat(timespec='microseconds'), format(stamp, '.9f'), format(stamp-started, '.9f'), len(received), len(chunk), chunk.hex()])
                    raw.write(chunk)
                    received.extend(chunk)
            raw.flush()
    except Exception as exc:
        meta['error'] = repr(exc)
    finally:
        device.close()
        meta['elapsed_s'] = time.perf_counter() - started
        meta['byte_count'] = len(received)
        meta['first_256_bytes_hex'] = received[:256].hex()
        meta['preview_ascii'] = received[:2000].decode('ascii', errors='backslashreplace')
        valid = []
        for line in received.splitlines():
            try:
                row = [float(x) for x in line.decode('ascii').strip().split(',')]
                if len(row) == 3 and all(math.isfinite(x) for x in row):
                    valid.append(row)
            except (UnicodeError, ValueError):
                pass
        meta['three_numeric_column_lines'] = len(valid)
        if valid:
            meta['column_ranges'] = [dict(min=min(x[i] for x in valid), max=max(x[i] for x in valid)) for i in range(3)]
            meta['preview_rows'] = valid[:12]
        (output / 'summary.json').write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(dict(output=str(output), **meta), ensure_ascii=True, indent=2), flush=True)
    return 1 if 'error' in meta else 0


if __name__ == '__main__':
    raise SystemExit(main())
