"""Read-only respiratory scope. All navigation is local to this window."""
from __future__ import annotations

from bisect import bisect_right
import math
import re

from qt_compat import C, G, W, event_point

from monitor_ui import (Monitor, INK, MUTED, PAPER, LINE, BLUE, RED, AMBER, TEAL,
                        TRACES, NEUTRAL, AIR, ODOR, WHITE, GREEN, YELLOW, RATING, FAIL,
                        phase_tone, text, dot, badge, face, rounded, icon)
from signal_math import GAP_S, MEAN_RADIUS_S, auto_limits, breathing_trace, compact, received_rate, ticks

WINDOWS = (2, 5, 10, 15, 20, 30, 45, 60, 90, 120)
PHASE_LABELS = {
    "rating_guide": ("评分说明", "说明"), "practice_intro": ("练习预览", "预览"),
    "practice_white": ("练习 · 白十字", "练习白", "白"),
    "practice_yellow": ("练习 · 黄十字", "练习黄", "黄"),
    "practice_green": ("练习 · 绿十字", "练习绿", "绿"),
    "practice_ratings": ("练习评分", "练习"), "practice_done": ("练习完成", "完成"),
    "instructions": ("任务说明", "说明"), "white": ("白十字", "白"),
    "yellow": ("黄十字", "黄"), "green": ("绿十字", "绿"),
    "odor_ratings": ("气味评分", "评分"), "question_gap": ("题间注视", "注视"),
    "inter_odor_wait": ("试次间等待", "等待"), "memory_instructions": ("记忆说明", "说明"),
    "memory_kind": ("记忆类型", "类型"), "memory_detail": ("记忆评价", "评价"),
    "memory_pleasantness": ("记忆愉悦度", "愉悦"), "memory_vividness": ("记忆生动性", "生动"),
    "memory_reexperiencing": ("重新体验", "体验"), "memory_emotional_intensity": ("情绪强度", "强度"),
    "rest": ("休息",), "end": ("完成",)
}
CENTER = C.Qt.AlignmentFlag.AlignCenter
RIGHT = C.Qt.AlignmentFlag.AlignRight


def number(value, limits):
    """Keep changes visible even on a narrow range around a large DC offset."""
    if value == 0:
        return "0"
    span = limits[1] - limits[0]
    digits = math.floor(math.log10(abs(value))) - math.floor(math.log10(span)) + 3
    return f"{value:.{min(17, max(5, digits))}g}"


def reading(p, x, y, width, height, label, color=MUTED, size=10, bold=False, align=RIGHT):
    # Never overwrite the +/- controls. Keep both ends of an exceptionally long
    # result visible; the original values are also available in the axis tooltip.
    while size > 8 and G.QFontMetrics(face(size, bold)).horizontalAdvance(label) > width:
        size -= 1
    metrics = G.QFontMetrics(face(size, bold))
    if metrics.horizontalAdvance(label) > width:
        label = metrics.elidedText(label, C.Qt.TextElideMode.ElideMiddle, width)
    text(p, x, y, width, height, label, color, size, bold, align)


def style_of(event):
    if event["event"] == "phase":
        key = event.get("phase", "")
        return phase_tone(key), PHASE_LABELS.get(key, (event["label"],))
    label = event["label"]
    if event.get("status") == "failed" or "失败" in label:
        return FAIL, ("指令失败", "失败")
    match = re.search(r"CH\s*(\d+)", label)
    channel = str(event.get("valve_channel") or (match.group(1) if match else ""))
    if event.get("command") in ("close", "all_close") or "关" in label:
        return NEUTRAL, ("关阀",)
    if channel == "12":
        return AIR, ("CH12  清洁空气", "CH12 空气", "空气")
    if channel:
        return ODOR, (f"CH{channel}  气味", f"CH{channel}")
    return NEUTRAL, (label,)


def intervals(events, first, last):
    """Clip state labels to their own interval. No label ever straddles another marker."""
    for i, event in enumerate(events):
        if event["session_s"] > last:
            break
        stop = min(last, events[i+1]["session_s"]) if i+1 < len(events) else last
        start = max(first, event["session_s"])
        if stop > start:
            yield start, stop, event


def find_at(events, timestamp):
    return next((e for e in reversed(events) if e["session_s"] <= timestamp), None)


def trace_point(lines, stamp, inspecting):
    """Find a point on the displayed line, keeping the cursor out of gaps."""
    for line in reversed(lines):
        if stamp < line[0][0]:
            continue
        if stamp > line[-1][0]:
            return line[-1] if not inspecting and stamp-line[-1][0] <= GAP_S else None
        idx = bisect_right(line, (stamp, math.inf))
        t, v = line[idx-1]
        if t == stamp or idx == len(line):
            return t, v
        t1, v1 = line[idx]
        return stamp, v+(v1-v)*(stamp-t)/(t1-t)


