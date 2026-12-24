"""Atomic snapshots with bounded retries and non-overwriting moves."""
from __future__ import annotations

import os
import sys
from pathlib import Path
import tempfile
import time


REPLACE_DELAYS = (.02, .05, .10)


def move_exclusive(source, target):
    """Atomically move a file or directory without replacing a concurrent save."""
    if sys.platform == "win32":
        # Win32's rename already refuses an existing destination.
        return Path(source).rename(target)
    if sys.platform != "darwin":
        raise OSError("当前系统不支持安全的排他重命名。")
    # Unlike ordinary POSIX rename(), Darwin's RENAME_EXCL also rejects a
    # destination created after a caller's existence check. Never fall back to
    # a replacing rename on file systems that do not support this operation.
    import ctypes
    rename = ctypes.CDLL(None, use_errno=True).renamex_np
    rename.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
    rename.restype = ctypes.c_int
    RENAME_EXCL = 0x00000004  # macOS <sys/stdio.h>
    if rename(os.fsencode(source), os.fsencode(target), RENAME_EXCL) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(source), None, str(target))
    return Path(target)


def atomic_write_text(path, content, *, encoding="utf-8", allow_recovery=False, create_only=False):
    """Return the committed path, or a complete recovery file if replacement is blocked.

    Never truncate the destination as a fallback. Other I/O errors still propagate.
    A unique staging file avoids overwriting evidence left by an earlier failure.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=path.stem+".recovery_", suffix=path.suffix,
                                        dir=str(path.parent))
    staged = Path(name)
    retain = False
    try:
        with os.fdopen(descriptor, "w", encoding=encoding, newline="") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        for attempt in range(len(REPLACE_DELAYS)+1):
            try:
                if create_only:
                    move_exclusive(staged, path)
                else:
                    staged.replace(path)
                return path
            except OSError as exc:
                # Retry only permissions and Windows sharing/lock conflicts.
                if not isinstance(exc, PermissionError) and getattr(exc, "winerror", None) not in (5, 32, 33):
                    raise
                if attempt < len(REPLACE_DELAYS):
                    time.sleep(REPLACE_DELAYS[attempt])
                    continue
                retain = True
                if allow_recovery:
                    return staged
                raise PermissionError(
                    f"无法替换 {path}。请关闭占用文件的程序并检查目录权限；"
                    f"本次完整内容保留在 {staged}。") from exc
    finally:
        if not retain:
            try:
                staged.unlink()
            except OSError:
                pass
