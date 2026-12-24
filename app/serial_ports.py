"""Resolve the instrument port without opening it or changing its state."""
import re
import sys


def serial_options():
    # Win32 already opens the port exclusively. Use an advisory lock on macOS.
    return {"exclusive": True} if sys.platform == "darwin" else {}


def callout_port(name):
    """Use one callout node for both aliases, including when locking the port."""
    match = re.fullmatch(r"/dev/(?:cu|tty)\.([^/\x00-\x1f]+)", name.strip()) if isinstance(name, str) else None
    if not match:
        raise ValueError("请填写完整的 macOS 串口路径（如 /dev/cu.usbmodem1101），或留空自动查找。")
    return "/dev/cu." + match.group(1)


def resolve_port(requested, ports=None):
    # Never silently fall back to auto-selection after an invalid explicit choice.
    mac = sys.platform == "darwin"
    if requested is not None and (not isinstance(requested, str) or requested.strip()):
        if not isinstance(requested, str):
            raise ValueError("串口名称无效，请重新指定端口。")
        return callout_port(requested) if mac else requested.strip()
    if ports is None:
        from serial.tools import list_ports
        ports = list_ports.comports()
    candidates = [p.device for p in ports if (p.vid, p.pid) == (0x1A86, 0x55D3)]
    if mac:
        candidates = sorted({callout_port(device) for device in candidates})
    if len(candidates) != 1:
        detail = "、".join(candidates) if candidates else "无"
        kind = "/dev/cu.* 路径" if mac else "COM 口"
        raise ValueError(f"匹配 VID:PID=1A86:55D3 的串口有 {len(candidates)} 个（{detail}）。"
                         f"请核对仪器后在串口栏或用 --port 指定 {kind}。")
    return candidates[0]
