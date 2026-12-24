"""Two local histories, no network, production files, GUI or device access."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import paired
from paired import git, mirror, check_pair, snapshot, WIN, MAC


class PairedTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()

    def project(self, name):
        root = self.root / name
        root.mkdir()
        git(root, "init", "-q", "-b", "main")
        git(root, "config", "core.autocrlf", "false")
        git(root, "config", "user.email", "test@example.invalid")
        git(root, "config", "user.name", "test")
        for file in (*paired.PUBLIC_CONFIG, "app/experiment.py", "run.py", "tests/test_shared_a.py"):
            path = root / file
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(b"initial")
        (root / "README.md").write_bytes(name.encode())
        (root / "VERSION").write_bytes(b"5.4.0\n")
        (root / "CHANGELOG.md").write_bytes(b"# Log\n\n## v5.4.0\n\n" + name.encode() + b"\n")
        git(root, "add", "--", "app", "config", "tests", "run.py", "README.md", "VERSION", "CHANGELOG.md")
        git(root, "commit", "-qm", "v5.4.0")
        git(root, "tag", "v5.4.0")
        return root

    def update(self, root):
        (root / "VERSION").write_bytes(b"5.4.1\n")
        (root / "CHANGELOG.md").write_bytes(b"# Log\n\n## v5.4.1\n\nNew\n\n## v5.4.0\n\nPrevious\n")
        (root / "app/experiment.py").write_bytes(b"updated")
        (root / "app/score.py").write_bytes(b"new")
        git(root, "add", "--", "VERSION", "CHANGELOG.md", "app")
        git(root, "commit", "-qm", "v5.4.1")
        (root / "config/config.json").write_bytes(b"PRIVATE")
        (root / "app/local.py").write_bytes(b"PRIVATE")

    def verify_direction(self, source, dest):
        root, peer = self.project(source), self.project(dest)
        self.update(root)
        mirror(root, peer, "v5.4.1")
        check_pair(root, peer, "v5.4.1")
        self.assertEqual(git(peer, "log", "-1", "--format=%B"), "v5.4.1")
        self.assertEqual(git(peer, "show", "HEAD:README.md"), dest)
        self.assertIn("New\n\n## v5.4.0\n\n" + dest, git(peer, "show", "HEAD:CHANGELOG.md"))
        self.assertFalse((peer / "config/config.json").exists())
        self.assertFalse((peer / "app/local.py").exists())
        self.assertEqual(git(peer, "status", "--porcelain"), "")

    def test_win_to_mac(self):
        self.verify_direction(WIN, MAC)

    def test_mac_to_win(self):
        self.verify_direction(MAC, WIN)

    def test_peer_change_blocks_copy(self):
        source, dest = self.project(MAC), self.project(WIN)
        self.update(source)
        (dest / "run.py").write_bytes(b"independent")
        git(dest, "commit", "-qam", "v5.4.0")
        before = git(dest, "rev-parse", "HEAD")
        with self.assertRaises(ValueError):
            mirror(source, dest, "v5.4.1")
        with self.assertRaisesRegex(ValueError, "run.py"):
            paired.require_equal(snapshot(source, "HEAD^"), snapshot(dest))
        self.assertEqual(git(dest, "rev-parse", "HEAD"), before)
        self.assertEqual(git(dest, "status", "--porcelain"), "")

    def test_configuration_outside_builtins_refused(self):
        with patch.object(paired, "git", return_value=b"100644 blob oid\tconfig/config.json\0"):
            with self.assertRaisesRegex(ValueError, "config.json"):
                snapshot(None)

    def test_unrelated_origin_refused(self):
        with self.assertRaises(ValueError):
            paired.url("other")
        with patch.object(paired, "git", side_effect=["main", paired.url(MAC)]):
            with self.assertRaises(ValueError):
                paired.check_repo(self.root, WIN)
