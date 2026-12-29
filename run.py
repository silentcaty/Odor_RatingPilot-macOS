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
        from workbench import main as console
        return console()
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


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else "console"
    if action in ("console", "dimensions", "memory", "observer", "settings", "check",
                  "monitor", "mirror", "probe"):
        sys.path.insert(0, str(APP))
        from auto_update import launch
        sys.exit(launch(ROOT, action == "console", main))
    sys.exit(main())
