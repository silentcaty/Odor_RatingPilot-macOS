"""Read-only observer for a single experiment session."""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
from pathlib import Path
import time

from qt_compat import C, G, W, enable_high_dpi

from displays import qt_display_keys, qt_screen_index
from respiration_viewer import CsvTail
from dashboard import Dashboard, SubjectWindow, input_label
from monitor_ui import ui_family, INK, MUTED, BLUE, TEAL, RED, AMBER
from scope import SignalWindow
from telemetry import RespirationProgress

END_STATES = {"completed": "实验结束", "aborted": "实验中止", "error": "实验出错"}


def prepare_fonts():
    W.QApplication.setFont(G.QFont(ui_family()))


def timestamp(value):
    stamp = float(value)
    if not math.isfinite(stamp):
        raise ValueError("Invalid session time")
    return stamp


def parse_event(row):
    if row["event"] not in ("phase", "valve", "input", "status"):
        raise ValueError("Unknown event")
    if row["event"] in ("phase", "valve") and not row.get("label"):
        raise ValueError("Missing event label")
    return dict(row, session_s=timestamp(row["session_s"]))


class SessionFeed:
    """Poll append-only CSVs and snapshots. Never hold a snapshot open between ticks."""
    recording = ("", MUTED)

    def __init__(self, folder, snapshot=False):
        self.folder = Path(folder)
        self.progress = RespirationProgress()
        self.events = CsvTail(max_rows=4096, row_parser=parse_event)
        self.events.bind(self.folder / "events.csv")
        self.samples = CsvTail(max_rows=180000, read_chars=-1 if snapshot else 1024 * 1024)
        self.samples.bind(self.folder / "respiration" / "respiration.csv")
        self.live = {}
        self.image = G.QImage()
        self.modified = {}
        self.received = {}
        self.warning = ""

    def _snapshot(self, name):
        path = self.folder / name
        stat = path.stat()
        if self.modified.get(name) == stat.st_mtime_ns:
            return
        if name == "live.json":
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict) or data.get("status") not in ("running", *END_STATES):
                raise ValueError("Invalid session status")
            data["session_s"] = timestamp(data["session_s"])
            self.live = data
        else:
            image = G.QImage.fromData(path.read_bytes())
            if image.isNull():
                return  # The producer may still be writing the frame.
            self.image = image
        self.modified[name] = stat.st_mtime_ns
        # Retain the initial age when loading an old session. Once live, use
        # monotonic elapsed time so a clock sync cannot stall the indicator.
        initial_age = max(0, time.time()-stat.st_mtime) if name not in self.received else 0
        self.received[name] = time.monotonic()-initial_age

    def poll(self, view=True, signal=True):
        self.warning = ""
        for name in (["live.json", "preview.jpg"] if view else ["live.json"]):
            try:
                self._snapshot(name)
            except FileNotFoundError:
                pass
            except (OSError, ValueError, KeyError, TypeError):
                self.warning = "正在重读 " + name
        # Read the full run's count even with no waveform or a frozen scope.
        if self.live and not self.synthetic:
            label, level = self.progress.poll(self.folder)
            self.recording = label, {"ok": TEAL, "wait": AMBER, "error": RED}.get(level, MUTED)
        else:
            self.recording = "", MUTED
        for stream in (self.events, self.samples):
            if stream is self.samples and (not signal or self.synthetic):
                continue
            try:
                stream.poll()
                if stream.invalid_rows:
                    self.warning = f"{stream.path.name} 有 {stream.invalid_rows} 行无法识别"
            except (OSError, ValueError, csv.Error):
                self.warning = "正在重读 " + stream.path.name

    def close(self):
        self.events.close()
        self.samples.close()

    @property
    def synthetic(self):
        return self.live.get("synthetic") is True

    @property
    def current(self):
        return max(self.live.get("session_s", 0),
                   self.events.rows[-1]["session_s"] if self.events.rows else 0,
                   self.samples.rows[-1][0] if self.samples.rows and not self.synthetic else 0)

    def age(self, name):
        return time.monotonic()-self.received.get(name, -math.inf)

    def status(self):
        state = self.live.get("status")
        if state in END_STATES:
            message = self.live.get("error") or "可关闭窗口"
            ok = state == "completed" and not self.live.get("error")
            return END_STATES[state] + " · " + str(message), TEAL if ok else RED
        if not state:
            return "等待会话写入", MUTED
        if self.age("live.json") > 3:
            return "连接中断 · 保留最后记录", RED
        if self.live.get("error"):
            return str(self.live["error"]), RED
        if self.warning:
            return self.warning, AMBER
        return f"运行中  {self.current:.1f} s", TEAL

    def signal_title(self):
        if self.synthetic:
            return "模拟呼吸 · 无真实采集", AMBER
        if not self.samples.rows:
            if self.recording[0]:
                return "暂无波形 · 仅事件时间线", MUTED
            message = "等待呼吸数据" if self.samples.handle else "未采集呼吸"
            return message + " · 仅事件时间线", MUTED
        if self.live.get("status") == "running" and self.current - self.samples.rows[-1][0] > 2:
            return "呼吸数据超过 2 秒未更新", RED
        return "呼吸原始值 · 三路独立缩放", INK

    def signal_rows(self, start, end, width):
        if self.synthetic:
            # An illustrative trace only. Never write synthetic samples to the session.
            points = max(1, int(width))
            for i in range(points + 1):
                t = start + i * (end - start) / points
                if t > self.current:
                    break
                a = 2 * math.pi * t / 4.4 + .22 * math.sin(.47*t) + .06 * math.sin(1.2*t)
                amplitude = .87 + .13*math.cos(.71*t) + .06*math.sin(.27*t)
                yield (t, amplitude*(math.sin(a)+.13*math.sin(2*a-.5))+.06*math.cos(3*a),
                       .82*amplitude*(math.sin(a-.52)+.21*math.sin(2*a-.6))+.1*math.cos(.4*t),
                       .63*amplitude*math.sin(a+.6)+.05*math.sin(4*a)+.014*math.cos(11*a))
        else:
            # Keep a long review buffer, but only scan the requested recent interval.
            visible = []
            for row in reversed(self.samples.rows):
                if row[0] < start:
                    break
                if row[0] <= end:
                    visible.append(row)
            yield from reversed(visible)


