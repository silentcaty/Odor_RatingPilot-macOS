"""Participant cue colors, mirrored frames and odor rating anchors."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from experiment import PsychoPyUI
from protocol import MEMORY_QUESTIONS, ODOR_QUESTIONS
from rating_guide import _GUIDE


class RatingCuesTest(unittest.TestCase):
    def test_preview_and_participant_use_identical_colors_and_phase_names(self):
        ui = PsychoPyUI.__new__(PsychoPyUI)
        ui.win, ui.mouse, ui.cross, ui.banner, ui.timeline = (Mock() for _ in range(5))
        ui.cues = {}
        ui._frame = lambda buffer: (ui.cross.fillColor, ui.cross.lineColor)
        ui.flip = Mock(return_value=1.25)
        ui.prepare_previews()
        cues = {"white": "white", "yellow": "#D8C444", "green": "#40D66B"}
        self.assertEqual(set(ui.cues), set(cues))
        for cue, color in cues.items():
            self.assertEqual(ui.fixation(cue), 1.25)
            self.assertEqual((ui.cross.fillColor, ui.cross.lineColor), (color, color))
            self.assertEqual(ui.timeline.frame, (color, color))

    def test_odor_labels_and_guide_stay_separate_from_memory(self):
        odor = {key: (question, labels) for key, question, labels in ODOR_QUESTIONS}
        question, labels = odor["odor_pleasantness"]
        self.assertIn("好闻", question)
        self.assertEqual(labels, ["非常不好闻", "比较不好闻", "有点不好闻", "中性",
                                  "有点好闻", "比较好闻", "非常好闻"])
        question, labels = odor["odor_arousal"]
        self.assertIn("气味让您感到平静还是兴奋", question)
        self.assertEqual(labels[::3], ["非常平静", "中性", "非常兴奋"])
        self.assertIn("好闻", _GUIDE["odor_pleasantness"][1])
        self.assertIn("既不平静也不兴奋", _GUIDE["odor_arousal"][2])
        self.assertEqual(_GUIDE["odor_familiarity"][1], "气味有多熟悉？")
        self.assertEqual(odor["odor_familiarity"][0], _GUIDE["odor_familiarity"][1])
        memory = {key: labels for key, _, labels in MEMORY_QUESTIONS}
        self.assertEqual(memory["memory_pleasantness"][::2], ["非常不愉快", "中性", "非常愉快"])
