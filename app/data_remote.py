"""Append-only, explicit experiment transfers to the team's private GitHub repository."""
from __future__ import annotations

import base64
import hashlib
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from time import monotonic
import sys
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener, getproxies

from profiles import valid_profile_id
from records import valid_flow


REPOSITORY = "silentcaty/Odor_RatingPilot-Data"
REPOSITORY_ID = 1509633017
API = "https://api.github.com/repos/" + REPOSITORY
ROOT = Path(__file__).resolve().parents[1]
CATALOG = "catalog-v1.json"
MAX_SIZE = 256 * 1024 * 1024
PART_SIZE = 8 * 1024 * 1024
INDEX_LIMIT = 16 * 1024 * 1024


class RemoteError(RuntimeError):
    """Only fixed messages may reach the console. Never echo a request or response."""


class _ConcurrentWrite(RemoteError):
    pass


def _require(ok):
    if not ok:
        raise RemoteError("数据仓库的索引或记录格式异常。已停止同步，请联系维护者检查。")


def _hex(value, length):
    return isinstance(value, str) and bool(re.fullmatch("[0-9a-f]{%d}" % length, value))


def _oid(value):
    _require(_hex(value, 40))
    return value


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def _object(raw):
    try:
        result = json.loads(raw)
    except (ValueError, RecursionError):
        raise RemoteError("数据仓库响应不完整，请检查网络后重试。") from None
    _require(isinstance(result, dict))
    return result


def _cli():
    candidates = [shutil.which("gh")]
    if sys.platform == "darwin":
        # Launching via Finder doesn't necessarily inherit the interactive shell's PATH.
        candidates.extend(("/opt/homebrew/bin/gh", "/usr/local/bin/gh"))
    elif os.name == "nt":
        candidates.append(ROOT / "archive/github-cli/bin/gh.exe")
    for path in candidates:
        if path and Path(path).is_file() and Path(path).resolve().parent not in (ROOT, Path.cwd()):
            return str(path)
    return None


def _credential(token):
    token = token.strip() or os.environ.get("ODOR_DATA_TOKEN", "").strip()
    if not token:
        gh = _cli()
        if gh:
            try:
                result = subprocess.run(
                    [gh, "auth", "token", "--hostname", "github.com"], timeout=8,
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                if not result.returncode:
                    token = result.stdout.decode("ascii").strip()
            except (OSError, subprocess.SubprocessError, UnicodeError):
                pass
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,512}", token):
        raise RemoteError("请使用有权访问私有数据仓库的 GitHub 令牌，或先登录 GitHub CLI。")
    return token


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _proxies():
    proxies = getproxies()
    proxy = proxies.get("https")
    # Python 3.8 expands a shared Windows HTTP CONNECT proxy to https://.
    if (os.name == "nt" and proxy and not os.environ.get("HTTPS_PROXY")
            and proxy.startswith("https://") and proxies.get("http") == "http://" + proxy[8:]):
        proxy = proxies["http"]
    return {"https": proxy} if proxy else {}


def _metadata(meta, stored=False):
    fields = {"origin", "size", "sha256", "identity", "materials", "batch"}
    if isinstance(meta, dict) and "airflow_l_min" in meta:
        fields.add("airflow_l_min")
        _require(valid_flow(meta["airflow_l_min"]))
    if isinstance(meta, dict) and "table" in meta:
        fields.add("table")
        _require(_hex(meta["table"], 64))
    if stored:
        fields.add("parts")
    _require(isinstance(meta, dict) and set(meta) == fields
             and _hex(meta["origin"], 32)
             and all(_hex(meta[k], 64) for k in ("sha256", "identity", "materials"))
             and type(meta["size"]) is int and 0 < meta["size"] <= MAX_SIZE
             and isinstance(meta["batch"], str) and re.fullmatch("[IVXLCDMAB]{1,24}", meta["batch"]))
    if stored:
        parts = meta["parts"]
        _require(isinstance(parts, list) and len(parts) == (meta["size"] + PART_SIZE - 1) // PART_SIZE
                 and all(_hex(sha, 40) for sha in parts))


def _check_blob(meta, data):
    if (not isinstance(data, bytes) or len(data) != meta["size"]
            or hashlib.sha256(data).hexdigest() != meta["sha256"]):
        raise RemoteError("实验记录的大小或校验值不符，已停止同步。请重新获取数据。")


def _name(name):
    _require(isinstance(name, str) and len(name) <= 512 and name.isprintable())


