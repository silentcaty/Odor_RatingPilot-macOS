"""Exercise the real UI loop with scripted pointer/keyboard events, no OpenGL."""
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from experiment import ODOR_QUESTIONS, PsychoPyUI, UserAbort
from odor_page import OdorRatingsPage
from protocol import IRRITATION_QUESTION, MEMORY_QUESTIONS
from rating_state import RatingsState, nearest_value
from scale_widgets import DiscreteScale


class Stim:
    def __init__(self, *args, **attrs):
        self.__dict__.update(attrs)

    def draw(self):
        self.drawn = True

    def contains(self, mouse):
        x, y = mouse.getPos()
        cx, cy = self.pos
        return abs(x-cx) <= self.width/2 and abs(y-cy) <= self.height/2


class ScriptedMouse:
    def __init__(self, ui):
        self.ui = ui

    def setVisible(self, value):
        pass

    def getPos(self):
        return self.ui.input.get("pos", (0, 0))

    def getPressed(self):
        return (self.ui.input.get("down", False), False, False)


def scripted_ui(events):
    ui = PsychoPyUI.__new__(PsychoPyUI)
    ui.smoke = False
    ui.win = object()
    ui.visual = types.SimpleNamespace(Rect=Stim, Circle=Stim, Line=Stim)
    ui.event = types.SimpleNamespace(clearEvents=lambda **kwargs: None)
    ui.frame, ui.time, ui.input = -1, 0, {}
    ui.mouse = ScriptedMouse(ui)
    ui.now = lambda: ui.time
    ui.text = lambda value, pos=(0,0), height=.03, color="white", wrap=1.4: Stim(text=value, pos=pos, color=color)
    ui.seen_warning = ui.seen_empty_hover = False

    def flip(stims, capture=None):
        ui.seen_warning |= any("还差" in getattr(stim, "text", "") for stim in stims)
        ui.seen_empty_hover |= any(getattr(stim, "lineWidth", 0) == 5 and
                                  getattr(stim, "fillColor", None) == "#5E5E5E" for stim in stims)
        ui.time += 1/60
        ui.frame += 1
        if ui.frame >= len(events):
            # The final submitted-state render is allowed one extra frame.
            if ui.frame > len(events):
                raise AssertionError("UI did not finish the scripted interaction")
            ui.input = {}
        else:
            ui.input = events[ui.frame]
        return ui.time

    def keys():
        keys = ui.input.get("keys", [])
        if "escape" in keys:
            raise UserAbort()
        return keys

    ui.flip, ui.keys = flip, keys
    return ui


