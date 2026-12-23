"""Off-screen operator actions with temporary settings and no physical device."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
try:
    from editor import NAME, CONCENTRATION
    from record_browser import RecordBrowser
    from telemetry import RESPIRATION_FOLDER_PREFIX
    from workbench import C, W, Workbench
except ImportError as exc:
    if not str(exc.name).startswith("PyQt6"):
        raise
    Workbench = None


@unittest.skipIf(Workbench is None, "Requires PyQt6 offscreen")
class WorkbenchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = W.QApplication.instance() or W.QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name) / "试验 空格"
        self.config = folder / "config.json"
        (folder / "profiles").mkdir(parents=True)
        shutil.copyfile(ROOT/"config/profiles/original.json", folder/"profiles/original.json")
        raw = json.loads((ROOT/"config/defaults.json").read_text(encoding="utf-8-sig"))
        raw.update(active_profile="original", batch="II", yellow_s=2, delay_ms=500, port="/dev/cu.usbmodem7101", repeats=1)
        self.config.write_text(json.dumps(raw), encoding="utf-8")
        self.window = Workbench(self.config)
        self.editor = self.window.editor
        self.addCleanup(self.window.deleteLater)

    def test_create_edit_switch_and_reopen(self):
        editor = self.editor
        with patch("editor.NewLayout") as prompt:
            prompt.return_value.count.value.return_value = 1
            editor.new()
        self.assertTrue(editor.dirty)
        editor.name.setText("低浓度 1")
        editor.table.item(0, NAME).setText("示例材料")
        editor.table.item(0, CONCENTRATION).setText("0.05%")
        self.assertFalse(self.window.start.isEnabled())
        editor.save()
        self.assertTrue(self.window.start.isEnabled())
        self.assertEqual(self.window.batch.count(), 1)
        self.assertEqual(self.window.batch.currentText(), "I")
        self.assertEqual(editor.current["boxes"][0]["slots"][0]["odor_id"], "M001")
        cfg, odors = self.window.settings()
        self.assertEqual(cfg["clean_air_channel"], 12)
        self.assertEqual(len(odors), 1)
        self.assertEqual(odors[0]["concentration"], "0.05%")
        saved = editor.current["id"]
        reopened = Workbench(self.config)
        self.addCleanup(reopened.deleteLater)
        self.assertEqual(reopened.editor.current["id"], saved)
        editor.select(editor.versions.findData("original"))
        self.assertEqual(len(self.window.settings()[1]), 11)
        editor.select(editor.versions.findData(saved))
        self.assertEqual(editor.table.item(0, NAME).text(), "示例材料")
        with self.assertRaisesRegex(ValueError, "mapping_confirmed"):
            self.window.settings(execute=True)

    def test_draft_is_not_launched_and_cancel_keeps_it(self):
        self.editor.table.item(0, NAME).setText("编辑中")
        with patch("editor.confirm", return_value=False):
            self.editor.select(self.editor.versions.findData("original"))
        self.assertEqual(self.editor.versions.currentData(), "original")
        self.assertEqual(self.editor.table.item(0, NAME).text(), "编辑中")
        with self.assertRaisesRegex(ValueError, "先保存"):
            self.window.settings()

    def test_twenty_materials_run_as_eleven_then_nine_on_the_same_physical_channels(self):
        win = self.window
        with patch("editor.NewLayout") as prompt:
            prompt.return_value.count.value.return_value = 20
            self.editor.new()
        for row in range(20):
            self.editor.table.item(row, NAME).setText(f"气味 {row+1}")
        self.editor.save()
        for batch, start, count in (("I", 1, 11), ("II", 12, 9)):
            win.batch.setCurrentText(batch)
            cfg, odors = win.settings()
            self.assertEqual(cfg["clean_air_channel"], 12)
            self.assertEqual([o["channel"] for o in odors], list(range(1, count+1)))
            self.assertEqual([o["operator_label"] for o in odors],
                             [f"气味 {n}" for n in range(start, start+count)])

    def test_launch_keeps_real_state_only_in_the_current_console(self):
        win = self.window
        win.subject.setText("T 01")
        win.task.setCurrentIndex(1)
        win.mode.setCurrentIndex(1)
        win.record.setChecked(True)
        win.hardware_checked.setChecked(True)
        win.repeats.setValue(2)
        with patch("workbench.confirm", return_value=True), patch.object(win, "launch") as launch:
            win.run_task()
        argv = launch.call_args.args[0]
        self.assertEqual(argv[0], "memory")
        self.assertIn("--participant=T 01", argv)
        self.assertIn("--record-respiration", argv)
        self.assertIn("--execute", argv)
        self.assertEqual(argv[argv.index("--profile")+1], "original")
        self.assertIn("--batch=II", argv)
        self.assertIn("--no-practice", argv)
        self.assertEqual(win.mode.currentIndex(), 1)
        self.assertTrue(win.record.isChecked())
        self.assertTrue(win.hardware_checked.isChecked())
        cfg = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertNotIn("participant", cfg)
        self.assertFalse(cfg["execute_hardware"])
        self.assertFalse(cfg["mapping_confirmed"])
        self.assertFalse(cfg["delay_calibrated"])
        self.assertEqual(cfg["repeats"], 2)
        reopened = Workbench(self.config)
        self.addCleanup(reopened.deleteLater)
        self.assertEqual(reopened.mode.currentIndex(), 0)
        self.assertFalse(reopened.hardware_checked.isChecked() or reopened.record.isChecked())

    def test_unchecked_setup_can_be_confirmed_with_start_or_cancelled_in_one_dialog(self):
        win = self.window
        win.mode.setCurrentIndex(1)
        win.subject.setText("TEST")
        initial = self.config.read_bytes()
        with patch("workbench.confirm", side_effect=[False, True]) as confirm, \
                patch.object(win, "launch") as launch, patch.object(W.QMessageBox, "warning") as warning:
            win.start.click()
            launch.assert_not_called()
            self.assertFalse(win.hardware_checked.isChecked())
            self.assertEqual(initial, self.config.read_bytes())
            message = confirm.call_args.args[2]
            for phrase in ("瓶位、通道", "空气管路", "鼻端实测延迟", "500 ms", "开始真实实验"):
                self.assertIn(phrase, message)
            win.start.click()
            self.assertEqual(confirm.call_count, 2)
            warning.assert_not_called()
            self.assertTrue(win.hardware_checked.isChecked())
            launch.assert_called_once()
            self.assertTrue({"--confirm-mapping", "--confirm-delay", "--execute"}.issubset(launch.call_args.args[0]))

    def test_check_applies_to_current_hardware_only(self):
        win = self.window
        win.mode.setCurrentIndex(1)
        win.record.setChecked(True)
        for change in (lambda: win.room.setCurrentIndex(1), lambda: win.device_port.setText("/dev/cu.MOCK2"),
                       lambda: win.numbers["delay_ms"].setText("450"), lambda: win.batch.setCurrentText("I"),
                       lambda: self.editor.table.item(0, NAME).setText("新材料")):
            win.hardware_checked.setChecked(True)
            change()
            self.assertFalse(win.hardware_checked.isChecked())
            self.assertEqual(win.mode.currentIndex(), 1)
            self.assertTrue(win.record.isChecked())

    def test_confirmation_cannot_authorize_a_changed_port_or_invalid_fullscreen(self):
        win = self.window
        win.mode.setCurrentIndex(1)
        win.subject.setText("TEST")
        def switch_port(*args):
            win.port.setText("/dev/cu.ANOTHER_PORT")
            return True
        with patch.object(win, "launch") as launch, patch.object(W.QMessageBox, "warning") as warning:
            with patch("workbench.confirm", side_effect=switch_port):
                win.run_task()
            self.assertIn("设置已改变", warning.call_args.args[2])
            self.assertFalse(win.hardware_checked.isChecked())
            win.fullscreen.setChecked(False)
            with patch("workbench.confirm", return_value=True):
                win.run_task()
            self.assertIn("fullscreen", warning.call_args.args[2])
            self.assertFalse(win.hardware_checked.isChecked())
            launch.assert_not_called()

    def test_window_and_help_show_the_packaged_version(self):
        version = (ROOT / "VERSION").read_text(encoding="utf-8-sig").strip()
        win = self.window
        self.assertIn(f"Odor Rating Pilot {version}", win.windowTitle())
        win.resize(1220, 800)
        win.show()
        self.app.processEvents()
        self.assertIn("v" + version, win.guide_button.text())
        win.resize(820, 570)
        self.app.processEvents()
        self.assertIn("v" + version, win.guide_button.toolTip())
        self.assertIn("v" + version, win.guide_button.accessibleName())
        with patch("workbench.G.QDesktopServices.openUrl") as open_url:
            win.guide_button.click()
        self.assertEqual(Path(open_url.call_args.args[0].toLocalFile()), ROOT / "README.md")
        win.close()

    def test_data_button_opens_record_browser_and_retains_folder_access(self):
        root = self.config.parent
        with patch("workbench.ROOT", root), patch("workbench.RecordBrowser") as browser:
            self.window.data_button.click()
            browser.assert_called_once_with(root / "data", self.window)
            browser.return_value.exec.assert_called_once()
        view = RecordBrowser(root / "data")
        self.addCleanup(view.deleteLater)
        self.assertFalse(view.materials.isEnabled() or view.open_run.isEnabled() or view.export.isEnabled())
        with patch("record_browser.G.QDesktopServices.openUrl") as open_url:
            view.open_folder(view.root)
            self.assertEqual(Path(open_url.call_args.args[0].toLocalFile()), root / "data")

    def test_history_filters_by_saved_id_and_uses_both_identifiers(self):
        root = self.config.parent / "旧目录" / "data"
        for category, key in (("真实实验", "v1"), ("真实实验", "v2"), ("演示", "v3")):
            run = root / category / "P01" / key
            run.mkdir(parents=True)
            data = dict(profile_id=key, profile_name="同名版本", participant="P001", batch="I",
                        status="completed", odor_manifest=[dict(channel=1, operator_label=key)])
            (run / "session.json").write_text(json.dumps(data), encoding="utf-8")
        view = RecordBrowser(self.config.parent / "data")
        self.addCleanup(view.deleteLater)
        with patch("record_browser.W.QFileDialog.getExistingDirectory", return_value=str(root)):
            view.choose_root()
        self.assertEqual(view.versions.count(), 3)
        self.assertEqual(view.table.rowCount(), 2)
        self.assertIn("P01", view.hint.text())
        view.versions.setCurrentIndex(1)
        self.assertEqual(view.table.rowCount(), 1)
        key = view.versions.currentData()[0]
        self.assertIn(key, view.detail.text())
        for text in ("p01", "p001", "同名版本", key):
            view.search.setText(text)
            self.assertEqual(view.selected().materials[0][3], key)
        self.assertTrue(view.materials.isEnabled())
        with patch("record_browser.G.QDesktopServices.openUrl") as open_url:
            view.open_run.click()
            self.assertEqual(Path(open_url.call_args.args[0].toLocalFile()), root / "真实实验" / "P01" / key)
        view.search.setText("不存在")
        self.assertFalse(view.open_run.isEnabled() or view.materials.isEnabled())
        view.search.clear()
        view.category.setCurrentIndex(1)
        self.assertEqual(view.selected().version_id, "v3")
        with patch("record_browser.W.QFileDialog.getSaveFileName", return_value=(str(root/"记录.csv"), "")):
            view.export.click()
        index = (root/"记录.csv").read_text(encoding="utf-8-sig")
        self.assertIn("v3", index)
        self.assertNotIn("真实实验", index)

    def test_version_folders_with_no_demo_or_old_category_are_selectable(self):
        root = self.config.parent / "数据" / "data"
        for key in ("original", "v123"):
            run = root / key / "P01" / "run"
            run.mkdir(parents=True)
            data = dict(participant="P01", profile_id=key, profile_name="示例", batch="I",
                        status="completed", material_assignment=dict(source="operator", original_batch="A"))
            (run / "session.json").write_text(json.dumps(data), encoding="utf-8")
        view = RecordBrowser(self.config.parent / "empty")
        self.addCleanup(view.deleteLater)
        with patch("record_browser.W.QFileDialog.getExistingDirectory", return_value=str(root)):
            view.choose_root()
        self.assertEqual(view.table.rowCount(), 2)
        self.assertIn("原始批次为 A", view.hint.text())
        with patch("record_browser.W.QFileDialog.getExistingDirectory", return_value=str(root / "original")):
            view.choose_root()
        self.assertEqual(view.root, root)
        self.assertEqual(view.table.rowCount(), 1)
        self.assertEqual(view.selected().version_id, "original")
        self.assertFalse((root / "真实实验").exists())

    def test_practice_defaults_follow_batch_and_manual_choice_is_sent(self):
        win = self.window
        self.assertFalse(win.practice.isChecked())  # Saved starting batch II.
        win.subject.setText("练习验证")
        for batch, default in (("I", True), ("II", False)):
            win.batch.setCurrentText(batch)
            self.assertEqual(win.practice.isChecked(), default)
            for checked in (default, not default):
                win.practice.setChecked(checked)
                with patch.object(win, "launch") as launch:
                    win.run_task()
                flags = launch.call_args.args[0]
                self.assertEqual("--practice" in flags, checked)
                self.assertEqual("--no-practice" in flags, not checked)
                self.assertIn("--simulate", flags)
        self.assertNotIn("practice", json.loads(self.config.read_text(encoding="utf-8")))

    def test_monitor_hint_describes_split_screen_or_windowed_layout(self):
        win = self.window
        win.subject_screen.setCurrentIndex(0)
        win.view.setChecked(True)
        win.signal.setChecked(True)
        self.assertIn("窗口模式", win.monitor_hint.text())
        win.subject_screen.addItem("外接演示屏", "test-secondary")
        win.subject_screen.setCurrentIndex(win.subject_screen.count()-1)
        self.assertIn("上下分区", win.monitor_hint.text())
        self.assertIn("铺满主试屏", win.monitor_hint.text())
        self.assertIn("模拟", win.monitor_hint.text())

    def test_demo_starts_without_overwriting_lab_version_or_enabling_recording(self):
        win = self.window
        before = self.config.read_bytes()
        shutil.copyfile(ROOT/"config/profiles/demo20.json", self.config.parent/"profiles/demo20.json")
        self.editor.reload()
        win.show_demo()
        self.assertEqual(self.config.read_bytes(), before)
        self.assertEqual(self.editor.table.rowCount(), 20)
        self.assertEqual(win.batch.currentText(), "I")
        self.assertEqual(len(win.settings()[1]), 11)
        win.batch.setCurrentText("II")
        self.assertEqual(len(win.settings()[1]), 9)
        self.assertTrue(win.view.isChecked() and win.signal.isChecked())
        self.assertFalse(win.record.isChecked())
        win.mode.setCurrentIndex(1)
        self.assertFalse(win.signal.isChecked())
        self.assertTrue(win.record.isChecked() and win.record.isEnabled())
        win.mode.setCurrentIndex(0)
        self.assertFalse(win.record.isChecked() or win.record.isEnabled())

    def test_real_tasks_default_to_recording_without_monitor_and_allow_opt_out(self):
        win = self.window
        win.subject.setText("TEST")
        for task in (0, 1):
            win.task.setCurrentIndex(task)
            win.mode.setCurrentIndex(1)
            self.assertFalse(win.view.isChecked() or win.signal.isChecked())
            self.assertTrue(win.record.isChecked() and win.record.isEnabled())
            for enabled in (True, False):
                if not enabled:
                    win.record.setChecked(False)
                with patch("workbench.confirm", return_value=True) as confirm, patch.object(win, "launch") as launch:
                    win.run_task()
                self.assertIn("呼吸采集开启" if enabled else "呼吸采集关闭", confirm.call_args.args[-1])
                args = launch.call_args.args[0]
                self.assertEqual("--record-respiration" in args, enabled)
                self.assertEqual("--no-record-respiration" in args, not enabled)
                self.assertFalse({"--view", "--signal"}.intersection(args))
            win.mode.setCurrentIndex(0)

    def test_indicator_follows_only_this_batch_even_with_split_utf8_path(self):
        win = self.window
        folder = self.config.parent
        metadata = folder / "respiration" / "respiration.json"
        metadata.parent.mkdir()
        metadata.write_text('{"state":"running","valid_samples":1212}', encoding="utf-8")
        data = (RESPIRATION_FOLDER_PREFIX + str(folder) + "\n").encode("utf-8")
        split = data.index("试".encode("utf-8")) + 1
        with patch.object(C.QProcess, "start"):
            win.launch(["dimensions", "--execute", "--record-respiration"], experiment=True)
            indicator = win.respiration_indicator
            with patch.object(win.process, "readAllStandardOutput", side_effect=[
                    b"starting\n" + data[:split], data[split:], f"数据目录：{folder}\n".encode("utf-8")]):
                win.read_output()
                self.assertIsNone(indicator.folder)
                win.read_output()
                self.assertTrue(indicator.timer.isActive())
                self.assertEqual(win.status.text(), "呼吸 采集中 · 1,212 点")
                metadata.write_text('{"state":"stopped","valid_samples":1234}', encoding="utf-8")
                win.finished(0)
            self.assertFalse(indicator.timer.isActive())
            self.assertIsNone(win.respiration_indicator)
            self.assertIn("本批呼吸有效采样点 1,234", win.status.text())
            self.assertIn(str(folder), win.status.text())
            for flags in (["--execute", "--no-record-respiration"], ["--simulate", "--signal"]):
                win.launch(["dimensions", *flags], experiment=True)
                self.assertIsNone(win.respiration_indicator)
                with patch.object(win.process, "readAllStandardOutput", return_value=b""):
                    win.finished(0)
                self.assertNotIn("1,234", win.status.text())

    def test_switching_on_single_display_monitor_is_windowed_and_never_reads_serial_in_demo(self):
        win = self.window
        win.subject.setText("DEMO")
        win.subject_screen.setCurrentIndex(0)
        self.assertFalse(win.view.isChecked() or win.signal.isChecked())
        win.fullscreen.setChecked(True)
        win.view.setChecked(True)
        win.signal.setChecked(True)
        self.assertFalse(win.fullscreen.isChecked())
        self.assertFalse(win.record.isEnabled())
        with patch.object(win, "launch") as launcher:
            win.run_task()
        args = launcher.call_args.args[0]
        self.assertTrue({"--view", "--signal", "--simulate"}.issubset(args))
        self.assertNotIn("--record-respiration", args)
        self.assertNotIn("--execute", args)

    def test_real_monitor_cannot_cover_participant_and_record_only_can_run(self):
        win = self.window
        win.subject.setText("TEST")
        win.subject_screen.setCurrentIndex(0)
        win.mode.setCurrentIndex(1)
        win.signal.setChecked(True)
        self.assertTrue(win.record.isChecked())
        self.assertFalse(win.record.isEnabled())
        win.hardware_checked.setChecked(True)
        with patch.object(W.QMessageBox, "warning") as warning, patch.object(win, "launch") as launch:
            win.run_task()
            launch.assert_not_called()
            self.assertIn("两块", warning.call_args.args[-1])
        win.signal.setChecked(False)
        self.assertTrue(win.record.isEnabled())
        with patch("workbench.confirm", return_value=True), patch.object(win, "launch") as launch:
            win.run_task()
        args = launch.call_args.args[0]
        self.assertIn("--record-respiration", args)
        self.assertNotIn("--signal", args)

    def test_main_navigation_editor_and_draft_actions(self):
        win, editor = self.window, self.editor
        win.show()
        self.app.processEvents()
        self.assertTrue(editor.proceed.isVisible())
        self.assertFalse(editor.name.isVisible() or editor.save_button.isVisible())
        editor.sheet_group.button(1).click()
        self.assertEqual(editor.pages.currentIndex(), 1)
        self.assertTrue(editor.export_button.isVisible())
        editor.sheet_group.button(0).click()
        editor.copy_button.click()
        self.assertTrue(editor.name.isVisible() and editor.save_button.isVisible())
        self.assertFalse(editor.proceed.isVisible() or editor.versions.isVisible())
        self.assertFalse(win.start.isEnabled())
        with patch("editor.confirm", return_value=True):
            editor.cancel_button.click()
        self.assertFalse(editor.dirty)
        editor.proceed.click()
        self.assertEqual(win.tabs.currentIndex(), 1)
        self.assertTrue(win.nav[1][0].isChecked())
        self.assertTrue(win.start.isVisible())
        win.nav[0][0].click()
        self.assertEqual(win.tabs.currentIndex(), 0)
        win.close()

    def test_disclosures_use_one_hardware_confirmation(self):
        win = self.window
        win.show()
        win.nav[1][0].click()
        self.assertFalse(win.numbers["delay_ms"].isVisible())
        self.assertFalse(win.port.isVisible() or win.hardware_checked.isVisible() or win.record.isVisible())
        win.timing_toggle.click()
        win.screen_toggle.click()
        self.assertTrue(win.numbers["delay_ms"].isVisible() and win.subject_screen.isVisible())
        win.timing_toggle.click()
        win.mode.setCurrentIndex(1)
        self.assertTrue(win.port.isVisible() and win.hardware_checked.isVisible())
        self.assertEqual(win.real_box.findChildren(W.QCheckBox), [win.hardware_checked])
        self.assertFalse(win.hardware_checked.isChecked())
        win.nav[2][0].click()
        self.assertFalse(win.device_port.isVisible() or win.log.isVisible())
        win.check_toggle.click()
        self.assertTrue(win.device_port.isVisible())
        win.log_toggle.click()
        self.assertTrue(win.log.isVisible())
        with patch("workbench.C.QProcess.startDetached", return_value=(True, 999)) as start:
            win.waveform_demo()
            self.assertEqual(start.call_args.args[1][-2:], ["observer", "--demo"])
        win.close()

    def test_child_process_simulated_check_in_chinese_path(self):
        win = self.window
        log = self.config.parent/"通道 12.csv"
        with patch.object(W.QMessageBox, "warning") as warning:
            win.launch(["check", "--simulate", "--config", str(self.config),
                        "--log", str(log), "--channel", "12", "--port="])
            process = win.process
            self.assertTrue(process.waitForFinished(30000))
            self.app.processEvents()
            warning.assert_not_called()
        self.assertIsNone(win.process)
        self.assertTrue(win.tabs.isEnabled())
        self.assertIn("演练结束", win.log.toPlainText())
        self.assertIn("0x32", log.read_text(encoding="utf-8-sig"))

    def test_app_quit_does_not_destroy_child_while_console_hidden(self):
        win = self.window
        win.show()
        with patch.object(C.QProcess, "start"):
            win.launch(["dimensions", "--simulate"], experiment=True)
        try:
            self.assertFalse(win.isVisible())
            quit_event = C.QEvent(C.QEvent.Type.Quit)
            self.app.sendEvent(self.app, quit_event)
            self.assertFalse(quit_event.isAccepted())
            self.assertIsNotNone(win.process)
        finally:
            with patch.object(win, "read_output"):
                win.finished(0)
        self.assertTrue(win.isVisible())
        self.assertTrue(win.close())

    def test_twelve_physical_channels_and_no_higher_options(self):
        win = self.window
        self.assertEqual(win.channel.count(), 13)
        win.channel.setCurrentIndex(12)
        with patch.object(win, "launch") as launch:
            win.diagnose(False)
            argv = launch.call_args.args[0]
            self.assertEqual(argv[argv.index("--channel")+1], "12")

    def test_close_only_requires_confirmation_and_ignores_channel_selection(self):
        win = self.window
        win.channel.setCurrentIndex(1)
        win.device_port.setText("/dev/cu.MOCK")
        with patch("workbench.confirm", side_effect=[False, True]) as confirm, \
                patch.object(win, "launch") as launch:
            win.close_check.click()
            launch.assert_not_called()
            win.close_check.click()
            self.assertIn("断开被试管路", confirm.call_args.args[2])
            launch.assert_called_once_with(["check", "--config", str(self.config), "--port=/dev/cu.MOCK",
                                            "--execute", "--close-only"])

    def test_startup_failure_retains_second_batch_and_full_log_without_traceback_popup(self):
        win = self.window
        win.subject.setText("TEST")
        win.batch.setCurrentText("II")
        win.mode.setCurrentIndex(1)
        win.record.setChecked(True)
        win.task.setCurrentIndex(1)
        win.practice.setChecked(True)
        with patch.object(win, "launch") as launch, patch("workbench.confirm", return_value=True):
            win.run_task()
            first = launch.call_args.args[0]
        win.running_batch = True
        win.process = Mock()
        win.log.setPlainText("仪器启动失败：/dev/cu.MOCK 启动全关写入超时，无法确认阀门状态。\n"
                             "退出时保存失败：模拟错误\nTraceback\n" + "x" * 1500)
        with patch.object(win, "read_output"), patch.object(win, "advance_batch") as advance, \
                patch.object(W.QMessageBox, "warning") as warning:
            win.finished(1)
            advance.assert_not_called()
        _, title, message = warning.call_args.args
        self.assertIn("II 批未开始评分", title)
        self.assertIn("/dev/cu.MOCK", message)
        self.assertIn("退出时保存失败", message)
        self.assertNotIn("Traceback", message)
        self.assertLess(len(message), 350)
        self.assertIn("Traceback", win.log.toPlainText())
        self.assertEqual((win.subject.text(), win.batch.currentText()), ("TEST", "II"))
        self.assertEqual(win.mode.currentIndex(), 1)
        self.assertTrue(win.record.isChecked() and win.hardware_checked.isChecked())
        with patch.object(win, "launch") as retry, patch("workbench.confirm", return_value=True) as confirm:
            win.run_task()
            confirm.assert_called_once()
            self.assertEqual(first, retry.call_args.args[0])
        self.assertIsNone(win.process)

    def test_close_check_distinguishes_clean_and_recovered_writes(self):
        win = self.window
        with patch.object(win, "read_output"), patch.object(W.QMessageBox, "warning") as warning:
            win.process = Mock()
            win.log.setPlainText("全关检查完成：/dev/cu.MOCK 主机已写入全关指令。")
            win.finished(0)
            self.assertIn("全关检查完成", win.status.text())
            warning.assert_not_called()
            win.process = Mock()
            win.log.setPlainText("全关检查警告：/dev/cu.MOCK 首次写入超时，重试才写入。")
            win.finished(0)
            self.assertIn("首次写入超时", warning.call_args.args[2])
            self.assertNotIn("全关检查完成", win.status.text())

    def test_manual_changeover_never_starts_next_batch_or_reuses_confirmations(self):
        win = self.window
        win.subject.setText("S25")
        win.batch.setCurrentText("I")
        win.mode.setCurrentIndex(1)
        win.hardware_checked.setChecked(True)
        with patch("workbench.confirm", return_value=True), patch.object(win, "launch") as launch:
            win.advance_batch()
            launch.assert_not_called()
        self.assertEqual(win.subject.text(), "S25")
        self.assertEqual(win.batch.currentText(), "II")
        self.assertFalse(win.practice.isChecked())
        self.assertFalse(win.hardware_checked.isChecked())
        self.assertEqual(win.mode.currentIndex(), 1)
        self.assertIn("C 盒", win.run_summary.text())
        self.assertIn("D 盒", win.run_summary.text())
        self.assertEqual(len(win.settings()[1]), 10)
        win.advance_batch()
        self.assertEqual(win.subject.text(), "")
        self.assertEqual(win.batch.currentText(), "I")
        self.assertTrue(win.practice.isChecked())

    def test_reversed_order_and_optional_alternation_keep_settings_and_flip_practice(self):
        win = self.window
        win.mode.setCurrentIndex(1)
        win.view.setChecked(True)
        win.signal.setChecked(True)
        win.subject.setText("P01")
        win.hardware_checked.setChecked(True)
        win.reverse_next.setChecked(True)
        self.assertEqual(win.batch_order.itemText(1), "II → I")
        win.batch_order.setCurrentIndex(1)
        self.assertEqual(win.batch.currentText(), "II")
        self.assertTrue(win.practice.isChecked())
        self.assertFalse(win.hardware_checked.isChecked())
        with patch("workbench.confirm", return_value=True) as confirm, patch.object(win, "launch") as launch:
            win.advance_batch()
            self.assertEqual((win.subject.text(), win.batch.currentText()), ("P01", "I"))
            self.assertIn("准备 I 批", confirm.call_args.args[2])
            self.assertFalse(win.practice.isChecked())
            win.hardware_checked.setChecked(True)
            win.advance_batch()
            self.assertEqual((win.subject.text(), win.batch.currentText()), ("", "I"))
            self.assertEqual(win.batch_order.currentText(), "I → II")
            self.assertTrue(win.practice.isChecked())
            self.assertFalse(win.hardware_checked.isChecked())
            win.subject.setText("P02")
            win.advance_batch()
            self.assertEqual((win.subject.text(), win.batch.currentText()), ("P02", "II"))
            win.advance_batch()
            self.assertEqual((win.subject.text(), win.batch.currentText()), ("", "II"))
            self.assertEqual(win.batch_order.currentText(), "II → I")
            self.assertTrue(win.practice.isChecked())
            self.assertEqual(confirm.call_count, 2)
            launch.assert_not_called()
        self.assertEqual(win.mode.currentIndex(), 1)
        self.assertTrue(win.record.isChecked() and win.signal.isChecked() and win.view.isChecked())

    def test_three_batches_reverse_in_sequence_and_allow_manual_selection(self):
        win = self.window
        with patch("editor.NewLayout") as prompt:
            prompt.return_value.count.value.return_value = 23
            self.editor.new()
        for row in range(23):
            self.editor.table.item(row, NAME).setText(f"材料 {row+1}")
        self.editor.save()
        win.subject.setText("TEST")
        win.batch_order.setCurrentIndex(1)
        self.assertEqual(win.batch_order.currentText(), "III → II → I")
        self.assertEqual(win.batch.currentText(), "III")
        self.assertTrue(win.practice.isChecked())
        win.practice.setChecked(False)
        with patch.object(win, "launch") as launch:
            win.run_task()
            self.assertTrue({"--batch=III", "--no-practice"}.issubset(launch.call_args.args[0]))
        with patch("workbench.confirm", return_value=True):
            win.advance_batch()
            self.assertEqual(win.batch.currentText(), "II")
            win.advance_batch()
            self.assertEqual(win.batch.currentText(), "I")
            self.assertFalse(win.practice.isChecked())
            win.advance_batch()
            self.assertEqual(win.batch.currentText(), "III")
        win.batch.setCurrentText("II")
        self.assertEqual(win.settings()[0]["batch"], "II")
