"""Test the maintainer's publication checks without Git, credentials or a network."""
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import publish


class PublishTests(unittest.TestCase):
    def setUp(self):
        self.repo = dict(id=1508837021, full_name="silentcaty/Odor_RatingPilot-macOS", private=False,
                         visibility="public", default_branch="main", permissions={"push": True})
        self.owner = "silentcaty"
        self.commit = "a" * 40
        self.tag = "v1.2.3"
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.package = Path(folder.name) / "Odor_RatingPilot-macOS_v1.2.3.zip"
        self.package.write_bytes(b"offline fixture")
        self.digest = "sha256:" + sha256(self.package.read_bytes()).hexdigest()
        self.release = dict(tag_name=self.tag, draft=False, prerelease=False, html_url="test",
                            assets=[dict(name=self.package.name, digest=self.digest,
                                         size=self.package.stat().st_size)])
        self.previous = []
        self.writes = []

    def command(self, *args, **kwargs):
        if args[1] == "api":
            root = "repos/silentcaty/Odor_RatingPilot-macOS"
            return json.dumps({
                "user": {"login": self.owner},
                root: self.repo,
                root + "/releases?per_page=100": self.previous,
                root + "/releases/latest": self.release,
                root + "/git/ref/heads/main": {"object": {"sha": self.commit}},
                root + "/git/ref/tags/" + self.tag: {"object": {"sha": self.commit}},
            }[args[-1]])
        if args[:2] == ("git", "rev-parse"):
            return self.commit
        self.writes.append(args)
        return ""

    def invoke(self):
        with patch.object(publish.shutil, "which", return_value=sys.executable), \
                patch.object(publish, "run", side_effect=self.command), \
                patch.object(publish, "check_local", return_value=self.commit), redirect_stdout(StringIO()):
            publish.publish(self.tag, self.commit, self.package, self.digest, self.package.with_suffix(".md"))

    def test_local_commit_message_must_be_only_the_current_tag(self):
        answers = {
            ("branch", "--show-current"): "main",
            ("status", "--porcelain"): "",
            ("ls-files", "-ci", "--exclude-standard"): "",
            ("remote", "get-url", "--push", "--all", "origin"): publish.URL,
            ("rev-parse", "HEAD"): self.commit,
            ("tag", "--list", self.tag): "",
        }
        message = ("log", "-1", "--format=%B", self.commit)
        with patch.object(publish, "git", side_effect=lambda *args: answers[args]):
            answers[message] = self.tag
            self.assertEqual(publish.check_local(self.tag), self.commit)
            for text in ("1.2.3", "v1.2.4", "v1.2.3 修复", "v1.2.3\n\n更新说明"):
                with self.subTest(text=text), self.assertRaisesRegex(ValueError, "提交信息"):
                    answers[message] = text
                    publish.check_local(self.tag)

    def test_only_pushes_main_and_exact_tag_and_creates_release(self):
        self.invoke()
        push, create = self.writes
        self.assertEqual(push[5:], ("push", "--atomic", "-u", "origin", "main:refs/heads/main",
                                    "refs/tags/v1.2.3:refs/tags/v1.2.3"))
        self.assertEqual(create[1:8], ("release", "create", self.tag, str(self.package),
                                       "--repo", "silentcaty/Odor_RatingPilot-macOS", "--verify-tag"))

    def test_wrong_account_cannot_publish(self):
        self.owner = "someone-else"
        with self.assertRaises(ValueError):
            self.invoke()
        self.assertFalse(self.writes)

    def test_wrong_private_or_read_only_repo_never_written(self):
        expected = self.repo
        for change in (dict(id=1), dict(full_name="silentcaty/olfactometer-control"),
                       dict(private=True, visibility="private"), dict(private=True),
                       dict(visibility="internal"), dict(default_branch="other"),
                       dict(permissions={"push": False})):
            with self.subTest(change=change):
                self.repo = dict(expected, **change)
                with self.assertRaises(ValueError):
                    self.invoke()
                self.assertFalse(self.writes)

    def test_retry_does_not_replace_existing_release_or_asset(self):
        self.previous = [self.release]
        self.invoke()
        self.assertEqual(len(self.writes), 1)
        self.assertIn("push", self.writes[0])
        self.writes.clear()
        self.release["assets"][0]["digest"] = "sha256:" + "0" * 64
        with self.assertRaises(ValueError):
            self.invoke()
        self.assertFalse(self.writes)

    def test_newer_published_version_blocks_downgrade(self):
        self.previous = [dict(self.release, tag_name="v1.10.0")]
        with self.assertRaises(ValueError):
            self.invoke()
        self.assertFalse(self.writes)
