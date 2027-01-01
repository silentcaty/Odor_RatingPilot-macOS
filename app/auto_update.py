"""Check the installation before importing the workbench or starting a trial."""
import concurrent.futures
import filecmp
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import tempfile
import threading
from urllib.parse import urlsplit


PENDING = ".odor-rollback"
BUILTINS = {"config/profiles/original.json", "config/profiles/demo20.json"}


def _lock(stream, exclusive):
    """A shared lock lives as long as each console/experiment. The OS releases it on crash."""
    if os.name == "nt":
        import ctypes
        import msvcrt

        # LockFileEx permits multiple readers, unlike msvcrt.locking on Windows.
        lock = ctypes.WinDLL("kernel32", use_last_error=True).LockFileEx
        handle = ctypes.c_void_p(msvcrt.get_osfhandle(stream.fileno()))
        overlapped = ctypes.create_string_buffer(64)  # Zeroed offsets, synchronous file.
        if lock(handle, 1 | (2 if exclusive else 0), 0, 1, 0, overlapped):
            return True
        error = ctypes.get_last_error()
        if error == 33:  # ERROR_LOCK_VIOLATION
            return False
        raise ctypes.WinError(error)
    import fcntl
    try:
        mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        fcntl.flock(stream, mode | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False


def _load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _online(call, timeout):
    # Bound DNS and retries as well as socket timeouts. A late reply can only
    # affect memory in the worker, never a file or the running program.
    future = concurrent.futures.Future()

    def worker():
        try:
            future.set_result(call())
        except Exception as exc:
            future.set_exception(exc)

    threading.Thread(target=worker, daemon=True).start()
    return future.result(timeout=timeout)


def _latest(release):
    # As in 04, allow a direct retry for an unresponsive system-local tunnel.
    # Never bypass an explicit proxy or a remote network proxy.
    proxy = release.https_proxy()
    if (proxy and not os.environ.get("HTTPS_PROXY") and
            urlsplit(proxy).hostname in ("localhost", "127.0.0.1", "::1")):
        try:
            return _online(release.latest, 1.5)
        except concurrent.futures.TimeoutError:
            direct = _load(Path(release.__file__))
            direct.https_proxy = lambda: None
            return _online(direct.latest, 2.5)
    return _online(release.latest, 4)


def _fast_forward(root, project, tag):
    # A Git checkout must remain a checkout: never overlay it with ZIP contents.
    paired = _load(root / "tools/paired.py")
    paired.check_repo(root, project)
    ref = "refs/tags/" + tag
    subprocess.run(
        ["git", "-c", "credential.helper=", "-c", "http.extraHeader=", "-c", "http.followRedirects=false",
         "fetch", "--quiet", "--no-tags", "--recurse-submodules=no", "origin", "main", ref + ":" + ref],
        cwd=root, check=True, timeout=20, capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        env=dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never"))
    git = paired.git
    target = git(root, "rev-parse", "FETCH_HEAD")
    if git(root, "rev-parse", ref + "^{commit}") != target or paired.version(root, target) != tag:
        raise ValueError("远端 main 与最新正式版不符。")
    git(root, "merge-base", "--is-ancestor", "HEAD", target)
    paired.snapshot(root, target)
    for path in git(root, "diff", "--name-only", "--no-renames", "-z", "HEAD", target, raw=True).split(b"\0"):
        if path and not _managed(path.decode("utf-8"), source=True):
            raise ValueError("新版改动超出程序目录。")
    paired.check_repo(root, project)
    git(root, "merge", "--ff-only", "--no-overwrite-ignore", target)


def _managed(name, source=False):
    """Positive list, also applied to recovery journals. Never touch local settings."""
    if source and (name in {".gitattributes", ".gitignore", "CHANGELOG.md", "AGENTS.md",
                            "tools/paired.py", "tools/publish.py", "tools/test_paired.py",
                            "tools/test_publish.py", ".github/workflows/release.yml"}
                   or re.fullmatch(r"05_同步发布\.(cmd|command)", name)):
        return True
    return (name in BUILTINS or name in {
        "VERSION", "README.md", "run.py", "requirements.txt", "tools/package_lab.py",
        "config/defaults.json", "macos/launch.sh", "windows/launch.cmd"}
        or bool(re.fullmatch(
            r"(?:app|tests)/[\w-]+\.py|docs/[\w-]+\.(?:md|png)|"
            r"(?:windows|macos)/(?:check|update)\.py|"
            r"(?:01_启动程序|02_环境检查|03_打包到实验室|04_获取新版)\.(?:cmd|command)", name)))


def _safe(root, name):
    path = root / name
    if path.is_symlink() or path.resolve() != path:
        raise ValueError("更新目标含有链接。")
    return path


def _recover(root):
    """Restore the pre-update copy even if the previous process died mid-install."""
    backup = _safe(root, PENDING)
    if not backup.exists():
        return False
    manifest = json.loads(_safe(backup, "journal.json").read_bytes())
    with tempfile.TemporaryDirectory(prefix=".odor-recover-", dir=str(root)) as temp:
        for name, existed in manifest.items():
            if not _managed(name) or type(existed) is not bool:
                raise ValueError("无效的恢复清单。")
            target = _safe(root, name)
            if existed:
                before = _safe(backup, name)
                if not target.exists() or not filecmp.cmp(before, target, shallow=False):
                    copy = Path(temp) / "restore"
                    shutil.copy2(before, copy)
                    copy.replace(target)
            else:
                target.unlink(missing_ok=True)
        backup.rename(Path(temp) / "recovered")
    return True


def _install(root, stage):
    """Replace only program files. Keep the journal until VERSION has been replaced."""
    names = [p.relative_to(stage).as_posix() for p in stage.rglob("*") if p.is_file()]
    if not {"VERSION", "run.py", "app/auto_update.py", "app/workbench.py",
            "app/experiment.py", "config/defaults.json"}.issubset(names):
        raise ValueError("新版缺少必要文件。")
    backup = stage.parent / "before"
    backup.mkdir()
    manifest = {}
    for name in sorted(names, key=lambda n: n == "VERSION"):
        if name == "config/config.json":
            continue
        if not _managed(name):
            raise ValueError("压缩包包含非程序文件。")
        target = _safe(root, name)
        if target.exists():
            if name in BUILTINS or filecmp.cmp(stage / name, target, shallow=False):
                continue
            (backup / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, backup / name)
        manifest[name] = target.exists()
    (backup / "journal.json").write_text(json.dumps(manifest), encoding="utf-8")
    pending = _safe(root, PENDING)
    backup.rename(pending)
    try:
        for name in manifest:
            target = _safe(root, name)
            target.parent.mkdir(parents=True, exist_ok=True)
            (stage / name).replace(target)
        pending.rename(backup)
    except Exception:
        _recover(root)
        raise


def update(root, notify=None):
    platform = "macos" if (root / "macos/launch.sh").is_file() else "windows"
    release = _load(root / platform / "update.py")
    current = release.version((root / "VERSION").read_bytes())
    print(f"当前版本 v{current}，正在检查更新……", flush=True)
    if notify:
        notify("正在检查更新")
    tag, asset = _latest(release)
    if tuple(map(int, tag[1:].split("."))) <= tuple(map(int, current.split("."))):
        return False
    print(f"发现 {tag}，正在更新程序，保留本机材料、数据和设置……", flush=True)
    if notify:
        notify(f"正在更新至 {tag}")
    if os.path.lexists(root / ".git"):
        _fast_forward(root, release.PROJECT, tag)
    else:
        def download():
            with io.BytesIO() as output:
                release.fetch(asset["browser_download_url"], output, asset["size"],
                              f"{release.API}/assets/{asset['id']}")
                return output.getvalue()

        with tempfile.TemporaryDirectory(prefix=".odor-download-", dir=str(root)) as temp:
            package = Path(temp) / asset["name"]
            package.write_bytes(_online(download, 30))
            stage = Path(temp) / "new"
            if notify:
                notify("正在校验新版")
            release.verify(package, asset["digest"], stage)
            _install(root, stage)
    print(f"已更新至 {tag}。", flush=True)
    return True


def _check(root, notify=None):
    with (root / ".odor-runtime.lock").open("a+b") as writer:
        if not _lock(writer, exclusive=True):
            return False
        reload = _recover(root)
        if os.environ.get("ODOR_SKIP_UPDATE") != "1":
            try:
                reload = update(root, notify) or reload
            except Exception:
                # A failed download must never block a working offline installation.
                if (root / PENDING).exists():
                    raise
                print("本次未能自动更新，继续使用本机版本。可稍后运行 04_获取新版。", flush=True)
        return reload


def launch(root, console, main, *, prepare=None):
    """The visual launcher may schedule the check. The GUI stays on the main thread."""
    lock = root / ".odor-runtime.lock"
    reload = False
    if console:
        reload = prepare(lambda notify: _check(root, notify)) if prepare else _check(root)
    with lock.open("a+b") as reader:
        if not _lock(reader, exclusive=False) or (root / PENDING).exists():
            print("更新尚未结束，请稍后重新启动主试控制台。", flush=True)
            return 1
        if reload:
            # The workbench has not been imported. Dispatch the installed launcher
            # once under our shared lock, without recursive checks or a second window.
            main = runpy.run_path(str(root / "run.py"))["main"]
        return main()
