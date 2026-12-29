"""Offline regression scenarios from operator sessions. Only synthetic records and in-memory ports."""
from contextlib import redirect_stdout
import csv
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
import alignment
import data_sync
import experiment
import records
import test_batch_workflow
from rating_state import RatingsState
from rating_stats import load_ratings
from test_protocol import FakeUI
from test_rating_stats import trial
from test_shared_data_sync import Remote

try:
    from qt_compat import W
    from workbench import Workbench
    from rating_analysis import RatingAnalysis
    from record_browser import RecordBrowser
except ImportError as error:
    if not str(error.name).startswith("PyQt"):
        raise
    W = None


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


class Fixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "data"
        self.config = self.root.parent / "config" / "config.json"
        for key in ("demo20", "original"):
            source = ROOT / "config" / "profiles" / (key + ".json")
            write(self.config.parent / "profiles" / source.name, read(source))
        cfg = read(ROOT / "config/defaults.json")
        cfg.update(active_profile="demo20", batch="I", repeats=1, port="/dev/cu.IN_MEMORY",
                   randomize=False, fullscreen=True, yellow_s=2, delay_ms=500)
        write(self.config, cfg)

    def example(self, version, subject, score, flow=3, day=1, **changes):
        folder = self.root / version / subject / str(day)
        data = dict(status="completed", profile_id=version, profile_name="同名材料",
                    protocol_version="odor_screening_v3", participant=subject, executed=True,
                    batch="I", mode="dimensions", airflow_l_min=flow,
                    started_at=f"2026-01-{day:02}T12:00:00", ended_at=f"2026-01-{day:02}T12:07:00",
                    trials=[trial((score, 3, 4, 5), timing_pass=score != 2)])
        data.update(changes)
        write(folder / "session.json", data)
        return folder


class SessionTests(Fixture):
    def test_interrupted_signal_export_preserves_end_and_one_immutable_score_snapshot(self):
        class Interrupt(BaseException):
            pass

        out = self.root / "demo20/FAKE/first"
        case = test_batch_workflow.BatchWorkflowTests()
        with patch.object(alignment, "align_samples", side_effect=Interrupt), self.assertRaises(Interrupt):
            case.check_batch(self.config, out, "I", list(range(1, 12)))
        data = read(out / "session.json")
        self.assertTrue(data["annotation_pending"] and data["ended_at"])
        record, = records.scan_real(self.root, inspect_sync=data_sync.sync_blocker)
        self.assertEqual(record.progress, "11 / 11")
        self.assertTrue(record.needs_review)
        self.assertIn("标注", record.notice)
        self.assertEqual(record.sync_issue, "")
        self.assertTrue(data_sync.eligible(record))
        remote = Remote()
        data_sync.sync_version(self.root, "demo20", remote, "upload")
        self.assertEqual(len(remote.index("demo20")), 1)
        data.update(annotation_pending=False, saved_at="2026-01-01T12:03:00", annotated_samples=11)
        write(out / "session.json", data)
        data_sync.sync_version(self.root, "demo20", remote, "upload")
        self.assertEqual(remote.uploads, 1)
        self.assertEqual(len(remote.index("demo20")), 1)

    def test_end_signal_and_missing_marker_are_different_conditions(self):
        run = self.example("v1", "S01", 4, ended_at="")
        r = records.read_record(run, inspect_sync=data_sync.sync_blocker)
        self.assertEqual((r.state, r.sync_issue, r.completed), ("待核对", "缺结束时间", 1))
        self.assertFalse(data_sync.eligible(r))
        for fields, issue in ((dict(annotation_error="busy"), "标注导出失败"),
                              (dict(respiration=dict(valid_samples=0)), "未采集"),
                              (dict(respiration_stop_error="busy"), "呼吸采集异常")):
            r = records.read_record(self.example("v1", "S01", 4, **fields))
            self.assertTrue(r.needs_review)
            self.assertIn(issue, r.notice)
            self.assertTrue(data_sync.eligible(r))
        (self.root / "v1").rename(self.root / "同名材料 V1.0_2026-01-01")
        r, = records.scan_real(self.root, inspect_sync=data_sync.sync_blocker)
        self.assertEqual((r.version_id, r.sync_issue), ("v1", "核对目录"))
        self.assertFalse(data_sync.eligible(r))
        self.assertFalse((r.folder.parents[1] / records.VERSION_MARKER).exists())

    def test_only_confirmed_final_choice_counts_and_esc_on_end_is_completion(self):
        out = self.root / "演示/FAKE/run"
        ui = FakeUI()
        ui.refresh_hz = 60
        ui.close = lambda: None
        keys = [item[0] for item in experiment.ODOR_QUESTIONS]

        def page(*args, **opts):
            ui.timeline.phase(opts["capture"], ui.fixation(opts["capture"]))
            if opts["capture"] == "end":
                raise experiment.UserAbort("dismiss")

        def answer(index, on_change):
            state = RatingsState(keys, ui.now())
            with patch.object(experiment, "write_csv", side_effect=AssertionError("export on click")):
                for key, score in [(keys[0], 2), (keys[0], 5)] + [(k, 4) for k in keys[1:]]:
                    ui.t += .4
                    state.choose(key, score, ui.t)
                    ui.timeline.action(key, "鼠标", score)
                    on_change(state.snapshot())
                    saved = read(out / "session.json")
                    self.assertEqual(saved["trials"][-1][key], score)
                    self.assertFalse(saved["trials"][-1]["odor_ratings_confirmed"])
                on_change(state.submit(ui.now(), "button"))

        ui.page, ui.odor_ratings = page, answer
        args = ["--config", str(self.config), "--simulate", "--batch", "II", "--participant", "FAKE",
                "--no-practice", "--output", str(out)]
        serial = types.SimpleNamespace(Serial=Mock(side_effect=AssertionError("unexpected port")))
        with patch.dict(sys.modules, serial=serial, psychopy=types.SimpleNamespace(__version__="virtual")), \
                patch.object(experiment, "PsychoPyUI", return_value=ui), redirect_stdout(io.StringIO()):
            experiment.main("dimensions", args)
        serial.Serial.assert_not_called()
        data = read(out / "session.json")
        self.assertEqual((data["status"], data["completion_page_exit"]), ("completed", "escape"))
        self.assertTrue(data["ended_at"])
        with (out / "responses.csv").open(encoding="utf-8-sig", newline="") as stream:
            scores = [int(r["value"]) for r in csv.DictReader(stream) if r["question_key"] == keys[0]]
        self.assertEqual(scores, [5] * 9)
        stats = load_ratings([records.read_record(out)], "demo20", simulated=True)
        self.assertEqual([r.means[0] for r in stats.summarize()], [5] * 9)


