"""Operator view of the material version saved in each experiment folder."""
from collections import Counter
from html import escape
from pathlib import Path

from qt_compat import C, G, W
from operator_zoom import WindowZoom, scaled_style

from editor import Choice, button, confirm, row
from participant import read_participant
from profiles import BUILTIN_PROFILES, DEFAULT_CONFIG, import_record_profile
from rating_analysis import RatingAnalysis, show_timing_reviews
from records import _snapshot, export_index, flow_label, is_version_directory, real_directories, scan, scan_real
from data_sync import sync_blocker
from theme import BLUE, CheckBox, icon, label, restyle, separator


def _table(titles, widths):
    table = W.QTableWidget(0, len(titles))
    table.setHorizontalHeaderLabels(titles)
    table.setAlternatingRowColors(True)
    table.setSelectionBehavior(W.QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(W.QAbstractItemView.SelectionMode.SingleSelection)
    table.setEditTriggers(W.QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setShowGrid(False)
    table.setWordWrap(False)
    table.setStyleSheet("QTableWidget::item { padding: 0 5px; } "
                        "QTableWidget::item:focus { padding: 0 4px; }")
    table.horizontalHeader().setDefaultAlignment(C.Qt.AlignmentFlag.AlignLeft | C.Qt.AlignmentFlag.AlignVCenter)
    table.verticalHeader().hide()
    table.verticalHeader().setDefaultSectionSize(42)
    for column, width in enumerate(widths):
        if width:
            table.setColumnWidth(column, width)
        else:
            table.horizontalHeader().setSectionResizeMode(column, W.QHeaderView.ResizeMode.Stretch)
    return table


def _fill(table, rows):
    table.clearContents()
    table.setRowCount(len(rows))
    for i, cells in enumerate(rows):
        for j, text in enumerate(cells):
            cell = W.QTableWidgetItem(text or "—")
            cell.setToolTip(escape(text))
            table.setItem(i, j, cell)


def _line(style=""):
    field = label("", style)
    field.setTextFormat(C.Qt.TextFormat.PlainText)
    field.setTextInteractionFlags(C.Qt.TextInteractionFlag.TextSelectableByMouse)
    field.setWordWrap(True)
    return field


class RecordBrowser(W.QDialog):
    def __init__(self, root, parent=None):
        super().__init__(parent)
        self.setWindowTitle("数据目录")
        self.zoom = WindowZoom(self)
        self.zoom.changed.connect(self.apply_zoom)
        self.setWindowFlag(C.Qt.WindowType.WindowContextHelpButtonHint, False)
        screen = W.QApplication.primaryScreen().availableGeometry()
        self.resize(min(1060, screen.width()-48), min(670, screen.height()-64))
        self.root = Path(root)
        self.filtered = []
        self._scope = None
        self.analysis_exclusions = {}
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(23, 19, 23, 18)
        layout.setSpacing(13)
        self.analyze = button("评分分析", self.show_analysis, "primary")
        self.analyze.setIcon(icon("stats", "#ffffff"))
        self.sync = button("数据同步…", self.show_sync)
        self.sync.setIcon(icon("sync", BLUE))
        directory = button("打开数据目录", lambda: self.open_folder(self.root))
        directory.setIcon(icon("folder"))
        layout.addLayout(row(label("实验记录", "title"), None, directory, self.sync, self.analyze))
        self.path = _line("muted")
        location = row(self.path, button("切换目录…", self.choose_root, "quiet"), None)
        self.path.setWordWrap(False)
        self.path.setSizePolicy(W.QSizePolicy.Policy.Preferred, W.QSizePolicy.Policy.Preferred)
        layout.addLayout(location)
        self.category = Choice()
        self.category.addItems(["真实实验", "演示"])
        self.category.setMinimumWidth(136)
        self.versions = Choice()
        self.versions.setMinimumWidth(195)
        self.versions.setSizeAdjustPolicy(W.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.versions.setAccessibleName("按材料版本筛选")
        self.search = W.QLineEdit()
        self.search.setPlaceholderText("搜索被试编号、材料版本或 ID")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(150)
        self.search.setAccessibleName("搜索被试编号、材料版本或 ID")
        filters = row(self.category, self.versions, self.search, button("刷新", self.reload))
        filters.setStretch(1, 5)
        filters.setStretch(2, 4)
        layout.addLayout(filters)
        layout.addWidget(separator())
        self.summary = _line("muted")
        self.review_only = CheckBox("只看需核对的记录")
        self.review_only.toggled.connect(self.apply_filters)
        totals = row(self.summary, self.review_only)
        totals.setStretch(0, 1)
        layout.addLayout(totals)
        self.table = _table(["开始时间", "被试编号", "材料版本", "批次", "气流量", "完成试次", "状态", "同步条件", "评分任务"],
                            [166, 100, 0, 56, 92, 86, 89, 112, 105])
        self.table.setIconSize(C.QSize(10, 10))
        self.table.setHorizontalScrollMode(W.QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.horizontalHeader().setMinimumSectionSize(50)
        self.table.horizontalHeaderItem(5).setToolTip("已完成 / 计划试次。旧记录没有计划数时，用 — 标明。")
        self.table.horizontalHeaderItem(7).setToolTip("按本机记录检查。符合条件仅代表可以尝试同步。")
        layout.addWidget(self.table, 1)
        self.details = W.QFrame()
        self.details.setObjectName("details")
        notes = W.QVBoxLayout(self.details)
        notes.setContentsMargins(14, 10, 14, 11)
        notes.setSpacing(5)
        self.detail = _line("formTitle")
        self.hint = _line("muted")
        self.review_timing = button("时序明细", self.show_timing, "quiet")
        heading = row(self.detail, self.review_timing)
        heading.setStretch(0, 1)
        notes.addLayout(heading)
        notes.addWidget(self.hint)
        layout.addWidget(self.details)
        self.export = button("导出清单…", self.save_index, "quiet")
        self.participant_info = button("被试信息", self.show_participant)
        self.materials = button("查看当时材料", self.show_materials)
        self.open_run = button("打开本次文件夹", self.open_selected)
        self.open_run.setIcon(icon("folder"))
        layout.addLayout(row(self.export, None, self.participant_info, self.materials, self.open_run))
        for b in self.findChildren(W.QPushButton):
            b.setAutoDefault(False)
        self.category.currentIndexChanged.connect(self.reload)
        self.versions.currentIndexChanged.connect(self.apply_filters)
        self.search.textChanged.connect(self.apply_filters)
        self.table.itemSelectionChanged.connect(self.update_detail)
        self.table.cellDoubleClicked.connect(self.show_materials)
        self.reload()

    def choose_root(self):
        selected = W.QFileDialog.getExistingDirectory(self, "选择 data 或材料版本文件夹", str(self.root.parent))
        if not selected:
            return
        root = Path(selected)
        category = root.name if root.name in ("真实实验", "演示") else None
        chosen = None
        try:
            if category:
                root = root.parent
            elif is_version_directory(root):
                chosen = root
                root = root.parent
            real = real_directories(root)
        except OSError as exc:
            W.QMessageBox.warning(self, "无法读取数据目录", str(exc))
            return
        if not real and not (root / "演示").is_dir():
            W.QMessageBox.information(self, "请选择数据目录", "请选择含实验记录的 data 文件夹或材料版本文件夹。")
            return
        self.root = root
        self.search.clear()
        self.category.blockSignals(True)
        self.category.setCurrentText(category or ("真实实验" if real else "演示"))
        self.category.blockSignals(False)
        self.reload()
        if chosen:
            # Use the saved ID even if a copied directory was renamed.
            keys = {r.version_key for r in self.records if r.folder.parents[1] == chosen}
            if len(keys) == 1:
                key = keys.pop()
                for i in range(1, self.versions.count()):
                    if self.versions.itemData(i) == key:
                        self.versions.setCurrentIndex(i)
                        break

    def apply_zoom(self, percent):
        self.setWindowTitle("数据目录" + (f"   ·   {percent}%" if percent != 100 else ""))
        self.setStyleSheet(scaled_style(percent))
        self.category.setMinimumWidth(round(136*max(1, percent/100)))
        self.adjust_columns(self.size())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.adjust_columns(event.size())

    def adjust_columns(self, size):
        scale = self.zoom.percent/100
        width = size.width()/scale
        self.table.setColumnHidden(8, width < 1080)
        stamp = self.table.fontMetrics().horizontalAdvance("2026-12-30 12:30:00") + 18
        self.table.setColumnWidth(0, max(round(162*scale), stamp))
        cols = {1: 150 if width >= 1120 else 105 if width >= 860 else 80,
                3: 56, 4: 92 if width >= 860 else 82, 5: 86,
                6: 92 if width >= 860 else 78, 7: 111 if width >= 860 else 99, 8: 105}
        for index, pixels in cols.items():
            self.table.setColumnWidth(index, round(pixels*scale))
        # A stretched column can collapse to the width of two characters.
        header = self.table.horizontalHeader()
        small = width < 810
        mode = W.QHeaderView.ResizeMode.Interactive if small else W.QHeaderView.ResizeMode.Stretch
        if header.sectionResizeMode(2) != mode:
            header.setSectionResizeMode(2, mode)
        if small:
            self.table.setColumnWidth(2, round(128*scale))
        self.table.verticalHeader().setDefaultSectionSize(round((46 if width >= 880 else 39)*scale))
        self.layout().setSpacing(9 if size.height() < 610 else 12)
        self.path.setMaximumWidth(max(225, size.width()-round(183*scale)))
        self.update_detail()

    def reload(self):
        scope = (self.root, self.category.currentIndex())
        same = scope == self._scope
        previous = self.selected() if same else None
        key_before = self.versions.currentData() if same else None
        if not same:
            with C.QSignalBlocker(self.review_only):
                self.review_only.setChecked(False)
            if self._scope and self.root != self._scope[0]:
                self.analysis_exclusions.clear()
        self._scope = scope
        self.path.setText(str(self.root))
        self.path.setToolTip(escape(str(self.root)))
        self.sync.setVisible(self.category.currentIndex() == 0)
        try:
            self.records = (scan_real(self.root, inspect_sync=sync_blocker) if self.category.currentIndex() == 0
                            else scan(self.root / "演示"))
        except OSError as exc:
            self.records = []
            W.QMessageBox.warning(self, "无法读取数据目录", str(exc))
        self.versions.blockSignals(True)
        self.versions.clear()
        self.versions.addItem("全部材料版本")
        names = {r.version_key: r.version for r in self.records}
        counts = Counter(names.values())
        self.version_titles = {}
        for key, name in names.items():
            title = f"{name}  ·  {key[0]}" if key[0] and name != key[0] else name
            self.versions.addItem(title, key)
            self.version_titles[key] = title if counts[name] > 1 else name
        if key_before is not None:
            # PyQt may use different QVariant conversions for tuples. Match by value.
            if key_before not in names:
                self.versions.addItem(f"{key_before[0] or key_before[1] or '原版本'}  ·  暂无记录", key_before)
            self.versions.setCurrentIndex(next(i for i in range(1, self.versions.count())
                                               if self.versions.itemData(i) == key_before))
        self.versions.blockSignals(False)
        self.apply_filters(previous=previous)

    def apply_filters(self, *_args, previous=None):
        key = self.versions.currentData()
        self.filtered = [r for r in self.records if (key is None or key == r.version_key)
                         and r.matches(self.search.text()) and (not self.review_only.isChecked() or r.needs_review)]
        done = sum(r.state == "已完成" for r in self.filtered)
        stopped = sum(r.state == "已中止" for r in self.filtered)
        review = sum(r.needs_review for r in self.filtered)
        counts = [f"{len(self.filtered)} 批记录", f"{done} 批完成"]
        if stopped:
            counts.append(f"{stopped} 批中止")
        if review:
            counts.append(f"需核对 {review} 批")
        self.summary.setText("    ·    ".join(counts) if self.filtered else "没有匹配记录，请检查筛选条件。")
        self.table.blockSignals(True)
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(0)
        demo = self.category.currentIndex() == 1
        self.table.setColumnHidden(7, demo)
        _fill(self.table, [(r.date, r.subject, self.version_titles[r.version_key], r.batch,
                            flow_label(r.airflow_l_min), r.progress,
                            "需核对" if r.state == "待核对" else r.state,
                            (r.sync_issue or ("符合条件" if r.version_id else "缺版本 ID")) if not demo else "",
                            r.task) for r in self.filtered])
        # A color dot remains legible even when Qt overrides selected text colors.
        dots = {}
        target = 0 if previous is None else -1
        for i, r in enumerate(self.filtered):
            if previous and r.folder == previous.folder and r.version_key == previous.version_key:
                target = i
            color = "#ac5900" if r.needs_review else "#106e57" if r.state == "已完成" else "#60737b"
            if color not in dots:
                dot = G.QPixmap(28, 28)
                dot.fill(C.Qt.GlobalColor.transparent)
                painter = G.QPainter(dot)
                painter.setRenderHint(G.QPainter.RenderHint.Antialiasing)
                painter.setPen(C.Qt.PenStyle.NoPen)
                painter.setBrush(G.QColor(color))
                painter.drawEllipse(2, 2, 24, 24)
                painter.end()
                dots[color] = G.QIcon(dot)
            self.table.item(i, 6).setIcon(dots[color])
            self.table.item(i, 6).setForeground(G.QColor(color))
            self.table.item(i, 6).setToolTip(escape(r.notice or r.state))
            if r.sync_issue or not r.version_id:
                self.table.item(i, 7).setForeground(G.QColor("#9c520c"))
            else:
                self.table.item(i, 7).setToolTip("仅通过本机检查。请在「数据同步」中主动同步并核对结果。")
        if self.filtered and target >= 0:
            self.table.selectRow(target)
        self.table.setUpdatesEnabled(True)
        self.table.blockSignals(False)
        self.export.setEnabled(bool(self.filtered))
        self.update_detail()

    def selected(self):
        i = self.table.currentRow()
        if 0 <= i < len(self.filtered) and self.table.selectionModel().hasSelection():
            return self.filtered[i]

    def update_detail(self):
        r = self.selected()
        self.analyze.setEnabled(bool(r and r.version_id))
        self.analyze.setToolTip("按当前材料版本选择被试并比较四维评分" if self.analyze.isEnabled()
                                else "请先选择一条有材料版本 ID 的记录")
        restyle(self.details, "notice" if r and r.needs_review else "details")
        self.participant_info.setEnabled(bool(r))
        self.materials.setEnabled(bool(r and r.materials))
        self.open_run.setEnabled(bool(r))
        self.review_timing.setVisible(bool(r and r.timing_reviews))
        if not r:
            self.detail.clear()
            self.hint.setText("请选择要查看的记录。" if self.filtered else "可切换目录、材料版本，或清除筛选。")
            return
        parts = [r.subject, r.version]
        if r.version_id:
            parts.append("ID  " + r.version_id)
        if r.materials:
            parts.append(f"{len(r.materials)} 种气味")
        if self.table.isColumnHidden(8) and r.task:
            parts.append(r.task)
        if r.missing_end:
            parts = [r.subject, f"已完成 {r.completed} 个试次", "缺少结束时间", r.version]
        elif r.needs_review:
            parts.append("时序需复核" if r.timing_reviews else "需核对")
        self.detail.setText("   ·   ".join(parts))
        hints = []
        if r.notice:
            hints.append(r.notice.replace("缺少结束时间，等待", "请等待", 1) if r.missing_end else r.notice)
        if r.sync_issue:
            if r.missing_end:
                hints.insert(0, "本批暂时无法同步")
            elif r.version_id:
                hints.append(f"暂时无法同步（{r.sync_issue}）")
        elif r.needs_review and r.version_id and self.category.currentIndex() == 0:
            hints.append("评分符合本机同步条件")
        if r.origin:
            hints.append("来自私有库，编号后的短码区分不同采集来源")
        elif r.folder_id != r.participant:
            hints.append(f"文件夹为 {r.folder_id}，记录内编号为 {r.participant}")
        if r.original_batch:
            hints.append(f"材料版本由主试补录，原始批次为 {r.original_batch}")
        if not r.version_id:
            hints.append("缺少版本 ID，请按当时的材料清单核对" if r.materials else "无法确认材料版本")
        self.hint.setText("。".join(hints) or "版本和气味取自本次记录，修改材料表不会改变这里的内容。")

    def show_timing(self):
        r = self.selected()
        if r and r.timing_reviews:
            show_timing_reviews(self, r.version, [
                (r.subject, "", r.batch, r.date, review) for review in r.timing_reviews])

    def show_participant(self):
        r = self.selected()
        if not r:
            return
        # Only look up the selected run, never another batch or a matching local ID.
        fields = [("被试编号", r.participant), ("气流量", flow_label(r.airflow_l_min))]
        try:
            info = read_participant(r.folder, r.participant)
        except (ValueError, OSError):
            note = "无法读取本次被试信息，请核对本次文件夹中的登记文件。"
        else:
            if info is not None:
                age = f"{info['age']} 岁" if info["age"] is not None else ""
                fields.extend([("姓名", info["name"]), ("年龄", age), ("性别", info["gender"])])
                note = "姓名、年龄和性别只保存在本机，不同步。"
            elif r.origin:
                note = "同步记录不含姓名、年龄和性别。\n请在采集电脑上查看。"
            else:
                note = "本机没有这次实验的姓名、年龄和性别登记。"

        dialog = W.QDialog(self)
        dialog.setWindowTitle("被试信息")
        dialog.setWindowFlag(C.Qt.WindowType.WindowContextHelpButtonHint, False)
        dialog.setMinimumWidth(340)
        layout = W.QVBoxLayout(dialog)
        layout.setContentsMargins(22, 18, 22, 16)
        layout.setSpacing(16)
        form = W.QGridLayout()
        form.setSpacing(12)
        form.setColumnStretch(1, 1)
        for i, (title, text) in enumerate(fields):
            form.addWidget(label(title), i, 0)
            value = _line("section" if i == 0 else "")
            value.setText(text or "未填写")
            if value.fontMetrics().horizontalAdvance(text) > 220:
                value.setToolTip(escape(text))
            form.addWidget(value, i, 1)
        layout.addLayout(form)
        hint = _line("muted")
        hint.setText(note)
        layout.addWidget(hint)
        layout.addLayout(row(None, button("关闭", dialog.accept)))
        dialog.exec()
        dialog.deleteLater()

    def show_analysis(self):
        key = self.versions.currentData()
        current = self.selected()
        if not current or not current.version_id:
            return
        version = key[0] if key else current.version_id
        # The record search chooses an initial version, never silently excludes subjects.
        dialog = RatingAnalysis(self.records, version, self.category.currentIndex() == 1, self.root, self)
        dialog.exec()
        dialog.deleteLater()

    def show_sync(self):
        if self.category.currentIndex() != 0:
            return
        from sync_dialog import SyncDialog
        key = self.versions.currentData()
        record = self.selected()
        dialog = SyncDialog(self.root, self.records, key[0] if key else
                            (record.version_id if record else ""), self)
        dialog.exec()
        version = dialog.changed_version
        dialog.deleteLater()
        if version:
            if self.versions.currentData() and self.versions.currentData()[0] != version:
                self.search.clear()
                self.review_only.setChecked(False)
            self.reload()
            for i in range(1, self.versions.count()):
                if self.versions.itemData(i)[0] == version:
                    self.versions.setCurrentIndex(i)
                    break

    def import_table(self, record, dialog):
        if not confirm(dialog, "导入本机材料列表", f"将从记录导入整张材料表（所有批次）。\n"
                       f"{record.version}   ·   {record.version_id}\n\n"
                       "不会替换现有表或切换当前版本。使用前请重新核对瓶位和鼻端实测延迟。"):
            return
        try:
            data, _ = _snapshot(record.folder)
            profile = (data.get("config") or {}).get("material_profile")
            added = import_record_profile(DEFAULT_CONFIG, profile, record.version_id)
        except (AttributeError, OSError, ValueError, TypeError, RecursionError) as exc:
            W.QMessageBox.warning(dialog, "未导入材料表", str(exc))
            return
        text = "材料表已在本机。" if not added else "已按原版本 ID 导入材料表。"
        editor = getattr(self.parent(), "editor", None)
        if editor and not editor.dirty:
            editor.reload(preserve_selection=True)
            text += "可在「味源盒与分批」选择。"
        else:
            text += "请先保存正在编辑的材料，重新打开程序后选择。"
        W.QMessageBox.information(dialog, "材料列表", text)

    def show_materials(self):
        r = self.selected()
        if not r or not r.materials:
            return
        dialog = W.QDialog(self)
        dialog.setWindowTitle("当时的气味材料")
        dialog.resize(min(self.width(), 770), min(self.height(), 575))
        layout = W.QVBoxLayout(dialog)
        layout.setContentsMargins(20, 18, 20, 16)
        title = _line("section")
        title.setText(f"{r.participant}   ·   {r.batch} 批   ·   {r.version}")
        layout.addWidget(title)
        note = _line("muted")
        source = f"版本 ID   {r.version_id}" if r.version_id else "本次未保存版本 ID"
        if r.original_batch:
            source += f"    ·    主试补录，原批次 {r.original_batch}"
        note.setText(source + "    ·    空缺信息用 — 表示。")
        layout.addWidget(note)
        table = _table(["通道", "瓶号", "材料编号", "材料名称", "浓度"], [80, 80, 114, 0, 135])
        _fill(table, [(ch, bottle, code, name, concentration + unit if concentration else "")
                      for ch, bottle, code, name, concentration, unit in r.materials])
        layout.addWidget(table, 1)
        actions = row(None, button("关闭", dialog.accept))
        if r.origin and r.version_id not in BUILTIN_PROFILES:
            actions.insertWidget(0, button("导入材料表…", lambda: self.import_table(r, dialog)))
        layout.addLayout(actions)
        dialog.exec()

    def open_selected(self):
        r = self.selected()
        if r:
            self.open_folder(r.folder)

    def open_folder(self, folder):
        if not folder.is_dir() or not G.QDesktopServices.openUrl(C.QUrl.fromLocalFile(str(folder))):
            W.QMessageBox.warning(self, "无法打开文件夹", str(folder))

    def save_index(self):
        filename, _ = W.QFileDialog.getSaveFileName(
            self, "另存当前筛选的材料版本清单", str(self.root / (self.category.currentText() + "_材料版本清单.csv")),
            "CSV 表格 (*.csv)", options=W.QFileDialog.Option.DontConfirmOverwrite)
        if not filename:
            return
        try:
            export_index(filename, self.filtered)
        except FileExistsError:
            W.QMessageBox.information(self, "已有同名文件", "请换一个文件名，原文件已保留。")
        except OSError as exc:
            W.QMessageBox.warning(self, "导出失败", str(exc))