class DemoFeed(SessionFeed):
    """A rolling 22-second example for practicing display controls without a session."""
    def __init__(self):
        self.events = CsvTail(max_rows=256)
        self.samples = CsvTail()
        self.live = dict(synthetic=True, session_s=0., status="running")
        self.started = time.monotonic()

    def status(self):
        return f"演示中  {self.current:.1f} s", BLUE

    def poll(self, view=False, signal=True):
        from telemetry import PHASES
        now = 23.75+time.monotonic()-self.started
        self.live["session_s"] = now
        rows = self.events.rows
        rows.clear()
        for index in range(max(0, int(now//22)-7), int(now//22)+1):
            t = 22.*index
            ch = 1 + (index+2)%11
            for dt, key in ((0., "inter_odor_wait"), (10., "white"), (12., "yellow"),
                            (13.50, (12, "close")), (13.5002, (ch, "open")), (14., "green"),
                            (17., (ch, "close")), (17.0002, (12, "open")), (17.02, "odor_ratings")):
                stamp = t+dt
                if stamp > now:
                    break
                row = dict(session_s=stamp, trial=index+1)
                if isinstance(key, tuple):
                    valve, command = key
                    label = f'CH{valve} ' + ("开" if command == "open" else "关")
                    row.update(event="valve", command=command, valve_channel=valve,
                               label=label + (" · 清洁空气" if valve == 12 else ""))
                else:
                    row.update(event="phase", phase=key, label=PHASES[key])
                rows.append(row)
            if index == 0:
                rows.appendleft(dict(event="valve", session_s=0., command="open",
                                     valve_channel=12, label="CH12 开 · 清洁空气"))


def arrange(windows, available):
    """Place windows on the requested screen, including screens left of the primary."""
    width = min(1050, available.width() - 36)
    height = min(680 if len(windows) == 1 else 500, (available.height() - 20) // len(windows) - 48)
    for i, window in enumerate(windows):
        window.resize(width, height)
        window.move(available.left() + 12, available.top() + 8 + i * (height + 48))


def restore_participant_focus(app, participant_pid):
    """Cocoa can activate the observer *process* despite a non-key Qt window."""
    if app.platformName() != "cocoa" or participant_pid != os.getppid():
        return
    import AppKit
    native = AppKit.NSApplication.sharedApplication()
    parent = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(participant_pid)
    if parent is None:
        return
    # Activation may arrive after the event loop starts. Return focus only
    # from this process, once at launch, never from another foreground app.
    deadline = time.monotonic() + 2
    timer = C.QTimer(app)

    def check_focus():
        if time.monotonic() >= deadline or parent.isTerminated():
            timer.stop()
        elif native.isActive():
            timer.stop()
            parent.activateWithOptions_(0)

    timer.timeout.connect(check_focus)
    timer.start(50)


def main(argv=None):
    parser = argparse.ArgumentParser(description="仅通过会话文件监看被试画面、呼吸和事件")
    origin = parser.add_mutually_exclusive_group(required=True)
    origin.add_argument("--folder", type=Path)
    origin.add_argument("--demo", action="store_true", help="独立模拟波形，不读写实验文件")
    parser.add_argument("--screen", type=int, default=0)
    parser.add_argument("--subject-screen", type=int, help="被试屏序号。与主试屏不同时可全屏监看")
    parser.add_argument("--subject-display", default="", help=argparse.SUPPRESS)
    parser.add_argument("--observer-display", default="", help=argparse.SUPPRESS)
    parser.add_argument("--participant-pid", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--combined", action="store_true", help="导出合并监看界面截图")
    parser.add_argument("--view", action="store_true")
    parser.add_argument("--signal", action="store_true")
    parser.add_argument("--snapshot", type=Path, help="离屏导出选中窗口的 PNG 后退出")
    args = parser.parse_args(argv)
    if args.combined and (not args.snapshot or args.demo or args.view != args.signal):
        parser.error("--combined 用于同时导出被试和波形的合并截图。")
    if args.demo:
        if args.view:
            parser.error("独立模拟波形不包含被试画面。")
        args.signal = True
    if args.snapshot:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    enable_high_dpi()
    app = W.QApplication.instance() or W.QApplication(["Observer"])
    prepare_fonts()
    source = DemoFeed() if args.demo else SessionFeed(args.folder, bool(args.snapshot))
    windows = {}
    if args.view or not args.signal:
        windows["subject"] = SubjectWindow(source)
    if args.signal or not args.view:
        windows["signal"] = SignalWindow(source)
    dashboard = None
    try:
        source.poll("subject" in windows, "signal" in windows)
        if len(windows) == 2 and (not args.snapshot or args.combined):
            dashboard = Dashboard(windows["subject"], windows["signal"])
        if args.snapshot:
            args.snapshot.mkdir(parents=True, exist_ok=True)
            targets = {"dashboard": dashboard} if dashboard else windows
            for name, window in targets.items():
                if dashboard:
                    window.dedicated = True
                    window.resize(1440, 900)
                    window.ensurePolished()
                    window.layout().activate()
                    window.split.reset_layout()
                    window.layout_tools()
                else:
                    window.resize(760, 370)
                image = G.QImage(window.size(), G.QImage.Format.Format_RGB32)
                window.render(image)
                if not image.save(str(args.snapshot / (name + ".png"))):
                    raise OSError("监看截图保存失败")
            return 0
        screens = app.screens()
        keys = qt_display_keys(app)
        try:
            args.screen = qt_screen_index(keys, args.screen, args.observer_display)
            if args.subject_screen is not None:
                args.subject_screen = qt_screen_index(keys, args.subject_screen, args.subject_display)
        except ValueError as exc:
            parser.error(str(exc))
        if dashboard:
            dedicated = (args.subject_screen is not None
                         and 0 <= args.subject_screen < len(screens)
                         and args.screen != args.subject_screen)
            dashboard.open_on(screens[args.screen], dedicated)
        else:
            arrange(windows.values(), screens[args.screen].availableGeometry())
            for window in windows.values():
                window.show()

        def refresh():
            shown = [name for name, win in windows.items() if win.isVisible()]
            source.poll("subject" in shown, "signal" in shown)
            for name in shown:
                windows[name].update()

        timer = C.QTimer()
        timer.timeout.connect(refresh)
        timer.start(150)
        restore_participant_focus(app, args.participant_pid)
        return app.exec()
    finally:
        for widget in windows.values():
            widget.close()
        if dashboard is not None:
            dashboard.close()
        source.close()


if __name__ == "__main__":
    raise SystemExit(main())
