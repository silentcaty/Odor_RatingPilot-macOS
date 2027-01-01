"""Create a portable platform-specific copy without reading any experiment results."""
import argparse
import json
from pathlib import Path
import re
import sys
import tempfile
import time
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
MAC = (ROOT / "macos" / "launch.sh").is_file()
PROJECT = "Odor_RatingPilot-macOS" if MAC else "Odor_RatingPilot"
EXT = "command" if MAC else "cmd"
PLATFORM_FILES = ("macos/launch.sh", "macos/check.py", "macos/update.py") if MAC else (
    "windows/launch.cmd", "windows/check.py", "windows/update.py")
REQUIRED = (
    "VERSION", "run.py", "README.md", "requirements.txt", "tools/package_lab.py",
    f"01_启动程序.{EXT}", f"02_环境检查.{EXT}", f"03_打包到实验室.{EXT}", f"04_获取新版.{EXT}",
    *PLATFORM_FILES,
    "app/qt_compat.py", "app/operator_zoom.py", "app/workbench.py", "app/editor.py", "app/settings.py", "app/storage.py",
    "app/records.py", "app/timing_review.py", "app/participant.py", "app/record_browser.py", "app/rating_analysis.py", "app/rating_stats.py",
    "app/auto_update.py", "app/data_remote.py", "app/data_sync.py", "app/sync_dialog.py",
    "app/startup.py", "app/launch_art.py", "app/desktop_entry.py",
    "app/experiment.py", "app/protocol.py", "app/profiles.py", "app/release_profiles.py",
    "app/hardware.py", "app/serial_ports.py", "docs/lab_logo.png",
    "app/odor_page.py", "app/presentation.py", "app/rating_state.py", "app/scale_widgets.py",
    "app/respiration.py", "app/respiration_probe.py", "app/respiration_viewer.py",
    "app/telemetry.py", "app/observer.py", "app/displays.py", "app/alignment.py",
    "app/theme.py", "app/monitor_ui.py", "app/scope.py", "app/signal_math.py",
    "app/rating_guide.py", "app/dashboard.py",
    "app/00_参数设置.py", "app/01_气味四维评分.py", "app/02_气味记忆筛选.py",
    "app/03_逐通道检查.py", "app/04_呼吸信号实时监视.py", "app/05_实验呼吸信号镜像.py",
    "app/06_四维评分并采呼吸.py", "app/07_记忆筛选并采呼吸.py",
)
FOLDERS = {
    "app": (".py",),
    "docs": (".md", ".png"),
    "tests": (".py",),
}


def checked_file(path):
    # Also reject a junction/symlink in any parent directory.
    if not path.is_file():
        raise FileNotFoundError(f"缺少文件 {path}")
    if path.resolve(strict=True) != path:
        raise ValueError(f"不打包通过链接指向的文件 {path}")
    return path


def read_version(root=ROOT):
    """Read a plain numeric release version; never use unchecked text in paths."""
    path = checked_file(Path(root).resolve(strict=True) / "VERSION")
    text = path.read_text(encoding="utf-8-sig")
    if not re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}\n?", text):
        raise ValueError("VERSION 应为三段数字，例如 5.0.1。请去掉 v 前缀、空格和多余的前导零。")
    return text.strip()


def files_in(folder, suffixes):
    for path in sorted(folder.iterdir()):
        name = path.name.lower()
        if name.startswith(".") or ".recovery_" in name or ".local." in name:
            continue
        if path.is_file() and path.suffix.lower() in suffixes:
            yield checked_file(path)


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def portable_config(root):
    # Import only the parsers shipped alongside this tool. Never run the copy being packed.
    sys.path.insert(0, str(ROOT / "app"))
    try:
        from profiles import RELEASE_PROFILES, load_profile, portable_settings, release_omitted
        from protocol import load_protocol
    finally:
        sys.path.pop(0)

    # A clean checkout can be packaged without modifying the source tree.
    template = checked_file(root / "config" / "defaults.json")
    defaults = portable_settings(template)
    source = template.with_name("config.json")
    config = portable_settings(checked_file(source)) if source.exists() else defaults
    result = {"config/defaults.json": json_bytes(defaults), "config/config.json": json_bytes(config)}
    for path in files_in(source.parent / "profiles", (".json",)):
        try:
            profile = load_profile(source, path.stem)
            raw = path.read_bytes()
            # Keep unchanged versions byte-for-byte, omitting unexpected metadata.
            stored = {"saved_at": "", "based_on": None, **json.loads(raw)}
            content = raw if stored == profile else json_bytes(profile)
        except ValueError as exc:
            raise ValueError(f"请检查材料版本 {path.name}。{exc}") from exc
        result[f"config/profiles/{path.stem}.json"] = content
    for key in RELEASE_PROFILES:
        if f"config/profiles/{key}.json" not in result and release_omitted(source, key):
            result[f"config/profiles/.skip-{key}"] = b""
    if f"config/profiles/{config.get('active_profile')}.json" not in result:
        raise ValueError("缺少当前材料版本，请先在控制台选择已保存的版本。")

    # Check the exact configuration going into the ZIP, including reset fields.
    with tempfile.TemporaryDirectory() as folder:
        for name, content in result.items():
            path = Path(folder) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        load_protocol(Path(folder) / "config/config.json", execute_override=False)
        load_protocol(Path(folder) / "config/defaults.json", execute_override=False)
    return result


