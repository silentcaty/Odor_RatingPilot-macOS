"""Explain saved timing flags without rescoring trials or using today's settings."""
from __future__ import annotations

from dataclasses import dataclass
import sys


@dataclass(frozen=True)
class TimingReview:
    title: str
    location: str
    reason: str
    context: str
    breakdown: tuple = ()


# These are the five checks in presentation.present_odor. A late screen
# refresh can explain an offset, but is not an additional pass/fail rule.
_CHECKS = (
    ("estimated_arrival_minus_green_s", "估计气味到达比绿十字", "早", "晚"),
    ("valve_open_lateness_s", "开阀指令比计划", "早", "晚"),
    ("valve_close_lateness_s", "关阀指令比计划", "早", "晚"),
    ("valve_close_completion_lateness_s", "关阀写入完成比计划", "早", "晚"),
    ("green_visual_duration_error_s", "绿十字显示时间比计划", "短", "长"),
)


def _seconds(value):
    # Malformed optional evidence must not invalidate an otherwise usable score.
    if type(value) in (int, float) and abs(value) < sys.float_info.max / 2000:
        return value


def _ms(seconds):
    value = abs(seconds) * 1000
    if 0 < value < .01:
        return "<0.01 ms"
    return f"{value:.2f}".rstrip("0").rstrip(".") + " ms"


def _breakdown(trial):
    """Describe observed intervals only. Never infer them from older snapshots."""
    target, draw, ready, start, end, request, onset = (
        _seconds(trial.get("green_" + key + "_s")) for key in
        ("target", "draw_start", "draw_end", "wait_start", "wait_end", "flip_request", "on"))
    if (None in (target, draw, ready, start, end, request, onset)
            or not 0 <= draw <= ready <= start <= end <= request <= onset
            or not 0 <= target <= end):
        return ()

    # The drawing and serial switch normally finish before the deadline.
    # Count just the part after the target, without double-counting work.
    ready_text = "准时完成"
    if ready != target:
        ready_text = ("提前 " if ready < target else "晚 ") + _ms(target - ready) + " 完成"
    redraw = _seconds(trial.get("green_redraw_end_s"))
    lines = [f"绿十字绘制用时 {_ms(ready - draw)}，{ready_text}"
             + ("，窗口大小变化后重新绘制" if redraw is not None else "")]
    stages = []
    if start > target:
        stages.append(("开始等待时已晚", start - target))
    stages.extend((("等待超出", end - max(target, start)),
                   ("等待结束到提交", request - end),
                   ("提交到刷新回调", onset - request)))
    lines.append("    ·    ".join(label + " " + _ms(delta) for label, delta in stages))
    other = []
    for label, first, last in (
            ("切到气味", "valve_on_switch_start_s", "valve_on_switch_end_s"),
            ("结束送味", "valve_off_switch_start_s", "valve_off_switch_end_s"),
            ("评分页切换", "ratings_start_s", "ratings_on_s")):
        a, b = _seconds(trial.get(first)), _seconds(trial.get(last))
        if a is not None and b is not None and 0 <= a <= b:
            other.append(label + " " + _ms(b - a))
    if other:
        lines.append("电脑端用时    " + "    ·    ".join(other))
    return tuple(lines)


def _explain(trial, config):
    tolerance = _seconds(config.get("timing_tolerance_s"))
    known = tolerance is not None and tolerance >= 0
    reasons, context = [], []
    alignment_failed = False
    for key, label, early, late in _CHECKS:
        delta = _seconds(trial.get(key))
        if delta is None or delta == 0:
            continue
        description = label + (early if delta < 0 else late) + " " + _ms(delta)
        if known and abs(delta) > tolerance:
            if _ms(delta) == _ms(tolerance):
                description += "（未取整的偏差略超容差）"
            reasons.append(description)
            if key == "estimated_arrival_minus_green_s":
                alignment_failed = True
        elif key == "estimated_arrival_minus_green_s" and not known:
            context.append(description)
    context.append("当次容差 ±" + _ms(tolerance) if known else "未保存当次容差")
    if alignment_failed:
        target = _seconds(trial.get("green_target_s"))
        actual = _seconds(trial.get("green_on_s"))
        if target is not None and actual is not None and actual != target:
            context.append("绿十字比计划" + ("晚 " if actual > target else "早 ") + _ms(actual-target))
        opened = _seconds(trial.get("valve_open_lateness_s"))
        if opened is not None and abs(opened) <= tolerance:
            context.append("开阀指令偏差 " + _ms(opened))
    if not reasons:
        reasons.append("当次记录标为需复核，请在采集电脑核对原始时序")
    return "，".join(reasons), "    ·    ".join(context)


def timing_review(trial, config, item=None, *, location=None):
    """Use the actual trial number, never the row index or material number."""
    if trial.get("timing_pass") is not False:
        return None
    item = item or {}

    def value(key):
        saved = trial.get(key)
        if saved in (None, ""):
            saved = item.get(key)
        return str(saved).strip() if saved is not None else ""

    number = trial.get("trial")
    prefix = f"第 {number} 个试次" if type(number) is int and number > 0 else "未记录试次号"
    code, bottle, channel = location or (value("odor_id"), value("bottle_id"), value("channel"))
    name = value("operator_label") or code or "未记录气味名称"
    dose = value("concentration")
    if dose:
        dose += value("unit")
    title = prefix + "    ·    " + (name + " " + dose).strip()
    details = []
    if code and code != name:
        details.append(code)
    if bottle:
        details.append("瓶位 " + bottle)
    if channel:
        ch = str(channel).upper()
        details.append(ch if ch.startswith("CH") else "CH" + ch)
    reason, context = _explain(trial, config)
    return TimingReview(title, "    ·    ".join(details), reason, context, _breakdown(trial))
