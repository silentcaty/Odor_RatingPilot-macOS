"""Synthetic saved runs only. No Qt, PsychoPy, hardware or actual experiment files."""
import csv
import json
import math
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from rating_stats import DIMENSIONS, export_stats, load_ratings
from records import read_record


def trial(values=(1, 2, 3, 4), **changes):
    result = dict(status="completed", channel=1, material_number=1, operator_label="橙",
                  concentration="0.25", unit="%", odor_intensity=values[0],
                  odor_pleasantness=values[1], odor_arousal=values[2], odor_familiarity=values[3],
                  odor_ratings_confirmed=True)
    result.update(changes)
    return result


class RatingStatsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.runs = []

    def save(self, subject, trials, **changes):
        run = self.root / subject / str(len(self.runs))
        run.mkdir(parents=True)
        data = dict(status="completed", profile_id="v1", profile_name="同名", batch="I",
                    participant=subject, executed=True, mode="dimensions", trials=trials)
        data.update(changes)
        (run/"session.json").write_text(json.dumps(data), encoding="utf-8")
        self.runs.append(read_record(run))
        return run

    def test_repeat_means_count_people_once_and_keep_four_dimensions_in_order(self):
        self.save("P10", [trial((7, 5, 4, 2))])
        self.save("P2", [trial()])
        self.save("P2", [trial((3, 4, 3, 6))])
        self.runs.append(self.runs[0])
        stats = load_ratings(self.runs, "v1")
        self.assertEqual(DIMENSIONS, ("强度", "愉悦度", "唤醒度", "熟悉度"))
        self.assertEqual(stats.participants, ("P2", "P10"))
        summary, = stats.summarize()
        self.assertEqual((summary.n, summary.trials, summary.concentration), (2, 3, "0.25%"))
        self.assertEqual(summary.points, ((2, 7), (3, 5), (3, 4), (5, 2)))
        self.assertEqual(summary.means, (4.5, 4, 3.5, 3.5))
        self.assertEqual(summary.medians, summary.means)
        self.assertAlmostEqual(summary.stdevs[0], math.sqrt(12.5))
        one, = stats.summarize(["P2", "P2", "missing"])
        self.assertEqual((one.n, one.trials, one.means), (1, 2, (2, 3, 3, 5)))
        self.assertEqual(one.stdevs, (None,) * 4)
        self.assertEqual(stats.summarize([]), [])

    def test_version_mode_and_task_are_distinct_and_memory_answers_are_not_ratings(self):
        self.save("A", [trial()])
        self.save("B", [trial(memory_pleasantness=6)], mode="memory")
        self.save("C", [trial()], profile_id="v2")
        self.save("D", [trial()], executed=False)
        self.save("E", [trial()], executed=False, synthetic_responses=True)
        self.save("F", [trial()], profile_id="")
        self.assertEqual(load_ratings(self.runs, "v1").participants, ("A", "B"))
        self.assertEqual(load_ratings(self.runs, "v1", simulated=True).participants, ("D",))
        self.assertEqual(load_ratings(self.runs, "v2").participants, ("C",))
        self.assertFalse(load_ratings(self.runs, "").participants)
        self.assertEqual(load_ratings(self.runs, "v1", task="四维评分").participants, ("A",))
        memory = load_ratings(self.runs, "v1", task="评分与记忆")
        self.assertEqual(memory.participants, ("B",))
        self.assertEqual(memory.summarize()[0].means[1], 2)

    def test_legacy_batch_local_codes_and_matching_new_runs_use_saved_materials(self):
        self.save("A", [trial(material_number=None, concentration=None, unit=None, odor_id="B01")],
                  batch="II", profile_id="original")
        self.save("A", [trial(material_number=None, concentration=None, unit=None, odor_id="A01")],
                  profile_id="original")
        self.save("B", [trial(material_number=12, concentration="", unit="", odor_id="O12")],
                  batch="II", profile_id="original")
        summary = load_ratings(self.runs, "original").summarize()
        self.assertEqual([(s.number, s.batch, s.n, s.concentration) for s in summary],
                         [(1, "I", 1, ""), (12, "II", 2, "")])

    def test_material_details_come_from_the_session_manifest_without_combining_different_doses(self):
        self.save("A", [trial(operator_label="", concentration="", unit="")], odor_manifest=[
            dict(channel=1, operator_label="橙", concentration="1", unit="%", material_number=1)])
        self.save("B", [trial()])
        self.save("C", [trial()], odor_manifest=[dict(channel=1, operator_label="其他")])
        self.save("D", [trial(odor_id="A")], odor_manifest=[dict(channel=1, odor_id="B", operator_label="橙")])
        stats = load_ratings(self.runs, "v1")
        self.assertEqual(stats.skipped_trials, 2)
        self.assertEqual([(s.name, s.concentration, s.n) for s in stats.summarize()],
                         [("橙", "0.25%", 1), ("橙", "1%", 1)])

    def test_only_confirmed_complete_odor_trials_even_in_interrupted_sessions(self):
        invalid = [trial(status="rating"), trial(status="aborted"), trial(practice=True),
                   trial(odor_intensity=True), trial(odor_pleasantness=8), trial(odor_arousal=0),
                   trial(odor_familiarity=None), trial(odor_ratings_confirmed=False),
                   trial(odor_familiarity_timeout=True), trial(channel=12), trial(executed=False),
                   trial(participant="X"), trial(profile_id="v2"), trial(batch="II")]
        self.save("A", [trial(timing_pass=False), *invalid], status="aborted",
                  odor_manifest=[dict(channel=1, operator_label="橙")])
        self.save("B", [], status="error", practice={"status": "completed"})
        self.save("C", [trial(), trial(status="error")], status="error")
        stats = load_ratings(self.runs, "v1")
        self.assertEqual(stats.participants, ("A", "C"))
        self.assertEqual((stats.partial_runs, stats.skipped_runs, stats.skipped_trials,
                          stats.timing_warnings), (2, 1, len(invalid) + 1, 1))
        self.assertEqual(stats.summarize()[0].trials, 2)

    def test_recovery_snapshot_wins_and_unreadable_or_changed_snapshots_are_skipped(self):
        run = self.save("A", [trial()], saved_at="2026-03-01")
        recovery = json.loads((run/"session.json").read_text(encoding="utf-8"))
        recovery.update(saved_at="2026-03-02", trials=[trial((7, 7, 7, 7))])
        (run/"session.recovery_1.json").write_text(json.dumps(recovery), encoding="utf-8")
        (self.save("B", [trial()])/"session.json").write_text("broken", encoding="utf-8")
        changed = self.save("C", [trial()])
        recovery.update(participant="C", profile_id="v2")
        (changed/"session.json").write_text(json.dumps(recovery), encoding="utf-8")
        stats = load_ratings(self.runs, "v1")
        self.assertEqual(stats.skipped_runs, 2)
        self.assertEqual(stats.summarize()[0].means, (7,) * 4)

    def test_export_is_selected_aggregate_only_and_does_not_overwrite(self):
        self.save("PRIVATE_1", [trial(operator_label="=test")])
        self.save("PRIVATE_2", [trial((7, 7, 7, 7), operator_label="=test")])
        stats = load_ratings(self.runs, "v1")
        path = self.root/"汇总.csv"
        with self.assertRaises(ValueError):
            export_stats(path, stats, [])
        export_stats(path, stats, ["PRIVATE_1"])
        self.assertTrue(path.read_bytes().startswith(b"\xef\xbb\xbf"))
        self.assertNotIn("PRIVATE_", path.read_text(encoding="utf-8-sig"))
        with path.open(encoding="utf-8-sig", newline="") as stream:
            row, = csv.DictReader(stream)
        self.assertEqual((row["材料名称"], row["有效人数"], row["强度标准差"]), ("'=test", "1", ""))
        self.assertEqual(float(row["强度均值"]), 1)
        with self.assertRaises(FileExistsError):
            export_stats(path, stats)
