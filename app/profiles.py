"""Operator material versions. One self-contained, immutable JSON per save."""
from __future__ import annotations

import csv
import io
import json
import math
import os
import re
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from release_profiles import RELEASE_PROFILES
from storage import atomic_write_text, move_exclusive


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config" / "config.json"
CONFIG_TEMPLATE = DEFAULT_CONFIG.with_name("defaults.json")
BUILTIN_PROFILES = ("original", "demo20")
CONFIG_FIELDS = {
    "active_profile", "batch", "fullscreen", "window_size", "white_s", "yellow_s", "green_s",
    "delay_ms", "inter_trial_s", "question_gap_s", "response_timeout_s", "rest_every",
    "rest_s", "repeats", "randomize", "seed_salt", "timing_tolerance_s",
    "include_irritation", "grouping_draft", "reverse_order",
}
CHANNELS = range(1, 13)
SLOTS = range(1, 7)
ROLES = {"odor": "评分气味", "clean_air": "清洁空气", "empty": "空瓶"}
FIELDS = {"operator_label": "材料名称", "concentration": "浓度", "unit": "单位",
          "odor_id": "材料编号", "solvent": "溶剂", "lot": "批号",
          "onset_delay_ms": "实测延迟 (ms)", "notes": "备注"}


def portable_settings(path):
    """Only portable experiment settings survive initialization or packaging."""
    original = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(original, dict):
        raise ValueError(f"{path.name} 应为 JSON 对象。")
    config = {key: value for key, value in original.items() if key in CONFIG_FIELDS}
    config.update(execute_hardware=False, mapping_confirmed=False, delay_calibrated=False, port=None)
    return config


