"""Only synthetic sessions. Review never changes acquisition, saved answers or exports."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from data_sync import sync_blocker
from rating_stats import load_ratings
from records import read_record
from test_rating_stats import trial
from timing_review import timing_review

try:
    from qt_compat import C, W
    from rating_analysis import RatingAnalysis
    from record_browser import RecordBrowser
except ImportError as exc:
    if not str(exc.name).startswith("PyQt"):
        raise
    W = None


def retry():
    return dict(startup_recovered=True, startup_all_close_attempts=2, commands=[
        dict(event="all_close", status="failed", error="Write timeout"),
        dict(event="all_close", status="written", bytes_written=1, flush_completed=True),
        dict(event="open", status="written", channel=12)])


def late_cue(**fields):
    row = trial(channel=2, operator_label="茶", material_number=2, odor_id="T02",
                bottle_id="A2", trial=8, timing_pass=False, green_target_s=10.0,
                green_on_s=10.072, estimated_arrival_minus_green_s=-.071,
                valve_open_lateness_s=.001, green_visual_duration_error_s=.003)
    row.update(fields)
    return row


class ReviewTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def save(self, subject, rows, *, name="run", **fields):
        folder = self.root/"v1"/subject/name
        folder.mkdir(parents=True)
        snapshot = dict(status="completed", started_at="2026-01-01T11:12:13",
                        ended_at="2026-01-01T11:30:00", profile_id="v1", profile_name="测试",
                        batch="I", participant=subject, executed=True, mode="dimensions",
                        config={"timing_tolerance_s": .045}, trials=rows)
        snapshot.update(fields)
        path = folder/"session.json"
        original = json.dumps(snapshot, ensure_ascii=False).encode()
        path.write_bytes(original)
        record = read_record(folder, inspect_sync=sync_blocker)
        self.assertEqual(path.read_bytes(), original)
        return record

    def test_retry_alone_is_normal_including_existing_records(self):
        record = self.save("P1", [trial(timing_pass=True)], **retry())
        self.assertFalse(record.needs_review or record.notice or record.sync_issue)
        self.assertEqual(record.state, "已完成")
        data = load_ratings([record], "v1")
        self.assertEqual(data.timing_warnings, 0)
        self.assertEqual(data.summarize()[0].trials, 1)

    def test_retry_never_clears_independent_errors(self):
        for i, fields in enumerate([dict(startup_error="启动失败"), dict(shutdown_error="failed"),
                                    dict(monitor_warning="warning"), dict(valve_marker_errors=True),
                                    dict(respiration_pre_stop_close_error="failed"), dict(status="error"),
                                    dict(annotation_pending=True), dict(respiration={"state": "error"}),
                                    dict(protocol_version="odor_screening_v3", ended_at=None)]):
            record = self.save(f"P{i}", [trial()], **retry(), **fields)
            self.assertTrue(record.needs_review)
            self.assertNotIn("重试后写入成功", record.notice)

    def test_recovery_flag_does_not_override_failed_writes(self):
        for i, commands in enumerate(([], retry()["commands"][:1],
                                      [dict(event="all_close", status="failed")]*2,
                                      retry()["commands"] + [dict(event="open", status="failed")])):
            self.assertTrue(self.save(f"P{i}", [trial()], startup_recovered=True,
                                      commands=commands).needs_review)

    def test_shutdown_failure_is_not_attributed_to_an_odor(self):
        logs = retry()
        logs["commands"].append(dict(event="all_close", status="failed"))
        record = self.save("P1", [trial(timing_pass=True)], shutdown_error="write failed", **logs)
        self.assertTrue(record.needs_review)
        self.assertIn("退出设备时全关指令写入失败", record.notice)
        self.assertFalse(record.timing_reviews)
        self.assertFalse(record.sync_issue)

    def test_review_names_the_actual_trial_and_uses_saved_tolerance(self):
        record = self.save("P1", [late_cue()], **retry())
        self.assertTrue(record.needs_review)
        self.assertFalse(record.sync_issue)
        issue, = record.timing_reviews
        for expected in ("第 8 个试次", "茶 0.25%", "早 71 ms"):
            self.assertIn(expected, record.notice)
        for expected in ("A2", "CH2", "T02"):
            self.assertIn(expected, issue.location)
        self.assertIn("±45 ms", issue.context)
        self.assertIn("绿十字比计划晚 72 ms", issue.context)
        self.assertNotIn("开阀", issue.reason)
        data = load_ratings([record], "v1")
        self.assertEqual(data.warnings_by_subject, {"P1": 1})
        self.assertEqual(data.reviews_by_subject["P1"], [("I", record.date, issue)])
        self.assertEqual(data.summarize()[0].means, (1, 2, 3, 4))

    def test_all_failed_checks_are_visible_and_exact_boundary_is_not_a_failure(self):
        row = late_cue(estimated_arrival_minus_green_s=.045, valve_open_lateness_s=-.046,
                       valve_close_lateness_s=.070, valve_close_completion_lateness_s=.082,
                       green_visual_duration_error_s=-.10)
        issue = timing_review(row, {"timing_tolerance_s": .045})
        for text in ("开阀指令比计划早 46 ms", "关阀指令比计划晚 70 ms",
                     "关阀写入完成比计划晚 82 ms", "显示时间比计划短 100 ms"):
            self.assertIn(text, issue.reason)
        self.assertNotIn("气味到达", issue.reason)
        self.assertIsNone(timing_review(dict(row, timing_pass=True), {}))
        self.assertIsNone(timing_review(trial(), {}))
        edge = timing_review(late_cue(estimated_arrival_minus_green_s=.050001),
                             {"timing_tolerance_s": .05})
        self.assertIn("略超容差", edge.reason)

    def test_synced_or_old_snapshots_do_not_inherit_current_timing_settings(self):
        row = late_cue(trial=None, operator_label="", bottle_id="", estimated_arrival_minus_green_s=.12)
        manifest = [dict(channel=2, odor_id="T02", operator_label="茶", bottle_id="A2")]
        record = self.save("P", [row], config={}, odor_manifest=manifest)
        issue, = record.timing_reviews
        self.assertIn("未记录试次号", issue.title)
        self.assertIn("茶", issue.title)
        self.assertIn("A2", issue.location)
        self.assertIn("晚 120 ms", issue.context)
        self.assertIn("未保存当次容差", issue.context)
        self.assertNotIn("±", issue.context)
        self.assertIn("采集电脑", issue.reason)
        for bad in (None, True, "0.05", float("nan"), float("inf"), -1, 10**400):
            issue = timing_review(late_cue(estimated_arrival_minus_green_s=bad),
                                  {"timing_tolerance_s": bad})
            self.assertNotIn("±", issue.context)

    def test_only_confirmed_unique_trials_are_counted_in_analysis(self):
        rows = [late_cue(), late_cue(trial=9, odor_ratings_confirmed=False),
                late_cue(trial=10, odor_intensity_timeout=True)]
        record = self.save("P", rows)
        copy = self.save("P", rows, name="copy", config={})
        for records in ([record, copy], [copy, record]):
            data = load_ratings(records, "v1")
            self.assertEqual((data.timing_warnings, data.skipped_runs), (1, 1))
            self.assertEqual(data.summarize()[0].trials, 1)
            self.assertEqual(len(data.reviews_by_subject["P"]), 1)
        self.assertEqual(len(record.timing_reviews), 3)

    @unittest.skipIf(W is None, "Requires Qt")
    def test_directory_filter_and_analysis_selection(self):
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            app = W.QApplication.instance() or W.QApplication([])
        self.save("P1", [trial()], **retry())
        self.save("P2", [late_cue()], **retry())
        browser = RecordBrowser(self.root)
        try:
            browser.show()
            browser.review_only.click()
            app.processEvents()
            self.assertEqual([r.participant for r in browser.filtered], ["P2"])
            self.assertTrue(browser.review_timing.isVisible())
            with patch("record_browser.show_timing_reviews") as show:
                browser.review_timing.click()
                self.assertEqual(show.call_args.args[2][0][0], "P2")
            view = RatingAnalysis(browser.records, "v1", False, self.root, browser)
            view.show()
            app.processEvents()
            self.assertIn("P2", view.note.text())
            self.assertIn("第 8 个试次", view.note.text())
            self.assertIn("茶", view.note.text())
            self.assertEqual(view._warning_details[0][1], "已纳入")
            view.checks["P2"].click()
            self.assertIn("已排除", view.note.text())
            self.assertEqual(view._warning_details[0][1], "已排除")
            self.assertEqual(view.selected, ["P1"])
            view.close()
            browser.search.setText("P1")
            self.assertFalse(browser.review_timing.isVisible())
        finally:
            browser.close()
            browser.deleteLater()
            C.QCoreApplication.sendPostedEvents(browser, C.QEvent.Type.DeferredDelete)
