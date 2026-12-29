"""Exchange only versioned, completed experimental observations.

The wire format is one bounded gzip JSON document per run. No file names or
filesystem paths come from the transport. Rebuild the human-readable exports
from that document, never from arbitrary files in an experiment directory.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
from pathlib import Path
import re
import stat
from tempfile import TemporaryDirectory
from uuid import uuid4

from profiles import FIELDS, layout, material_table, valid_profile_id, validate_profile
from protocol import MEMORY_QUESTIONS, ODOR_QUESTIONS
from rating_stats import _material, _read_run
from records import (FLOW_NOTE, _one, matches_version, read_record, scan_real, valid_flow,
                     version_directory)
from storage import atomic_write_text, move_exclusive


_LIMIT = 16 * 1024 * 1024
_ODOR = set(FIELDS) | set("""
    channel batch profile_id profile_name box_id box_name slot bottle_id
    material_number role trial effective_delay_ms onset_delay_s delay_source
""".split())
_QUESTIONS = {key for key, _, _ in ODOR_QUESTIONS + MEMORY_QUESTIONS} | {"odor_irritation", "memory_kind"}
_TRIAL = _ODOR | _QUESTIONS | {key + "_timeout" for key in _QUESTIONS} | set("""
    participant mode status executed odor_ratings_confirmed timing_pass
    specific_memory_1_yes_0_no any_personal_memory_1_yes_0_no provisional_group
    group_review_reason questionnaire_duration_s completed_at white_on_s yellow_on_s
    green_on_s green_off_s odor_ratings_on_s estimated_arrival_minus_green_s
    valve_open_duration_s green_visual_duration_s
""".split())
_RESPONSE = _ODOR | set("""
    question_key question selected_label page_kind value timeout page_on_s confirmed
    first_choice_rt_s last_choice_rt_s confirm_rt_s selection_count submit_via