def ensure_local_config(path=DEFAULT_CONFIG):
    """Called by launchers only. Never replace an existing local configuration."""
    if path.exists():
        return
    config = portable_settings(path.with_name("defaults.json"))
    if not config.get("active_profile") or not config.get("batch"):
        raise ValueError("defaults.json 缺少材料版本或批次，请恢复默认模板。")
    content = json.dumps(config, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    try:
        atomic_write_text(path, content, create_only=True)
    except FileExistsError:
        # A second launcher may have created it since the existence check.
        pass


def _box_id(index):
    """One-based A..Z, AA..AZ, BA.. labeling."""
    text = ""
    while index > 0:
        index, digit = divmod(index - 1, 26)
        text = chr(ord("A") + digit) + text
    return text


def _roman(index):
    text = ""
    for value, symbol in ((1000, "M"), (900, "CM"), (500, "D"), (400, "CD"),
                          (100, "C"), (90, "XC"), (50, "L"), (40, "XL"),
                          (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")):
        count, index = divmod(index, value)
        text += symbol * count
    return text


def make_box(index):
    if type(index) is not int or index < 1:
        raise ValueError("盒序号应为正整数。")
    key = _box_id(index)
    slots = []
    for n in SLOTS:
        role = "clean_air" if index % 2 == 0 and n == 6 else "empty"
        item = dict.fromkeys(FIELDS, "")
        item.update(slot=n, role=role, operator_label=ROLES[role])
        slots.append(item)
    return dict(box_id=key, name=f"{key} 盒", slots=slots)


def auto_batches(boxes):
    if not boxes or len(boxes) % 2:
        raise ValueError("每批必须连接两个六位盒。")
    return [dict(batch=_roman(i // 2 + 1), left=boxes[i]["box_id"], right=boxes[i+1]["box_id"])
            for i in range(0, len(boxes), 2)]


def blank_profile(count=20):
    if type(count) is not int or count < 1:
        raise ValueError("材料数量应为正整数。")
    return from_materials([{} for _ in range(count)])


def from_materials(materials):
    """Build an editable draft. Keep explicit IDs when adding or moving a row."""
    if not isinstance(materials, list) or not materials or not all(isinstance(m, dict) for m in materials):
        raise ValueError("请至少填写一种气味材料。")
    used = {_text(row.get("odor_id", ""), "材料编号").casefold() for row in materials}
    boxes = [make_box(i+1) for i in range(2 * ((len(materials) + 10) // 11))]
    next_id = 1
    for i, row in enumerate(materials):
        position = i + i // 11  # skip every CH12
        item = boxes[position // 6]["slots"][position % 6]
        item.update({key: row.get(key, "") for key in FIELDS})
        item["role"] = "odor"
        if not item["odor_id"].strip():
            next_id = max(next_id, i + 1)
            while f"m{next_id:03}" in used:
                next_id += 1
            item["odor_id"] = f"M{next_id:03}"
            next_id += 1
    return dict(name="", notes="", boxes=boxes, batches=auto_batches(boxes))


def materials(profile):
    """Return independent material records in box order, once per physical bottle."""
    return [{key: item.get(key, "") for key in FIELDS}
            for box in profile["boxes"] for item in box["slots"] if item["role"] == "odor"]


def layout(profile, batch):
    """Resolve one batch to physical valves and version-independent bottle coordinates."""
    for index, pair in enumerate(profile["batches"]):
        if pair["batch"] == batch:
            break
    else:
        raise ValueError(f"找不到批次 {batch}，请重新选择。")
    boxes = {b["box_id"]: b for b in profile["boxes"]}
    rows = []
    start = index * 11
    for side, offset in (("left", 0), ("right", 6)):
        key = pair[side]
        if key and key not in boxes:
            raise ValueError(f"{batch} 批指定的味源盒 {key} 不存在。")
        box = boxes[key] if key else dict(name="未接盒", slots=[
            dict(slot=n, role="disabled", **dict.fromkeys(FIELDS, "")) for n in SLOTS])
        for item in box["slots"]:
            channel = offset + item["slot"]
            number = start + channel if item["role"] == "odor" and profile.get("schema") != 2 else ""
            rows.append(dict(item, channel=channel, batch=batch, box_id=key, box_name=box["name"],
                             bottle_id=f'{key}{item["slot"]}' if key else "", material_number=number))
    return rows


def connection_summary(profile, batch):
    rows = layout(profile, batch)
    air = next((f'CH{r["channel"]}' for r in rows if r["role"] == "clean_air"), "无")
    count = sum(r["role"] == "odor" for r in rows)
    return (f'CH1–6  {rows[0]["box_name"]}     |     CH7–12  {rows[6]["box_name"]}'
            f'     |     评分 {count} 路     清洁空气 {air}')


def _text(value, title):
    if not isinstance(value, str) or any(ord(char) < 32 for char in value):
        raise ValueError(f"{title}应为单行文本。")
    return value.strip()


def _profile_folder(config_path, deleted):
    folder = Path(config_path).parent / "profiles"
    return folder / "已删除" if deleted else folder


def valid_profile_id(profile_id):
    return isinstance(profile_id, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", profile_id) is not None


def profile_path(config_path, profile_id, *, deleted=False):
    if not valid_profile_id(profile_id):
        raise ValueError("材料版本 ID 无效，请从版本列表选择。")
    return _profile_folder(config_path, deleted) / (profile_id + ".json")


def _slot(row, slot, box_name, ids, legacy):
    title = f"{box_name} 第 {slot} 位"
    if not isinstance(row, dict) or type(row.get("slot")) is not int or row["slot"] != slot:
        raise ValueError(f"请检查 {title} 的顺序或重复位置。")
    role = row.get("role")
    if not isinstance(role, str) or (role not in ROLES and not (legacy and role == "disabled")):
        raise ValueError(f"{title} 用途无效。")
    if not legacy and set(row) - FIELDS.keys() - {"slot", "role"}:
        raise ValueError(f"{title} 含手动指定的通道或未知字段。请从材料列表重新生成。")
    item = {key: _text(row.get(key, ""), f"{title} {label}") for key, label in FIELDS.items()}
    item.update(slot=slot, role=role)
    if role == "odor":
        if not item["operator_label"]:
            raise ValueError(f"请填写 {title} 的材料名称。")
        if not legacy and item["operator_label"] in ("清洁空气", "空瓶", "停用"):
            raise ValueError(f"{title} 请填写实际气味名称。CH12 清洁空气与末批空瓶会自动安排。")
        key = item["odor_id"].casefold()
        if not key or key in ids:
            raise ValueError(f"{title} 的材料编号须填写且在评分气味中唯一。")
        ids.add(key)
    if item["onset_delay_ms"]:
        try:
            delay = float(item["onset_delay_ms"])
        except ValueError:
            delay = -1
        if not math.isfinite(delay) or delay < 0:
            raise ValueError(f"{title} 的延迟须是非负毫秒数，或留空使用全局值。")
    return item


def validate_profile(profile):
    """Check the exact physical layout before saving or using a version."""
    if not isinstance(profile, dict):
        raise ValueError("材料文件格式错误。")
    schema = profile.get("schema", 3)
    if type(schema) is not int or schema not in (2, 3):
        raise ValueError("材料版本格式不受支持。")
    legacy = schema == 2
    result = {key: _text(profile.get(key, ""), title) for key, title in
              (("name", "版本名"), ("notes", "版本说明"))}
    if not result["name"]:
        raise ValueError("请填写版本名称。")
    for key, title in (("boxes", "味源盒"), ("batches", "批次")):
        if not isinstance(profile.get(key), list) or not profile[key] or not all(
                isinstance(entry, dict) for entry in profile[key]):
            raise ValueError(f"请至少配置一个有效的{title}。")
        result[key] = []
    ids, box_ids, box_names, batch_names = set(), set(), set(), set()
    for box in profile["boxes"]:
        key = _text(box.get("box_id", ""), "味源盒编号")
        name = _text(box.get("name", ""), "味源盒名称")
        if not key or not name or key in box_ids or name.casefold() in box_names:
            raise ValueError(f"味源盒编号和名称均须填写且唯一，请核对 {key} {name}。")
        box_ids.add(key)
        box_names.add(name.casefold())
        if not isinstance(box.get("slots"), list) or len(box["slots"]) != 6:
            raise ValueError(f"{name} 须有六个位置。")
        result["boxes"].append(dict(box_id=key, name=name, slots=[
            _slot(item, n, name, ids, legacy) for n, item in zip(SLOTS, box["slots"])]))
    if not legacy:
        # Compare with the sole allowed packing, never silently fix an edited
        # file that could have described a different physical connection.
        expected = from_materials(materials(result))
        if result["boxes"] != expected["boxes"] or profile["batches"] != expected["batches"]:
            raise ValueError("请按序自动排批。每批两盒，CH1–11 连续安排气味，末批余位为空瓶，CH12 固定清洁空气。")
        result["batches"] = expected["batches"]
        return result
    # Schema 2 can be inspected and copied. Retain the historical pairings.
    for item in profile["batches"]:
        batch = _text(item.get("batch", ""), "批次")
        if not re.fullmatch(r"[\w-]{1,24}", batch) or batch.casefold() in batch_names:
            raise ValueError(f"批次名称须唯一且使用 1–24 个汉字、字母、数字、下划线或短横线。请核对 {batch}。")
        batch_names.add(batch.casefold())
        left, right = (_text(item.get(k, ""), "味源盒编号") for k in ("left", "right"))
        if left == right:
            raise ValueError(f"{batch} 批须接入一至两个不同的味源盒。")
        result["batches"].append(dict(batch=batch, left=left, right=right))
        rows = layout(result, batch)
        if sum(r["role"] == "clean_air" for r in rows) > 1:
            raise ValueError(f"{batch} 批只允许一路清洁空气，请检查两个盒子的设置。")
        if not any(r["role"] == "odor" for r in rows):
            raise ValueError(f"{batch} 批请至少选择一路评分气味。")
    return result


def load_profile(config_path, profile_id, *, deleted=False):
    path = profile_path(config_path, profile_id, deleted=deleted)
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    profile = validate_profile(raw)
    if raw.get("id") != profile_id or "schema" not in raw:
        raise ValueError(f"{path.name} 的材料版本 ID 或格式不匹配。")
    profile.update(id=profile_id, schema=raw["schema"], saved_at=_text(raw.get("saved_at", ""), "版本日期"),
                   based_on=raw.get("based_on"))
    return profile


def list_profiles(config_path, *, deleted=False):
    versions, errors = [], []
    folder = _profile_folder(config_path, deleted)
    for path in sorted(folder.glob("*.json"), reverse=True):
        if ".recovery_" in path.name:
            continue
        try:
            versions.append(load_profile(config_path, path.stem, deleted=deleted))
        except (OSError, ValueError) as exc:
            errors.append(f"{path.name}  {exc}")
    return versions, errors


def save_profile(config_path, draft):
    profile = validate_profile(draft)
    if draft.get("schema") == 2:
        raise ValueError("旧版接线仅供查看，请先复制材料并按每批 11 个气味重新排批。")
    now = datetime.now().astimezone()
    profile.update(id=now.strftime("v%Y%m%d_%H%M%S_") + uuid4().hex[:8],
                   schema=3, saved_at=now.isoformat(timespec="seconds"), based_on=draft.get("id"))
    path = profile_path(config_path, profile["id"])
    if path.exists() or profile_path(config_path, profile["id"], deleted=True).exists():
        raise FileExistsError(path)
    atomic_write_text(path, json.dumps(profile, ensure_ascii=False, indent=2) + "\n", create_only=True)
    return profile


def _release_profile(key):
    """Rebuild only the approved rows, without private notes or source history."""
    spec = RELEASE_PROFILES[key]
    profile = from_materials([dict(odor_id=code, operator_label=label, concentration=dose)
                              for code, label, dose in spec["rows"]])
    profile.update(id=key, schema=3, name=spec["name"], saved_at=spec["saved_at"], based_on=None)
    return profile


def is_release_profile(profile):
    key = profile["id"]
    if key not in RELEASE_PROFILES:
        return False
    expected = _release_profile(key)
    return all(profile.get(k) == expected[k] for k in ("schema", "name", "saved_at", "boxes", "batches"))


def release_omitted(config_path, key):
    # 03 carries only a skip marker for a deleted public list, never the bin.
    return (os.path.lexists(profile_path(config_path, key, deleted=True))
            or os.path.lexists(_profile_folder(config_path, False) / (".skip-" + key)))


def install_release_profiles(config_path=DEFAULT_CONFIG):
    """Add missing public lists on launch, including upgrades with an existing config."""
    errors = []
    for key in RELEASE_PROFILES:
        try:
            if os.path.lexists(profile_path(config_path, key)):
                continue
            deleted = profile_path(config_path, key, deleted=True)
            if os.path.lexists(deleted):
                continue
            if release_omitted(config_path, key):
                # A migration package can carry an opt-out marker. Make
                # the public layout restorable without copying a private bin.
                if deleted.parent.resolve() != deleted.parent.absolute():
                    raise ValueError("已删除目录含有链接，请核对路径。")
                atomic_write_text(deleted, json.dumps(_release_profile(key), ensure_ascii=False,
                                                      indent=2) + "\n", create_only=True)
                continue
            import_record_profile(config_path, _release_profile(key), key)
        except FileExistsError:
            # Another console may have installed it in the meantime.
            pass
        except (ValueError, OSError) as exc:
            errors.append(f'{RELEASE_PROFILES[key]["name"]}  {exc}')
    return errors


def import_record_profile(config_path, snapshot, version_id):
    """Opt in to reuse a saved layout, with its exact ID and no workstation settings."""
    if (not isinstance(snapshot, dict) or snapshot.get("schema") != 3
            or snapshot.get("id") != version_id or not valid_profile_id(version_id)
            or version_id.casefold() in BUILTIN_PROFILES
            or re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", version_id, re.I)):
        raise ValueError("此记录没有可导入的完整自建材料表。")
    profile = validate_profile(snapshot)
    base = snapshot.get("based_on")
    profile.update(id=version_id, schema=3, saved_at=_text(snapshot.get("saved_at", ""), "版本日期"),
                   based_on=base if valid_profile_id(base) else None)
    path = profile_path(config_path, version_id)
    if path.parent.resolve() != path.parent.absolute() or path.is_symlink():
        raise ValueError("材料目录含有链接，请检查保存位置。")
    if profile_path(config_path, version_id, deleted=True).exists():
        raise ValueError("此 ID 已在「已删除」中，请在「管理材料版本」核对并恢复。")
    if path.exists():
        local = load_profile(config_path, version_id)
        # An original snapshot may retain its private version note and parent ID.
        # Only accept that difference when both match the published layout in full.
        if local != profile and not (is_release_profile(local) and is_release_profile(profile)):
            raise ValueError("本机已有同 ID 的不同材料表，未覆盖。请核对采集时的材料。")
        return False
    atomic_write_text(path, json.dumps(profile, ensure_ascii=False, indent=2) + "\n", create_only=True)
    return True


def activate_profile(config_path, profile_id):
    path = Path(config_path)
    profile = load_profile(path, profile_id)
    if profile["schema"] != 3:
        raise ValueError("旧版接线仅供查看，请先复制为新版本。")
    cfg = json.loads(path.read_text(encoding="utf-8-sig"))
    if cfg.get("active_profile") != profile_id:
        cfg.update(active_profile=profile_id, batch=profile["batches"][0]["batch"],
                   execute_hardware=False, mapping_confirmed=False,
                   delay_calibrated=False)
        atomic_write_text(path, json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")


def active_profile_id(config_path):
    cfg = json.loads(Path(config_path).read_text(encoding="utf-8-sig"))
    if not isinstance(cfg, dict) or not isinstance(cfg.get("active_profile"), str):
        raise ValueError("本机配置缺少当前版本，请检查 config.json。")
    return cfg["active_profile"]


def move_profile(config_path, profile, *, restore=False):
    """Move one saved table in or out of the local bin. Never modify a session."""
    config = Path(config_path)
    key = profile["id"]
    source = profile_path(config, key, deleted=restore)
    target = profile_path(config, key, deleted=not restore)
    if key.casefold() in BUILTIN_PROFILES:
        raise ValueError("内置材料表不能删除或替换。")
    for path in (source, target):
        if path.resolve() != config.parent.resolve() / path.relative_to(config.parent):
            raise ValueError("材料表或其目录是链接，请检查文件位置。")
    if os.path.lexists(target):
        raise ValueError("目标位置已有相同版本 ID，未覆盖任何文件。")
    if load_profile(config, key, deleted=restore) != profile:
        raise ValueError("材料表已在其他位置修改，请重新打开版本管理后再核对。")

    active = active_profile_id(config)
    target.parent.mkdir(exist_ok=True)
    move_exclusive(source, target)
    if not restore and active == key:
        try:
            activate_profile(config, "original")
        except (OSError, ValueError):
            move_exclusive(target, source)
            raise


def material_table(profile, batch=None):
    """Excel-readable operator sheet, separate from the authoritative JSON."""
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["版本 ID", "版本名称", "批次", "通道", "盒编号", "味源盒", "盒内位置",
                     "瓶号", "材料序号", "用途",
                     *FIELDS.values(), "版本说明"])
    for name in ([batch] if batch else [b["batch"] for b in profile["batches"]]):
        for row in layout(profile, name):
            cells = [profile["id"], profile["name"], name, f'CH{row["channel"]}', row["box_id"],
                     row["box_name"], str(row["slot"]), row["bottle_id"], str(row["material_number"]),
                     ROLES.get(row["role"], "停用"),
                     *(row[key] for key in FIELDS), profile["notes"]]
            writer.writerow(["'" + cell if cell.startswith(("=", "+", "-", "@")) else cell for cell in cells])
    return stream.getvalue()
