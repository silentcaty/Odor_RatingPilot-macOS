"""Resolve macOS serial device names without opening a port."""
import re


def callout_port(name):
    """Use one callout node for both aliases, including when locking the port."""
    match = re.fullmatch(r"/dev/(?:cu|tty)\.([^/\x00-\x1f]+)", name.strip()) if isinstance(name, str) else None
    if not match:
        raise ValueError("请填写完整的 macOS 串口路径（如 /dev/cu.usbmodem1101），或留空自动查找。")
    return "/dev/cu." + match.group(1)


def resolve_port(requested, ports=None):
    # Never silently fall back to auto-selection after an invalid explicit choice.
    if requested is not None and (not isinstance(requested, str) or requested.strip()):
        return callout_port(requested)
    if ports is None:
        from serial.tools import list_ports
        ports = list_ports.comports()
    candidates = sorted({callout_port(p.device) for p in ports if (p.vid, p.pid) == (0x1A86, 0x55D3)})
    if len(candidates) != 1:
        detail = "、".join(candidates) if candidates else "无"
        raise ValueError(f"匹配 VID:PID=1A86:55D3 的串口有 {len(candidates)} 个（{detail}）。"
                         "请核对仪器后在串口栏或用 --port 指定 /dev/cu.* 路径。")
    return candidates[0]
