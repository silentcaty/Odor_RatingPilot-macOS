"""Single launcher for both the operator console and offline/CLI tasks."""
import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP = ROOT / "app"


def main():
    sys.path.insert(0, str(APP))
    command = sys.argv.pop(1) if len(sys.argv) > 1 else "console"
    local = command in ("dimensions", "memory", "settings", "check") and not any(
        arg in ("--config", "-h", "--help") or arg.startswith("--config=") for arg in sys.argv[1:])
    if local or command in ("console", "list"):
        from profiles import ensure_local_config, install_release_profiles
        try:
            ensure_local_config()
            if command in ("console", "list"):
                for reason in install_release_profiles():
                    print(f"未能添加随附材料表，请检查材料目录。{reason}", file=sys.stderr)
        except (OSError, ValueError) as exc:
            print(f"无法初始化本机配置，请检查 config/defaults.json 和目录写入权限。{exc}", file=sys.stderr)
            return 1
    if command == "console":
        # In a live upgrade from 5.10.0 the original splash already imported
        # the shell-only builder. Use the installed one once on that handoff.
        entry = sys.modules.get("desktop_entry")
        if sys.platform == "darwin" and entry is not None and not hasattr(entry, "_MAC_VERSION"):
            runpy.run_path(str(APP / "desktop_entry.py"))["try_launcher"](ROOT)
        from startup import show_console
        return show_console(ROOT)
    if command in ("dimensions", "memory"):
        from experiment import main as experiment
        return experiment(command)
    if command == "observer":
        from observer import main as observe
        return observe()
    if command == "list":
        from profiles import DEFAULT_CONFIG, list_profiles
        import json
        current = json.loads(DEFAULT_CONFIG.read_text(encoding="utf-8-sig"))["active_profile"]
        versions, errors = list_profiles(DEFAULT_CONFIG)
        for version in versions:
            mark = "*" if version["id"] == current else " "
            batches = "、".join(b["batch"] for b in version["batches"])
            print(f'{mark} {version["id"]}  {version["name"]}  {len(version["boxes"])} 个盒  批次 {batches}')
        for error in errors:
            print(error, file=sys.stderr)
        return int(bool(errors) or current not in {v["id"] for v in versions})
    if command == "publish" and (ROOT / "tools/publish.py").is_file():
        sys.path.insert(0, str(ROOT / "tools"))
        runpy.run_path(str(ROOT / "tools/publish.py"), run_name="__main__")
        return
    entries = {
        "settings": APP / "00_参数设置.py",
        "check": APP / "03_逐通道检查.py",
        "monitor": APP / "04_呼吸信号实时监视.py",
        "mirror": APP / "05_实验呼吸信号镜像.py",
        "probe": APP / "respiration_probe.py",
        "package": ROOT / "tools" / "package_lab.py",
        "update": ROOT / ("macos" if (ROOT / "macos").is_dir() else "windows") / "update.py",
    }
    if command in entries:
        runpy.run_path(str(entries[command]), run_name="__main__")
        return
    print("用法  python run.py [console | list | dimensions | memory | settings | check | monitor | mirror | observer | probe | package | update]")
    print("无参数打开控制台。离线预览示例  python run.py dimensions --profile original --batch I --plan")
    return 0 if command in ("--help", "-h") else 2


def _open_console():
    """Give graphical launches a visible failure path even if Qt cannot import."""
    import os
    import traceback

    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    if os.name == "nt" and Path(sys.executable).name.lower() == "pythonw.exe":
        for name in ("PYTHONHOME", "PYTHONPATH"):
            os.environ.pop(name, None)
        os.environ.update(PYTHONNOUSERSITE="1", PYTHONUTF8="1", PYGAME_HIDE_SUPPORT_PROMPT="1")
    try:
        # A partially installed version must be recovered before importing its UI.
        from auto_update import PENDING, launch
        if (ROOT / PENDING).exists():
            return launch(ROOT, True, main)
        from startup import start
        return start(ROOT, main)
    except Exception as exc:
        traceback.print_exc()
        message = f"无法启动气味评分实验。请运行 02 环境检查，并核对程序是否完整解压。\n{type(exc).__name__}  {exc}"
        if os.name == "nt":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, message, "启动失败", 0x10)
        elif sys.platform == "darwin":
            import subprocess
            subprocess.run(["/usr/bin/osascript", "-e",
                            'on run argv\ndisplay alert "启动失败" message (item 1 of argv) as critical\nend run',
                            message], check=False)
        return 1


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else "console"
    if action in ("console", "dimensions", "memory", "observer", "settings", "check",
                  "monitor", "mirror", "probe"):
        sys.path.insert(0, str(APP))
        if action == "console":
            sys.exit(_open_console())
        from auto_update import launch
        sys.exit(launch(ROOT, False, main))
    sys.exit(main())
