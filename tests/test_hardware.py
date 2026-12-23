import io
import sys
from contextlib import redirect_stderr
from pathlib import Path
import types
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1] / "app"))
from hardware import ValveController
from presentation import present_odor
from protocol import CLOSE_COMMANDS, OPEN_COMMANDS, load_protocol
from protocol_fixtures import write_test_protocol
from test_protocol import FakeUI
import tempfile


class HardwareCommandTests(unittest.TestCase):
    def controller(self):
        clock = FakeUI()
        serial_device = Mock()
        serial_device.write.return_value = 1
        controller = ValveController(True,"/dev/cu.MOCK_PORT",clock.now,
                                      lambda seconds: clock.hold_until(clock.now()+seconds))
        fake_serial = types.SimpleNamespace(Serial=Mock(return_value=serial_device))
        with patch.dict(sys.modules,{"serial":fake_serial}):
            controller.connect()
        self.addCleanup(controller.shutdown)
        return controller, serial_device, clock

    def sent(self, wire):
        return [call.args[0] for call in wire.write.call_args_list]

    def test_configuration_failure_reports_port_and_preserves_original_error(self):
        original = OSError("Could not configure port: "
                           "(22, 'Invalid argument')")
        factory = Mock(side_effect=original)
        device = ValveController(True, "/dev/cu.usbmodem7101")
        with patch.dict(sys.modules, {"serial": types.SimpleNamespace(Serial=factory)}), \
                self.assertRaises(ConnectionError) as caught:
            device.connect()
        self.assertIs(caught.exception.__cause__, original)
        self.assertIn("/dev/cu.usbmodem7101", str(caught.exception))
        self.assertIn("设置串口参数时失败", str(caught.exception))
        self.assertIn("尚未发送阀门指令", str(caught.exception))
        self.assertEqual(device.events, [])
        self.assertIsNone(device.device)
        self.assertFalse(device._connected)
        self.assertFalse(device.state_known)
        factory.assert_called_once_with("/dev/cu.usbmodem7101", 115200, bytesize=8, parity="N", stopbits=1,
                                        timeout=0, write_timeout=0.1, exclusive=True,
                                        xonxoff=False, rtscts=False, dsrdtr=False)

    def test_port_open_failure_gives_occupancy_hint_without_retry(self):
        original = PermissionError("could not open port '/dev/cu.usbmodem3101': Resource busy")
        factory = Mock(side_effect=original)
        device = ValveController(True, "/dev/cu.usbmodem3101")
        with patch.dict(sys.modules, {"serial": types.SimpleNamespace(Serial=factory)}), \
                self.assertRaises(ConnectionError) as caught:
            device.connect()
        self.assertIs(caught.exception.__cause__, original)
        self.assertIn("占用", str(caught.exception))
        self.assertEqual(factory.call_count, 1)
        self.assertEqual(device.events, [])

    def test_initialization_failure_survives_failed_cleanup(self):
        original, recovery = OSError("initial all-close failed"), OSError("recovery failed")
        wire = Mock()
        wire.write.side_effect = [original, recovery]
        wire.close.side_effect = OSError("release failed")
        clock = FakeUI()
        device = ValveController(True, "/dev/cu.MOCK_PORT", clock.now,
                                 lambda seconds: clock.hold_until(clock.now()+seconds))
        with patch.dict(sys.modules, {"serial": types.SimpleNamespace(Serial=Mock(return_value=wire))}), \
                redirect_stderr(io.StringIO()) as errors, self.assertRaises(OSError) as caught:
            device.connect()
        self.assertIs(caught.exception, original)
        self.assertIn("recovery failed", device.shutdown_error)
        self.assertIn("release failed", errors.getvalue())
        self.assertIsNone(device.device)
        self.assertFalse(device.state_known)
        self.assertFalse(device._connected)
        wire.close.assert_called_once()
        device.shutdown()
        self.assertEqual(wire.write.call_count, 2)

    def test_shutdown_release_failure_cannot_leave_controller_ready_to_send(self):
        device, wire, _ = self.controller()
        wire.close.side_effect = OSError("release failed")
        with self.assertRaisesRegex(OSError, "release failed"):
            device.shutdown()
        self.assertIsNone(device.device)
        self.assertFalse(device.state_known)
        self.assertFalse(device._connected)
        self.assertIsNone(device.last_close)
        with self.assertRaisesRegex(RuntimeError, "状态未知"):
            device.open_channel(1)
        device.shutdown()
        self.assertEqual(self.sent(wire), [b"\x6f"])

    def test_shutdown_preserves_valve_error_when_release_also_fails(self):
        device, wire, _ = self.controller()
        device.open_channel(1)
        recovery = OSError("all-close failed")
        wire.write.side_effect = [OSError("channel close failed"), recovery]
        wire.close.side_effect = OSError("release failed")
        with redirect_stderr(io.StringIO()) as errors, self.assertRaises(OSError) as caught:
            device.shutdown()
        self.assertIs(caught.exception, recovery)
        self.assertIn("release failed", errors.getvalue())
        self.assertEqual(self.sent(wire), [b"\x6f", b"\x01", b"\x21", b"\x6f"])
        wire.close.assert_called_once()
        self.assertFalse(device.state_known)

    def test_all_twelve_wire_bytes_only_one_startup_allclose(self):
        device, wire, _ = self.controller()
        device.connect()  # Re-entering the connection must not send another reset.
        device.select_air(None)
        expected = [b"\x6f"]
        for channel in range(1,13):
            device.open_channel(channel)
            device.close_channel(channel)
            device.select_air(None)
            expected.extend([bytes([OPEN_COMMANDS[channel]]),bytes([CLOSE_COMMANDS[channel]])])
        device.close_active()
        device.shutdown()
        device.shutdown()
        self.assertEqual(self.sent(wire),expected)
        self.assertEqual(len(expected),25)
        self.assertEqual(self.sent(wire).count(b"\x6f"),1)
        self.assertEqual(wire.flush.call_count,25)
        wire.close.assert_called_once()

    def test_known_closed_state_skips_redundant_close_requests(self):
        device, wire, _ = self.controller()
        device.close_all()
        device.close_channel(1)
        device.close_active()
        device.select_air(None)
        device.shutdown()
        self.assertEqual(self.sent(wire),[b"\x6f"])

    def test_abort_with_known_open_channel_closes_only_that_channel(self):
        device, wire, _ = self.controller()
        device.open_channel(10)
        device.shutdown()
        self.assertEqual(self.sent(wire),[b"\x6f",b"\x10",b"\x30"])

    def test_failed_open_uses_one_recovery_allclose(self):
        device, wire, _ = self.controller()
        wire.write.side_effect = [0,1]
        with self.assertRaises(IOError):
            device.open_channel(4)
        self.assertFalse(device.state_known)
        device.shutdown()
        device.shutdown()
        self.assertEqual(self.sent(wire),[b"\x6f",b"\x04",b"\x6f"])

    def test_failed_channel_close_during_shutdown_recovers_once(self):
        device, wire, _ = self.controller()
        device.open_channel(12)
        wire.write.side_effect = [0,1]
        device.shutdown()
        device.shutdown()
        self.assertEqual(self.sent(wire),[b"\x6f",b"\x12",b"\x32",b"\x6f"])

    def test_switch_enforces_twenty_ms_after_targeted_close(self):
        device, _, _ = self.controller()
        device.open_channel(1)
        closed = device.close_channel(1)
        opened = device.open_channel(2)
        self.assertGreaterEqual(opened["command_before_s"]-closed["command_after_s"],.020-1e-9)

    def test_even_open_to_close_has_twenty_ms_command_spacing(self):
        device,wire,_=self.controller()
        opened=device.open_channel(1)
        closed=device.close_channel(1)
        self.assertGreaterEqual(closed["command_before_s"]-opened["command_after_s"],.020-1e-9)
        self.assertEqual(closed["bytes_written"],1)
        self.assertTrue(closed["flush_completed"])

    def test_flush_error_marks_state_unknown_and_is_logged(self):
        device,wire,_=self.controller()
        wire.flush.side_effect=[OSError("flush failed"),None]
        with self.assertRaisesRegex(OSError,"flush failed"):
            device.open_channel(5)
        self.assertFalse(device.state_known)
        self.assertEqual(device.events[-1]["bytes_written"],1)
        self.assertFalse(device.events[-1]["flush_completed"])
        device.shutdown()
        self.assertEqual(self.sent(wire),[b"\x6f",b"\x05",b"\x6f"])

    def test_another_open_or_wrong_close_is_rejected_before_write(self):
        device, wire, _ = self.controller()
        device.open_channel(1)
        with self.assertRaises(RuntimeError):
            device.open_channel(2)
        with self.assertRaises(RuntimeError):
            device.close_channel(2)
        device.shutdown()
        self.assertEqual(self.sent(wire),[b"\x6f",b"\x01",b"\x21"])

    def test_fixed_air_also_uses_targeted_channel_close(self):
        device, wire, ui = self.controller()
        with tempfile.TemporaryDirectory() as folder:
            cfg, odors = load_protocol(write_test_protocol(folder))
        self.assertEqual(cfg["clean_air_channel"], 12)
        self.assertEqual([row["channel"] for row in odors], list(range(1, 12)))
        device.select_air(cfg["clean_air_channel"])
        present_odor(ui,device,odors[0],cfg)
        device.shutdown()
        self.assertEqual(self.sent(wire),[b"\x6f",b"\x12",b"\x32",b"\x01",b"\x21",b"\x12",b"\x32"])


if __name__ == "__main__":
    unittest.main()
