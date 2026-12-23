import csv
import importlib.util
import io
from pathlib import Path
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout, redirect_stderr
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT / "app"))
from protocol_fixtures import write_test_protocol

spec = importlib.util.spec_from_file_location("channel_check_entry", ROOT/"app"/"03_逐通道检查.py")
channel_check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(channel_check)


class ChannelCheckEntryTests(unittest.TestCase):
    def test_stop_request_closes_active_channel_and_blank_port_means_auto(self):
        with tempfile.TemporaryDirectory() as folder:
            cfg = write_test_protocol(folder)
            cfg.write_text('{"port":"STALE"}', encoding="utf-8")
            marker = Path(folder)/"stop"
            log = Path(folder)/"test.csv"
            wire = Mock()
            def write(data):
                if data == b"\x01":
                    marker.touch()
                return 1
            wire.write.side_effect = write
            fake = types.SimpleNamespace(Serial=Mock(return_value=wire))
            port = types.SimpleNamespace(vid=0x1A86, pid=0x55D3, device="/dev/cu.AUTO")
            serial_tools = types.SimpleNamespace(list_ports=types.SimpleNamespace(comports=lambda: [port]))
            with patch.dict(sys.modules, {"serial": fake, "serial.tools": serial_tools}), \
                    patch.object(channel_check.time, "sleep"), redirect_stdout(io.StringIO()):
                channel_check.main(["--config", str(cfg), "--log", str(log), "--port=", "--execute",
                                    "--stop-file", str(marker), "--repeats", "2"])
            self.assertEqual(fake.Serial.call_args.args[0], "/dev/cu.AUTO")
            self.assertEqual([call.args[0] for call in wire.write.call_args_list], [b"o", b"\x01", b"\x21"])
            wire.close.assert_called_once()

    def run_entry(self, extra, simulate=False, writes=None):
        with tempfile.TemporaryDirectory() as folder:
            cfg = write_test_protocol(folder)
            log = Path(folder)/"commands.csv"
            wire = Mock()
            wire.write.return_value = 1
            wire.write.side_effect = writes
            serial_module = None if simulate else types.SimpleNamespace(
                Serial=Mock(return_value=wire), SerialTimeoutException=TimeoutError)
            self.output = io.StringIO()
            clock = [0.0]
            def wait(seconds):
                clock[0] += seconds
            with patch.dict(sys.modules,{"serial":serial_module}), \
                    patch.object(channel_check.time,"perf_counter",side_effect=lambda:clock[0]), \
                    patch.object(channel_check.time,"sleep",side_effect=wait), \
                    redirect_stdout(self.output), redirect_stderr(io.StringIO()):
                channel_check.main(["--config",str(cfg),"--log",str(log),"--port","/dev/cu.MOCK_PORT",*extra])
            with log.open(encoding="utf-8-sig") as f:
                return list(csv.DictReader(f)), wire

    def test_explicit_execute_sends_real_mode_bytes_to_mock_serial(self):
        rows,wire = self.run_entry(["--execute"])
        self.assertEqual(len(rows),25)
        self.assertTrue(all(row["executed"]=="True" for row in rows))
        self.assertEqual(sum(row["command_hex"]=="0x6F" for row in rows),1)
        self.assertEqual(wire.write.call_count,25)
        wire.close.assert_called_once()

    def test_default_and_explicit_simulation_never_import_serial(self):
        for flags in ([], ["--simulate"]):
            with self.subTest(flags=flags):
                rows,wire = self.run_entry(flags, simulate=True)
                self.assertEqual(len(rows),25)
                self.assertTrue(all(row["executed"]=="False" for row in rows))
                wire.write.assert_not_called()

    def test_simulation_matches_twelve_physical_channels(self):
        rows, wire = self.run_entry([], simulate=True)
        self.assertEqual(len(rows), 25)
        self.assertEqual([int(row["channel"]) for row in rows[1::2]], list(range(1, 13)))
        self.assertEqual(rows[24]["command_hex"], "0x32")
        self.assertTrue(all(r["status"] == "simulated" and r["bytes_written"] == "0" for r in rows))
        wire.write.assert_not_called()

    def test_last_physical_channel_can_be_simulated(self):
        rows, _ = self.run_entry(["--channel", "12"], simulate=True)
        self.assertEqual([(r["event"], r["channel"]) for r in rows],
                         [("all_close", ""), ("open", "12"), ("close", "12")])

    def test_close_only_defaults_to_simulation_and_never_opens_channels(self):
        rows, wire = self.run_entry(["--close-only"], simulate=True)
        self.assertEqual([(row["event"], row["status"]) for row in rows], [("all_close", "simulated")])
        wire.write.assert_not_called()
        self.assertIn("未连接串口", self.output.getvalue())
        self.assertNotIn("全关检查完成", self.output.getvalue())

    def test_close_only_uses_startup_write_once_even_with_repeats(self):
        rows, wire = self.run_entry(["--execute", "--close-only", "--repeats", "3"])
        self.assertEqual([row["command_hex"] for row in rows], ["0x6F"])
        wire.write.assert_called_once_with(b"\x6f")
        wire.close.assert_called_once()
        self.assertIn("全关检查完成：/dev/cu.MOCK_PORT", self.output.getvalue())
        self.assertIn("写入不代表阀门已关闭", self.output.getvalue())

    def test_close_only_warns_after_recovery(self):
        rows, wire = self.run_entry(["--execute", "--close-only"], writes=[TimeoutError("Write timeout"), 1])
        self.assertEqual([row["status"] for row in rows], ["failed", "written"])
        self.assertEqual([call.args[0] for call in wire.write.call_args_list], [b"\x6f"] * 2)
        wire.close.assert_called_once()
        self.assertIn("全关检查警告：/dev/cu.MOCK_PORT", self.output.getvalue())
        self.assertNotIn("全关检查完成", self.output.getvalue())

    def test_close_only_preserves_repeated_timeouts_and_releases_port(self):
        with tempfile.TemporaryDirectory() as folder:
            cfg = write_test_protocol(folder)
            log = Path(folder) / "commands.csv"
            wire = Mock()
            wire.write.side_effect = [TimeoutError("first"), TimeoutError("second"), TimeoutError("shutdown")]
            fake = types.SimpleNamespace(Serial=Mock(return_value=wire), SerialTimeoutException=TimeoutError)
            output = io.StringIO()
            with patch.dict(sys.modules, {"serial": fake}), patch.object(channel_check.time, "sleep"), \
                    redirect_stdout(output), redirect_stderr(io.StringIO()), self.assertRaisesRegex(TimeoutError, "second"):
                channel_check.main(["--config", str(cfg), "--log", str(log), "--port", "/dev/cu.MOCK_PORT",
                                    "--close-only", "--execute"])
            wire.close.assert_called_once()
            self.assertEqual([call.args[0] for call in wire.write.call_args_list], [b"\x6f"] * 3)
            with log.open(encoding="utf-8-sig") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual([row["status"] for row in rows], ["failed"] * 3)
            self.assertEqual([row["error"] for row in rows], ["first", "second", "shutdown"])
            self.assertNotIn("全关检查完成", output.getvalue())
            self.assertNotIn("全关检查警告", output.getvalue())

    def test_unsupported_requests_stop_before_opening_port_or_creating_log(self):
        for flags in (["--execute", "--channel", "13"], ["--execute", "--channel", "20"],
                      ["--execute", "--close-only", "--channel", "12"],
                      ["--channel", "13"], ["--channel", "0"], ["--channel", "20"], ["--exec"]):
            with self.subTest(flags=flags), tempfile.TemporaryDirectory() as folder:
                cfg = write_test_protocol(folder)
                log = Path(folder) / "commands.csv"
                with patch.object(channel_check, "ValveController") as controller, \
                        redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stopped:
                    channel_check.main(["--config", str(cfg), "--log", str(log), *flags])
                self.assertEqual(stopped.exception.code, 2)
                controller.assert_not_called()
                self.assertFalse(log.exists())

    def test_execute_flag_remains_compatible(self):
        rows,wire = self.run_entry(["--execute","--channel","10"])
        self.assertEqual([row["command_hex"] for row in rows],["0x6F","0x10","0x30"])
        self.assertEqual(wire.write.call_count,3)

    def test_repeating_one_channel_does_not_repeat_global_close(self):
        rows,wire=self.run_entry(["--execute","--channel","5","--repeats","3"])
        self.assertEqual([r["command_hex"] for r in rows],["0x6F","0x05","0x25","0x05","0x25","0x05","0x25"])
        self.assertEqual(wire.flush.call_count,7)

    def test_conflicting_modes_stop_before_connecting(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            channel_check.main(["--execute","--simulate"])

    def test_default_log_directory_is_created_on_first_run(self):
        with tempfile.TemporaryDirectory() as folder:
            config = write_test_protocol(folder)
            with patch.object(channel_check,"ROOT",Path(folder)), \
                    patch.dict(sys.modules,{"serial":None}), redirect_stdout(io.StringIO()):
                channel_check.main(["--config",str(config),"--simulate"])
            logs=list((Path(folder)/"设备检查记录").glob("*.csv"))
            self.assertEqual(len(logs),1)
            with logs[0].open(encoding="utf-8-sig") as f:
                rows=list(csv.DictReader(f))
            self.assertEqual(len(rows),25)
            self.assertEqual(rows[-1]["command_hex"],"0x32")

    def test_invalid_log_location_stops_before_creating_controller(self):
        with tempfile.TemporaryDirectory() as folder:
            config=write_test_protocol(folder)
            blocked=Path(folder)/"not_a_directory"
            blocked.write_text("occupied")
            with patch.object(channel_check,"ValveController") as controller, \
                    self.assertRaises(OSError):
                channel_check.main(["--config",str(config),"--log",str(blocked/"log.csv")])
            controller.assert_not_called()

    def test_existing_log_is_preserved_before_connecting(self):
        with tempfile.TemporaryDirectory() as folder:
            config = write_test_protocol(folder)
            log = Path(folder) / "commands.csv"
            log.write_bytes(b"previous check")
            with patch.object(channel_check, "ValveController") as controller, self.assertRaises(FileExistsError):
                channel_check.main(["--execute", "--config", str(config), "--log", str(log)])
            controller.assert_not_called()
            self.assertEqual(log.read_bytes(), b"previous check")

    def test_each_command_is_logged_before_the_next_write(self):
        with tempfile.TemporaryDirectory() as folder:
            config=write_test_protocol(folder)
            log=Path(folder)/"nested"/"commands.csv"
            wire=Mock()
            def write(data):
                with log.open(encoding="utf-8-sig") as f:
                    rows=list(csv.DictReader(f))
                self.assertEqual(len(rows),wire.write.call_count-1)
                return 1
            wire.write.side_effect=write
            fake=types.SimpleNamespace(Serial=Mock(return_value=wire))
            clock=[0.0]
            def wait(seconds):clock[0]+=seconds
            with patch.dict(sys.modules,{"serial":fake}), \
                    patch.object(channel_check.time,"perf_counter",side_effect=lambda:clock[0]), \
                    patch.object(channel_check.time,"sleep",side_effect=wait), redirect_stdout(io.StringIO()):
                channel_check.main(["--execute","--config",str(config),"--log",str(log),"--port","/dev/cu.MOCK_PORT"])
            self.assertEqual(wire.write.call_count,25)
            with log.open(encoding="utf-8-sig") as f:rows=list(csv.DictReader(f))
            self.assertTrue(all(r["bytes_written"]=="1" and r["flush_completed"]=="True" for r in rows))
            self.assertTrue(all(r["serial_port"]=="/dev/cu.MOCK_PORT" for r in rows))

    def test_serial_error_is_not_hidden_by_log_saving(self):
        with tempfile.TemporaryDirectory() as folder:
            config=write_test_protocol(folder)
            log=Path(folder)/"new_directory"/"commands.csv"
            wire=Mock()
            wire.write.side_effect=[1,OSError("bad wire"),1]
            fake=types.SimpleNamespace(Serial=Mock(return_value=wire))
            clock=[0.0]
            def wait(seconds):clock[0]+=seconds
            with patch.dict(sys.modules,{"serial":fake}), \
                    patch.object(channel_check.time,"perf_counter",side_effect=lambda:clock[0]), \
                    patch.object(channel_check.time,"sleep",side_effect=wait), \
                    redirect_stdout(io.StringIO()), self.assertRaisesRegex(OSError,"bad wire"):
                channel_check.main(["--execute","--config",str(config),"--log",str(log),"--port","/dev/cu.MOCK_PORT"])
            with log.open(encoding="utf-8-sig") as f:rows=list(csv.DictReader(f))
            self.assertEqual([r["status"] for r in rows],["written","failed","written"])
            self.assertIn("bad wire",rows[1]["error"])


if __name__ == "__main__":
    unittest.main()
