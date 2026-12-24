"""Configuration, trial order, and provisional grouping; no GUI or serial imports."""
from __future__ import annotations

import csv
import hashlib
import json
import math
import random
from pathlib import Path

from profiles import CHANNELS, layout, load_profile

OPEN_COMMANDS = dict(enumerate([1, 2, 3, 4, 5, 6, 7, 8, 9, 0x10, 0x11, 0x12], 1))
CLOSE_COMMANDS = dict(enumerate([0x21, 0x22, 0x23, 0x24, 0x25, 0x26,
                                 0x27, 0x28, 0x29, 0x30, 0x31, 0x32], 1))
ALL_CLOSE = 0x6F
MEMORY_KINDS = [
    ("specific", "想起了一次具体的亲身经历"),
    ("general", "想起反复发生或概括的亲身经历"),
    ("recognition", "只是知道气味是什么，或有一般联想"),
    ("none", "没有想起相关经历或联想"),
    ("uncertain", "不确定"),
]
ODOR_QUESTIONS = [
    ("odor_intensity", "您认为这个气味的强烈程度是多少？",
     ["非常弱", "比较弱", "有点弱", "中等", "有点强", "比较强", "非常强"]),
    ("odor_pleasantness", "您觉得这个气味好闻吗？",
     ["非常不好闻", "比较不好闻", "有点不好闻", "中性", "有点好闻", "比较好闻", "非常好闻"]),
    ("odor_arousal", "这个气味让您感到平静还是兴奋？",
     ["非常平静", "比较平静", "有点平静", "中性", "有点兴奋", "比较兴奋", "非常兴奋"]),
    ("odor_familiarity", "气味有多熟悉？",
     ["非常不熟悉", "比较不熟悉", "有点不熟悉", "一般", "有点熟悉", "比较熟悉", "非常熟悉"]),
]
MEMORY_QUESTIONS = [
    ("memory_pleasantness", "请评价回忆这段经历及其情境时，感到愉快的程度。",
     ["非常不愉快", "有点不愉快", "中性", "有点愉快", "非常愉快"]),
    ("memory_vividness", "请评价这段记忆情境的生动程度。",
     ["完全不生动", "有点生动", "中等生动", "非常生动", "极其生动"]),
    ("memory_reexperiencing", "您在多大程度上感觉仿佛被带回到了事件发生的时刻？",
     ["完全没有", "有一点", "中等程度", "很大程度", "完全如此"]),
    ("memory_emotional_intensity", "这段与气味相关的记忆在情绪上有多强烈？",
     ["完全不强烈", "有点强烈", "中等强烈", "非常强烈", "极其强烈"]),
]
IRRITATION_QUESTION = ("odor_irritation", "这个气味带来的刺鼻、灼热或刺激感有多强？",
                       ["完全没有", "很弱", "较弱", "中等", "较强", "很强", "极强"])


DEFAULT_AIRFLOW = 3


def number(value, name, minimum=0.0, strictly_positive=False):
    if isinstance(value, bool):
        raise ValueError(f"{name} 必须是数值。")
    try:
        result = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} 必须是数值。") from None
    if not math.isfinite(result) or result < minimum or (strictly_positive and result == 0):
        raise ValueError(f"{name} 数值超出允许范围。")
    return result


def unmapped_channels(cfg, odors):
    used = {row["channel"] for row in odors}
    if cfg["clean_air_channel"] is not None:
        used.add(cfg["clean_air_channel"])
    return sorted(used - (OPEN_COMMANDS.keys() & CLOSE_COMMANDS.keys()))


