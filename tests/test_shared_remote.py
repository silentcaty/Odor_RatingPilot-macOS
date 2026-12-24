"""Synthetic transfers only. No GitHub credentials, hardware, network, or experiment files."""
import base64
import hashlib
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import data_remote as remote
from data_remote import DataRemote, RemoteError


def sample(data=b"sample", **changes):
    meta = dict(sha256=hashlib.sha256(data).hexdigest(), origin="f" * 32, size=len(data),
                identity="b" * 64, materials="c" * 64, batch="I")
    meta.update(changes)
    return meta, data


KEY = "d" * 64
SECOND = "e" * 64


class MemoryRemote(DataRemote):
    """Only main is visible. Unattached objects survive a failed ref update."""
    def __init__(self):
        super().__init__("fake")
        self.repo = dict(id=remote.REPOSITORY_ID, full_name=remote.REPOSITORY, private=True,
                         visibility="private", default_branch="main")
        self.head = "a" * 40
        self.tree = "b" * 40
        self.files = {"README.md": "c" * 40}
        self.blobs = {}
        self.requests = []
        self.commits = 0
        self.race = None

    def _request(self, path, payload=None, *, method="GET", raw=False, limit=remote.INDEX_LIMIT):
        self.requests.append((method, path))
        if path == "":
            return self.repo
        if path == "/git/ref/heads/main":
            return {"object": {"type": "commit", "sha": self.head}}
        if path == "/git/commits/" + self.head:
            return dict(tree=dict(sha=self.tree))
        if path == "/git/trees/" + self.tree:
            root = [dict(path=k, sha=v, type="blob", mode="100644") for k, v in self.files.items()
                    if "/" not in k]
            if any(k.startswith("runs/") for k in self.files):
                root.append(dict(path="runs", type="tree"))
            return dict(truncated=False, tree=root)
        if path.startswith("/git/blobs/"):
            assert raw and method == "GET"
            return self.blobs[path.split("/")[-1]][:limit + 1]
        if path == "/git/blobs":
            assert method == "POST" and payload["encoding"] == "base64"
            return dict(sha=self.save(base64.b64decode(payload["content"])))
        if path == "/git/trees":
            assert method == "POST" and payload["base_tree"] == self.tree
            self.staged = self.files.copy()
            for entry in payload["tree"]:
                assert entry["type"] == "blob" and entry["mode"] == "100644"
                sha = self.save(entry["content"].encode()) if "content" in entry else entry["sha"]
                self.staged[entry["path"]] = sha
            return dict(sha="f" * 40)
        if path == "/git/commits":
            assert method == "POST" and payload["parents"] == [self.head] and payload["tree"] == "f" * 40
            return dict(sha="1" * 40)
        if path == "/git/refs/heads/main":
            assert method == "PATCH" and payload == dict(sha="1" * 40, force=False)
            if self.race:
                callback, self.race = self.race, None
                callback()
                raise remote._ConcurrentWrite("concurrent writer")
            self.commits += 1
            self.head = f"{self.commits:040x}"
            self.tree = f"{self.commits + 100:040x}"
            self.files = self.staged
            return {}
        raise AssertionError(path)

    def save(self, data):
        oid = hashlib.sha256(data).hexdigest()[:40]
        self.blobs[oid] = data
        return oid


