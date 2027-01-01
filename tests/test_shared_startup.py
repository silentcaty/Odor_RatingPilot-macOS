"""Startup stays responsive without a live network, serial device or real profile."""
import os
from pathlib import Path
import plistlib
import struct
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from qt_compat import C, G, W
import auto_update
import desktop_entry as entry
from launch_art import DURATION, R, draw_logo
import startup


class LogoTests(unittest.TestCase):
    @staticmethod
    def render(t):
        image = G.QImage(1200, 813, G.QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(C.Qt.GlobalColor.white)
        with_painter = G.QPainter(image)
        try:
            with_painter.setRenderHint(G.QPainter.RenderHint.Antialiasing)
            draw_logo(with_painter, R(0, 0, 1200, 813), t)
        finally:
            with_painter.end()
        return image

    def test_eyes_wisps_liquid_and_late_lettering_move_then_settle(self):
        start, sniff, done = map(self.render, (0, 1.03, DURATION))
        self.assertEqual(done, self.render(DURATION + 12))
        for r in ((28, 317, 93, 125), (234, 298, 141, 135), (342, 573, 53, 128)):
            self.assertNotEqual(start.copy(*r), sniff.copy(*r))
        for y, h in ((40, 175), (237, 180)):
            self.assertNotEqual(start.copy(421, y, 770, h), sniff.copy(421, y, 770, h))
        for y in (430, 690):
            self.assertEqual(start.copy(421, y, 570, 160), sniff.copy(421, y, 570, 160))
            self.assertNotEqual(start.copy(421, y, 570, 160), done.copy(421, y, 570, 160))

    def test_app_icons_have_transparent_corners_and_multiple_resolutions(self):
        image = entry.icon_image(128)
        self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
        self.assertEqual(image.pixelColor(65, 65).alpha(), 255)
        ico = entry._ico()
        self.assertEqual(struct.unpack_from("<HHH", ico), (0, 1, 7))
        for i, side in enumerate((16, 24, 32, 48, 64, 128, 256)):
            size, offset = struct.unpack_from("<II", ico, 6 + i * 16 + 8)
            self.assertEqual(G.QImage.fromData(bytes(ico[offset:offset+size])).width(), side)

    def test_finder_uses_a_path_argument_not_generated_shell_code(self):
        self.assertIn("stringByDeletingLastPathComponent", entry._FINDER)
        self.assertIn('stringByAppendingPathComponent:"macos/launch.sh"', entry._FINDER)
        self.assertIn('setArguments:{scriptPath, "console"}', entry._FINDER)
        self.assertNotIn("do shell script", entry._FINDER)

    @unittest.skipUnless(sys.platform == "darwin", "Requires the macOS applet runtime")
    def test_finder_bundle_is_native_signed_and_preserves_other_apps(self):
        with tempfile.TemporaryDirectory(prefix="气味 空格 ") as folder:
            root = Path(folder)
            (root / "macos").mkdir()
            (root / "macos/launch.sh").touch()
            (root / "run.py").touch()
            app = entry.ensure_launcher(root)
            contents = app / "Contents"
            plist = plistlib.loads((contents / "Info.plist").read_bytes())
            executable = contents / "MacOS" / plist["CFBundleExecutable"]
            self.assertFalse(executable.read_bytes().startswith(b"#!"))
            self.assertTrue(plist["NSDocumentsFolderUsageDescription"])
            self.assertTrue((contents / "Resources/Scripts/main.scpt").is_file())
            subprocess.run(["/usr/bin/codesign", "--verify", str(app)], check=True)
            icon = (contents / "Resources" / plist["CFBundleIconFile"]).read_bytes()
            self.assertEqual(struct.unpack_from(">4sI", icon), (b"icns", len(icon)))
            if os.name == "posix":
                self.assertTrue(os.access(executable, os.X_OK))
            (contents / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "other"}))
            with self.assertRaises(FileExistsError):
                entry.ensure_launcher(root, repair=True)
            self.assertIn(b"other", (contents / "Info.plist").read_bytes())

    @unittest.skipUnless(sys.platform == "darwin", "Requires the macOS applet runtime")
    def test_finder_upgrades_legacy_once_and_keeps_it_if_build_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root / "macos").mkdir()
            (root / "macos/launch.sh").touch()
            (root / "run.py").touch()
            bundle = root / (entry.NAME + ".app")
            contents = bundle / "Contents"
            script = contents / "MacOS/OdorRatingPilot"
            script.parent.mkdir(parents=True)
            script.write_bytes(b"#!/bin/bash\n")
            meta = dict(CFBundleIdentifier=entry.IDENTIFIER, CFBundleVersion="1",
                        CFBundleExecutable=script.name)
            (contents / "Info.plist").write_bytes(plistlib.dumps(meta))
            with patch.object(entry, "_compile_mac", side_effect=OSError("compile")):
                self.assertFalse(entry.try_launcher(root))
            self.assertEqual(script.read_bytes(), b"#!/bin/bash\n")
            self.assertEqual(entry.ensure_launcher(root), bundle)
            self.assertEqual(entry._mac_version(bundle), entry._MAC_VERSION)
            with patch.object(entry, "_compile_mac") as compile_mac:
                self.assertEqual(entry.ensure_launcher(root), bundle)
                compile_mac.assert_not_called()
            extra = contents / "my-file"
            extra.write_bytes(b"keep")
            with self.assertRaises(FileExistsError):
                entry.ensure_launcher(root, repair=True)
            self.assertEqual(extra.read_bytes(), b"keep")

    def test_missing_shell_component_does_not_block_console(self):
        with patch.object(entry, "ensure_launcher", side_effect=ImportError("shell missing")):
            self.assertFalse(entry.try_launcher(ROOT))


class OpeningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = W.QApplication.instance() or W.QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        (self.root / "VERSION").write_text("5.10.0", encoding="utf-8")
        self.addCleanup(self.app.setQuitOnLastWindowClosed, self.app.quitOnLastWindowClosed())
        self.app.setQuitOnLastWindowClosed(False)
        override = patch.dict(os.environ, ODOR_REDUCED_MOTION="0", ODOR_SKIP_UPDATE="0")
        override.start()
        self.addCleanup(override.stop)
        self.panel = startup.Opening(self.root)
        self.addCleanup(self.panel.deleteLater)
        self.addCleanup(self.panel.hide)
        shortcut = patch.object(startup, "try_launcher", return_value=True)
        self.shortcut = shortcut.start()
        self.addCleanup(shortcut.stop)

    def test_skip_is_immediate_but_does_not_bypass_the_check(self):
        release = threading.Event()
        log = []

        def check(notify):
            notify("正在检查更新")
            log.append(("check", threading.current_thread() is threading.main_thread()))
            if not release.wait(4):
                raise RuntimeError("UI did not respond")
            log.append(("checked", self.panel.skipped))
            return True

        def click():
            event = SimpleNamespace(button=lambda: C.Qt.MouseButton.LeftButton, accept=lambda: None)
            self.panel.mousePressEvent(event)
            C.QTimer.singleShot(30, release.set)

        C.QTimer.singleShot(20, click)
        self.assertTrue(self.panel.during(check))
        self.assertEqual(log, [("check", False), ("checked", True)])
        self.shortcut.assert_called_once_with(self.root)

    def test_skip_keys_and_reduced_motion(self):
        for key in (C.Qt.Key.Key_Space, C.Qt.Key.Key_Return, C.Qt.Key.Key_Escape):
            self.panel.skipped = False
            self.panel.keyPressEvent(SimpleNamespace(key=lambda: key, accept=lambda: None))
            self.assertTrue(self.panel.skipped)
        with patch.dict(os.environ, ODOR_REDUCED_MOTION="1"):
            self.assertTrue(startup.reduced_motion())

    def test_close_while_waiting_finishes_worker_without_opening_console(self):
        done = threading.Event()
        C.QTimer.singleShot(5, self.panel.close)
        C.QTimer.singleShot(30, done.set)
        with self.assertRaises(startup.Cancelled):
            self.panel.during(lambda notify: done.wait(2))
        self.assertTrue(done.is_set())

    def test_check_failure_can_open_offline_but_update_in_progress_blocks(self):
        self.panel.skip()
        main = Mock(return_value=17)
        with patch.object(auto_update, "update", side_effect=TimeoutError()):
            self.assertEqual(auto_update.launch(self.root, True, main, prepare=self.panel.during), 17)
        main.assert_called_once_with()
        with (self.root / ".odor-runtime.lock").open("a+b") as held:
            self.assertTrue(auto_update._lock(held, exclusive=True))
            self.assertEqual(auto_update.launch(self.root, True, main, prepare=self.panel.during), 1)
        main.assert_called_once_with()

    def test_upgrade_dispatch_runs_once_on_the_main_thread(self):
        self.panel.skip()
        main = Mock(side_effect=lambda: threading.current_thread() is threading.main_thread())
        with patch.object(auto_update, "update", return_value=True) as update, patch.object(
                auto_update.runpy, "run_path", return_value={"main": main}) as reload:
            self.assertTrue(auto_update.launch(self.root, True, self.fail, prepare=self.panel.during))
        update.assert_called_once()
        reload.assert_called_once()
        main.assert_called_once_with()

    def test_non_console_actions_do_not_show_a_splash_or_touch_the_network(self):
        with patch.object(auto_update, "update") as update:
            self.assertEqual(auto_update.launch(self.root, False, lambda: 7, prepare=self.fail), 7)
            update.assert_not_called()
        self.shortcut.assert_not_called()


if __name__ == "__main__":
    unittest.main()
