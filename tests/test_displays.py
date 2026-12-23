"""All monitor lists are synthetic. No Qt application or display is opened."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from displays import psychopy_screen, qt_display_keys, qt_screen_index
from telemetry import start_observer


def monitor(name):
    return SimpleNamespace(get_device_name=lambda: name)


class DisplayTests(unittest.TestCase):
    def test_cocoa_matches_identical_models_in_reverse_order_by_logical_geometry(self):
        main = (0, 0, 1470, 956)
        left = (-1470, -120, 1470, 956)

        def qt_screen(rect):
            return SimpleNamespace(name=lambda: "同型号显示器", devicePixelRatio=lambda: 2.0,
                                   geometry=lambda: SimpleNamespace(getRect=lambda: rect))

        def cocoa_screen(display_id, rect):
            x, y, width, height = rect
            return SimpleNamespace(_cg_display_id=display_id, x=x, y=y, width=width, height=height)

        app = SimpleNamespace(platformName=lambda: "cocoa",
                              screens=lambda: [qt_screen(main), qt_screen(left)])
        with patch("displays._active_displays", return_value=[(9, left), (1, main)]):
            keys = qt_display_keys(app)
        self.assertEqual(keys, ["cg:1@0,0,1470,956", "cg:9@-1470,-120,1470,956"])
        with patch("displays._screens", return_value=[cocoa_screen(9, left), cocoa_screen(1, main)]):
            self.assertEqual(psychopy_screen(0, keys[0]), 1)
            self.assertEqual(psychopy_screen(1, keys[1]), 0)
        self.assertEqual(qt_screen_index(keys[::-1], 0, keys[0]), 1)
        self.assertEqual(qt_screen_index(keys[::-1], 1, keys[1]), 0)

    def test_cocoa_rejects_missing_ambiguous_or_replaced_displays(self):
        rect = (0, 0, 1920, 1080)
        screen = SimpleNamespace(geometry=lambda: SimpleNamespace(getRect=lambda: rect))
        app = SimpleNamespace(platformName=lambda: "cocoa", screens=lambda: [screen])
        for active in ([], [(1, rect), (2, rect)]):
            with patch("displays._active_displays", return_value=active):
                self.assertEqual(qt_display_keys(app), [None])
        replacement = SimpleNamespace(_cg_display_id=2, x=0, y=0, width=1920, height=1080)
        old = "cg:1@0,0,1920,1080"
        with patch("displays._screens", return_value=[replacement]), self.assertRaises(ValueError):
            psychopy_screen(0, old)
        for keys in ([old, old], [], ["cg:2@0,0,1920,1080"]):
            with self.assertRaises(ValueError):
                qt_screen_index(keys, 0, old)

    def test_observer_receives_both_display_keys_and_legacy_indices_still_work(self):
        with patch("telemetry.subprocess.Popen") as spawn:
            start_observer(".", 0, True, True, subject_screen=1, subject_display="cg:2@900,0,900,600",
                           observer_display="cg:1@0,0,900,600")
        args = spawn.call_args.args[0]
        self.assertIn("--subject-display=cg:2@900,0,900,600", args)
        self.assertIn("--observer-display=cg:1@0,0,900,600", args)
        self.assertEqual(qt_screen_index(["", ""], 1, ""), 1)
        with self.assertRaises(ValueError):
            qt_screen_index([""], 1, "")

    def test_qt_and_psychopy_can_disagree_on_monitor_order(self):
        screens = [monitor(r"\\.\DISPLAY2"), monitor(r"\\.\DISPLAY1")]
        display = SimpleNamespace(get_screens=lambda: screens)
        canvas = SimpleNamespace(get_display=lambda: display)
        with patch.dict(sys.modules, {"pyglet.canvas": canvas}):
            self.assertEqual(psychopy_screen(0, r"\\.\DISPLAY1"), 1)
            self.assertEqual(psychopy_screen(1, "display2"), 0)
            screens.reverse()
            self.assertEqual(psychopy_screen(0, r"\\.\DISPLAY1"), 0)

    def test_explicit_pyglet_index_is_checked_without_device_names(self):
        with patch("displays._screens", return_value=[object(), object()]):
            self.assertEqual(psychopy_screen(0), 0)
            self.assertEqual(psychopy_screen(1), 1)
            for invalid in (-1, 2, 10, True, 1.0, "1", None):
                with self.subTest(index=invalid), self.assertRaises(ValueError):
                    psychopy_screen(invalid)

    def test_no_ambiguous_or_stale_name_falls_back_to_an_index(self):
        unreadable = SimpleNamespace(get_device_name=Mock(side_effect=OSError("unplugged")))
        for screens in ([monitor("DISPLAY10"), monitor("DISPLAY2")],
                        [monitor("DISPLAY1"), monitor(r"\\.\display1")],
                        [object(), unreadable], [monitor("DISPLAY2")]):
            with self.subTest(screens=screens), patch("displays._screens", return_value=screens):
                with self.assertRaisesRegex(ValueError, "重新选择"):
                    psychopy_screen(0, r"\\.\DISPLAY1")

    def test_no_display_is_never_valid(self):
        with patch("displays._screens", return_value=[]):
            for name in ("", "DISPLAY1"):
                with self.assertRaisesRegex(ValueError, "未找到可用屏幕"):
                    psychopy_screen(0, name)


if __name__ == "__main__":
    unittest.main()
