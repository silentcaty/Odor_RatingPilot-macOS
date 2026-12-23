"""Viewer consumes appended files without opening a hardware connection."""
import io
import json
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from respiration_viewer import CsvTail
import respiration_viewer as viewer

try:
    import observer
except ImportError as exc:
    if not str(exc.name).startswith("PyQt6"):
        raise
    observer = None


class CsvTailTests(unittest.TestCase):
    def test_live_cache_is_bounded_and_export_can_retain_entire_recording(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'respiration.csv'
            path.write_text('session_s,ch1,ch2,ch3\n0,1,2,3\n1,2,3,4\n2,3,4,5\n', encoding='utf-8')
            with closing(CsvTail(max_rows=2)) as live, closing(CsvTail(max_rows=None)) as export:
                live.bind(path)
                export.bind(path)
                live.poll()
                export.poll()
                self.assertEqual(len(live.rows), 2)
                self.assertEqual(len(export.rows), 3)
                self.assertEqual(export.rows[0][0], 0)

    def test_partial_rows_wait_for_newline_and_are_not_duplicated(self):
        with tempfile.TemporaryDirectory() as folder, closing(CsvTail()) as tail:
            path = Path(folder) / 'respiration.csv'
            path.write_text('session_s,ch1,ch2,ch3\n1,2,3,', encoding='utf-8-sig')
            tail.bind(path)
            tail.poll()
            self.assertEqual(list(tail.rows), [])
            with path.open('a', encoding='utf-8') as stream:
                stream.write('4\n2,3,4,5\n')
            tail.poll()
            tail.poll()
            self.assertEqual(list(tail.rows), [(1, 2, 3, 4), (2, 3, 4, 5)])

    def test_wait_for_file_and_rebind_clears_old_session(self):
        with tempfile.TemporaryDirectory() as folder, closing(CsvTail()) as tail:
            path = Path(folder) / 'first.csv'
            tail.bind(path)
            tail.poll()
            path.write_text('session_s,ch1,ch2,ch3\n1,2,3,4\n', encoding='utf-8')
            tail.poll()
            self.assertEqual(len(tail.rows), 1)
            other = Path(folder) / 'second.csv'
            other.write_text('session_s,ch1,ch2,ch3\n10,20,30,40\n', encoding='utf-8')
            tail.bind(other)
            tail.poll()
            self.assertEqual(list(tail.rows), [(10, 20, 30, 40)])

    def test_recorder_column_order_and_invalid_rows(self):
        with tempfile.TemporaryDirectory() as folder, closing(CsvTail()) as tail:
            path = Path(folder) / 'respiration.csv'
            path.write_text('sample_index,host_iso,host_perf_counter_s,session_s,ch1,ch2,ch3\n'
                            '0,stamp,20.0,1.5,-4.1,-2.9,26000\r\n'
                            'broken\r\n'
                            '1,stamp,21.0,oops,1,2,3\r\n', encoding='utf-8')
            tail.bind(path)
            tail.poll()
            self.assertEqual(list(tail.rows), [(1.5, -4.1, -2.9, 26000)])


class ViewerOptionsTests(unittest.TestCase):
    def test_export_uses_no_interactive_or_serial_dependencies(self):
        with patch.dict(sys.modules, {"serial": None, "observer": None}), patch.object(viewer, "export_plot") as export:
            viewer.main(["--folder", "示例", "--export", "图.png"])
        export.assert_called_once_with(Path("示例"), Path("图.png"))

    def test_invalid_modes_are_rejected_before_startup(self):
        for args in (["--serial", "--export", "x.png"], ["--guide"], ["--latest", "--serial"],
                     ["--serial", "--seconds", "nan"]):
            with self.subTest(args=args), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                viewer.main(args)


@unittest.skipIf(observer is None, "Requires the observer Qt library")
class SignalViewerTests(unittest.TestCase):
    """Use the actual feed but replace every window, timer and device."""
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.app, self.timer = Mock(), Mock()
        self.windows = []
        self.now = 0

        def window(source):
            widget = Mock(source=source)
            self.windows.append(widget)
            return widget

        widgets, core = Mock(), Mock()
        widgets.QApplication.instance.return_value = self.app
        core.QTimer.return_value = self.timer
        clock = Mock(perf_counter=lambda: self.now, time=viewer.time.time)
        for change in (patch.multiple(observer, W=widgets, C=core, SignalWindow=window,
                                      prepare_fonts=Mock(), arrange=Mock()),
                       patch.multiple(viewer, ROOT=self.root, time=clock)):
            change.start()
            self.addCleanup(change.stop)

    def capture(self, name):
        folder = self.root / "data" / name / "respiration"
        folder.mkdir(parents=True)
        path = folder / "respiration.csv"
        path.write_text("session_s,ch1,ch2,ch3\n1.25,17,18,19\n", encoding="utf-8-sig")
        return path

    def tick(self, now):
        self.now = now
        self.timer.timeout.connect.call_args.args[0]()

    def test_mirror_prefers_events_and_can_upgrade_an_older_marker_stream(self):
        path = self.capture("A")
        session = path.parent.parent
        self.assertEqual(viewer.signal_path(session), path)
        self.assertEqual(viewer.signal_path(path.parent), path)
        (path.parent / "markers.csv").write_text(
            "session_s,event,channel,status\n1.28,close,3,failed\n", encoding="utf-8")
        path.with_suffix(".json").write_text('{"synthetic_data":true}', encoding="utf-8")
        with closing(viewer.SignalSource(path)) as source:
            source.poll()
            self.assertIn("模拟", source.signal_title()[0])
            self.assertEqual(list(source.signal_rows(0, 2, 800)), [(1.25, 17, 18, 19)])
            self.assertIn("写入失败", source.events.rows[0]["label"])
            self.assertEqual(source.events.rows[0]["event"], "valve")
            (session / "events.csv").write_text(
                "session_s,event,label\n1.5,phase,黄色准备\n1.8,valve,CH1 开\n", encoding="utf-8")
            (session / "live.json").write_text('{"status":"running","session_s":2,"total":5}', encoding="utf-8")
            source.poll()
            source.poll()
            self.assertEqual([r["label"] for r in source.events.rows], ["黄色准备", "CH1 开"])
            self.assertEqual(source.current, 2)
            self.assertEqual(source.live["total"], 5)
            self.assertTrue(source.feed.image.isNull())

    def test_follow_latest_recreates_window_clears_stale_values_and_closes(self):
        def interact():
            self.assertIn("等待", self.windows[0].source.signal_title()[0])
            first = self.capture("第一批")
            first.with_suffix(".json").write_text('{"error":"old error"}', encoding="utf-8")
            self.tick(2.1)
            self.assertIn("old error", self.windows[-1].source.status()[0])
            second = self.capture("第二批")
            second.write_text("session_s,ch1,ch2,ch3\n0,1,2,3\n", encoding="utf-8")
            with patch.object(viewer, "latest_signal", return_value=second):
                self.tick(4.2)
                self.tick(4.3)
            self.assertEqual(len(self.windows), 3)
            self.assertIsNone(self.windows[1].source.samples.handle)
            self.assertEqual(list(self.windows[-1].source.samples.rows), [(0, 1, 2, 3)])
            self.assertNotIn("old error", self.windows[-1].source.status()[0])
            self.tick(5.1)
            self.timer.stop.assert_called()
            self.windows[-1].close.assert_called()

        self.app.exec.side_effect = interact
        with patch.dict(sys.modules, {"serial": None}):
            viewer.main(["--latest", "--seconds", "5"])
        self.assertTrue(all(win.source.samples.handle is None for win in self.windows))

    def test_guided_receive_only_preserves_dtr_rts_steps_and_cleanup(self):
        wire, recorder = Mock(), Mock()
        serial = types.SimpleNamespace(Serial=Mock(return_value=wire))
        tools = types.SimpleNamespace(list_ports=Mock(comports=lambda: []))
        recorder.status.return_value = {"state": "running"}

        def factory(device, folder, **kwargs):
            self.assertIs(device, wire)
            folder.mkdir(parents=True)
            (folder / "respiration.csv").write_text(
                "session_s,ch1,ch2,ch3\n0.2,5,6,7\n", encoding="utf-8")
            return recorder

        def interact():
            source = self.windows[-1].source
            self.assertEqual(list(source.signal_rows(0, 1, 300)), [(0.2, 5, 6, 7)])
            for second, text, left in ((0, "移离", 5), (5, "自然呼吸", 20), (25, "移离", 10)):
                self.tick(second)
                self.assertIn(text, source.status()[0])
                self.assertEqual(source.signal_title()[0], f"剩余 {left} 秒")
            self.tick(35)
            self.windows[-1].close.assert_called()

        self.app.exec.side_effect = interact
        with patch.dict(sys.modules, {"serial": serial, "serial.tools": tools}), \
                patch("respiration.RespirationRecorder", side_effect=factory), redirect_stdout(io.StringIO()):
            viewer.main(["--serial", "--port", "/dev/tty.MOCK", "--guide"])
        self.assertTrue(serial.Serial.call_args.kwargs["exclusive"])
        self.assertEqual(wire.port, "/dev/cu.MOCK")
        self.assertFalse(wire.dtr or wire.rts)
        wire.write.assert_not_called()
        wire.close.assert_called_once()
        recorder.start.assert_called_once()
        recorder.stop.assert_called_once()
        steps = next(self.root.rglob("guided_steps.json"))
        self.assertEqual([s["off_s"] for s in json.loads(steps.read_text())["steps"]], [5, 25, 35])

    def test_timer_error_still_releases_receive_only_port(self):
        wire, recorder = Mock(), Mock()
        serial = types.SimpleNamespace(Serial=Mock(return_value=wire))
        tools = types.SimpleNamespace(list_ports=Mock(comports=lambda: []))
        recorder.status.side_effect = [{"state": "running"}, OSError("read failed")]
        self.app.exec.side_effect = lambda: self.tick(.1)
        with patch.dict(sys.modules, {"serial": serial, "serial.tools": tools}), \
                patch("respiration.RespirationRecorder", return_value=recorder), redirect_stdout(io.StringIO()), \
                self.assertRaisesRegex(OSError, "read failed"):
            viewer.main(["--serial", "--port", "/dev/cu.MOCK"])
        self.app.quit.assert_called_once()
        wire.write.assert_not_called()
        recorder.stop.assert_called_once()
        wire.close.assert_called_once()
