"""The offline join preserves samples and uses exact receive-time boundaries."""
import copy
import csv
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from alignment import align_samples
from telemetry import Timeline


class AlignmentTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "测试 会话"
        self.directory = self.folder / "respiration"
        self.raw = self.directory / "respiration.csv"
        self.annotated = self.directory / "annotated.csv"

    def samples(self, *times):
        self.directory.mkdir(parents=True, exist_ok=True)
        with self.raw.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["sample_index", "session_s", "ch1", "ch2", "ch3", "extra"])
            for index, stamp in enumerate(times):
                writer.writerow([index, stamp, "0.0020", "-1.1000", "1.2E+03", "原始,记录"])

    def rows(self):
        with self.annotated.open(encoding="utf-8-sig", newline="") as handle:
            return list(csv.DictReader(handle))

    def test_file_absent_and_header_only(self):
        self.assertEqual(align_samples(self.folder, []), 0)
        self.assertFalse(self.folder.exists())
        self.samples()
        self.assertEqual(align_samples(self.folder, []), 0)
        self.assertEqual(self.rows(), [])
        self.assertIn("phase,phase_label,phase_on_s,trial,batch,channel,material_number,bottle_id,marker_indices",
                      self.annotated.read_text(encoding="utf-8-sig"))

    def test_simultaneous_events_and_repeated_receive_times(self):
        self.samples("0.100000000", "1.500000000", "1.500000000", "1.500000001", "2.0", "3.0")
        raw = self.raw.read_bytes()
        events = [
            dict(event_index=1, event="valve", session_s=.01),
            dict(event_index=2, event="phase", session_s=1.5, phase="white", label="白十字",
                 trial=2, batch="B", channel=3, material_number=15, bottle_id="瓶 8"),
            dict(event_index=3, event="valve", session_s=1.5, channel=12),
            dict(event_index=4, event="input", session_s=1.5, label="空格", channel=7),
            dict(event_index=5, event="status", session_s=1.500000001),
            dict(event_index=6, event="phase", session_s="2.0", phase="green", label="绿色"),
            dict(event_index=7, event="phase", session_s="2.0", phase="rest", label="换盒", batch="B"),
            dict(event_index=8, event="status", session_s=3.01),
        ]
        original = copy.deepcopy(events)
        self.assertEqual(align_samples(self.folder, events), 6)
        rows = self.rows()
        self.assertEqual(self.raw.read_bytes(), raw)
        self.assertEqual(events, original)
        with self.raw.open(encoding="utf-8-sig", newline="") as f:
            for source, annotated in zip(csv.DictReader(f), rows):
                self.assertEqual({k: annotated[k] for k in source}, source)
        self.assertEqual([r["marker_indices"] for r in rows], ["1", "2|3|4", "", "5", "6|7", ""])
        self.assertEqual([r["phase"] for r in rows], ["", "white", "white", "white", "rest", "rest"])
        for row in rows[1:4]:
            self.assertEqual((row["phase_label"], row["phase_on_s"], row["trial"], row["batch"],
                              row["channel"], row["material_number"], row["bottle_id"]),
                             ("白十字", "1.5", "2", "B", "3", "15", "瓶 8"))
        self.assertEqual(rows[-1]["bottle_id"], "")
        self.assertEqual(rows[-1]["trial"], "")
        self.assertEqual(rows[-1]["phase_label"], "换盒")

    def test_delayed_callback_uses_actual_event_time_and_preserves_events_file(self):
        self.samples(1, 3, 4)
        timeline = Timeline(self.folder, lambda: 5.0, "A", 3, False)
        try:
            timeline.phase("white", 1.0)
            timeline.phase("green", 3.0)
            timeline.valve(dict(channel=2, event="open", command_before_s=2.5, status="written"))
        finally:
            timeline.finish("completed")
        path = self.folder / "events.csv"
        before = path.read_bytes()
        self.assertEqual(align_samples(self.folder, timeline.events), 3)
        self.assertEqual([r["marker_indices"] for r in self.rows()], ["1", "3|2", ""])
        self.assertEqual([r["phase"] for r in self.rows()], ["white", "green", "green"])
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(align_samples(self.folder, []), 3)
        self.assertTrue(all(not r["marker_indices"] and not r["phase"] for r in self.rows()))

    def test_bad_input_does_not_truncate_a_previous_export(self):
        self.samples(0, 1)
        self.annotated.write_bytes(b"previous")
        for sample in ("session_s\n0.2\n0.1\n", "session_s\nnan\n", "unknown\n1\n",
                       "session_s,ch1\n1\n", "session_s,phase\n1,white\n"):
            with self.subTest(sample=sample):
                self.raw.write_text(sample, encoding="utf-8")
                with self.assertRaises(ValueError):
                    align_samples(self.folder, [])
                self.assertEqual(self.annotated.read_bytes(), b"previous")
                self.assertFalse(list(self.directory.glob("*.tmp")))
        self.samples(0)
        with self.assertRaises(ValueError):
            align_samples(self.folder, [dict(event_index=1, session_s=float("inf"))])
        with patch.object(Path, "replace", side_effect=PermissionError("locked")), self.assertRaises(PermissionError):
            align_samples(self.folder, [])
        self.assertEqual(self.annotated.read_bytes(), b"previous")
        self.assertFalse(list(self.directory.glob("*.tmp")))
