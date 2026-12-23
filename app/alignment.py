"""Add experiment context to completed respiration samples on the session clock."""
from __future__ import annotations

import csv
import math
import os
from pathlib import Path
import tempfile


CONTEXT = ("trial", "batch", "channel", "material_number", "bottle_id")
ANNOTATIONS = ("phase", "phase_label", "phase_on_s", *CONTEXT, "marker_indices")


def _seconds(value, location):
    try:
        stamp = float(value)
    except (TypeError, ValueError, OverflowError):
        stamp = math.nan
    if not math.isfinite(stamp):
        raise ValueError(f"{location} 的 session_s 无效。")
    return stamp


def _write_rows(source, target, events):
    reader = csv.reader(source, strict=True)
    header = next(reader, [])
    if header.count("session_s") != 1 or set(ANNOTATIONS).intersection(header):
        raise ValueError("respiration.csv 必须含唯一的 session_s 列，且不得与标注列重名。")
    clock = header.index("session_s")
    writer = csv.writer(target)
    writer.writerow(header + list(ANNOTATIONS))

    # Callbacks can report an earlier time than a previously appended event.
    # A stable sort preserves the producer's order for simultaneous events.
    timeline = []
    for event in events:
        index = event.get("event_index")
        if index in (None, ""):
            raise ValueError("事件缺少 event_index。")
        if event.get("event") == "phase" and not {"phase", "label"}.issubset(event):
            raise ValueError(f"阶段事件 {index} 缺少 phase 或 label。")
        timeline.append((_seconds(event.get("session_s"), f"事件 {index}"), event))
    timeline.sort(key=lambda item: item[0])

    cursor = count = 0
    previous = -math.inf
    phase = [""] * (len(ANNOTATIONS) - 1)
    for row in reader:
        location = f"respiration.csv 第 {reader.line_num} 行"
        if len(row) != len(header):
            raise ValueError(f"{location} 的列数与表头不符。")
        stamp = _seconds(row[clock], location)
        if stamp < previous:
            raise ValueError(f"{location} 的 session_s 早于上一行。")
        indices = []
        while cursor < len(timeline) and timeline[cursor][0] <= stamp:
            event = timeline[cursor][1]
            indices.append(str(event["event_index"]))
            if event.get("event") == "phase":
                phase = [event["phase"], event["label"], event["session_s"],
                         *(event.get(key, "") for key in CONTEXT)]
            cursor += 1
        writer.writerow(row + phase + ["|".join(indices)])
        previous = stamp
        count += 1
    return count


def align_samples(folder: Path, events: list) -> int:
    """Stream respiration.csv into annotated.csv, returning the number of sample rows.

    Each event belongs to the first sample at or after its timestamp. Repeated
    receive times stay identical, and only the first tied row carries markers.
    Events after the final sample remain exclusively in the session event log.
    """
    directory = Path(folder) / "respiration"
    try:
        source = (directory / "respiration.csv").open(encoding="utf-8-sig", newline="")
    except FileNotFoundError:
        return 0

    # Commit only a complete export. A parsing or disk failure must not replace
    # an earlier successful annotation, and never writes to the raw sample file.
    temporary = None
    try:
        with source, tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8-sig", newline="", dir=str(directory),
            prefix="annotated_", suffix=".tmp", delete=False,
        ) as output:
            temporary = Path(output.name)
            count = _write_rows(source, output, events)
            output.flush()
            os.fsync(output.fileno())
        temporary.replace(directory / "annotated.csv")
        temporary = None
        return count
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