@unittest.skipIf(W is None, "Qt required")
class OperatorTests(Fixture):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = W.QApplication.instance() or W.QApplication([])

    def window(self, cls, *args):
        widget = cls(*args)
        self.addCleanup(widget.deleteLater)
        return widget

    def test_small_console_cancels_pending_scroll_when_closed(self):
        w = self.window(Workbench, self.config)
        w.resize(760, 530)
        w.show()
        w.nav[1][0].click()
        self.app.processEvents()
        w.timing_toggle.click()
        self.app.processEvents()
        self.assertTrue(w.numbers["delay_ms"].isVisible())
        w.screen_toggle.click()
        self.assertTrue(w._scroll_timer.isActive())
        self.assertTrue(w.close())
        self.assertFalse(w._scroll_timer.isActive())
        other = self.window(Workbench, self.config)
        other.show()
        self.app.processEvents()
        self.assertTrue(other.editor.isVisible())
        other.close()

    def test_reverse_first_practice_survives_profile_change_defer_and_restart(self):
        w = self.window(Workbench, self.config)
        w.view.setChecked(False)
        w.signal.setChecked(False)
        w.fullscreen.setChecked(False)
        w.batch_order.setCurrentIndex(1)
        w.editor.select(w.editor.versions.findData("original"))
        self.assertEqual((w.batch.currentText(), w.practice.isChecked()), ("II", True))
        w.next_batch.setChecked(True)
        w.reverse_next.setChecked(True)
        w.subject.setText("S01")
        w.subject_name.setText("示例")
        w.subject_age.setText("23")
        w.subject_gender.setCurrentIndex(1)
        w.hardware_checked.setChecked(True)
        with patch("workbench.confirm", return_value=False):
            w.advance_batch()
        self.assertFalse(w.hardware_checked.isChecked())
        self.assertIn("换盒后请选择 I 批", w.run_notice.text())
        self.assertEqual((w.subject.text(), w.subject_name.text(), w.subject_age.text(),
                          w.subject_gender.currentIndex()), ("S01", "示例", "23", 1))
        w.batch.setCurrentText("I")
        self.assertFalse(w.practice.isChecked())
        with patch.object(w, "launch") as launch, patch.object(W.QMessageBox, "warning") as warn:
            w.run_task()
            warn.assert_not_called()
        args = launch.call_args[0][0]
        for flag in ("--simulate", "--batch=I", "--no-practice"):
            self.assertIn(flag, args)
        reopened = self.window(Workbench, self.config)
        self.assertEqual((reopened.batch.currentText(), reopened.practice.isChecked()), ("II", True))
        self.assertEqual(reopened.batch_order.currentIndex(), 1)
        self.assertEqual(reopened.subject.text(), "")
        w.advance_batch()
        self.assertEqual((w.subject.text(), w.batch.currentText(), w.practice.isChecked()), ("", "I", True))
        self.assertFalse(read(self.config)["reverse_order"])

    def test_reload_keeps_version_search_selection_and_never_falls_back_to_another(self):
        folder = self.example("v1", "S01", 2)
        self.example("v1", "S02", 6)
        self.example("v1", "S01", 4, day=2)
        self.example("v2", "S01", 5, day=3)
        browser = self.window(RecordBrowser, self.root)
        browser.versions.setCurrentIndex(next(i for i in range(1, browser.versions.count())
                                              if browser.versions.itemData(i)[0] == "v1"))
        browser.search.setText("S01")
        browser.table.selectRow(1)
        browser.reload()
        self.assertEqual(browser.selected().folder, folder)
        with patch("record_browser.RatingAnalysis") as screen:
            browser.show_analysis()
        self.assertEqual(screen.call_args[0][1], "v1")
        browser.review_only.setChecked(True)
        self.assertEqual([r.folder for r in browser.filtered], [folder])
        (self.root / "v1").rename(self.root / ".archived")
        browser.reload()
        self.assertEqual(browser.versions.currentData()[0], "v1")
        self.assertTrue(browser.review_only.isChecked())
        self.assertEqual(browser.search.text(), "S01")
        self.assertIsNone(browser.selected())
        self.assertFalse(browser.analyze.isEnabled())

    def test_exclusions_survive_filters_export_and_reopening_from_same_browser(self):
        self.example("v1", "S01", 2)
        self.example("v1", "S02", 6)
        self.example("v1", "S03", 4, flow=6)
        self.example("v2", "S01", 1)
        b = self.window(RecordBrowser, self.root)
        a = self.window(RatingAnalysis, b.records, "v1", False, self.root, b)
        a.checks["S01"].click()
        a.airflow.setCurrentIndex(a.airflow.findData(3.0))
        a.tasks.setCurrentIndex(1)
        self.assertEqual(a.selected, ["S02"])
        self.assertIn("已排除", a.note.text())
        self.assertEqual(a.table.item(0, 2).text(), "6.00")
        target = self.root / "summary.csv"
        with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(target), "")):
            a.save_csv()
        with target.open(encoding="utf-8-sig", newline="") as stream:
            row, = csv.DictReader(stream)
        self.assertEqual((row["有效人数"], float(row["强度均值"])), ("1", 6.0))
        a.versions.setCurrentIndex(a.versions.findData("v2"))
        self.assertEqual(a.selected, ["S01"])
        b.reload()
        b.category.setCurrentIndex(1)
        b.category.setCurrentIndex(0)
        other = self.window(RatingAnalysis, b.records, "v1", False, self.root, b)
        self.assertEqual(other.selected, ["S02", "S03"])
        other.select_all(False)
        other.airflow.setCurrentIndex(other.airflow.findData(3.0))
        self.assertFalse(other.selected)
        self.assertFalse(other.export.isEnabled())

    def test_same_short_site_code_never_links_two_subjects_across_filters(self):
        origins = ("a" * 32, "a" * 8 + "b" * 24)
        for day, origin in enumerate(origins, 1):
            self.example("v1", "S01", 2 * day, flow=3 * day, day=day, sync_origin=origin)
        a = self.window(RatingAnalysis, records.scan_real(self.root), "v1", False, self.root)
        self.assertEqual(len(a.checks), 2)
        name = next(n for n, key in a.data.identities.items() if key[1] == origins[0])
        a.checks[name].click()
        for flow, count in ((3, 0), (6, 1), ("all", 1)):
            a.airflow.setCurrentIndex(a.airflow.findData(flow))
            self.assertEqual(len(a.selected), count)
