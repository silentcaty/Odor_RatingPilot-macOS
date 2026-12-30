"""Summarize confirmed four-dimensional ratings using only the saved run snapshots."""
from __future__ import annotations

import csv
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
import re
from statistics import fmean, median, stdev

from profiles import layout, validate_profile
from protocol import ODOR_QUESTIONS
from records import TASKS, _one, _snapshot, flow_label
from timing_review import timing_review


DIMENSIONS = ("强度", "愉悦度", "唤醒度", "熟悉度")
CHECK_BOTTLE = "待核对"
_KEYS = tuple(key for key, _, _ in ODOR_QUESTIONS)


@dataclass(frozen=True)
class Summary:
    number: int | str
    batch: str
    name: str
    concentration: str
    n: int
    trials: int
    means: tuple
    stdevs: tuple
    medians: tuple
    points: tuple
    odor_id: str = ""
    bottle_id: str = ""
    channel: int | None = None


@dataclass
class Ratings:
    version_id: str
    simulated: bool
    task: str | None
    version_name: str = ""
    flow_filter: str = "全部气流量"
    participants: tuple = ()
    skipped_runs: int = 0
    partial_runs: int = 0
    skipped_trials: int = 0
    identities: dict = field(default_factory=dict, repr=False)
    reviews_by_subject: dict = field(default_factory=lambda: defaultdict(list), repr=False)
    _groups: dict = field(default_factory=dict, repr=False)

    # Keep mounting details independent of the grouping and duplicate keys.
    _locations: dict = field(default_factory=lambda: defaultdict(set), repr=False)

    @property
    def warnings_by_subject(self):
        return {s: len(issues) for s, issues in self.reviews_by_subject.items()}

    @property
    def timing_warnings(self):
        return sum(map(len, self.reviews_by_subject.values()))

    def summarize(self, selected_participants=None):
        """Each participant has one vote per material, even after repeats or a restart."""
        chosen = set(self.participants if selected_participants is None else selected_participants)
        subjects = [subject for subject in self.participants if subject in chosen]
        rows = []
        for material, by_subject in self._groups.items():
            groups = [by_subject[s] for s in subjects if s in by_subject]
            if not groups:
                continue
            personal = [tuple(map(fmean, zip(*scores))) for scores in groups]
            points = tuple(zip(*personal))
            places = {place for s in subjects for place in self._locations.get((material, s), ())}
            codes = {code for code, _, _ in places if code}
            bottles = {bottle for _, bottle, _ in places if bottle}
            channels = {channel for _, _, channel in places}
            conflict = len(bottles) > 1 or len(channels) > 1
            rows.append(Summary(*material, n=len(personal), trials=sum(map(len, groups)),
                                odor_id=" / ".join(sorted(codes)),
                                bottle_id=CHECK_BOTTLE if conflict else next(iter(bottles), ""),
                                channel=next(iter(channels)) if len(channels) == 1 else None,
                                means=tuple(map(fmean, points)),
                                stdevs=tuple(stdev(p) if len(p) > 1 else None for p in points),
                                medians=tuple(map(median, points)), points=points))
        return sorted(rows, key=lambda r: (isinstance(r.number, str), r.number, r.batch,
                                           r.name, r.concentration))


def _scores(trial):
    if (not isinstance(trial, dict) or trial.get("status") != "completed"
            or trial.get("odor_ratings_confirmed") is not True
            or trial.get("role", "odor") != "odor" or trial.get("practice")
            or trial.get("is_practice") or trial.get("synthetic_responses")):
        return None
    values = tuple(trial.get(key) for key in _KEYS)
    if any(type(v) is not int or not 1 <= v <= 7 for v in values):
        return None
    if any(trial.get(key + "_timeout") for key in _KEYS):
        return None
    return values