def load_protocol(config_path, execute_override=None, overrides=None, validate_hardware=True,
                  profile_id=None):
    path = Path(config_path).resolve()
    cfg = json.loads(path.read_text(encoding="utf-8-sig"))
    profile = None
    if "active_profile" in cfg or profile_id is not None:
        profile = load_profile(path, profile_id if profile_id is not None else cfg["active_profile"])
        if profile["schema"] != 3:
            raise ValueError("旧表布置与固定 CH12 方案不同。请先复制为新版本，按新安装表重新核对接管。")
        if profile["id"] != cfg.get("active_profile") or not cfg.get("batch"):
            cfg["batch"] = profile["batches"][0]["batch"]
        # Versioned runs always require a fresh operator decision to drive valves.
        cfg.update(execute_hardware=False, mapping_confirmed=False, delay_calibrated=False)
    cfg.update(overrides or {})
    # Operator-entered metadata only. No valve, flow or timing commands.
    cfg["airflow_l_min"] = number(cfg.get("airflow_l_min", DEFAULT_AIRFLOW), "气流量（L/min）",
                                  strictly_positive=True)
    if profile:
        connected = layout(profile, cfg["batch"])
        air = next((r["channel"] for r in connected if r["role"] == "clean_air"), None)
        cfg.update(material_profile=profile, active_profile=profile["id"],
                   clean_air_channel=air)
    for key in ("execute_hardware", "mapping_confirmed", "fullscreen", "randomize",
                "include_irritation", "delay_calibrated"):
        if not isinstance(cfg[key], bool):
            raise ValueError(f"{key} 必须是 true 或 false。")
    if execute_override is not None:
        cfg["execute_hardware"] = execute_override
    for key in ("white_s", "yellow_s", "green_s", "inter_trial_s",
                "question_gap_s", "response_timeout_s", "rest_s", "timing_tolerance_s",
                "delay_ms"):
        cfg[key] = number(cfg[key], key, strictly_positive=key in ("white_s", "yellow_s", "green_s"))
    for key in ("repeats", "rest_every"):
        v = number(cfg[key], key, minimum=1 if key == "repeats" else 0)
        if int(v) != v:
            raise ValueError(f"{key} 必须是整数。")
        cfg[key] = int(v)
    air = cfg.get("clean_air_channel")
    if type(air) is not int or air != 12:
        raise ValueError("clean_air_channel 必须是 CH12 清洁空气。气味只能使用 CH1–11。")
    rules = cfg["grouping_draft"]
    for key in ("positive_min", "negative_max", "familiar_min", "unfamiliar_max", "irritation_max"):
        v = number(rules[key], key, minimum=1)
        if v > 7 or int(v) != v:
            raise ValueError(f"{key} 必须是 1–7 的整数。")
        rules[key] = int(v)
    if rules["negative_max"] >= rules["positive_min"] or rules["unfamiliar_max"] >= rules["familiar_min"]:
        raise ValueError("正负效价或高低熟悉度的分界不能重叠。")
    for key in ("memory_positive_min", "memory_negative_max"):
        v = number(rules[key], key, minimum=1)
        if v > 5 or int(v) != v:
            raise ValueError(f"{key} 必须是 1–5 的整数。")
        rules[key] = int(v)
    if rules["memory_negative_max"] >= rules["memory_positive_min"]:
        raise ValueError("记忆效价分界不能重叠。")
    if profile:
        rows = [dict(row, batch=cfg["batch"], profile_id=profile["id"], profile_name=profile["name"])
                for row in connected if row["role"] == "odor"]
    else:
        # Explicit --config pointing at a v1 experiment remains supported.
        odors_path = path.parent / cfg["odors_file"]
        with odors_path.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            if "onset_delay_ms" not in (reader.fieldnames or []):
                raise ValueError("气味表延迟列应为 onset_delay_ms（毫秒）；旧的秒数请乘以 1000 后迁移。")
            rows = [r for r in reader if r["batch"] == str(cfg["batch"])]
    if not rows:
        raise ValueError("当前 batch 没有气味。")
    ids, channels = set(), set()
    for row in rows:
        row["odor_id"] = row["odor_id"].strip()
        if not row["odor_id"] or row["odor_id"] in ids:
            raise ValueError("同一批次 odor_id 必须非空且唯一。")
        ids.add(row["odor_id"])
        channel = number(row["channel"], "channel", minimum=1)
        if int(channel) != channel or int(channel) not in CHANNELS:
            raise ValueError("channel 必须是 1–12 的整数。")
        row["channel"] = int(channel)
        if row["channel"] in channels or row["channel"] == air:
            raise ValueError("同一批次的气味通道必须唯一，且不能占用清洁空气通道。")
        channels.add(row["channel"])
        override_ms = row.get("onset_delay_ms", "").strip()
        row["delay_source"] = "channel_override" if override_ms else "global_delay_ms"
        row["delay_calibrated"] = True if override_ms else cfg["delay_calibrated"]
        row["effective_delay_ms"] = number(override_ms, "onset_delay_ms") if override_ms else cfg["delay_ms"]
        row["onset_delay_s"] = row["effective_delay_ms"] / 1000.0
        if row["onset_delay_s"] > cfg["yellow_s"]:
            raise ValueError(f'CH{row["channel"]} 延迟 {row["effective_delay_ms"]:g} ms 超过黄色阶段，请把黄色准备设为至少 {row["onset_delay_s"]:g} 秒。')
    if cfg["execute_hardware"] and validate_hardware:
        missing = unmapped_channels(cfg, rows)
        if missing:
            names = "、".join(f"CH{ch}" for ch in missing)
            raise ValueError(f"{names} 没有已核实的开关阀指令，只能演示。请核对设备型号及指令表。")
        if not cfg["mapping_confirmed"]:
            raise ValueError("真实运行前，请核对瓶子与通道并勾选确认（mapping_confirmed）。")
        if not all(r["delay_calibrated"] for r in rows):
            raise ValueError("真实运行前，须确认全局 delay_ms 为实测值，或填写各通道实测 onset_delay_ms。")
        if not cfg["fullscreen"]:
            raise ValueError("真实运行须将 fullscreen 设为 true。")
    cfg["config_path"] = str(path)
    return cfg, rows


