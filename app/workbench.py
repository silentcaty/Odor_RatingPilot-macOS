"""Chinese operator console. Experiments and device tools run in isolated processes."""
from __future__ import annotations

import codecs
import json
import sys
import tempfile
from pathlib import Path

from qt_compat import C, G, W, MACOS, enable_high_dpi
from operator_zoom import WindowZoom, scaled_style

from displays import qt_display_keys
from editor import Choice, MaterialEditor, button, confirm, row
from hardware import STARTUP_FAILURE_PREFIX, check_channel
from participant import GENDERS, has_details, normalize_participant
from profiles import CHANNELS, DEFAULT_CONFIG, ROOT, connection_summary, layout as box_layout, ROLES
from protocol import DEFAULT_AIRFLOW, load_protocol, number, trial_order, unmapped_channels
from record_browser import RecordBrowser
from settings import NUMERIC_FIELDS, write_defaults
from telemetry import RESPIRATION_FOLDER_PREFIX, RespirationProgress
from theme import BLUE, CheckBox, CountBox, LabSignature, icon, label, restyle, separator, setup_theme


def choice(*items):
    field = Choice()
    field.addItems(items)
    return field


def scrollable(widget):
    area = W.QScrollArea()
    area.setFrameShape(W.QFrame.Shape.NoFrame)
    area.setWidgetResizable(True)
    area.setWidget(widget)
    area.viewport().setAutoFillBackground(False)
    return area


class StatusLine(W.QLabel):
    def setText(self, text):
        super().setText(text)
        self.setVisible(bool(text))


class RespirationIndicator(C.QObject):
    """A session-scoped status item: no window or focus change on the participant display."""
    def __init__(self, console):
        super().__init__(console)
        self.console = console
        self.progress = RespirationProgress()
        self.last_level = None
        self.folder = None
        self.pending = ""
        self.bar = self.item = self.tray = None
        self.timer = C.QTimer(self)
        self.timer.timeout.connect(self.refresh)
        if W.QApplication.platformName() == "cocoa":
            try:
                import AppKit
                self.bar = AppKit.NSStatusBar.systemStatusBar()
                self.item = self.bar.statusItemWithLength_(AppKit.NSVariableStatusItemLength)
                self.item.button().setToolTip_("本批呼吸采集状态和累计有效采样点数")
            except Exception as exc:
                self.remove_item()
                console.log.appendPlainText(f"菜单栏提示不可用，呼吸采集设置不变。{exc}")
        elif sys.platform == "win32" and W.QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = W.QSystemTrayIcon(console)
            self.tray.setIcon(icon("signal", BLUE))
            self.tray.show()
        self.show_text("准备采集")

    def remove_item(self):
        if self.item is not None:
            try:
                self.bar.removeStatusItem_(self.item)
            except Exception as exc:
                self.console.log.appendPlainText(f"移除菜单栏提示失败。{exc}")
            self.item = None

    @staticmethod
    def terminal(text):
        try:
            if sys.stdout and sys.stdout.isatty():
                print(text, end="", flush=True)
        except (OSError, ValueError):
            pass  # Closing the launch terminal must not affect the experiment.

    def read_output(self, chunk):
        if self.folder is not None:
            return
        # QProcess may split the UTF-8 path across several readyRead callbacks.
        *lines, self.pending = (self.pending + chunk).split("\n")
        for line in lines:
            if line.startswith(RESPIRATION_FOLDER_PREFIX):
                self.folder = Path(line[len(RESPIRATION_FOLDER_PREFIX):].rstrip("\r"))
                self.refresh()
                self.timer.start(500)
                break

    def show_text(self, text):
        message = "呼吸 " + text
        self.console.status.setText(message)
        if self.item is not None:
            try:
                self.item.button().setTitle_(message)
            except Exception as exc:
                self.remove_item()
                self.console.log.appendPlainText(f"菜单栏提示不可用，呼吸采集设置不变。{exc}")
        if self.tray is not None:
            self.tray.setToolTip(message)
        self.terminal("\r" + message.ljust(36))

    def refresh(self):
        text, level = self.progress.poll(self.folder)
        self.show_text(text or "等待状态")
        if self.tray is not None and level != self.last_level:
            self.last_level = level
            color = {"error": "#DC2626", "ok": "#008578"}.get(self.last_level, "#D97706")
            self.tray.setIcon(icon("signal", color))

    def finish(self):
        self.timer.stop()
        if self.tray is not None:
            self.tray.hide()
            self.tray.deleteLater()
            self.tray = None
        if self.folder is not None:
            self.refresh()
        self.remove_item()
        self.terminal("\n")
        self.deleteLater()
        return self.progress.count


def card():
    panel = W.QFrame()
    panel.setObjectName("card")
    body = W.QVBoxLayout(panel)
    body.setContentsMargins(18, 15, 18, 15)
    body.setSpacing(12)
    return panel, body


def field_grid(columns):
    grid = W.QGridLayout()
    grid.setHorizontalSpacing(14)
    grid.setVerticalSpacing(5)
    for n, (title, control, stretch) in enumerate(columns):
        caption = label(title, "formCaption")
        caption.setBuddy(control)
        if not control.accessibleName():
            control.setAccessibleName(title)
        grid.addWidget(caption, 0, n)
        grid.addWidget(control, 1, n)
        grid.setColumnStretch(n, stretch)
    return grid


def glyph(name, size=16, color=BLUE):
    image = W.QLabel()
    image.setPixmap(icon(name, color).pixmap(size, size))
    image.setAlignment(C.Qt.AlignmentFlag.AlignCenter)
    return image


def field_row(title, field, width=85):
    caption = label(title, "field")
    caption.setFixedWidth(width)
    layout = row(caption, field)
    layout.setStretch(1, 1)
    return layout


def disclosure(title, content, subtitle=""):
    box = W.QWidget()
    layout = W.QVBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(9)
    toggle = button(title, None, "expand")
    toggle.setCheckable(True)
    toggle.setIconSize(C.QSize(15, 15))
    toggle.setIcon(icon("forward", "#77777e"))
    info = label(subtitle)
    info.setAlignment(C.Qt.AlignmentFlag.AlignRight | C.Qt.AlignmentFlag.AlignVCenter)
    info.setSizePolicy(W.QSizePolicy.Policy.Ignored, W.QSizePolicy.Policy.Preferred)
    line = row(toggle, info)
    line.setStretch(1, 1)
    layout.addLayout(line)
    content.hide()
    layout.addWidget(content)

    def change(opened):
        toggle.setIcon(icon("down" if opened else "forward", "#77777e"))
        info.setVisible(not opened)
        content.setVisible(opened)

    toggle.toggled.connect(change)
    return box, toggle, info


def counter(value):
    field = CountBox()
    field.setRange(1, 9999)
    field.setValue(value)
    return field