class TransferTests(unittest.TestCase):
    def setUp(self):
        self.db = MemoryRemote()

    @patch.object(remote, "PART_SIZE", 3)
    def test_roundtrip_two_versions_chunking_and_lazy_reads(self):
        db = self.db
        meta, data = sample(table="8" * 64)
        self.assertEqual(db.versions(), [])
        self.assertEqual(db.upload("v1", "测试", {KEY: (meta, data)}), 1)
        self.assertEqual(db.upload("v2", "测试", {SECOND: sample(b"other")}), 1)
        self.assertIn("README.md", db.files)
        self.assertEqual(sum(k.endswith(".bin") for k in db.files), 4)
        self.assertNotIn("测试", "".join(db.files))
        db.requests.clear()
        self.assertEqual(db.versions(), [dict(id="v1", name="测试", count=1),
                                         dict(id="v2", name="测试", count=1)])
        self.assertEqual(db.index("v1"), {KEY: meta})
        self.assertEqual(db.index("unlisted"), {})
        self.assertEqual(sum("/git/blobs/" in url for _, url in db.requests), 2)
        self.assertEqual(db.download("v1", KEY, meta), data)
        self.assertEqual(db.commits, 2)
        with self.assertRaises(RemoteError):
            db.download("v2", KEY, meta)

    def test_identical_identity_is_not_uploaded_again(self):
        db = self.db
        db.upload("v1", "v1", {KEY: sample()})
        db.requests.clear()
        self.assertEqual(db.upload("v1", "v1", {KEY: sample(b"rezipped", origin="3" * 32)}), 0)
        self.assertTrue(all(method == "GET" for method, _ in db.requests))
        self.assertEqual(db.commits, 1)

    def test_conflicting_run_or_materials_reject_whole_selection(self):
        db = self.db
        db.upload("v1", "v1", {KEY: sample(table="9" * 64)})
        for items in ({KEY: sample(identity="d" * 64), SECOND: sample()},
                      {SECOND: sample(materials="1" * 64)},
                      {SECOND: sample(batch="II", table="1" * 64)}):
            db.requests.clear()
            with self.assertRaises(RemoteError):
                db.upload("v1", "v1", items)
            self.assertTrue(all(method == "GET" for method, _ in db.requests))
        self.assertEqual(db.commits, 1)

    def test_retry_concurrent_upload_preserves_both_runs(self):
        db = self.db
        db.race = lambda: db.upload("v1", "v1", {SECOND: sample(b"other", identity="2" * 64)})
        self.assertEqual(db.upload("v1", "v1", {KEY: sample()}), 1)
        self.assertEqual(db.versions(), [dict(id="v1", name="v1", count=2)])
        self.assertEqual(set(db.index("v1")), {KEY, SECOND})
        self.assertEqual(db.commits, 2)

    def test_retry_concurrent_identical_upload(self):
        db = self.db
        db.race = lambda: db.upload("v1", "v1", {KEY: sample()})
        self.assertEqual(db.upload("v1", "v1", {KEY: sample()}), 0)
        self.assertEqual(db.commits, 1)

    def test_pinned_private_repository_required_before_transfers(self):
        for invalid in (dict(id=1), dict(private=False), dict(visibility="public"),
                        dict(full_name="silentcaty/Odor_RatingPilot"), dict(default_branch="other")):
            db = MemoryRemote()
            db.repo.update(invalid)
            with self.assertRaises(RemoteError):
                db.upload("v1", "v1", {KEY: sample()})
            self.assertEqual(db.requests, [("GET", "")])
            with self.assertRaises(RemoteError):
                db.versions()

    def test_wrong_hash_size_and_untrusted_metadata(self):
        db = self.db
        for bad in (dict(batch="../"), dict(sha256="3" * 64), dict(size=remote.MAX_SIZE + 1),
                    dict(table=""), dict(token="unwanted"), dict(origin=""), dict(size=True)):
            with self.assertRaises(RemoteError):
                db.upload("v1", "v1", {KEY: sample(**bad)})
        for profile, key in (("../", KEY), ("v1", "../")):
            with self.assertRaises(RemoteError):
                db.upload(profile, "v1", {key: sample()})
        self.assertFalse(db.requests)
        db.upload("v1", "v1", {KEY: sample()})
        meta = db.index("v1")[KEY]
        db.blobs[next(sha for k, sha in db.files.items() if k.endswith(".bin"))] = b"change"
        with self.assertRaises(RemoteError):
            db.download("v1", KEY, meta)
        with self.assertRaises(RemoteError):
            db.download("v1", KEY, dict(meta, size=1))

    def test_missing_or_invalid_catalog_never_replaced(self):
        db = self.db
        db.upload("v1", "v1", {KEY: sample()})
        catalog = db.files[remote.CATALOG]
        db.blobs[catalog] = json.dumps({"v1": {"index": "../../other"}}).encode()
        with self.assertRaises(RemoteError):
            db.versions()
        del db.files[remote.CATALOG]
        with self.assertRaises(RemoteError):
            db.upload("v1", "v1", {SECOND: sample()})
        self.assertEqual(db.commits, 1)


