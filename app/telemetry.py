"""Session-clock events and optional local monitor. Never read the serial port."""
import csv
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

RESPIRATION_FOLDER_PREFIX = "呼吸采集目录："


class RespirationProgress:
    """Read the recorder's cumulative count, independent of the plotted time window."""
    def __init__(self):
        self.count = None
        self.changed_at = self.read_at = None
        self.display = ("", "idle")

    def poll(self, folder):
        now = time.monotonic()
        try:
            path = Path(folder) / "respiration" / "respiration.json"
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            count, state = data["valid_samples"], data["state"]
            if type(count) is not int or count < 0 or not isinstance(state, str):
                raise ValueError("Invalid recorder status")
        except (OSError, ValueError, KeyError, TypeError):
            # The writer updates this small file in place. Ignore a partial read.
            if self.read_at is not None and now - self.read_at >= 2:
                return f"状态未更新 · {self.count:,} 点", "error"
            return self.display

        self.read_at = now
        if self.count != count:
            self.count, self.changed_at = count, now
        if data.get("error") or state not in ("running", "waiting_for_data", "stopped"):
            label, level = "采集异常", "error"
        elif state == "stopped":
            label, level = ("已停止", "ok") if count else ("无有效信号", "error")
        elif now - self.changed_at >= 2:
            label, level = ("信号中断" if count else "无有效信号"), "error"
        else:
            label, level = ("采集中", "ok") if count else ("等待信号", "wait")
        self.display = f"{label} · {count:,} 点", level
        return self.display


PHASES = dict(instructions="任务说明与适应", memory_instructions="记忆筛选说明",
              rating_guide="四维评分说明", practice_intro="练习 · 评分预览",
              practice_white="练习 · 白十字", practice_yellow="练习 · 黄十字",
              practice_green="练习 · 绿十字", practice_ratings="练习 · 四项评分",
              practice_done="练习完成",
              white="白十字 · 自然呼吸", yellow="黄十字 · 准备吸气", green="绿十字 · 吸气",
              odor_ratings="四项气味评分", inter_odor_wait="试次间等待", question_gap="题间注视",
              odor_irritation="刺激性", memory_kind="记忆类型", memory_detail="记忆评价说明",
              memory_pleasantness="记忆愉悦度", memory_vividness="记忆生动性",
              memory_reexperiencing="重新体验感", memory_emotional_intensity="记忆情绪强度",
              rest="轮间休息", end="完成页")
FIELDS = ("event_index", "session_s", "event", "phase", "label", "batch", "trial", "channel",
          "odor_id", "material_number", "bottle_id", "key", "value", "valve_channel", "command", "status")


def start_observer(folder, screen, view, signal, subject_screen=None, subject_display="", observer_display=""):
    root = Path(__file__).resolve().parents[1]
    args = [sys.executable, "-X", "utf8", "-B", str(root / "run.py"), "observer",
            "--folder", str(Path(folder).resolve()), "--screen", str(screen),
            "--participant-pid", str(os.getpid())]
    if view:
        args.append("--view")
    if signal:
        args.append("--signal")
    if subject_screen is not None:
        args.extend(["--subject-screen", str(subject_screen)])
    if subject_display:
        args.append("--subject-display=" + subject_display)
    if observer_display:
        args.append("--observer-display=" + observer_display)
    return subprocess.Popen(args, cwd=str(root), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


class Timeline:
    """Only the presentation thread appends events. The worker publishes copies."""
    def __init__(self, folder, now, batch, total, synthetic, view=False, monitor=False):
        self.folder, self.now = Path(folder), now
        self.batch, self.total, self.synthetic = batch, total, synthetic
        self.view, self.monitor = view, monitor or view
        self.events, self.context, self.stage = [], {}, ""
        self.error = self.preview_error = self.device_error = ""
        self.frame = None
        self.status = "running"
        self._stop = threading.Event()
        self._worker = threading.Thread(target=self._publish, daemon=True, name="local-preview")
        self._worker.start()

    def trial(self, row=None):
        self.context = {key: (row or {}).get(key, "") for key in
                        ("trial", "channel", "odor_id", "material_number", "bottle_id")}

    def mark(self, event, label, when=None, **fields):
        self.events.append(dict(event_index=len(self.events)+1, session_s=self.now() if when is None else when,
                                batch=self.batch, phase=self.stage, event=event, label=label,
                                **self.context, **fields))

    def phase(self, stage, when):
        self.stage = stage
        self.mark("phase", PHASES.get(stage, stage), when)

    def action(self, label, key="", value=""):
        self.mark("input", label, key=key, value=value)

    def valve(self, row):
        ch = row["channel"]
        label = "全部关闭" if ch is None else f'CH{ch} ' + ("开" if row["event"] == "open" else "关")
        if ch == 12:
            label += " · 清洁空气"
        if row["status"] == "failed":
            label += " · 失败"
        self.mark("valve", label, row["command_before_s"], command=row["event"],
                  valve_channel=ch, status=row["status"])

    def _live(self):
        state = dict(session_s=self.now(), status=self.status, total=self.total, synthetic=self.synthetic,
                     error=self.device_error or self.error or self.preview_error)
        path = self.folder / "live.tmp"
        path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        path.replace(self.folder / "live.json")

    def _publish(self):
        sent, last_frame, last_live = 0, None, -1
        try:
            with (self.folder / "events.csv").open("x", encoding="utf-8-sig", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=FIELDS)
                writer.writeheader()
                f.flush()
                while True:
                    done = self._stop.is_set()
                    rows = self.events[sent:]
                    if rows:
                        writer.writerows(rows)
                        f.flush()
                        sent += len(rows)
                    frame = self.frame
                    if frame is not None and frame is not last_frame:
                        try:
                            # Do not modify reusable cue buffers.
                            thumb = frame.copy()
                            thumb.thumbnail((1536, 960))
                            path = self.folder / "preview.tmp"
                            thumb.convert("RGB").save(path, "JPEG", quality=90)
                            path.replace(self.folder / "preview.jpg")
                            last_frame = frame
                        except PermissionError:
                            pass  # Transient reader lock on Windows, retry on next refresh.
                        except Exception as exc:
                            self.preview_error = f"预览生成失败 {exc}"
                            last_frame = frame
                    if self.monitor and (done or self.now() - last_live >= .20):
                        try:
                            self._live()
                            last_live = self.now()
                        except PermissionError:
                            if done:
                                raise
                    if done:
                        return
                    self._stop.wait(.05)
        except Exception as exc:
            self.error = f"事件文件或监看状态写入失败 {exc}"
            # The authoritative events remain available in session.json.
            if self.monitor:
                try:
                    self.status = "error"
                    self._live()
                except OSError:
                    pass

    def finish(self, status):
        self.mark("status", {"completed": "完成", "aborted": "中止", "error": "运行出错"}.get(status, status),
                  status=status)
        self.status = status
        self._stop.set()
        self._worker.join(3)
        if self._worker.is_alive():
            self.error = "事件写入未及时完成，请核对 session.json"
        return self.error or self.preview_error
