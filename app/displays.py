"""Translate Qt monitor selections before PsychoPy can fall back to screen 0."""
import sys


def _mac_key(display_id, rect):
    return "cg:{}@{},{},{},{}".format(display_id, *rect)


def _active_displays():
    import Quartz
    error, ids, _ = Quartz.CGGetActiveDisplayList(256, None, None)
    if error:
        return []
    result = []
    for display_id in ids:
        bounds = Quartz.CGDisplayBounds(display_id)
        rect = (bounds.origin.x, bounds.origin.y, bounds.size.width, bounds.size.height)
        result.append((display_id, tuple(map(int, rect))))
    return result


def qt_display_keys(app):
    """Match by logical bounds, including negative origins, not label or order.

    Qt Cocoa and CGDisplayBounds both use points from the main screen's top
    left. Two displays of the same model can have identical QScreen names.
    Keep the native ID too, so a detached screen cannot silently be replaced.
    """
    screens = app.screens()
    if app.platformName() != "cocoa":
        return [screen.name() for screen in screens]
    active = _active_displays()
    keys = []
    for screen in screens:
        rect = screen.geometry().getRect()
        matches = [display_id for display_id, bounds in active if bounds == rect]
        keys.append(_mac_key(matches[0], rect) if len(matches) == 1 else None)
    return keys


def qt_screen_index(keys, index, key):
    """Resolve a console selection again in the separate Qt observer process."""
    if key:
        if keys.count(key) != 1:
            raise ValueError("显示器连接已改变，请重新选择被试屏和主试屏。")
        return keys.index(key)
    if not 0 <= index < len(keys):
        raise ValueError("未找到指定的屏幕。")
    return index


def _screens():
    # Same default display as PsychoPy's pyglet backend. Keep GUI imports lazy
    # so a command-line plan or a mock experiment needs no display connection.
    try:
        from pyglet.canvas import get_display
    except ImportError:
        from pyglet.display import get_display
    return get_display().get_screens()


def _device_key(name):
    # Windows reports either DISPLAY2 or \\.\DISPLAY2. Match the entire name,
    # since the suffix identifies the device and is not its enumeration index.
    value = name.strip().casefold()
    return value[4:] if value.startswith("\\\\.\\") else value


def _pyglet_key(screen):
    # pyglet's CocoaScreen uses the same bounds and ID as CoreGraphics.
    display_id = getattr(screen, "_cg_display_id", None)
    if display_id is not None:
        return _mac_key(display_id, (screen.x, screen.y, screen.width, screen.height))
    get_name = getattr(screen, "get_device_name", None)
    try:
        return get_name() if get_name else ""
    except OSError:
        return ""


def psychopy_screen(index: int, name: str = "", *, role="被试") -> int:
    """Resolve a Qt device name or validate an explicit zero-based pyglet index."""
    if type(index) is not int or index < 0:
        raise ValueError(f"{role}屏幕序号必须是从 0 开始的整数。")
    if not isinstance(name, str):
        raise ValueError(f"{role}屏幕名称无效，请重新选择。")
    screens = _screens()
    if not screens:
        raise ValueError("PsychoPy 未找到可用屏幕。请检查显示器连接并重启控制台。")
    if not name:
        if index >= len(screens):
            raise ValueError(f"{role}屏幕序号 {index} 不可用。PsychoPy 当前可用序号为 0 至 {len(screens)-1}。")
        return index

    requested = _device_key(name)
    matches = []
    available = []
    for i, screen in enumerate(screens):
        device = _pyglet_key(screen)
        available.append(device if isinstance(device, str) and device else "名称未知")
        if requested and isinstance(device, str) and _device_key(device) == requested:
            matches.append(i)
    if len(matches) != 1:
        hint = "macOS 系统设置中的显示器排列和扩展模式" if sys.platform == "darwin" else "显示器连接和 Windows 扩展显示设置"
        raise ValueError(f"无法唯一匹配{role}屏幕 {name}。PsychoPy 检测到 {'、'.join(available)}。"
                         f"请检查{hint}，重启控制台并重新选择屏幕。")
    return matches[0]
