"""Fixed material numbering, CH12 reserve and complete simulated sessions."""
import contextlib
import copy
import csv
import io
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import experiment
from profiles import (FIELDS, activate_profile, blank_profile, from_materials, layout, list_profiles,
                      load_profile, material_table, materials, move_profile, profile_path, save_profile,
                      validate_profile)
from protocol import CLOSE_COMMANDS, load_protocol
from protocol_fixtures import write_test_protocol
from rating_state import RatingsState
from test_protocol import FakeUI


def named_draft(count):
    draft = from_materials([dict(operator_label=f"气味 {n}") for n in range(1, count+1)])
    draft.update(name="试配 A", notes="第一轮")
    return draft


class BoxTests(unittest.TestCase):
    def test_auto_batches_cover_each_material_once_and_reserve_ch12(self):
        for count, sizes in [(1, [1]), (6, [6]), (7, [7]), (11, [11]), (12, [11, 1]),
                             (13, [11, 2]), (20, [11, 9]), (22, [11, 11]), (25, [11, 11, 3])]:
            with self.subTest(count=count):
                profile = validate_profile(named_draft(count))
                self.assertEqual([b["box_id"] for b in profile["boxes"]], list("ABCDEF"[:len(sizes)*2]))
                self.assertEqual([p["batch"] for p in profile["batches"]], ["I", "II", "III"][:len(sizes)])
                numbers = []
                for pair, expected in zip(profile["batches"], sizes):
                    rows = layout(profile, pair["batch"])
                    self.assertEqual([r["channel"] for r in rows], list(range(1, 13)))
                    self.assertEqual([r["slot"] for r in rows], list(range(1, 7)) * 2)
                    self.assertEqual([r["role"] for r in rows],
                                     ["odor"] * expected + ["empty"] * (11-expected) + ["clean_air"])
                    self.assertTrue(all(r["material_number"] == "" for r in rows[expected:]))
                    self.assertEqual(rows[-1]["bottle_id"], pair["right"]+"6")
                    self.assertEqual(rows[-1]["operator_label"], "清洁空气")
                    numbers.extend(r["material_number"] for r in rows[:expected])
                self.assertEqual(numbers, list(range(1, count+1)))
                self.assertEqual([item["odor_id"] for item in materials(profile)],
                                 [f"M{n:03}" for n in range(1, count+1)])

    def test_extended_box_and_roman_labels(self):
        profile = validate_profile(named_draft(144))
        self.assertEqual(profile["batches"][3]["batch"], "IV")
        self.assertEqual(profile["batches"][8]["batch"], "IX")
        self.assertEqual(profile["batches"][-1], dict(batch="XIV", left="AA", right="AB"))
        self.assertEqual(layout(profile, "XIV")[0]["bottle_id"], "AA1")

    def test_missing_ids_are_generated_without_overwriting_explicit_ids(self):
        records = [{"operator_label": "A"}, {"operator_label": "B", "odor_id": "m001"},
                   {"operator_label": "C", "odor_id": "M002"}, {"operator_label": "D"}]
        draft = from_materials(records)
        copied = materials(draft)
        self.assertEqual(len({item["odor_id"].casefold() for item in copied}), 4)
        self.assertEqual(copied[1]["odor_id"], "m001")
        self.assertEqual(copied[2]["odor_id"], "M002")
        self.assertNotIn("odor_id", records[0])
        copied[1]["operator_label"] = "changed"
        self.assertEqual(materials(draft)[1]["operator_label"], "B")
        self.assertEqual(len(materials(blank_profile())), 20)
        self.assertEqual(set(materials(blank_profile())[0]), set(FIELDS))

    def test_invalid_counts_and_slots(self):
        for count in (0, -1, True, 1.5, "20"):
            with self.subTest(count=count), self.assertRaises(ValueError):
                blank_profile(count)
        for change in [dict(slot=2), dict(slot=7), dict(slot=True), dict(role="unknown"),
                       dict(operator_label=" "), dict(odor_id=""), dict(onset_delay_ms="inf"),
                       dict(onset_delay_ms="-1"), dict(onset_delay_ms="x"), dict(role="disabled"),
                       dict(role="empty"), dict(role="clean_air"), dict(channel=13), dict(material_number=8)]:
            with self.subTest(change=change):
                draft = named_draft(2)
                draft["boxes"][0]["slots"][0].update(change)
                with self.assertRaises(ValueError):
                    validate_profile(draft)

    def test_invalid_batches_duplicate_boxes_or_materials(self):
        for change in [dict(left="C", right="C"), dict(left="D", right="C"), dict(left="", right=""),
                       dict(right="unknown"), dict(batch=""), dict(batch="I"), dict(batch="B")]:
            with self.subTest(change=change):
                draft = named_draft(13)
                draft["batches"][1].update(change)
                with self.assertRaises(ValueError):
                    validate_profile(draft)
        for change in [dict(box_id="A"), dict(name="A 盒"), dict(name=""), dict(slots=[])]:
            with self.subTest(change=change):
                draft = named_draft(13)
                draft["boxes"][2].update(change)
                with self.assertRaises(ValueError):
                    validate_profile(draft)
        draft = named_draft(13)
        draft["boxes"][2]["slots"][0]["odor_id"] = "m001"
        with self.assertRaisesRegex(ValueError, "编号"):
            validate_profile(draft)

    def test_air_cannot_move_be_removed_or_become_a_trial(self):
        for role in ("odor", "empty", "disabled"):
            with self.subTest(role=role):
                draft = named_draft(11)
                draft["boxes"][1]["slots"][5].update(role=role, operator_label="额外", odor_id="M012")
                with self.assertRaises(ValueError):
                    validate_profile(draft)
        draft = named_draft(11)
        draft["boxes"][0]["slots"][5].update(role="clean_air")
        with self.assertRaisesRegex(ValueError, "清洁空气"):
            validate_profile(draft)

    def test_gaps_and_surplus_empty_pairs_are_rejected(self):
        draft = named_draft(12)
        draft["boxes"][1]["slots"][4] = blank_profile(1)["boxes"][1]["slots"][4]
        with self.assertRaises(ValueError):
            validate_profile(draft)
        draft = named_draft(12)
        draft["boxes"][2]["slots"][0] = blank_profile(1)["boxes"][1]["slots"][0]
        with self.assertRaises(ValueError):
            validate_profile(draft)


class ProfileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = write_test_protocol(self.root)
        cfg = json.loads(self.config.read_text(encoding="utf-8"))
        cfg.update(execute_hardware=True, mapping_confirmed=True, delay_calibrated=True,
                   repeats=1, randomize=False, yellow_s=2, delay_ms=500, fullscreen=True)
        self.config.write_text(json.dumps(cfg), encoding="utf-8")
        self.draft = named_draft(12)
        self.draft.update(id="original", schema=3)
        self.draft["boxes"][2]["slots"][0].update(
            operator_label="甜橙", odor_id="X1", concentration="0.020",
            unit="%", lot="L001", solvent="测试溶剂", notes="复核, 材料", onset_delay_ms="250")
        folder = self.root / "profiles"
        folder.mkdir()
        (folder / "original.json").write_text(json.dumps(self.draft), encoding="utf-8")
        activate_profile(self.config, "original")
        self.version = load_profile(self.config, "original")

    def test_second_batch_single_material_and_empty_bottles(self):
        cfg, rows = load_protocol(self.config, overrides={"batch": "II"}, profile_id="original")
        self.assertEqual(cfg["clean_air_channel"], 12)
        self.assertEqual([r["channel"] for r in rows], [1])
        self.assertEqual(rows[0]["onset_delay_s"], .25)
        self.assertEqual(rows[0]["bottle_id"], "C1")
        self.assertEqual(rows[0]["material_number"], 12)
        physical = layout(self.version, "II")
        self.assertTrue(all(r["role"] == "empty" and r["operator_label"] == "空瓶" for r in physical[1:11]))
        self.assertEqual(physical[-1]["role"], "clean_air")
        self.assertEqual(load_protocol(self.config)[0]["batch"], "I")
        with self.assertRaises(ValueError):
            load_protocol(self.config, overrides={"batch": "不存在"})

    def test_reordering_materials_carries_fields_and_rebuilds_layout(self):
        rows = materials(self.version)
        moved = rows.pop()
        rows.insert(0, moved)
        draft = from_materials(rows)
        draft.update(name="重排")
        version = save_profile(self.config, draft)
        self.assertEqual(version["schema"], 3)
        cfg, selected = load_protocol(self.config, profile_id=version["id"])
        self.assertEqual(cfg["batch"], "I")
        self.assertEqual(selected[0]["bottle_id"], "A1")
        self.assertEqual({key: selected[0][key] for key in FIELDS}, moved)
        table = list(csv.DictReader(io.StringIO(material_table(version))))
        self.assertEqual(len(table), 24)
        self.assertEqual(table[0]["瓶号"], "A1")
        self.assertEqual(table[0]["材料序号"], "1")
        self.assertEqual(table[0]["材料编号"], "X1")

    def test_legacy_profile_load_and_copy_keeps_the_source_unchanged(self):
        legacy = copy.deepcopy(self.draft)
        legacy.update(schema=2, id="legacy")
        legacy["boxes"] = legacy["boxes"][2:3]
        legacy["boxes"][0]["slots"][1]["role"] = "disabled"
        legacy["batches"] = [dict(batch="B", left="", right="C")]
        source = self.root / "profiles" / "legacy.json"
        source.write_text(json.dumps(legacy), encoding="utf-8")
        before = source.read_bytes()
        old = load_profile(self.config, "legacy")
        self.assertEqual(old["schema"], 2)
        with self.assertRaisesRegex(ValueError, "复制"):
            load_protocol(self.config, profile_id="legacy")
        self.assertEqual(layout(old, "B")[6]["operator_label"], "甜橙")
        with self.assertRaises(ValueError):
            save_profile(self.config, old)
        with self.assertRaisesRegex(ValueError, "复制"):
            activate_profile(self.config, old["id"])
        self.assertEqual(load_protocol(self.config)[0]["active_profile"], "original")
        draft = from_materials(materials(old))
        draft.update(name="复制旧版", id=old["id"])
        version = save_profile(self.config, draft)
        self.assertEqual(version["based_on"], "legacy")
        self.assertEqual(version["schema"], 3)
        self.assertEqual(layout(version, "I")[0]["bottle_id"], "A1")
        self.assertEqual(materials(version), materials(old))
        self.assertEqual(source.read_bytes(), before)

    def test_switch_versions_does_not_modify_history_or_reuse_confirmations(self):
        cfg, _ = load_protocol(self.config)
        self.assertFalse(cfg["execute_hardware"])
        self.assertFalse(cfg["mapping_confirmed"])
        self.assertFalse(cfg["delay_calibrated"])
        draft = copy.deepcopy(self.version)
        draft["boxes"][2]["slots"][0].update(concentration="1:100", unit="", onset_delay_ms="")
        draft["name"] = "次轮"
        draft["boxes"][2]["slots"][0]["operator_label"] = "甜橙第二轮"
        second = save_profile(self.config, draft)
        self.assertNotEqual(second["id"], "original")
        self.assertEqual(second["based_on"], "original")
        self.assertEqual(load_protocol(self.config, overrides={"batch": "II"})[1][0]["concentration"], "0.020")
        activate_profile(self.config, second["id"])
        cfg, rows = load_protocol(self.config, overrides={"batch": "II"})
        self.assertEqual(cfg["batch"], "II")
        self.assertEqual(rows[0]["concentration"], "1:100")
        self.assertEqual(rows[0]["onset_delay_s"], .5)
        self.assertEqual(len(list_profiles(self.config)[0]), 2)
        activate_profile(self.config, "original")
        self.assertEqual(load_protocol(self.config)[1][0]["profile_name"], "试配 A")
        before = self.config.read_bytes()
        with self.assertRaises(ValueError):
            activate_profile(self.config, "../config")
        self.assertEqual(self.config.read_bytes(), before)

    def test_delete_current_resets_to_builtin_and_restores_exact_file_without_activation(self):
        saved = save_profile(self.config, self.version)
        activate_profile(self.config, saved["id"])
        cfg = json.loads(self.config.read_bytes())
        cfg.update(batch="II", execute_hardware=True, mapping_confirmed=True, delay_calibrated=True)
        self.config.write_text(json.dumps(cfg), encoding="utf-8")
        source = profile_path(self.config, saved["id"])
        content = source.read_bytes()
        move_profile(self.config, saved)
        self.assertFalse(source.exists())
        self.assertEqual(list_profiles(self.config), ([self.version], []))
        self.assertEqual(list_profiles(self.config, deleted=True), ([saved], []))
        cfg = json.loads(self.config.read_bytes())
        self.assertEqual((cfg["active_profile"], cfg["batch"]), ("original", "I"))
        for field in ("execute_hardware", "mapping_confirmed", "delay_calibrated"):
            self.assertFalse(cfg[field])
        move_profile(self.config, saved, restore=True)
        self.assertEqual(source.read_bytes(), content)
        self.assertEqual(list_profiles(self.config, deleted=True), ([], []))
        self.assertEqual(json.loads(self.config.read_bytes()), cfg)

    def test_move_blocks_builtin_modified_invalid_and_conflicting_versions(self):
        for key in ("original", "DEMO20", "Original", "../original"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                move_profile(self.config, dict(self.version, id=key))
        saved = save_profile(self.config, self.version)
        source = profile_path(self.config, saved["id"])
        before = self.config.read_bytes()
        with self.assertRaisesRegex(ValueError, "修改"):
            move_profile(self.config, dict(saved, name="已改名"))
        content = source.read_bytes()
        move_profile(self.config, saved)
        source.write_bytes(b"another file")
        with self.assertRaisesRegex(ValueError, "未覆盖"):
            move_profile(self.config, saved, restore=True)
        self.assertEqual(source.read_bytes(), b"another file")
        self.assertEqual(profile_path(self.config, saved["id"], deleted=True).read_bytes(), content)
        self.assertEqual(self.config.read_bytes(), before)

    def test_config_write_failure_rolls_back_move(self):
        saved = save_profile(self.config, self.version)
        activate_profile(self.config, saved["id"])
        before = self.config.read_bytes()
        with patch("profiles.atomic_write_text", side_effect=PermissionError), self.assertRaises(PermissionError):
            move_profile(self.config, saved)
        self.assertEqual(self.config.read_bytes(), before)
        self.assertEqual(load_profile(self.config, saved["id"]), saved)
        self.assertEqual(list_profiles(self.config, deleted=True), ([], []))

    def test_real_run_requires_fresh_confirmations_and_respects_timing(self):
        with self.assertRaisesRegex(ValueError, "mapping_confirmed"):
            load_protocol(self.config, True)
        with self.assertRaisesRegex(ValueError, "delay_ms"):
            load_protocol(self.config, True, dict(mapping_confirmed=True))
        cfg, rows = load_protocol(self.config, True, dict(mapping_confirmed=True, delay_calibrated=True))
        self.assertTrue(cfg["execute_hardware"])
        self.assertEqual(cfg["clean_air_channel"], 12)
        self.assertEqual(len(rows), 11)
        with self.assertRaisesRegex(ValueError, "黄色"):
            load_protocol(self.config, overrides=dict(delay_ms=2001))

    def test_missing_command_for_odor_or_air_blocks_before_controller(self):
        for channel in (1, 12):
            with self.subTest(channel=channel), patch.dict(CLOSE_COMMANDS), \
                    patch.dict(sys.modules, {"serial": None, "psychopy": None}), \
                    patch.object(experiment, "ValveController") as controller:
                del CLOSE_COMMANDS[channel]
                with self.assertRaisesRegex(ValueError, f"CH{channel}"):
                    experiment.main("memory", ["--batch", "II", "--config", str(self.config),
                                    "--execute", "--confirm-mapping", "--confirm-delay", "--participant", "X"])
                controller.assert_not_called()

    def test_actual_task_uses_same_material_in_all_outputs(self):
        ui = FakeUI()
        ui.refresh_hz = 60
        ui.page = lambda *a, **kw: None
        ui.close = lambda: None
        ui.question = lambda *a, **kw: dict(value=4, timeout=False)

        def ratings(trial, on_change):
            state = RatingsState([key for key, _, _ in experiment.ODOR_QUESTIONS], ui.now())
            for key in state.rows:
                state.choose(key, 4, ui.now())
            on_change(state.submit(ui.now(), "space"))
        ui.odor_ratings = ratings
        out = self.root / "两次 测试" / "一次"
        with patch.dict(sys.modules, {"psychopy": types.SimpleNamespace(__version__="test"), "serial": None}), \
                patch.object(experiment, "PsychoPyUI", return_value=ui), contextlib.redirect_stdout(io.StringIO()):
            experiment.main("memory", ["--batch", "II", "--profile", "original", "--config", str(self.config),
                                       "--simulate", "--participant", "测试", "--output", str(out)])
        data = json.loads((out/"session.json").read_text(encoding="utf-8"))
        self.assertEqual(data["status"], "completed")
        self.assertEqual(data["config"]["material_profile"], self.version)
        self.assertEqual(data["config"]["batch"], "II")
        self.assertEqual(data["batch"], "II")
        self.assertEqual(data["profile_id"], "original")
        self.assertEqual([c["channel"] for c in data["commands"]], [None, 12, 12, 1, 1, 12, 12])
        self.assertFalse(any(c["executed"] for c in data["commands"]))
        expected = dict(profile_id="original", batch="II", channel="1", box_id="C",
                        box_name="C 盒", slot="1", bottle_id="C1", material_number="12")
        for key in ("odor_id", "operator_label", "concentration", "unit", "lot", "solvent", "notes"):
            expected[key] = self.draft["boxes"][2]["slots"][0][key]
        for file, count in [("trials.csv", 1), ("responses.csv", 5)]:
            with (out/file).open(encoding="utf-8-sig", newline="") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), count)
            for record in rows:
                self.assertEqual({key: record[key] for key in expected}, expected)
        with (out/"materials.csv").open(encoding="utf-8-sig", newline="") as f:
            self.assertEqual(f.read(), material_table(self.version, "II"))
            f.seek(0)
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 12)
        self.assertEqual([r["通道"] for r in rows], [f"CH{i}" for i in range(1, 13)])
        self.assertEqual((rows[0]["味源盒"], rows[0]["盒内位置"], rows[0]["材料名称"]), ("C 盒", "1", "甜橙"))
        self.assertEqual(rows[11]["用途"], "清洁空气")
        self.assertEqual(load_protocol(self.config)[0]["batch"], "I")
