"""Edit material rows in order. The shared protocol supplies all physical positions."""
from __future__ import annotations

import csv
import io
from datetime import datetime
from pathlib import Path

from qt_compat import C, G, W, QAction

from profiles import (BUILTIN_PROFILES, FIELDS, ROLES, activate_profile, active_profile_id, blank_profile,
                      from_materials, layout as resolve_channels, list_profiles, material_table,
                      is_release_profile, materials, move_profile, save_profile)
from storage import atomic_write_text
from theme import CheckBox, CountBox, label


NAME, CONCENTRATION = 4, 5
EXTRA = ("odor_id", "solvent", "lot", "onset_delay_ms", "notes")


def button(title, action, name=""):
    widget = W.QPushButton(title)
    widget.setObjectName(name)
    if action is not None:
        widget.clicked.connect(action)
    return widget


def row(*widgets):
    layout = W.QHBoxLayout()
    layout.setSpacing(10)
    for widget in widgets:
        if isinstance(widget, str):
            layout.addWidget(W.QLabel(widget))
        elif widget is None:
            layout.addStretch(1)
        elif isinstance(widget, W.QLayout):
            layout.addLayout(widget)
        else:
            layout.addWidget(widget)
    return layout


def confirm(owner, title, message, *, accept_text="确认", cancel_text="取消"):
    box = W.QMessageBox(W.QMessageBox.Icon.Question, title, message, parent=owner)
    box.setTextFormat(C.Qt.TextFormat.PlainText)
    yes = box.addButton(accept_text, W.QMessageBox.ButtonRole.AcceptRole)
    cancel = box.addButton(cancel_text, W.QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(cancel)
    box.exec()
    return box.clickedButton() == yes


class Choice(W.QComboBox):
    def wheelEvent(self, event):
        event.ignore()

    def paintEvent(self, event):
        painter = W.QStylePainter(self)
        option = W.QStyleOptionComboBox()
        self.initStyleOption(option)
        text_area = self.style().subControlRect(W.QStyle.ComplexControl.CC_ComboBox, option,
                                                 W.QStyle.SubControl.SC_ComboBoxEditField, self)
        option.currentText = self.fontMetrics().elidedText(
            option.currentText, C.Qt.TextElideMode.ElideRight, max(0, text_area.width()-4))
        painter.drawComplexControl(W.QStyle.ComplexControl.CC_ComboBox, option)
        painter.drawControl(W.QStyle.ControlElement.CE_ComboBoxLabel, option)
        painter.setRenderHint(G.QPainter.RenderHint.Antialiasing)
        shade = "#526b74" if self.isEnabled() else "#97a5bb"
        painter.setPen(G.QPen(G.QColor(shade), 1.6, C.Qt.PenStyle.SolidLine,
                              C.Qt.PenCapStyle.RoundCap, C.Qt.PenJoinStyle.RoundJoin))
        x, y = self.width()-16, self.height()/2
        painter.drawPolyline(G.QPolygonF([
            C.QPointF(x-4, y-2), C.QPointF(x, y+2), C.QPointF(x+4, y-2)]))


class NewLayout(W.QDialog):
    def __init__(self, parent, initial=None):
        super().__init__(parent)
        self.setWindowTitle("调整材料总数" if initial else "新建材料表")
        self.setMinimumWidth(410)
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(13)
        layout.addWidget(label(self.windowTitle(), "section"))
        self.count = CountBox()
        self.count.setRange(1, 9999)
        self.count.setValue(initial or 20)
        self.plan = W.QLabel()
        self.plan.setObjectName("summary")
        layout.addLayout(row("评分材料总数", self.count))
        layout.addWidget(self.plan)
        layout.addWidget(label("每批最多 11 种，CH12 固定为清洁空气。"))
        submit = button("调整数量" if initial else "创建空表", self.accept, "primary")
        submit.setDefault(True)
        layout.addLayout(row(None, button("取消", self.reject), submit))
        self.count.valueChanged.connect(self.update_plan)
        self.update_plan()
        self.count.selectAll()

    def update_plan(self):
        count = self.count.value()
        batches = (count + 10) // 11
        self.plan.setText(f"{batches} 批    ·    {batches * 2} 个味源盒    ·    末批空瓶 {11*batches-count} 个")


def concentration(record):
    return record["concentration"] + record["unit"]


def display_item(text, alternate=False, color=None):
    item = W.QTableWidgetItem(str(text))
    item.setFlags(C.Qt.ItemFlag.ItemIsSelectable | C.Qt.ItemFlag.ItemIsEnabled)
    item.setTextAlignment(C.Qt.AlignmentFlag.AlignCenter)
    item.setForeground(G.QColor(color or ("#46464c" if alternate else "#626269")))
    return item


class BatchDivider(W.QStyledItemDelegate):
    """Mark batch boundaries and separate label columns from editable data."""

    def __init__(self, table, rows, dividers):
        super().__init__(table)
        self.rows = rows
        self.dividers = dividers

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        painter.save()
        rect = option.rect
        if index.column() in self.dividers:
            painter.setPen(G.QColor("#ebebee"))
            painter.drawLine(rect.topRight(), rect.bottomRight())
        if index.row() and index.row() % self.rows == 0:
            painter.setPen(G.QColor("#c7c7ce"))
            painter.drawLine(rect.topLeft(), rect.topRight())
        painter.restore()


class Sheet(W.QTableWidget):
    """Spreadsheet paste targets consecutive material rows, never air or empty bottles."""
    def keyPressEvent(self, event):
        if not event.matches(G.QKeySequence.StandardKey.Paste):
            return super().keyPressEvent(event)
        r, c = self.currentRow(), self.currentColumn()
        try:
            if r < 0 or c < NAME:
                raise ValueError("请从材料名称或其他可编辑单元格开始粘贴。")
            text = W.QApplication.clipboard().text()
            data = list(csv.reader(io.StringIO(text, newline=""), delimiter="\t", strict=True))
            if not data:
                return
            if any(not line or len(line) != len(data[0]) for line in data):
                raise ValueError("各行列数须一致，不能有空行。")
            if any(ord(char) < 32 for line in data for value in line for char in value):
                raise ValueError("单元格内不能包含换行或制表符。")
            if r + len(data) > self.rowCount():
                raise ValueError("超出材料表范围，请先调整材料总数。")
            end = c + len(data[0])
            if end > self.columnCount() or any(self.isColumnHidden(j) for j in range(c, end)):
                raise ValueError("粘贴内容超出了可见列。")
        except (ValueError, csv.Error) as exc:
            W.QMessageBox.warning(self, "粘贴失败", f"{exc} 未修改表格。")
            return
        with C.QSignalBlocker(self):
            for y, line in enumerate(data, r):
                for x, value in enumerate(line, c):
                    self.item(y, x).setText(value.strip())
        self.itemChanged.emit(self.item(r, c))


class ProfileManager(W.QDialog):
    """Manage saved versions without changing their identity or editing any past sessions."""
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.setWindowTitle("管理材料版本")
        self.resize(860, 420)
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(14)
        switcher = W.QFrame()
        switcher.setObjectName("switcher")
        self.saved = button("材料版本", None, "segment")
        self.deleted = button("已删除", None, "segment")
        segments = row(self.saved, self.deleted)
        segments.setContentsMargins(3, 3, 3, 3)
        segments.setSpacing(1)
        switcher.setLayout(segments)
        for control in (self.saved, self.deleted):
            control.setAutoDefault(False)
            control.setCheckable(True)
            control.setAutoExclusive(True)
        self.saved.setChecked(True)
        self.deleted.toggled.connect(self.refresh)
        self.hint = label("")
        self.hint.setWordWrap(True)
        self.hint.setAlignment(C.Qt.AlignmentFlag.AlignRight | C.Qt.AlignmentFlag.AlignVCenter)
        header = row(switcher, self.hint)
        header.setStretch(1, 1)
        layout.addLayout(header)
        self.table = W.QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["版本名称", "类型", "气味数", "保存时间", "版本 ID"])
        self.table.setSelectionBehavior(W.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(W.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(W.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(36)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.horizontalHeader().setSectionResizeMode(0, W.QHeaderView.ResizeMode.Stretch)
        for col, width in enumerate((72, 72, 154, 244), 1):
            self.table.setColumnWidth(col, width)
        layout.addWidget(self.table)
        self.remove = button("删除此版…", self.move, "warning")
        self.remove.setAutoDefault(False)
        self.use = button("使用此版", self.choose, "primary")
        self.restore = button("恢复此版", self.move, "primary")
        layout.addLayout(row(self.remove, None, button("关闭", self.reject), self.use, self.restore))
        self.table.itemSelectionChanged.connect(self.update_actions)
        self.refresh()

    def refresh(self):
        deleted = self.deleted.isChecked()
        if deleted:
            self.profiles, errors = list_profiles(self.editor.config, deleted=True)
            if errors:
                W.QMessageBox.warning(self, "已删除版本读取提示", "\n".join(errors))
            hint = "恢复后保留原名称和版本 ID。" if self.profiles else "暂无已删除版本。"
        else:
            self.profiles = list(self.editor.profiles.values())
            hint = "随附表和自建表可删除、恢复。只影响本机，实验记录会保留。"
        self.hint.setText(hint)
        self.remove.setVisible(not deleted)
        self.use.setVisible(not deleted)
        self.restore.setVisible(deleted)
        with C.QSignalBlocker(self.table):
            self.table.setRowCount(0)
            self.table.setRowCount(len(self.profiles))
            for i, profile in enumerate(self.profiles):
                kind = ("内置" if profile["id"].casefold() in BUILTIN_PROFILES else
                        "随附" if is_release_profile(profile) else "自建")
                when = profile["saved_at"][:16].replace("T", " ") or "—"
                values = (profile["name"], kind, len(materials(profile)), when, profile["id"])
                for col, value in enumerate(values):
                    item = display_item(value)
                    item.setToolTip(item.text())
                    self.table.setItem(i, col, item)
                if profile == self.editor.current:
                    self.table.selectRow(i)
        self.update_actions()

    def update_actions(self):
        rows = self.table.selectionModel().selectedRows()
        self.selected = self.profiles[rows[0].row()] if rows else None
        custom = self.selected is not None and self.selected["id"].casefold() not in BUILTIN_PROFILES
        self.remove.setEnabled(custom)
        self.restore.setEnabled(custom)
        self.use.setEnabled(self.selected is not None)

    def choose(self):
        self.editor.select(self.editor.versions.findData(self.selected["id"]))
        self.accept()

    def move(self):
        profile = self.selected
        restore = self.deleted.isChecked()
        if not restore:
            message = (f'将「{profile["name"]}」移到「已删除」？\n版本 ID  {profile["id"]}\n\n'
                       '可以随时恢复。已采集的数据不会改变。')
            if profile == self.editor.current and profile["schema"] == 3:
                message += "\n删除当前版本后将切回内置材料表。"
            if not confirm(self, "删除材料版本", message):
                return
        try:
            move_profile(self.editor.config, profile, restore=restore)
            self.editor.reload(preserve_selection=True)
            if restore:
                self.saved.setChecked(True)
                self.table.selectRow(self.editor.versions.findData(profile["id"]))
                self.hint.setText("已恢复。点「使用此版」切换到这张表。")
            else:
                self.refresh()
                self.hint.setText("已移到「已删除」，可在那里恢复。")
        except (ValueError, OSError) as exc:
            W.QMessageBox.warning(self, "未能恢复版本" if restore else "未能删除版本", str(exc))


class MaterialEditor(W.QWidget):
    changed = C.pyqtSignal()

    def __init__(self, config):
        super().__init__()
        self.config = Path(config)
        self.current = None
        self.dirty = self.loading = False
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(30, 22, 30, 16)
        layout.setSpacing(16)
        title = W.QVBoxLayout()
        title.setSpacing(4)
        title.addWidget(label("气味材料", "title"))
        self.summary = label("", "summary")
        self.summary.setWordWrap(True)
        title.addWidget(self.summary)
        self.new_button = button("新建空表", self.new)
        self.copy_button = button("复制此版", self.copy_version)
        self.proceed = button("去评分", None, "primary")
        self.proceed.setMinimumWidth(100)
        self.save_button = button("另存为新版本", self.save, "primary")
        self.cancel_button = button("取消修改", self.revert)
        actions = row(title, self.new_button, self.copy_button, self.cancel_button, self.save_button, self.proceed)
        actions.setStretch(0, 1)
        layout.addLayout(actions)
        layout.addSpacing(2)
        self.versions = Choice()
        self.versions.setSizeAdjustPolicy(W.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.versions.setMinimumContentsLength(12)
        self.versions.setSizePolicy(W.QSizePolicy.Policy.Expanding, W.QSizePolicy.Policy.Fixed)
        self.versions.currentTextChanged.connect(self.versions.setToolTip)
        self.versions.view().setMinimumWidth(360)
        self.versions.activated.connect(self.select)
        self.name, self.notes = W.QLineEdit(), W.QLineEdit()
        self.name.setPlaceholderText("例如  预试 03 · 第二次调整")
        self.notes.setPlaceholderText("可选，记录本版本的变化")
        for field in (self.name, self.notes):
            field.textChanged.connect(self.edit)
        self.advanced = QAction("显示更多字段", self)
        self.advanced.setCheckable(True)
        self.version_label = label("材料版本", "muted")
        self.name_label = label("新版本名", "muted")
        self.pages = W.QStackedWidget()
        switcher = W.QFrame()
        switcher.setObjectName("switcher")
        mode = W.QHBoxLayout(switcher)
        mode.setSpacing(1)
        mode.setContentsMargins(3, 3, 3, 3)
        self.sheet_group = W.QButtonGroup(self)
        for index, title in enumerate(("材料清单", "安装预览")):
            control = button(title, lambda checked, i=index: self.pages.setCurrentIndex(i), "segment")
            control.setCheckable(True)
            self.sheet_group.addButton(control, index)
            mode.addWidget(control)
        self.pages.currentChanged.connect(lambda i: self.sheet_group.button(i).setChecked(True))
        self.more = button("···", None, "more")
        self.more.setFixedSize(32, 32)
        self.more.setAccessibleName("更多材料操作")
        self.more.setToolTip("管理材料版本、调整数量、显示更多字段或导出安装表")
        menu = W.QMenu(self.more)
        self.manage_action = menu.addAction("管理材料版本…", self.manage_versions)
        menu.addSeparator()
        menu.addAction("调整材料总数…", self.resize_materials)
        menu.addAction(self.advanced)
        menu.addSeparator()
        self.export_action = menu.addAction("导出安装表…", self.export)
        self.more.setMenu(menu)
        bar = row(self.version_label, self.versions, self.name_label, self.name, switcher, self.more)
        bar.setStretch(1, 1)
        bar.setStretch(3, 1)
        layout.addLayout(bar)
        self.options = W.QWidget()
        notes = row("版本说明", self.notes, "实测延迟留空时使用全局值")
        notes.setContentsMargins(0, 0, 0, 0)
        self.options.setLayout(notes)
        layout.addWidget(self.options)
        self.legacy = W.QLabel("旧版材料已按新规则重新排布。请核对安装预览，另存为新版本后再运行。")
        self.legacy.setStyleSheet("color:#a13b23;")
        self.legacy.setWordWrap(True)
        layout.addWidget(self.legacy)
        self.table = Sheet(0, CONCENTRATION+1+len(EXTRA))
        self.table.setHorizontalHeaderLabels(["序号", "批次", "瓶号", "通道", "材料名称",
                                              "浓度（选填）", *(FIELDS[key] for key in EXTRA)])
        trigger = W.QAbstractItemView.EditTrigger
        self.table.setEditTriggers(trigger.DoubleClicked | trigger.SelectedClicked |
                                   trigger.EditKeyPressed | trigger.AnyKeyPressed)
        self.table.itemChanged.connect(self.edit)
        self.connections = W.QTableWidget(0, 7)
        self.connections.setHorizontalHeaderLabels(["批次", "通道", "盒位", "左盒材料与浓度",
                                                    "通道", "盒位", "右盒材料与浓度"])
        self.connections.setEditTriggers(W.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setItemDelegate(BatchDivider(self.table, 11, range(NAME-1, self.table.columnCount())))
        self.connections.setItemDelegate(BatchDivider(self.connections, 6, (0, 3)))
        self._sheet_widths = ((self.table, (62, 66, 72, 78, 190, 196, 92, 92, 88, 128, 172)),
                              (self.connections, (62, 68, 62, 200, 68, 62, 200)))
        self._sheet_percent = 100
        for table, widths in self._sheet_widths:
            table.verticalHeader().hide()
            table.verticalHeader().setMinimumSectionSize(26)
            table.verticalHeader().setDefaultSectionSize(28 if table is self.table else 34)
            table.setShowGrid(False)
            table.setVerticalScrollMode(W.QAbstractItemView.ScrollMode.ScrollPerPixel)
            table.setHorizontalScrollMode(W.QAbstractItemView.ScrollMode.ScrollPerPixel)
            table.setAlternatingRowColors(True)
            for col, width in enumerate(widths):
                table.setColumnWidth(col, width)
        for col in (3, 6):
            self.connections.horizontalHeader().setSectionResizeMode(col, W.QHeaderView.ResizeMode.Stretch)
        for col in range(NAME, self.table.columnCount()):
            self.table.horizontalHeaderItem(col).setTextAlignment(
                C.Qt.AlignmentFlag.AlignVCenter | C.Qt.AlignmentFlag.AlignLeft)
        self.pages.addWidget(self.table)
        self.pages.addWidget(self.connections)
        self.pages.currentChanged.connect(self.preview)
        layout.addWidget(self.pages, 1)
        self.advanced.toggled.connect(self.show_more)
        self.show_more(False)
        self.hint = label("双击编辑，也可从 Excel 粘贴名称和浓度。")
        self.hint.setWordWrap(True)
        self.count_button = button("调整材料总数…", self.resize_materials, "quiet")
        self.export_button = button("导出安装表", self.export, "quiet")
        self.export_button.hide()
        footer = row(self.hint, self.count_button, self.export_button)
        footer.setStretch(0, 1)
        layout.addLayout(footer)
        self.reload()

    def zoom_columns(self, percent):
        self._sheet_percent = percent
        for table, widths in self._sheet_widths:
            header = table.horizontalHeader()
            for col, width in enumerate(widths):
                if not table.isColumnHidden(col) and header.sectionResizeMode(col) == W.QHeaderView.ResizeMode.Interactive:
                    table.setColumnWidth(col, round(width*percent/100))

    def show_more(self, enabled):
        self.options.setVisible(enabled)
        for col in range(CONCENTRATION+1, self.table.columnCount()):
            self.table.setColumnHidden(col, not enabled)
        for col in (NAME, CONCENTRATION):
            mode = W.QHeaderView.ResizeMode.Interactive if enabled else W.QHeaderView.ResizeMode.Stretch
            self.table.horizontalHeader().setSectionResizeMode(col, mode)
        if enabled:
            self.zoom_columns(self._sheet_percent)
        else:
            self.table.horizontalScrollBar().setValue(0)

    def reload(self, preserve_selection=False):
        active = active_profile_id(self.config)
        profiles, errors = list_profiles(self.config)
        self.profiles = {p["id"]: p for p in profiles}
        self.versions.clear()
        for profile in profiles:
            when = profile["saved_at"][:16].replace("T", " ")
            prefix = "旧版 · " if profile.get("schema") == 2 else ""
            suffix = f"    {when}" if when else ""
            self.versions.addItem(f'{prefix}{profile["name"]}{suffix}', profile["id"])
            self.versions.setItemData(self.versions.count()-1, profile["id"], C.Qt.ItemDataRole.ToolTipRole)
        # A temporary demo selection can differ from the profile saved in config.json.
        keep = preserve_selection and self.current and self.current == self.profiles.get(self.current["id"])
        selected = self.current["id"] if keep else active
        self.versions.setCurrentIndex(self.versions.findData(selected))
        if not keep:
            self.show_version(self.profiles.get(active))
        if active not in self.profiles:
            errors.insert(0, "找不到默认材料版本。请选择可用版本，或填写新表并另存。")
        if errors:
            W.QMessageBox.warning(self, "材料版本读取提示", "\n".join(errors))

    def show_version(self, version, count=20):
        self.current = version
        old = version is not None and version.get("schema") == 2
        self.legacy.setVisible(old)
        self.loading = True
        self.name.setText(version["name"] if version else datetime.now().strftime("预试 %m%d-%H%M"))
        self.notes.setText(version["notes"] if version else "")
        form = from_materials(materials(version)) if version else blank_profile(count)
        self.fill_table(form)
        self.loading = False
        self.modified = version is None
        self.dirty = self.modified or old
        self.update_summary()
        self.changed.emit()

    def fill_table(self, form):
        self.pages.setCurrentIndex(0)
        self.batches = form["batches"]
        self.original_values = []
        with C.QSignalBlocker(self.table):
            self.table.setRowCount(0)
            self.table.setRowCount(len(materials(form)))
            for index, pair in enumerate(self.batches):
                for rec in resolve_channels(form, pair["batch"]):
                    if rec["role"] != "odor":
                        continue
                    i = len(self.original_values)
                    self.original_values.append(rec)
                    labels = (rec["material_number"], rec["batch"], rec["bottle_id"], f'CH{rec["channel"]}')
                    for col, title in enumerate(labels):
                        self.table.setItem(i, col, display_item(title, index % 2))
                    values = [rec["operator_label"], concentration(rec), *(rec[key] for key in EXTRA)]
                    for col, value in enumerate(values, NAME):
                        self.table.setItem(i, col, W.QTableWidgetItem(value))
        self.table.setCurrentCell(0, NAME)
        self.table.scrollToTop()

    def records(self):
        rows = []
        for i, original in enumerate(self.original_values):
            name = self.table.item(i, NAME).text().strip()
            value = self.table.item(i, CONCENTRATION).text().strip()
            record = {key: self.table.item(i, j).text().strip() for j, key in enumerate(EXTRA, CONCENTRATION+1)}
            # Existing separate values survive a copy. A new entry can include its own unit.
            record.update(operator_label=name, concentration=value, unit="")
            if value == concentration(original):
                record.update(concentration=original["concentration"], unit=original["unit"])
            rows.append(record)
        return rows

    def draft(self):
        form = from_materials(self.records())
        form.update(name=self.name.text().strip(), notes=self.notes.text().strip(),
                    id=self.current["id"] if self.current else None)
        return form

    def preview(self):
        primary = self.pages.currentIndex() == 0
        self.hint.setText("双击编辑，也可从 Excel 粘贴名称和浓度。" if primary
                          else "CH12 固定接清洁空气，剩余位置请装空瓶。")
        self.count_button.setVisible(primary)
        self.export_button.setVisible(not primary)
        if self.pages.currentIndex() != 1:
            return
        form = self.draft()
        self.connections.setRowCount(6 * len(self.batches))
        for index, pair in enumerate(self.batches):
            for slot in resolve_channels(form, pair["batch"]):
                side, n = divmod(slot["channel"] - 1, 6)
                r, col = index*6 + n, 1 + side*3
                if side == 0:
                    self.connections.setItem(r, 0, display_item(pair["batch"], index % 2))
                self.connections.setItem(r, col, display_item(f'CH{slot["channel"]}', index % 2))
                self.connections.setItem(r, col+1, display_item(slot["bottle_id"], index % 2))
                if slot["role"] == "odor":
                    label = f'{slot["material_number"]}    {slot["operator_label"] or "待填写"}    {concentration(slot)}'
                    item = W.QTableWidgetItem(label.strip())
                else:
                    color = "#006b82" if slot["role"] == "clean_air" else "#596d76"
                    item = display_item(ROLES[slot["role"]], index % 2, color)
                item.setToolTip(item.text())
                self.connections.setItem(r, col+2, item)
        self.connections.scrollToTop()

    def edit(self):
        if not self.loading:
            self.modified = self.dirty = True
            self.update_summary()
            self.changed.emit()

    def update_summary(self):
        count = self.table.rowCount()
        batches = len(self.batches)
        waiting = self.dirty
        for field in (self.new_button, self.copy_button, self.proceed, self.versions, self.version_label):
            field.setVisible(not waiting)
        for field in (self.save_button, self.cancel_button, self.name_label, self.name):
            field.setVisible(waiting)
        self.export_action.setEnabled(not waiting)
        self.manage_action.setEnabled(not self.modified)
        self.export_button.setEnabled(not waiting)
        state = "未保存    ·    " if waiting else ""
        delays = sum(bool(self.table.item(i, CONCENTRATION+1+EXTRA.index("onset_delay_ms")).text().strip())
                     for i in range(count))
        custom = f"    ·    {delays} 项独立延迟" if delays else ""
        self.summary.setText(f"{state}{count} 种气味    ·    {2*batches} 个味源盒    ·    {batches} 批{custom}")

    def can_discard(self):
        return not self.modified or confirm(self, "尚未保存", "放弃本次材料修改？已保存的版本会保留。")

    def manage_versions(self):
        if self.modified:
            return
        try:
            self.reload(preserve_selection=True)
        except (OSError, ValueError) as exc:
            W.QMessageBox.warning(self, "无法打开版本管理", str(exc))
            return
        dialog = ProfileManager(self)
        dialog.exec()
        dialog.deleteLater()

    def select(self, index):
        previous = self.current["id"] if self.current else None
        selected = self.versions.itemData(index)
        if self.can_discard():
            try:
                if self.profiles[selected].get("schema") == 2:
                    # An old wiring plan is solely a source for a new material list.
                    self.versions.setCurrentIndex(index)
                    self.show_version(self.profiles[selected])
                else:
                    activate_profile(self.config, selected)
                    self.reload()
                return
            except (OSError, ValueError) as exc:
                W.QMessageBox.warning(self, "无法切换版本", str(exc))
        self.versions.setCurrentIndex(self.versions.findData(previous))

    def new(self):
        dialog = NewLayout(self)
        if dialog.exec() and self.can_discard():
            self.versions.setCurrentIndex(-1)
            self.show_version(None, dialog.count.value())
            self.name.setFocus()
            self.name.selectAll()

    def resize_materials(self):
        previous = self.table.rowCount()
        dialog = NewLayout(self, previous)
        if not dialog.exec():
            return
        count = dialog.count.value()
        if count == previous:
            return
        if count < previous and not confirm(self, "减少材料数量",
                f"将移除第 {count+1} 至 {previous} 行，保留前 {count} 行。已有版本仍会保留。"):
            return
        values = self.records()[:count]
        values.extend({} for _ in range(count - len(values)))
        self.fill_table(from_materials(values))
        self.table.setCurrentCell(min(count-1, previous), NAME)
        self.edit()

    def copy_version(self):
        # Keep any edits the operator has already made in the current sheet.
        self.name.setText((self.name.text().strip() or "预试") + datetime.now().strftime(" · 副本 %m%d-%H%M"))
        self.name.setFocus()
        self.name.selectAll()

    def revert(self):
        if self.can_discard():
            previous = self.current["id"] if self.current else None
            self.reload()
            if previous in self.profiles and self.profiles[previous].get("schema") == 3:
                self.versions.setCurrentIndex(self.versions.findData(previous))
                self.show_version(self.profiles[previous])

    def save(self):
        try:
            for r in range(self.table.rowCount()):
                if not self.table.item(r, NAME).text().strip():
                    self.pages.setCurrentIndex(0)
                    self.table.setCurrentCell(r, NAME)
                    self.table.setFocus()
                    raise ValueError(f"请填写第 {r+1} 行材料名称。若行数过多，可调整材料总数。")
            draft = self.draft()
            if self.current and draft["name"] == self.current["name"]:
                title, ok = W.QInputDialog.getText(self, "另存为新版本", "请输入新版本名称",
                                                  text=draft["name"] + datetime.now().strftime(" · %m%d-%H%M"))
                if not ok:
                    return
                draft["name"] = title
            saved = save_profile(self.config, draft)
            activate_profile(self.config, saved["id"])
            self.reload()
        except (ValueError, OSError) as exc:
            W.QMessageBox.warning(self, "请核对材料表或文件权限", str(exc))

    def export(self):
        if self.dirty:
            W.QMessageBox.information(self, "安装表", "请先把修改另存为新版本。")
            return
        path, _ = W.QFileDialog.getSaveFileName(self, "保存安装表", self.current["id"] + ".csv", "CSV (*.csv)")
        if path:
            try:
                atomic_write_text(path, material_table(self.current), encoding="utf-8-sig")
            except OSError as exc:
                W.QMessageBox.warning(self, "导出失败", str(exc))