class Workbench(W.QMainWindow):
    def __init__(self, config=DEFAULT_CONFIG):
        super().__init__()
        self.config = Path(config)
        version = (ROOT / "VERSION").read_text(encoding="utf-8-sig").strip()
        self.setWindowTitle(f"气味评分实验  ·  主试控制台  ·  Odor Rating Pilot {version}")
        mark = icon("logo")
        self.setWindowIcon(mark)
        window = W.QWidget()
        window.setObjectName("canvas")
        self.setCentralWidget(window)
        shell = W.QHBoxLayout(window)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)
        self.sidebar = W.QFrame()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFixedWidth(192)
        side = W.QVBoxLayout(self.sidebar)
        side.setContentsMargins(12, 25, 12, 17)
        side.setSpacing(5)
        shell.addWidget(self.sidebar)
        self.brand = LabSignature()
        side.addWidget(self.brand)
        side.addSpacing(14)
        self.side_section = label("气味评分   ·   主试控制台", "sideTitle")
        side.addWidget(self.side_section)
        self.tabs = W.QStackedWidget()
        self.nav = []
        self.nav_group = W.QButtonGroup(self)
        for index, (kind, title) in enumerate((("sheet","味源盒与分批"), ("task","评分与记忆"),
                                              ("signal","设备与呼吸"))):
            action = button(title, lambda _, i=index: self.tabs.setCurrentIndex(i), "nav")
            action.setCheckable(True)
            action.setIconSize(C.QSize(20,20))
            action.setAccessibleName(title)
            action.setToolTip(title)
            self.nav_group.addButton(action)
            side.addWidget(action)
            self.nav.append((action, kind, title))
        side.addStretch(1)
        self.data_button = button("数据目录", self.open_data, "utility")
        guide = f"使用说明  v{version}"
        self.guide_button = button(guide, lambda: G.QDesktopServices.openUrl(
            C.QUrl.fromLocalFile(str(ROOT / "README.md"))), "utility")
        side.addWidget(separator())
        side.addSpacing(5)
        self.tools = [(self.data_button, "folder", "数据目录"), (self.guide_button, "manual", guide)]
        for action, kind, title in self.tools:
            action.setIcon(icon(kind,"#64646c"))
            action.setIconSize(C.QSize(19,19))
            action.setAccessibleName(title)
            action.setToolTip(title)
            side.addWidget(action)

        content = W.QVBoxLayout()
        content.setSpacing(0)
        shell.addLayout(content, 1)
        content.addWidget(self.tabs, 1)
        self.editor = MaterialEditor(self.config)
        self.editor.proceed.clicked.connect(lambda: self.tabs.setCurrentIndex(1))
        self.tabs.addWidget(self.editor)
        self.tabs.addWidget(self.make_run_page())
        self.tabs.addWidget(scrollable(self.make_devices_page()))
        self.status = StatusLine()
        self.status.setWordWrap(True)
        self.status.setObjectName("status")
        self.status.setTextFormat(C.Qt.TextFormat.PlainText)
        self.stop_folder = None
        self.stop = button("停止检查并关阀", self.stop_check, "real")
        self.stop.hide()
        footer = row(self.status, self.stop)
        footer.setStretch(0, 1)
        content.addLayout(footer)
        self.process = None
        self.respiration_indicator = None
        self.running_batch = False
        self.editor.changed.connect(self.profile_changed)
        self.tabs.currentChanged.connect(self.refresh)
        self.profile_changed(initial=True)
        screen = W.QApplication.primaryScreen().availableGeometry()
        self._compact = self._dense = None
        self.zoom = WindowZoom(self)
        self.zoom.changed.connect(self.apply_zoom)
        self._title = self.windowTitle()
        self.resize(min(1220, max(750, screen.width()-38)), min(900, max(515, screen.height()-62)))

    def apply_zoom(self, percent):
        self.setWindowTitle(self._title + (f"   ·   {percent}%" if percent != 100 else ""))
        self.centralWidget().setStyleSheet(scaled_style(percent))
        # Keep the operating mode and batch direction unambiguous at larger sizes.
        for field, base in ((self.mode, 130), (self.batch_order, 114), (self.airflow, 100),
                            (self.subject_gender, 106), (self.room, 72)):
            field.setMinimumWidth(round(base*max(1, percent/100)))
        self._compact = self._dense = None
        self.adjust_panels(self.size())
        self.editor.zoom_columns(percent)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.adjust_panels(event.size())

    def adjust_panels(self, size):
        scale = self.zoom.percent/100
        compact = size.width() < 925*scale
        if compact != self._compact:
            self._compact = compact
            self.sidebar.setFixedWidth(max(68, round((68 if compact else 192)*scale)))
            self.brand.setFixedHeight(round((36 if compact else 116)*scale))
            self.side_section.setVisible(not compact)
            for action, _, title in self.nav + self.tools:
                action.setText("" if compact else "  " + title)
        pad = 18 if size.width() < 1060 else 32
        self.editor.layout().setContentsMargins(pad, 22, pad, 16)
        self.fit_run_size(size)
        self._device_layout.setContentsMargins(pad, 22, pad, 20)
        row_height = max(27, min(32, (size.height()-257)//20))
        header = self.editor.table.verticalHeader()
        header.setMinimumSectionSize(round(26*scale))
        header.setDefaultSectionSize(round(row_height*scale))
        header = self.editor.connections.verticalHeader()
        header.setMinimumSectionSize(round(26*scale))
        header.setDefaultSectionSize(round(34*scale))

    def fit_run_size(self, size):
        # Real control adds a safety panel and a recording row. Keep both in view.
        minimum = 790 if self.mode.currentIndex() == 1 else 695
        scale = self.zoom.percent/100
        dense = size.height() < minimum*scale or size.width() < 900*scale
        if dense != self._dense:
            self._dense = dense
            self.fit_run_page(dense)
        pad = 18 if size.width() < 1060 else 32
        self._run_frame.setContentsMargins(pad, 11 if dense else 22, pad, 11 if dense else 19)
        width = size.width() - self.sidebar.width() - 2 * pad - 22
        self._safety_layout.setContentsMargins(*(11, 5, 11, 5) if dense else (14, 10, 14, 10))
        self.port.setMinimumWidth(177 if width < 725 else 245)
        # Use a separate line when wider fonts or a narrow display need it.
        inline = self.hardware_checked.sizeHint().width() + self.port.minimumWidth() + 157 <= width
        if getattr(self, "_inline_safety", None) != inline:
            self._inline_safety = inline
            self._safety.removeWidget(self.hardware_checked)
            if inline:
                self._safety.addWidget(self.hardware_checked, 0, 1)
            else:
                self._safety.addWidget(self.hardware_checked, 1, 0, 1, 4)

    def fit_run_page(self, dense):
        """Keep registration and both monitors above the fold on small displays."""
        self._run_page.setObjectName("dense" if dense else "ready")
        for widget in self._run_page.findChildren(W.QWidget):
            widget.style().unpolish(widget)
            widget.style().polish(widget)
            widget.updateGeometry()
        self._run_frame.setSpacing(7 if dense else 15)
        self._run_layout.setSpacing(5 if dense else 14)
        self._run_layout.setContentsMargins(0, 0, 4, 2)
        for card_body in (self._registration, self._plan):
            card_body.setSpacing(5 if dense else 10)
            if dense:
                card_body.setContentsMargins(12, 8, 12, 9)
            else:
                card_body.setContentsMargins(17, 14, 17, 16)
        self._banner.setContentsMargins(*(12, 9, 10, 9) if dense else (18, 15, 12, 15))
        self._banner.setSpacing(12 if dense else 18)
        self._box_icon.setFixedSize(40 if dense else 54, 40 if dense else 54)
        self._options.setSpacing(12 if dense else 24)
        self._monitor_row.setSpacing(12 if dense else 20)
        self.fit_sections()

    def fit_sections(self):
        # Only the two collapsed headings share a row when height is scarce.
        inline = self._dense and not (self.screen_toggle.isChecked() or self.timing_toggle.isChecked())
        self._sections.setDirection(W.QBoxLayout.Direction.LeftToRight if inline
                                    else W.QBoxLayout.Direction.TopToBottom)
        self._sections.setStretch(0, 1 if inline else 0)
        self._sections.setStretch(2, 1 if inline else 0)
        self._sections.setSpacing(14 if inline else 5)
        self._section_rule.setVisible(not inline)

    def show_section(self, opened):
        self.fit_sections()
        self._scroll_timer.stop()
        if opened and self._run_area.isVisible():
            # Scroll only after the panel has received its new geometry.
            self._section_toggle = self.sender()
            self._scroll_timer.start(0)

    def scroll_to_section(self):
        toggle = self._section_toggle
        if toggle.isVisible() and toggle.isChecked():
            self._run_area.ensureWidgetVisible(toggle.parentWidget(), 0, 10)

    def show_demo(self):
        """Open the example without changing the lab's active material version."""
        version = self.editor.profiles.get("demo20")
        if version:
            self.editor.versions.setCurrentIndex(self.editor.versions.findData("demo20"))
            self.editor.show_version(version)
            self.order_changed()
        self.mode.setCurrentIndex(0)
        self.view.setChecked(True)
        self.signal.setChecked(True)
        self.subject.setPlaceholderText("演示可填 TEST01")
        self.status.setText("")

    def open_data(self):
        folder = ROOT / "data"
        try:
            folder.mkdir(exist_ok=True)
        except OSError as exc:
            W.QMessageBox.warning(self, "无法打开数据目录", str(exc))
            return
        dialog = RecordBrowser(folder, self)
        dialog.exec()
        dialog.deleteLater()

    def make_run_page(self):
        cfg = json.loads(self.config.read_text(encoding="utf-8-sig"))
        page = self._run_page = W.QWidget()
        frame = self._run_frame = W.QVBoxLayout(page)
        frame.setContentsMargins(30, 22, 30, 19)
        frame.setSpacing(15)
        self.mode = choice("演示模式", "真实控制")
        self.mode.setMinimumWidth(130)
        self.mode.setAccessibleName("运行模式")
        frame.addLayout(row(label("实验准备", "title"), None, self.mode))

        content = W.QWidget()
        content.setObjectName("paper")
        layout = self._run_layout = W.QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 4, 2)
        layout.setSpacing(15)
        area = self._run_area = scrollable(content)
        frame.addWidget(area, 1)

        self.run_summary = label("", "batchTitle")
        self.run_profile = label("", "minor")
        self.run_profile.setSizePolicy(W.QSizePolicy.Policy.Ignored, W.QSizePolicy.Policy.Preferred)
        self.run_count = label("", "metric")
        self.run_flow = label("", "metric")
        self.run_flow.setMinimumWidth(82)
        self.run_flow.setMaximumWidth(150)
        self._deferred = ""
        self.next_boxes = label("", "minor")
        self.batch = Choice()
        self.batch.setMinimumWidth(92)
        self.batch.currentIndexChanged.connect(self.batch_changed)
        self.batch_order = Choice()
        self.batch_order.currentIndexChanged.connect(self.order_changed)
        self.practice = CheckBox("评分练习（仅清洁空气）")
        self.practice.setToolTip("所选顺序的首批默认练习，后续批次默认跳过。可单独调整当前批次。")
        self.next_batch = CheckBox("完成后提示换盒")
        self.next_batch.setChecked(True)
        self.reverse_next = CheckBox("下一位反向，少换盒")
        self.reverse_next.setToolTip("末批完成后反转顺序，下一位从当前这对味源盒开始。不会自动启动。")
        self.next_batch.toggled.connect(self.reverse_next.setEnabled)
        self.task = choice("四维评分", "四维评分 + 记忆筛选")
        self.subject, self.room = W.QLineEdit(), choice("1", "2")
        self.subject.setPlaceholderText("填写被试编号")
        self.subject.setClearButtonEnabled(True)
        self.subject_name = W.QLineEdit()
        self.subject_name.setPlaceholderText("选填，仅本机保存")
        self.subject_age = W.QLineEdit()
        self.subject_age.setPlaceholderText("周岁")
        self.subject_age.setMinimumWidth(64)
        self.subject_gender = choice("未填写", *GENDERS[1:])
        self.subject_gender.setMinimumWidth(106)
        for field, title in ((self.subject_name, "姓名"), (self.subject_age, "年龄"),
                             (self.subject_gender, "性别")):
            field.setAccessibleName(title)
            field.setToolTip("姓名、年龄、性别均可选填，仅保存在本机，不随评分同步。")
        self.subject.setToolTip("编号可最后填写。修改编号会保留登记信息，换人时请点「清空登记」。")
        self.clear_registration = button("清空登记", self.confirm_registration_reset, "quiet")
        self.clear_registration.setToolTip("清空编号、姓名、年龄和性别，保留实验设置与已保存的记录")
        self.clear_registration.setStyleSheet("QPushButton#quiet {padding: 0 3px; min-height: 0;}")
        self.room.setMinimumWidth(72)
        self.airflow = W.QLineEdit(str(DEFAULT_AIRFLOW))
        self.airflow.setMinimumWidth(100)
        self.airflow.setTextMargins(0, 0, 45, 0)
        suffix = W.QHBoxLayout(self.airflow)
        suffix.setContentsMargins(0, 0, 10, 0)
        suffix.addStretch(1)
        units = label("L/min", "minor")
        units.setAttribute(C.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        suffix.addWidget(units)
        self.airflow.setAccessibleName("气流量（L/min）")
        self.airflow.setToolTip("填写仪器实际设置的气流量，单位为 L/min。这里只记录数值，需在仪器上调节。")
        self.fullscreen = CheckBox("被试全屏")
        self.fullscreen.setChecked(cfg["fullscreen"])
        self.record = CheckBox("同步采集呼吸信号")
        self.port = W.QLineEdit(cfg["port"] or "")
        self.port.setAccessibleName("仪器串口")
        self.port.setPlaceholderText("自动查找或填 /dev/cu.*" if MACOS else "自动查找或填 COM 口")
        self.hardware_checked = CheckBox("已核对瓶位、通道、空气管路和鼻端实测延迟")
        self.hardware_checked.setToolTip("也可以在开始真实实验时一次确认接管和延迟。")

        banner = W.QFrame()
        banner.setObjectName("batchBanner")
        bar = self._banner = W.QHBoxLayout(banner)
        self._box_icon = glyph("box", 27)
        self._box_icon.setObjectName("tile")
        bar.addWidget(self._box_icon)
        for n, (title, value) in enumerate(((self.run_summary, self.run_profile),
                                            (label("本批气味", "minor"), self.run_count),
                                            (label("气流量", "minor"), self.run_flow))):
            if n:
                bar.addWidget(separator(vertical=True))
            group = W.QVBoxLayout()
            group.setSpacing(4)
            group.addWidget(title)
            group.addWidget(value)
            bar.addLayout(group, 1 if n == 0 else 0)
        self.connections = button("查看接管表", self.show_connections, "quiet")
        self.connections.setIcon(icon("sheet", BLUE))
        bar.addWidget(self.connections)
        layout.addWidget(banner)

        registration, fields = card()
        self._registration = fields
        private = row(glyph("lock", 14, "#5d747b"), label("姓名、年龄、性别只保存在本机", "minor"))
        private.setSpacing(5)
        fields.addLayout(row(label("被试信息", "formTitle"), None, private, self.clear_registration))
        fields.addLayout(field_grid([("被试编号", self.subject, 5), ("姓名", self.subject_name, 5),
                                     ("年龄", self.subject_age, 3), ("性别", self.subject_gender, 3),
                                     ("房间", self.room, 3)]))
        layout.addWidget(registration)

        plan, fields = card()
        self._plan = fields
        fields.addLayout(row(label("评分与换批", "formTitle"), None, self.next_boxes))
        self.batch_order.setSizeAdjustPolicy(W.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.batch_order.setMinimumWidth(114)
        self.batch.setSizeAdjustPolicy(W.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        fields.addLayout(field_grid([("评分任务", self.task, 6), ("批次顺序", self.batch_order, 5),
                                     ("运行批次", self.batch, 4), ("气流量", self.airflow, 4)]))
        fields.addWidget(separator())
        self._options = row(self.practice, self.next_batch, self.reverse_next, None)
        fields.addLayout(self._options)
        layout.addWidget(plan)

        self.real_box, real = card()
        self.real_box.setObjectName("safety")
        self._safety_layout = real
        self._safety = W.QGridLayout()
        self._safety.setSpacing(8)
        self._safety.setColumnStretch(1, 1)
        self._safety.addWidget(label("真机核对", "formTitle"), 0, 0)
        self._safety.addWidget(self.hardware_checked, 0, 1)
        self._safety.addWidget(label("串口", "formCaption"), 0, 2)
        self._safety.addWidget(self.port, 0, 3)
        real.addLayout(self._safety)
        layout.addWidget(self.real_box)

        self.view = CheckBox("被试画面与按键")
        self.signal = CheckBox("呼吸波形与阶段标记")
        self.subject_screen, self.observer_screen = Choice(), Choice()
        screen_keys = qt_display_keys(W.QApplication)
        for i, screen in enumerate(W.QApplication.screens()):
            size = screen.geometry()
            name = screen.name().rsplit(chr(92), 1)[-1] or '显示器'
            display = f"{i+1}  {name}  {size.width()} × {size.height()}"
            for combo in (self.subject_screen, self.observer_screen):
                combo.addItem(display, screen_keys[i])
        if self.subject_screen.count() > 1:
            self.subject_screen.setCurrentIndex(1)
        wave = button("波形演示", self.waveform_demo, "quiet")
        wave.setIcon(icon("signal", BLUE))
        self._monitor_row = row(label("主试监看", "formTitle"), self.view, self.signal, None, wave)
        layout.addLayout(self._monitor_row)
        self.monitor_hint = label("", "minor")
        self.monitor_hint.setWordWrap(True)
        self._real_watch = W.QWidget()
        capture = W.QHBoxLayout(self._real_watch)
        capture.setContentsMargins(0, 0, 0, 0)
        capture.addWidget(self.record)
        self.screen_warning = label("", "attention")
        self.screen_warning.setWordWrap(True)
        capture.addWidget(self.screen_warning, 1)
        layout.addWidget(self._real_watch)
        layout.addWidget(separator())
        screens, screen_layout = card()
        screen_layout.addLayout(field_row("被试屏", self.subject_screen))
        screen_layout.addLayout(field_row("主试屏", self.observer_screen))
        screen_layout.addWidget(self.fullscreen)
        screen_layout.addWidget(self.monitor_hint)
        screen_header, self.screen_toggle, self.screen_summary = disclosure("显示器设置", screens)

        timing, form = card()
        titles = {"white_s":"白十字", "yellow_s":"黄十字准备", "green_s":"绿十字吸气",
                  "inter_trial_s":"试次间隔（含评分）", "delay_ms":"提前开阀"}
        self.numbers = {}
        grid = W.QGridLayout()
        grid.setHorizontalSpacing(24)
        grid.setVerticalSpacing(10)
        for n, (key, title) in enumerate(NUMERIC_FIELDS):
            self.numbers[key] = field = W.QLineEdit(str(cfg[key]))
            field.setToolTip(title)
            field.setAccessibleName(title)
            field.setTextMargins(0, 0, 34, 0)
            field.setMinimumWidth(74)
            unit = label("毫秒" if key == "delay_ms" else "秒")
            unit.setAttribute(C.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            suffix = W.QHBoxLayout(field)
            suffix.setContentsMargins(0, 0, 11, 0)
            suffix.addStretch(1)
            suffix.addWidget(unit)
            grid.addLayout(field_row(titles[key], field, 103 if n % 2 == 0 else 136), n//2, n%2)
            field.textChanged.connect(self.clear_hardware_check)
        self.repeats = counter(cfg["repeats"])
        self.random = CheckBox("每轮随机顺序")
        self.random.setChecked(cfg["randomize"])
        grid.addLayout(field_row("重复轮数",self.repeats,136),2,1)
        grid.setColumnStretch(0,1)
        grid.setColumnStretch(1,1)
        form.addLayout(grid)
        form.addLayout(row(self.random, None, button("保存参数", self.save_settings)))
        note = label("试次间隔从绿十字结束起算。已填写的通道实测延迟优先。")
        note.setWordWrap(True)
        form.addWidget(note)
        time_header, self.timing_toggle, self.timing_summary = disclosure("时序与顺序", timing)
        self._section_rule = separator()
        self._sections = row(screen_header, self._section_rule, time_header)
        layout.addLayout(self._sections)
        self._scroll_timer = C.QTimer(self)
        self._scroll_timer.setSingleShot(True)
        self._scroll_timer.timeout.connect(self.scroll_to_section)
        self.screen_toggle.toggled.connect(self.show_section)
        self.timing_toggle.toggled.connect(self.show_section)
        layout.addStretch(1)
        for field in (self.view, self.signal):
            field.toggled.connect(self.monitor_changed)
        for combo in (self.subject_screen, self.observer_screen):
            combo.currentIndexChanged.connect(self.monitor_changed)
        self.fullscreen.toggled.connect(self.describe_settings)
        self.random.toggled.connect(self.describe_settings)
        self.repeats.valueChanged.connect(self.describe_settings)
        for field in self.numbers.values():
            field.textChanged.connect(self.describe_settings)
        self.start = button("开始演示", self.run_task, "primary")
        self.start.setIcon(icon("play", "#ffffff"))
        self.start.setMinimumWidth(138)
        self.run_notice = label("")
        self.run_notice.setWordWrap(True)
        frame.addWidget(separator())
        actions = row(glyph("info", 16, "#627982"), self.run_notice,
                      button("预览试次顺序", self.preview), self.start)
        actions.setStretch(1, 1)
        actions.setSpacing(13)
        frame.addLayout(actions)
        self.mode.currentIndexChanged.connect(self.mode_changed)
        self.port.textChanged.connect(self.clear_hardware_check)
        self.room.currentIndexChanged.connect(self.clear_hardware_check)
        self.airflow.textChanged.connect(self.clear_hardware_check)
        self.airflow.textChanged.connect(self.update_flow)
        self.update_flow()
        self.practice.toggled.connect(self.describe_run)
        self.next_batch.toggled.connect(self.describe_run)
        self.reverse_next.toggled.connect(self.describe_run)
        self.mode_changed()
        return page

    def describe_settings(self):
        fullscreen = "全屏" if self.fullscreen.isChecked() else "窗口"
        subject, observer = self.subject_screen.currentIndex()+1, self.observer_screen.currentIndex()+1
        watch = f"    主试屏 {observer}" if self.view.isChecked() or self.signal.isChecked() else ""
        self.screen_summary.setText(f"被试屏 {subject} · {fullscreen}{watch}")
        order = "随机" if self.random.isChecked() else "按材料顺序"
        self.timing_summary.setText(f'{order}  ·  {self.repeats.value()} 轮  ·  间隔 {self.numbers["inter_trial_s"].text()} 秒')
        self.timing_summary.setToolTip(self.timing_summary.text())

    def make_devices_page(self):
        page = W.QWidget()
        page.setObjectName("paper")
        layout = self._device_layout = W.QVBoxLayout(page)
        layout.setContentsMargins(30, 22, 30, 20)
        layout.setSpacing(16)
        layout.addLayout(row(label("设备与呼吸", "title"), None, button("波形演示", self.waveform_demo, "primary")))
        layout.addSpacing(4)

        watch, body = card()
        body.addWidget(label("呼吸信号", "section"))
        for i, (title, tip, name, action) in enumerate((
            ("空闲监视", "独占串口，只接收信号。开始实验前请关闭。", "只读监视", self.monitor),
            ("实验镜像", "读取最近的实验记录，不占用仪器串口。", "查看镜像", lambda: self.launch(["mirror"])))):
            if i:
                body.addWidget(separator())
            desc = W.QVBoxLayout()
            desc.setSpacing(4)
            desc.addWidget(label(title, "field"))
            note = label(tip)
            note.setWordWrap(True)
            desc.addWidget(note)
            item = row(desc, button(name, action))
            item.setStretch(0,1)
            body.addLayout(item)
        layout.addWidget(watch)
        self.device_port = W.QLineEdit(self.port.text())
        self.device_port.setPlaceholderText(self.port.placeholderText())
        self.device_port.textChanged.connect(self.port.setText)
        self.port.textChanged.connect(self.device_port.setText)
        self.channel = choice("全部 CH1–12", *(f"CH{ch}" for ch in CHANNELS))
        self.duration, self.gap = W.QLineEdit("2"), W.QLineEdit("2")
        self.rounds = counter(1)
        checks, fields = card()
        self.close_check = button("仅检查全关…", self.check_all_close)
        connection = row(field_row("仪器串口", self.device_port), self.close_check)
        connection.setStretch(0, 1)
        fields.addLayout(connection)
        tip = label("先断开被试管路。全关检查只发送全关指令，不打开任何通道。")
        tip.setWordWrap(True)
        fields.addWidget(tip)
        fields.addWidget(separator())
        fields.addLayout(field_row("检查通道", self.channel))
        second = row("每路打开（秒）", self.duration, "间隔（秒）", self.gap, "轮数", self.rounds)
        for col in (1, 3, 5):
            second.setStretch(col, 1)
        fields.addLayout(second)
        warning = label("真机会开关阀门，请先断开被试管路。", "attention")
        warning.setWordWrap(True)
        final = row(warning, button("演练检查", lambda: self.diagnose(False)),
                    button("真机检查…", lambda: self.diagnose(True), "warning"))
        final.setStretch(0,1)
        fields.addLayout(final)
        group, self.check_toggle, _ = disclosure("逐路检查", checks, "串口与全关检查")
        layout.addWidget(group)
        layout.addWidget(separator())
        self.log = W.QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(2000)
        self.log.setPlaceholderText("操作完成后可在此查看记录。")
        self.log.setMinimumHeight(145)
        group, self.log_toggle, _ = disclosure("运行日志", self.log)
        layout.addWidget(group)
        layout.addStretch(1)
        return page

    def waveform_demo(self):
        args = ["-X", "utf8", "-B", str(ROOT / "run.py"), "observer", "--demo"]
        launched, _ = C.QProcess.startDetached(sys.executable, args, str(ROOT))
        if not launched:
            W.QMessageBox.warning(self, "波形演示", "无法打开波形演示，请先执行环境检查。")

    def profile_changed(self, *, initial=False):
        if initial:
            saved = json.loads(self.config.read_text(encoding="utf-8-sig"))
            self._reverse = saved.get("reverse_order") is True
        # Hold the direction even while editing, or visiting a single-batch table.
        reverse = self._reverse
        self.batch_order.blockSignals(True)
        self.batch_order.clear()
        self.batch.blockSignals(True)
        self.batch.clear()
        if not self.editor.dirty:
            profile = self.editor.current
            names = [pair["batch"] for pair in profile["batches"]]
            self.batch.addItems(names)
            caption = names if len(names) <= 4 else [names[0], "…", names[-1]]
            self.batch_order.addItem(" → ".join(caption))
            if len(names) > 1:
                self.batch_order.addItem(" → ".join(reversed(caption)))
                self.batch_order.setCurrentIndex(int(reverse))
            self.batch.setCurrentIndex(self.ordered_batches()[0])
            if initial and "reverse_order" not in saved:
                # Legacy configurations may contain a deliberately saved individual batch.
                self.batch.setCurrentText(saved.get("batch", ""))
        multiple = self.batch.count() > 1
        self.batch_order.setEnabled(multiple)
        self.next_batch.setVisible(multiple)
        self.reverse_next.setVisible(multiple)
        self.batch_order.blockSignals(False)
        self.batch.blockSignals(False)
        self.batch_changed()

    def ordered_batches(self):
        indices = range(self.batch.count())
        return indices[::-1] if self.batch_order.currentIndex() == 1 else indices

    def order_changed(self):
        if self.batch_order.count() > 1:
            self._reverse = self.batch_order.currentIndex() == 1
        order = self.ordered_batches()
        if not order:
            return
        # Reversing for the next participant keeps the same boxes and index.
        if self.batch.currentIndex() == order[0]:
            self.batch_changed()
        else:
            self.batch.setCurrentIndex(order[0])

    def batch_changed(self):
        self._deferred = ""
        order = self.ordered_batches()
        self.practice.setChecked(bool(order) and self.batch.currentIndex() == order[0])
        self.clear_hardware_check()
        self.refresh()

    def clear_hardware_check(self):
        self.hardware_checked.setChecked(False)

    def show_connections(self):
        if self.editor.dirty:
            W.QMessageBox.information(self, "接管表", "请先保存或还原味源盒设置。")
            return
        name = self.batch.currentText()
        profile = self.editor.current
        dialog = W.QDialog(self)
        dialog.setWindowTitle(f"{name} 批接管表 · {profile['name']}")
        dialog.resize(830, 525)
        layout = W.QVBoxLayout(dialog)
        layout.addWidget(W.QLabel(connection_summary(profile, name)))
        table = W.QTableWidget(12, 6)
        table.setHorizontalHeaderLabels(["味源盒", "瓶号", "用途", "序号", "名称", "浓度"])
        table.setVerticalHeaderLabels([f"CH{i}" for i in CHANNELS])
        table.setEditTriggers(W.QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setAlternatingRowColors(True)
        for i, item in enumerate(box_layout(profile, name)):
            cells = (item["box_name"], item["bottle_id"], ROLES.get(item["role"], "空瓶"), item["material_number"],
                     item["operator_label"], item["concentration"] + item["unit"])
            for j, value in enumerate(cells):
                table.setItem(i, j, W.QTableWidgetItem(str(value)))
        table.resizeColumnsToContents()
        table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(table)
        layout.addWidget(button("关闭", dialog.accept))
        dialog.exec()

    def mode_changed(self):
        real = self.mode.currentIndex() == 1
        if hasattr(self, "_dense"):
            self.fit_run_size(self.size())
        self.real_box.setVisible(real)
        self._real_watch.setVisible(real)
        self.record.setVisible(real)
        restyle(self.mode, "realMode" if real else "demoMode")
        self.describe_run()
        if real:
            # Showing a demo trace never opts the operator into a real monitor.
            self.signal.setChecked(False)
        self.record.setChecked(real)
        self.hardware_checked.setChecked(False)
        self.hardware_checked.setEnabled(real)
        if real:
            self.fullscreen.setChecked(True)
        self.monitor_changed()
        self.start.setText("开始真实实验…" if real else "开始演示")
        self.start.setObjectName("real" if real else "primary")
        self.start.style().unpolish(self.start)
        self.start.style().polish(self.start)

    def monitor_changed(self):
        real = self.mode.currentIndex() == 1
        looking = self.view.isChecked() or self.signal.isChecked()
        same = self.observer_screen.currentIndex() == self.subject_screen.currentIndex()
        self.observer_screen.setEnabled(looking)
        self.fullscreen.setEnabled(not real and not (looking and same))
        if looking and same and not real:
            self.fullscreen.setChecked(False)
        if real and self.signal.isChecked():
            self.record.setChecked(True)
        self.record.setEnabled(real and not self.signal.isChecked())
        if real and same:
            hint = "真机监看需选择不同的主试屏和被试屏。单屏可单独采集呼吸。"
        else:
            hint = ("单屏监看使用窗口模式。" if same else
                    "双屏同时监看时，画面与波形上下分区，铺满主试屏。")
            hint += "监看波形会自动开启采集，关闭监看不影响记录。" if real else "演示波形为模拟信号。"
        if real:
            hint += ("采集时，Mac 菜单栏显示呼吸状态和有效采样点数。" if MACOS else
                     "采集时，鼠标悬停在任务栏通知区域的呼吸图标上可查看有效点数。")
        self.monitor_hint.setText(hint)
        self.screen_warning.setText("监看需主试屏和被试屏分开。请检查显示器设置。" if real and same and looking
                                    else "监看波形时自动采集呼吸，关闭监看后仍可保留采集。")
        restyle(self.screen_warning, "attention" if real and same and looking else "minor")
        self.view.setToolTip(hint)
        self.signal.setToolTip(hint)
        self.describe_settings()

    def update_flow(self):
        value = self.airflow.text().strip()
        try:
            amount = number(value, "气流量", strictly_positive=True)
        except ValueError:
            amount = None
        self.run_flow.setText(f"{amount:g} L/min" if amount is not None else "请核对")
        self.run_flow.setToolTip(self.airflow.toolTip())

    def describe_run(self):
        real = self.mode.currentIndex() == 1
        practice = "含练习" if self.practice.isChecked() else "无练习"
        note = "本次将控制仪器" if real else "演示不会连接仪器"
        if self._deferred:
            self.run_notice.setText(f"{note}  ·  本批已做完，换盒后请选择 {self._deferred} 批")
        else:
            self.run_notice.setText(f"{note}  ·  本批{practice}")
        restyle(self.run_notice, "attention" if real or self._deferred else "muted")
        order = self.ordered_batches()
        current = self.batch.currentIndex()
        self.next_boxes.clear()
        if self.editor.dirty or current not in order or len(order) < 2:
            return
        if current != order[-1]:
            following = self.batch.itemText(order[order.index(current)+1])
            rows = box_layout(self.editor.current, following)
            self.next_boxes.setText(f'下一批 {following}   ·   换接 {rows[0]["box_name"]} 与 {rows[6]["box_name"]}')
        elif self.next_batch.isChecked() and self.reverse_next.isChecked():
            self.next_boxes.setText("末批   ·   下一位沿用这两盒")
        else:
            self.next_boxes.setText("本次顺序的最后一批")

    def refresh(self):
        self.start.setEnabled(not self.editor.dirty)
        self.connections.setEnabled(not self.editor.dirty)
        if self.editor.dirty:
            self.run_summary.setText("材料尚未保存")
            self.run_summary.setToolTip("")
            self.run_profile.setText("请到「味源盒与分批」保存或还原")
            self.run_count.setText("—")
        else:
            profile = self.editor.current
            rows = box_layout(profile, self.batch.currentText())
            count = sum(r["role"] == "odor" for r in rows)
            self.run_summary.setText(f'第 {self.batch.currentText()} 批   {rows[0]["box_name"]} 与 {rows[6]["box_name"]}')
            self.run_summary.setToolTip(connection_summary(profile, self.batch.currentText()))
            self.run_profile.setText(profile["name"])
            self.run_profile.setToolTip(profile["name"] + "   ·   " + profile["id"])
            self.run_count.setText(f"{count} 种")
            self.batch_order.setToolTip(self.batch_order.currentText())
        self.describe_run()
        self.status.setText("")
        for index, (action, kind, _) in enumerate(self.nav):
            selected = index == self.tabs.currentIndex()
            action.setChecked(selected)
            action.setIcon(icon(kind, "#00677e" if selected else "#526971"))

    def settings(self, *, execute=False):
        if self.editor.dirty:
            raise ValueError("请先保存或还原材料版本。")
        values = {key: field.text() for key, field in self.numbers.items()}
        values.update(batch=self.batch.currentText(), airflow_l_min=self.airflow.text().strip(),
                      fullscreen=self.fullscreen.isChecked(), port=self.port.text().strip() or None,
                      repeats=self.repeats.value(), randomize=self.random.isChecked(),
                      mapping_confirmed=self.hardware_checked.isChecked(), delay_calibrated=self.hardware_checked.isChecked())
        cfg, odors = load_protocol(self.config, execute, values, profile_id=self.editor.current["id"])
        if cfg["material_profile"] != self.editor.current:
            self.clear_hardware_check()
            raise ValueError("材料文件已在其他地方修改，请还原并重新核对。")
        return cfg, odors

    def save_settings(self):
        try:
            cfg, _ = self.settings()
            # --batch selects the actual run. A new console should start at
            # the beginning of the chosen order, not repeat a manual makeup run.
            write_defaults(self.config, dict(cfg, reverse_order=self._reverse,
                                              batch=self.batch.itemText(self.ordered_batches()[0])))
            self.status.setText("参数已保存。被试编号、真实模式与核对状态不会保存。")
        except (OSError, ValueError) as exc:
            W.QMessageBox.warning(self, "保存参数失败", str(exc))

    def preview(self):
        try:
            cfg, odors = self.settings()
        except (OSError, ValueError) as exc:
            W.QMessageBox.warning(self, "无法预览", str(exc))
            return
        subject = self.subject.text().strip()
        _, order = trial_order(odors, subject or "PREVIEW", self.task_name(), cfg)
        lines = [f'{self.editor.current["name"]}    {cfg["batch"]} 批    共 {len(order)} 个试次',
                 "编号 " + subject if subject else "示例顺序。填写被试编号后可预览本次实际顺序。"]
        if unmapped_channels(cfg, odors):
            lines.append("含未核实指令的通道，仅可演示。")
        for i, item in enumerate(order, 1):
            lines.append(f'{i:02}   CH{item["channel"]:02}   {item["bottle_id"]}   材料 {item["material_number"]}   {item["operator_label"]}   '
                         f'{item["concentration"]}{item["unit"]}     提前 {item["effective_delay_ms"]:g} ms')
        dialog = W.QDialog(self)
        dialog.setWindowTitle("试次顺序预览 · 仅供主试核对")
        dialog.resize(630, 470)
        layout = W.QVBoxLayout(dialog)
        display = W.QPlainTextEdit()
        display.setReadOnly(True)
        display.setPlainText("\n".join(lines))
        layout.addWidget(display)
        layout.addWidget(button("关闭", dialog.accept))
        dialog.exec()

    def task_name(self):
        return ("dimensions", "memory")[self.task.currentIndex()]

    def reset_registration(self):
        # Only an explicit reset or finishing this participant starts a new
        # registration. setText also drops the prior participant's undo history.
        for field in (self.subject, self.subject_name, self.subject_age):
            field.setText("")
        self.subject_gender.setCurrentIndex(0)
        if self._deferred:
            self._deferred = ""
            self.describe_run()

    def confirm_registration_reset(self):
        if (self.subject.text() or self.subject_name.text() or self.subject_age.text()
                or self.subject_gender.currentIndex()):
            if not confirm(self, "清空登记", "清空当前编号、姓名、年龄和性别？\n已保存的实验记录、房间和实验设置都会保留。",
                           accept_text="清空登记"):
                return
        self.reset_registration()
        self.subject.setFocus()

    def run_task(self):
        real = self.mode.currentIndex() == 1
        subject = self.subject.text().strip()
        try:
            details = normalize_participant(subject, self.subject_name.text(), self.subject_age.text(),
                                            GENDERS[self.subject_gender.currentIndex()])
            # Preview the proposed setup without granting permission to control the device.
            cfg, odors = self.settings()
            args = [self.task_name(), "--config", str(self.config), "--profile", cfg["active_profile"], "--batch="+cfg["batch"],
                    "--participant=" + subject, "--room", self.room.currentText(),
                    "--airflow-l-min", str(cfg["airflow_l_min"]),
                    "--practice" if self.practice.isChecked() else "--no-practice"]
            screens = qt_display_keys(W.QApplication)
            if None in screens or (len(screens) > 1 and (not all(screens) or len(set(screens)) != len(screens))):
                raise ValueError("无法区分显示器。请检查系统扩展显示和缩放设置，重新打开程序。")
            for combo in (self.subject_screen, self.observer_screen):
                index = combo.currentIndex()
                if not 0 <= index < len(screens) or screens[index] != combo.currentData():
                    raise ValueError("显示器连接已改变，请保存并重启控制台后重新选屏。")
            args += ["--subject-screen", str(self.subject_screen.currentIndex()),
                     "--subject-display=" + self.subject_screen.currentData()]
            if self.view.isChecked() or self.signal.isChecked():
                if cfg["fullscreen"] and self.subject_screen.currentIndex() == self.observer_screen.currentIndex():
                    raise ValueError("全屏监看需要两块不同的扩展屏幕。可关闭监看只采集呼吸。")
                args += ["--observer-screen", str(self.observer_screen.currentIndex()),
                         "--observer-display=" + self.observer_screen.currentData()]
                if self.view.isChecked():
                    args.append("--view")
                if self.signal.isChecked():
                    args.append("--signal")
            if real:
                practice = "先用清洁空气练习评分" if self.practice.isChecked() else "跳过评分练习"
                overrides = [f'CH{o["channel"]} {o["effective_delay_ms"]:g} ms'
                             for o in odors if o["delay_source"] == "channel_override"]
                delay = f'提前开阀 {cfg["delay_ms"]:g} ms'
                if overrides:
                    delay += "，单独设置 " + "、".join(overrides)
                message = (f'{self.task.currentText()}    {self.editor.current["name"]}  ·  {cfg["batch"]} 批\n'
                           f'{connection_summary(self.editor.current, cfg["batch"])}\n'
                           f'被试 {subject}，串口 {cfg["port"] or "自动查找"}，{practice}，共 {len(odors)*cfg["repeats"]} 个试次。\n'
                           f'气流量 {cfg["airflow_l_min"]:g} L/min（请在仪器上设置），{delay}。\n'
                           f'呼吸采集{"开启" if self.record.isChecked() else "关闭"}，'
                           f'被试画面监看{"开启" if self.view.isChecked() else "关闭"}。\n\n'
                           "请确认本批瓶位、通道与空气管路正确，鼻端实测延迟与设置一致。\n"
                           "点击「确认」将连接仪器并开始真实实验。")
                if not confirm(self, "真实实验", message):
                    return
                # Confirming here covers both checks even if the box was left empty.
                expected = dict(cfg, execute_hardware=True, mapping_confirmed=True, delay_calibrated=True)
                self.hardware_checked.setChecked(True)
                try:
                    cfg, _ = self.settings(execute=True)
                    if cfg != expected:
                        raise ValueError("确认期间实验设置已改变，请重新核对。")
                except (OSError, ValueError):
                    self.clear_hardware_check()
                    raise
                args += ["--execute", "--confirm-mapping", "--confirm-delay"]
                args.append("--record-respiration" if self.record.isChecked() else "--no-record-respiration")
            else:
                args.append("--simulate")
            # --batch selects the actual run. A new console should start at
            # the beginning of the chosen order, not repeat a manual makeup run.
            write_defaults(self.config, dict(cfg, reverse_order=self._reverse,
                                              batch=self.batch.itemText(self.ordered_batches()[0])))
            self.launch(args, experiment=True, participant_details=details)
        except (OSError, ValueError) as exc:
            W.QMessageBox.warning(self, "无法启动实验", str(exc))

    def check_all_close(self):
        port = self.device_port.text().strip()
        if confirm(self, "真机全关检查",
                   f"串口 {port or '自动查找'}。请先断开被试管路，确认仪器空闲。\n"
                   "将实际发送全关指令，不会打开任何通道。写入结果不能证明阀门已关闭。"):
            self.launch(["check", "--config", str(self.config), "--port=" + port, "--execute", "--close-only"])

    def diagnose(self, real):
        try:
            args = ["check", "--config", str(self.config), "--execute" if real else "--simulate"]
            selected = self.channel.currentIndex()
            if selected:
                check_channel(selected)
                args += ["--channel", str(selected)]
            duration = number(self.duration.text(), "开启秒数", strictly_positive=True)
            gap = number(self.gap.text(), "间隔秒数", minimum=.02)
            args += ["--duration", str(duration), "--gap", str(gap), "--repeats", str(self.rounds.value())]
            port = self.port.text().strip()
            args.append("--port=" + port)
            if real and not confirm(self, "真机逐路检查",
                                    f"请先断开被试管路。串口 {port or '自动查找'}。即将实际开关 {self.channel.currentText()}，每路 {duration:g} 秒，"
                                    f"共 {self.rounds.value()} 轮。确认继续？"):
                return
            if real:
                self.stop_folder = tempfile.TemporaryDirectory(prefix="odor_check_")
                args += ["--stop-file", str(Path(self.stop_folder.name) / "stop")]
                self.stop.setEnabled(True)
                self.stop.show()
            self.launch(args)
        except (ValueError, OSError) as exc:
            W.QMessageBox.warning(self, "检查设置", str(exc))

    def stop_check(self):
        if self.stop_folder:
            try:
                (Path(self.stop_folder.name) / "stop").touch()
                self.stop.setEnabled(False)
                self.status.setText("已请求停止，正在等待检查程序关阀并释放串口。")
            except OSError as exc:
                W.QMessageBox.warning(self, "无法发送停止请求", str(exc))

    def monitor(self):
        self.launch(["monitor", "--port=" + self.port.text().strip()])

    def launch(self, args, experiment=False, participant_details=None):
        if self.process is not None:
            return
        self.log.clear()
        self.log_toggle.setChecked(True)
        self.decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self.process = process = C.QProcess(self)
        process.setWorkingDirectory(str(ROOT))
        process.setProcessChannelMode(C.QProcess.ProcessChannelMode.MergedChannels)
        process.readyReadStandardOutput.connect(self.read_output)
        process.finished.connect(self.finished)
        process.errorOccurred.connect(self.process_error)
        self.tabs.setEnabled(False)
        self.sidebar.setEnabled(False)
        self.running_batch = experiment
        if MACOS:
            W.QApplication.instance().installEventFilter(self)
        self.status.setText("任务运行中，请等待结束。")
        if experiment:
            if "--execute" in args and "--record-respiration" in args:
                self.respiration_indicator = RespirationIndicator(self)
            self.hide()
        # Send registration over the child's private input pipe, never in argv or settings.
        send_details = experiment and participant_details and has_details(participant_details)
        if send_details:
            args = [*args, "--participant-stdin"]
        process.start(sys.executable, ["-X", "utf8", "-u", "-B", str(ROOT / "run.py"), *args])
        if send_details:
            process.write((json.dumps(participant_details) + "\n").encode("ascii"))
            process.closeWriteChannel()

    def eventFilter(self, target, event):
        # macOS can send Quit from the Dock even while the console is hidden.
        # Let the child finish closing valves and saving before exiting Qt.
        if (MACOS and event.type() == C.QEvent.Type.Quit and target is W.QApplication.instance()
                and self.process is not None):
            event.ignore()
            return True
        return super().eventFilter(target, event)

    def read_output(self):
        data = bytes(self.process.readAllStandardOutput())
        if data:
            chunk = self.decoder.decode(data)
            self.log.moveCursor(G.QTextCursor.MoveOperation.End)
            self.log.insertPlainText(chunk)
            self.log.ensureCursorVisible()
            if self.respiration_indicator is not None:
                self.respiration_indicator.read_output(chunk)

    def process_error(self, error):
        if error == C.QProcess.ProcessError.FailedToStart:
            self.log.appendPlainText(self.process.errorString())
            self.finished(1)

    def finished(self, code):
        W.QApplication.instance().removeEventFilter(self)
        self.read_output()
        samples = None
        if self.respiration_indicator is not None:
            samples = self.respiration_indicator.finish()
            self.respiration_indicator = None
        self.stop.hide()
        if self.stop_folder:
            self.stop_folder.cleanup()
            self.stop_folder = None
        self.process.deleteLater()
        self.process = None
        self.tabs.setEnabled(True)
        self.sidebar.setEnabled(True)
        self.show()
        log = self.log.toPlainText().strip()
        lines = log.splitlines()
        warnings = [line for line in lines if any(flag in line for flag in (
            "实验已中止", "时序需复核", "最新恢复文件", "尚未更新", "呼吸采集警告", "退出呼吸采集失败",
            "关阀失败", "关阀或串口释放失败", "阀门标记记录异常", "监看警告", "退出时保存失败",
            "全关检查警告："))]
        failure = next((line[len(STARTUP_FAILURE_PREFIX):] for line in lines
                        if line.startswith(STARTUP_FAILURE_PREFIX)), "")
        if code or failure:
            self.status.setText("任务失败，请到“设备与呼吸”查看运行日志。")
            if failure:
                title = f"{self.batch.currentText()} 批未开始评分" if self.running_batch else "仪器未能启动"
                message = [failure, "请暂停操作，断开被试管路，核实阀门和气流。"
                           "检查仪器供电、USB 线和串口，排除故障后再继续。"]
                if self.running_batch:
                    message.append("已保留被试编号和批次。恢复后重新核对设置，只启动本批。")
                message.extend(warnings)
                message.append("详情见「设备与呼吸」中的「运行日志」。")
                W.QMessageBox.warning(self, title, "\n\n".join(message))
            else:
                message = "\n".join(warnings + [log[-1200:] or "进程异常结束，请运行环境检查。"])
                W.QMessageBox.warning(self, "任务未完成", message)
        else:
            self.status.setText("任务已退出。运行日志在“设备与呼吸”页签。")
            result = next((line for line in lines if line.startswith("全关检查完成：")), "")
            if result:
                self.status.setText(result)
            if "数据目录：" in log:
                self.status.setText("数据目录：" + log.rsplit("数据目录：", 1)[1].splitlines()[0])
            if samples is not None:
                self.status.setText(f"本批呼吸有效采样点 {samples:,}    " + self.status.text())
            if warnings:
                W.QMessageBox.warning(self, "请核对本次运行", "\n".join(warnings + [self.status.text()]))
            if self.running_batch and "本批已完成并退出控制。" in log:
                data_location = self.status.text()
                self.advance_batch()
                self.status.setText(data_location)
        self.running_batch = False

    def advance_batch(self):
        # This only changes the form. Starting another process always takes a new click.
        order = self.ordered_batches()
        current = self.batch.currentIndex()
        self.clear_hardware_check()
        if not self.next_batch.isChecked() or not order:
            self.reset_registration()
            self.order_changed()
            return
        if current == order[-1]:
            self.reset_registration()
            if len(order) > 1 and self.reverse_next.isChecked():
                self.batch_order.setCurrentIndex(1 - self.batch_order.currentIndex())
                # Persist only the next starting direction. An external edit
                # to the selected material version must never be overwritten.
                try:
                    from settings import write_starting_batch
                    write_starting_batch(self.config, self.editor.current["id"],
                                         self.batch.currentText(), self._reverse)
                except (OSError, ValueError) as exc:
                    W.QMessageBox.warning(self, "未保存下一位顺序", str(exc))
            else:
                self.order_changed()
            return
        next_index = order[order.index(current) + 1]
        following = self.batch.itemText(next_index)
        prompt = (f"{self.batch.currentText()} 批已结束。是否为当前被试准备 {following} 批？\n\n"
                  f"{connection_summary(self.editor.current, following)}\n\n"
                  "确认阀门已关闭后再手动换盒。核对接管表与实测延迟，点击开始才会继续。")
        if confirm(self, "手动换盒", prompt + "\n稍后换盒会保留本位登记，继续前请手动选择下一批。",
                   accept_text=f"准备 {following} 批", cancel_text="稍后换盒"):
            self.batch.setCurrentIndex(next_index)
        else:
            self._deferred = following
            self.describe_run()

    def closeEvent(self, event):
        if self.process is not None:
            W.QMessageBox.information(self, "任务进行中", "请先结束正在运行的任务，再退出控制台。")
            event.ignore()
        elif not self.editor.can_discard():
            event.ignore()
        else:
            self._scroll_timer.stop()
            event.accept()


def main():
    enable_high_dpi()
    app = W.QApplication.instance() or W.QApplication(sys.argv)
    opening = getattr(app, "opening", None)
    app.opening = None
    app.setQuitOnLastWindowClosed(True)
    setup_theme(app)
    try:
        window = Workbench()
        if "--demo" in sys.argv:
            window.show_demo()
    except (ValueError, KeyError, OSError) as exc:
        if opening:
            opening.hide()
        W.QMessageBox.critical(None, "控制台启动失败", f"请运行环境检查，并核对 config 文件夹。\n{exc}")
        return 1
    window.show()
    if opening:
        opening.hide()
        opening.deleteLater()
    return app.exec()
