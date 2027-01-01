"""Offline lab PC checks. No window, port discovery, serial I/O or trial."""
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def qt_version():
    from PyQt6.QtCore import PYQT_VERSION_STR
    # Import all operator widgets, but never call main() or construct QApplication.
    sys.path.insert(0, str(ROOT / "app"))
    try:
        from workbench import main
        from observer import SessionFeed
        from telemetry import Timeline
        from displays import psychopy_screen
        from alignment import align_samples
    finally:
        sys.path.pop(0)
    return PYQT_VERSION_STR


def mac_display():
    from AppKit import NSApplication, NSRunningApplication
    from Quartz import CGGetActiveDisplayList, CGDisplayBounds
    status, ids, _ = CGGetActiveDisplayList(256, None, None)
    if status or not ids:
        raise RuntimeError("未检测到显示器，请在已登录的 Mac 桌面运行。")
    return f"{len(ids)} 块活动屏幕，{platform.machine()}"


def psychopy_version():
    import psychopy
    from psychopy.core import Clock
    from psychopy.event import Mouse
    from psychopy.gui import Dlg
    from psychopy.visual import Window, TextStim
    return psychopy.__version__


def serial_version():
    from serial import Serial, __version__
    from serial.tools.list_ports import comports
    return __version__


def plot_version():
    import matplotlib
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    return matplotlib.__version__


def check_paths(root):
    config = root / "config"
    sys.path.insert(0, str(ROOT / "app"))
    try:
        from profiles import ensure_local_config
        ensure_local_config(config / "config.json")
    finally:
        sys.path.pop(0)
    for required in (root / "run.py", config / "config.json", root / "app" / "workbench.py"):
        if not required.is_file():
            raise FileNotFoundError(f"缺少 {required}")
    if not os.access(config / "config.json", os.W_OK):
        raise PermissionError("config/config.json 为只读，无法保存参数或切换版本。")
    # Missing output folders will be created under the root at first use.
    outputs = [root / "data", root / "设备检查记录"]
    folders = [config, config / "profiles", *(p if p.exists() else root for p in outputs)]
    for folder in dict.fromkeys(folders):
        with tempfile.TemporaryDirectory(prefix="环境自检_", dir=folder) as scratch:
            src, dest = Path(scratch) / "测试.tmp", Path(scratch) / "测试.txt"
            src.write_text("气味评分", encoding="utf-8")
            dest.touch()
            src.replace(dest)
            if dest.read_text(encoding="utf-8") != "气味评分":
                raise OSError(f"{folder} 中文文件读写异常")
    return "配置、材料版本、实验数据、设备检查记录"


def check_protocol(root):
    for args in (["list"], ["dimensions", "--plan", "--simulate"]):
        result = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(root / "run.py"), *args],
            cwd=root, capture_output=True, encoding="utf-8", errors="replace", timeout=30)
        if result.returncode:
            raise ValueError((result.stderr or result.stdout).strip() or f"退出码 {result.returncode}")
    return "已校验材料版本，并离线预览当前评分计划"


def main():
    print(f"实验室电脑自检    {ROOT}")
    print(f"Python {platform.python_version()}    {sys.executable}")
    if sys.version_info < (3, 11):
        print("需要 Python 3.11 或更高版本，请使用 PsychoPy Standalone 的 Python 解释器。")
        return 1
    failures = 0
    for name, test, baseline in [
        ("中文路径读写", lambda: check_paths(ROOT), None),
        ("材料与参数", lambda: check_protocol(ROOT), None),
        ("macOS 显示与监看", mac_display, None),
        ("控制台 PyQt6", qt_version, "6.11.0"),
        ("串口库 pySerial", serial_version, "3.5"),
        ("离线导图 Matplotlib", plot_version, "3.11.1"),
        ("评分 PsychoPy", psychopy_version, "2026.2.4"),
    ]:
        print(f"  {name}    ", end="", flush=True)
        try:
            value = test()
        except Exception as exc:
            print(f"[失败] {type(exc).__name__}  {exc}")
            failures += 1
        else:
            note = f"（与测试环境 {baseline} 不同，请先演示验证）" if baseline and baseline != value else ""
            print(f"[通过] {value}{note}")
    if failures:
        print(f"共有 {failures} 项失败。请完整解压到可写目录，并检查上面的解释器路径。")
        print("缺少依赖时请安装 PsychoPy Standalone，可用 ODOR_PYTHON 指定其 Python 解释器。详见 README.md。")
        return 1
    sys.path.insert(0, str(ROOT / "app"))
    try:
        from desktop_entry import try_launcher
        if not try_launcher(ROOT, repair=True):
            print("环境检查通过，但未能重建应用图标。请保留原有文件，先用 01_启动程序.command。")
            return 1
    finally:
        sys.path.pop(0)
    print("环境自检通过。未打开实验窗口或连接设备。请先用演示模式核对显示与流程。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
