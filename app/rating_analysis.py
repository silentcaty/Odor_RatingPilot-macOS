"""Offline summaries of one material version, using the existing Qt installation."""
from __future__ import annotations

from collections import Counter
from html import escape
from pathlib import Path

from qt_compat import C, G, W

from editor import Choice, button, row
from rating_stats import DIMENSIONS, export_stats, load_ratings
from records import flow_label
from theme import CheckBox, icon, label, restyle, separator
from monitor_ui import text

COLORS = ("#06768E", "#A63E6C", "#A9510B", "#177266")
CENTER = C.Qt.AlignmentFlag.AlignCenter


def value_text(value):
    return "—" if value is None else f"{value:.2f}"


class SubjectCheck(CheckBox):
    """The entire labelled row is a check target, also controllable by keyboard."""
    def __init__(self, subject):
        super().__init__()
        self.subject = subject
        self.setToolTip(escape(subject))
        self.setAccessibleName(subject)
        self.setSizePolicy(W.QSizePolicy.Policy.Expanding, W.QSizePolicy.Policy.Fixed)
        self.setStyleSheet("QCheckBox {min-height:35px; padding-left:9px; border:1px solid transparent; border-radius:8px;}"
                           "QCheckBox:checked {background:#e7f6f9;}"
                           "QCheckBox:hover {border:1px solid #b8dfe7;}"
                           "QCheckBox:focus {border:1px solid #46a1b6;}")

    def hitButton(self, position):
        return self.rect().contains(position)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = G.QPainter(self)
        color = "#006880" if self.isChecked() else "#62737b"
        status = "已纳入" if self.isChecked() else "已排除"
        text(p, 34, 0, self.width()-86, self.height(), self.subject, color)
        text(p, self.width()-48, 0, 40, self.height(), status, color, 12, False, CENTER)


class RatingCells(W.QStyledItemDelegate):
    """All plots use identical fixed 1–7 axes. The detailed view shows individual means."""
    def paint(self, painter, option, index):
        table = self.parent()
        col = index.column()
        detail = table.dimension >= 0
        if detail and col != 2:
            return super().paint(painter, option, index)
        if not 0 <= index.row() < len(table.rows):
            return
        item = table.rows[index.row()]
        painter.save()
        r = option.rect
        painter.setClipRect(r)
        painter.fillRect(r, G.QColor("#f7fafb" if index.row() % 2 else "#ffffff"))
        painter.setRenderHint(G.QPainter.RenderHint.Antialiasing)
        y = r.center().y()
        if col == 0:
            text(painter, r.x()+12, y-22, r.width()-18, 22, item.name, "#20353e", 15, True)
            note = f"{item.concentration} · {item.n} 人" if item.concentration else f"{item.n} 人"
            text(painter, r.x()+12, y+4, r.width()-18, 19, note, "#516871", 12)
            painter.restore()
            return
        dim = table.dimension if detail else col - 2
        mean = item.means[dim]
        color = G.QColor(COLORS[dim])
        x0, x1 = r.left()+10, r.right()-10

        def x(value):
            return x0+(x1-x0)*(value-1)/6

        if not detail:
            text(painter, x0, y-22, x1-x0-39, 22, DIMENSIONS[dim], "#516871", 12)
            text(painter, x1-43, y-22, 44, 22, value_text(mean), COLORS[dim], 15, True,
                 C.Qt.AlignmentFlag.AlignRight)
            y += 13
            x0, x1 = x0+5, x1-5
        painter.setPen(G.QPen(G.QColor("#dce6e9"), 2 if detail else 4,
                              C.Qt.PenStyle.SolidLine, C.Qt.PenCapStyle.RoundCap))
        painter.drawLine(x0, y, x1, y)
        for tick in (range(1, 8) if detail else (4,)):
            painter.setPen(G.QPen(G.QColor("#95aab3" if tick == 4 else "#dce2eb"), 1))
            h = 6 if tick == 4 else 3
            painter.drawLine(round(x(tick)), y-h, round(x(tick)), y+h)
        if detail:
            # Stack equal scores vertically, without shifting their horizontal values.
            ink = G.QColor(color)
            ink.setAlpha(120)
            painter.setPen(C.Qt.PenStyle.NoPen)
            painter.setBrush(ink)
            for score, count in Counter(item.points[dim]).items():
                step = min(5, 22/max(1, count-1))
                for i in range(count):
                    painter.drawEllipse(C.QPointF(x(score), y+step*(i-(count-1)/2)), 3, 3)
        painter.setPen(G.QPen(G.QColor("white"), 1.5))
        painter.setBrush(color)
        painter.drawEllipse(C.QPointF(x(mean), y), 6, 6)
        painter.restore()


