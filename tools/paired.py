"""Coordinate two independent main branches without copying either working tree."""
import argparse
import os
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]
WIN = "Odor_RatingPilot"
MAC = "Odor_RatingPilot-macOS"
PROJECTS = {WIN: 1505510814, MAC: 1508837021}
SHARED = ("app", "config", "run.py", "tools/package_lab.py", "tools/publish.py",
          "tools/paired.py", "tools/test_paired.py")
PUBLIC_CONFIG = {"config/defaults.json", "config/profiles/demo20.json", "config/profiles/original.json"}


def url(project):
    if project not in PROJECTS:
        raise ValueError("未知的发布目标")
    return "https://github.com/silentcaty/" + project + ".git"


def git(root, *args, raw=False):
    output = subprocess.check_output(["git", *args], cwd=root, timeout=180,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                                     env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
    return output if raw else output.decode("utf-8").strip()


def check_repo(root, project):
    if (git(root, "branch", "--show-current") != "main" or
            git(root, "remote", "get-url", "--all", "origin") != url(project) or
            git(root, "remote", "get-url", "--push", "--all", "origin") != url(project) or
            git(root, "status", "--porcelain")):
        raise ValueError(f"请核对 {project} 的 origin、main 和未提交的修改。未覆盖本地文件。")


def snapshot(root, ref="HEAD"):
    items = {}
    for line in git(root, "ls-tree", "-rz", ref, "--", *SHARED, "tests", raw=True).split(b"\0"):
        if not line:
            continue
        meta, name = line.decode("utf-8").split("\t", 1)
        if name.startswith("tests/") and not name.startswith("tests/test_shared_"):
            continue
        mode, kind, oid = meta.split()
        if (mode != "100644" or kind != "blob" or
                name.startswith("config/") and name not in PUBLIC_CONFIG or
                name.startswith(("app/", "tests/")) and (name.count("/") != 1 or not name.endswith(".py"))):
            raise ValueError(f"不允许同步 {name}")
        items[name] = oid
    if not PUBLIC_CONFIG.issubset(items) or "app/experiment.py" not in items:
        raise ValueError("共用源码不完整。")
    return items


def version(root, ref="HEAD"):
    return "v" + git(root, "show", ref + ":VERSION")


def require_equal(left, right):
    diff = sorted(name for name in left.keys() | right.keys() if left.get(name) != right.get(name))
    if diff:
        raise ValueError("两端共用源码有独立修改，请先人工合并。差异文件 " + "、".join(diff))


def check_pair(first, second, tag):
    if version(first) != tag or version(second) != tag:
        raise ValueError("两端版本号不同。")
    require_equal(snapshot(first), snapshot(second))


def check_remote(root):
    # Allow a retry after the push, including a failed upload. Never publish an
    # older branch or a second, unrelated commit with the same version number.
    upstream = git(root, "ls-remote", "--exit-code", "origin", "refs/heads/main").split()[0]
    if upstream not in (git(root, "rev-parse", "HEAD"), git(root, "rev-parse", "HEAD^")):
        raise ValueError("远端有新提交或本地有多次提交，请先核对并合并。")


def mirror(source, target, tag):
    """Only writes in a disposable clone of the peer, never a user's checkout."""
    previous = version(source, "HEAD^")
    if version(target) != previous or previous == tag:
        raise ValueError("对端版本已变化，请先检查两端最新版本和发布记录。")
    for root, ref in ((source, "HEAD^"), (target, "HEAD")):
        if git(root, "rev-parse", "refs/tags/" + previous + "^{commit}") != git(root, "rev-parse", ref):
            raise ValueError("两端必须基于上一版正式标签。")
    old = snapshot(target)
    require_equal(snapshot(source, "HEAD^"), old)
    new = snapshot(source)
    changes = sorted(k for k in old.keys() | new.keys() if old.get(k) != new.get(k))
    for name in changes:
        dest = target / name
        if dest.resolve() != dest or dest.is_symlink():
            raise ValueError("同步路径含有链接。")
        if name not in new:
            dest.unlink()
        else:
            dest.write_bytes(git(source, "cat-file", "blob", new[name], raw=True))
    # Keep each repository's release history and platform instructions intact.
    changes_log = git(source, "show", "HEAD:CHANGELOG.md").split("\n## ")[1]
    if changes_log.splitlines()[0] != tag:
        raise ValueError("请核对本版说明。")
    history = git(target, "show", "HEAD:CHANGELOG.md")
    title, rest = history.split("\n## ", 1)
    (target / "CHANGELOG.md").write_bytes(
        (title.rstrip() + "\n\n## " + changes_log.strip() + "\n\n## " + rest + "\n").encode())
    (target / "VERSION").write_bytes((tag[1:] + "\n").encode())
    paths = [*changes, "VERSION", "CHANGELOG.md"]
    git(target, "add", "--", *paths)
    staged = git(target, "diff", "--cached", "--name-only", "-z", raw=True).decode().split("\0")[:-1]
    if sorted(staged) != sorted(paths):
        raise ValueError("待提交文件与本次共用改动不一致。")
    git(target, "diff", "--cached", "--check")
    require_equal(new, snapshot(target, git(target, "write-tree")))
    print(git(target, "-c", "core.quotepath=false", "diff", "--cached", "--stat"), flush=True)
    git(target, "-c", "user.name=silentcaty", "-c",
        "user.email=114469853+silentcaty@users.noreply.github.com", "commit", "-m", tag)


def prepare(source, project, tag, folder, reviewed=None):
    partner = MAC if project == WIN else WIN
    check_repo(source, project)
    check_remote(source)
    if reviewed:
        target = Path(reviewed).resolve(strict=True)
        check_repo(target, partner)
    else:
        target = (folder / partner).resolve()
        git(source, "clone", "-q", "--branch", "main", url(partner), str(target))
        check_repo(target, partner)
        if version(target) != tag:
            mirror(source, target, tag)
    check_repo(target, partner)
    check_remote(target)
    check_pair(source, target, tag)
    return target


def pull():
    project = MAC if (ROOT / "macos/launch.sh").is_file() else WIN
    check_repo(ROOT, project)
    git(ROOT, "fetch", "origin", "main", "--tags")
    latest = git(ROOT, "rev-parse", "FETCH_HEAD")
    tag = version(ROOT, latest)
    if git(ROOT, "rev-parse", "refs/tags/" + tag + "^{commit}") != latest:
        raise ValueError("远端 main 与正式标签不一致。")
    git(ROOT, "merge-base", "--is-ancestor", "HEAD", latest)
    check_repo(ROOT, project)
    print(git(ROOT, "merge", "--ff-only", "--no-overwrite-ignore", latest))
    print(project, tag)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="仅在实验结束后更新当前系统的源码工作区。")
    parser.add_argument("action", choices=["pull"])
    parser.parse_args()
    pull()
