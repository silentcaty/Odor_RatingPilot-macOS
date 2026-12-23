"""Exercise the instruction page without PsychoPy, an OpenGL window or a device."""
from itertools import combinations
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from experiment import PsychoPyUI, UserAbort
from protocol import ODOR_QUESTIONS
from rating_guide import show_rating_guide


def stimulus(_win, **attrs):
    return SimpleNamespace(**attrs)


def scripted_ui(keys, size=(1280, 800), smoke=False):
    # Keep PsychoPyUI.text and .keys, including the real Escape behavior.
    ui = PsychoPyUI.__new__(PsychoPyUI)
    ui.smoke = smoke
    ui.win = SimpleNamespace(size=size)
    ui.font = "SimSun"
    ui.visual = SimpleNamespace(TextStim=stimulus, Line=stimulus)
    ui.core, ui.mouse, ui.event, ui.timeline = Mock(), Mock(), Mock(), Mock()
    ui.event.getKeys.side_effect = keys
    ui.flip = Mock(return_value=2.375)
    return ui


def texts(ui):
    return [item for item in ui.flip.call_args.args[0] if hasattr(item, "text")]


class RatingGuideTests(unittest.TestCase):
    def test_page_waits_for_space_and_logs_the_flip_once(self):
        ui = scripted_ui([[], ["1"], ["return"], ["space"]])
        show_rating_guide(ui)
        ui.mouse.setVisible.assert_called_once_with(False)
        ui.event.clearEvents.assert_called_once_with(eventType="keyboard")
        ui.flip.assert_called_once()
        self.assertEqual(ui.flip.call_args.kwargs["capture"], "rating_guide")
        ui.timeline.phase.assert_called_once_with("rating_guide", 2.375)
        self.assertEqual(ui.core.wait.call_count, 3)

    def test_escape_aborts_even_in_smoke_mode(self):
        for smoke in (False, True):
            with self.subTest(smoke=smoke):
                ui = scripted_ui([["space", "escape"]], smoke=smoke)
                with self.assertRaises(UserAbort):
                    show_rating_guide(ui)

    def test_smoke_without_observer_or_input(self):
        ui = scripted_ui([[]], smoke=True)
        ui.timeline = None
        show_rating_guide(ui)
        ui.core.wait.assert_not_called()
        self.assertIn("按空格键继续", [item.text for item in texts(ui)])

    def test_anchors_are_the_actual_scale_options_in_the_actual_order(self):
        ui = scripted_ui([["space"]])
        show_rating_guide(ui)
        cells = {t.pos: t.text for t in texts(ui)}
        xs = [next(x for (x, y), text in cells.items() if text == f"{score} 分")
              for score in (1, 4, 7)]
        names = ["强度", "愉悦度", "唤醒度", "熟悉度"]
        ys = [next(y for (x, y), text in cells.items() if text == name) for name in names]
        self.assertEqual(xs, sorted(xs))
        self.assertEqual(ys, sorted(ys, reverse=True))
        for y, (_, _, options) in zip(ys, ODOR_QUESTIONS):
            self.assertEqual([cells[x, y] for x in xs], [options[i] for i in (0, 3, 6)])
        self.assertIn("既不平静也不兴奋", cells.values())
        self.assertIn("只能说出大致的类别", cells.values())

    def test_single_lines_do_not_collide_with_each_other_or_demo_banner(self):
        for size in ((1280, 1024), (1024, 768), (1280, 800), (1920, 1080), (2560, 1080)):
            with self.subTest(size=size):
                ui = scripted_ui([["space"]], size)
                show_rating_guide(ui)
                bounds = []
                for t in texts(ui):
                    # Budget a full em even for ASCII and a 25% line-height margin.
                    x, y = t.pos
                    w, h = len(t.text)*t.height, 1.25*t.height
                    self.assertGreaterEqual(t.height, .026)
                    self.assertLess(w, t.wrapWidth)
                    self.assertLess(abs(x)+w/2, size[0]/size[1]/2)
                    self.assertGreater(y-h/2, -.48)
                    self.assertLess(y+h/2, .42)
                    bounds.append((x, y, w, h, t.text))
                for (x, y, w, h, a), (u, v, p, q, b) in combinations(bounds, 2):
                    self.assertTrue(abs(x-u) > (w+p)/2 or abs(y-v) > (h+q)/2, (a, b))