class RatingPageTests(unittest.TestCase):
    def test_every_tick_keeps_its_label_for_all_choices_and_hover_states(self):
        ui = scripted_ui([])
        ui.text = lambda value, pos, height, color="white", wrap=None: Stim(
            text=value, pos=pos, height=height, color=color, wrap=wrap)
        for key, _, options in [*ODOR_QUESTIONS, *MEMORY_QUESTIONS, IRRITATION_QUESTION]:
            if key in {q[0] for q in ODOR_QUESTIONS}:
                scale = DiscreteScale(ui, options, .25)
            else:
                scale = DiscreteScale(ui, options, -.05, -.58, .58, radius=.022,
                                      number_dy=-.09, anchor_dy=.10, label_height=.030)
            fixed = [(item, item.pos) for item in scale.labels]
            for choice in (None, *range(1, len(options)+1), 2, 1, None):
                with self.subTest(key=key, choice=choice):
                    for hover in (None, 2, 3):
                        stims = scale.stimuli(choice, hover)
                        labels = [s for s in stims if getattr(s, "text", None) in options]
                        self.assertEqual([s.text for s in labels], options)
                        self.assertEqual([(s, s.pos) for s in labels], fixed)
                        for i, item in enumerate(labels):
                            self.assertEqual(item.color, "white" if choice == i+1 else "#DCDCDC")
                            self.assertEqual(item.pos[0], scale.xs[i])
                            self.assertLess(len(item.text)*item.height, item.wrap)
                        for a, b in zip(labels, labels[1:]):
                            self.assertLess(a.pos[0] + a.wrap/2, b.pos[0] - b.wrap/2)

    def test_practice_preview_and_both_rating_pages_always_show_all_28_labels(self):
        for trial in (None, 1):
            with self.subTest(trial=trial):
                ui = scripted_ui([])
                ui.flip = Mock(return_value=1.0)
                ui.timeline = Mock()
                ui.smoke = True
                page = OdorRatingsPage(ui, trial)
                if trial is None:
                    page.practice_intro()
                page.begin()
                for (key, _, _), choice in zip(ODOR_QUESTIONS, (2, 3, 5, 6)):
                    page.state.choose(key, choice, 2.0)
                    page.draw()
                expected = [text for _, _, options in ODOR_QUESTIONS for text in options]
                for frame in ui.flip.call_args_list:
                    texts = [getattr(stim, "text", None) for stim in frame.args[0]]
                    self.assertEqual([text for text in texts if text in expected], expected)

    def prepare_page(self, image_stim, retina=False):
        ui = scripted_ui([])
        ui.win = types.SimpleNamespace(size=(1280, 800), movieFrames=["earlier"], clearBuffer=Mock())
        if retina:
            ui.win.useRetina = True
            ui.win.clientSize = [640, 400]
        ui.visual.ImageStim = image_stim
        ui.flip = Mock(return_value=4.125)
        page = OdorRatingsPage(ui, 1)

        def capture(buffer):
            self.assertEqual(buffer, "back")
            self.assertTrue(all(stim.drawn for stim in page.stimuli()))
            image = types.SimpleNamespace(size=ui.win.size)
            ui.win.movieFrames.append(image)
            return image

        ui.win.getMovieFrame = Mock(side_effect=capture)
        page.prepare()
        ui.win.getMovieFrame.assert_called_once_with(buffer="back")
        self.assertEqual(ui.win.movieFrames, ["earlier"])
        self.assertGreaterEqual(ui.win.clearBuffer.call_count, 1)
        ui.flip.assert_not_called()
        self.assertIsNone(page.state)
        return page

    def test_warmed_texture_only_on_first_flip_and_clock_from_flip(self):
        page = self.prepare_page(Stim)
        self.assertEqual(page.begin(), 4.125)
        first, = page.ui.flip.call_args.args[0]
        self.assertTrue(first.drawn)
        self.assertEqual((first.units, first.size, first.interpolate), ("pix", (1280, 800), False))
        self.assertEqual(page.ui.flip.call_args.kwargs["capture"], "four_scales_initial")
        page.state.choose("odor_intensity", 3, 5.125)
        self.assertEqual(page.state.rows["odor_intensity"]["first_choice_rt_s"], 1.0)
        page.draw(0, 2)
        current = page.ui.flip.call_args.args[0]
        self.assertNotIn(first, current)
        self.assertIn(page.scales[0].labels[2], current)
        self.assertEqual(page.scales[0].labels[2].color, "white")

    def test_retina_first_frame_fits_logical_window_with_full_resolution_texture(self):
        page = self.prepare_page(Stim, retina=True)
        page.begin()
        first, = page.ui.flip.call_args.args[0]
        self.assertEqual(first.image.size, (1280, 800))
        self.assertEqual((first.units, first.size, first.interpolate), ("pix", (640, 400), False))

    def test_resize_or_texture_error_uses_live_stimuli(self):
        with patch("builtins.print"):
            failed = self.prepare_page(Mock(side_effect=RuntimeError("texture unavailable")))
        resized = self.prepare_page(Stim)
        resized.ui.win.size = (1600, 900)
        for page in (failed, resized):
            self.assertEqual(page.begin(), 4.125)
            self.assertIn(page.title, page.ui.flip.call_args.args[0])

    def test_early_space_hover_then_all_four_answers_by_space_and_button(self):
        for via in ("space", "button"):
            with self.subTest(via=via):
                points = [(-.45+(value-1)*1.04/6, y) for value, y in zip([2,5,4,6], [.25,.075,-.10,-.275])]
                events = [dict(pos=points[0], keys=["space"])]
                for point in points:
                    events.extend([dict(pos=point, down=True), dict(pos=point)])
                events.append(dict(keys=["space"]) if via == "space" else dict(pos=(.51,-.411), down=True))
                ui = scripted_ui(events)
                snapshots = []
                result = ui.odor_ratings(1, snapshots.append)
                self.assertTrue(ui.seen_warning)
                self.assertTrue(ui.seen_empty_hover)
                self.assertTrue(all(answer["value"] is None for answer in snapshots[0].values()))
                self.assertEqual([r["value"] for r in result.values()], [2,5,4,6])
                self.assertTrue(all(r["confirmed"] and r["submit_via"] == via for r in result.values()))
                self.assertEqual(len(snapshots), 6)  # Initial, four selections, submit.

    def test_escape_preserves_partial_answers_without_confirming(self):
        events = [dict(pos=(-.45,.25), down=True), dict(pos=(-.45,.25)), dict(keys=["escape"])]
        ui = scripted_ui(events)
        snapshots = []
        with self.assertRaises(UserAbort):
            ui.odor_ratings(1, snapshots.append)
        self.assertEqual(snapshots[-1]["odor_intensity"]["value"], 1)
        self.assertIsNone(snapshots[-1]["odor_familiarity"]["value"])
        self.assertTrue(all(not r["confirmed"] for r in snapshots[-1].values()))

    def test_revising_one_row_keeps_other_rows_and_response_times(self):
        state = RatingsState([key for key, _, _ in ODOR_QUESTIONS], 10)
        for i, key in enumerate(state.rows):
            state.choose(key, 4, 11+i)
        state.choose("odor_intensity", 6, 15)
        self.assertEqual(state.rows["odor_intensity"]["first_choice_rt_s"], 1)
        self.assertEqual(state.rows["odor_intensity"]["last_choice_rt_s"], 5)
        self.assertEqual(state.rows["odor_intensity"]["selection_count"], 2)
        self.assertEqual(state.rows["odor_familiarity"]["value"], 4)
        self.assertIsNotNone(state.submit(16, "button"))

    def test_nearest_tick_matches_original_hit_region(self):
        self.assertEqual(nearest_value(-.40, .25, .25, -.45,.59,7), 1)
        self.assertEqual(nearest_value(-.29, .25, .25, -.45,.59,7), 2)
        self.assertIsNone(nearest_value(0,.40,.25,-.45,.59,7))
        self.assertIsNone(nearest_value(.70,.25,.25,-.45,.59,7))


if __name__ == "__main__":
    unittest.main()
