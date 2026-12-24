"""Publish a reviewed main commit to the designated public repository, or verify it offline."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

from package_lab import MAC, PROJECT, ROOT, build_package, read_version
import paired

sys.path.insert(0, str(ROOT / ("macos" if MAC else "windows")))
import update


OWNER = "silentcaty"
REPO = f"{OWNER}/{PROJECT}"
REPO_ID = paired.PROJECTS[PROJECT]
URL = f"https://github.com/{REPO}.git"
PROFILES = {"config/profiles/demo20.json", "config/profiles/original.json"}
ENV = dict(os.environ, GIT_TERMINAL_PROMPT="0", GH_HOST="github.com", QT_QPA_PLATFORM="offscreen",
           GH_PROMPT_DISABLED="1", GH_NO_UPDATE_NOTIFIER="1")
proxy = update.https_proxy()
if proxy:
    ENV["HTTPS_PROXY"] = proxy


def run(*args, cwd=ROOT, show=False, timeout=180):
    result = subprocess.run(args, cwd=cwd, env=ENV, check=True, timeout=timeout,
                            stdout=None if show else subprocess.PIPE)
    return "" if show else result.stdout.decode("utf-8").strip()


def git(*args):
    return run("git", *args)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_local(tag):
    require(git("branch", "--show-current") == "main", "请在 main 分支发布。")
    require(not git("status", "--porcelain"), "请先审阅并提交本次改动。")
    require(not git("ls-files", "-ci", "--exclude-standard"), "检测到本地专用文件已被跟踪，请检查。")
    require(git("remote", "get-url", "--push", "--all", "origin") == URL, "origin 推送地址不符。")
    commit = git("rev-parse", "HEAD")
    require(git("log", "-1", "--format=%B", commit) == tag,
            f"提交信息只能写 {tag}。请将具体更新写入 CHANGELOG.md 对应小节，供 GitHub Release 使用。")
    if git("tag", "--list", tag):
        require(git("rev-list", "-1", tag) == commit, "该版本已有不同提交。请递增 VERSION。")
    return commit


def check_history(commit):
    # A push also sends deleted files in older commits, even from a clean checkout.
    names = subprocess.check_output(["git", "log", "--format=", "--name-only", "-z", commit], cwd=ROOT)
    paths = sorted(set(part for part in names.split(b"\0") if part))
    result = subprocess.run(["git", "check-ignore", "--no-index", "--stdin", "-z"], cwd=ROOT,
                            input=b"\0".join(paths) + b"\0", stdout=subprocess.PIPE)
    require(result.returncode == 1, "历史提交包含被忽略的文件或无法核对，请先检查历史。")


def check_repository(repo):
    require(repo.get("id") == REPO_ID and repo.get("full_name") == REPO,
            f"目标仓库名称或 ID 不符，仅允许发布到 {REPO}。")
    require(repo.get("private") is False and repo.get("visibility") == "public",
            "目标仓库不是公开仓库，已停止发布。")
    require(repo.get("default_branch") == "main" and repo.get("permissions", {}).get("push") is True,
            "请核对仓库默认分支和当前账号的写入权限。")


def build_and_test(commit, folder, name):
    # No local profiles, experiments, settings or previous ZIPs are used as input.
    snapshot = folder / "source.zip"
    git("archive", "--format=zip", "-o", str(snapshot), commit)
    source = folder / "source"
    with ZipFile(snapshot) as archive:
        config = {n for n in archive.namelist() if n.startswith("config/") and not n.endswith("/")}
        require(config == PROFILES | {"config/defaults.json"}, "源码含额外的配置或材料表。")
        archive.extractall(source)
    # py2app does not provide an executable unittest.__main__.
    discover = [sys.executable, "-X", "utf8", "-B", "-c", "import unittest; unittest.main(module=None)",
                "discover", "-s"]
    run(*discover, "tools", cwd=source, show=True)
    package = build_package(source, folder / name, reproducible=True)
    digest = "sha256:" + sha256(package.read_bytes()).hexdigest()
    extracted = folder / "实验室 测试"
    update.verify(package, digest, extracted)
    cfg = json.loads((extracted / "config/config.json").read_bytes())
    require(cfg["active_profile"] == "original" and cfg["batch"] == "I" and
            not any(cfg[k] for k in ("port", "execute_hardware", "mapping_confirmed", "delay_calibrated")),
            "发布包必须使用默认表、演示模式和空串口。")
    if MAC == (sys.platform == "darwin"):
        print("正在从解压后的本机平台包运行完整回归测试……", flush=True)
        run(*discover, "tests", cwd=extracted, show=True, timeout=480)
    else:
        print("正在跨系统核验另一端的打包、评分和演示计划。原生界面需在目标系统验证。", flush=True)
        for pattern in ("test_package_lab.py", "test_rating_stats.py", "test_shared_*.py"):
            run(*discover, "tests", "-p", pattern, cwd=extracted, show=True)
        for mode in ("dimensions", "memory"):
            run(sys.executable, "-X", "utf8", "-B", "run.py", mode, "--simulate", "--plan",
                "--profile", "demo20", "--batch", "II", cwd=extracted)
    target = ROOT / "releases" / "github" / name
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        # Publish only the file generated from this commit, never a local 03 migration ZIP.
        with target.open("xb") as stream:
            stream.write(package.read_bytes())
    update.verify(target, digest)
    print(f"{target}\n{digest}", flush=True)
    return package, digest


def publish(tag, commit, package, digest, notes):
    gh = shutil.which("gh") or ROOT / "archive/github-cli/bin/gh.exe"
    gh = Path(gh).resolve()
    require(gh.is_file() and gh.parent != ROOT, "请安装 GitHub CLI 并用仓库所有者账号执行 gh auth login。")

    def api(endpoint):
        return json.loads(run(gh, "api", "--hostname", "github.com", endpoint))

    require(api("user")["login"] == OWNER, f"请用 {OWNER} 登录 GitHub CLI。")
    check_repository(api(f"repos/{REPO}"))
    latest = api(f"repos/{REPO}/releases?per_page=100")
    existing = next((r for r in latest if r["tag_name"] == tag), None)
    for release in latest:
        if release["draft"] or release["prerelease"]:
            continue
        previous = update.version(release["tag_name"][1:].encode())
        require(tuple(map(int, previous.split("."))) <= tuple(map(int, tag[1:].split("."))),
                "远端已有更高版本。")
    if existing:
        check_release(existing, tag, package, digest)
    require(check_local(tag) == commit, "测试期间代码有变化，请重试。")
    helper = f'credential.helper=!"{gh.as_posix()}" auth git-credential'
    run("git", "-c", "credential.helper=", "-c", helper, "push", "--atomic", "-u", "origin",
        "main:refs/heads/main", f"refs/tags/{tag}:refs/tags/{tag}", show=True)
    if not existing:
        run(gh, "release", "create", tag, str(package), "--repo", REPO, "--verify-tag",
            "--title", f"Odor Rating Pilot{' for macOS' if MAC else ''} {tag}",
            "--notes-file", str(notes), show=True)
    released = api(f"repos/{REPO}/releases/latest")
    check_release(released, tag, package, digest)
    for ref, sha in (("heads/main", commit), (f"tags/{tag}", git("rev-parse", f"refs/tags/{tag}"))):
        require(api(f"repos/{REPO}/git/ref/{ref}")["object"]["sha"] == sha,
                f"请核对远端 {ref} 的提交。")
    print(f"公开仓库、主分支、标签和最新附件均已核验。\n{released['html_url']}")


def check_release(release, tag, package, digest):
    matches = [a for a in release["assets"] if a["name"] == package.name]
    require(release["tag_name"] == tag and not release["draft"] and not release["prerelease"] and
            len(matches) == 1 and matches[0].get("digest") == digest and
            matches[0]["size"] == package.stat().st_size,
            f"请核对 {tag} 的 Release 草稿、正式状态及附件 SHA256。未覆盖任何附件。")


def main():
    parser = argparse.ArgumentParser(description=f"验证已提交的 main 版本并发布到公开仓库 {REPO}。")
    parser.add_argument("--local-only", action="store_true", help="只运行测试、打包并创建本地标签")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--peer", type=Path, help="指定已独立审阅并提交的另一平台工作区")
    group.add_argument("--paired-from", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    tag = "v" + read_version()
    commit = check_local(tag)
    check_history(commit)
    changes = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8").split("\n## ")
    require(len(changes) >= 2 and changes[1].splitlines()[0] == tag, "请在 CHANGELOG.md 顶部添加本版记录。")
    (ROOT / "releases").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / "releases") as temp:
        folder = Path(temp)
        notes = folder / "notes.md"
        notes.write_text(changes[1].split("\n", 1)[1].strip() + "\n", encoding="utf-8")
        package, digest = build_and_test(commit, folder, f"{PROJECT}_{tag}.zip")
        require(check_local(tag) == commit, "测试期间代码有变化，请重试。")
        if not git("tag", "--list", tag):
            git("tag", tag, commit)
        if args.local_only:
            print(f"{tag} 已完成本地验证，未连接 GitHub。")
            return
        if args.paired_from:
            parent = args.paired_from.resolve(strict=True)
            paired.check_repo(parent, paired.WIN if MAC else paired.MAC)
            paired.check_pair(parent, ROOT, tag)
            paired.check_remote(parent)
        else:
            # Only the parent coordinates the pair. Re-running after an interrupted
            # push reuses the same tag and checks already released assets.
            peer = paired.prepare(ROOT, PROJECT, tag, folder, args.peer)
            gh_dir = ROOT / "archive/github-cli/bin"
            if not shutil.which("gh") and (gh_dir / "gh.exe").is_file():
                ENV["PATH"] = str(gh_dir) + os.pathsep + ENV.get("PATH", "")
            run(sys.executable, "-X", "utf8", "-B", "tools/publish.py", "--paired-from", str(ROOT),
                cwd=peer, show=True, timeout=900)
            paired.check_pair(ROOT, peer, tag)
        publish(tag, commit, package, digest, notes)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as exc:
        sys.exit(f"未能完成发布，请核对后重试。{exc}")