""".split())
_INVALID = (ValueError, TypeError, KeyError, AttributeError, csv.Error, RecursionError, OverflowError)


def _check_id(version):
    if not valid_profile_id(version) or re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", version, re.I):
        raise ValueError("请选择有效的材料版本。")


def _pick(row, fields):
    if not isinstance(row, dict):
        raise ValueError("实验记录格式异常。")
    return {k: v for k, v in row.items() if k in fields and type(v) in (int, bool, float, str, type(None))}


def _bytes(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")


def _digest(value):
    return hashlib.sha256(value).hexdigest()


def _profile(raw):
    # Keep the material definition, never the surrounding device configuration.
    result = validate_profile(raw)
    result.update(_pick(raw, {"id", "schema", "saved_at", "based_on"}))
    return result


def _link(path):
    # Comparing resolve() against absolute() would also reject ordinary
    # Windows short paths and macOS /var/folders temporary directories.
    return path.is_symlink() or bool(getattr(path.lstat(), "st_file_attributes", 0)
                                     & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _prepare(record, data=None):
    _check_id(record.version_id)
    if (record.simulated or not record.started or not re.fullmatch(r"[IVXLCDMAB]{1,24}", record.batch)
            or any(_link(p) for p in (record.folder, record.folder.parent, record.folder.parents[1]))
            or any(_link(p) for p in record.folder.glob("session*.json"))):
        raise ValueError("不是可同步的真实实验记录。")
    data, manifest = _read_run(record, data)
    if (data.get("status") not in ("completed", "error", "aborted")
            or data.get("started_at") != record.started
            or (data.get("protocol_version") == "odor_screening_v3" and not data.get("ended_at"))):
        raise ValueError("实验尚未结束。")
    payload = _pick(data, {"participant", "mode", "status", "started_at", "ended_at", "executed",
                           "saved_at", "protocol_version", "seed"})
    # New captures can be shared while signal annotation is still in progress.
    # Later signal-only writes must not change an already shared score snapshot.
    # Legacy immutable records keep their original saved_at.
    if "annotation_pending" in data and data.get("ended_at"):
        payload["saved_at"] = data["ended_at"]
    payload.update(profile_id=record.version_id, profile_name=record.name, batch=record.batch)
    if record.original_batch:
        payload["material_assignment"] = dict(source="operator", original_batch=record.original_batch)
    profile = (data.get("config") or {}).get("material_profile")
    if profile:
        profile = _profile(profile)
        if profile["id"] != record.version_id:
            raise ValueError("材料版本不一致。")
        payload["config"] = {"material_profile": profile}
    payload["odor_manifest"] = [_pick(item, _ODOR) for item in manifest.values()]
    payload["responses"] = [_pick(row, _RESPONSE) for row in data.get("responses", [])]
    trials = payload["trials"] = []
    for row in data["trials"]:
        if (row.get("practice") or row.get("is_practice") or row.get("synthetic_responses")
                or row.get("executed", True) is not True
                or any(row.get(k, payload[k]) != payload[k] for k in ("profile_id", "participant", "batch", "mode"))):
            raise ValueError("试次与本次实验不一致。")
        _material(row, manifest, record.batch)
        trials.append(_pick(row, _TRIAL))
    if not any(t.get("status") == "completed" for t in trials):
        raise ValueError("没有已完成的试次。")
    # Legacy assigned records may not include a full profile or a modern odor
    # code. Compare the physical channel, saved label and dose for each batch.
    def signature(rows):
        table = {}
        for r in rows:
            channel = r["channel"]
            values = tuple(_one(r.get(k)) for k in ("operator_label", "concentration", "unit"))
            if table.setdefault(channel, values) != values:
                raise ValueError("材料记录不一致。")
        return _digest(_bytes(sorted(table.items())))

    materials = signature(payload["odor_manifest"] or trials)
    raw = _bytes(payload)
    if len(raw) > _LIMIT:
        raise ValueError("实验快照超过大小限制。")
    meta = dict(identity=_digest(raw), materials=materials, batch=record.batch)
    # Flow is supplemental metadata. A later operator entry must not change
    # the digest of an already-synchronized immutable experimental record.
    if record.airflow_l_min is not None:
        meta["airflow_l_min"] = record.airflow_l_min
    if profile:
        if signature(r for r in layout(profile, record.batch) if r["role"] == "odor") != materials:
            raise ValueError("实验记录与材料表冲突。")
        meta["table"] = _digest(_bytes([profile["boxes"], profile["batches"]]))
    return record.run_key, meta, payload, raw


def sync_blocker(record, data=None):
    """Short local reason for operators. Always revalidate from disk at transfer time."""
    if record.simulated:
        return "演示记录"
    if not record.version_id:
        return "缺版本 ID"
    try:
        if not matches_version(record.folder.parents[1], record.version_id):
            return "核对目录"
        if record.missing_end:
            return "缺结束时间"
        if record.state == "未完成":
            return "尚未结束"
        if not record.completed:
            return "无完成试次"
        _prepare(record, data)
    except _INVALID + (OSError, IndexError):
        return "核对记录"
    return ""


def eligible(record):
    return not sync_blocker(record)


def _origin(root):
    # A random local code separates two sites using the same subject numbers
    # without exposing computer names, account names, or hardware identifiers.
    # A directory number survives a rename, but a copied folder normally
    # gets a new number. Only the random code is shared.
    path = root / f".odor-source-{root.stat().st_ino}"
    if path.is_symlink():
        raise ValueError("数据目录来源文件无效。")
    if not path.exists():
        try:
            atomic_write_text(path, uuid4().hex, create_only=True)
        except FileExistsError:
            pass
    value = path.read_text(encoding="utf-8")
    if not re.fullmatch(r"[0-9a-f]{32}", value):
        raise ValueError("数据目录来源编号损坏，请核对 .odor-source 文件。")
    return value


def _csv(path, rows):
    if not rows:
        return
    columns = list(dict.fromkeys(k for row in rows for k in row))
    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(columns)
        for item in rows:
            writer.writerow(["'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@"))
                             else v for v in (item.get(k) for k in columns)])


def _receive(stage, version, key, meta, blob, site):
    origin = meta["origin"]
    if (not re.fullmatch(r"[0-9a-f]{32}", origin) or not re.fullmatch(r"[0-9a-f]{64}", key)
            or len(blob) != meta["size"] or _digest(blob) != meta["sha256"]):
        raise ValueError("下载内容未通过校验。")
    with gzip.GzipFile(fileobj=io.BytesIO(blob)) as source:
        raw = source.read(_LIMIT + 1)
    if len(raw) > _LIMIT or _digest(raw) != meta["identity"]:
        raise ValueError("下载的实验快照损坏或过大。")
    folder = stage / key
    folder.mkdir()
    session = folder / "session.json"
    session.write_bytes(raw)
    record = read_record(folder)
    actual, checked, payload, clean = _prepare(record)
    if (record.version_id != version or actual != key or clean != raw
            or any(checked.get(k) != meta.get(k) for k in ("identity", "materials", "batch", "table"))):
        raise ValueError("下载内容与所选材料或记录不符。")
    if origin != site:
        payload["sync_origin"] = origin
    if "airflow_l_min" in meta:
        if not valid_flow(meta["airflow_l_min"]):
            raise ValueError("下载的气流量无效。")
        payload["airflow_l_min"] = meta["airflow_l_min"]
        for trial in payload["trials"]:
            trial["airflow_l_min"] = meta["airflow_l_min"]
    session.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    _csv(folder / "trials.csv", payload["trials"])
    _csv(folder / "responses.csv", payload["responses"])
    if payload.get("config"):
        sheet = material_table(payload["config"]["material_profile"], record.batch)
        (folder / "materials.csv").write_bytes(sheet.encode("utf-8-sig"))
    subject = re.sub(r"[^\w-]", "_", record.participant)[:24] + "_" + origin[:8]
    saved_at = payload.get("config", {}).get("material_profile", {}).get("saved_at")
    return folder, subject, "sync_" + key[:24], record.name, saved_at, record.started


def _directory(parent, name):
    path = parent / name
    path.mkdir(exist_ok=True)
    if path.is_symlink() or path.resolve() != path:
        raise ValueError("下载目标不能指向其他目录。")
    return path


def sync_version(root, version_id, remote, mode="both", progress=lambda _: None):
    """Merge by immutable session identity. Never replace or delete a saved run."""
    _check_id(version_id)
    if mode not in ("upload", "download", "both"):
        raise ValueError("未知同步选项。")
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    progress("正在核对本地记录和私有仓库…")
    index = remote.index(version_id)
    site = _origin(root)
    tables, batches = set(), {}

    def check_materials(meta):
        if meta.get("table"):
            tables.add(meta["table"])
        if (len(tables) > 1 or batches.setdefault(meta["batch"], meta["materials"]) != meta["materials"]):
            raise ValueError("同一版本 ID 的材料或浓度不一致，已停止同步，请核对材料表。")

    for meta in index.values():
        check_materials(meta)
    local, entries, origins, supplements = {}, {}, {}, {}
    name, skipped, duplicates = "", 0, 0
    for record in scan_real(root):
        if record.version_id != version_id:
            continue
        try:
            if not matches_version(record.folder.parents[1], version_id):
                raise ValueError("记录目录与版本不一致。")
            key, meta, _, raw = _prepare(record)
        except _INVALID:
            skipped += 1
            continue
        check_materials(meta)
        previous = local.get(key) or index.get(key)
        if previous and previous["identity"] != meta["identity"]:
            raise ValueError("同一被试、批次与开始时间的记录内容不同，已停止同步，未覆盖已有记录。")
        if previous and "airflow_l_min" in previous:
            flow = previous["airflow_l_min"]
            if not valid_flow(flow) or meta.get("airflow_l_min", flow) != flow:
                raise ValueError("同一次实验的气流量不一致或无效，已停止同步。")
            if mode != "upload" and key in index and record.airflow_l_min is None:
                supplements[record.folder] = dict(run_key=key, airflow_l_min=flow)
            meta["airflow_l_min"] = flow
        local[key] = meta
        if previous:
            if key in index and not record.origin and index[key]["origin"] != site:
                origins[key] = index[key]["origin"]
            if mode == "download" or "airflow_l_min" not in meta or "airflow_l_min" in previous:
                duplicates += 1
                continue
        if mode != "download":
            name = name or record.version
            blob = gzip.compress(raw, mtime=0)
            meta.update(origin=record.origin or site, sha256=_digest(blob), size=len(blob))
            entries[key] = (meta, blob)

    pending = [k for k in index if k not in local] if mode != "upload" else []
    with TemporaryDirectory(prefix=".odor-sync-", dir=str(root)) as temp:
        # Validate every download outside the visible record layout first.
        downloads = []
        for n, key in enumerate(pending, 1):
            progress(f"正在下载并校验第 {n} / {len(pending)} 份记录…")
            meta = index[key]
            blob = remote.download(version_id, key, meta)
            downloads.append(_receive(Path(temp), version_id, key, meta, blob, site))
        uploaded = 0
        if entries:
            progress(f"正在上传 {len(entries)} 份记录或气流量补录…")
            uploaded = remote.upload(version_id, name, entries)
        for key, origin in origins.items():
            marker = _directory(root, ".odor-origins") / key
            atomic_write_text(marker, origin, create_only=True)
        for folder, note in supplements.items():
            atomic_write_text(folder / FLOW_NOTE, json.dumps(note), create_only=True)
        for folder, subject, run, title, saved_at, started in sorted(downloads, key=lambda item: item[-1]):
            group = version_directory(root, version_id, title, saved_at, started)
            target = _directory(_directory(root, group.name), subject) / run
            move_exclusive(folder, target)
    return (f"新增上传 {uploaded} 份，下载 {len(downloads)} 份，跳过重复 {duplicates} 份。"
            + (f" 本机补充气流量 {len(supplements)} 份。" if supplements else "")
            + (f"\n另有 {skipped} 份记录尚未结束、无完整试次或内容待核对，未同步。" if skipped else ""))
