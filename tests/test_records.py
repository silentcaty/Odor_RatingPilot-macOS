"""Material history tests using only temporary, synthetic session folders."""
import csv
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from records import LEGACY, export_index, read_record, real_directories, scan, scan_real


class RecordTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.real = self.root / "真实实验"
        self.demo = self.root / "演示"
        self.run = self.real / "Folder01" / "run1"
        self.run.mkdir(parents=True)

    def save(self, folder, filename="session.json", **fields):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / filename).write_text(json.dumps(fields, ensure_ascii=False), encoding="utf-8")

    def test_real_history_includes_version_ids_and_legacy_sessions_only(self):
        self.save(self.run, started_at="2026-01-02", profile_id="old")
        for i, key in enumerate(("original", "demo20", "v20260203_120000_abcdef01", "Lab-2"), 3):
            self.save(self.root / key / "P01" / "run", profile_id=key, executed=True,
                      started_at=f"2026-01-{i:02d}", status="completed")
        self.save(self.root / "unversioned" / "P01" / "run", started_at="2026-01-01")
        for category in ("演示", "自动界面检查", "old.tmp"):
            self.save(self.root / category / "P01" / "run", profile_id="original")
        self.save(self.root / "original" / "P01" / "sim", executed=False)
        self.save(self.root / "original" / "P01" / "auto", synthetic_responses=True)
        (self.root / "other" / "a" / "b").mkdir(parents=True)
        self.assertEqual({p.name for p in real_directories(self.root)},
                         {"真实实验", "original", "demo20", "v20260203_120000_abcdef01", "Lab-2", "unversioned"})
        records = scan_real(self.root)
        self.assertEqual([r.version_id for r in records],
                         ["Lab-2", "v20260203_120000_abcdef01", "demo20", "original", "old", ""])
        self.assertEqual(records[-1].version, LEGACY)
        self.assertFalse(any(r.notice for r in records))
        self.assertEqual(len(scan(self.demo)), 1)
        path = self.root / "清单.csv"
        export_index(path, records + scan(self.demo))
        with path.open(encoding="utf-8-sig", newline="") as stream:
            self.assertEqual([r["类别"] for r in csv.DictReader(stream)], ["真实实验"] * 6 + ["演示"])

    def test_flat_history_recognizes_recovery_and_partial_csv_without_guessing_version(self):
        parent = self.root / "sample" / "P01"
        self.save(parent / "backup", "session.recovery_01.json", status="started")
        (parent / "csv").mkdir()
        (parent / "csv" / "trials.csv").write_text("channel,profile_id\n1,sample\n", encoding="utf-8")
        rows = {r.folder.name: r for r in scan_real(self.root)}
        self.assertEqual(rows["backup"].version, LEGACY)
        self.assertEqual(rows["csv"].version_id, "sample")
        self.assertFalse(scan_real(self.root / "sample"))
        self.assertFalse(real_directories(self.root / "missing"))

    def test_operator_assignment_displays_original_batch_without_overriding_status(self):
        for source, batch in (("A", "I"), ("B", "II")):
            self.save(self.root / "original" / "P01" / batch, profile_id="original",
                      material_assignment={"source": "operator", "original_batch": source},
                      batch=batch, status="completed")
        rows = scan_real(self.root)
        self.assertEqual({(r.batch, r.original_batch) for r in rows}, {("I", "A"), ("II", "B")})
        self.assertTrue(all(r.state == "已完成" and not r.notice for r in rows))

    def test_misfiled_snapshot_retains_version_and_exit_warning(self):
        self.save(self.root / "original" / "P01" / "run", profile_id="rev2", shutdown_error="warning",
                  material_assignment=dict(source="inferred", original_batch="B"))
        record, = scan_real(self.root)
        self.assertEqual((record.version_id, record.original_batch), ("rev2", ""))
        self.assertIn("退出设备", record.notice)
        self.assertIn("目录 original", record.notice)

    def test_startup_notices_include_legacy_failures_without_rewriting_any_results(self):
        failed = dict(event="all_close", status="failed")
        for fields, expected in (
                (dict(startup_error="启动失败", shutdown_error="cleanup"), "退出设备"),
                (dict(commands=[], error="Cannot configure port"), "串口配置失败"),
                (dict(commands=[failed]*3), "全关指令均写入失败"),
                (dict(commands=[failed, dict(event="all_close", status="written")]), ""),
                (dict(commands=[failed, dict(event="open", status="failed")]), "")):
            self.save(self.run, status="error", executed=True, trials=[], **fields)
            snapshot = self.run / "session.json"
            original = snapshot.read_bytes()
            record = read_record(self.run)
            self.assertEqual(record.state, "出错")
            if expected:
                self.assertIn(expected, record.notice)
            else:
                self.assertFalse(record.notice)
            self.assertEqual(snapshot.read_bytes(), original)
        self.save(self.run, executed=True, status="completed", profile_id="v1", startup_recovered=True)
        record = read_record(self.run)
        self.assertEqual(record.state, "已完成")
        self.assertFalse(record.notice)
        self.assertFalse(record.needs_review)

    def test_same_name_different_ids_and_separate_categories(self):
        self.save(self.run, config=dict(material_profile=dict(id="v1", name="复测")))
        self.save(self.run.parent / "run2", profile_id="v2", profile_name="复测")
        self.save(self.demo / "Folder01" / "run1", profile_name="复测")
        a, b = scan(self.real)
        demo, = scan(self.demo)
        self.assertEqual([a.version, b.version, demo.version], ["复测"] * 3)
        self.assertEqual({a.version_id, b.version_id}, {"v1", "v2"})
        self.assertEqual(len({a.version_key, b.version_key, demo.version_key}), 3)

    def test_partial_sessions_keep_status_and_show_started_and_completed_counts(self):
        for status, state, reason in [("error", "出错", "中途出错"), ("aborted", "已中止", "已中止"),
                                      ("started", "未完成", "尚未完成")]:
            with self.subTest(status=status):
                self.save(self.run, status=status, executed=True,
                          trials=[dict(channel=1, status="completed"), dict(channel=2, status="rating")])
                record, = scan_real(self.root)
                self.assertEqual(record.state, state)
                self.assertIn(reason, record.notice)
                self.assertIn("保留 2 个试次，其中 1 个已完成", record.notice)
                self.assertEqual(len(record.materials), 2)

    def test_legacy_error_still_has_its_own_manifest_and_both_identifiers(self):
        self.save(self.run, participant="Lab 01", config=dict(batch="A"), status="error",
                  trials=[], odor_manifest=[dict(channel=10, odor_id="X10", operator_label="乙"),
                                            dict(channel=2, odor_id="X02", operator_label="甲")])
        row, = scan(self.real)
        self.assertEqual((row.participant, row.folder_id), ("Lab 01", "Folder01"))
        self.assertTrue(row.matches(" lab 01 ") and row.matches("folder01"))
        self.assertEqual((row.version, row.version_id, row.batch, row.state), (LEGACY, "", "A", "出错"))
        self.assertEqual(row.materials, (("CH2", "", "X02", "甲", "", ""),
                                         ("CH10", "", "X10", "乙", "", "")))

    def test_damaged_or_conflicting_records_do_not_hide_other_runs(self):
        (self.run / "session.json").write_bytes(b"{")
        self.save(self.run.parent / "conflict", profile_id="v1", config=dict(active_profile="v2"))
        self.save(self.run.parent / "ok", status="completed", shutdown_error="warning")
        rows = {r.folder.name: r for r in scan(self.real)}
        for name in ("run1", "conflict"):
            self.assertTrue(rows[name].notice)
            self.assertEqual(rows[name].version_id, "")
        self.assertEqual(rows["ok"].state, "已完成")
        self.assertTrue(rows["ok"].notice)

    def test_latest_readable_recovery_wins_without_changing_files(self):
        self.save(self.run, status="started", saved_at="2026-01-01")
        self.save(self.run, "session.recovery_a.json", status="completed", saved_at="2026-01-02")
        (self.run / "session.recovery_b.json").write_bytes(b"broken")
        before = {p: p.read_bytes() for p in self.run.iterdir()}
        row, = scan(self.real)
        self.assertEqual(row.state, "已完成")
        self.assertIn("恢复", row.notice)
        self.assertEqual({p: p.read_bytes() for p in self.run.iterdir()}, before)

    def test_material_sheet_fallback_excludes_empty_bottles_and_air(self):
        (self.run / "session.json").write_bytes(b"broken")
        (self.run / "materials.csv").write_text(
            "版本 ID,版本名称,批次,通道,瓶号,用途,材料编号,材料名称,浓度,单位\n"
            "v3,试配,II,CH1,C1,评分气味,X01,材料甲,5,%\n"
            "v3,试配,II,CH2,C2,空瓶,,空瓶,,\n"
            "v3,试配,II,CH12,D6,清洁空气,,清洁空气,,\n", encoding="utf-8-sig")
        row = read_record(self.run)
        self.assertEqual((row.version_id, row.version, row.batch), ("v3", "试配", "II"))
        self.assertEqual(row.materials, (("CH1", "C1", "X01", "材料甲", "5", "%"),))
        self.assertTrue(row.notice)
        self.assertNotEqual(row.state, "已完成")

    def test_trial_fallback_collapses_repeats_and_flags_conflicts(self):
        path = self.run / "trials.csv"
        line = "Test,dimensions,v4,复测,I,1,X01,材料甲\n"
        header = "participant,mode,profile_id,profile_name,batch,channel,odor_id,operator_label\n"
        path.write_text(header + line * 2, encoding="utf-8")
        row = read_record(self.run)
        self.assertEqual((row.participant, row.version_id, len(row.materials)), ("Test", "v4", 1))
        self.assertTrue(row.notice)
        path.write_text(header + line + line.replace("材料甲", "材料乙"), encoding="utf-8")
        self.assertFalse(read_record(self.run).materials)

    def test_index_excludes_answers_escapes_formulas_and_never_overwrites(self):
        self.save(self.run, participant=" =1+1", profile_name="+2", profile_id="-3", batch="@x",
                  responses=[dict(selected_label="私人作答")],
                  trials=[dict(channel=1, operator_label="材料甲", odor_intensity="私密分数")])
        path = self.root / "索引.csv"
        export_index(path, scan(self.real))
        with path.open(encoding="utf-8-sig", newline="") as stream:
            row, = csv.DictReader(stream)
        self.assertEqual(row["类别"], "真实实验")
        self.assertIn("材料甲", row["本批记录的气味材料"])
        self.assertEqual([row[k] for k in ("记录内编号", "材料版本", "版本 ID", "批次")],
                         ["'=1+1", "'+2", "'-3", "'@x"])
        before = path.read_text(encoding="utf-8-sig")
        self.assertNotIn("私人作答", before)
        self.assertNotIn("私密分数", before)
        with self.assertRaises(FileExistsError):
            export_index(path, [])
        self.assertEqual(path.read_text(encoding="utf-8-sig"), before)


if __name__ == "__main__":
    unittest.main()
