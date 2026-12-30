"""Read saved session identities, without consulting today's configuration or answers."""
from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date
import hashlib
import json
from pathlib import Path
import re
import stat
import sys

from profiles import valid_profile_id
from storage import atomic_write_text
from timing_review import timing_review


STATES = {"completed": "已完成", "started": "未完成", "error": "出错", "aborted": "已中止"}
TASKS = {"dimensions": "四维评分", "memory": "评分与记忆"}
LEGACY = "未记录版本"
VERSION_MARKER = ".odor-version"
FLOW_NOTE = "airflow.sync.json"


def valid_flow(value):
    return type(value) in (int, float) and 0 < value <= sys.float_info.max


def flow_label(value):
    return f"{value:g} L/min" if value is not None else "未记录"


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
    airflow_l_min: float = None
    completed: int = 0
    planned: int = 0
    missing_end: bool = False
    sync_issue: str = ""
    warning: bool = False
    timing_reviews: tuple = ()

    @property
    def progress(self):
        return f"{self.completed} / {self.planned}" if self.planned else f"{self.completed} / —"

    @property
    def needs_review(self):
        return (self.state in ("出错", "待核对", "未完成") or bool(self.sync_issue)
                or not self.version_id or self.warning)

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
    flow = _one(*(r.get("airflow_l_min") for r in rows))
    return dict(participant=_one(*(r.get("participant") for r in rows)),
                airflow_l_min=float(flow) if flow else None,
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
        # The controller sets this only after a successful ALL_CLOSE retry.
        # Keep the original trace. A contradictory or later failure still matters.
        commands = data.get("commands")
        if commands is not None:
            if (not isinstance(commands, list) or len(commands) < 2
                    or not all(isinstance(c, dict) for c in commands)
                    or commands[0].get("event") != "all_close"
                    or commands[0].get("status") != "failed"
                    or commands[1].get("event") != "all_close"
                    or commands[1].get("status") != "written"
                    or commands[1].get("bytes_written", 1) != 1
                    or commands[1].get("flush_completed", True) is not True):
                return "启动重试与全关写入记录不一致，请核对指令日志"
            if any(c.get("status") == "failed" for c in commands[2:]) and not data.get("shutdown_error"):
                return "启动后有阀门指令写入失败，请核对指令日志"
        return ""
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


def _quality_notes(data, reviews):
    signal = data.get("respiration") or {}
    if data.get("annotation_pending"):
        yield "呼吸标注尚未完成，若程序已退出请核对原始信号与事件表"
    elif data.get("annotation_error"):
        yield "呼吸标注导出失败，请核对原始信号与事件表"
    if (data.get("respiration_stop_error") or (isinstance(signal, dict) and
            (signal.get("error") or signal.get("state") == "error"))):
        yield "呼吸采集异常，请核对原始信号"
    elif data.get("annotated_samples") == 0 or (isinstance(signal, dict)
            and signal.get("valid_samples") == 0 and data.get("ended_at")):
        yield "未采集到有效呼吸信号"
    if data.get("valve_marker_errors"):
        yield "阀门标记不完整"
    if data.get("monitor_warning"):
        yield "监看出现异常，请核对本次事件记录"
    if data.get("respiration_pre_stop_close_error") and not data.get("shutdown_error"):
        yield "呼吸采集结束前关阀失败，请核对指令日志"
    if len(reviews) == 1:
        yield f"{reviews[0].title}，{reviews[0].reason}"
    elif reviews:
        yield f"{len(reviews)} 个试次的时序需复核，点「时序明细」逐条查看"


def read_record(folder, *, inspect_sync=None):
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
        by_channel = {}
        for item in manifest:
            channel = _one(item.get("channel")).upper()
            if channel.startswith("CH"):
                channel = channel[2:]
            number = int(channel)
            by_channel[number] = item
            fields = tuple(_one(item.get(k)) for k in
                           ("bottle_id", "odor_id", "operator_label", "concentration", "unit"))
            if materials.setdefault(number, fields) != fields:
                raise ValueError("同一通道的材料不一致")
        exit_note = ""
        if data.get("shutdown_error"):
            commands = data.get("commands")
            last = commands[-1] if isinstance(commands, list) and commands else None
            if isinstance(last, dict) and last.get("event") == "all_close" and last.get("status") == "failed":
                exit_note = "退出设备时全关指令写入失败，请核对关阀记录"
            else:
                exit_note = "退出设备时有警告，请核对"
        trials = data.get("trials") or []
        done = sum(t.get("status") == "completed" and not (t.get("practice") or t.get("is_practice"))
                   for t in trials)
        order = data.get("trial_order")
        planned = len(order) if isinstance(order, list) else 0
        if not planned and data.get("status") == "completed":
            planned = len(trials)
        missing_end = (data.get("protocol_version") == "odor_screening_v3"
                       and data.get("status") in ("completed", "error", "aborted")
                       and not data.get("ended_at"))
        end_note = "缺少结束时间，等待收尾后刷新。若程序已退出，请核对末次评分与事件表" if missing_end else ""
        reviews = tuple(timing_review(t, cfg, by_channel.get(t.get("channel")))
                        for t in trials if t.get("timing_pass") is False)
        warnings = [end_note, _startup_notice(data), exit_note, notice, *_quality_notes(data, reviews)]
        notice = " · ".join(filter(None, [_partial_notice(data), *warnings]))
        assignment = data.get("material_assignment")
        original_batch = ""
        if (isinstance(assignment, dict) and assignment.get("source") == "operator"
                and assignment.get("original_batch") in ("A", "B")):
            original_batch = assignment["original_batch"]
        origin = data.get("sync_origin", "")
        if origin and not re.fullmatch(r"[a-f0-9]{32}", origin):
            raise ValueError("来源编号损坏")
        record = Record(folder, _one(data.get("participant")) or folder.parent.name,
                      _one(data.get("started_at")), batch, TASKS.get(data.get("mode"), ""),
                      STATES.get(data.get("status"), "待核对"), version_id, name,
                      tuple((f"CH{n}", *materials[n]) for n in sorted(materials)), notice,
                      original_batch=original_batch,
                      simulated=data.get("executed") is False or data.get("synthetic_responses") is True,
                      origin=origin or "", completed=done, planned=planned, missing_end=missing_end,
                      warning=any(warnings), timing_reviews=reviews)
        if missing_end and record.state == "已完成":
            record.state = "待核对"
        flow = data.get("airflow_l_min", cfg.get("airflow_l_min"))
        # A privately synced supplement never changes an existing session snapshot.
        supplement = folder / FLOW_NOTE
        if flow is None and supplement.is_file() and not _linked(supplement):
            try:
                with supplement.open("rb") as stream:
                    note = json.loads(stream.read(512))
                if isinstance(note, dict) and note.get("run_key") == record.run_key:
                    flow = note.get("airflow_l_min")
            except (ValueError, OSError):
                pass
        if valid_flow(flow):
            record.airflow_l_min = flow
        elif flow is not None:
            record.warning = True
            record.notice = " · ".join(filter(None, (record.notice, "气流量无效，请核对")))
        if inspect_sync and not record.simulated:
            record.sync_issue = inspect_sync(record, data)
        return record
    except (OSError, ValueError, TypeError, AttributeError, csv.Error, OverflowError, RecursionError):
        return Record(folder, folder.parent.name, notice="记录缺失、损坏或字段冲突，请打开文件夹核对")


def _linked(path):
    return path.is_symlink() or bool(getattr(path.lstat(), "st_file_attributes", 0)
                                     & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _directories(parent):
    if parent.is_dir():
        for child in parent.iterdir():
            if child.is_dir() and not _linked(child):
                yield child


def _runs(directory):
    for subject in _directories(directory):
        for folder in _directories(subject):
            if (any((folder / name).is_file() for name in ("session.json", "materials.csv", "trials.csv"))
                    or any(folder.glob("session.recovery_*.json"))):
                yield folder


def _marked_version(path):
    marker = path / VERSION_MARKER
    if marker.is_file() and not _linked(marker):
        with marker.open("rb") as stream:
            key = stream.read(82).decode("ascii", errors="replace").strip()
        if valid_profile_id(key):
            return key
    return ""


def version_directory(root, key, name, saved_at, started):
    """One readable directory per immutable ID, even on another day or after import."""
    if not valid_profile_id(key) or re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", key, re.I):
        raise ValueError("不能将材料版本 ID 用作数据文件夹名。")
    root = Path(root)
    for stamp in (saved_at, started):
        try:
            day = date.fromisoformat(str(stamp)[:10]).isoformat()
            break
        except ValueError:
            pass
    else:
        return root / key  # Undated legacy import.
    title = re.sub(r'[\x00-\x1f<>:"/\\|?*]+', "_", str(name or key)).strip(" .")[:48].rstrip(" .") or key
    if re.fullmatch(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", title, re.I):
        title = "_" + title
    root.mkdir(parents=True, exist_ok=True)
    for child in _directories(root):
        if (not child.name.startswith(".") and child.name not in ("真实实验", "演示", "自动界面检查")
                and _marked_version(child) == key):
            return child
    for n in range(1, 1001):
        folder = root / (f"{title}_{day}" + (f" ({n})" if n > 1 else ""))
        try:
            folder.mkdir()
        except FileExistsError:
            if folder.is_dir() and not _linked(folder) and _marked_version(folder) == key:
                return folder
            continue
        atomic_write_text(folder / VERSION_MARKER, key + "\n", create_only=True)
        return folder
    raise ValueError("同名材料目录过多，请核对数据目录。")


def matches_version(path, key):
    return path.name == "真实实验" or (_marked_version(path) or path.name) == key


def is_version_directory(path):
    if (path.name in ("演示", "自动界面检查") or path.name.startswith(".")
            or not path.is_dir() or _linked(path)):
        return False
    if valid_profile_id(path.name) or _marked_version(path):
        return any(_runs(path))
    # A visible-only copy may have lost .odor-version. Only discover the
    # generated layout. Identity always comes from a real run, never the date.
    if not re.fullmatch(r".+_\d{4}-\d\d-\d\d(?: \(\d+\))?", path.name):
        return False
    for folder in _runs(path):
        try:
            data, _ = _snapshot(folder)
            if (data.get("executed") is True and not data.get("synthetic_responses")
                    and valid_profile_id(read_record(folder).version_id)):
                return True
        except (OSError, ValueError, csv.Error, RecursionError):
            continue
    return False


def real_directories(root):
    """Recognize a data root by its legacy category or actual version/participant/run layout."""
    return [child for child in _directories(Path(root))
            if child.name == "真实实验" or is_version_directory(child)]


def _newest(records):
    return sorted(records, key=lambda r: r.started or r.folder.name, reverse=True)


def scan(directory):
    """Read one category or material version, with one folder per participant and run."""
    return _newest(read_record(folder) for folder in _runs(Path(directory)))


def scan_real(root, *, inspect_sync=None):
    """Merge version folders and legacy runs, never inferring a version from a folder."""
    records = []
    # A manual copy of a previously uploaded original has no embedded
    # source. Sync remembers its verified site without modifying that run.
    origins = Path(root) / ".odor-origins"
    has_origins = origins.is_dir() and not origins.is_symlink() and origins.resolve().parent == Path(root).resolve()
    for directory in real_directories(root):
        for folder in _runs(directory):
            record = read_record(folder, inspect_sync=inspect_sync)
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
            if record.version_id and not matches_version(directory, record.version_id):
                if not valid_profile_id(directory.name) and not _marked_version(directory):
                    mismatch = "缺少版本标记，请从原机完整复制含 .odor-version 的文件夹，或在原机同步"
                else:
                    mismatch = f"目录 {directory.name} 与记录中的版本 ID 不一致"
                record.warning = True
                record.notice = " · ".join(filter(None, (record.notice, mismatch)))
            records.append(record)
    return _newest(records)


def export_index(path, records):
    """Create a local Excel-readable index, keeping all saved answers out of it."""
    with Path(path).open("x", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["类别", "文件夹编号", "记录内编号", "开始时间", "材料版本", "版本 ID", "批次",
                         "任务", "状态", "提示", "本批记录的气味材料", "本次文件夹", "气流量 (L/min)"])
        for r in records:
            materials = " / ".join(f"{ch} {code} {label} {conc}{unit}".strip()
                                   for ch, _, code, label, conc, unit in r.materials)
            category = "演示" if r.folder.parents[1].name == "演示" else "真实实验"
            values = (category, r.folder_id, r.participant, r.date, r.version,
                      r.version_id, r.batch, r.task, r.state, r.notice, materials, str(r.folder),
                      str(r.airflow_l_min) if r.airflow_l_min is not None else "")
            writer.writerow(["'" + v if v.lstrip().startswith(("=", "+", "-", "@")) else v
                             for v in values])