class RatingTable(W.QTableWidget):
    def __init__(self):
        super().__init__(0, 6)
        self.rows, self.dimension = [], -1
        self.setItemDelegate(RatingCells(self))
        self.setShowGrid(False)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(39)
        self.setEditTriggers(W.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionMode(W.QAbstractItemView.SelectionMode.NoSelection)
        self.setAlternatingRowColors(True)
        self.setWordWrap(False)
        self.setHorizontalScrollMode(W.QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setStyleSheet("QTableWidget::item {padding: 0 6px;} QTableWidget {alternate-background-color:#f7f9fc;}")
        self.horizontalHeader().setMinimumSectionSize(42)

    def populate(self, rows, dimension):
        self.setUpdatesEnabled(False)
        self.dimension, self.rows = dimension, rows
        self.clearContents()
        self.setRowCount(len(rows))
        self.horizontalHeader().setVisible(dimension >= 0)
        self.setColumnHidden(1, dimension < 0)
        self.verticalHeader().setDefaultSectionSize(78 if dimension < 0 else 43)
        headings = list(DIMENSIONS) if dimension < 0 else [DIMENSIONS[dimension]+"分布", "均值", "标准差", "中位数"]
        self.setHorizontalHeaderLabels(["气味材料", "人数", *headings])
        for i in range(2, 6):
            self.horizontalHeaderItem(i).setForeground(G.QColor(COLORS[i-2 if dimension < 0 else dimension]))
        for i, item in enumerate(rows):
            number = f"{item.number:02d}" if isinstance(item.number, int) else item.number
            title = f"{number}   {item.name}" + (f"  {item.concentration}" if item.concentration else "")
            if dimension < 0:
                values = list(map(value_text, item.means))
            else:
                values = ["", value_text(item.means[dimension]), value_text(item.stdevs[dimension]),
                          value_text(item.medians[dimension])]
            tip = [f"{title} · {item.batch} 批 · {item.n} 人 · {item.trials} 个试次"]
            for j, name in enumerate(DIMENSIONS):
                tip.append(f"{name}   均值 {item.means[j]:.2f}    标准差 {value_text(item.stdevs[j])}    中位数 {item.medians[j]:.2f}")
            for col, text in enumerate((title, str(item.n), *values)):
                cell = W.QTableWidgetItem(text)
                cell.setToolTip(escape("\n".join(tip)))
                if col:
                    cell.setTextAlignment(CENTER)
                self.setItem(i, col, cell)
        self.fit_columns()
        self.setUpdatesEnabled(True)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_columns()

    def fit_columns(self):
        width = self.viewport().width()
        if self.dimension < 0:
            name = min(300, max(110, round(width*.213)))
            remaining = width-name
            size = max(102, remaining//4)
            widths = [size]*3 + [max(size, remaining-3*size)]
        else:
            name = min(320, max(148, round(width*.28)))
            remaining = width-name-55
            widths = [max(120, remaining-212), 64, 74, 74]
        for i, size in enumerate((name, 55, *widths)):
            self.setColumnWidth(i, size)


class RatingAnalysis(W.QDialog):
    def __init__(self, records, version_id, simulated, root, parent=None):
        super().__init__(parent)
        self.setWindowTitle("四维评分分析")
        self.setWindowFlag(C.Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setWindowFlag(C.Qt.WindowType.WindowMaximizeButtonHint, True)
        screen = (parent.screen() if parent and hasattr(parent, "screen") else W.QApplication.primaryScreen())
        area = screen.availableGeometry()
        self.resize(min(1210, area.width()-42), min(850, area.height()-56))
        self.records, self.simulated, self.root = records, simulated, Path(root)
        self.kind = "演示" if simulated else "真实实验"
        self.checks = {}
        self._cache = {}
        # Scope exclusions to this browser, data root/category and immutable
        # version ID. Never key them by display names or shortened site codes.
        self.exclusions = getattr(parent, "analysis_exclusions", {})
        self.selected = []
        self.dimension = -1
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 14)
        layout.setSpacing(12)
        self.image = button("保存图表…", self.save_image)
        self.export = button("导出统计…", self.save_csv, "primary")
        self.export.setIcon(icon("stats", "#ffffff"))
        layout.addLayout(row(label("四维评分", "title"), label(self.kind), None, self.image, self.export))
        self.versions = Choice()
        self.versions.setSizeAdjustPolicy(W.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.versions.setMinimumWidth(140)
        names = {}
        for r in records:
            if r.version_id and r.simulated == simulated:
                names.setdefault(r.version_id, r.version)
        for key, name in names.items():
            self.versions.addItem(name if name == key else f"{name}   ·   {key}", key)
        self.versions.setCurrentIndex(max(0, self.versions.findData(version_id)))
        self.tasks = Choice()
        self.tasks.addItems(["全部评分任务", "四维评分", "评分与记忆"])
        self.tasks.setMinimumWidth(172)
        self.airflow = Choice()
        self.airflow.setAccessibleName("气流量筛选")
        self.airflow.setMinimumWidth(160)
        filters = row(label("材料版本"), self.versions, self.tasks, self.airflow)
        filters.setStretch(1, 1)
        layout.addLayout(filters)

        layout.addWidget(separator())
        left = W.QVBoxLayout()
        left.setSpacing(6)
        self.count = label("", "muted")
        left.addLayout(row(label("被试", "formTitle"), None, self.count))
        select = button("全选", lambda: self.select_all(True), "quiet")
        clear = button("清空", lambda: self.select_all(False), "quiet")
        select.setToolTip("纳入当前名单内的所有被试，其他筛选条件下的选择保持不变")
        clear.setToolTip("排除当前名单内的所有被试，其他筛选条件下的选择保持不变")
        left.addLayout(row(select, clear, None))
        self.people = W.QScrollArea()
        self.people.setWidgetResizable(True)
        self.people.setFixedWidth(180)
        self.people.setFrameShape(W.QFrame.Shape.NoFrame)
        self.people.setHorizontalScrollBarPolicy(C.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        left.addWidget(self.people, 1)
        reminder = label("切换气流量或评分任务后，\n仍保留本版本的排除选择。", "minor")
        reminder.setWordWrap(True)
        reminder.setMaximumWidth(180)
        left.addWidget(reminder)
        right = W.QVBoxLayout()
        self.summary = label("", "formTitle")
        self.summary.setWordWrap(True)
        switcher = W.QFrame()
        switcher.setObjectName("switcher")
        options = W.QHBoxLayout(switcher)
        options.setContentsMargins(3, 3, 3, 3)
        options.setSpacing(1)
        self.views = W.QButtonGroup(self)
        for i, text in enumerate(("总览", *DIMENSIONS)):
            opt = button(text, None, "segment")
            opt.setCheckable(True)
            opt.setChecked(i == 0)
            opt.clicked.connect(lambda _, dim=i-1: self.choose_dimension(dim))
            self.views.addButton(opt, i)
            options.addWidget(opt)
        self.order = Choice()
        self.order.addItems(["材料顺序", *(d+"从高到低" for d in DIMENSIONS)])
        self.order.setMinimumWidth(158)
        self.order.setAccessibleName("图表排序")
        heading = row(self.summary, self.order)
        heading.setStretch(0, 1)
        right.addLayout(heading)
        right.addWidget(switcher)
        self.table = RatingTable()
        right.addWidget(self.table, 1)
        self.empty = label("暂无评分")
        self.empty.setAlignment(CENTER)
        self.empty.setWordWrap(True)
        right.addWidget(self.empty, 1)
        self.legend = label("", "minor")
        self.legend.setWordWrap(True)
        right.addWidget(self.legend)
        body = row(left, separator(vertical=True), right)
        body.setStretch(2, 1)
        body.setSpacing(16)
        layout.addLayout(body, 1)
        self.note = label("", "attention")
        self.note.setWordWrap(True)
        layout.addWidget(separator())
        self.inspect = button("查看明细", self.show_review, "quiet")
        footer = row(self.note, self.inspect)
        footer.setStretch(0, 1)
        layout.addLayout(footer)
        for b in self.findChildren(W.QPushButton):
            b.setAutoDefault(False)
        self.versions.currentIndexChanged.connect(self.version_changed)
        self.tasks.currentIndexChanged.connect(self.load)
        self.airflow.currentIndexChanged.connect(self.load)
        self.order.currentIndexChanged.connect(self.refresh)
        self.version_changed()

    def version_changed(self):
        values = {r.airflow_l_min for r in self.records if r.version_id == self.versions.currentData()
                  and r.simulated == self.simulated}
        self.airflow.blockSignals(True)
        self.airflow.clear()
        self.airflow.addItem("全部气流量", "all")
        for value in sorted(values, key=lambda v: (v is None, v)):
            self.airflow.addItem(flow_label(value) if value is not None else "未记录气流量", value)
        self.airflow.blockSignals(False)
        self.load()

    def load(self):
        task = self.tasks.currentText() if self.tasks.currentIndex() else None
        version = self.versions.currentData() or ""
        self.versions.setToolTip(escape(self.versions.currentText()))
        self.data = load_ratings(self.records, version, simulated=self.simulated, task=task,
                                 airflow=self.airflow.currentData(), cache=self._cache)
        self._excluded = self.exclusions.setdefault((self.simulated, version), set())
        people = W.QWidget()
        stack = W.QVBoxLayout(people)
        stack.setContentsMargins(0, 0, 2, 2)
        stack.setSpacing(3)
        self.checks.clear()
        for subject in self.data.participants:
            check = SubjectCheck(subject)
            check.setChecked(self.data.identities[subject] not in self._excluded)
            check.toggled.connect(self.refresh)
            stack.addWidget(check)
            self.checks[subject] = check
        stack.addStretch(1)
        self.people.setWidget(people)
        self.refresh()

    def review_summary(self):
        warnings = self.data.warnings_by_subject
        included = sum(warnings.get(s, 0) for s in self.selected)
        skipped = self.data.timing_warnings - included
        notes = []
        for count, description in ((self.data.partial_runs, "批仅计已完成试次"),
                                   (self.data.skipped_runs, "批无有效评分或重复"),
                                   (self.data.skipped_trials, "个试次未纳入")):
            if count:
                notes.append(f"{count} {description}")
        text = (f"已选数据有 {included} 个试次需复核时序。" if included else
                "已选数据暂无时序提醒。" if self.selected else "当前未纳入被试。")
        if skipped:
            text += f"另有 {skipped} 个需复核的试次来自已排除的被试。"
        if notes:
            text += "  当前筛选中，" + "、".join(notes) + "。"
        self.note.setText(text)
        restyle(self.note, "attention" if included else "muted")
        self.inspect.setVisible(bool(warnings))
        self._warning_details = [
            f"{s}    {'已纳入' if s in self.selected else '已排除'}    {warnings[s]} 个试次"
            for s in self.data.participants if s in warnings]

    def show_review(self):
        dialog = W.QDialog(self)
        dialog.setWindowTitle("时序复核")
        dialog.setWindowFlag(C.Qt.WindowType.WindowContextHelpButtonHint, False)
        content = W.QVBoxLayout(dialog)
        content.setContentsMargins(18, 15, 18, 15)
        content.addWidget(label("当前筛选中有时序提醒的被试", "formTitle"))
        entries = W.QPlainTextEdit(dialog)
        entries.setReadOnly(True)
        entries.setPlainText("\n".join(self._warning_details))
        content.addWidget(entries)
        detail = label("可在数据目录搜索编号，查看对应试次。时序提醒不会自动排除评分。")
        detail.setWordWrap(True)
        content.addWidget(detail)
        content.addLayout(row(None, button("关闭", dialog.accept)))
        dialog.resize(470, 330)
        dialog.exec()
        dialog.deleteLater()

    def select_all(self, enabled):
        for check in self.checks.values():
            with C.QSignalBlocker(check):
                check.setChecked(enabled)
        self.refresh()

    def choose_dimension(self, dim):
        self.dimension = dim
        self.refresh()

    def refresh(self):
        self.selected = [name for name, check in self.checks.items() if check.isChecked()]
        for name, check in self.checks.items():
            identity = self.data.identities[name]
            if check.isChecked():
                self._excluded.discard(identity)
            else:
                self._excluded.add(identity)
        self.count.setText(f"已选 {len(self.selected)} / {len(self.checks)}")
        self.review_summary()
        rows = self.data.summarize(self.selected)
        order = self.order.currentIndex()-1
        if order >= 0:
            rows.sort(key=lambda r: -r.means[order])
        self.table.populate(rows, self.dimension)
        self.summary.setText(f"{len(rows)} 种气味    ·    {sum(r.trials for r in rows)} 个有效试次")
        self.table.setVisible(bool(rows))
        self.empty.setVisible(not rows)
        self.empty.setText("勾选左侧被试查看评分。" if self.checks else
                           "当前筛选条件下没有已完成并确认的四维评分。")
        self.export.setEnabled(bool(rows))
        self.image.setEnabled(bool(rows))
        legend = ("每列从左到右为 1–7 分，彩色圆点为均值。选上方维度查看分布。"
                  if self.dimension < 0 else
                  "从左到右为 1–7 分，中线为 4 分。浅色点为个人均值，实心点为组均值。仅 1 人时不计算标准差。")
        self.legend.setText(legend + "\n同一被试对同一材料的多次评分先取平均，每人权重相同。")

    def save_csv(self):
        self.save("统计", "csv", lambda path: export_stats(path, self.data, self.selected))

    def save_image(self):
        self.save("图表", "png", self.render_chart)

    def save(self, title, suffix, write):
        flow = "_" + self.airflow.currentText().replace(" L/min", "Lmin") if self.airflow.currentIndex() > 0 else ""
        suggested = self.root / f"{self.kind}_{self.data.version_id}{flow}_评分{title}.{suffix}"
        name, _ = W.QFileDialog.getSaveFileName(self, "保存评分" + title, str(suggested),
                                                f"{suffix.upper()} (*.{suffix})",
                                                options=W.QFileDialog.Option.DontConfirmOverwrite)
        if not name:
            return
        try:
            write(Path(name))
        except FileExistsError:
            W.QMessageBox.information(self, "已有同名文件", "请换一个文件名，原文件已保留。")
        except (OSError, ValueError) as exc:
            W.QMessageBox.warning(self, "导出失败", str(exc))

    def render_chart(self, path):
        # Render all rows, including those scrolled off the operator's screen.
        chart = RatingTable()
        chart.setVerticalScrollBarPolicy(C.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        chart.setHorizontalScrollBarPolicy(C.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        chart.setAttribute(C.Qt.WidgetAttribute.WA_DontShowOnScreen)
        chart.resize(1150, 240)
        chart.populate(self.table.rows, self.dimension)
        chart.ensurePolished()
        header = 0 if self.dimension < 0 else chart.horizontalHeader().sizeHint().height()
        chart.resize(1150, header+chart.verticalHeader().length()+6)
        chart.show()
        chart.fit_columns()
        width, height = chart.width()+52, chart.height()+161
        # Leave room for the PNG encoder when exporting very long material lists.
        scale = 2 if height <= 7000 else 1
        if height > 28000:
            chart.close()
            raise ValueError("材料太多，单张图片无法完整显示，请改用导出统计。")
        image = G.QImage(width*scale, height*scale, G.QImage.Format.Format_RGB32)
        if image.isNull():
            chart.close()
            raise ValueError("图表过大，请改用导出统计。")
        image.fill(G.QColor("white"))
        painter = G.QPainter(image)
        try:
            painter.scale(scale, scale)
            font = self.font()
            font.setPixelSize(22)
            font.setBold(True)
            painter.setFont(font)
            title = self.data.version_name or self.data.version_id
            view = "四维评分" if self.dimension < 0 else DIMENSIONS[self.dimension]
            painter.drawText(26, 37, painter.fontMetrics().elidedText(
                f"{view}    ·    {self.airflow.currentText()}    ·    {title}", C.Qt.TextElideMode.ElideRight, 1140))
            font.setBold(False)
            font.setPixelSize(14)
            painter.setFont(font)
            painter.setPen(G.QColor("#555962"))
            painter.drawText(26, 66, f"{self.kind}    ·    {self.data.version_id}    ·    {self.tasks.currentText()}"
                                     f"    ·    {len(self.selected)} 人    ·    {self.summary.text()}")
            chart.render(painter, C.QPoint(26, 82))
            caption = self.legend.text().replace("选上方维度查看分布。", "")
            painter.drawText(C.QRect(26, chart.height()+94, 1150, 59), C.Qt.AlignmentFlag.AlignLeft, caption)
        finally:
            painter.end()
            chart.close()
        buf = C.QBuffer()
        buf.open(C.QIODevice.OpenModeFlag.WriteOnly)
        if not image.save(buf, "PNG"):
            raise ValueError("未能生成 PNG 图片。")
        with path.open("xb") as stream:
            stream.write(bytes(buf.data()))
