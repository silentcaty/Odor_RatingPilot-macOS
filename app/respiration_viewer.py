"""Independent live plots: receive-only standalone, or CSV mirror during experiments."""
import argparse
from collections import deque
import csv
import json
import math
from pathlib import Path
import time
from datetime import datetime

from profiles import CHANNELS, ROOT
from serial_ports import resolve_port, serial_options


def parse_signal_row(row):
    stamp = float(row.get('session_s', row.get('time_s', row.get('host_time_s', row.get('received_s', '')))))
    channels = [float(row.get('ch%d_raw' % i, row.get('ch%d' % i, ''))) for i in (1, 2, 3)]
    if not all(math.isfinite(value) for value in [stamp, *channels]):
        raise ValueError('Nonfinite signal row')
    return (stamp, *channels)


def parse_marker_row(row):
    result = dict(row)
    result['session_s'] = float(row['session_s'])
    if not math.isfinite(result['session_s']):
        raise ValueError('Nonfinite marker time')
    if result['event'] not in ('open', 'close', 'all_close'):
        raise ValueError('Unknown valve event')
    if result['event'] == 'all_close':
        result['channel'] = 'ALL'
    else:
        result['channel'] = int(row['channel'])
        if result['channel'] not in CHANNELS:
            raise ValueError('Unknown physical valve channel')
    return result


def marker_style(row):
    event = row['event']
    if event == 'all_close':
        label, color, line_style = 'CMD ALL 全关', '#666666', ':'
    elif event == 'open':
        label, color, line_style = 'CMD CH%d 开' % row['channel'], '#177b43', '-'
    else:
        label, color, line_style = 'CMD CH%d 关' % row['channel'], '#b96310', '--'
    if row.get('status') == 'failed':
        return '[写入失败] ' + label, '#ba2461', ':'
    if row.get('status') == 'simulated':
        return '[模拟] ' + label, '#777777', ':'
    if row.get('status') != 'written':
        return '[未确认写入] ' + label, '#ba2461', ':'
    return label, color, line_style


def draw_markers(ax, rows, minimum, maximum):
    artists = []
    occupied_lanes = []
    renderer = ax.figure.canvas.get_renderer()
    for row in rows:
        stamp = row['session_s']
        if not minimum <= stamp <= maximum:
            continue
        label, color, line_style = marker_style(row)
        artists.append(ax.axvline(stamp, color=color, linestyle=line_style, linewidth=.9, alpha=.8))
        alignment = 'right' if stamp > minimum + .7*(maximum-minimum) else 'left'
        annotation = ax.text(stamp, 1.02, label, transform=ax.get_xaxis_transform(),
                             fontsize=7.5, color=color, ha=alignment, va='bottom', clip_on=False,
                             bbox=dict(facecolor='white', edgecolor='none', alpha=.85, pad=.5))
        extent = annotation.get_window_extent(renderer)
        lane = 0
        while lane < len(occupied_lanes) and any(
                extent.x0 < right+5 and extent.x1 > left-5 for left, right in occupied_lanes[lane]):
            lane += 1
        if lane == len(occupied_lanes):
            occupied_lanes.append([])
        occupied_lanes[lane].append((extent.x0, extent.x1))
        annotation.set_y(1.02 + .11*lane)
        artists.append(annotation)
    return artists


def time_bounds(signal_rows, marker_rows, full=False):
    times = ([signal_rows[0][0], signal_rows[-1][0]] if signal_rows else [])
    times += [row['session_s'] for row in marker_rows]
    if not times:
        return (0, 5)
    end = max(times)
    return (min(times)-.1, end+.2) if full else (max(0, end-30), max(5, end+.2))


