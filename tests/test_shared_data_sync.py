"""Offline, synthetic two-site and hostile download tests. No external service."""
import csv
import gzip
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from data_sync import eligible, sync_version
from profiles import layout, load_profile
from rating_stats import export_stats, load_ratings
from records import export_index, read_record, scan_real, version_directory
from test_shared_remote import MemoryRemote


class Remote:
    def __init__(self):
        self.entries = {}
        self.uploads = self.downloads = 0

    def index(self, version):
        return {k: meta for k, (meta, _) in self.entries.get(version, {}).items()}

    def upload(self, version, name, entries):
        self.uploads += 1
        target = self.entries.setdefault(version, {})
        assert not target.keys() & entries.keys()
        target.update(entries)
        return len(entries)

    def download(self, version, key, meta):
        self.downloads += 1
        return self.entries[version][key][1]


class SyncTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.a, self.b = Path(d.name) / "a", Path(d.name) / "b"
        self.remote = Remote()

    def save(self, root, num=1, score=2, version="v1", **kwargs):
        folder = root / version / "S1" / str(num)
        folder.mkdir(parents=True)
        item = dict(channel=1, operator_label="甜橙", role="odor", material_number=1)
        trial = dict(item, trial=1, odor_intensity=score, odor_pleasantness=4, odor_arousal=6,
                     odor_familiarity=5, odor_ratings_confirmed=True, status="completed", room="hidden")
        fields = dict(profile_id=version, profile_name="材料", batch="I", participant="S1",
                      mode="memory", started_at=f"2026-12-01T10:05:{num:02d}", status="completed",
                      executed=True, odor_manifest=[item], trials=[trial], room="hidden",
                      config=dict(port="hidden"), commands=[dict(log="hidden")],
                      responses=[dict(value=6, question_key="memory_pleasantness", log="hidden")])
        fields.update(kwargs)
        (folder / "session.json").write_text(json.dumps(fields), encoding="utf-8")
        (folder / "credentials.txt").write_text("hidden", encoding="utf-8")
        return folder

    def sync(self, root, mode="both", version="v1"):
        return sync_version(root, version, self.remote, mode)

    def test_named_folders_reuse_across_dates_and_resist_collisions(self):
        group = version_directory(self.a, "v1", "材料", "2026-11-30T10:00", "2026-12-01")
        self.assertEqual(group.name, "材料_2026-11-30")
        self.assertEqual(version_directory(self.a, "v1", "材料", "", "2026-12-30"), group)
        self.assertEqual(version_directory(self.a, "v2", "材料", "", "2026-11-30").name,
                         "材料_2026-11-30 (2)")
        unsafe = version_directory(self.a, "v3", "../../bad:*/", "", "2026-12-01")
        self.assertEqual(unsafe.resolve().parent, self.a.resolve())
        self.assertNotIn(":", unsafe.name)
        run = self.save(self.a, airflow_l_min=3)
        run.parent.rename(group / "S1")
        record, = scan_real(self.a)
        self.assertEqual(record.notice, "")
        self.sync(self.a)
        self.sync(self.b)
        downloaded, = scan_real(self.b)
        self.assertEqual(downloaded.airflow_l_min, 3)
        self.assertEqual(downloaded.run_key, record.run_key)
        self.assertEqual(json.loads((downloaded.folder/"session.json").read_text(encoding="utf-8"))
                         ["trials"][0]["airflow_l_min"], 3)
        self.sync(self.b)
        self.assertEqual(self.remote.uploads, 1)

    def test_supplement_preserves_original_private_snapshot_and_foreign_files(self):
        self.remote = MemoryRemote()
        path = self.save(self.a) / "session.json"
        self.sync(self.a)
        self.sync(self.b)
        downloaded, = scan_real(self.b)
        other = downloaded.folder/"session.json"
        previous = other.read_bytes()
        meta = self.remote.index("v1")[downloaded.run_key]
        old = self.remote.download("v1", downloaded.run_key, meta)
        data = json.loads(path.read_bytes())
        data["airflow_l_min"] = 4.5
        data["trials"][0]["airflow_l_min"] = 4.5
        path.write_text(json.dumps(data), encoding="utf-8")
        self.sync(self.a, "download")
        self.assertEqual(self.remote.commits, 1)
        self.sync(self.a, "upload")
        changed = self.remote.index("v1")[downloaded.run_key]
        self.assertEqual(changed, dict(meta, airflow_l_min=4.5))
        self.assertEqual(self.remote.download("v1", downloaded.run_key, changed), old)
        self.sync(self.b, "download")
        self.assertEqual(other.read_bytes(), previous)
        record, = scan_real(self.b)
        self.assertEqual(record.airflow_l_min, 4.5)
        self.sync(self.b)
        self.assertEqual(self.remote.commits, 2)
        path.write_text(json.dumps(dict(data, airflow_l_min=5)), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "气流量"):
            self.sync(self.a)
        self.assertEqual(self.remote.commits, 2)

    def test_flow_analysis_counts_only_selected_runs_and_preserves_unknowns(self):
        self.save(self.a, 1, score=1)
        self.save(self.a, 2, score=4, airflow_l_min=3)
        self.save(self.a, 3, score=7, airflow_l_min=6)
        records = scan_real(self.a)
        self.assertEqual(load_ratings(records, "v1").summarize()[0].trials, 3)
        for flow, expected in ((None, 1), (3, 4), (6, 7)):
            data = load_ratings(records, "v1", airflow=flow)
            summary, = data.summarize()
            self.assertEqual((summary.n, summary.trials, summary.means[0]), (1, 1, expected))
        export_index(self.a/"index.csv", records)
        export_stats(self.a/"stats.csv", data)
        with (self.a/"index.csv").open(encoding="utf-8-sig") as stream:
            self.assertEqual([r["气流量 (L/min)"] for r in csv.DictReader(stream)], ["6", "3", ""])
        with (self.a/"stats.csv").open(encoding="utf-8-sig") as stream:
            self.assertEqual(next(csv.DictReader(stream))["气流量筛选"], "6 L/min")

    def test_bidirectional_distinct_same_number_people_repeats_and_idempotence(self):
        self.save(self.a, 1, 1)
        self.save(self.a, 2, 3)
        self.save(self.b, 3, 6)
        self.sync(self.a)
        self.sync(self.b)
        self.sync(self.a)
        self.sync(self.b)
        self.assertEqual((self.remote.uploads, self.remote.downloads), (2, 3))
        for root in (self.a, self.b):
            records = scan_real(root)
            self.assertEqual(len(records), 3)
            self.assertEqual({r.participant for r in records}, {"S1"})
            rating = load_ratings(records, "v1")
            self.assertIn("S1", rating.participants)
            self.assertEqual(len(rating.participants), 2)
            summary, = rating.summarize()
            self.assertEqual((summary.n, summary.trials, summary.means[0]), (2, 3, 4))

    def test_selection_privacy_memory_and_partial_runs(self):
        folder = self.save(self.a, status="aborted")
        snapshot = folder / "session.json"
        capture = json.loads(snapshot.read_text(encoding="utf-8"))
        capture["trials"][0].update(green_draw_end_s=1.5, green_flip_request_s=2.0,
                                    ratings_flip_return_s=5.2, green_wait_end_s=2.0)
        snapshot.write_text(json.dumps(capture), encoding="utf-8")
        from participant import LOCAL_FILE, normalize_participant, save_participant
        save_participant(folder, normalize_participant("S1", "hidden-local-name", 25, "女"))
        original = (folder / "session.json").read_bytes()
        self.save(self.a, 2, status="started")
        self.save(self.a, 3, executed=False)
        self.save(self.a, 4, synthetic_responses=True)
        self.save(self.a, 5, status="error", trials=[])
        self.save(self.a, 6, version="v2")
        self.save(self.a, 7, status="completed", protocol_version="odor_screening_v3")
        self.save(self.a, 8, trials=[dict(channel=1, status="completed", practice=True)])
        self.sync(self.a, "upload")
        self.assertEqual(set(self.remote.entries), {"v1"})
        _, payload = next(iter(self.remote.entries["v1"].values()))
        raw = gzip.decompress(payload)
        self.assertNotIn(b"hidden", raw)
        for field in (b"green_draw_end_s", b"green_flip_request_s", b"ratings_flip_return_s", b"green_wait_end_s"):
            self.assertNotIn(field, raw)
        self.sync(self.b, "download")
        record, = scan_real(self.b)
        self.assertTrue(eligible(record))
        self.assertTrue(record.origin and record.origin[:8] in record.subject)
        self.assertFalse((record.folder / "credentials.txt").exists())
        self.assertFalse((record.folder / LOCAL_FILE).exists())
        self.assertTrue((folder / LOCAL_FILE).is_file())
        self.assertEqual(load_ratings([record], "v1").partial_runs, 1)
        with (record.folder / "responses.csv").open(encoding="utf-8-sig") as f:
            self.assertEqual(next(csv.DictReader(f))["value"], "6")
        self.assertEqual((folder / "session.json").read_bytes(), original)
        self.assertEqual(self.remote.uploads, 1)

    def test_profile_snapshot_survives_including_unseen_batch_and_dose_conflict_fails(self):
        profile = load_profile(ROOT / "config/config.json", "original")
        items = [r for r in layout(profile, "I") if r["role"] == "odor"]
        self.save(self.a, version="original", profile_name=profile["name"], odor_manifest=items,
                  config=dict(material_profile=profile, port="hidden"))
        self.sync(self.a, version="original")
        self.sync(self.b, version="original")
        record, = scan_real(self.b)
        data = json.loads((record.folder / "session.json").read_text(encoding="utf-8"))
        self.assertEqual(data["config"], {"material_profile": profile})
        self.assertTrue((record.folder / "materials.csv").is_file())
        profile["boxes"][-2]["slots"][0]["concentration"] = "10%"
        self.save(self.b, 2, version="original", profile_name=profile["name"], odor_manifest=items,
                  config=dict(material_profile=profile))
        with self.assertRaisesRegex(ValueError, "材料"):
            self.sync(self.b, version="original")
        self.assertEqual(self.remote.uploads, 1)

    def test_manual_copies_dedup_and_conflicting_run_refused_without_overwrite(self):
        first = self.save(self.a)
        self.sync(self.a)
        second = self.save(self.b)
        self.sync(self.b)
        self.assertEqual((self.remote.uploads, self.remote.downloads), (1, 0))
        shutil.copytree(first, second.parent / "copy")
        self.assertEqual(load_ratings(scan_real(self.b), "v1").summarize()[0].trials, 1)
        conflict = second / "session.json"
        fields = json.loads(conflict.read_text())
        fields["trials"][0]["odor_intensity"] = 7
        conflict.write_text(json.dumps(fields))
        with self.assertRaisesRegex(ValueError, "内容不同"):
            self.sync(self.b)
        self.assertEqual((self.remote.uploads, self.remote.downloads), (1, 0))

    def test_copy_of_whole_data_folder_does_not_merge_new_subjects(self):
        self.save(self.a)
        self.sync(self.a)
        shutil.copytree(self.a, self.b)
        self.save(self.b, 2)
        self.sync(self.b)
        self.sync(self.b)
        self.sync(self.a)
        for root in (self.a, self.b):
            self.assertEqual(load_ratings(scan_real(root), "v1").summarize()[0].n, 2)

    def test_wrong_version_and_malicious_content_never_appear_as_local_records(self):
        self.save(self.a)
        self.save(self.a, 2)
        self.sync(self.a)
        self.remote.entries["v2"] = self.remote.entries["v1"]
        with self.assertRaises(ValueError):
            self.sync(self.b, version="v2")
        target = self.remote.entries["v1"]
        key = list(target)[-1]
        meta, blob = target[key]
        target[key] = meta, b"bad"
        with self.assertRaises(ValueError):
            self.sync(self.b)
        self.assertFalse(scan_real(self.b))
        payload = json.loads(gzip.decompress(blob))
        payload["untrusted_path"] = "../../outside"
        raw = json.dumps(payload).encode()
        blob = gzip.compress(raw)
        meta.update(identity=hashlib.sha256(raw).hexdigest(), sha256=hashlib.sha256(blob).hexdigest(),
                    size=len(blob))
        target[key] = meta, blob
        with self.assertRaises(ValueError):
            self.sync(self.b)
        for version in ("../a", "CON", "a/b", "演示", ""):
            with self.assertRaises(ValueError):
                self.sync(self.b, version=version)
        self.assertFalse(scan_real(self.b))

    def test_download_path_and_csv_do_not_trust_participant_or_label(self):
        self.save(self.a, participant="../device/../bad", responses=[dict(selected_label=" =X")])
        self.sync(self.a)
        self.sync(self.b)
        record, = scan_real(self.b)
        self.assertEqual(record.folder.parents[1].resolve(), (self.b / "材料_2026-12-01").resolve())
        with (record.folder / "responses.csv").open(encoding="utf-8-sig") as f:
            self.assertEqual(next(csv.DictReader(f))["selected_label"], "' =X")


if __name__ == "__main__":
    unittest.main()
