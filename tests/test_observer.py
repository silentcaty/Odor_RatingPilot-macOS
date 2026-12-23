"""Read-only observer tests using offscreen Qt and synthetic session files."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
try:
    import observer
    from observer import C, G, W, SessionFeed
except ImportError as exc:
    if not str(exc.name).startswith("PyQt6"):
        raise
    observer = None


@unittest.skipIf(observer is None, "Requires PyQt6 offscreen")
class ObserverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = W.QApplication.instance() or W.QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "测试 会话"
        self.feed = SessionFeed(self.folder)
        self.addCleanup(self.feed.close)

    def test_cocoa_startup_returns_focus_only_from_live_observer_to_its_parent(self):
        app, kit = Mock(), Mock()
        app.platformName.return_value = "cocoa"
        native = kit.NSApplication.sharedApplication.return_value
        parent = kit.NSRunningApplication.runningApplicationWithProcessIdentifier_.return_value
        parent.isTerminated.return_value = False
        with patch.dict(sys.modules, AppKit=kit), patch.object(C, "QTimer") as factory:
            observer.restore_participant_focus(app, None)
            observer.restore_participant_focus(app, os.getppid() + 1)
            factory.assert_not_called()
            observer.restore_participant_focus(app, os.getppid())
            timer = factory.return_value
            check = timer.timeout.connect.call_args.args[0]
            native.isActive.return_value = False
            check()
            parent.activateWithOptions_.assert_not_called()
            native.isActive.return_value = True
            check()
            timer.stop.assert_called_once()
            parent.activateWithOptions_.assert_called_once_with(0)
            with patch.object(observer.time, "monotonic", return_value=float("inf")):
                check()
            parent.activateWithOptions_.assert_called_once()

    def session(self, synthetic=False):
        self.folder.mkdir()
        (self.folder / "live.json").write_text(json.dumps(dict(
            status="running", synthetic=synthetic, session_s=8.9, total=12, error="")), encoding="utf-8")
        (self.folder / "events.csv").write_text(
            "event_index,session_s,event,phase,label,trial,channel,odor_id,key,value\n"
            "0,0.51,phase,white,白色十字,1,3,M3,,\n"
            "1,2.51,phase,yellow,黄色准备,1,3,M3,,\n"
            "2,4.01,valve,yellow,CH12 关,1,3,M3,,\n"
            "3,4.0101,valve,yellow,CH3 开,1,3,M3,,\n"
            "4,4.51,phase,green,绿色吸气,1,3,M3,,\n"
            "5,7.51,phase,odor_ratings,气味四维评分,1,3,M3,,\n"
            "6,8.01,input,odor_ratings,选择强度,1,3,M3,鼠标,4\n"
            "7,8.21,input,odor_ratings,按键提交,1,3,M3,enter,\n", encoding="utf-8-sig")
        image = G.QImage(320, 200, G.QImage.Format.Format_RGB32)
        image.fill(G.QColor("#00ff00"))
        self.assertTrue(image.save(str(self.folder / "preview.jpg")))

    def test_start_early_then_read_inputs_and_keep_last_complete_frame(self):
        self.feed.poll()
        self.assertFalse(self.folder.exists())
        self.assertIn("等待", self.feed.status()[0])
        self.session()
        self.feed.poll()
        self.assertEqual(self.feed.current, 8.9)
        self.assertEqual(self.feed.image.width(), 320)
        self.assertEqual("强度 4（中等）", observer.input_label(self.feed.events.rows[-2]))
        self.assertIn("enter", observer.input_label(self.feed.events.rows[-1]))
        self.assertIn("仅事件时间线", self.feed.signal_title()[0])
        self.assertEqual(list(self.feed.signal_rows(0, 9, 100)), [])
        (self.folder / "preview.jpg").write_bytes(b"partial")
        with (self.folder / "events.csv").open("a", encoding="utf-8") as f:
            f.write("8,9.01,input,odor_ratings,选择熟悉度,1,3,M3,鼠标,")
        self.feed.poll()
        self.assertEqual(self.feed.image.width(), 320)
        self.assertEqual(len(self.feed.events.rows), 8)
        with (self.folder / "events.csv").open("a", encoding="utf-8") as f:
            f.write("5\n")
        self.feed.poll()
        self.assertEqual(len(self.feed.events.rows), 9)
        self.assertEqual(self.feed.current, 9.01)

    def test_stale_heartbeat_recovery_and_session_end(self):
        self.session()
        live = self.folder / "live.json"
        old = time.time() - 10
        os.utime(live, (old, old))
        self.feed.poll()
        self.assertIn("中断", self.feed.status()[0])
        live.write_text('{"status":', encoding="utf-8")
        self.feed.poll()
        self.assertEqual(self.feed.live["status"], "running")
        live.write_text('{"status":"completed","session_s":19}', encoding="utf-8")
        self.feed.poll()
        self.assertIn("实验结束", self.feed.status()[0])
        self.assertEqual(self.feed.current, 19)

    def test_signal_follows_original_receive_times_and_warns_if_stale(self):
        self.session()
        folder = self.folder / "respiration"
        folder.mkdir()
        path = folder / "respiration.csv"
        path.write_text("session_s,ch1,ch2,ch3\n1.0,-.2,.3,12000\n1.0,0,2,12001\n", encoding="utf-8-sig")
        self.feed.poll(view=False)
        self.assertTrue(self.feed.image.isNull())
        self.assertIn("未更新", self.feed.signal_title()[0])
        with path.open("a", encoding="utf-8") as f:
            f.write("8.88,.2,.6,11998\n8.88,.2,1,11999\n")
        self.feed.poll(view=False)
        self.assertIn("原始值", self.feed.signal_title()[0])
        self.assertEqual(list(self.feed.signal_rows(5, 9, 100)), [(8.88, .2, .6, 11998), (8.88, .2, 1, 11999)])
        self.assertEqual(sum(r["event"] == "valve" for r in self.feed.events.rows), 2)
        self.render(["signal"], ["--signal"])

    def test_synthetic_signal_labeled_and_never_written_to_session(self):
        self.session(synthetic=True)
        with patch.object(self.feed.progress, "poll") as progress:
            self.feed.poll()
            progress.assert_not_called()
        self.assertFalse(self.feed.recording[0])
        self.assertIn("模拟", self.feed.signal_title()[0])
        rows = list(self.feed.signal_rows(0, 9, 400))
        self.assertTrue(rows)
        self.assertLessEqual(rows[-1][0], self.feed.current)
        self.assertIsNone(self.feed.samples.handle)
        self.render(["subject", "signal"], ["--view", "--signal"])
        self.assertFalse((self.folder / "respiration").exists())

    def test_live_recording_count_in_subject_view_and_frozen_scope(self):
        import dashboard
        import scope
        self.session()
        folder = self.folder / "respiration"
        folder.mkdir()
        status = folder / "respiration.json"
        status.write_text('{"state":"running","valid_samples":234567}', encoding="utf-8")
        self.feed.poll(signal=False)
        self.assertIsNone(self.feed.samples.handle)
        self.assertEqual(self.feed.recording, ("采集中 · 234,567 点", observer.TEAL))
        subject = observer.SubjectWindow(self.feed)
        self.addCleanup(subject.deleteLater)
        with patch.object(dashboard, "text", wraps=dashboard.text) as draw:
            subject.grab()
            self.assertIn("呼吸采集中 · 234,567 点", [call.args[5] for call in draw.call_args_list])

        signal = observer.SignalWindow(self.feed)
        self.addCleanup(signal.deleteLater)
        signal.pause.click()
        frozen = signal.frozen
        self.assertIsNotNone(frozen)
        status.write_text('{"state":"stopped","valid_samples":234590}', encoding="utf-8")
        self.feed.poll(view=False)
        with patch.object(scope, "text", wraps=scope.text) as draw:
            signal.grab()
            self.assertIn("已停止 · 234,590 点", [call.args[5] for call in draw.call_args_list])
        self.assertIs(signal.frozen, frozen)

    def test_combined_dashboard_shows_no_samples_warning_once(self):
        import dashboard
        import scope
        self.session()
        folder = self.folder / "respiration"
        folder.mkdir()
        (folder / "respiration.json").write_text('{"state":"stopped","valid_samples":0}', encoding="utf-8")
        self.feed.poll()
        self.assertEqual(self.feed.recording, ("无有效信号 · 0 点", observer.RED))
        self.assertIn("仅事件时间线", self.feed.signal_title()[0])
        panel = observer.Dashboard(observer.SubjectWindow(self.feed), observer.SignalWindow(self.feed))
        self.addCleanup(panel.deleteLater)
        with patch.object(dashboard, "text", wraps=dashboard.text) as subject, \
                patch.object(scope, "text", wraps=scope.text) as signal:
            panel.grab()
            self.assertFalse(any("无有效信号" in str(call.args[5]) for call in subject.call_args_list))
            self.assertIn("无有效信号 · 0 点", [call.args[5] for call in signal.call_args_list])

    def test_actual_timeline_producer_writes_events_once_and_preserves_original_times(self):
        from telemetry import Timeline
        self.folder.mkdir()
        timeline = Timeline(self.folder, lambda: 8.8, "B", 10, True, monitor=True)
        try:
            timeline.trial({"trial": 2, "channel": 1})
            timeline.phase("white", .5)
            timeline.phase("yellow", 2.5)
            timeline.valve(dict(channel=12, event="close", command_before_s=4, status="simulated"))
            timeline.valve(dict(channel=1, event="open", command_before_s=4.0001, status="simulated"))
            timeline.phase("green", 4.5)
            timeline.phase("odor_ratings", 7.5)
            timeline.action("按键确认", "space")
        finally:
            timeline.finish("completed")
        self.feed.poll()
        self.feed.poll()
        self.assertEqual(self.feed.live["status"], "completed")
        self.assertEqual(len(self.feed.events.rows), 8)
        self.assertEqual([r["session_s"] for r in self.feed.events.rows if r["event"] == "valve"], [4, 4.0001])
        self.assertIn("space", observer.input_label(self.feed.events.rows[-2]))
        self.render(["signal"], ["--signal"])

    def test_no_focus_and_position_on_secondary_screen(self):
        windows = [observer.SubjectWindow(self.feed), observer.SignalWindow(self.feed)]
        area = C.QRect(-1280, 0, 1280, 680)
        observer.arrange(windows, area)
        for window in windows:
            self.addCleanup(window.deleteLater)
            self.assertTrue(window.windowFlags() & C.Qt.WindowType.WindowDoesNotAcceptFocus)
            self.assertTrue(window.testAttribute(C.Qt.WidgetAttribute.WA_ShowWithoutActivating))
            self.assertEqual(window.focusPolicy(), C.Qt.FocusPolicy.NoFocus)
            self.assertTrue(area.contains(window.geometry()))
        self.assertFalse(windows[0].geometry().intersects(windows[1].geometry()))

    def test_no_session_snapshot_does_not_create_or_scan_for_sessions(self):
        self.render(["subject", "signal"], [])
        self.assertFalse(self.folder.exists())

    def render(self, names, flags):
        out = self.folder.parent / "效果图"
        before = {p: p.read_bytes() for p in self.folder.rglob("*") if p.is_file()}
        with patch.dict(sys.modules, {"serial": None}), patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            result = observer.main(["--folder", str(self.folder), "--snapshot", str(out), *flags])
        self.assertEqual(result, 0)
        self.assertEqual(before, {p: p.read_bytes() for p in self.folder.rglob("*") if p.is_file()})
        self.assertEqual(sorted(p.stem for p in out.glob("*.png")), sorted(names))
        for name in names:
            image = G.QImage(str(out / (name + ".png")))
            self.assertEqual(image.size(), C.QSize(760, 370))
            if name == "subject" and self.folder.exists():
                self.assertGreater(image.pixelColor(240, 190).green(), 240)
