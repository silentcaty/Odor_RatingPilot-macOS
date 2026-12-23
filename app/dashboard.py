"""Participant feedback and the single, non-activating operator display."""
from PyQt6 import QtCore as C, QtGui as G, QtWidgets as W
from monitor_ui import (Monitor, text, dot, badge, rounded, icon, face, phase_tone,
                        INK, MUTED, LINE, BLUE, TEAL, RATING, PAPER)
from protocol import ODOR_QUESTIONS, MEMORY_KINDS, MEMORY_QUESTIONS, IRRITATION_QUESTION
from telemetry import PHASES

DIMENSIONS = ("强度", "愉悦度", "唤醒度", "熟悉度")
OPTIONS = {name: spec[2] for name, spec in zip(DIMENSIONS, ODOR_QUESTIONS)}
EXTRA = {spec[0]: spec[2] for spec in [*MEMORY_QUESTIONS, IRRITATION_QUESTION]}
EXTRA["memory_kind"] = [s for _, s in MEMORY_KINDS]


def _dimension(row):
    name = row.get("label") or ""
    if name.startswith("选择"):
        name = name[2:].lstrip(" ·")
    return name if name in OPTIONS else None


def _option(value, choices):
    try:
        index = int(value)
    except (TypeError, ValueError, OverflowError):
        return ""
    if 1 <= index <= len(choices):
        return f"{index}（{choices[index-1]}）"
    return ""


def input_label(event):
    """Show the choice in the same words as the questionnaire. Preserve raw input in CSV."""
    label = event.get("label") or ""
    key = str(event.get("key") or "")
    phase = event.get("phase") or ""
    value = event.get("value")
    name = _dimension(event)
    if name:
        return name + " " + (_option(value, OPTIONS[name]) or "未识别")
    if phase in EXTRA and value:
        chosen = _option(value, EXTRA[phase])
        if chosen:
            return ("确认" if label == "确认答案" else PHASES[phase]) + " " + chosen
    if label == "按键":
        return {"space": "按下空格键", "escape": "按下 Esc"}.get(key, "按键 " + key)
    if label in ("提交四项评分", "评分尚未填全"):
        via = {"space": "空格键", "鼠标": "继续按钮"}.get(key, "")
        return label + (" · " + via if via else "")
    return "  ".join(s for s in (label, key, str(value or "")) if s)


def feedback(rows, phase, limit=16):
    """Keep only this trial's latest choices. A practice run has no trial number."""
    trial = str(phase.get("trial") or "")
    practice = phase.get("phase", "").startswith("practice_")
    finished = phase.get("phase") in ("end", "rest")
    if finished:
        trial = next((str(r["trial"]) for r in reversed(rows) if r.get("trial")), trial)
    choices, actions = {}, []
    for row in reversed(rows):
        if row["event"] != "input":
            continue
        if finished and not row.get("trial") and row.get("phase") in ("end", "rest"):
            if len(actions) < limit:
                actions.append(row)
            continue
        if str(row.get("trial") or "") != trial or row.get("phase", "").startswith("practice_") != practice:
            break
        if len(actions) < limit:
            if not (actions and row.get("label") == "按键" and row.get("key") == "space"
                    and actions[-1].get("key") == "space" and actions[-1]["session_s"] - row["session_s"] < .1):
                actions.append(row)
        name = _dimension(row)
        if name and name not in choices and _option(row.get("value"), OPTIONS[name]):
            choices[name] = int(row["value"])
        if len(choices) == 4 and len(actions) >= limit:
            break
    return choices, actions


def preview_layout(width, height, size):
    """Fit the uncropped stimulus, then give the remaining width to the responses."""
    margin = 12 if width >= 850 else 8
    gap = margin
    room = height - 48 - margin
    min_feedback = 440 if width >= 1170 else 250 if width >= 760 else 156
    area = C.QRect(margin, 48, width-2*margin-gap-min_feedback, room)
    if size.isEmpty():
        size = C.QSize(16, 9)
    target = C.QRect(C.QPoint(), size.scaled(area.size(), C.Qt.AspectRatioMode.KeepAspectRatio))
    # In a very wide, short pane, cap the log width and center the preview in
    # its own neutral background. Never stretch or crop a participant screen.
    used = max(target.width(), int(width*.44))
    area.setWidth(min(area.width(), used))
    target.moveCenter(area.center())
    start = area.right()+1+gap
    return area, target, C.QRect(start, area.top(), width-start-margin, room)


