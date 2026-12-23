"""Exercise the anonymous updater using in-memory responses only."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import importlib.util
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import Request
from zipfile import ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("lab_updater", ROOT / "macos/update.py")
updater = importlib.util.module_from_spec(spec)
spec.loader.exec_module(updater)


class Response(BytesIO):
    status = 200


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="气味 更新 ", dir=ROOT / "tests")
        self.addCleanup(temp.cleanup)
        self.parent = Path(temp.name)
        self.current = self.parent / "当前实验"
        self.target = self.parent / "Odor_RatingPilot-macOS_v5.10.0"
        for name in ("config/config.json", "config/profiles/local.json", "data/session.json"):
            path = self.current / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"local")
        (self.current / "VERSION").write_bytes(b"5.9.0\r\n")
        self.calls = []
        self.release()
        builder = patch.object(updater, "build_opener")
        self.open = builder.start().return_value.open
        self.addCleanup(builder.stop)
        self.open.side_effect = self.simulate
        for mocker in (patch.object(updater, "ROOT", self.current),
                       patch.object(updater.time, "sleep"),
                       patch("subprocess.run", side_effect=AssertionError("Unexpected external command"))):
            mocker.start()
            self.addCleanup(mocker.stop)

    def release(self, version=b"5.10.0\n", extra=None):
        stream = BytesIO()
        with ZipFile(stream, "w") as archive:
            for name in ("run.py", "01_启动程序.command", "02_环境检查.command", "config/config.json",
                         "03_打包到实验室.command", "04_获取新版.command", "macos/launch.sh",
                         "macos/check.py", "macos/update.py", "app/storage.py"):
                archive.writestr("Odor_RatingPilot-macOS/" + name, b"fresh")
            if version is not None:
                archive.writestr("Odor_RatingPilot-macOS/VERSION", version)
            if extra is not None:
                archive.writestr(extra, b"bad")
        self.content = stream.getvalue()
        name = self.target.name + ".zip"
        self.asset = dict(name=name, id=12, size=len(self.content), state="uploaded",
                          browser_download_url=f"{updater.RELEASES}/download/v5.10.0/{name}",
                          digest="sha256:" + hashlib.sha256(self.content).hexdigest())
        self.meta = dict(tag_name="v5.10.0", prerelease=False, draft=False, assets=[self.asset])

    def simulate(self, request, timeout):
        self.assertGreater(timeout, 0)
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(set(k.lower() for k, _ in request.header_items()), {"accept", "user-agent"})
        url = request.full_url
        self.calls.append(url)
        if url == "https://api.github.com/repos/silentcaty/Odor_RatingPilot-macOS/releases/latest":
            return Response(json.dumps(self.meta).encode())
        self.assertIn(url, (self.asset["browser_download_url"], updater.API + "/assets/12"))
        return Response(self.content)

    def invoke(self, *args, expected=1):
        output = StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            self.assertEqual(updater.main(list(args)), expected, output.getvalue())
        self.assertFalse(list(self.parent.glob(".odor-update-*")))
        self.assertEqual([p.read_bytes() for p in self.current.rglob("*.json")], [b"local"] * 3)
        self.assertEqual((self.current / "VERSION").read_bytes(), b"5.9.0\r\n")
        return output.getvalue()

    def test_numeric_upgrade_to_new_sibling_preserves_local_data(self):
        with patch.dict(os.environ, {"PATH": "", "GH_TOKEN": "unused", "GITHUB_TOKEN": "unused"}):
            self.invoke(expected=0)
        self.assertEqual(self.calls, [updater.LATEST, self.asset["browser_download_url"]])
        self.assertEqual((self.target / "config/config.json").read_bytes(), b"fresh")
        self.assertFalse((self.target / "data").exists())
        for name in updater.LAUNCHERS:
            self.assertTrue(os.access(self.target / name, os.X_OK))
        self.assertFalse(os.access(self.target / "config/config.json", os.X_OK))
        self.assertFalse((self.target / "config/profiles/local.json").exists())
        self.assertEqual(set(self.parent.iterdir()), {self.current, self.target})

    def test_offline_or_rate_limited_offers_public_release_page(self):
        for status in (403, 404, 429):
            self.open.reset_mock()
            self.open.side_effect = HTTPError(updater.LATEST, status, "error", {}, BytesIO())
            message = self.invoke()
            self.assertIn(updater.RELEASES + "/latest", message)
            self.assertNotIn("auth login", message)
            self.assertEqual(self.open.call_count, 1)
        self.open.side_effect = URLError("private network details")
        message = self.invoke()
        self.assertIn("网络", message)
        self.assertNotIn("private network", message)
        self.assertFalse(self.target.exists())

    def test_retries_start_with_empty_file(self):
        self.open.side_effect = [Response(json.dumps(self.meta).encode()), Response(b"partial"),
                                 URLError("connection failed"), Response(self.content)]
        self.invoke(expected=0)
        self.assertEqual(self.open.call_count, 4)
        self.assertEqual(self.open.call_args_list[2][0][0].full_url, updater.API + "/assets/12")
        self.assertTrue((self.target / "run.py").exists())

    def test_local_proxy_disconnect_retries_without_changing_system_settings(self):
        local = "http://127.0.0.1:1234"
        for proxy, explicit, direct in ((local, False, True), (local, True, False),
                                        ("http://proxy.example:1234", False, False)):
            env = {"HTTPS_PROXY": proxy} if explicit else {}
            with self.subTest(proxy=proxy, explicit=explicit), patch.dict(os.environ, env, clear=True), \
                    patch.object(updater, "https_proxy", return_value=proxy), \
                    patch.object(updater, "ProxyHandler") as handler:
                self.open.side_effect = [URLError("connection reset"), Response(b"{}")]
                updater.fetch(updater.LATEST, BytesIO(), 100)
                self.assertEqual(handler.call_args_list[0][0][0], {"https": proxy})
                self.assertEqual(handler.call_args_list[1][0][0], {} if direct else {"https": proxy})
                self.assertEqual(dict(os.environ), env)

    def test_certificate_failure_never_retries_or_installs(self):
        self.open.side_effect = URLError(updater.ssl.SSLCertVerificationError("invalid"))
        self.assertIn("证书", self.invoke())
        self.assertEqual(self.open.call_count, 1)
        self.assertFalse(self.target.exists())

    def test_trusted_redirects_are_https_and_strip_proxy_header(self):
        redirect = updater.ReleaseRedirects().redirect_request
        req = Request(self.asset["browser_download_url"], headers={"Proxy-Authorization": "private"})
        good = "https://release-assets.githubusercontent.com/path?a=abc"
        follow = redirect(req, None, 302, "Found", {}, good)
        self.assertEqual(follow.full_url, good)
        self.assertFalse(follow.has_header("Proxy-authorization"))
        with self.assertRaises(ValueError):
            redirect(Request(updater.LATEST), None, 302, "Found", {}, good)
        for url in ("http://release-assets.githubusercontent.com/path", "https://other.example/asset",
                    "https://objects.githubusercontent.com@other.example/", "file:///local"):
            with self.assertRaises(ValueError):
                redirect(req, None, 302, "Found", {}, url)

    def test_response_limits_are_enforced_while_reading(self):
        self.open.side_effect = [Response(b"x" * (2 * 1024 * 1024 + 1))]
        self.assertIn("超过", self.invoke())
        self.open.side_effect = [Response(json.dumps(self.meta).encode()), Response(self.content + b"x")]
        self.assertIn("超过", self.invoke())
        self.assertFalse(self.target.exists())

    def test_no_downgrade_or_overwrite(self):
        for tag in ("v5.9.0", "v5.1.10"):
            self.meta["tag_name"] = tag
            self.asset["name"] = f"Odor_RatingPilot-macOS_{tag}.zip"
            self.asset["browser_download_url"] = f"{updater.RELEASES}/download/{tag}/{self.asset['name']}"
            self.invoke(expected=0)
        self.release()
        self.target.mkdir()
        self.invoke()
        self.assertFalse(list(self.target.iterdir()))
        saved = self.target / "existing"
        saved.write_bytes(b"keep")
        self.invoke()
        self.assertEqual(saved.read_bytes(), b"keep")
        self.assertEqual(self.calls, [updater.LATEST] * 4)

    def test_bad_metadata_prevents_download(self):
        for changes in ({"prerelease": True}, {"draft": True}, {"tag_name": "v1.2.3/.."},
                        {"tag_name": "v5.11.0-rc1"}, {"assets": []}, {"assets": [self.asset] * 2}):
            with patch.dict(self.meta, changes):
                self.invoke()
        for changes in ({"name": "../other.zip"}, {"digest": None}, {"state": "new"}, {"size": 0},
                        {"id": "123/.."}, {"id": False},
                        {"size": updater.LIMIT + 1}, {"browser_download_url": "https://other.example/file"}):
            with patch.dict(self.asset, changes):
                self.invoke()
        self.assertTrue(all(url == updater.LATEST for url in self.calls))
        self.assertFalse(self.target.exists())

    def test_tampering_truncation_or_wrong_version_never_installs(self):
        self.asset["digest"] = "sha256:" + "a" * 64
        self.assertIn("SHA256", self.invoke())
        self.content = self.content[:10]
        self.assertIn("下载不完整", self.invoke())
        for version in (b"5.9.1", None, b"v5.10.0"):
            self.release(version)
            self.assertIn("VERSION", self.invoke())
        self.assertFalse(self.target.exists())

    def test_interrupted_extraction_or_concurrent_update_leaves_no_partial_install(self):
        with patch.object(updater.shutil, "copyfileobj", side_effect=OSError("模拟磁盘已满")):
            self.invoke()
        self.assertEqual(list(self.parent.iterdir()), [self.current])
        verify = updater.verify

        def concurrent_install(*args):
            verify(*args)
            self.target.mkdir()
            (self.target / "other").write_bytes(b"keep")

        with patch.object(updater, "verify", side_effect=concurrent_install):
            self.invoke()
        self.assertEqual((self.target / "other").read_bytes(), b"keep")
        self.assertFalse((self.target / "run.py").exists())

    def test_unsafe_macos_paths_and_links_never_extract(self):
        link = ZipInfo("Odor_RatingPilot-macOS/link")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for extra in ("../x", "/bad", "other/run.py", link,
                      *("Odor_RatingPilot-macOS/" + suffix for suffix in
                        ("../../x", r"..\x", "./x", "C:/x", "file:stream", "NUL.txt", "run.py.", "RUN.PY"))):
            with self.subTest(name=getattr(extra, "filename", extra)):
                self.release(extra=extra)
                self.assertIn("不安全", self.invoke())
                self.assertEqual(list(self.parent.iterdir()), [self.current])

    def test_verify_only_uses_local_zip_and_supplied_checksum(self):
        package = self.parent / self.asset["name"]
        package.write_bytes(self.content)
        args = ["--verify", str(package), "--sha256"]
        self.invoke(*args, self.asset["digest"].split(":")[1], expected=0)
        self.invoke(*args, "0" * 64)
        self.assertFalse(self.calls)
        self.assertEqual(set(self.parent.iterdir()), {self.current, package})