class DataRemote:
    """One short-lived object per user action. Reads use an immutable Git snapshot."""

    def __init__(self, token=""):
        self._token = _credential(token)
        self._proxies = _proxies()
        self._retry_proxy = None
        self._catalog = None
        self._loaded = {}

    def _request(self, path, payload=None, *, method="GET", raw=False, limit=INDEX_LIMIT):
        accept = "application/vnd.github.raw+json" if raw else "application/vnd.github+json"
        headers = {"Accept": accept, "User-Agent": "Odor-RatingPilot-Data",
                   "Content-Type": "application/json", "Cache-Control": "no-cache"}
        data = None if payload is None else _json(payload)
        proxy = self._proxies.get("https")
        local = (proxy and not os.environ.get("HTTPS_PROXY")
                 and urlsplit(proxy).hostname in ("localhost", "127.0.0.1", "::1"))
        probe_direct = method == "GET" and self._retry_proxy is not None
        if probe_direct:
            self._proxies = {}
        for attempt in range(2):
            req = Request(API + path, data=data, headers=headers, method=method)
            req.add_unredirected_header("Authorization", "Bearer " + self._token)
            opener = build_opener(ProxyHandler(self._proxies), _NoRedirect())
            try:
                # A stalled desktop tunnel can add several seconds to every Git
                # object. Bound the first read and keep the working route.
                start = monotonic()
                timeout = 2.5 if (local or probe_direct) and not attempt and method == "GET" else 30
                with opener.open(req, timeout=timeout) as response:
                    _require(response.status in (200, 201))
                    body = response.read(limit + 1)
                    _require(len(body) <= limit)
                    # System proxy discovery on Windows can take 5 s even
                    # before a socket timeout starts. Try direct on the next
                    # read, keeping the working proxy as a fallback.
                    if probe_direct:
                        self._retry_proxy = None
                    elif local and not attempt and method == "GET" and monotonic() - start > 2.5:
                        self._retry_proxy = self._proxies
                    return body if raw else _object(body)
            except HTTPError as exc:
                exc.close()
                if probe_direct and not attempt:
                    self._proxies, self._retry_proxy = self._retry_proxy, None
                    continue
                if method == "PATCH" and exc.code in (409, 422):
                    raise _ConcurrentWrite("数据仓库已更新或不允许写入，请刷新后重试。") from None
                if exc.code in (401, 403, 404):
                    raise RemoteError("无法访问私有数据仓库。请检查邀请、令牌有效期和 Contents 读写权限。") from None
                raise RemoteError("GitHub 请求未成功，请稍后重新同步。") from None
            except (OSError, HTTPException, ValueError):
                # Never retry a write whose outcome is unknown.
                if probe_direct and not attempt:
                    self._proxies, self._retry_proxy = self._retry_proxy, None
                    continue
                if method == "GET" and local and not attempt:
                    self._proxies = {}
                    continue
                raise RemoteError("无法连接 GitHub，请检查网络后重试。重复同步不会重复导入。") from None

    def _private(self):
        repo = self._request("")
        if (repo.get("id") != REPOSITORY_ID or repo.get("full_name") != REPOSITORY
                or repo.get("private") is not True or repo.get("visibility") != "private"
                or repo.get("default_branch") != "main"):
            raise RemoteError("未通过指定私有数据仓库的身份或可见性检查，已停止同步。")

    def _blob(self, sha, limit=INDEX_LIMIT):
        return self._request("/git/blobs/" + _oid(sha), raw=True, limit=limit)

    def _read_catalog(self):
        self._catalog = None
        self._loaded.clear()
        self._private()
        ref = self._request("/git/ref/heads/main").get("object")
        _require(isinstance(ref, dict) and ref.get("type") == "commit")
        self._head = _oid(ref.get("sha"))
        tree = self._request("/git/commits/" + self._head).get("tree")
        _require(isinstance(tree, dict))
        self._base = _oid(tree.get("sha"))
        response = self._request("/git/trees/" + self._base)
        items = response.get("tree")
        _require(response.get("truncated") is False and isinstance(items, list)
                 and all(isinstance(i, dict) and isinstance(i.get("path"), str) for i in items))
        root = {i["path"]: i for i in items}
        if CATALOG not in root:
            _require("runs" not in root)
            self._catalog = {}
            return
        _require(root[CATALOG].get("mode") == "100644" and root.get("runs", {}).get("type") == "tree")
        catalog = _object(self._blob(root[CATALOG].get("sha")))
        for key, value in catalog.items():
            _require(valid_profile_id(key) and isinstance(value, dict) and set(value) == {"name", "count", "index"}
                     and type(value["count"]) is int and value["count"] > 0)
            _name(value["name"])
            _oid(value["index"])
        self._catalog = catalog

    def versions(self):
        self._read_catalog()
        return [dict(id=k, name=v["name"], count=v["count"]) for k, v in self._catalog.items()]

    def _runs(self, version_id):
        _require(valid_profile_id(version_id))
        if self._catalog is None:
            self._read_catalog()
        if version_id not in self._catalog:
            return {}
        if version_id not in self._loaded:
            entry = self._catalog[version_id]
            index = _object(self._blob(entry["index"]))
            _require(index.get("id") == version_id and isinstance(index.get("runs"), dict)
                     and len(index["runs"]) == entry["count"])
            for key, meta in index["runs"].items():
                _require(_hex(key, 64))
                _metadata(meta, stored=True)
            self._loaded[version_id] = index["runs"]
        return self._loaded[version_id]

    def index(self, version_id):
        return {key: {k: v for k, v in meta.items() if k != "parts"}
                for key, meta in self._runs(version_id).items()}

    def download(self, version_id, run_key, metadata):
        meta = self._runs(version_id).get(run_key)
        _require(meta and metadata == {k: v for k, v in meta.items() if k != "parts"})
        blocks = []
        for i, sha in enumerate(meta["parts"]):
            size = min(PART_SIZE, meta["size"] - i * PART_SIZE)
            block = self._blob(sha, size)
            _require(len(block) == size)
            blocks.append(block)
        data = b"".join(blocks)
        _check_blob(meta, data)
        return data

    def _create(self, api, **fields):
        return _oid(self._request("/git/" + api, fields, method="POST").get("sha"))

    def _store(self, raw):
        return self._create("blobs", content=base64.b64encode(raw).decode("ascii"), encoding="base64")

    def upload(self, version_id, name, entries):
        """Publish the selected version in one fast-forward. Never replace an existing run."""
        _require(valid_profile_id(version_id))
        _name(name)
        for key, (meta, data) in entries.items():
            _require(_hex(key, 64))
            _metadata(meta)
            _check_blob(meta, data)
        staged = {}
        for attempt in range(2):
            self._read_catalog()
            current = self._runs(version_id)
            materials, tables = {}, set()
            for meta in [*current.values(), *(m for m, _ in entries.values())]:
                if "table" in meta:
                    tables.add(meta["table"])
                    if len(tables) > 1:
                        raise RemoteError("相同版本的完整材料表不一致，请先核对版本。")
                if materials.setdefault(meta["batch"], meta["materials"]) != meta["materials"]:
                    raise RemoteError("相同版本、相同批次的材料不一致，请先核对版本。")
            pending = {}
            for key, (meta, data) in entries.items():
                if key not in current:
                    pending[key] = (meta, data)
                elif current[key]["identity"] != meta["identity"]:
                    raise RemoteError("同一条实验记录的内容不一致，未覆盖已有数据。")
                elif "airflow_l_min" in meta:
                    if "airflow_l_min" not in current[key]:
                        # Fill a missing condition in the index only, preserving all original blobs.
                        pending[key] = (dict(current[key], airflow_l_min=meta["airflow_l_min"]), None)
                    elif current[key]["airflow_l_min"] != meta["airflow_l_min"]:
                        raise RemoteError("同一次实验的气流量不一致，未覆盖已有数据。")
            if not pending:
                return 0
            try:
                self._commit(version_id, name, current, pending, staged)
                return len(pending)
            except _ConcurrentWrite:
                if attempt:
                    raise

    def _commit(self, version_id, name, current, pending, staged):
        prefix = "runs/" + hashlib.sha256(version_id.encode()).hexdigest()
        changes = []
        updated = dict(current)
        for key, (meta, data) in pending.items():
            if data is None:
                updated[key] = meta
                continue
            # Retry a race without re-uploading blobs that are already present.
            if key not in staged:
                staged[key] = [self._store(data[offset:offset + PART_SIZE])
                               for offset in range(0, len(data), PART_SIZE)]
            updated[key] = dict(meta, parts=staged[key])
            for i, sha in enumerate(staged[key]):
                changes.append(dict(path=f"{prefix}/{key}/{i:03}.bin", type="blob", mode="100644", sha=sha))
        raw = _json(dict(id=version_id, runs=updated))
        _require(len(raw) <= INDEX_LIMIT)
        index = self._store(raw)
        changes.append(dict(path=prefix + "/index.json", type="blob", mode="100644", sha=index))
        catalog = self._catalog.copy()
        old_name = catalog.get(version_id, {}).get("name")
        catalog[version_id] = dict(name=old_name or name, count=len(updated), index=index)
        serialized = _json(catalog)
        _require(len(serialized) <= INDEX_LIMIT)
        changes.append(dict(path=CATALOG, type="blob", mode="100644", content=serialized.decode()))
        tree = self._create("trees", base_tree=self._base, tree=changes)
        commit = self._create("commits", message="Sync experiment records", tree=tree, parents=[self._head])
        self._private()
        self._request("/git/refs/heads/main", dict(sha=commit, force=False), method="PATCH")
        self._catalog = catalog
        self._loaded[version_id] = updated
