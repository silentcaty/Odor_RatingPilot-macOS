"""Offline summaries of one material version, using the existing Qt installation."""
from __future__ import annotations

from collections import Counter
from html import escape
from pathlib import Path

from qt_compat import C, G, W, MACOS
from operator_zoom import WindowZoom

from editor import Choice, button, row
from rating_stats import DIMENSIONS, export_stats, load_ratings
from records import flow_label
from theme import STYLE, CheckBox, icon, label, restyle, separator
from monitor_ui import face, text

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
        self.setSizePolicy(W.QSizePolicy.Policy.Expanding, W.QSizePolicy.Policy.Expanding)
        self.setMaximumHeight(37)
        self.setStyleSheet("QCheckBox {min-height:20px; padding-left:9px; border:1px solid transparent; border-radius:8px;}"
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
        if not 0 <= index.row() < len(table.rows):
            return
        item = table.rows[index.row()]
        painter.save()
        r = option.rect
        painter.setClipRect(r)
        painter.fillRect(r, G.QColor("#f7fafb" if index.row() % 2 else "#ffffff"))
        painter.setRenderHint(G.QPainter.RenderHint.Antialiasing)
        y = r.center().y()
        scale = table.plot_scale
        font = max(11, round(15*scale))
        second = max(11, round(12*scale))
        pad = round(10*scale)
        if detail and col != 2:
            align = CENTER if col else C.Qt.AlignmentFlag.AlignLeft
            text(painter, r.x()+pad, r.y(), r.width()-2*pad, r.height(), str(index.data()),
                 COLORS[table.dimension] if col == 3 else "#20353e", font, col == 3, align)
            painter.restore()
            return
        if col == 0:
            if table.compact:
                # In the one-line layout the column headers identify each axis.
                # Reserve space for concentration even when the label is long.
                space = r.width()-2*pad
                dose = item.concentration
                if dose:
                    w = min(space//2, G.QFontMetrics(face(second)).horizontalAdvance(dose)+3)
                    text(painter, r.right()-pad-w, r.y(), w, r.height(), dose, "#516871",
                         second, False, C.Qt.AlignmentFlag.AlignRight)
                    space -= w+6
                text(painter, r.x()+pad, r.y(), space, r.height(), item.name, "#20353e", font, True)
            else:
                top = round(22*scale)
                text(painter, r.x()+pad, y-top, r.width()-2*pad, top, item.name, "#20353e", font, True)
                note = f"{item.concentration} · {item.n} 人" if item.concentration else f"{item.n} 人"
                text(painter, r.x()+pad, y+round(4*scale), r.width()-2*pad,
                     round(19*scale), note, "#516871", second)
            painter.restore()
            return
        if col == 1:
            text(painter, r.x(), r.y(), r.width(), r.height(), str(item.n), "#516871", second, False, CENTER)
            painter.restore()
            return
        dim = table.dimension if detail else col-2
        mean = item.means[dim]
        color = G.QColor(COLORS[dim])
        x0, x1 = r.left()+pad, r.right()-pad
        if not detail:
            right = C.Qt.AlignmentFlag.AlignRight
            w = G.QFontMetrics(face(font, True)).horizontalAdvance("7.00")+4
            if table.compact:
                text(painter, x1-w, r.y(), w, r.height(), value_text(mean), COLORS[dim], font, True, right)
                x1 -= w+pad
                if x1-x0 < 24:
                    painter.restore()
                    return
            else:
                top = round(22*scale)
                text(painter, x0, y-top, x1-x0-w, top, DIMENSIONS[dim], "#516871", second)
                text(painter, x1-w, y-top, w, top, value_text(mean), COLORS[dim], font, True, right)
                y += round(13*scale)
                x0, x1 = x0+5, x1-5

        def x(value):
            return x0+(x1-x0)*(value-1)/6

        thin = detail or table.compact
        painter.setPen(G.QPen(G.QColor("#dce6e9"), (2 if thin else 4)*scale,
                              C.Qt.PenStyle.SolidLine, C.Qt.PenCapStyle.RoundCap))
        painter.drawLine(x0, y, x1, y)
        for tick in (range(1, 8) if detail else (4,)):
            painter.setPen(G.QPen(G.QColor("#95aab3" if tick == 4 else "#dce2eb"), 1))
            h = max(2, round((6 if tick == 4 else 3)*scale))
            painter.drawLine(round(x(tick)), y-h, round(x(tick)), y+h)
        if detail:
            # Stack equal scores inside this row, keeping their x positions.
            ink = G.QColor(color)
            ink.setAlpha(120)
            painter.setPen(C.Qt.PenStyle.NoPen)
            painter.setBrush(ink)
            radius = 3*scale
            for score, count in Counter(item.points[dim]).items():
                span = min(22*scale, r.height()-2*radius-4)
                step = min(5*scale, span/max(1, count-1))
                for i in range(count):
                    painter.drawEllipse(C.QPointF(x(score), y+step*(i-(count-1)/2)), radius, radius)
        painter.setPen(G.QPen(G.QColor("white"), 1.5))
        painter.setBrush(color)
        radius = (4.6 if table.compact else 6)*scale
        painter.drawEllipse(C.QPointF(x(mean), y), radius, radius)
        painter.restore()


class RatingTable(W.QTableWidget):
    scale_shown = C.pyqtSignal(int)

    def __init__(self):
        super().__init__(0, 6)
        self.rows, self.dimension = [], -1
        self._arranging = self.compact = False
        # Export creates a separate table which always uses the full layout.
        self.requested_percent = 100
        self.plot_scale = 1.0
        self.setItemDelegate(RatingCells(self))
        self.setShowGrid(False)
        self.verticalHeader().hide()
        self.verticalHeader().setMinimumSectionSize(18)
        self.setVerticalScrollMode(W.QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setEditTriggers(W.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionMode(W.QAbstractItemView.SelectionMode.NoSelection)
        self.setAlternatingRowColors(True)
        self.setWordWrap(False)
        self.setHorizontalScrollMode(W.QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setStyleSheet("QTableWidget::item {padding: 0 6px;} QTableWidget {alternate-background-color:#f7f9fc;}"
                           "QHeaderView::section {padding:2px 4px;}")
        self.horizontalHeader().setMinimumSectionSize(32)

    def populate(self, rows, dimension):
        self.setUpdatesEnabled(False)
        self.dimension, self.rows = dimension, rows
        self.clearContents()
        self.setRowCount(len(rows))
        headings = list(DIMENSIONS) if dimension < 0 else [DIMENSIONS[dimension]+"分布", "均值", "标准差", "中位数"]
        self.setHorizontalHeaderLabels(["气味与浓度", "人数", *headings])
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
        self.arrange()
        self.setUpdatesEnabled(True)

    def set_zoom(self, percent):
        """None fits the current material list to the live viewport."""
        self.requested_percent = percent
        self.arrange()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange()

    def arrange(self):
        if self._arranging:
            return
        self._arranging = True
        try:
            detail = self.dimension >= 0
            normal = 43 if detail else 78
            size = self.requested_percent
            available = self.height()-2*self.frameWidth()
            count = len(self.rows)
            if size is None and count:
                row = min(normal, available//count)
            else:
                row = round(normal*(size or 100)/100)
            # Decide before accounting for the header, so it won't flicker
            # when a resize crosses the single-line threshold.
            self.compact = not detail and (row < 55 or (size is None and self.width() < 550))
            headed = detail or self.compact
            if size is None and count and headed:
                row = min(normal, (available-28)//count)
            # Keep the text legible and allow scrolling for very large sets.
            row = max(18, row)
            percent = round(row*100/normal) if size is None else size
            # At small sizes compress whitespace first, then the labels.
            if self.compact or detail:
                self.plot_scale = min(1, max(.80, row/28))
            else:
                self.plot_scale = .94
            self.plot_scale = max(self.plot_scale, percent/100)
            header = self.horizontalHeader()
            header.setFixedHeight(28 if size is None else max(25, round(34*self.plot_scale)))
            header.setVisible(headed)
            self.setColumnHidden(1, not headed)
            self.verticalHeader().setDefaultSectionSize(row)
            self.fit_columns()
            self.viewport().update()
            self.scale_shown.emit(percent)
        finally:
            self._arranging = False

    def fit_columns(self):
        width = self.viewport().width()
        scale = self.plot_scale
        people = round(55*scale)
        if self.dimension < 0:
            if self.compact:
                # Keep the figures readable even when narrow cells can't fit a scale.
                name = min(300, max(188, round(width*.28)))
                minimum = round(64*scale)
            else:
                name = min(300, max(round(110*scale), round(width*.213)))
                minimum = round(105*scale)
            remaining = width-name-(people if self.compact else 0)
            size = max(minimum, remaining//4)
            widths = [size]*3 + [max(size, remaining-3*size)]
        else:
            name = min(320, max(210, round(145*scale), round(width*.28)))
            scores = [max(60, round(v*scale)) for v in (64, 74, 74)]
            available = width-people-sum(scores)
            minimum = round(114*scale)
            if self.requested_percent is None:
                # Avoid a horizontal scrollbar taking height from the last row.
                minimum = 80
                name = min(name, max(140, available-minimum))
            widths = [max(minimum, available-name), *scores]
        for i, size in enumerate((name, people, *widths)):
            if not self.isColumnHidden(i) and self.columnWidth(i) != size:
                self.setColumnWidth(i, size)


class RatingAnalysis(W.QDialog):
    def __init__(self, records, version_id, simulated, root, parent=None):
        super().__init__(parent)
        # The parent data browser may have been enlarged independently.
        self.setStyleSheet(STYLE)
        self.setWindowFlag(C.Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setWindowFlag(C.Qt.WindowType.WindowMaximizeButtonHint, True)
        screen = (parent.screen() if parent and hasattr(parent, "screen") else W.QApplication.primaryScreen())
        area = screen.availableGeometry()
        self.resize(min(1210, area.width()-42), min(850, area.height()-56))
        self.records, self.simulated, self.root = records, simulated, Path(root)
        self.kind = "演示" if simulated else "真实实验"
        self.setWindowTitle(f"四维评分分析  ·  {self.kind}")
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
        self._kind = label(self.kind)
        layout.addLayout(row(label("四维评分", "title"), self._kind, None, self.make_zoom_bar(),
                             self.image, self.export))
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
        self._reminder = reminder
        self._right = right = W.QVBoxLayout()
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
        right.addWidget(self.summary)
        heading = row(switcher, self.order)
        heading.setStretch(0, 1)
        right.addLayout(heading)
        self.table = RatingTable()
        self.table.scale_shown.connect(self.show_scale)
        self.table.set_zoom(None)
        right.addWidget(self.table, 1)
        self.empty = label("暂无评分")
        self.empty.setAlignment(CENTER)
        self.empty.setWordWrap(True)
        right.addWidget(self.empty, 1)
        self.legend = label("", "minor")
        self.legend.setWordWrap(True)
        right.addWidget(self.legend)
        self._body = body = row(left, separator(vertical=True), right)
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
        self.adjust_layout()
        self.version_changed()

    def make_zoom_bar(self):
        cluster = W.QFrame()
        cluster.setObjectName("scaleBar")
        cluster.setStyleSheet("""
            QFrame#scaleBar {background:#f1f6f7; border:1px solid #d5e4e8; border-radius:8px;}
            QFrame#scaleBar QPushButton {padding:2px 6px; min-height:21px; color:#26525d;
                background:transparent; border:1px solid transparent; border-radius:5px;}
            QFrame#scaleBar QPushButton:hover {background:white; color:#056e85;}
            QFrame#scaleBar QPushButton:focus {border-color:#07768e;}
            QFrame#scaleBar QPushButton:disabled {color:#93a5aa;}
            QFrame#scaleBar QPushButton:checked {color:#04647a; background:#d4eff5;}
        """)
        bar = W.QHBoxLayout(cluster)
        bar.setContentsMargins(3, 2, 3, 2)
        bar.setSpacing(1)
        self.zoom = WindowZoom(self, minimum=23, maximum=150)
        self.zoom.changed.connect(self.apply_zoom)
        self.smaller = button("−", lambda: self.zoom.step(-1))
        self.scale_label = button("100%", lambda: self.zoom.set_percent(100))
        self.larger = button("+", lambda: self.zoom.step(1))
        self.fit = button("适合窗口", None)
        self.fit.setCheckable(True)
        self.fit.setChecked(True)
        self.fit.clicked.connect(self.fit_to_window)
        mod = "⌘" if MACOS else "Ctrl"
        for widget, hint in ((self.smaller, f"缩小  {mod} −"), (self.scale_label, f"恢复 100%  {mod} 0"),
                             (self.larger, f"放大  {mod} +"), (self.fit, "随窗口调整行高，尽量显示全部气味")):
            widget.setToolTip(hint)
            widget.setAccessibleName(hint)
            bar.addWidget(widget)
        self.scale_label.setMinimumWidth(54)
        for btn in (self.larger, self.smaller):
            btn.setMinimumWidth(26)
        return cluster

    def fit_to_window(self):
        self.fit.setChecked(True)
        self.table.set_zoom(None)

    def apply_zoom(self, percent):
        # The controls stay put while the chart below them grows or shrinks.
        self.fit.setChecked(False)
        self.table.set_zoom(percent)

    def show_scale(self, percent):
        self.zoom.percent = percent
        self.scale_label.setText(f"{percent}%")
        self.smaller.setEnabled(percent > self.zoom.minimum)
        self.larger.setEnabled(percent < self.zoom.maximum)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.adjust_layout()

    def adjust_layout(self):
        narrow = self.width() < 940
        short = self.height() < 715
        tiny = self.height() < 585
        margin = 10 if narrow else 20
        gap = 4 if tiny else 6 if short else 10
        self.layout().setContentsMargins(margin, gap+1, margin, gap+1)
        self.layout().setSpacing(gap)
        self._body.setSpacing(9 if narrow else 16)
        self._right.setSpacing(gap)
        self.people.setFixedWidth(156 if narrow else 180)
        self._reminder.setMaximumWidth(self.people.width())
        self._reminder.setVisible(not short)
        self.summary.setVisible(not tiny)
        self.legend.setVisible(not short)
        self.order.setMinimumWidth(154 if narrow else 170)
        self.tasks.setMinimumWidth(156 if narrow else 172)
        self.airflow.setMinimumWidth(148 if narrow else 160)
        self._kind.setVisible(self.width() >= 835)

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
        stack.setSpacing(2)
        self.checks.clear()
        for subject in self.data.participants:
            check = SubjectCheck(subject)
            check.setChecked(self.data.identities[subject] not in self._excluded)
            check.toggled.connect(self.refresh)
            stack.addWidget(check, 1)
            self.checks[subject] = check
        stack.addStretch()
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
        self.zoom.minimum = 23 if self.dimension < 0 else 42
        if not self.fit.isChecked() and self.zoom.percent < self.zoom.minimum:
            self.zoom.set_percent(self.zoom.minimum)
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
        self.table.setToolTip(self.summary.text() + "\n" + self.legend.text())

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
        header = 0 if self.dimension < 0 else chart.horizontalHeader().height()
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
