"""Read saved session identities, without consulting today's configuration or answers."""
from __future__ import annotations

import csv
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re

from profiles import valid_profile_id


STATES = {"completed": "已完成", "started": "未完成", "error": "出错", "aborted": "已中止"}
TASKS = {"dimensions": "四维评分", "memory": "评分与记忆"}
LEGACY = "未记录版本"


@dataclass
class Record:
    folder: Path
    participant: str
    started: str = ""
    batch: str = ""
    task: str = ""
    state: str = "待核对"
    version_id: str = ""
    name: str = ""
    materials: tuple = ()
    notice: str = ""
    original_batch: str = ""
    simulated: bool = False
    origin: str = ""

    @property
    def subject(self):
        """Show where an imported identifier came from, without changing its value."""
        return f"{self.participant} · {self.origin[:8]}" if self.origin else self.participant

    @property
    def run_key(self):
        fields = [self.version_id, self.participant, self.batch, self.task, self.started]
        raw = json.dumps(fields, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    @property
    def version(self):
        return self.name or self.version_id or LEGACY

    @property
    def folder_id(self):
        return self.folder.parent.name

    @property
    def date(self):
        return self.started[:19].replace("T", " ")

    @property
    def version_key(self):
        # A name alone is never evidence of a match to a version with an ID.
        return (self.version_id, "" if self.version_id else self.name)

    def matches(self, query):
        return any(query.strip().casefold() in value.casefold() for value in
                   (self.subject, self.folder_id, self.name, self.version_id))


def _one(*values):
    values = {str(v).strip() for v in values if v is not None and str(v).strip()}
    if len(values) > 1:
        raise ValueError("记录中的字段不一致")
    return next(iter(values), "")


def _rows(table):
    with table.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _fallback(folder):
    """A partial export is useful for identification, never proof of completion."""
    table = folder / "materials.csv"
    if table.is_file():
        rows = _rows(table)
        return dict(profile_id=_one(*(r.get("版本 ID") for r in rows)),
                    profile_name=_one(*(r.get("版本名称") for r in rows)),
                    batch=_one(*(r.get("批次") for r in rows)),
                    odor_manifest=[dict(channel=r.get("通道"), bottle_id=r.get("瓶号"),
                                        odor_id=r.get("材料编号"), operator_label=r.get("材料名称"),
                                        concentration=r.get("浓度"), unit=r.get("单位"))
                                   for r in rows if r.get("用途") == "评分气味"])
    rows = _rows(folder / "trials.csv")
    return dict(participant=_one(*(r.get("participant") for r in rows)),
                mode=_one(*(r.get("mode") for r in rows)), trials=rows)


def _snapshot(folder):
    # Prefer a more recent complete recovery after a sharing violation.
    sources = [folder / "session.json", *folder.glob("session.recovery_*.json")]
    latest = None
    note = ""
    for source in sources:
        try:
            data = json.loads(source.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, RecursionError):
            continue
        if not isinstance(data, dict) or not data:
            continue
        if latest is None or str(data.get("saved_at", "")) > str(latest.get("saved_at", "")):
            latest = data
            note = "来自恢复文件，请核对" if source != sources[0] else ""
    if latest is None:
        return _fallback(folder), "缺少可读的完整记录，仅显示 CSV 中的材料"
    return latest, note


def _startup_notice(data):
    if data.get("startup_error"):
        return str(data["startup_error"])
    if data.get("startup_recovered") is True:
        return "启动时首次全关写入超时，重试后写入成功"
    # Older versions logged the individual writes but could omit shutdown_error.
    if data.get("status") == "error" and data.get("executed") is True and data.get("trials") == []:
        commands = data.get("commands")
        if commands == [] and "cannot configure port" in str(data.get("error", "")).lower():
            return "串口配置失败，未发送阀门指令"
        if isinstance(commands, list) and commands and all(
                isinstance(c, dict) and c.get("event") == "all_close" and c.get("status") == "failed"
                for c in commands):
            return "全关指令均写入失败，未发送开阀指令"
    return ""


def _partial_notice(data):
    trials = data.get("trials")
    reason = {"error": "中途出错", "aborted": "已中止", "started": "尚未完成"}.get(data.get("status"))
    if not reason or not isinstance(trials, list) or not trials:
        return ""
    detail = f"{reason}，已保留 {len(trials)} 个试次"
    if all(isinstance(t, dict) and t.get("status") for t in trials):
        done = sum(t["status"] == "completed" for t in trials)
        detail += f"，其中 {done} 个已完成"
    return detail


def read_record(folder):
    """One row per run, including failures with zero trials and old unversioned runs."""
    folder = Path(folder)
    try:
        data, notice = _snapshot(folder)
        cfg = data.get("config") or {}
        profile = cfg.get("material_profile") or {}
        manifest = data.get("odor_manifest") or data.get("trials") or []
        version_id = _one(data.get("profile_id"), profile.get("id"), cfg.get("active_profile"),
                          *(r.get("profile_id") for r in manifest))
        name = _one(data.get("profile_name"), profile.get("name"),
                    *(r.get("profile_name") for r in manifest))
        batch = _one(data.get("batch"), cfg.get("batch"), *(r.get("batch") for r in manifest))
        materials = {}
        for item in manifest:
            channel = _one(item.get("channel")).upper()
            if channel.startswith("CH"):
                channel = channel[2:]
            number = int(channel)
            fields = tuple(_one(item.get(k)) for k in
                           ("bottle_id", "odor_id", "operator_label", "concentration", "unit"))
            if materials.setdefault(number, fields) != fields:
                raise ValueError("同一通道的材料不一致")
        exit_note = "退出设备时有警告，请核对" if data.get("shutdown_error") else ""
        notice = " · ".join(filter(None, (_partial_notice(data), _startup_notice(data), exit_note, notice)))
        assignment = data.get("material_assignment")
        original_batch = ""
        if (isinstance(assignment, dict) and assignment.get("source") == "operator"
                and assignment.get("original_batch") in ("A", "B")):
            original_batch = assignment["original_batch"]
        origin = data.get("sync_origin", "")
        if origin and not re.fullmatch(r"[a-f0-9]{32}", origin):
            raise ValueError("来源编号损坏")
        return Record(folder, _one(data.get("participant")) or folder.parent.name,
                      _one(data.get("started_at")), batch, TASKS.get(data.get("mode"), ""),
                      STATES.get(data.get("status"), "待核对"), version_id, name,
                      tuple((f"CH{n}", *materials[n]) for n in sorted(materials)), notice,
                      original_batch=original_batch,
                      simulated=data.get("executed") is False or data.get("synthetic_responses") is True,
                      origin=origin or "")
    except (OSError, ValueError, TypeError, AttributeError, csv.Error, OverflowError):
        return Record(folder, folder.parent.name, notice="记录缺失、损坏或字段冲突，请打开文件夹核对")


def _directories(parent):
    if parent.is_dir():
        for child in parent.iterdir():
            if child.is_dir() and not child.is_symlink():
                yield child


def _runs(directory):
    for subject in _directories(directory):
        for folder in _directories(subject):
            if (any((folder / name).is_file() for name in ("session.json", "materials.csv", "trials.csv"))
                    or any(folder.glob("session.recovery_*.json"))):
                yield folder


def is_version_directory(path):
    return valid_profile_id(path.name) and not path.is_symlink() and any(_runs(path))


def real_directories(root):
    """Recognize a data root by its legacy category or actual version/participant/run layout."""
    return [child for child in _directories(Path(root))
            if child.name == "真实实验" or is_version_directory(child)]


def _newest(records):
    return sorted(records, key=lambda r: r.started or r.folder.name, reverse=True)


def scan(directory):
    """Read one category or material version, with one folder per participant and run."""
    return _newest(read_record(folder) for folder in _runs(Path(directory)))


def scan_real(root):
    """Merge version folders and legacy runs, never inferring a version from a folder."""
    records = []
    # A manual copy of a previously uploaded original has no embedded
    # source. Sync remembers its verified site without modifying that run.
    origins = Path(root) / ".odor-origins"
    has_origins = origins.is_dir() and not origins.is_symlink() and origins.resolve().parent == Path(root).resolve()
    for directory in real_directories(root):
        for folder in _runs(directory):
            record = read_record(folder)
            if record.simulated:
                continue
            if has_origins and not record.origin:
                marker = origins / record.run_key
                if marker.is_file() and not marker.is_symlink():
                    try:
                        with marker.open("rb") as f:
                            origin = f.read(33).decode("ascii")
                    except (OSError, UnicodeError):
                        origin = ""
                    if re.fullmatch(r"[a-f0-9]{32}", origin):
                        record.origin = origin
            if record.version_id and directory.name not in ("真实实验", record.version_id):
                mismatch = f"目录 {directory.name} 与记录中的版本 ID 不一致"
                record.notice = " · ".join(filter(None, (record.notice, mismatch)))
            records.append(record)
    return _newest(records)


def export_index(path, records):
    """Create a local Excel-readable index, keeping all saved answers out of it."""
    with Path(path).open("x", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["类别", "文件夹编号", "记录内编号", "开始时间", "材料版本", "版本 ID", "批次",
                         "任务", "状态", "提示", "本批记录的气味材料", "本次文件夹"])
        for r in records:
            materials = " / ".join(f"{ch} {code} {label} {conc}{unit}".strip()
                                   for ch, _, code, label, conc, unit in r.materials)
            category = "演示" if r.folder.parents[1].name == "演示" else "真实实验"
            values = (category, r.folder_id, r.participant, r.date, r.version,
                      r.version_id, r.batch, r.task, r.state, r.notice, materials, str(r.folder))
            writer.writerow(["'" + v if v.lstrip().startswith(("=", "+", "-", "@")) else v
                             for v in values])
