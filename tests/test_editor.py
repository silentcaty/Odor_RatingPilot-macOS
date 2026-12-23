"""Exercise the operator sheet without a display, lab settings or serial devices."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from profiles import from_materials, layout, materials, save_profile
try:
    from editor import C, G, W, MaterialEditor, ProfileManager, NAME, CONCENTRATION
except ImportError as exc:
    if not str(exc.name).startswith("PyQt6"):
        raise
    MaterialEditor = None


@unittest.skipIf(MaterialEditor is None, "Requires PyQt6 offscreen")
class EditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = W.QApplication.instance() or W.QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.config = Path(temp.name) / "config.json"
        draft = from_materials([dict(operator_label=f"材料 {i+1}") for i in range(20)])
        draft["name"] = "预试"
        draft["boxes"][0]["slots"][0].update(concentration="0.01", unit="%", lot="批号", onset_delay_ms="450")
        self.version = save_profile(self.config, draft)
        self.config.write_text(json.dumps(dict(active_profile=self.version["id"], batch="II")), encoding="utf-8")
        self.editor = MaterialEditor(self.config)
        self.addCleanup(self.editor.deleteLater)
        warning = patch.object(W.QMessageBox, "warning")
        self.warning = warning.start()
        self.addCleanup(warning.stop)

    def change_count(self, count, new=False, confirmed=True):
        with patch("editor.NewLayout") as dialog, patch("editor.confirm", return_value=confirmed):
            dialog.return_value.count.value.return_value = count
            if new:
                self.editor.new()
            else:
                self.editor.resize_materials()

    def paste(self, r, c, text):
        sheet = self.editor.table
        sheet.setCurrentCell(r, c)
        paste = G.QKeyEvent(C.QEvent.Type.KeyPress, C.Qt.Key.Key_V, C.Qt.KeyboardModifier.ControlModifier)
        with patch.object(self.app.clipboard(), "text", return_value=text):
            sheet.keyPressEvent(paste)

    def test_row_count_excludes_air_and_unused_slots(self):
        e = self.editor
        self.assertEqual(e.table.rowCount(), 20)
        self.assertTrue(e.table.isColumnHidden(6))
        for i, expected in ((0, ["1", "I", "A1", "CH1"]), (10, ["11", "I", "B5", "CH11"]),
                            (11, ["12", "II", "C1", "CH1"]), (19, ["20", "II", "D3", "CH9"])):
            for col, value in enumerate(expected):
                cell = e.table.item(i, col)
                self.assertEqual(cell.text(), value)
                self.assertFalse(cell.flags() & C.Qt.ItemFlag.ItemIsEditable)
        e.pages.setCurrentIndex(1)
        self.assertEqual(e.connections.rowCount(), 12)
        for r, bottle, role in ((5, "B6", "清洁空气"), (9, "D4", "空瓶"),
                                (10, "D5", "空瓶"), (11, "D6", "清洁空气")):
            self.assertEqual(e.connections.item(r, 5).text(), bottle)
            self.assertEqual(e.connections.item(r, 6).text(), role)

    def test_new_only_requires_material_names(self):
        self.change_count(23, new=True)
        e = self.editor
        self.assertTrue(e.dirty)
        self.assertIsNone(e.current)
        self.assertEqual(e.table.rowCount(), 23)
        e.save()
        self.warning.assert_called_once()
        self.warning.reset_mock()
        self.assertEqual(e.table.currentRow(), 0)
        self.paste(0, NAME, "\r\n".join(f"样品 {i+1}" for i in range(23)))
        e.save()
        self.warning.assert_not_called()
        self.assertFalse(e.dirty)
        self.assertEqual(layout(e.current, "III")[0]["operator_label"], "样品 23")
        self.assertEqual(layout(e.current, "II")[0]["operator_label"], "样品 12")
        self.assertTrue(all(not r["concentration"] for r in materials(e.current)))

    def test_copy_preserves_advanced_fields_and_original(self):
        e = self.editor
        e.copy_version()
        self.assertTrue(e.dirty)
        e.name.setText("新配方")
        self.assertEqual(e.table.item(0, CONCENTRATION).text(), "0.01%")
        self.paste(10, NAME, "橙\t0.03%\r\n柠檬\t5 mg/mL\r\n")
        e.save()
        self.warning.assert_not_called()
        self.assertEqual(e.current["based_on"], self.version["id"])
        self.assertEqual(materials(e.current)[0], materials(self.version)[0])
        self.assertEqual(layout(e.current, "I")[10]["concentration"], "0.03%")
        self.assertEqual(layout(e.current, "II")[0]["concentration"], "5 mg/mL")
        self.assertEqual(layout(e.current, "I")[11]["role"], "clean_air")
        e.select(e.versions.findData(self.version["id"]))
        self.assertEqual(e.table.item(10, NAME).text(), "材料 11")
        e.table.item(0, CONCENTRATION).setText("8 ppm")
        self.assertEqual(e.records()[0]["unit"], "")
        e.advanced.setChecked(True)
        self.assertFalse(e.table.isColumnHidden(6))
        self.assertEqual(e.table.item(0, 9).text(), "450")

    def test_manager_protects_drafts_and_builtins_and_confirms_deletion(self):
        e = self.editor
        e.table.item(0, NAME).setText("还没保存")
        self.assertFalse(e.manage_action.isEnabled())
        with patch("editor.ProfileManager") as manager:
            e.manage_versions()
            manager.assert_not_called()
        self.assertEqual(e.records()[0]["operator_label"], "还没保存")
        original = dict(self.version, id="original", name="内置")
        (self.config.parent / "profiles/original.json").write_text(json.dumps(original), encoding="utf-8")
        e.reload()
        self.assertTrue(e.manage_action.isEnabled())
        manager = ProfileManager(e)
        manager.table.selectRow(e.versions.findData("original"))
        self.assertFalse(manager.remove.isEnabled())
        manager.table.selectRow(e.versions.findData(self.version["id"]))
        with patch("editor.confirm", return_value=False) as decline:
            manager.remove.click()
        self.assertIn(self.version["id"], decline.call_args.args[2])
        self.assertEqual(e.current, self.version)
        with patch("editor.confirm", return_value=True):
            manager.remove.click()
        self.assertEqual(e.current, original)
        self.assertEqual(e.versions.count(), 1)
        manager.deleted.click()
        manager.table.selectRow(0)
        self.assertEqual(manager.selected, self.version)
        manager.restore.click()
        self.assertEqual(e.current, original)
        self.assertEqual(manager.selected, self.version)
        manager.use.click()
        self.assertEqual(e.current, self.version)
        self.warning.assert_not_called()

    def test_delete_other_profile_preserves_temporary_selection_and_saved_settings(self):
        e = self.editor
        another = save_profile(self.config, dict(self.version, name="其他"))
        demo = dict(self.version, id="demo20", name="临时演示")
        (self.config.parent / "profiles/demo20.json").write_text(json.dumps(demo), encoding="utf-8")
        before = self.config.read_bytes()
        e.reload()
        e.versions.setCurrentIndex(e.versions.findData("demo20"))
        e.show_version(demo)
        e.pages.setCurrentIndex(1)
        manager = ProfileManager(e)
        manager.table.selectRow(e.versions.findData(another["id"]))
        with patch("editor.confirm", return_value=True):
            manager.remove.click()
        self.assertEqual(e.current, demo)
        self.assertEqual(e.versions.currentData(), "demo20")
        self.assertEqual(e.pages.currentIndex(), 1)
        self.assertNotIn(another["id"], e.profiles)
        self.assertEqual(self.config.read_bytes(), before)
        self.warning.assert_not_called()

    def test_manager_refuses_unreadable_settings_and_preserves_current_sheet(self):
        self.config.write_text("{}", encoding="utf-8")
        with patch("editor.ProfileManager") as manager:
            self.editor.manage_versions()
            manager.assert_not_called()
        self.warning.assert_called_once()
        self.assertEqual(self.editor.current, self.version)

    def test_resize_preserves_edits_and_declined_shrink(self):
        e = self.editor
        e.table.item(0, NAME).setText("保留")
        self.change_count(33)
        self.assertEqual(e.table.rowCount(), 33)
        self.assertEqual(e.table.item(32, 2).text(), "F5")
        self.change_count(1, confirmed=False)
        self.assertEqual(e.table.rowCount(), 33)
        self.change_count(1)
        self.assertEqual(e.table.rowCount(), 1)
        self.assertEqual(e.table.item(0, NAME).text(), "保留")
        self.assertEqual(e.records()[0]["lot"], "批号")
        self.assertEqual(len(e.draft()["batches"]), 1)
        with patch("editor.confirm", return_value=True):
            e.revert()
        self.assertEqual(e.table.rowCount(), 20)

    def test_invalid_paste_never_changes_hidden_or_readonly_cells(self):
        before = self.editor.draft()
        self.paste(0, 0, "改序号")
        for invalid in ('"跨\n行"\t1', '不齐\t1\n下一行', '超出范围\n' * 30, '名称\t1\t隐藏编号'):
            self.paste(0, NAME, invalid)
        self.assertEqual(self.warning.call_count, 5)
        self.assertEqual(self.editor.draft(), before)

    def test_legacy_copy_requires_resave_and_never_replaces_original(self):
        e = self.editor
        legacy = dict(self.version, schema=2, id="old")
        path = self.config.parent / "profiles/old.json"
        path.write_text(json.dumps(legacy), encoding="utf-8")
        original = path.read_bytes()
        e.reload()
        e.select(e.versions.findData("old"))
        self.assertTrue(e.dirty)
        self.assertFalse(e.legacy.isHidden())
        self.assertEqual(json.loads(self.config.read_text(encoding="utf-8"))["active_profile"], self.version["id"])
        e.name.setText("旧版复用")
        e.save()
        self.warning.assert_not_called()
        self.assertEqual(e.current["schema"], 3)
        self.assertEqual(e.current["based_on"], "old")
        self.assertEqual(path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