class CsvTail:
    def __init__(self, max_rows=30000, read_chars=1024*1024, row_parser=parse_signal_row):
        self.path = None
        self.handle = None
        self.fields = None
        self.pending = ''
        self.rows = deque(maxlen=max_rows)
        self.read_chars = read_chars
        self.row_parser = row_parser
        self.invalid_rows = 0

    def close(self):
        if self.handle is not None:
            self.handle.close()
            self.handle = None

    def bind(self, path):
        path = Path(path)
        if path == self.path:
            return
        self.close()
        self.path = path
        self.fields = None
        self.pending = ''
        self.rows.clear()
        self.invalid_rows = 0

    def poll(self):
        if self.path is None or not self.path.exists():
            return
        if self.handle is None:
            self.handle = self.path.open('r', encoding='utf-8-sig', newline='')
        data = self.pending + self.handle.read(self.read_chars)
        lines = data.splitlines(keepends=True)
        self.pending = ''
        for line in lines:
            if not line.endswith(('\n', '\r')):
                self.pending = line
                break
            if not line.strip():
                continue
            values = next(csv.reader([line]))
            if self.fields is None:
                self.fields = values
                continue
            if len(values) != len(self.fields):
                self.invalid_rows += 1
                continue
            row = dict(zip(self.fields, values))
            try:
                parsed = self.row_parser(row)
            except (ValueError, KeyError, TypeError):
                self.invalid_rows += 1
                continue
            self.rows.append(parsed)


def signal_path(folder):
    """Accept both a session folder and its respiration subdirectory."""
    folder = Path(folder)
    direct = folder / 'respiration.csv'
    if direct.is_file() or folder.name == 'respiration':
        return direct
    if (folder / 'respiration').is_dir() or (folder / 'events.csv').is_file():
        return folder / 'respiration' / 'respiration.csv'
    return direct


def latest_signal():
    latest, modified = None, -1
    for path in (ROOT / 'data').glob('**/respiration/respiration.csv'):
        try:
            stamp = path.stat().st_mtime_ns
        except OSError:
            continue  # A running session may be moved while discovery is in progress.
        if stamp > modified:
            latest, modified = path, stamp
    return latest


def legacy_event(row):
    marker = parse_marker_row(row)
    return dict(marker, event='valve', label=marker_style(marker)[0],
                command=marker['event'], valve_channel=marker['channel'])


def timeline_event(row):
    from observer import parse_event
    return parse_event(row)


def read_metadata(path, previous):
    try:
        info = json.loads(path.with_suffix('.json').read_text(encoding='utf-8-sig'))
        if isinstance(info, dict):
            return info
    except (OSError, ValueError):
        pass
    return previous  # Keep the last complete snapshot across concurrent writes.


def guide_step(elapsed):
    instruction = '移离鼻端，静置' if elapsed < 5 or elapsed >= 25 else '放到鼻端，自然呼吸'
    boundary = 5 if elapsed < 5 else 25 if elapsed < 25 else 35
    return instruction, max(0, math.ceil(boundary-elapsed))


class SignalSource:
    """Adapt old captures and receive-only recordings to the experiment monitor."""
    def __init__(self, path, recorder=None, guide_started=None):
        import observer

        self.path = path
        self.recorder = recorder
        self.guide_started = guide_started
        folder = path.parent if path else ROOT / 'data'
        session = folder.parent if folder.name == 'respiration' else folder
        self.feed = observer.SessionFeed(session)
        self.samples, self.events = self.feed.samples, self.feed.events
        self.timeline = session / 'events.csv'
        self.markers = folder / 'markers.csv'
        self.metadata = {}
        self.stale = False
        if path:
            self.samples.bind(path)

    def poll(self):
        if not self.path:
            return

        # Never double-plot commands from both the new and the legacy file.
        # If events.csv arrives late, bind() also discards the old marker rows.
        has_events = self.timeline.is_file()
        self.events.bind(self.timeline if has_events else self.markers)
        self.events.row_parser = timeline_event if has_events else legacy_event
        self.feed.poll(view=False)
        if self.recorder is not None:
            self.metadata = self.recorder.status()
        else:
            self.metadata = read_metadata(self.path, self.metadata)
        try:
            self.stale = time.time() - self.path.stat().st_mtime > 2
        except OSError:
            self.stale = True

    @property
    def live(self):
        return self.feed.live

    @property
    def current(self):
        return self.feed.current

    @property
    def synthetic(self):
        return self.feed.synthetic or bool(self.metadata.get('synthetic_data'))

    def signal_rows(self, start, end, width):
        # Old synthetic CSVs have actual stored points. Only the observer's
        # explicitly synthetic live demo generates an illustrative trace.
        return self.feed.signal_rows(start, end, width)

    def signal_title(self):
        import observer

        if self.guide_started is not None:
            # Separate the countdown and prompt so both fit at 420 px.
            _, seconds = guide_step(time.perf_counter() - self.guide_started)
            return f'剩余 {seconds} 秒', observer.TEAL
        if self.synthetic:
            return '模拟呼吸 · 无真实采集', observer.AMBER
        if not self.path:
            return '等待开启呼吸采集的实验', observer.MUTED
        if not self.samples.rows:
            return '等待三列呼吸数据', observer.MUTED
        return self.feed.signal_title()

    def status(self):
        import observer

        if self.metadata.get('error'):
            return '采集错误 · ' + str(self.metadata['error']), observer.RED
        if self.feed.warning:
            return self.feed.warning, observer.AMBER
        if self.guide_started is not None:
            instruction, _ = guide_step(time.perf_counter() - self.guide_started)
            return instruction, observer.AMBER
        if self.live:
            return self.feed.status()
        mode = '只接收串口，不控阀' if self.recorder is not None else '仅文件镜像，不占串口'
        if self.metadata.get('stopped') or self.metadata.get('state') == 'stopped':
            return mode + ' · 采集已结束', observer.MUTED
        if self.stale and self.samples.rows:
            return '呼吸数据超过 2 秒未更新', observer.RED
        return mode, observer.TEAL

    def close(self):
        self.feed.close()