def guides(events, first, x_at):
    """One guide per group of adjacent pixels. Failures take priority."""
    previous = None
    for event in events:
        if event["session_s"] < first:
            continue
        x = x_at(event["session_s"])
        tone = style_of(event)[0]
        if previous is None or x - start >= 3:
            if previous is not None:
                yield previous
            start = x
            previous = (x, tone)
        elif previous[1] != FAIL:
            previous = (x, tone)
    if previous is not None:
        yield previous


class EventDelegate(W.QStyledItemDelegate):
    def sizeHint(self, option, index):
        return C.QSize(180, 33)

    def paint(self, p, option, index):
        event = index.data(C.Qt.ItemDataRole.UserRole)
        r = option.rect
        tone = style_of(event)[0]
        active = option.state & (W.QStyle.StateFlag.State_Selected | W.QStyle.StateFlag.State_MouseOver)
        p.fillRect(r, G.QColor(tone.wash if active else "#FFFFFF"))
        p.fillRect(r.left()+4, r.top()+8, 3, 17, G.QColor(tone.line))
        text(p, r.left()+11, r.top(), 69, r.height(), f'{event["session_s"]:.4f}', MUTED, 11)
        text(p, r.left()+82, r.top(), r.width()-86, r.height(), event["label"], tone.ink, 12, True)
        p.fillRect(r.left()+10, r.bottom(), r.width()-18, 1, G.QColor("#EEF2F8"))


