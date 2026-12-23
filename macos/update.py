"""Explicit, side-by-side installation of a published macOS release."""
import argparse
import hashlib
from http.client import HTTPException
from io import BytesIO
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
from socket import timeout as SocketTimeout
import ssl
import stat
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener, getproxies
from zipfile import BadZipFile, ZipFile
import zlib


ROOT = Path(__file__).resolve().parents[1]
PROJECT = "Odor_RatingPilot-macOS"
REPO = f"silentcaty/{PROJECT}"
API = f"https://api.github.com/repos/{REPO}/releases"
LATEST = f"{API}/latest"
RELEASES = f"https://github.com/{REPO}/releases"
CDN_HOSTS = {"release-assets.githubusercontent.com", "objects.githubusercontent.com",
             "github-releases.githubusercontent.com"}
VERSION = r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}"
LIMIT = 256 * 1024 * 1024
LAUNCHERS = {"01_启动程序.command", "02_环境检查.command", "03_打包到实验室.command",
             "04_获取新版.command", "macos/launch.sh"}


def https_proxy():
    return getproxies().get("https")


class ReleaseRedirects(HTTPRedirectHandler):
    """Only the fixed download URL may redirect to GitHub's HTTPS asset storage."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        dest = urlsplit(newurl)
        if req.full_url == LATEST or dest.scheme != "https" or dest.netloc not in CDN_HOSTS:
            raise ValueError("更新地址发生异常跳转，已停止下载。")
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        redirected.remove_header("Proxy-authorization")
        return redirected


def fetch(url, output, limit, alternate=None):
    """Anonymous GET. Keep downloads bounded even when Content-Length is missing."""
    proxy = https_proxy()
    # A local forwarding app can drop TLS connections.
    # Respect explicit HTTPS_PROXY and never change or bypass a remote proxy.
    local_proxy = (proxy and not os.environ.get("HTTPS_PROXY")
                   and urlsplit(proxy).hostname in ("localhost", "127.0.0.1", "::1"))
    direct = False
    headers = {"User-Agent": "Odor-RatingPilot-Updater",
               "Accept": "application/vnd.github+json" if url == LATEST else "application/octet-stream"}
    # Restart interrupted transfers from byte zero, never append to partial ZIPs.
    for attempt, delay in enumerate((0, 0.5, 1, 2)):
        if attempt:
            print("本机代理连接中断，正在直连 GitHub 公开接口……" if direct else
                  "下载中断，正在重试……", flush=True)
            time.sleep(delay)
            output.seek(0)
            output.truncate()
        proxies = {"https": proxy} if proxy and not direct else {}
        opener = build_opener(ProxyHandler(proxies), ReleaseRedirects())
        endpoint = alternate if alternate and (direct or attempt % 2) else url
        try:
            with opener.open(Request(endpoint, headers=headers), timeout=15) as response:
                if response.status != 200:
                    raise ValueError("GitHub 未返回完整文件。")
                remaining = limit
                while True:
                    block = response.read(min(65536, remaining + 1))
                    if not block:
                        break
                    remaining -= len(block)
                    if remaining < 0:
                        raise ValueError("GitHub 返回的文件超过预期大小，已停止下载。")
                    output.write(block)
                if url == LATEST or not remaining:
                    return
                error = "下载不完整，请重试。"
        except HTTPError as exc:
            if exc.fp is not None:
                exc.close()
            if exc.code in (403, 429):
                raise ValueError("GitHub 暂时限制访问，请稍后再试或用浏览器下载。") from None
            if exc.code == 404:
                raise ValueError("未找到正式版或对应附件，请检查发布页面。") from None
            error = f"GitHub 服务暂不可用（HTTP {exc.code}）。"
            if exc.code < 500:
                break
        except (URLError, SocketTimeout, ConnectionError, HTTPException, ssl.SSLError) as exc:
            if isinstance(getattr(exc, "reason", exc), ssl.SSLCertVerificationError):
                raise ValueError("HTTPS 证书验证失败。请检查系统时间、证书和网络设置。") from None
            if local_proxy:
                direct = not direct
            error = "无法连接 GitHub，请检查网络后重试。"
    raise ValueError(error)


def latest():
    with BytesIO() as raw:
        fetch(LATEST, raw, 2 * 1024 * 1024)
        release = json.loads(raw.getvalue())
    if (not isinstance(release, dict) or release.get("draft") is not False
            or release.get("prerelease") is not False
            or not re.fullmatch("v" + VERSION, str(release.get("tag_name", "")))
            or not isinstance(release.get("assets"), list)):
        raise ValueError("正式版信息无效，需使用 vX.Y.Z 标签。")
    tag = release["tag_name"]
    name = f"{PROJECT}_{tag}.zip"
    assets = [item for item in release["assets"] if isinstance(item, dict) and item.get("name") == name]
    if len(assets) != 1:
        raise ValueError(f"正式版须有唯一的 {name} 附件。")
    asset = assets[0]
    if (asset.get("browser_download_url") != f"{RELEASES}/download/{tag}/{name}"
            or type(asset.get("id")) is not int or asset["id"] <= 0
            or asset.get("state") != "uploaded"
            or type(asset.get("size")) is not int or not 0 < asset["size"] <= LIMIT
            or not re.fullmatch(r"sha256:[0-9a-fA-F]{64}", str(asset.get("digest")))):
        raise ValueError("发布附件地址、状态、大小或 SHA256 校验值异常。请联系发布者。")
    return tag, asset


def version(raw):
    text = raw.decode("utf-8-sig")
    if not re.fullmatch(VERSION + r"(?:\r?\n)?", text):
        raise ValueError("VERSION 应为三段数字，例如 5.0.1。")
    return text.strip()


def files(archive):
    """Accept only regular files below one project root, including on Windows."""
    members = archive.infolist()
    if len(members) > 4096 or sum(item.file_size for item in members) > LIMIT:
        raise ValueError("压缩包内文件数量或解压后体积异常。")
    result = {}
    seen = set()
    for item in members:
        parts = item.filename.rstrip("/").split("/")
        key = item.filename.rstrip("/").casefold()
        kind = stat.S_IFMT(item.external_attr >> 16)
        if (parts[0] != PROJECT or item.orig_filename != item.filename or "//" in item.filename
                or any(not re.fullmatch(r"[\w. -]+", part) or part.endswith((".", " "))
                       or PureWindowsPath(part).is_reserved() for part in parts[1:])
                or key in seen or (len(parts) == 1 and not item.is_dir())
                or kind not in (0, stat.S_IFDIR if item.is_dir() else stat.S_IFREG)
                or item.external_attr & 0x400 or item.flag_bits & 1):
            raise ValueError("压缩包中存在不安全的路径、重复文件、链接或加密文件。")
        seen.add(key)
        if not item.is_dir():
            result["/".join(parts[1:])] = item
    if not (LAUNCHERS | {"VERSION", "run.py", "macos/check.py", "macos/update.py",
                         "app/storage.py"}).issubset(result):
        raise ValueError("压缩包缺少 VERSION 或启动文件。")
    return result


def verify(path, digest, destination=None):
    """Verify the same file handle used for extraction. Without a destination, only read."""
    match = re.fullmatch(PROJECT + r"_v(" + VERSION + r")\.zip", path.name)
    if not match or not re.fullmatch(r"(?:sha256:)?[0-9a-fA-F]{64}", digest):
        raise ValueError(f"请提供 {PROJECT}_vX.Y.Z.zip 和相应的 64 位 SHA256 校验值。")
    if path.stat().st_size > LIMIT:
        raise ValueError("附件过大。")
    with path.open("rb") as stream:
        checksum = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(block)
        if checksum.hexdigest() != digest.split(":")[-1].lower():
            raise ValueError("SHA256 校验失败，已停止解压。")
        with ZipFile(stream) as archive:
            contents = files(archive)
            if contents["VERSION"].file_size > 64 or version(archive.read(contents["VERSION"])) != match[1]:
                raise ValueError("压缩包内的 VERSION 与发布版本不一致。")
            if destination is None:
                if archive.testzip() is not None:
                    raise BadZipFile()
                return
            for name, member in contents.items():
                target = destination / name
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as source, target.open("xb") as output:
                    shutil.copyfileobj(source, output)
                if name in LAUNCHERS:
                    target.chmod(0o755)


def update(root):
    current = version((root / "VERSION").read_bytes())
    print(f"当前版本 v{current}，正在检查最新正式版……", flush=True)
    tag, asset = latest()
    if tuple(map(int, tag[1:].split("."))) <= tuple(map(int, current.split("."))):
        print("没有更高的正式版本。")
        return
    target = root.parent / f"{PROJECT}_{tag}"
    if os.path.lexists(target):
        raise FileExistsError(f"目标已存在，已保留原样。请检查 {target}")
    print(f"正在下载 {tag} 并核验 SHA256……", flush=True)
    with tempfile.TemporaryDirectory(prefix=".odor-update-", dir=str(root.parent)) as temp:
        package = Path(temp) / asset["name"]
        with package.open("xb") as output:
            fetch(asset["browser_download_url"], output, asset["size"], f"{API}/assets/{asset['id']}")
        staged = Path(temp) / "new"
        verify(package, asset["digest"], staged)
        if os.path.lexists(target):
            raise FileExistsError(f"目标已存在，已保留原样。请检查 {target}")
        # Import from the running installation, never the newly downloaded code.
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
        try:
            from storage import move_exclusive
        finally:
            sys.path.pop(0)
        move_exclusive(staged, target)
    print(f"新版已解压，尚未启动。\n{target}")
    print("当前程序和实验数据保持原样。实验结束后请在新版中运行 02_环境检查.command。")
    print("要沿用自建材料，可将 config/profiles 中不同名的自建 JSON 复制到新版同一位置，再核对材料与接线。")


def main(argv=None):
    parser = argparse.ArgumentParser(description="下载并校验最新正式版，解压到独立的同级目录。")
    parser.add_argument("--verify", type=Path, metavar="ZIP", help="离线核验本地正式包，不下载或解压")
    parser.add_argument("--sha256", help="与 --verify 配套使用的可信 SHA256 校验值")
    args = parser.parse_args(argv)
    if (args.verify is None) != (args.sha256 is None):
        parser.error("--verify 与 --sha256 必须同时指定。")
    try:
        if args.verify is None:
            update(ROOT)
        else:
            verify(args.verify, args.sha256)
            print("离线校验通过，未解压。")
    except (BadZipFile, zlib.error, RuntimeError, EOFError, json.JSONDecodeError):
        print("发布信息或压缩包损坏，无法完成校验。", file=sys.stderr)
    except (OSError, ValueError) as exc:
        print(f"未安装新版。{exc}", file=sys.stderr)
    else:
        return 0
    if args.verify is None:
        print(f"也可用浏览器下载正式版  {RELEASES}/latest", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