def _material(trial, manifest, batch):
    channel = trial.get("channel")
    if type(channel) is not int or not 1 <= channel <= 11:
        raise ValueError("无效的气味通道")
    item = manifest[channel] if manifest else {}
    if item.get("role", "odor") != "odor":
        raise ValueError("非评分材料")

    def value(key):
        return _one(trial.get(key), item.get(key))

    number = value("material_number")
    if number:
        if not number.isdecimal() or int(number) < 1:
            raise ValueError("无效的材料序号")
        number = int(number)
    elif batch in ("I", "II"):
        # The original two-batch table used batch-local IDs (A01 and B01).
        number = channel + (11 if batch == "II" else 0)
    else:
        number = f"{batch}-CH{channel}"
    odor_id = value("odor_id")
    name = value("operator_label") or odor_id or f"CH{channel}"
    concentration = value("concentration")
    return number, batch, name, concentration + value("unit") if concentration else ""


def _read_run(record, data=None):
    if data is None:
        data, _ = _snapshot(record.folder)
    cfg = data.get("config") or {}
    profile = cfg.get("material_profile") or {}
    manifest = data.get("odor_manifest") or []
    version = _one(data.get("profile_id"), profile.get("id"), cfg.get("active_profile"),
                   *(m.get("profile_id") for m in manifest))
    batch = _one(data.get("batch"), cfg.get("batch"), *(m.get("batch") for m in manifest))
    executed = not record.simulated
    # A folder name, a CSV fallback or a stale selection is not a verified identity.
    if (version != record.version_id or not batch or batch != record.batch
            or data.get("airflow_l_min", cfg.get("airflow_l_min", record.airflow_l_min)) != record.airflow_l_min
            or _one(data.get("participant")) != record.participant or not record.participant
            or data.get("executed") is not executed or data.get("synthetic_responses")
            or TASKS.get(data.get("mode")) != record.task or not isinstance(data.get("trials"), list)):
        raise ValueError("记录缺少身份字段或内容已改变")
    items = {m["channel"]: m for m in manifest}
    if len(items) != len(manifest):
        raise ValueError("通道重复")
    return data, items


def _saved_layout(data, batch):
    """Reconstruct older runs only from the profile stored inside this session."""
    raw = (data.get("config") or {}).get("material_profile")
    if not raw or not raw.get("id") or not raw.get("boxes"):
        return {}
    try:
        profile = validate_profile(raw)
        profile["schema"] = raw.get("schema", 3)
        return {item["channel"]: item for item in layout(profile, batch)}
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        # Missing historical metadata must never discard a confirmed score.
        return {}


def _location(trial, manifest, saved):
    """Check the bottle against the saved channel. Never infer it from row order or an odor ID."""
    ch = trial["channel"]
    entry = manifest.get(ch, {})
    bottle = saved.get(ch, {})
    code = _one(trial.get("odor_id"), entry.get("odor_id"))
    slot = str((ch-1) % 6 + 1)
    try:
        if bottle:
            if bottle["role"] != "odor":
                raise ValueError("该位置不是气味瓶")
            for key in ("operator_label", "material_number", "odor_id"):
                _one(trial.get(key), entry.get(key), bottle.get(key))
        sources = trial, entry, bottle
        _one(slot, *(r.get("slot") for r in sources))
        box = _one(*(r.get("box_id") for r in sources))
        name = _one(*(r.get("bottle_id") for r in sources), box+slot if box else "")
        if name and (len(name) < 2 or not name.endswith(slot)):
            raise ValueError("瓶位与通道不一致")
    except ValueError:
        return code, CHECK_BOTTLE, ch
    return code or bottle.get("odor_id", ""), name, ch


def _ratings_for_run(record):
    """Keep just the scores and quality flags, not full event logs or personal details."""
    data, manifest = _read_run(record)
    saved = _saved_layout(data, record.batch)
    subject, version_id = record.participant, record.version_id
    accepted = []
    for trial in data["trials"]:
        scores = _scores(trial)
        if (not scores or trial.get("participant", subject) != subject
                or trial.get("profile_id", version_id) != version_id
                or trial.get("executed", data["executed"]) is not data["executed"]
                or trial.get("mode", data["mode"]) != data["mode"]
                or trial.get("batch", record.batch) != record.batch):
            continue
        try:
            material = _material(trial, manifest, record.batch)
        except (KeyError, ValueError):
            continue
        location = _location(trial, manifest, saved)
        review = timing_review(trial, data.get("config") or {}, manifest.get(trial["channel"]),
                               location=location)
        # Keep timing details out of the duplicate key. Shared copies may omit diagnostics.
        accepted.append((material, scores, review is not None, location, review))
    return tuple(accepted), len(data["trials"]), data.get("status")