class SignalWindow(Monitor):
    def __init__(self, source):
        super().__init__(source, "呼吸监看  ·  实验阶段与阀门指令")
        self.setMinimumSize(420, 245)
        self.setMouseTracking(True)
        self.seconds = 20
        self.manual = [None]*3
        self.ranges = [(-1., 1.)]*3
        self.cursor = self.drag = self.frozen = self.selected_time = None
        self.selected_event = None
        self.display_sample = None
        self._breath = self._reading2 = self._rate = None
        self._cache_key = self._log_key = None
        self._cache = None
        self._start = self._now = 0.
        self._marks, self._times, self._rows = [], [], []
        self._phases, self._valves = [], []
        self._label_boxes = []
        self.setStyleSheet("""
          QToolButton {color:#2D4360; border:1px solid #D6DFED; background:#FFFFFF;
                       border-radius:5px; padding:0px;}
          QToolButton:hover {background:#EEF4FF; color:#224EBB; border-color:#9BAFE4;}
          QToolButton:pressed, QToolButton:checked {background:#E6EDFF; color:#254CB9;
                       border-color:#B1C3ED;}
          QToolButton:disabled {color:#AAB7C9; background:#F5F8FC;}
          QToolButton[role="small"] {border:0; color:#4F627D; background:#EAF0F8; border-radius:4px;}
          QToolButton[role="small"]:hover {background:#D6E4FF; color:#1643A8;}
          QToolButton[role="small"]:checked {background:#DCE7FF; color:#2251BE;}
          QListWidget {background:white; border:none; border-left:1px solid #DDE5F1;}
          QScrollBar:vertical {width:8px; border:none; background:#F4F7FA;}
          QScrollBar::handle:vertical {background:#BAC8DD; border-radius:4px; min-height:20px;}
          QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {height:0;}
        """)
        self.shorter = self.button("−", "缩短时间窗，放大横轴", lambda: self.scale_time(-1))
        self.longer = self.button("+", "延长时间窗，缩小横轴", lambda: self.scale_time(1))
        self.pause = self.button("冻结", "冻结画面，可拖动回看。采集和标记继续写入。", self.toggle_freeze, toggle=True)
        self.events_button = self.button("标记", "逐条查看时间窗中的阶段与阀门指令，点击可定位", self.show_events, toggle=True)
        self.all_inputs = self.button("显示三路", "切换输入 2 单独放大或三路同看。显示选择不影响采集。",
                                      self.layout_controls, toggle=True)
        self.invert = self.button("反向", "上下翻转输入 2 的纵轴。吸气时原始值减小的传感器请开启。",
                                  self.layout_controls, toggle=True)
        self.smooth = self.button("平滑", "仅调整输入 2 的显示。按接收批次估算点间时间并平滑，关闭可看原始值和接收时刻。",
                                  self.layout_controls, toggle=True)
        self.invert.setChecked(True)
        self.smooth.setChecked(True)
        self.controls = []
        for i in range(3):
            self.controls.append((
                self.button("−", "缩小该路波形", lambda checked=False, c=i: self.zoom(c, 1.4), True),
                self.button("自动", "恢复该路自动范围。拖动左侧刻度可平移，滚轮可调幅度。",
                            lambda checked=False, c=i: self.auto(c), True, True),
                self.button("+", "放大该路波形", lambda checked=False, c=i: self.zoom(c, 1/1.4), True)))
        self.log = W.QListWidget(self)
        self.log.setItemDelegate(EventDelegate(self.log))
        self.log.setHorizontalScrollBarPolicy(C.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.log.setVerticalScrollMode(W.QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.log.setSelectionMode(W.QAbstractItemView.SelectionMode.SingleSelection)
        self.log.setFocusPolicy(C.Qt.FocusPolicy.NoFocus)
        self.log.itemClicked.connect(self.locate)
        self.log.hide()
        self.layout_controls()

    def button(self, label, tip, callback, small=False, toggle=False):
        btn = W.QToolButton(self)
        btn.setText(label)
        btn.setAccessibleName(tip)
        btn.setToolTip(tip)
        btn.setCheckable(toggle)
        btn.setFocusPolicy(C.Qt.FocusPolicy.NoFocus)
        btn.setCursor(C.Qt.CursorShape.PointingHandCursor)
        if small:
            btn.setProperty("role", "small")
        btn.setFont(face((14 if small else 17) if label in ("−", "+") else (11 if small else 12), True))
        btn.clicked.connect(callback)
        return btn

    def layout_controls(self):
        w, h = self.width(), self.height()
        self.tiny = h < 318
        self.wrapped = w < 770
        self.head = 34 if self.wrapped else (38 if self.tiny else 46)
        self.bar = self.head + (34 if self.wrapped else 0)
        self.lane = (17 if self.wrapped else 20) if self.tiny else 25
        self.left = 118 if w < 630 else 139
        self.top = self.bar + self.lane*2 + 5
        self.bottom = h - (46 if self.tiny else 56)
        self.panel = min(285, max(222, int(w*.29))) if self.events_button.isChecked() else 0
        self.overlay = bool(self.panel and w < 690)
        self.right = w - (0 if self.overlay else self.panel) - 14
        self.span = self.right-self.left
        if self.all_inputs.isChecked():
            self.channels = (0, 1, 2)
            self._bands = [round(self.top + i*(self.bottom-self.top)/3) for i in range(4)]
        else:
            self.channels = (1,)
            self._bands = [self.top, self.top, self.bottom, self.bottom]
        self.time_label = w >= 880 or self.wrapped and w >= 500
        self.tools_left = w-87 if self.wrapped else w-503-(54 if self.time_label else 0)
        self.all_inputs.setGeometry(self.tools_left, (self.head-28)//2, 76, 28)
        y = self.bar-32 if self.wrapped else (self.bar-28)//2
        x = 52 if self.wrapped else self.tools_left+131
        self.invert.setGeometry(x, y, 48, 28)
        self.smooth.setGeometry(x+53, y, 48, 28)
        self.events_button.setGeometry(w-70, y, 59, 28)
        self.pause.setGeometry(w-137, y, 61, 28)
        self.longer.setGeometry(w-178, y, 27, 28)
        self.shorter.setGeometry(w-257, y, 27, 28)
        self.shorter.setEnabled(self.seconds != WINDOWS[0])
        self.longer.setEnabled(self.seconds != WINDOWS[-1])
        for i, (less, auto, more) in enumerate(self.controls):
            for button in (less, auto, more):
                button.setVisible(i in self.channels)
            if i not in self.channels:
                continue
            height = self._bands[i+1]-self._bands[i]
            bh = min(21, max(15, height//3))
            y = self._bands[i+1] - bh - max(2, (height-bh-32)//3)
            x = 5 if w < 630 else 9
            bw = 18 if w < 630 else 20
            less.setGeometry(x, y, bw, bh)
            auto.setGeometry(x+bw+2, y, 31, bh)
            more.setGeometry(x+bw+35, y, bw, bh)
            auto.setChecked(self.manual[i] is None)
        if self.panel:
            self.log.setGeometry(w-self.panel, self.bar+30, self.panel, h-self.bar-31)
        self._cache_key = None
        self.update()

    def resizeEvent(self, event):
        self.layout_controls()

    def show_events(self):
        self._log_key = None
        self.log.setVisible(self.events_button.isChecked())
        self.layout_controls()

    def locate(self, item):
        if self.frozen is None:
            self.freeze()
        self.selected_event = item.data(C.Qt.ItemDataRole.UserRole)
        self.selected_time = self.selected_event["session_s"]
        self.cursor = None
        if self.overlay:
            self.events_button.setChecked(False)
            self.show_events()
        self.update()

    def freeze(self):
        # Keep an immutable reference snapshot even after the live buffers roll over.
        self.frozen = (self.source.current, tuple(self.source.events.rows), tuple(self.source.samples.rows),
                       self.source.synthetic)
        self.position = self._start
        self.pause.setChecked(True)
        self.pause.setText("回实时")
        self._cache_key = None
        self.update()

    def toggle_freeze(self):
        if self.frozen is None:
            self.freeze()
        else:
            self.frozen = None
            self.clear_selection()
            self.pause.setText("冻结")
            self.pause.setChecked(False)
            self._cache_key = None
        self.update()

    def clear_selection(self):
        self.selected_event = self.selected_time = None
        self.log.clearSelection()

    def pan(self, start, keep_selection=False):
        self.position = max(0., min(start, self.frozen[0] - self.seconds + .25))
        self._cache_key = None
        if (not keep_selection or self.selected_time is None
                or not self.position <= self.selected_time <= self.position + self.seconds):
            self.clear_selection()
        self.update()

    def scale_time(self, direction, anchor=None):
        index = WINDOWS.index(self.seconds)
        new = WINDOWS[max(0, min(len(WINDOWS)-1, index+direction))]
        if new == self.seconds:
            return
        old, self.seconds = self.seconds, new
        if self.frozen:
            # The wheel anchors the time under the pointer. Toolbar clicks keep
            # a selected marker at its current fraction of the plot.
            if anchor is None:
                anchor = .5 if self.selected_time is None else (self.selected_time-self.position)/old
            self.pan(self.position + anchor*(old-new), keep_selection=True)
        self.layout_controls()

    def set_limits(self, channel, low, high):
        if math.isfinite(low) and math.isfinite(high) and math.isfinite(high-low) and high-low >= 1e-280:
            self.manual[channel] = self.ranges[channel] = (low, high)
            self.controls[channel][1].setChecked(False)
            self._cache_key = None
            self.update()

    def zoom(self, channel, factor):
        low, high = self.ranges[channel]
        center, delta = low*.5 + high*.5, (high*.5-low*.5)*factor
        self.set_limits(channel, center-delta, center+delta)

    def auto(self, channel):
        self.manual[channel] = None
        self.controls[channel][1].setChecked(True)
        self._cache_key = None
        self.update()

    def channel_at(self, y):
        for i in self.channels:
            if self._bands[i] <= y < self._bands[i+1]:
                return i

    def inverted(self, index):
        return index == 1 and self.invert.isChecked()

    def axis_tip(self, index):
        low, high = self.ranges[index]
        value = self.display_sample[index+1] if self.display_sample is not None else "–"
        if index == 1 and self.smooth.isChecked():
            shown = self._reading2[1] if self._reading2 is not None else "–"
            raw = f"{self.display_sample[0]:.6f} s    {value}" if self.display_sample else "–"
            return f"输入 2    平滑值 {shown}（波形时间为估算）\n最近接收记录 {raw}\n最大刻度 {high}\n最小刻度 {low}"
        return f"输入 {index+1}    读数 {value}\n最大刻度 {high}\n最小刻度 {low}"

    def event(self, event):
        if event.type() == C.QEvent.Type.ToolTip and event.x() < self.left:
            channel = self.channel_at(event.y())
            if channel is not None:
                W.QToolTip.showText(event.globalPos(), self.axis_tip(channel), self)
                return True
        return super().event(event)

    def wheelEvent(self, event):
        pos = event_point(event)
        x, y = pos.x(), pos.y()
        delta = event.angleDelta().y()
        if not delta:
            return
        index = self.channel_at(y)
        if index is not None and x <= self.right:
            self.zoom(index, 1/1.2 if delta > 0 else 1.2)
        elif self.left <= x <= self.right:
            self.scale_time(-1 if delta > 0 else 1, (x-self.left)/self.span)
        event.accept()

    def mousePressEvent(self, event):
        if event.button() != C.Qt.MouseButton.LeftButton:
            return
        pos = event_point(event)
        x, y = pos.x(), pos.y()
        channel = self.channel_at(y)
        if self.left <= x <= self.right and self.bar < y <= self.bottom+20:
            self.drag = ("time", x, self._start)
        elif x < self.left and channel is not None:
            self.drag = ("signal", y, channel, self.ranges[channel])

    def mouseReleaseEvent(self, event):
        if self.drag and self.drag[0] == "time" and abs(self.drag[1]-event_point(event).x()) < 3:
            if self.frozen is None:
                self.freeze()
            self.clear_selection()
            self.selected_time = self.time_at(event_point(event).x())
            self.cursor = None
            self.update()
        self.drag = None

    def mouseMoveEvent(self, event):
        pos = event_point(event)
        x, y = pos.x(), pos.y()
        if self.drag:
            if self.drag[0] == "time":
                _, initial, first = self.drag
                if abs(x-initial) >= 3:
                    if self.frozen is None:
                        self.freeze()
                    self.pan(first+(initial-x)*self.seconds/self.span)
            else:
                _, initial, c, (low, high) = self.drag
                offset = (y-initial)*(high-low)/(self._bands[c+1]-self._bands[c])
                if self.inverted(c):
                    offset = -offset
                self.set_limits(c, low+offset, high+offset)
        self.cursor = x if self.left <= x <= self.right and self.bar <= y <= self.bottom+20 else None
        shape = C.Qt.CursorShape
        self.setCursor(shape.CrossCursor if self.cursor is not None else
                       shape.SizeVerCursor if x < self.left and self.channel_at(y) is not None else shape.ArrowCursor)
        self.update()

    def leaveEvent(self, event):
        self.cursor = None
        self.update()

    def x_at(self, stamp):
        return self.left + round((stamp - self._start)*self.span/self.seconds)

    def time_at(self, x):
        return min(self._now, self._start+max(0, min(1, (x-self.left)/self.span))*self.seconds)

    def collect(self):
        if self.frozen:
            self._now, events, samples, simulated = self.frozen
            self._start = self.position
        else:
            self._now = self.source.current
            events, samples, simulated = self.source.events.rows, self.source.samples.rows, self.source.synthetic
            self._start = max(0., self._now+.25-self.seconds)
        self._stop = self._start+self.seconds
        self._last = min(self._now, self._stop)
        self._marks = sorted((r for r in events if r["event"] in ("phase","valve")
                              and r["session_s"] <= self._last), key=lambda r:r["session_s"])
        self._phases = [r for r in self._marks if r["event"] == "phase"]
        self._valves = [r for r in self._marks if r["event"] == "valve"]
        # Include the burst straddling each edge and both centered filter passes.
        smooth = self.smooth.isChecked()
        pad = GAP_S+2*MEAN_RADIUS_S if smooth and not simulated else 0.
        first, last = max(0., self._start-pad), min(self._now, self._last+pad)
        if self.frozen and (not simulated or samples):
            rows = [r for r in samples if first <= r[0] <= last]
        else:
            rows = list(self.source.signal_rows(first, last, self.span))
        self._rows = [r for r in rows if self._start <= r[0] <= self._last] if pad else rows
        self._times = [r[0] for r in self._rows]
        self._rate = None if simulated else received_rate(self._rows)
        self._segments = (compact(self._rows, self._start, self._stop, self.span)
                          if not smooth or self.all_inputs.isChecked() else [])
        self._breath = breathing_trace(rows, self._start, self._last, self.span) if smooth else None
        for i in self.channels:
            if self.manual[i] is None:
                lo, hi = math.inf, -math.inf
                for segment, column in self.lines(i):
                    for row in segment:
                        v = row[column]
                        if v < lo:
                            lo = v
                        if v > hi:
                            hi = v
                if lo <= hi:
                    self.ranges[i] = auto_limits(lo, hi)
        self._visible = [r for r in self._marks if r["session_s"] >= self._start]
        if self.panel:
            self.refresh_log()

    def lines(self, index):
        if index == 1 and self._breath is not None:
            for segment in self._breath:
                yield segment, 1
        else:
            for segment in self._segments:
                yield segment, index+1

    def refresh_log(self):
        key = self._visible
        if key == self._log_key:
            return
        self._log_key = key
        self.log.clear()
        for row in reversed(self._visible):
            item = W.QListWidgetItem()
            item.setData(C.Qt.ItemDataRole.UserRole, row)
            desc = f'{row["session_s"]:.6f} s   {row["label"]}'
            if row.get("trial"):
                desc += f'    试次 {row["trial"]}'
            item.setData(C.Qt.ItemDataRole.AccessibleTextRole, desc)
            item.setToolTip(desc)
            self.log.addItem(item)
            if row == self.selected_event:
                self.log.setCurrentItem(item)

    def header(self, p):
        w = self.width()
        icon(p, 11, (self.head-27)//2, True)
        label, tone = self.source.signal_title()
        if tone == INK:
            label = f"接收约 {self._rate:.0f} 行/秒" if self._rate else "已接收呼吸信号"
            if self.smooth.isChecked() and self._bands[2]-self._bands[1] < 145:
                label += " · 波形估时"
        text(p, 47, 0, 77, self.head, "呼吸监看", INK, 16, True)
        left = 120
        width = min(195, self.tools_left-left-8)
        recording, color = getattr(self.source, "recording", ("", MUTED))
        if self.source.synthetic:
            badge(p, C.QRect(left, (self.head-22)//2, 92, 22), "模拟 · 未采集", RATING)
        elif recording:
            reading(p, left, 0, width, self.head//2+2, recording, color, 13, True, C.Qt.AlignmentFlag.AlignLeft)
            reading(p, left, self.head//2, width, self.head//2-1, label,
                    RED if tone == RED else MUTED, 11, False, C.Qt.AlignmentFlag.AlignLeft)
        else:
            text(p, left, 0, width, self.head, label, RED if tone == RED else MUTED, 12, tone == RED)
        y = self.shorter.y()
        text(p, self.invert.x()-47, y, 42, 28, "输入 2", TEAL, 12, True, CENTER)
        if self.time_label:
            text(p, w-312, y, 48, 28, "时间窗", MUTED, 12, False, RIGHT)
        if self.tools_left >= 445 and self._phases:
            phase = self._phases[-1]
            if phase.get("trial"):
                batch = f'{phase["batch"]} 批    ' if phase.get("batch") else ""
                total = self.source.live.get("total")
                suffix = f" / {total}" if total else ""
                text(p, 325, 0, self.tools_left-333, self.head, f'{batch}试次 {phase["trial"]}{suffix}', MUTED, 12, True)
        text(p, w-229, y, 50, 28, f"{self.seconds} s", INK, 13, True, CENTER)
        p.fillRect(0, self.bar-1, w, 1, G.QColor(LINE))
        if self.panel:
            start = w-self.panel
            p.fillRect(start, self.bar, self.panel, self.height()-self.bar, G.QColor("#FFFFFF"))
            p.fillRect(start, self.bar, self.panel, 30, G.QColor(PAPER))
            p.fillRect(start, self.bar, 1, 30, G.QColor(LINE))
            text(p, start+12, self.bar, 72, 30, "时间 / 秒", MUTED, 11, True)
            text(p, start+82, self.bar, self.panel-86, 30, f"标记  ·  {len(self._visible)} 条", INK, 12, True)
            if not self._visible:
                text(p, start, self.bar+44, self.panel, 25, "时间窗内暂无标记", MUTED, 12, False, CENTER)

    def lanes(self, p):
        self._label_boxes = []
        for lane, (title, rows) in enumerate((("阶段", self._phases), ("阀门", self._valves))):
            y = self.bar + lane*self.lane + 3
            height = self.lane-2
            text(p, 13, y, self.left-20, height, title, MUTED, 12, True)
            p.fillRect(self.left, y, self.span, height, G.QColor("#F5F7FB"))
            for start, stop, event in intervals(rows, self._start, self._last):
                x = self.x_at(start)
                width = self.x_at(stop)-x
                if width < 1:
                    continue
                tone, labels = style_of(event)
                p.fillRect(x, y, width, height, G.QColor(tone.wash))
                if event["session_s"] >= self._start:
                    p.fillRect(x, y, min(width, 3), height, G.QColor(tone.line))
                if tone in (GREEN, YELLOW) and lane == 0:
                    band = G.QColor(tone.line)
                    band.setAlpha(14)
                    p.fillRect(x, self.top, width, self.bottom-self.top, band)
                # Each glyph stays entirely inside the corresponding duration.
                # Dense, sub-character events remain visible as strokes and in the list.
                p.setFont(face(11 if self.tiny else 12, True))
                for label in labels:
                    tw = p.fontMetrics().horizontalAdvance(label)
                    if tw+10 > width:
                        continue
                    cross = not lane and tone in (GREEN, YELLOW, WHITE) and tw+28 <= width
                    bx = x+(width-tw-(15 if cross else 0))//2
                    if cross:
                        xx, yy = bx+5, y+height//2
                        color = G.QColor(tone.ink if tone == WHITE else tone.line)
                        p.fillRect(xx-1, yy-5, 3, 11, color)
                        p.fillRect(xx-5, yy-1, 11, 3, color)
                        bx += 15
                    rect = C.QRect(bx-1, y, tw+3, height)
                    self._label_boxes.append((rect, event))
                    p.setPen(G.QColor(tone.ink))
                    p.drawText(rect, CENTER, label)
                    break
            for x, tone in guides(rows, self._start, self.x_at):
                color = G.QColor(tone.line)
                color.setAlpha(190 if tone in (YELLOW, GREEN) else 110)
                p.setPen(G.QPen(color, 1, C.Qt.PenStyle.SolidLine if not lane else C.Qt.PenStyle.DashLine))
                p.drawLine(x, self.top, x, self.bottom-1)
                if lane:
                    p.fillRect(x, y+2, 1, height-3, G.QColor(tone.line))

    def grid(self, p):
        p.fillRect(0, self.top, self.left, self.bottom-self.top, G.QColor(PAPER))
        for y in set(self._bands):
            p.fillRect(0, y, self.right, 1, G.QColor(LINE))
        p.fillRect(self.left, self.top, 1, self.bottom-self.top, G.QColor(LINE))
        for t in ticks(self._start, self._stop, self.span):
            x = self.x_at(t)
            p.fillRect(x, self.top+1, 1, self.bottom-self.top-1, G.QColor("#E8EDF6"))
            label = f"{t:.3f}".rstrip("0").rstrip(".")
            text(p, min(x-36, self.right-58), self.bottom, 72, 21, label, MUTED, 11, False, CENTER)
        text(p, 12, self.bottom, self.left-16, 21, "时间 / 秒", MUTED, 11)
        for i in self.channels:
            trace = TRACES[i]
            y, end = self._bands[i:i+2]
            mid = (y+end)//2
            p.setPen(G.QPen(G.QColor("#D4DDED"), 1, C.Qt.PenStyle.DotLine))
            p.drawLine(self.left, mid, self.right, mid)
            top = y+max(0, (end-y-52)//3)
            off = 8 if self.left == 118 else 12
            title_h = min(17, self.controls[i][0].y()-top)
            p.fillRect(off, top+(title_h-10)//2, 3, 10, G.QColor(trace))
            text(p, off+8, top, 58, title_h, f"输入 {i+1}", trace, 10 if title_h < 16 else 12, True)
            low, high = self.ranges[i]
            if self.inverted(i):
                low, high = high, low
            if i == 1 and end-y >= 145:
                if self.inverted(i):
                    text(p, off, y+6, 60, 18, "↑ 吸气", trace, 12, True)
                    text(p, off, end-24, 60, 18, "↓ 呼气", trace, 12, True)
                caption = "平滑 · 估时" if self.smooth.isChecked() else "原始值"
                if self.source.synthetic:
                    caption = "模拟波形"
                text(p, off, top+36, 68, 16, caption, MUTED, 11)
            label_x = self.controls[i][-1].geometry().right() + 3
            for line_y, val in [(y+1,high), (end-16,low)]:
                reading(p, label_x, line_y, self.left-label_x-4, 15, number(val, self.ranges[i]))
            if end-y > 57:
                reading(p, label_x, mid-8, self.left-label_x-4, 16, number(low*.5+high*.5, self.ranges[i]))

    def map_value(self, index, value):
        top, bottom = self._bands[index:index+2]
        lo, hi = self.ranges[index]
        distance = value-lo if self.inverted(index) else hi-value
        return top+1 + (bottom-top-2)*distance/(hi-lo)

    def traces(self, p):
        if not self._rows and not self._breath:
            text(p, self.left, self.top, self.span, self.bottom-self.top,
                 "此时间段无样本" if self.frozen else "等待呼吸样本", MUTED, 13, True, CENTER)
            return
        for i in self.channels:
            color = TRACES[i]
            top, bottom = self._bands[i:i+2]
            p.save()
            p.setClipRect(self.left, top+1, self.span+1, bottom-top-1)
            p.setRenderHint(G.QPainter.RenderHint.Antialiasing)
            p.setPen(G.QPen(G.QColor(color), 1.55, C.Qt.PenStyle.SolidLine,
                            C.Qt.PenCapStyle.RoundCap, C.Qt.PenJoinStyle.RoundJoin))
            lo, hi = self.ranges[i]
            if self.inverted(i):
                lo, hi = hi, lo
            scale = (bottom-top-2)/(hi-lo)
            step = self.span/self.seconds
            clipped = False
            for segment, column in self.lines(i):
                line = G.QPolygonF()
                for row in segment:
                    y = top+1+(hi-row[column])*scale
                    if y < top or y > bottom:
                        clipped = True
                        y = max(top-10000, min(bottom+10000,y))
                    line.append(C.QPointF(self.left+(row[0]-self._start)*step, y))
                if len(line) == 1:
                    p.drawPoint(line[0])
                else:
                    p.drawPolyline(line)
            p.restore()
            if clipped:
                badge(p, C.QRect(self.right-54, top+3, 52, 18), "超范围", FAIL)

    def events_at(self, stamp):
        phase, valve = find_at(self._phases, stamp), find_at(self._valves, stamp)
        # Two commands may have identical timestamps. A list selection names a
        # particular event, while hovering follows the resulting state.
        if self.cursor is None and self.selected_event is not None and self.selected_time == stamp:
            if self.selected_event["event"] == "phase":
                phase = self.selected_event
            else:
                valve = self.selected_event
        return phase, valve

    def readout(self, p):
        stamp = self.time_at(self.cursor) if self.cursor is not None else self.selected_time
        inspecting = stamp is not None
        if not inspecting:
            stamp = self._last
        if inspecting and self._visible and self.cursor is not None:
            nearest = min(self._visible, key=lambda e:abs(e["session_s"]-stamp))
            if abs(self.x_at(nearest["session_s"])-self.cursor) <= 4:
                stamp = nearest["session_s"]
        x = self.x_at(stamp)
        if inspecting:
            p.setPen(G.QPen(G.QColor("#435A7B"), 1, C.Qt.PenStyle.DotLine))
            p.drawLine(x, self.top, x, self.bottom)
            badge(p, C.QRect(max(self.left-10, min(x-44, self.right-85)), self.bottom+1, 88, 20),
                  f"{stamp:.4f} s", RATING)
        if self._times:
            idx = bisect_right(self._times, stamp)-1
            if idx < 0 or (idx+1 < len(self._times) and self._times[idx+1]-stamp < stamp-self._times[idx]):
                idx += 1
            sample = self._rows[idx]
            if abs(sample[0]-stamp) > GAP_S:
                sample = None
        else:
            sample = None
        self.display_sample = sample
        self._reading2 = trace_point(self._breath, stamp, inspecting) if self._breath else None
        for i in self.channels:
            color = TRACES[i]
            top, bottom = self._bands[i:i+2]
            point = (sample[0], sample[i+1]) if sample is not None else None
            if i == 1 and self._breath is not None:
                point = self._reading2
            if bottom-top >= 57:
                value = number(point[1], self.ranges[i]) if point is not None else "–"
                y = top + max(0, (bottom-top-52)//3) + 17
                reading(p, 8 if self.left == 118 else 12, y, 68, 17, value, INK, 12, True, C.Qt.AlignmentFlag.AlignLeft)
            if point is not None:
                v = self.map_value(i, point[1])
                if top+3 <= v <= bottom-3:
                    dot(p, self.x_at(point[0]), v, "#FFFFFF", 4)
                    dot(p, self.x_at(point[0]), v, color, 2.75)
        phase, valve = self.events_at(stamp)
        y = self.bottom+23
        h = self.height()-y
        p.fillRect(0, y, self.right+14, h, G.QColor(PAPER))
        p.fillRect(0, y, self.right+14, 1, G.QColor(LINE))
        status, shade = self.source.status()
        if self.frozen and shade not in (RED, AMBER):
            status, shade = "画面已冻结", BLUE
        status_width = min(max(119, G.QFontMetrics(face(12)).horizontalAdvance(status)+36), self.right//2)
        dot(p, 14, y+h//2, shade)
        text(p, 25, y, status_width-29, h, status, shade, 12, True)
        left = status_width+5
        remaining = self.right-left
        for j, row in enumerate((phase, valve)):
            if row is None:
                continue
            tone, _ = style_of(row)
            col = left + j*remaining//2
            p.fillRect(col, y+(h-12)//2, 3, 12, G.QColor(tone.line))
            text(p, col+9, y, remaining//2-15, h, row["label"], tone.ink, 12, True)

    def paintEvent(self, event):
        live = self.source
        key = (self.position, self.seconds) if self.frozen else (
            live.current, len(live.events.rows), len(live.samples.rows), live.synthetic,
            live.samples.rows[-1] if live.samples.rows else None,
            live.events.rows[-1] if live.events.rows else None)
        ratio = self.devicePixelRatioF()
        key = (ratio, key)
        if key != self._cache_key:
            self.collect()
            image = G.QPixmap(round(self.width()*ratio), round(self.height()*ratio))
            image.setDevicePixelRatio(ratio)
            image.fill(G.QColor("#FFFFFF"))
            layer = G.QPainter(image)
            try:
                self.grid(layer)
                self.lanes(layer)
                self.traces(layer)
            finally:
                layer.end()
            self._cache = image
            self._cache_key = key
        p = G.QPainter(self)
        try:
            p.drawPixmap(0, 0, self._cache)
            self.readout(p)
            self.header(p)
        finally:
            p.end()