def build_package(root=ROOT, output=None, *, reproducible=False):
    root = Path(root).resolve(strict=True)
    version = read_version(root)
    basename = f"{PROJECT}_v{version}"
    target = Path(output) if output is not None else root / "releases" / f"{basename}.zip"
    if target.suffix.lower() != ".zip":
        raise ValueError("请将输出文件名设为 .zip。")

    files = {name: checked_file(root / name) for name in REQUIRED}
    for folder, suffixes in FOLDERS.items():
        for path in files_in(root / folder, suffixes):
            files[path.relative_to(root).as_posix()] = path
    config_files = portable_config(root)

    target.parent.mkdir(parents=True, exist_ok=True)
    # The launcher can be used after each material change within one version.
    # Reserve the filename atomically even when two launches overlap.
    copy = 1
    while True:
        try:
            stream = target.open("xb")
            break
        except FileExistsError:
            if output is not None:
                raise FileExistsError(f"{target} 已存在。请用 --output 指定新文件名。") from None
            copy += 1
            target = target.with_name(f"{basename}_{copy}.zip")
    try:
        with stream, ZipFile(stream, "w", compression=ZIP_DEFLATED) as archive:
            def write(name, content):
                stamp = (1980, 1, 1, 0, 0, 0) if reproducible else time.localtime()[:6]
                entry = ZipInfo(f"{PROJECT}/{name}", stamp)
                entry.create_system = 3
                # Finder needs the executable bit even when the source was a Git ZIP.
                launcher = name.endswith(".command") or name == "macos/launch.sh"
                entry.external_attr = (0o100755 if launcher else 0o100644) << 16
                archive.writestr(entry, content, compress_type=ZIP_DEFLATED)

            for name, path in sorted(files.items()):
                write(name, path.read_bytes())
            for name, content in config_files.items():
                write(name, content)
        with ZipFile(target) as archive:
            invalid = archive.testzip()
            if invalid:
                raise BadZipFile(f"压缩包校验失败 {invalid}")
            version_file = f"{PROJECT}/VERSION"
            if (version_file not in archive.namelist() or
                    archive.read(version_file).decode("utf-8-sig").splitlines() != [version]):
                raise BadZipFile("压缩包中的 VERSION 缺失或与打包时版本号不一致。")
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return target.resolve()


def main(argv=None):
    parser = argparse.ArgumentParser(description="打包实验程序和全部材料版本，不带历史实验数据。")
    parser.add_argument("--output", type=Path, help="指定新的 .zip 路径。默认按 VERSION 保存到 releases，同版自动追加序号。")
    args = parser.parse_args(argv)
    try:
        target = build_package(output=args.output)
    except (OSError, KeyError, ValueError, ImportError, BadZipFile) as exc:
        parser.exit(1, f"打包失败，请检查文件及配置。{exc}\n")
    if args.output is None and target.stem.rsplit("_", 1)[-1].isdigit():
        print("同版本迁移包已保留，本次已自动追加序号。")
    print(f"已生成并校验实验室迁移包 {target}")
    print(f"请在新电脑上完整解压到可写目录，先运行 02_环境检查.{EXT}。")
    print("默认使用演示模式。真实实验前请重新核对串口、通道及延迟。")


if __name__ == "__main__":
    main()
