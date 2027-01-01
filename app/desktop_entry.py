"""Create machine-local launchers. They never enter the update or migration ZIP."""
from pathlib import Path
import plistlib
import struct
import sys
import tempfile

from launch_art import C, G, R, DURATION, draw_mark

NAME = "气味评分实验"
IDENTIFIER = "io.github.silentcaty.OdorRatingPilot"
DESCRIPTION = "Odor Rating Pilot"


def icon_image(size):
    # Keep the face, scent and flask legible even at taskbar size.
    image = G.QImage(size, size, G.QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(C.Qt.GlobalColor.transparent)
    p = G.QPainter(image)
    try:
        p.setRenderHint(G.QPainter.RenderHint.Antialiasing)
        p.scale(size / 397, size / 397)
        mask = G.QPainterPath()
        mask.addRoundedRect(R(0, 0, 397, 397), 80, 80)
        p.setClipPath(mask)
        p.translate(0, -218)
        draw_mark(p, DURATION)
    finally:
        p.end()
    return image


def _png(size):
    data = C.QBuffer()
    data.open(C.QIODevice.OpenModeFlag.WriteOnly)
    if not icon_image(size).save(data, "PNG"):
        raise OSError("无法生成启动图标")
    return bytes(data.data())


def _ico():
    sizes = [16, 24, 32, 48, 64, 128, 256]
    entries = bytearray(struct.pack("<HHH", 0, 1, len(sizes)))
    images = bytearray()
    for side in sizes:
        png = _png(side)
        entries.extend(struct.pack("<BBBBHHII", side % 256, side % 256, 0, 0, 1, 32,
                                   len(png), 6 + 16 * len(sizes) + len(images)))
        images.extend(png)
    return entries + images


def _icns():
    images = bytearray()
    for size, key in ((16, b"icp4"), (32, b"icp5"), (64, b"icp6"), (128, b"ic07"),
                      (256, b"ic08"), (512, b"ic09"), (1024, b"ic10")):
        data = _png(size)
        images.extend(struct.pack(">4sI", key, 8 + len(data)) + data)
    return struct.pack(">4sI", b"icns", 8 + len(images)) + images


def _write_link(root, target, temp, python, icon):
    # Use Windows' shell directly, including in a worker thread. No cmd.exe,
    # WScript, PowerShell or intermediate script is involved.
    from win32com.shell import shell
    import pythoncom
    link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None,
                                      pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
    persist = link.QueryInterface(pythoncom.IID_IPersistFile)
    if target.exists():
        persist.Load(str(target))
        if link.GetDescription() != DESCRIPTION:
            raise FileExistsError(target)
    link.SetPath(str(python))
    link.SetArguments(f'-E -s -B -X utf8 "{root / "run.py"}" console')
    link.SetWorkingDirectory(str(root))
    link.SetIconLocation(str(icon), 0)
    link.SetDescription(DESCRIPTION)
    persist.Save(str(temp), True)


def _windows(root, target, stage):
    import pythoncom
    python = Path(sys.executable).with_name("pythonw.exe")
    if not python.is_file():
        raise FileNotFoundError("在所选 Python 旁没有找到 pythonw.exe")
    temp = stage / target.name
    icon = root / "windows" / "rating-pilot.ico"
    (stage / icon.name).write_bytes(_ico())
    try:
        pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
    except pythoncom.com_error as exc:
        if exc.hresult != -2147417850:  # RPC_E_CHANGED_MODE: already initialized
            raise
        _write_link(root, target, temp, python, icon)
    else:
        try:
            _write_link(root, target, temp, python, icon)
        finally:
            pythoncom.CoUninitialize()
    (stage / icon.name).replace(icon)
    temp.replace(target)


_FINDER = """#!/bin/bash
set -eu
cd -P -- "$(dirname -- "$0")/../../.."
export ODOR_FINDER=1
exec /bin/bash macos/launch.sh console
"""


def _mac(root, target, stage):
    # Finder resolves the project relative to the bundle, even after a move.
    bundle = stage / target.name
    contents = bundle / "Contents"
    executable = contents / "MacOS" / "OdorRatingPilot"
    icon = contents / "Resources" / "Lab.icns"
    executable.parent.mkdir(parents=True)
    icon.parent.mkdir()
    executable.write_bytes(_FINDER.encode("utf-8"))
    executable.chmod(0o755)
    icon.write_bytes(_icns())
    plist = dict(CFBundleExecutable=executable.name, CFBundleIconFile=icon.name,
                 CFBundleIdentifier=IDENTIFIER, CFBundlePackageType="APPL",
                 CFBundleName=NAME, CFBundleDisplayName=NAME,
                 CFBundleVersion="1", NSHighResolutionCapable=True)
    (contents / "Info.plist").write_bytes(plistlib.dumps(plist))
    if target.exists():
        info = target / "Contents/Info.plist"
        if not info.is_file() or plistlib.loads(info.read_bytes()).get("CFBundleIdentifier") != IDENTIFIER:
            raise FileExistsError(target)
        # Repair our three files only. Do not replace a user folder or follow links.
        for source in (icon, executable, contents / "Info.plist"):
            dest = target / source.relative_to(bundle)
            if any(p.is_symlink() for p in (dest, dest.parent, target / "Contents")):
                raise ValueError("启动入口中存在链接")
            dest.parent.mkdir(parents=True, exist_ok=True)
            source.replace(dest)
    else:
        bundle.rename(target)


def ensure_launcher(root, *, repair=False):
    root = Path(root).resolve()
    mac = sys.platform == "darwin"
    target = root / (NAME + (".app" if mac else ".lnk"))
    if target.is_symlink():
        raise FileExistsError(target)
    if target.exists() and not repair:
        return target
    if not (root / "run.py").is_file() or not (root / ("macos/launch.sh" if mac else "windows/launch.cmd")).is_file():
        raise FileNotFoundError("请完整解压程序文件夹")
    with tempfile.TemporaryDirectory(prefix=".odor-icon-", dir=str(root)) as temp:
        (_mac if mac else _windows)(root, target, Path(temp))
    return target


def try_launcher(root, *, repair=False):
    """A missing shell component must never block the experiment console."""
    try:
        entry = ensure_launcher(root, repair=repair)
    except Exception as exc:  # Optional Windows shell components can raise COM-specific errors.
        print(f"未能生成图标（{type(exc).__name__}）。可用 01 启动程序，或用 02 环境检查重建入口。", file=sys.stderr)
        return False
    if repair:
        print(f"已生成启动入口。以后双击「{entry.name}」即可打开主试控制台。")
    return True