def show_signals(app, args, output, recorder, started):
    import observer

    guide_started = None
    if args.guide:
        guide_started = time.perf_counter()
        (output / 'guided_steps.json').write_text(json.dumps(dict(
            note='Requested operator steps, adherence has not been independently verified.',
            guide_start_session_s=guide_started-started,
            steps=[dict(on_s=0, off_s=5, instruction='sensor away from nose'),
                   dict(on_s=5, off_s=25, instruction='sensor at nose; natural breathing'),
                   dict(on_s=25, off_s=35, instruction='sensor away from nose')]), indent=2), encoding='utf-8')
    timer = observer.C.QTimer()
    source = window = None
    discover_at = 0
    failure = None

    def refresh():
        nonlocal window, source, discover_at
        now = time.perf_counter()
        if output is None and now >= discover_at:
            path = latest_signal()
            discover_at = now + 2
        elif source is None:
            path = signal_path(output)
        else:
            path = source.path
        if source is None or (path is not None and path != source.path):
            old_window, old_source = window, source
            source = SignalSource(path, recorder, guide_started)
            window = observer.SignalWindow(source)
            if recorder is not None:
                title = '空闲监视 · 只接收串口，不控阀'
            else:
                title = '实验呼吸镜像 · ' + (str(path.parent) if path else '等待实验')
            window.setWindowTitle(title)
            if old_window is None:
                observer.arrange([window], app.primaryScreen().availableGeometry())
            else:
                window.setGeometry(old_window.geometry())
            window.show()
            if old_window is not None:
                old_window.close()
                old_window.deleteLater()
                old_source.close()
        source.poll()
        window.update()

    def tick():
        nonlocal failure
        try:
            now = time.perf_counter()
            if ((args.seconds and now-started >= args.seconds)
                    or (guide_started is not None and now-guide_started >= 35)):
                timer.stop()
                window.close()
                return
            refresh()
        except Exception as exc:
            # Route timer failures back through the serial cleanup in main().
            failure = exc
            timer.stop()
            app.quit()

    try:
        refresh()
        timer.timeout.connect(tick)
        timer.start(100)
        result = app.exec()
        if failure is not None:
            raise failure
        return result
    finally:
        timer.stop()
        if source is not None:
            source.close()
        if window is not None:
            window.close()


