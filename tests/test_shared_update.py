"""Exercise both launcher paths with simulated releases. No network or hardware."""
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
import auto_update as auto


class StartupUpdateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        platform = "macos" if (ROOT / "macos").exists() else "windows"
        self.release = auto._load(ROOT / platform / "update.py")
        self.release.https_proxy = lambda: None
        self.ext = "command" if platform == "macos" else "cmd"
        self.original = {"VERSION": b"5.5.0\n", "run.py": b"# old", "app/workbench.py": b"# old",
                         "config/config.json": b"personal", "config/profiles/original.json": b"old",
                         "config/profiles/custom.json": b"custom", "config/profiles/已删除/old.json": b"x",
                         "data/version/p/session.json": b"real", "data/演示/p/session.json": b"demo",
                         "设备检查记录/test.csv": b"local", ".venv/example.py": b"unchanged"}
        if self.ext == "command":
            self.original["macos/launch.sh"] = b"old"
        for name, value in self.original.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(value)
        for p in (patch.object(auto, "_load", return_value=self.release),
                  patch.dict(os.environ, ODOR_SKIP_UPDATE="0")):
            p.start()
            self.addCleanup(p.stop)

    def simulate(self, tag="v5.6.0", extra=None):
        files = {"VERSION": tag[1:], "run.py": "def main(): return 55\n", "app/auto_update.py": "# new",
                 "app/workbench.py": "# new", "app/experiment.py": "# new", "config/defaults.json": "{}",
                 "config/config.json": "default", "config/profiles/original.json": "default",
                 "config/profiles/demo20.json": "demo"}
        for launcher in ("01_启动程序", "02_环境检查", "03_打包到实验室", "04_获取新版"):
            files[f"{launcher}.{self.ext}"] = "new"
        if self.ext == "command":
            files.update({"macos/launch.sh": "new", "macos/check.py": "", "macos/update.py": "",
                          "app/storage.py": ""})
        files.update(extra or {})
        raw = BytesIO()
        with ZipFile(raw, "w") as z:
            for name, value in files.items():
                z.writestr(f"{self.release.PROJECT}/{name}", value)
        payload = raw.getvalue()
        asset = dict(name=f"{self.release.PROJECT}_{tag}.zip", size=len(payload),
                     digest="sha256:" + hashlib.sha256(payload).hexdigest(), id=1,
                     browser_download_url="mock")
        self.release.latest = Mock(return_value=(tag, asset))
        self.release.fetch = Mock(side_effect=lambda url, f, size, alt: f.write(payload))
        return asset

    def unchanged(self):
        for name, value in self.original.items():
            self.assertEqual((self.root / name).read_bytes(), value, name)
        self.assertFalse((self.root / auto.PENDING).exists())

    def test_zip_install_runs_new_console_exactly_once_and_keeps_all_local_settings(self):
        self.simulate()
        self.assertEqual(auto.launch(self.root, True, self.fail), 55)
        self.release.latest.assert_called_once()
        self.assertEqual((self.root / "VERSION").read_bytes(), b"5.6.0")
        self.assertEqual((self.root / "app/workbench.py").read_bytes(), b"# new")
        for name, value in self.original.items():
            if name not in ("run.py", "VERSION", "app/workbench.py", "macos/launch.sh"):
                self.assertEqual((self.root / name).read_bytes(), value)
        self.assertEqual((self.root / "config/profiles/demo20.json").read_bytes(), b"demo")
        self.assertFalse((self.root / auto.PENDING).exists())
        if self.ext == "command" and os.name != "nt":
            self.assertTrue(os.access(self.root / "macos/launch.sh", os.X_OK))

    def test_no_downgrade_no_update_when_offline_or_explicitly_disabled(self):
        for version in ("v5.5.0", "v5.4.9"):
            self.simulate(version)
            self.assertFalse(auto.update(self.root))
            self.release.fetch.assert_not_called()
        self.simulate()
        with patch.dict(os.environ, ODOR_SKIP_UPDATE="1"):
            self.assertEqual(auto.launch(self.root, True, lambda: 9), 9)
            self.release.latest.assert_not_called()
        self.release.latest.side_effect = TimeoutError()
        self.assertEqual(auto.launch(self.root, True, lambda: 9), 9)
        self.unchanged()

    def test_other_console_or_experiment_shares_lock_and_never_runs_an_update(self):
        with patch.object(auto, "update", return_value=False) as check:
            for console in (False, True):
                self.assertEqual(auto.launch(self.root, console,
                                 lambda: auto.launch(self.root, True, lambda: 12)), 12)
                self.assertEqual(check.call_count, int(console))
            with (self.root / ".odor-runtime.lock").open("a+b") as writer:
                self.assertTrue(auto._lock(writer, exclusive=True))
                self.assertEqual(auto.launch(self.root, False, self.fail), 1)

    def test_slow_local_forwarder_but_no_explicit_or_remote_proxy_allows_direct_retry(self):
        local = "http://127.0.0.1:7890"
        for proxy, env, retry in ((local, "", True), (local, local, False),
                                  ("https://proxy.example", "", False)):
            self.release.https_proxy = Mock(return_value=proxy)
            with patch.dict(os.environ, HTTPS_PROXY=env), patch.object(
                    auto, "_online", side_effect=[auto.concurrent.futures.TimeoutError(), "ok"]) as call:
                if retry:
                    self.assertEqual(auto._latest(self.release), "ok")
                else:
                    with self.assertRaises(auto.concurrent.futures.TimeoutError):
                        auto._latest(self.release)
                self.assertEqual(call.call_count, 1 + int(retry))

    def test_tampered_digest_unexpected_data_and_unsafe_paths_block_install(self):
        self.simulate()["digest"] = "sha256:" + "0" * 64
        with self.assertRaises(ValueError):
            auto.update(self.root)
        for name in ("data/version/p/session.json", "config/profiles/custom.json", "app/../run.py"):
            self.simulate(extra={name: "tampered"})
            with self.assertRaises(ValueError):
                auto.update(self.root)
            self.unchanged()

    def test_failed_replace_rolls_back_the_whole_set(self):
        self.simulate()
        replace = Path.replace

        def fail_on_last(path, dest):
            if dest.name == "VERSION":
                raise PermissionError("locked")
            return replace(path, dest)

        with patch.object(Path, "replace", fail_on_last), self.assertRaises(PermissionError):
            auto.update(self.root)
        self.unchanged()
        self.assertFalse((self.root / "config/profiles/demo20.json").exists())

    def test_restart_after_interruption_recovers_before_running_even_when_offline(self):
        pending = self.root / auto.PENDING
        (pending / "app").mkdir(parents=True)
        (pending / "app/workbench.py").write_bytes(b"# old")
        (self.root / "app/workbench.py").write_bytes(b"# half installed")
        (pending / "journal.json").write_text(json.dumps({"app/workbench.py": True}), encoding="utf-8")
        with patch.dict(os.environ, ODOR_SKIP_UPDATE="1"), patch.object(
                auto.runpy, "run_path", return_value={"main": self.unchanged}):
            auto.launch(self.root, True, self.fail)

    def test_checkout_updates_only_through_git_and_only_after_checking_release_tag(self):
        self.simulate()
        (self.root / ".git").mkdir()
        with patch.object(auto, "_fast_forward", side_effect=ValueError) as pull:
            self.assertEqual(auto.launch(self.root, True, lambda: 10), 10)
            pull.assert_called_once_with(self.root, self.release.PROJECT, "v5.6.0")
            self.release.fetch.assert_not_called()
        self.unchanged()
        paired = Mock()
        paired.git.side_effect = ["latest", "different"]
        with patch.object(auto, "_load", return_value=paired), patch.object(auto.subprocess, "run"):
            with self.assertRaises(ValueError):
                auto._fast_forward(self.root, self.release.PROJECT, "v5.6.0")
        self.assertEqual(paired.git.call_count, 2)
