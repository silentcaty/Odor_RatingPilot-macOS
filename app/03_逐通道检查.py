# -*- coding: utf-8 -*-
"""默认演练两个盒子的 12 个物理通道。--channel 指定单路，--close-only 仅检查全关，--execute 启用真实串口。"""
import argparse
import csv
from datetime import datetime
import json
import math
from pathlib import Path
import sys
import time

from hardware import ValveController, check_channel
from profiles import CHANNELS, DEFAULT_CONFIG, ROOT

DEFAULT_OPEN_S = 2.0     # 每路开启时长，便于观察阀门灯、动作声和气流。
DEFAULT_GAP_S = 2.0      # 关闭后到下一次开启的间隔。
DEFAULT_REPEATS = 1     # 检查轮数；测试单路时可改为 3。
LOG_FIELDS = ["sequence", "event", "channel", "command_hex", "command_before_s",
              "command_after_s", "write_duration_ms", "serial_port", "bytes_written",
              "flush_completed", "command_gap_before_ms", "executed", "status", "error",
              "write_start_s", "write_end_s", "flush_start_s", "flush_end_s"]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--execute", dest="execute", action="store_true", help="真实发送，仅限有已核实开关阀指令的通道")
    mode.add_argument("--simulate", dest="execute", action="store_false", help="仅演练，不连接串口、不实际等待")
    parser.set_defaults(execute=False)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--port", help="例如 COM5 或 /dev/cu.usbmodem1101。留空按 VID:PID 查找，省略则沿用本机配置。")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--channel", type=int, choices=CHANNELS, help="只测试一个物理通道（1–12）")
    target.add_argument("--close-only", action="store_true", help="只执行启动全关，不打开任何通道。真机检查前请断开被试管路。")
    parser.add_argument("--duration", type=float, default=DEFAULT_OPEN_S, help="每路开启秒数，默认 2.0")
    parser.add_argument("--gap", type=float, default=DEFAULT_GAP_S, help="相邻测试间隔秒数，默认 2.0，最小 0.02")
    parser.add_argument("--repeats", type=int, default=DEFAULT_REPEATS, help="重复检查轮数，默认 1；可配合 --channel 检查某一路")
    parser.add_argument("--log", type=Path)
    parser.add_argument("--stop-file", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if not math.isfinite(args.duration) or args.duration <= 0:
        parser.error("duration 必须是大于 0 的有限数值。")
    if not math.isfinite(args.gap) or args.gap < .020:
        parser.error("gap 不能小于 0.020 秒。")
    if args.repeats < 1:
        parser.error("repeats 至少为 1。")
    if args.close_only:
        # connect() already performs the startup ALL_CLOSE, including its retry policy.
        channels = ()
    else:
        channels = CHANNELS if args.channel is None else [args.channel]
    # Preflight the whole sequence before opening a port or sending ALL_CLOSE.
    for channel in channels:
        try:
            check_channel(channel)
        except ValueError as exc:
            parser.error(str(exc))
    cfg = json.loads(args.config.read_text(encoding="utf-8-sig"))
    if args.execute:
        origin = time.perf_counter()
        now, wait = lambda: time.perf_counter()-origin, time.sleep
    else:
        clock = [0.0]
        now = lambda: clock[0]
        def wait(seconds):
            clock[0] += seconds
    log_path = args.log or ROOT/"设备检查记录"/f'channel_check_{"real" if args.execute else "preview"}_{datetime.now():%Y%m%d_%H%M%S_%f}.csv'
    # Validate storage BEFORE opening the serial port or sending any command.
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("x", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=LOG_FIELDS)
        writer.writeheader()
        handle.flush()
        port = cfg.get("port") if args.port is None else args.port.strip() or None
        device = ValveController(args.execute, port, now, wait)
        saved = 0

        class StopCheck(Exception):
            pass

        def check_stop():
            if args.stop_file is not None and args.stop_file.exists():
                raise StopCheck()

        def hold(seconds):
            if args.stop_file is None:
                device.wait(seconds)
                return
            deadline = now() + seconds
            while True:
                check_stop()
                remaining = deadline - now()
                if remaining <= 0:
                    break
                device.wait(min(.05, remaining))

        def save_new_commands():
            nonlocal saved
            for record in device.events[saved:]:
                writer.writerow(dict(sequence=saved+1, **record))
                handle.flush()
                saved += 1

        def report(record):
            action = "开阀" if record["event"] == "open" else "关阀"
            label = f'CH{record["channel"]}' if record["channel"] is not None else "全部通道"
            if args.execute:
                print(f'串口写入完成 {label} {action}: {record["command_hex"]}，'
                      f'字节数={record["bytes_written"]}，flush={record["flush_completed"]}', flush=True)
            else:
                print(f'演练 {label} {action}: {record["command_hex"]}', flush=True)

        print("Odor_RatingPilot 通道检查", flush=True)
        print("模式：真实发送" if args.execute else "模式：演练，不连接串口，不实际等待", flush=True)
        if args.close_only:
            print("只检查启动全关指令，不打开任何通道。", flush=True)
        else:
            print("顺序：" + ", ".join(f"CH{ch}" for ch in channels), flush=True)
            print(f"每路开 {args.duration:g} 秒，关闭后间隔 {args.gap:g} 秒，共 {args.repeats} 轮。", flush=True)
        print(f"日志文件已建立：{log_path}", flush=True)
        primary_error = None
        try:
            check_stop()
            device.connect()
            save_new_commands()
            if args.execute:
                print(f'串口：{device.port}，115200 baud，8-N-1，无流控。', flush=True)
            rounds = args.repeats if channels else 0
            for repeat in range(1, rounds+1):
                for index, channel in enumerate(channels):
                    check_stop()
                    print(f"第 {repeat} 轮，CH{channel}" + ("，请观察实际阀门/气流。" if args.execute else "，模拟开关。"), flush=True)
                    opened = device.open_channel(channel)
                    save_new_commands()
                    report(opened)
                    hold(args.duration)
                    closed = device.close_channel(channel)
                    save_new_commands()
                    report(closed)
                    if index < len(channels)-1 or repeat < args.repeats:
                        hold(args.gap)
        except StopCheck:
            print("主试停止逐路检查，执行退出清理。", flush=True)
            return
        except BaseException as exc:
            primary_error = exc
            raise
        finally:
            try:
                device.shutdown()
            except BaseException as cleanup_error:
                if primary_error is None:
                    primary_error = cleanup_error
                    raise
                print(f"另有退出关阀错误：{cleanup_error}", file=sys.stderr, flush=True)
            finally:
                try:
                    save_new_commands()
                except Exception as log_error:
                    if primary_error is None:
                        raise
                    print(f"另有日志写入错误：{log_error}", file=sys.stderr, flush=True)
                print(f"指令记录：{log_path}", flush=True)
    if not args.execute:
        print("演练结束，未连接串口。", flush=True)
    elif args.close_only:
        if device.startup_recovered:
            result = f"全关检查警告：{device.port} 首次写入超时，重试才写入。请先排查连接。"
        else:
            result = f"全关检查完成：{device.port} 主机已写入全关指令。"
        print(result + "写入不代表阀门已关闭，请核实实际阀门和气流。", flush=True)
    else:
        print("检查结束。串口写入无法确认阀门已经动作。", flush=True)


if __name__ == "__main__":
    main()
