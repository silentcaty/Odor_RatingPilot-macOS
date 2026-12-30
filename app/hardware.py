"""Binary 115200/8-N-1 driver. Simulated mode never imports pySerial."""
from __future__ import annotations
import sys
import time
from profiles import CHANNELS
from protocol import ALL_CLOSE, CLOSE_COMMANDS, OPEN_COMMANDS
from serial_ports import resolve_port, serial_options

STARTUP_SETTLE_S = 0.5
STARTUP_RETRY_S = 0.25
STARTUP_FAILURE_PREFIX = "仪器启动失败："


def check_channel(channel):
    """Require both commands before changing the state of any physical valve."""
    if type(channel) is not int or channel not in CHANNELS:
        raise ValueError("物理通道必须为 1–12 的整数。")
    if channel not in OPEN_COMMANDS or channel not in CLOSE_COMMANDS:
        raise ValueError(f"CH{channel} 缺少开关阀指令。")


class ValveController:
    def __init__(self, execute=False, port=None, now=time.perf_counter, wait=time.sleep):
        self.execute, self.port = execute, port
        self.now, self.wait = now, wait
        self.device = None
        self.events = []
        self.last_close = None
        self.active_channel = None
        self.state_known = False
        self._connected = False
        self._shutdown_done = False
        self._last_send_after = None
        self.shutdown_error = None
        self.startup_error = None
        self.startup_all_close_attempts = 0
        self.startup_recovered = False
        # Optional in-memory handoff only. File work belongs to the receiver.
        self.marker_sink = None
        self.marker_error_count = 0
        self.marker_last_error = None

    def publish_marker(self, record):
        """Enqueue a completed host command record without changing valve IO.

        The sink must only enqueue. Its failure cannot prevent a recovery
        close or replace the original exception from a hardware command.
        """
        if self.marker_sink is None:
            return
        try:
            self.marker_sink(dict(record))
        except Exception as exc:
            self.marker_error_count += 1
            self.marker_last_error = repr(exc)
            record['marker_error'] = self.marker_last_error

    def connect(self):
        if self._connected:
            return
        self._shutdown_done = False
        self.state_known = False
        self.active_channel = None
        self.last_close = None
        self._last_send_after = None
        self.shutdown_error = None
        self.startup_error = None
        self.startup_all_close_attempts = 0
        self.startup_recovered = False
        first_event = len(self.events)
        try:
            if self.execute:
                import serial
                try:
                    self.port = resolve_port(self.port)
                except Exception as exc:
                    self.startup_error = f"未能确定仪器串口。{exc} 本次未发送阀门指令。"
                    raise RuntimeError(self.startup_error) from exc
                try:
                    self.device = serial.Serial(self.port, 115200, bytesize=8, parity="N", stopbits=1,
                                                timeout=0, write_timeout=0.1, xonxoff=False,
                                                rtscts=False, dsrdtr=False, **serial_options())
                except Exception as exc:
                    mac = sys.platform == "darwin"
                    system = "macOS" if mac else "Windows"
                    port_hint = "/dev/cu.* 路径" if mac else "设备管理器中的 COM 口"
                    if "configure port" in str(exc).lower():
                        self.startup_error = f"{system} 无法配置 {self.port}，本次未发送阀门指令。"
                        hint = (f"{system} 在设置串口参数时失败。请核对 {port_hint}和设备状态，"
                                "检查仪器供电、USB 连接及厂商串口驱动。")
                        if not mac:
                            hint += "这不等同于文件访问权限错误。"
                    else:
                        self.startup_error = f"无法打开 {self.port}，请核对端口和占用情况。本次未发送阀门指令。"
                        hint = (f"请核对 {port_hint}并关闭占用该端口的空闲监视或其他串口程序。"
                                "同时检查仪器供电、USB 连接和串口驱动。")
                    raise ConnectionError(
                        f"无法打开/配置串口 {self.port}（115200 baud，8-N-1，无流控）。"
                        f"尚未发送阀门指令。{hint}\n原始错误：{exc}"
                    ) from exc
            self._connected = True
            # The first USB write can fail immediately after opening the port.
            # Settle BEFORE the first command, outside any odor trial.
            if self.execute:
                self.wait(STARTUP_SETTLE_S)
            self.startup_all_close_attempts = 1
            try:
                self.close_all()
            except Exception as exc:
                if not self.execute or not isinstance(exc, getattr(serial, "SerialTimeoutException", ())):
                    raise
                # Only the idempotent startup ALL_CLOSE is retried. An odor
                # open/write failure is never replayed inside a trial.
                print(f"串口 {self.port} 首次初始化全关写入超时；"
                      f"等待 {STARTUP_RETRY_S:g} 秒后仅重试全关一次，尚未开始气味试次。",
                      file=sys.stderr, flush=True)
                self.wait(STARTUP_RETRY_S)
                self.startup_all_close_attempts = 2
                self.close_all()
                self.startup_recovered = True
                print("初始化全关重试写入完成，继续启动。", flush=True)
            self.wait(0.1)
        except BaseException as exc:
            # Capture the failed initialization before shutdown appends a separate
            # recovery command. Never treat a recovery write as a successful start.
            startup = self.events[-1] if self.execute and len(self.events) > first_event else None
            try:
                self.shutdown()
            except BaseException as cleanup_error:
                # Preserve the connection/initialization failure as the main error.
                self.shutdown_error = repr(cleanup_error)
                print(f"连接失败后另有清理错误：{cleanup_error}", file=sys.stderr, flush=True)
            if startup and startup["status"] == "failed":
                reason = "超时" if isinstance(exc, getattr(serial, "SerialTimeoutException", ())) else "失败"
                self.startup_error = f"{self.port} 启动全关写入{reason}，未发送开阀指令。"
                if self.events[-1] is not startup and self.events[-1]["status"] == "failed":
                    self.startup_error += "退出时全关写入也失败。"
                elif self.shutdown_error:
                    self.startup_error += "退出清理也出现错误。"
                self.startup_error += "无法确认阀门状态。"
            if self.startup_error:
                print(STARTUP_FAILURE_PREFIX + self.startup_error, file=sys.stderr, flush=True)
            raise

    def _send(self, event, channel=None, *, wait_for_gap=True):
        if event == "all_close":
            command = ALL_CLOSE
        else:
            command = {"open": OPEN_COMMANDS, "close": CLOSE_COMMANDS}[event][channel]
        # Ordinary commands retain the legacy 20 ms gap. switch_channel alone
        # sends its close/open pair back-to-back, as required for continuous air.
        if wait_for_gap and self._last_send_after is not None:
            remaining = .020-(self.now()-self._last_send_after)
            if remaining > 0:
                self.wait(remaining)
        before = self.now()
        record = dict(event=event, channel=channel,
                      command_hex=f"0x{command:02X}",
                      command_before_s=before, executed=self.execute, status="started",
                      serial_port=self.port or "", bytes_written=0, flush_completed=False,
                      command_gap_before_ms=None if self._last_send_after is None else (before-self._last_send_after)*1000)
        self.events.append(record)
        try:
            if self.execute:
                if self.device is None:
                    raise RuntimeError("串口未连接。")
                record["write_start_s"] = self.now()
                try:
                    record["bytes_written"] = self.device.write(bytes([command]))
                finally:
                    record["write_end_s"] = self.now()
                if record["bytes_written"] != 1:
                    raise IOError("串口未完整写入一个字节。")
                # flush waits for queued output; it is not a valve acknowledgement.
                record["flush_start_s"] = self.now()
                try:
                    self.device.flush()
                finally:
                    record["flush_end_s"] = self.now()
                record["flush_completed"] = True
            record["status"] = "written" if self.execute else "simulated"
        except BaseException as exc:
            record["status"] = "failed"
            record["error"] = str(exc)
            self.state_known = False
            raise
        finally:
            record["command_after_s"] = self.now()
            self._last_send_after = record["command_after_s"]
            record["write_duration_ms"] = (record["command_after_s"] - before) * 1000
            self.publish_marker(record)
        return record

    def close_all(self):
        # A known, already closed state does not need another 0x6F.
        if self.state_known and self.active_channel is None:
            return None
        record = self._send("all_close")
        self.last_close = record["command_after_s"]
        self.active_channel = None
        self.state_known = True
        return record

    def open_channel(self, channel, *, _immediate=False):
        check_channel(channel)
        if not self.state_known or self.last_close is None:
            raise RuntimeError("阀门状态未知，请先连接并初始化。")
        if self.active_channel is not None:
            raise RuntimeError(f"CH{self.active_channel} 尚未关闭，不能同时打开 CH{channel}。")
        remaining = 0.020 - (self.now() - self.last_close)
        if remaining > 0 and not _immediate:
            self.wait(remaining)
        record = self._send("open", channel, wait_for_gap=not _immediate)
        self.active_channel = channel
        self.state_known = True
        return record

    def close_channel(self, channel):
        check_channel(channel)
        if not self.state_known:
            raise RuntimeError("阀门状态未知，无法确认需要关闭的通道。")
        if self.active_channel is None:
            return None
        if self.active_channel != channel:
            raise RuntimeError(f"当前开启的是 CH{self.active_channel}，不能用 CH{channel} 的关闭指令替代。")
        record = self._send("close", channel)
        self.last_close = record["command_after_s"]
        self.active_channel = None
        self.state_known = True
        return record

    def close_active(self):
        if not self.state_known:
            return self.close_all()
        if self.active_channel is not None:
            return self.close_channel(self.active_channel)
        return None

    def switch_channel(self, channel):
        """Close the current channel, then open its replacement without a sleep.

        Commands are ordered, not electrically simultaneous. A failed close
        prevents the replacement from opening; recovery all-close keeps its gap.
        """
        if channel is not None:
            check_channel(channel)
        if self.state_known and channel == self.active_channel:
            return None, None
        closed = self.close_active()
        opened = None
        if channel is not None:
            if closed is not None and closed["event"] == "close":
                opened = self.open_channel(channel, _immediate=True)
            else:
                opened = self.open_channel(channel)
        return closed, opened

    def select_air(self, channel):
        return self.switch_channel(channel)[1]

    def shutdown(self):
        if self._shutdown_done:
            return
        primary_error = None
        try:
            if not self.execute or self.device is not None:
                if self.state_known and self.active_channel is not None:
                    try:
                        self.close_channel(self.active_channel)
                    except Exception:
                        # Only an uncertain/failed write uses one recovery all-close.
                        self.close_all()
                elif not self.state_known:
                    self.close_all()
        except BaseException as exc:
            primary_error = exc
            raise
        finally:
            self._shutdown_done = True
            self._connected = False
            self.state_known = False
            self.last_close = None
            device, self.device = self.device, None
            if device is not None:
                try:
                    device.close()
                except BaseException as cleanup_error:
                    self.shutdown_error = repr(cleanup_error)
                    if primary_error is None:
                        raise
                    print(f"关阀失败后另有串口释放错误：{cleanup_error}", file=sys.stderr, flush=True)