def trial_order(odors, participant, mode, cfg):
    seed = int.from_bytes(hashlib.sha256(
        f'{participant}|{mode}|{cfg["batch"]}|{cfg["seed_salt"]}'.encode("utf-8")).digest()[:8], "big")
    rng = random.Random(seed)
    ordered = []
    for repeat in range(1, cfg["repeats"] + 1):
        block = [dict(odor, repeat=repeat) for odor in odors]
        if cfg["randomize"]:
            rng.shuffle(block)
            if ordered and len(block) > 1 and ordered[-1]["odor_id"] == block[0]["odor_id"]:
                block[0], block[1] = block[1], block[0]
        ordered.extend(block)
    return seed, ordered


def timing_plan(yellow_on, delay, cfg):
    green = yellow_on + cfg["yellow_s"]
    return {"green_target_s": green, "valve_target_s": green - delay,
            "close_target_s": green + cfg["green_s"]}


def provisional_group(row, cfg):
    """Exploratory labels only. Never treats timeout/uncertainty as no memory."""
    if row.get("mode") != "memory":
        return "", "dimensions_only"
    if row.get("status") != "completed":
        return "", "incomplete_trial"
    if not row.get("timing_pass"):
        return "", "timing_review"
    required = ["odor_intensity", "odor_pleasantness", "odor_arousal", "odor_familiarity", "memory_kind"]
    if cfg["include_irritation"]:
        required.append("odor_irritation")
    if any(row.get(k) in (None, "") for k in required):
        return "", "missing_response"
    rules = cfg["grouping_draft"]
    if cfg["include_irritation"] and row["odor_irritation"] > rules["irritation_max"]:
        return "", "irritation_review"
    pleasant = row["odor_pleasantness"]
    valence = "positive" if pleasant >= rules["positive_min"] else "negative" if pleasant <= rules["negative_max"] else ""
    if not valence:
        return "", "neutral_odor"
    kind, familiar = row["memory_kind"], row["odor_familiarity"]
    if kind == "specific" and familiar >= rules["familiar_min"]:
        memory_pleasant = row.get("memory_pleasantness")
        if memory_pleasant in (None, ""):
            return "", "missing_memory_valence"
        # The 1–5 memory scale has its own midpoint, separately from odor valence.
        if not ((valence == "positive" and memory_pleasant >= rules["memory_positive_min"]) or
                (valence == "negative" and memory_pleasant <= rules["memory_negative_max"])):
            return "", "odor_memory_valence_mismatch"
        return f"provisional_{valence}_specific_memory", "self_report_needs_researcher_review"
    if kind in ("none", "recognition") and familiar <= rules["unfamiliar_max"]:
        return f"provisional_{valence}_low_familiar_no_memory", "needs_matching_review"
    return "", "general_uncertain_or_familiarity_mismatch"