def load_ratings(records, version_id, *, simulated=False, task=None, airflow="all", cache=None):
    """The optional cache lives for one analysis window and its fixed list of records."""
    result = Ratings(version_id, simulated, task)
    if airflow != "all":
        result.flow_filter = flow_label(airflow)
    seen, participants = set(), set()
    aliases, used_labels = {}, set()
    runs = {}
    for record in records:
        if (not version_id or record.version_id != version_id or record.simulated != simulated
                or (airflow != "all" and record.airflow_l_min != airflow)
                or (task and record.task != task) or record.folder in seen):
            continue
        seen.add(record.folder)
        result.version_name = result.version_name or record.name
        try:
            if cache is None:
                accepted, total, status = _ratings_for_run(record)
            else:
                if record.folder not in cache:
                    cache[record.folder] = _ratings_for_run(record)
                accepted, total, status = cache[record.folder]
        except (OSError, ValueError, TypeError, KeyError, AttributeError, csv.Error, RecursionError):
            result.skipped_runs += 1
            continue
        subject = record.participant
        identity = (subject, record.origin)
        if identity not in aliases:
            label, i = record.subject, 1
            while label in used_labels:
                i += 1
                label = f"{record.subject} ({i})"
            aliases[identity] = label
            used_labels.add(label)
        label = aliases[identity]
        result.identities[label] = identity
        # A manually copied run and the synced version can co-exist. Don't
        # discard runs with missing start times or differing ratings.
        if record.started:
            run = (subject, record.started, record.task, record.batch, tuple(t[:3] for t in accepted))
            if run in runs:
                # A duplicate may have more (or conflicting) installation details.
                for material, _, _, location, _ in accepted:
                    result._locations[material, runs[run]].add(location)
                result.skipped_runs += 1
                continue
            runs[run] = label
        used = len(accepted)
        for material, scores, _, location, review in accepted:
            result._locations[material, label].add(location)
            result._groups.setdefault(material, defaultdict(list))[label].append(scores)
            participants.add(label)
            if review:
                result.reviews_by_subject[label].append((record.batch, record.date, review))
        result.skipped_trials += total - used
        if not used:
            result.skipped_runs += 1
        elif status != "completed" or used != total:
            result.partial_runs += 1
    def subject_order(name):
        parts = re.split(r"(\d+)", name.casefold())
        return [int(part) if part.isdecimal() else part for part in parts], name

    result.participants = tuple(sorted(participants, key=subject_order))
    return result


def export_stats(path, dataset, selected_participants=None):
    """Export the selected aggregate without participant identifiers or individual responses."""
    rows = dataset.summarize(selected_participants)
    if not rows:
        raise ValueError("请先选择有有效评分的被试。")
    with Path(path).open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["类别", "材料版本", "版本 ID", "评分任务", "材料序号", "批次",
                         "材料名称", "浓度", "有效人数", "有效试次数", "气流量筛选"] +
                        [dim + metric for dim in DIMENSIONS for metric in ("均值", "标准差", "中位数")] +
                        ["材料编号", "瓶位", "通道"])
        for row in rows:
            values = ["演示" if dataset.simulated else "真实实验", dataset.version_name, dataset.version_id,
                      dataset.task or "全部任务", row.number, row.batch, row.name, row.concentration,
                      row.n, row.trials, dataset.flow_filter]
            for stats in zip(row.means, row.stdevs, row.medians):
                values.extend(round(v, 6) if v is not None else "" for v in stats)
            values.extend([row.odor_id, row.bottle_id, f"CH{row.channel}" if row.channel else ""])
            writer.writerow(["'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@"))
                             else v for v in values])