class CredentialsTests(unittest.TestCase):
    @patch.dict(remote.os.environ, {"HTTPS_PROXY": ""})
    @patch.object(remote, "monotonic", side_effect=[0, 5, 6, 7])
    @patch.object(remote, "build_opener")
    def test_slow_successful_proxy_remains_available_if_direct_read_fails(self, build, clock):
        db = DataRemote("fake")
        proxy = {"https": "http://127.0.0.1:7890"}
        db._proxies = proxy
        ok = build.return_value.open.return_value
        response = ok.__enter__.return_value
        response.status, response.read.return_value = 200, b"{}"
        build.return_value.open.side_effect = [ok, TimeoutError(), ok]
        self.assertEqual(db._request(""), {})
        self.assertEqual(db._request(""), {})
        self.assertEqual(db._proxies, proxy)
        self.assertEqual(build.return_value.open.call_count, 3)

    @patch.dict(remote.os.environ, {"HTTPS_PROXY": ""})
    @patch.object(remote, "build_opener")
    def test_slow_desktop_proxy_falls_back_only_for_reads(self, build):
        db = DataRemote("fake")
        db._proxies = {"https": "http://127.0.0.1:7890"}
        response = build.return_value.open.return_value.__enter__.return_value
        response.status, response.read.return_value = 200, b"{}"
        build.return_value.open.side_effect = [TimeoutError(), build.return_value.open.return_value]
        self.assertEqual(db._request(""), {})
        self.assertEqual(db._proxies, {})
        self.assertEqual([c.kwargs["timeout"] for c in build.return_value.open.call_args_list], [2.5, 30])
        db._proxies = {"https": "http://127.0.0.1:7890"}
        build.return_value.open.side_effect = TimeoutError()
        with self.assertRaises(RemoteError):
            db._request("/git/blobs", {}, method="POST")
        self.assertEqual(build.return_value.open.call_count, 3)

    @patch.dict(remote.os.environ, {"ODOR_DATA_TOKEN": "from_env"})
    @patch.object(remote.subprocess, "run")
    def test_precedence_and_no_interactive_login(self, run):
        self.assertEqual(remote._credential("entered"), "entered")
        self.assertEqual(remote._credential(""), "from_env")
        run.assert_not_called()
        with patch.dict(remote.os.environ, {"ODOR_DATA_TOKEN": ""}), \
                patch.object(remote.shutil, "which", return_value=sys.executable):
            run.return_value.returncode = 0
            run.return_value.stdout = b"from_cli\n"
            self.assertEqual(remote._credential(""), "from_cli")
            self.assertEqual(run.call_args[0][0][1:], ["auth", "token", "--hostname", "github.com"])
        with self.assertRaises(RemoteError):
            remote._credential("bad\nheader")

    @patch.object(remote, "build_opener")
    def test_denies_redirects_and_redacts_errors(self, build):
        db = DataRemote("fake_secret")
        for code in (301, 401, 403, 404, 500):
            error = HTTPError(remote.API, code, "fake_secret", {}, io.BytesIO(b"secret_response"))
            build.return_value.open.side_effect = error
            with self.assertRaises(RemoteError) as caught:
                db.versions()
            self.assertNotIn("secret", str(caught.exception))
            req = build.return_value.open.call_args[0][0]
            self.assertEqual(req.full_url, remote.API)
            self.assertNotIn("Authorization", req.headers)
            self.assertEqual(req.unredirected_hdrs["Authorization"], "Bearer fake_secret")
            self.assertIsNone(remote._NoRedirect().redirect_request(req, None, code, "", {}, "https://other"))


if __name__ == "__main__":
    unittest.main()
