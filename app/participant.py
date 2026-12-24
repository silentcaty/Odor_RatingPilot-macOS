"""Operator-only registration, separate from shareable experiment snapshots."""
from __future__ import annotations

import json
import re
from pathlib import Path

from storage import atomic_write_text


GENDERS = ("", "男", "女", "其他", "不愿透露")
LOCAL_FILE = "participant.local.json"


def normalize_participant(participant, name="", age="", gender=""):
    if not isinstance(participant, str) or not participant.strip():
        raise ValueError("请填写被试编号。")
    if not isinstance(name, str) or len(name.strip()) > 80 or not name.strip().isprintable():
        raise ValueError("姓名请填写一行，最多 80 个字符。")
    years = "" if age is None else str(age).strip()
    if years and (not re.fullmatch(r"\d{1,3}", years) or not 1 <= int(years) <= 120):
        raise ValueError("年龄请填 1–120 之间的整数（周岁），或留空。")
    if gender not in GENDERS:
        raise ValueError("请从列表中选择性别，或留空。")
    return dict(participant=participant.strip(), name=name.strip(),
                age=int(years) if years else None, gender=gender)


def has_details(info):
    return bool(info.get("name") or info.get("age") or info.get("gender"))


def decode_participant(raw, participant):
    info = json.loads(raw)
    if (not isinstance(info, dict) or set(info) != {"participant", "name", "age", "gender"}
            or info["participant"] != participant):
        raise ValueError("被试信息与本次编号不符。")
    return normalize_participant(**info)


def save_participant(folder, info):
    if has_details(info):
        atomic_write_text(Path(folder) / LOCAL_FILE, json.dumps(info, ensure_ascii=False, indent=2)
                          + "\n", create_only=True)


def read_participant(folder, participant):
    path = Path(folder) / LOCAL_FILE
    if path.is_symlink():
        raise ValueError("无法核实本次登记文件。")
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None
    return decode_participant(raw, participant)
