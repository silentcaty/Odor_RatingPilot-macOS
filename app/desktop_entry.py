"""Create machine-local launchers. They never enter the update or migration ZIP."""
import os
from pathlib import Path
import plistlib
import struct
import subprocess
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


# Finder attributes a shebang launcher to /bin/bash, which can be denied access
# to the adjacent launch.sh in Documents before Python can show an error.
# Keep a native parent alive for the console lifetime. Pass the path as one
# argument, never as AppleScript or shell source, even after moving the project.
_MAC_VERSION = "2"
_FINDER = """use framework "AppKit"

on run
    if my startConsole() then return
    set notice to current application's NSAlert's alloc()'s init()
    notice's setMessageText:"气味评分实验未正常启动"
    notice's setInformativeText:"请将应用图标留在程序文件夹里。如果系统拒绝读取，请检查「隐私与安全性 → 文件与文件夹」，或使用 01_启动程序.command。可运行 02_环境检查.command 重建图标。"
    current application's NSApplication's sharedApplication()'s activateIgnoringOtherApps:true
    notice's runModal()
end run

on startConsole()
    set rootDir to current application's NSBundle's mainBundle()'s bundlePath()'s stringByDeletingLastPathComponent()
    set scriptPath to rootDir's stringByAppendingPathComponent:"macos/launch.sh"
    set envVars to current application's NSProcessInfo's processInfo()'s environment()'s mutableCopy()
    envVars's setObject:"1" forKey:"ODOR_FINDER"
    set task to current application's NSTask's alloc()'s init()
    task's setLaunchPath:"/bin/bash"
    task's setArguments:{scriptPath, "console"}
    task's setEnvironment:envVars
    try
        task's |launch|()
        task's waitUntilExit()
        return (task's terminationStatus() as integer) is 0
    on error
        return false
    end try
end startConsole
"""


def _compile_mac(stage, bundle):
    # System applet runtime, no Xcode installation or Apple account required.
    template = stage / "template.app"
    subprocess.run(["/usr/bin/osacompile", "-l", "AppleScript", "-o", str(template),
                    "-e", _FINDER], check=True, capture_output=True, timeout=30)
    source = template / "Contents"
    contents = bundle / "Contents"
    executable = contents / "MacOS/OdorRatingPilot"
    icon = contents / "Resources/Lab.icns"
    executable.parent.mkdir(parents=True)
    (icon.parent / "Scripts").mkdir(parents=True)
    # Copy only the engine and our script, not the generic launcher icon or
    # osacompile's unrelated privacy declarations.
    executable.write_bytes((source / "MacOS/applet").read_bytes())
    executable.chmod(0o755)
    (source / "Resources/Scripts/main.scpt").rename(icon.parent / "Scripts/main.scpt")
    icon.write_bytes(_icns())
    purpose = "读取本文件夹中的实验程序和材料，保存本机设置与实验记录。"
    plist = dict(CFBundleExecutable=executable.name, CFBundleIconFile=icon.name,
                 CFBundleIdentifier=IDENTIFIER, CFBundlePackageType="APPL",
                 CFBundleName=NAME, CFBundleDisplayName=NAME,
                 CFBundleVersion=_MAC_VERSION, NSHighResolutionCapable=True,
                 LSUIElement=True, OSAAppletShowStartupScreen=False,
                 NSDocumentsFolderUsageDescription=purpose,
                 NSDesktopFolderUsageDescription=purpose,
                 NSDownloadsFolderUsageDescription=purpose)
    (contents / "Info.plist").write_bytes(plistlib.dumps(plist))
    # Local ad-hoc signature, after the final executable, name and icon are in place.
    subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(bundle)],
                   check=True, capture_output=True, timeout=30)
    subprocess.run(["/usr/bin/codesign", "--verify", "--strict", str(bundle)],
                   check=True, capture_output=True, timeout=15)


def _mac_version(target):
    contents = target / "Contents"
    info = contents / "Info.plist"
    if target.is_symlink() or contents.is_symlink() or info.is_symlink() or not info.is_file():
        raise FileExistsError(target)
    meta = plistlib.loads(info.read_bytes())
    if (meta.get("CFBundleIdentifier") != IDENTIFIER or
            meta.get("CFBundleExecutable") != "OdorRatingPilot"):
        raise FileExistsError(target)
    return meta.get("CFBundleVersion")


def _mac(target, stage):
    from storage import move_exclusive
    bundle = stage / target.name
    _compile_mac(stage, bundle)
    if not target.exists():
        move_exclusive(bundle, target)
        return
    # Never remove unknown files when upgrading a v1 launcher or repairing v2.
    if _mac_version(target) not in ("1", _MAC_VERSION):
        raise FileExistsError(target)
    for item in target.rglob("*"):
        expected = bundle / item.relative_to(target)
        if item.is_symlink() or not (item.is_file() and expected.is_file() or
                                     item.is_dir() and expected.is_dir()):
            raise FileExistsError(item)
    # Both folders are on the same volume. Keep the original intact if the
    # replacement cannot be installed, including when the app is in use.
    import ctypes
    swap = ctypes.CDLL(None, use_errno=True).renamex_np
    swap.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
    swap.restype = ctypes.c_int
    if swap(os.fsencode(bundle), os.fsencode(target), 0x00000002):  # RENAME_SWAP
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(target))


def ensure_launcher(root, *, repair=False):
    root = Path(root).resolve()
    mac = sys.platform == "darwin"
    target = root / (NAME + (".app" if mac else ".lnk"))
    if target.is_symlink():
        raise FileExistsError(target)
    if target.exists():
        if mac:
            version = _mac_version(target)
            if version not in ("1", _MAC_VERSION):
                raise FileExistsError(target)
            if not repair and version == _MAC_VERSION:
                return target
        elif not repair:
            return target
    if not (root / "run.py").is_file() or not (root / ("macos/launch.sh" if mac else "windows/launch.cmd")).is_file():
        raise FileNotFoundError("请完整解压程序文件夹")
    with tempfile.TemporaryDirectory(prefix=".odor-icon-", dir=str(root)) as temp:
        if mac:
            _mac(target, Path(temp))
        else:
            _windows(root, target, Path(temp))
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