class SubjectWindow(Monitor):
    def __init__(self, source):
        super().__init__(source, "主试监看  ·  被试画面与操作")
        self.reserve = 0

    def paintEvent(self, event):
        p = G.QPainter(self)
        source = self.source
        w, h = self.width(), self.height()
        phase = next((r for r in reversed(source.events.rows) if r["event"] == "phase"), {})
        key = phase.get("phase", "")
        trial = phase.get("trial")
        total = source.live.get("total") or "–"
        progress = f"试次 {trial} / {total}" if trial else "被试画面"
        if key in ("end", "rest"):
            progress = "上一试次"
        if key.startswith("practice_"):
            progress = "练习 · 仅清洁空气"
        elif phase.get("batch"):
            progress = f'{phase["batch"]} 批  ·  ' + progress
        p.fillRect(self.rect(), G.QColor("#FFFFFF"))
        icon(p, 12, 10)
        right = w - self.reserve
        text(p, 49, 0, min(right-52, 160), 47, progress, INK, 15, True)
        status, shade = source.status()
        if right > 335:
            # In the combined dashboard the scope already shows the count.
            recording, color = source.recording
            show_recording = recording and self.isWindow()
            space = min(280, max(192 if show_recording else 120, right//3))
            height = 25 if show_recording else 47
            dot(p, right-space, height//2+1, shade)
            text(p, right-space+10, 0, space-16, height, status, shade, 13, True)
            if show_recording:
                text(p, right-space+10, 23, space-16, 20, "呼吸" + recording, color, 12, True)
            if right-space > 295:
                badge(p, C.QRect(210, 12, min(right-space-224, 175), 24),
                      phase.get("label", "等待阶段记录"), phase_tone(key))
        area, dest, panel = preview_layout(w, h, source.image.size())
        rounded(p, area, "#ECECF0", 8)
        if source.image.isNull():
            text(p, area.x(), area.y(), area.width(), area.height(),
                 "等待被试画面", MUTED, 14, False, C.Qt.AlignmentFlag.AlignCenter)
        else:
            p.save()
            path = G.QPainterPath()
            path.addRoundedRect(C.QRectF(dest), 7, 7)
            p.setClipPath(path)
            p.setRenderHint(G.QPainter.RenderHint.SmoothPixmapTransform)
            p.drawImage(dest, source.image)
            p.restore()
            if source.live.get("status") == "running" and source.age("live.json") > 3:
                p.fillRect(area.left()+6, 54, 110, 23, G.QColor("#91372c"))
                text(p, area.left()+11, 54, 102, 23, "最后收到的画面", "white", 12)
        choices, actions = feedback(source.events.rows, phase, max(10, h//31))
        self.draw_feedback(p, panel, choices, actions, key.startswith("practice_"))
        p.end()

    @staticmethod
    def draw_feedback(p, panel, choices, actions, practice):
        x, y, w, h = panel.getRect()
        wide = w >= 436
        show_scores = wide or h >= 285
        gap = 10
        if show_scores:
            sw = min(390, round(w*.47)) if wide else w
            sh = h if wide else min(243, round(h*.57))
            rounded(p, C.QRect(x, y, sw, sh), PAPER, 9)
            head = 40 if sh >= 230 else 28
            text(p, x+12, y, sw-68, head, "练习评分" if practice else "本次评分", INK, 14, True)
            text(p, x+sw-60, y, 48, head, f"{len(choices)} / 4", BLUE, 13, True, C.Qt.AlignmentFlag.AlignRight)
            spacing = (sh-head-4)/4
            big = spacing >= 52
            for i, name in enumerate(DIMENSIONS):
                yy = y+head+round(i*spacing)
                value = choices.get(name)
                p.fillRect(x+12, yy, sw-24, 1, G.QColor(LINE))
                size = 16 if sw >= 285 and big else 13 if sw >= 181 else 12
                label = name+" "+(_option(value, OPTIONS[name]) if value else "  —")
                line = round(spacing * .70) if big else round(spacing)
                text(p, x+12, yy, sw-20, line, label, INK if value else MUTED, size, bool(value))
                if big:
                    # Seven discrete points, not a continuous strength scale.
                    for j in range(7):
                        dot(p, x+18+j*(sw-36)/6, yy+line+1, BLUE if j+1==value else "#D4D6DC",
                            4.6 if j+1==value else 2.8)
            if wide:
                x += sw+gap
                w -= sw+gap
            else:
                y += sh+gap
                h -= sh+gap
        rounded(p, C.QRect(x, y, w, h), PAPER, 9)
        head = 38 if h > 200 else 27
        text(p, x+12, y, w-20, head, "最近操作", INK, 14, True)
        if not actions:
            text(p, x+12, y+head, w-20, 30, "等待被试操作", MUTED, 13)
            return
        separate = w < 253
        row_h = 42 if separate else 37 if h > 270 else 30
        for i, action in enumerate(actions[:(h-head-3)//row_h]):
            top = y+head+i*row_h
            if i == 0:
                p.fillRect(x, top, w, row_h, G.QColor("#E3EFFF"))
                p.fillRect(x, top, 3, row_h, G.QColor(BLUE))
            else:
                p.fillRect(x+12, top, w-24, 1, G.QColor(LINE))
            label = input_label(action)
            size = 14 if w > 300 else 13 if w > 179 else 12
            label_w = w-20 if separate else w-90
            while size > 11 and G.QFontMetrics(face(size, not i)).horizontalAdvance(label) > label_w:
                size -= 1
            text(p, x+12, top, label_w, 24 if separate else row_h, label,
                 BLUE if i == 0 else INK, size, i == 0)
            text(p, x+12 if separate else x+w-78, top+22 if separate else top, 68,
                 17 if separate else row_h, f'{action["session_s"]:.3f} s', MUTED, 11,
                 False, C.Qt.AlignmentFlag.AlignLeft if separate else C.Qt.AlignmentFlag.AlignRight)

class _Grip(W.QSplitterHandle):
    def __init__(self, owner):
        super().__init__(C.Qt.Orientation.Vertical, owner)
        self.setToolTip("上下拖动调整高度，双击恢复自动布局")
        self.setAccessibleName("调整被试画面与波形高度")
        self.setFocusPolicy(C.Qt.FocusPolicy.NoFocus)

    def paintEvent(self, event):
        p = G.QPainter(self)
        p.fillRect(self.rect(), G.QColor("#F2F2F5"))
        rounded(p, C.QRect((self.width()-54)//2, (self.height()-4)//2, 54, 4),
                BLUE if self.underMouse() else "#B7B9C1", 2)
        p.end()

    def mouseDoubleClickEvent(self, event):
        self.splitter().reset_layout()
        event.accept()


class _Split(W.QSplitter):
    def __init__(self, parent):
        super().__init__(C.Qt.Orientation.Vertical, parent)
        self.setChildrenCollapsible(False)
        self.setHandleWidth(12)
        self.setFocusPolicy(C.Qt.FocusPolicy.NoFocus)
        self.manual = False
        self.splitterMoved.connect(self._adjusted)

    def _adjusted(self, pos, index):
        self.manual = True

    def createHandle(self):
        return _Grip(self)

    def reset_layout(self):
        self.manual = False
        usable = self.height()-self.handleWidth()
        # Fill most of the width with a landscape image, leaving usable space
        # for at least three separate traces and both event lanes.
        optimal = min(round(usable*.55), round(self.width()*.41)+60)
        top = max(215, min(usable-245, optimal))
        self.setSizes([top, usable-top])

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.manual:
            self.reset_layout()


class Dashboard(Monitor):
    """One surface for the two live views. It never owns keyboard focus."""
    def __init__(self, subject, signal):
        super().__init__(subject.source, "主试监看  ·  被试画面、评分与呼吸")
        self.subject, self.signal = subject, signal
        self.setMinimumSize(420, 472)
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.split = _Split(self)
        layout.addWidget(self.split)
        for part in (subject, signal):
            part.setParent(self.split, C.Qt.WindowType.Widget)
            self.split.addWidget(part)
            part.show()
        for i in (0, 1):
            self.split.setStretchFactor(i, 1)
        self.tools = W.QWidget(subject)
        self.tools.setStyleSheet("""
            QToolButton {color:#0868C9; border:none; border-radius:6px; padding:4px 8px;}
            QToolButton:hover {background:#E8F1FE;}
            QToolButton#close:hover {color:#BA3226; background:#FCE8E7;}
        """)
        buttons = W.QHBoxLayout(self.tools)
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(2)
        self.reset = self.button("自动布局", "恢复默认上下比例", self.split.reset_layout)
        self.expand = self.button("全屏", "仅切换主试监看窗口大小", self.toggle_fullscreen)
        self.dismiss = self.button("关闭", "仅关闭监看，不影响实验及记录", self.close)
        self.dismiss.setObjectName("close")
        self.dedicated = False
        self.placement = None
        subject.installEventFilter(self)
        self.layout_tools()

    def button(self, title, tip, action):
        btn = W.QToolButton(self.tools)
        btn.setText(title)
        btn.setFont(face(13))
        btn.setCursor(C.Qt.CursorShape.PointingHandCursor)
        btn.setToolTip(tip)
        btn.setFocusPolicy(C.Qt.FocusPolicy.NoFocus)
        btn.clicked.connect(action)
        self.tools.layout().addWidget(btn)
        return btn

    def eventFilter(self, watched, event):
        if watched is self.subject and event.type() == C.QEvent.Type.Resize:
            self.layout_tools()
        return super().eventFilter(watched, event)

    def layout_tools(self):
        self.reset.setVisible(self.subject.width() >= 640)
        self.expand.setVisible(self.dedicated)
        self.expand.setText("还原" if self.isFullScreen() else "全屏")
        self.tools.layout().activate()
        width = self.tools.sizeHint().width()
        self.tools.setGeometry(self.subject.width()-width-9, 8, width, 31)
        self.subject.reserve = width+16
        self.subject.update()

    def open_on(self, screen, dedicated):
        self.dedicated = dedicated
        available = screen.availableGeometry()
        size = C.QSize(min(1180, available.width()-36), min(750, available.height()-62))
        self.placement = C.QRect(available.topLeft()+C.QPoint(12, 8), size)
        self.winId()
        self.windowHandle().setScreen(screen)
        self.setGeometry(self.placement)
        if dedicated:
            self.showFullScreen()
        else:
            self.show()
        self.layout_tools()
        self.split.reset_layout()

    def toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
            self.setGeometry(self.placement)
        elif self.dedicated:
            self.placement = self.geometry()
            self.showFullScreen()
        self.layout_tools()