def export_plot(folder, target):
    """Keep the full recording and original marker styles in offline exports."""
    from contextlib import closing
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    path = signal_path(folder) if folder is not None else latest_signal()
    if path is None:
        raise RuntimeError('未找到可导出的呼吸记录。')
    with closing(CsvTail(max_rows=None, read_chars=-1)) as samples, \
            closing(CsvTail(max_rows=None, read_chars=-1, row_parser=parse_marker_row)) as markers:
        samples.bind(path)
        samples.poll()
        markers.bind(path.parent / 'markers.csv')
        markers.poll()
    rows = list(samples.rows)
    if not rows:
        raise RuntimeError('CSV 中没有可绘制的三通道数据。')
    plt.rcParams.update({'font.sans-serif': ['PingFang SC', 'Heiti SC', 'Microsoft YaHei', 'SimHei',
                                             'Arial Unicode MS', 'DejaVu Sans'],
                         'axes.unicode_minus': False, 'font.size': 10})
    fig, axes = plt.subplots(3, 1, figsize=(12, 7.5), sharex=True)
    try:
        fig.subplots_adjust(top=.79, bottom=.10, hspace=.55, left=.10, right=.97)
        heading = fig.text(.10, .945, '呼吸信号 · 三列传感器原始值', fontsize=17, weight=600)
        message = '仅文件镜像，不占串口 | 显示 %d 行 | %s' % (len(rows), path.parent.name)
        if markers.rows:
            message += ' | marker %d' % len(markers.rows)
        if markers.invalid_rows:
            message += ' | 无法解析的 marker %d' % markers.invalid_rows
        metadata = read_metadata(path, {})
        if metadata.get('synthetic_data'):
            heading.set_text('离线演示 · 呼吸和阀门事件均为模拟')
            heading.set_color('#a12c35')
        if metadata.get('error'):
            message = '采集错误 · ' + str(metadata['error'])
        elif metadata.get('stopped') or metadata.get('state') == 'stopped':
            message += ' | 采集已结束'
        fig.text(.10, .90, message, fontsize=10)
        fig.text(.10, .85, '原始值、单位未标定。横轴为电脑接收时间。CMD 竖线表示主机控阀命令，未验证阀门实际动作。', fontsize=9, color='#555555')
        times = [r[0] for r in rows]
        for index, (ax, color) in enumerate(zip(axes, ['#287bb5', '#db8231', '#43885d'])):
            ax.plot(times, [r[index+1] for r in rows], color=color, linewidth=.8)
            ax.set_ylabel('输入列 %d\n原始值' % (index+1))
            ax.grid(alpha=.2)
        axes[-1].set_xlabel('接收时间 / 秒（与实验会话时钟对齐）')
        bounds = time_bounds(rows, markers.rows, full=True)
        axes[-1].set_xlim(*bounds)
        draw_markers(axes[1], markers.rows, *bounds)
        target.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(str(target), dpi=170)
        print(str(target), flush=True)
    finally:
        plt.close(fig)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--serial', action='store_true', help='Receive only from USB device; never run alongside an experiment')
    source.add_argument('--folder', type=Path, help='Folder containing respiration.csv; does not open serial')
    source.add_argument('--latest', action='store_true', help='Follow latest experiment respiration CSV; does not open serial')
    parser.add_argument('--port')
    parser.add_argument('--seconds', type=float, default=0, help='Auto close after this duration; 0 waits for window close')
    parser.add_argument('--guide', action='store_true', help='35-second sensor check: away 5 s, natural breathing 20 s, away 10 s')
    parser.add_argument('--export', type=Path, help='Export existing CSV to a PNG and exit; never opens serial')
    args = parser.parse_args(argv)
    if args.export and args.serial:
        parser.error('--export requires an existing --folder')
    if args.guide and not args.serial:
        parser.error('--guide requires --serial')
    if not math.isfinite(args.seconds) or args.seconds < 0:
        parser.error('--seconds 应为非负有限数。')
    if args.export:
        return export_plot(args.folder, args.export)

    import observer
    from qt_compat import enable_high_dpi
    enable_high_dpi()
    app = observer.W.QApplication.instance() or observer.W.QApplication(['Respiration'])
    observer.prepare_fonts()
    recorder = device = None
    output = args.folder
    started = time.perf_counter()
    try:
        if args.serial:
            import serial
            from respiration import RespirationRecorder
            port = resolve_port(args.port)
            output = ROOT / '设备检查记录' / ('respiration_live_' + datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
            device = serial.Serial(port=None, baudrate=115200, timeout=0, bytesize=8, parity='N', stopbits=1,
                                   xonxoff=False, rtscts=False, dsrdtr=False, **serial_options())
            device.dtr = False
            device.rts = False
            device.port = port
            device.open()
            recorder = RespirationRecorder(device, output, now=lambda: time.perf_counter()-started,
                                            metadata={'port': port, 'baud': 115200, 'mode': 'receive_only', 'serial_writes': 0})
            recorder.start()
            print('仅接收，不发送阀门命令。关闭窗口释放串口。数据目录：' + str(output), flush=True)
        return show_signals(app, args, output, recorder, started)
    finally:
        try:
            if recorder is not None:
                recorder.stop()
        finally:
            if device is not None:
                device.close()


if __name__ == '__main__':
    main()
