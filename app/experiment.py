# -*- coding: utf-8 -*-
"""Two PsychoPy tasks with one shared valve/timing implementation."""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

from hardware import STARTUP_FAILURE_PREFIX, ValveController
from participant import decode_participant, save_participant
from presentation import prepare_cue, present_odor, wait_for
from odor_page import OdorRatingsPage
from settings import show_settings
from scale_widgets import DiscreteScale
from storage import atomic_write_text, move_exclusive
from telemetry import RESPIRATION_FOLDER_PREFIX, Timeline, start_observer
from profiles import DEFAULT_CONFIG, ROOT, material_table, connection_summary
from records import version_directory
from protocol import (DEFAULT_AIRFLOW, IRRITATION_QUESTION, MEMORY_KINDS, MEMORY_QUESTIONS,
                      ODOR_QUESTIONS, load_protocol, provisional_group, trial_order, unmapped_channels)


def session_directory(data, participant, mode, cfg, stamp, *, smoke_test=False):
    """Group real runs by ID, displaying the material name and date in Explorer."""
    if smoke_test:
        group = "自动界面检查"
    elif not cfg["execute_hardware"]:
        group = "演示"
    else:
        # Legacy command-line CSV protocols do not have a material profile.
        profile = cfg.get("material_profile")
        group = "unversioned"
        if profile is not None:
            day = f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}"
            group = version_directory(data, profile["id"], profile.get("name"),
                                      profile.get("saved_at"), day).name
    safe_id = re.sub(r"[^\w.-]+", "_", participant).strip(".") or "participant"
    if re.fullmatch(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", safe_id, re.I):
        safe_id = "_" + safe_id
    return Path(data) / group / safe_id / f"{stamp}_{mode}_batch{cfg['batch']}"


def write_csv(path, rows, *, allow_recovery=False):
    path = Path(path)
    fields = list(dict.fromkeys(k for row in rows for k in row))
    if not fields:
        return
    content = io.StringIO(newline="")
    writer = csv.DictWriter(content, fieldnames=fields)
    writer.writeheader()
    writer.writerows(rows)
    return atomic_write_text(path, content.getvalue(), encoding="utf-8-sig",
                             allow_recovery=allow_recovery)


class Session:
    def __init__(self, output, info, cfg, odors, order, seed):
        self.folder = Path(output)
        self.folder.mkdir(parents=True, exist_ok=False)
        self.info = dict(info, config=cfg, odor_manifest=odors, trial_order=order, seed=seed,
                         protocol_version="odor_screening_v3",
                         valve_control_policy="startup_all_close_then_continuous_air_immediate_switch",
                         odor_rating_page="four_scales_together",
                         question_specs=dict(odor=ODOR_QUESTIONS, memory=MEMORY_QUESTIONS,
                                             memory_kinds=MEMORY_KINDS, irritation=IRRITATION_QUESTION),
                         status="started", started_at=datetime.now().astimezone().isoformat())
        if "airflow_l_min" in cfg:
            self.info["airflow_l_min"] = cfg["airflow_l_min"]
        if "material_profile" in cfg:
            profile = cfg["material_profile"]
            self.info.update(profile_id=profile["id"], profile_name=profile["name"])
            self.info["batch"] = cfg["batch"]
            atomic_write_text(self.folder/"materials.csv", material_table(profile, cfg["batch"]), encoding="utf-8-sig")
        self.trials, self.responses = [], []
        self.saved_paths = {}
        self.export_errors = {}
        self._storage_warned = set()
        self.respiration = None
        self.timeline = None
        self._respiration_warned = False

    def _remember_save(self, name, saved):
        previous = self.saved_paths.get(name)
        self.saved_paths[name] = saved
        if saved != self.folder/name and name not in self._storage_warned:
            print(f"保存提示：{name} 被占用或无法替换，已在数据目录保存完整的 "
                  f"{Path(name).stem}.recovery_*{Path(name).suffix}；结束时将显示最新路径。", flush=True)
            self._storage_warned.add(name)
        # Only remove our own older recovery after a newer complete copy exists.
        if previous and previous != saved and previous != self.folder/name:
            try:
                previous.unlink()
            except OSError:
                pass

    def checkpoint(self, valve):
        """Persist the latest answers atomically, independent of any open spreadsheets."""
        if getattr(valve, 'marker_error_count', 0):
            self.info['valve_marker_errors'] = dict(
                count=valve.marker_error_count, last_error=valve.marker_last_error)
        if self.respiration is not None:
            try:
                self.info["respiration"] = self.respiration.status()
            except Exception as exc:
                self.info["respiration"] = dict(error=repr(exc), status="status_error")
            error = self.info["respiration"].get("error")
            if error and self.timeline:
                self.timeline.device_error = "呼吸采集异常 " + str(error)
            if error and not self._respiration_warned:
                print(f"呼吸采集警告：{error}；请核对本次呼吸数据的完整性。",
                      file=sys.stderr, flush=True)
                self._respiration_warned = True
        payload = dict(self.info, trials=self.trials, responses=self.responses, commands=valve.events,
                       events=self.timeline.events if self.timeline else [],
                       startup_all_close_attempts=getattr(valve, "startup_all_close_attempts", 0),
                       startup_recovered=getattr(valve, "startup_recovered", False),
                       saved_at=datetime.now().astimezone().isoformat())
        # This complete snapshot is authoritative; CSVs are exports. A locked
        # CSV must not abort the task after the answers have been persisted.
        saved = atomic_write_text(self.folder/"session.json",
                                  json.dumps(payload, ensure_ascii=False, indent=2),
                                  allow_recovery=True)
        self._remember_save("session.json", saved)

    def save(self, valve):
        """Refresh derivative tables at trial boundaries and shutdown, not on every click."""
        self.checkpoint(valve)
        for name, rows in (("trials.csv", self.trials), ("responses.csv", self.responses),
                           ("commands.csv", valve.events)):
            try:
                saved = write_csv(self.folder/name, rows, allow_recovery=True)
                self.export_errors.pop(name, None)
                if saved is not None:
                    self._remember_save(name, saved)
            except OSError as exc:
                self.export_errors[name] = str(exc)
                if name not in self._storage_warned:
                    print(f"保存提示：{name} 导出失败：{exc}。最新完整数据已保存至 "
                          f"{self.saved_paths['session.json']}。", flush=True)
                    self._storage_warned.add(name)

    def archive_failed_startup(self):
        """Move only this just-finalized, empty instrument failure. Never scan old runs."""
        if (not self.info.get("startup_error") or self.info.get("status") != "error"
                or self.info.get("executed") is not True or not self.info.get("ended_at")
                or self.trials or self.responses or self.respiration is not None or self.export_errors):
            return False
        relative = self.folder.relative_to(ROOT / "data")
        if len(relative.parts) != 3 or self.folder.resolve(strict=True) != self.folder:
            return False
        # Keep recovery files, separate streams and any unexpected content in place.
        allowed = {"session.json", "materials.csv", "events.csv", "commands.csv", "live.json"}
        if any(p.name not in allowed or p.is_symlink() or not p.is_file() for p in self.folder.iterdir()):
            return False
        data = json.loads((self.folder / "session.json").read_text(encoding="utf-8-sig"))
        if (data.get("status") != "error" or data.get("executed") is not True
                or data.get("startup_error") != self.info["startup_error"]
                or data.get("ended_at") != self.info["ended_at"] or data.get("synthetic_responses")
                or data.get("trials") != [] or data.get("responses") != [] or "respiration" in data
                or data.get("practice", {}).get("status") not in (None, "pending", "skipped")
                or not isinstance(data.get("commands"), list) or not isinstance(data.get("events"), list)
                or any(c.get("event") != "all_close" and not (
                    c.get("event") == "open" and c.get("channel") == 12 and c.get("status") == "failed")
                       for c in data["commands"])
                or any(e.get("trial") or e.get("phase") for e in data["events"])):
            return False
        target = ROOT / "设备检查记录" / "启动失败" / relative
        if target.resolve() != target or target.exists() or target.is_symlink():
            raise OSError("诊断目录已存在或指向其他位置")
        target.parent.mkdir(parents=True, exist_ok=True)
        self.folder = move_exclusive(self.folder, target)
        self.saved_paths = {name: self.folder / saved.name for name, saved in self.saved_paths.items()}
        return True


class UserAbort(Exception):
    pass


# Keep cue names stable in the event log. Use the same colors in both displays.
FIXATION_COLORS = {"white": "white", "yellow": "#D8C444", "green": "#40D66B"}
FINAL_SPIN_S = .002
MAX_SLEEP_MARGIN_S = .018


class PsychoPyUI:
    def __init__(self, cfg, smoke=False, screenshots=None):
        from psychopy import core, event, visual
        from displays import psychopy_screen
        screen = psychopy_screen(cfg.get("subject_screen", 0), cfg.get("subject_display", ""))
        if cfg.get("observer_display"):
            observer = psychopy_screen(cfg["observer_screen"], cfg["observer_display"], role="主试")
            if cfg["fullscreen"] and observer == screen:
                raise ValueError("全屏监看需要两块不同的扩展屏幕。")
        self.core, self.event, self.visual = core, event, visual
        self.clock = core.Clock()
        self.now = self.clock.getTime
        self.cfg, self.smoke = cfg, smoke
        self.screenshots = Path(screenshots) if screenshots else None
        self.captured = set()
        self.timeline = None
        self.cues, self.last_preview = {}, -1
        self.win = visual.Window(fullscr=cfg["fullscreen"], size=cfg["window_size"],
                                 screen=screen, winType="pyglet",
                                 units="height", color="#5E5E5E", waitBlanking=True,
                                 allowGUI=not cfg["fullscreen"], autoLog=False)
        self.font = "Songti SC" if sys.platform == "darwin" else "SimSun" if sys.platform.startswith("win") else "Noto Serif CJK SC"
        try:
            self.win.winHandle.activate()
        except AttributeError:
            pass
        self.mouse = event.Mouse(win=self.win, visible=False)
        self.cross = visual.ShapeStim(self.win, vertices="cross", size=0.05, lineWidth=0,
                                      fillColor="white", lineColor="white", autoLog=False)
        self.banner = self.text("演示模式 · 不发送阀门命令" if not cfg["execute_hardware"] else "",
                                pos=(0, .445), height=.022, color="#DCDCDC")
        self.refresh_hz = self.win.getActualFrameRate(nIdentical=10, nMaxFrames=120, nWarmUpFrames=10)
        self.win.recordFrameIntervals = False

    def text(self, value, pos=(0, 0), height=.035, color="white", wrap=1.45):
        return self.visual.TextStim(self.win, text=value, pos=pos, height=height, font=self.font,
                                    color=color, wrapWidth=wrap, alignText="center", autoLog=False)

    def keys(self):
        keys = self.event.getKeys()
        if getattr(self, "timeline", None):
            for key in keys:
                if key in ("space", "escape") or re.fullmatch(r"(num_)?[1-7]", key):
                    self.timeline.action("按键", key)
        if "escape" in keys:
            raise UserAbort("按 Escape 中止")
        return keys

    def _frame(self, buffer):
        frames = self.win.movieFrames
        start = len(frames)
        try:
            return self.win.getMovieFrame(buffer=buffer)
        finally:
            del frames[start:]

    def prepare_previews(self):
        # Pre-render only the participant's cross and banner, never capture the desktop.
        try:
            for cue, color in FIXATION_COLORS.items():
                self.win.clearBuffer()
                self.cross.fillColor = self.cross.lineColor = color
                self.cross.draw()
                self.banner.draw()
                self.cues[cue] = self._frame("back")
        except Exception as exc:
            self.timeline.preview_error = f"注视画面预览不可用 {exc}"
        finally:
            self.cross.fillColor = self.cross.lineColor = "white"
            self.win.clearBuffer()

    def preview(self, onset, force=False):
        if not getattr(self, "timeline", None) or not self.timeline.view:
            return
        if force or onset-self.last_preview >= .20:
            self.last_preview = onset
            try:
                self.timeline.frame = self._frame("front")
            except Exception as exc:
                self.timeline.preview_error = f"画面预览不可用 {exc}"
                self.timeline.view = False

    def _swap(self, record=None, phase=None):
        """Use the session clock for both serial and visual timestamps."""
        onset = None

        def on_flip():
            nonlocal onset
            onset = self.now()
            if record is not None:
                record[phase + "_on_s"] = onset

        # Register only at reveal. An Esc during the wait must not leave a
        # callback that could incorrectly mark a later frame as this cue.
        self.win.callOnFlip(on_flip)
        if record is not None:
            record[phase + "_flip_request_s"] = self.now()
        self.win.flip()
        if record is not None:
            record[phase + "_flip_return_s"] = self.now()
        if onset is None:
            raise RuntimeError("画面切换后未收到刷新时间，已停止本次实验。")
        return onset

    def flip(self, stims, capture=None, *, rating_record=None):
        if rating_record is not None:
            rating_record["ratings_draw_start_s"] = self.now()
        for stim in stims:
            stim.draw()
        self.banner.draw()
        if rating_record is not None:
            rating_record["ratings_draw_end_s"] = self.now()
        onset = self._swap(rating_record, "ratings")
        if getattr(self, "timeline", None) and self.timeline.view and stims[0] is not self.cross:
            self.preview(onset, capture in ("instructions", "memory_instructions",
                         "rating_guide", "practice_intro", "practice_done",
                         "practice_four_scales_initial", "practice_four_scales_selected",
                         "memory_detail", "inter_odor_wait", "rest", "end",
                         "four_scales_initial", "four_scales_selected"))
        if capture and self.screenshots and capture not in self.captured:
            self.screenshots.mkdir(parents=True, exist_ok=True)
            self.win.getMovieFrame(buffer="front").save(str(self.screenshots / f"{capture}.png"))
            self.win.movieFrames.clear()
            self.captured.add(capture)
        return onset

    def prepare_fixation(self, color, record):
        """Draw once into the back buffer. No swaps or previews during the wait."""
        if not hasattr(self.win, "callOnFlip"):
            return lambda: self.fixation(color)
        record[color + "_draw_start_s"] = self.now()
        self.mouse.setVisible(False)
        self.cross.fillColor = self.cross.lineColor = FIXATION_COLORS[color]
        size = tuple(self.win.size)
        self.cross.draw()
        self.banner.draw()
        record[color + "_draw_end_s"] = self.now()

        def reveal():
            # A resize while waiting can invalidate the prepared back buffer.
            if size != tuple(self.win.size):
                record[color + "_redraw_start_s"] = self.now()
                self.win.clearBuffer()
                self.cross.draw()
                self.banner.draw()
                record[color + "_redraw_end_s"] = self.now()
            onset = self._swap(record, color)
            if self.timeline and color in self.cues:
                self.timeline.frame = self.cues[color]
            return onset

        return reveal

    def fixation(self, color):
        self.mouse.setVisible(False)
        self.cross.fillColor = self.cross.lineColor = FIXATION_COLORS[color]
        # Screenshots are taken only after critical timing, on response pages.
        onset = self.flip([self.cross])
        if getattr(self, "timeline", None) and color in self.cues:
            self.timeline.frame = self.cues[color]
        return onset

    def hold_until(self, deadline):
        # Static fixation stays in the front buffer. Poll without blocking the
        # keyboard for an entire trial or quantizing serial writes to frames.
        last = keys_end = None
        margin = FINAL_SPIN_S
        reached = self.now()
        while reached < deadline:
            last = reached
            self.keys()
            keys_end = self.now()
            # A requested 1 ms sleep can cost a whole scheduler tick. Adapt
            # to the observed wakeups in this wait without changing OS timers.
            remaining = deadline - keys_end
            if remaining > margin:
                self.core.wait(min(.001, remaining-margin), hogCPUperiod=0)
                reached = self.now()
                margin = max(margin, min(MAX_SLEEP_MARGIN_S, reached-keys_end+.001))
            elif remaining > FINAL_SPIN_S:
                time.sleep(0)  # Yield to the recorder without a timed sleep.
                reached = self.now()
            else:
                # The only busy wait is at most 2 ms. Recheck Escape below.
                reached = keys_end
                while reached < deadline:
                    reached = self.now()
        self.keys()
        return last, keys_end, reached

    def inter_odor_wait(self, deadline):
        """Keep washout waiting visually separate from the fixed white cue."""
        self.mouse.setVisible(False)
        title = self.text("请自然呼吸，稍作休息", (0, .06), .037)
        countdown = self.text("", (0, -.06), .029, "#DCDCDC")
        shown = None
        while self.now() < deadline:
            self.keys()
            remaining = max(1, int(deadline-self.now()+.999))
            if remaining != shown:
                countdown.text = f"下一轮将在 {remaining} 秒后开始"
                onset = self.flip([title, countdown], capture="inter_odor_wait")
                if shown is None and getattr(self, "timeline", None):
                    self.timeline.phase("inter_odor_wait", onset)
                shown = remaining
            self.core.wait(min(.01, max(0, deadline-self.now())), hogCPUperiod=0)
        self.keys()

    def page(self, lines, capture=None, minimum_s=0):
        self.mouse.setVisible(False)
        lines = list(lines) + ["", "请稍候" if minimum_s else "按空格键继续"]
        gap = min(.078, .70 / max(len(lines)-1, 1))
        top = gap*(len(lines)-1)/2
        stims = [self.text(line, (0, top-i*gap), .030 if len(line)>38 else .035)
                 for i, line in enumerate(lines)]
        self.event.clearEvents(eventType="keyboard")
        onset = self.flip(stims, capture)
        if getattr(self, "timeline", None):
            self.timeline.phase(capture, onset)
        shown_remaining = None
        while True:
            keys = self.keys()
            elapsed = self.now()-onset
            if elapsed >= minimum_s and ("space" in keys or self.smoke):
                return
            if minimum_s:
                remaining = max(0, int(minimum_s-elapsed+.999))
                if remaining != shown_remaining:
                    stims[-1].text = f"休息还剩 {remaining} 秒" if remaining else "按空格键继续"
                    self.flip(stims)
                    shown_remaining = remaining
            self.core.wait(.005, hogCPUperiod=0)

    def prepare_odor_ratings(self, trial_number):
        self._odor_page = OdorRatingsPage(self, trial_number)
        self._odor_page.prepare()
        return self._odor_page

    def begin_odor_ratings(self):
        return self._odor_page.begin()

    def odor_ratings(self, trial_number, on_change):
        if not hasattr(self, "_odor_page") or self._odor_page.trial_number != trial_number:
            self.prepare_odor_ratings(trial_number)
        return self._odor_page.run(on_change)

    def question(self, question_key, question, options, trial_number, smoke_value=None):
        """Discrete mouse/number-key choice, then Space. No default selection."""
        self.mouse.setVisible(True)
        n = len(options)
        categorical = question_key == "memory_kind"
        title = self.text(f"第 {trial_number} 个气味", (0, .38), .025, "#DCDCDC")
        prompt = self.text(question, (0, .25), .038)
        hint = self.text("鼠标点击或按数字键选择，再按空格确认", (0, -.35), .026, "#DCDCDC")
        warning = self.text("", (0, -.41), .026, "#FFD0D0")
        shapes, labels = [], []
        scale = None
        if categorical:
            for i, option in enumerate(options):
                y = .10-i*.069
                shapes.append(self.visual.Rect(self.win, width=1.30, height=.058, pos=(0, y),
                                               fillColor="#6C6C6C", lineColor="#9A9A9A", autoLog=False))
                labels.append(self.text(f"{i+1}  {option}", (0, y), .029))
        else:
            scale = DiscreteScale(self, options, -.05, -.58, .58, radius=.022,
                                  number_dy=-.09, anchor_dy=.10, label_height=.030)
        self.event.clearEvents(eventType="keyboard")
        selected, first_rt, clicks, first_flip = None, None, 0, True
        previous_down = self.mouse.getPressed()[0]
        onset = None
        while True:
            hover = (next((i+1 for i, shape in enumerate(shapes) if shape.contains(self.mouse)), None)
                     if categorical else scale.value_at(self.mouse.getPos()))
            for i, shape in enumerate(shapes):
                shape.fillColor = "white" if selected == i else "#787878" if hover == i+1 else "#6C6C6C"
                shape.lineColor = "white" if selected == i or hover == i+1 else "#9A9A9A"
                labels[i].color = "#333333" if selected == i else "white"
            scale_stims = [] if categorical else scale.stimuli(None if selected is None else selected+1, hover)
            t = self.flip([title, prompt, *shapes, *labels, *scale_stims, hint, warning],
                          ("memory_kind" if categorical else question_key) if not first_flip else None)
            if first_flip:
                onset, first_flip = t, False
                if getattr(self, "timeline", None):
                    self.timeline.phase(question_key, onset)
                    self.preview(onset, True)
            keys = self.keys()
            candidate = next((i for i in range(n) if str(i+1) in keys or f"num_{i+1}" in keys), None)
            down = self.mouse.getPressed()[0]
            if down and not previous_down:
                candidate = hover-1 if hover is not None else candidate
            previous_down = down
            if self.smoke and selected is None:
                candidate = smoke_value-1 if smoke_value is not None else n//2
            if candidate is not None:
                selected = candidate
                clicks += 1
                if getattr(self, "timeline", None):
                    key = "模拟" if self.smoke else "鼠标" if down else str(candidate+1)
                    self.timeline.action("选择 · " + options[selected], key, selected+1)
                if first_rt is None:
                    first_rt = self.now()-onset
                warning.text = ""
            if ("space" in keys or self.smoke and selected is not None) and not first_flip:
                if selected is not None:
                    # Draw selected state once before leaving (also validates screenshots).
                    if self.smoke:
                        for i, shape in enumerate(shapes):
                            shape.fillColor = "white" if selected == i else "#6C6C6C"
                            labels[i].color = "#333333" if selected == i else "white"
                        scale_stims = [] if categorical else scale.stimuli(selected+1, hover)
                        self.flip([title, prompt, *shapes, *labels, *scale_stims, hint],
                                  "selected_" + question_key)
                    if getattr(self, "timeline", None):
                        self.timeline.action("确认答案", "模拟" if self.smoke else "space", selected+1)
                    return dict(value=selected+1, first_choice_rt_s=first_rt,
                                confirm_rt_s=self.now()-onset, selection_count=clicks,
                                timeout=False, page_on_s=onset)
                warning.text = "请先选择答案"
            timeout = self.cfg["response_timeout_s"]
            if timeout and self.now()-onset >= timeout:
                if getattr(self, "timeline", None):
                    self.timeline.mark("status", "本题超时")
                return dict(value=None, first_choice_rt_s=first_rt, confirm_rt_s=None,
                            selection_count=clicks, timeout=True, page_on_s=onset)

    def close(self):
        self.mouse.setVisible(True)
        self.win.close()


def practice_enabled(cfg, override=None):
    if override is not None:
        return override
    batches = cfg.get("material_profile", {}).get("batches", [])
    first = batches[0]["batch"] if batches else "I"
    return cfg["batch"] == first


def run_practice(ui, cfg, record):
    """Rehearse on the continuous air already flowing, with no valve controller."""
    timeline = ui.timeline
    timeline.trial()
    record.update(status="running", started_s=ui.now(), submitted=False)
    try:
        # Local page and callback keep practice state out of formal ratings and scores.
        page = OdorRatingsPage(ui, None)
        page.timing = record
        record["ratings_prepare_start_s"] = ui.now()
        page.prepare()
        record["ratings_prepare_end_s"] = ui.now()
        record["intro_on_s"] = page.practice_intro()
        target = None
        for color in ("white", "yellow", "green"):
            reveal = prepare_cue(ui, color, record)
            if target is not None:
                record[color + "_target_s"] = target
                wait_for(ui, target, record, color)
            onset = reveal()
            timeline.phase("practice_" + color, onset)
            record[color + "_on_s"] = onset
            target = onset + cfg[color + "_s"]
        record["ratings_target_s"] = target
        wait_for(ui, target, record, "ratings")
        record["ratings_start_s"] = ui.now()
        onset = page.begin()
        record["ratings_return_s"] = ui.now()
        timeline.phase("practice_ratings", onset)
        record["ratings_on_s"] = onset

        def remember(answers):
            record["selection_counts"] = {key: answer["selection_count"] for key, answer in answers.items()}

        answers = page.run(remember)
        record.update(submitted=True, submit_via=next(iter(answers.values()))["submit_via"])
        ui.page(["练习完成", "接下来进入正式试次，请根据实际闻到的气味评分。"], capture="practice_done")
        record["status"] = "completed"
        timeline.stage = ""  # The next formal trial's preparation is outside practice.
    except UserAbort:
        record["status"] = "aborted"
        raise
    except BaseException:
        record["status"] = "error"
        raise
    finally:
        record["ended_s"] = ui.now()


def main(mode, argv=None):
    parser = argparse.ArgumentParser(description="标准化气味四维评分 / 记忆筛选", allow_abbrev=False)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--profile", help="本次使用的材料版本 ID，不改变默认版本")
    parser.add_argument("--batch", help="本次连接的两盒对应的批次名")
    parser.add_argument("--confirm-mapping", action="store_true", help="已核对本次材料和实际通道")
    parser.add_argument("--confirm-delay", action="store_true", help="已确认本次全局延迟实测值")
    run_mode = parser.add_mutually_exclusive_group()
    run_mode.add_argument("--execute", action="store_true", help="真实串口控制")
    run_mode.add_argument("--simulate", action="store_true", help="强制不连接串口")
    practice_mode = parser.add_mutually_exclusive_group()
    practice_mode.add_argument("--practice", dest="practice", action="store_true",
                               help="正式试次前练习一次，仅持续提供 CH12 清洁空气")
    practice_mode.add_argument("--no-practice", dest="practice", action="store_false",
                               help="跳过练习，默认只在首批安排练习")
    parser.set_defaults(practice=None)
    parser.add_argument("--plan", action="store_true", help="只打印时序，无需安装 PsychoPy")
    recording = parser.add_mutually_exclusive_group()
    recording.add_argument("--record-respiration", action="store_true",
                           help="从现有串口同步采集呼吸信号，真实实验默认开启")
    recording.add_argument("--no-record-respiration", dest="record_respiration", action="store_false",
                           help="本批不采集呼吸信号，真实控制时须同时关闭波形监看")
    parser.set_defaults(record_respiration=None)
    parser.add_argument("--participant")
    parser.add_argument("--participant-stdin", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--view", action="store_true", help="在主试屏显示被试画面与操作")
    parser.add_argument("--signal", action="store_true", help="主试屏显示带阶段标记的呼吸波形，演示时用模拟信号")
    parser.add_argument("--subject-screen", type=int, default=0, help="被试显示器序号，从 0 起")
    parser.add_argument("--subject-display", default="", help=argparse.SUPPRESS)
    parser.add_argument("--observer-screen", type=int, default=0, help="主试显示器序号，从 0 起")
    parser.add_argument("--observer-display", default="", help=argparse.SUPPRESS)
    parser.add_argument("--room", default="1")
    parser.add_argument("--airflow-l-min", default=DEFAULT_AIRFLOW, help="气流量（L/min），仅记录，不控制仪器")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--smoke-test", action="store_true", help="自动界面检查，不连接仪器，不产生真实被试数据")
    parser.add_argument("--smoke-memory-kind", choices=[k for k, _ in MEMORY_KINDS], default="specific")
    parser.add_argument("--smoke-submit-via", choices=["space", "button"], default="space")
    args = parser.parse_args(argv)
    override = True if args.execute else False if args.simulate or args.smoke_test else None
    if args.smoke_test and args.execute:
        parser.error("界面自动检查不能与 --execute 同时使用。")
    if args.record_respiration and (args.simulate or args.smoke_test):
        parser.error("--record-respiration 仅用于真实硬件，不能与 --simulate 或 --smoke-test 同时使用。")
    confirmations = {"airflow_l_min": args.airflow_l_min}
    if args.batch is not None:
        confirmations["batch"] = args.batch
    if args.confirm_mapping:
        confirmations["mapping_confirmed"] = True
    if args.confirm_delay:
        confirmations["delay_calibrated"] = True
    if args.participant is not None and not args.participant.strip():
        parser.error("请填写被试编号。")
    cfg, odors = load_protocol(args.config, override, confirmations, validate_hardware=False,
                               profile_id=args.profile)
    if args.plan:
        print(f'气流量 {cfg["airflow_l_min"]:g} L/min（仅记录）')
        print(f'任务: {mode}；批次: {cfg["batch"]}；硬件配置: {cfg["execute_hardware"]}（--plan 不连接设备）')
        print("练习 1 次，仅 CH12 清洁空气，不计入正式评分" if practice_enabled(cfg, args.practice) else "本批跳过练习")
        if "material_profile" in cfg:
            profile = cfg["material_profile"]
            print(f'材料版本 {profile["name"]} [{profile["id"]}]，{len(odors)} 种 × {cfg["repeats"]} 轮')
            print(connection_summary(profile, cfg["batch"]))
        missing = unmapped_channels(cfg, odors)
        if missing:
            print("仅支持演示，缺少真实指令的通道：" + "、".join(f"CH{ch}" for ch in missing))
        if args.record_respiration or (args.record_respiration is None and cfg["execute_hardware"]):
            print("呼吸采集已选择：真实运行时共享现有串口，保留原始三列；通道映射与单位待核实。此计划不连接设备。")
        if cfg["clean_air_channel"] is not None:
            print(f'清洁空气 CH{cfg["clean_air_channel"]}：启动、评分及休息持续开启；'
                  '在递送目标时刻先关空气再开气味，结束后立即切回；切换不加等待。')
        for odor in odors:
            delay = odor["onset_delay_s"]
            green = cfg["white_s"]+cfg["yellow_s"]
            source = f'{odor["box_name"]} 第{odor["slot"]}位 ' if "box_id" in odor else ""
            label = f'{source}{odor.get("operator_label", "")} {odor.get("concentration", "")}{odor.get("unit", "")}'
            print(f'{odor["odor_id"]} CH{odor["channel"]} {label.strip()}: 白色 0.000 s，黄色 {cfg["white_s"]:.3f} s，'
                  f'开阀 {green-delay:.3f} s，绿色 {green:.3f} s，'
                  f'关阀 {green+cfg["green_s"]:.3f} s；'
                  f'delay {odor["effective_delay_ms"]:g} ms（{"已填校准值" if odor["delay_calibrated"] else "未校准示例"}）')
        return
    participant, room = args.participant, args.room
    details = {}
    if args.participant_stdin:
        if not participant or args.smoke_test:
            parser.error("被试登记需要本次实验编号。")
        try:
            details = decode_participant(sys.stdin.buffer.readline(), participant.strip())
        except (OSError, ValueError, AttributeError):
            parser.error("未能接收本次被试信息，请核对后重新开始。")
    if args.smoke_test:
        participant = "SMOKE_TEST"
        cfg.update(white_s=.08, yellow_s=.12, green_s=.12, delay_ms=80,
                   inter_trial_s=.03, question_gap_s=0, rest_every=0,
                   fullscreen=False, repeats=1, response_timeout_s=0)
        odors = [dict(odors[0], onset_delay_s=.08, effective_delay_ms=80, delay_calibrated=False)]
    elif not participant:
        setup = show_settings(args.config, cfg, room=room, forced_execute=override,
                              participant_details=details)
        if setup is None:
            return
        cfg, odors, participant, room = setup
    else:
        cfg, odors = load_protocol(args.config, override, confirmations, profile_id=args.profile)
    # The standalone settings dialog can change the mode. Resolve the default
    # only once the final hardware choice is known.
    if args.record_respiration is None:
        args.record_respiration = cfg["execute_hardware"]
    if args.record_respiration and not cfg["execute_hardware"]:
        parser.error("--record-respiration 需要真实硬件模式，请使用 --execute 或在参数窗口选择真实控制。")
    if args.signal and cfg["execute_hardware"] and not args.record_respiration:
        parser.error("真实呼吸波形需勾选同步采集呼吸信号。")
    if min(args.subject_screen, args.observer_screen) < 0:
        parser.error("显示器序号必须从 0 开始。")
    if (args.signal or args.view) and cfg["fullscreen"] and args.subject_screen == args.observer_screen:
        parser.error("全屏监看需要两块不同的扩展屏幕。单屏演示请关闭全屏。")
    cfg.update(subject_screen=args.subject_screen, subject_display=args.subject_display,
               observer_screen=args.observer_screen, observer_display=args.observer_display,
               show_subject=args.view, show_signal=args.signal)
    from psychopy import __version__ as psychopy_version
    participant = participant.strip()
    seed, order = trial_order(odors, participant, mode, cfg)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    output = args.output or session_directory(ROOT / "data", participant, mode, cfg, stamp,
                                              smoke_test=args.smoke_test)
    enabled = practice_enabled(cfg, args.practice)
    practice = dict(enabled=enabled, status="pending" if enabled else "skipped", clean_air_channel=12)
    session = Session(output, dict(participant=participant, room=room, mode=mode,
                                  practice=practice,
                                  executed=cfg["execute_hardware"], psychopy_version=psychopy_version,
                                  synthetic_responses=args.smoke_test), cfg, odors, order, seed)
    ui = valve = observer = None
    current = None
    try:
        # Verify storage before creating the UI or sending any hardware command.
        session.save(ValveController())
        ui = PsychoPyUI(cfg, args.smoke_test, session.folder / "screenshots" if args.smoke_test else None)
        ui.smoke_submit_via = args.smoke_submit_via
        session.info["refresh_hz"] = ui.refresh_hz
        timeline = session.timeline = ui.timeline = Timeline(
            session.folder, ui.now, cfg["batch"], len(order), not cfg["execute_hardware"],
            view=args.view, monitor=args.signal)
        timeline.mark("status", "准备实验", status="running")
        if args.view:
            ui.prepare_previews()
        valve = ValveController(cfg["execute_hardware"], cfg["port"], ui.now,
                                lambda seconds: ui.hold_until(ui.now()+seconds))
        valve.marker_sink = timeline.valve
        valve.connect()
        try:
            valve.select_air(12)
        except Exception:
            if valve.execute and valve.events and valve.events[-1]["status"] == "failed":
                valve.startup_error = (f"{valve.port} 启动时 CH12 清洁空气指令写入失败。"
                                       "未发送气味开阀指令，无法确认阀门状态。")
                print(STARTUP_FAILURE_PREFIX + valve.startup_error, file=sys.stderr, flush=True)
            raise
        if args.record_respiration:
            from respiration import RespirationRecorder
            session.respiration = RespirationRecorder(
                valve.device, session.folder / "respiration", now=ui.now,
                metadata=dict(port=valve.port, baud=115200,
                              protocol="observed_ascii_three_columns",
                              channel_mapping="unknown", units="unknown",
                              controller_writes_may_occur=True))
            session.respiration.start()
            print(RESPIRATION_FOLDER_PREFIX + str(session.folder.resolve()), flush=True)
            # Keep the original initialization and CH12 timestamps. They
            # have already been published once to the session timeline.
            valve.marker_sink = session.respiration.record_marker
            for command in valve.events:
                valve.publish_marker(command)

            def both_markers(command):
                timeline.valve(command)
                session.respiration.record_marker(command)
            valve.marker_sink = both_markers
        session.info["resolved_port"] = valve.port
        # Keep personal details out of startup diagnostics and all shared snapshots.
        save_participant(session.folder, details)
        session.save(valve)
        # The reader holds events.csv open on Windows. Start it only after initialization,
        # including clean air and optional capture. It reads the timeline from the start.
        if (args.view or args.signal) and not args.smoke_test:
            observer = start_observer(session.folder, args.observer_screen, args.view, args.signal,
                                      subject_screen=args.subject_screen,
                                      subject_display=args.subject_display, observer_display=args.observer_display)
        ui.page([f"本批共有 {len(order)} 个正式气味试次。",
                 *(["正式开始前有一次练习，只送清洁空气，练习分数不计入结果。"] if enabled else []),
                 "白色十字出现时，请保持注视，自然呼吸。",
                 "十字变黄时，请调整呼吸，准备吸气。",
                 "十字变绿时，请开始一次自然、平稳的吸气。",
                 "闻完后，请分别评价强度、愉悦度、唤醒度和熟悉度。",
                 "愉悦度看气味好不好闻，唤醒度看它让您感到平静还是兴奋。",
                 *(["之后请回答是否想起亲身经历，并评价相关记忆体验。"] if mode == "memory" else []),
                 "点击圆点选择分数，提交前可以改选。",
                 "四项都选好后，按空格键或点击「继续」提交。"], capture="instructions")
        if mode == "memory":
            ui.page(["请根据刚才气味自然引起的体验作答。",
                     "具体亲身经历指您自己经历过的一次事件。",
                     "反复发生或概括的亲身经历，请选择相应选项。",
                     "只是知道气味是什么或想到一般场景，也有单独的选项。",
                     "没有相关经历时，请如实作答，无需努力编想。"], capture="memory_instructions")
        if hasattr(ui, "visual"):
            from rating_guide import show_rating_guide
            show_rating_guide(ui)
            if enabled:
                run_practice(ui, cfg, practice)
                session.checkpoint(valve)
        elif enabled:
            # Legacy nonvisual protocol adapters do not implement interactive pages.
            practice["status"] = "unavailable"
        previous_end = None
        for index, odor in enumerate(order, 1):
            current = dict(odor, participant=participant, room=room, mode=mode, batch=cfg["batch"],
                           airflow_l_min=cfg["airflow_l_min"],
                           trial=index, status="started", executed=cfg["execute_hardware"])
            session.trials.append(current)
            timeline.trial(current)
            timeline.mark("status", "试次准备")
            session.checkpoint(valve)
            current["ratings_prepare_start_s"] = ui.now()
            page = ui.prepare_odor_ratings(index)
            current["ratings_prepare_end_s"] = ui.now()
            if page is not None:
                page.timing = current
            timing = present_odor(ui, valve, odor, cfg, previous_end, record=current)
            current.update(timing)
            previous_end = timing["green_off_s"]
            current["status"] = "rating"
            session.checkpoint(valve)

            material = {k: odor[k] for k in ("profile_id", "profile_name", "batch", "channel", "box_id", "box_name", "slot",
                        "bottle_id", "material_number",
                        "operator_label", "concentration", "unit", "solvent", "lot", "notes") if k in odor}

            def ask(key, question, options, smoke_value=None):
                answer = ui.question(key, question, options, index, smoke_value)
                current[key] = answer["value"]
                current[key+"_timeout"] = answer["timeout"]
                session.responses.append(dict(material, trial=index, odor_id=odor["odor_id"],
                                               question_key=key, question=question,
                                               selected_label=options[answer["value"]-1] if answer["value"] is not None else "",
                                               **answer))
                session.checkpoint(valve)
                timeline.phase("question_gap", ui.fixation("white"))
                ui.hold_until(ui.now()+cfg["question_gap_s"])
                return answer["value"]

            questionnaire_on = ui.now()

            def save_odor_ratings(answers):
                current["odor_ratings_confirmed"] = all(a["confirmed"] for a in answers.values())
                for key, question, options in ODOR_QUESTIONS:
                    answer = answers[key]
                    current[key] = answer["value"]
                    current[key+"_timeout"] = answer["timeout"]
                    response = dict(material, trial=index, odor_id=odor["odor_id"], question_key=key,
                                    question=question, page_kind="four_scales_together",
                                    selected_label=options[answer["value"]-1] if answer["value"] is not None else "",
                                    **answer)
                    existing = next((i for i, r in enumerate(session.responses)
                                     if r["trial"] == index and r["question_key"] == key), None)
                    if existing is None:
                        session.responses.append(response)
                    else:
                        session.responses[existing] = response
                session.checkpoint(valve)

            ui.odor_ratings(index, on_change=save_odor_ratings)
            if mode == "memory":
                timeline.phase("question_gap", ui.fixation("white"))
                ui.hold_until(ui.now()+cfg["question_gap_s"])
                if cfg["include_irritation"]:
                    ask(*IRRITATION_QUESTION)
                smoke_kind_index = [k for k, _ in MEMORY_KINDS].index(args.smoke_memory_kind)+1
                kind_value = ask("memory_kind", "刚才的气味是否让您想起了自己的经历？",
                                 [label for _, label in MEMORY_KINDS], smoke_kind_index)
                kind = MEMORY_KINDS[kind_value-1][0] if kind_value is not None else ""
                current["memory_kind"] = kind
                current["specific_memory_1_yes_0_no"] = 1 if kind == "specific" else 0 if kind in ("recognition", "none", "general") else None
                current["any_personal_memory_1_yes_0_no"] = 1 if kind in ("specific", "general") else 0 if kind in ("recognition", "none") else None
                session.checkpoint(valve)
                if kind in ("specific", "general"):
                    ui.page(["请以刚才首先想起的那段经历为对象，回答以下问题。",
                             "请评价记忆及其情境带来的体验。"], capture="memory_detail")
                    for key, question, options in MEMORY_QUESTIONS:
                        ask(key, question, options)
            current["questionnaire_duration_s"] = ui.now()-questionnaire_on
            current["status"] = "completed"
            current["provisional_group"], current["group_review_reason"] = provisional_group(current, cfg)
            current["completed_at"] = datetime.now().astimezone().isoformat()
            timeline.mark("status", "试次结束")
            timeline.trial()
            session.save(valve)
            if cfg["rest_every"] and index % cfg["rest_every"] == 0 and index < len(order):
                ui.page(["请稍作休息，保持自然呼吸。"], minimum_s=cfg["rest_s"], capture="rest")
        session.info["status"] = "completed"
        # Keep clean air on the completion page; shutdown closes it on exit.
        session.checkpoint(valve)
        try:
            ui.page(["任务已完成，感谢您的参与。"], capture="end")
        except UserAbort:
            # The last trial has already been submitted. Esc here only dismisses the page.
            session.info["completion_page_exit"] = "escape"
        if args.smoke_test:
            ui.timeline = None  # Extra diagnostic screenshots are outside the task.
            ui.inter_odor_wait(ui.now()+.15)
            # Capture fixation appearance outside any simulated trial.
            for cue, color in FIXATION_COLORS.items():
                ui.cross.fillColor = ui.cross.lineColor = color
                ui.flip([ui.cross], capture="fixation_"+cue)
    except UserAbort as exc:
        session.info.update(status="aborted", error=str(exc))
        if current and current["status"] != "completed":
            current["status"] = "aborted"
        print(f"实验已中止：{exc}", flush=True)
    except BaseException as exc:
        session.info.update(status="error", error=repr(exc), traceback=traceback.format_exc())
        if current and current["status"] != "completed":
            current["status"] = "error"
        raise
    finally:
        primary_error = sys.exc_info()[1]
        # A disk or GUI failure must not prevent closing the active channel.
        # The recorder shares the controller's port. Its bounded stop must not
        # extend odor exposure while it finishes its files.
        if session.respiration is not None:
            if valve is not None:
                try:
                    valve.close_active()
                except Exception as exc:
                    session.info["respiration_pre_stop_close_error"] = repr(exc)
                    print("采集结束前关阀失败，立即尝试恢复关阀：", exc,
                          file=sys.stderr, flush=True)
                    # Recover/close immediately before waiting for the reader.
                    # shutdown is idempotent; the common cleanup below can run
                    # again without resending a successful close.
                    try:
                        valve.shutdown()
                    except Exception as shutdown_error:
                        session.info["shutdown_error"] = repr(shutdown_error)
                        print("退出关阀或串口释放失败：", shutdown_error,
                              file=sys.stderr, flush=True)
            try:
                session.respiration.stop()
            except Exception as exc:
                session.info["respiration_stop_error"] = repr(exc)
                print("退出呼吸采集失败：", exc, file=sys.stderr, flush=True)
        if valve is not None:
            try:
                valve.shutdown()
            except Exception as exc:
                session.info["shutdown_error"] = repr(exc)
                print("退出关阀或串口释放失败：", exc)
            # connect() may already have attempted cleanup. A second shutdown is a no-op.
            if valve.startup_error:
                session.info.update(startup_error=valve.startup_error, attempted_port=valve.port)
            if valve.shutdown_error and "shutdown_error" not in session.info:
                session.info["shutdown_error"] = valve.shutdown_error
                if not valve.startup_error:
                    print("退出关阀或串口释放失败：", valve.shutdown_error, file=sys.stderr, flush=True)
            # Successful initialization retries are already in the hardware log
            # and session snapshot. They do not require a post-run warning.
        if session.timeline is not None:
            status = "error" if "shutdown_error" in session.info else session.info["status"]
            warning = session.timeline.finish(status)
            if observer is not None and observer.poll() not in (None, 0):
                warning = warning or "监看进程意外退出"
            if warning:
                session.info["monitor_warning"] = warning
                print("监看警告 " + warning, file=sys.stderr, flush=True)
        if ui is not None:
            try:
                ui.close()
            except Exception as exc:
                session.info["window_close_error"] = repr(exc)
        session.info["ended_at"] = datetime.now().astimezone().isoformat()
        if session.respiration is not None and "respiration_stop_error" not in session.info:
            # Commit the end of scoring after hardware shutdown and before the
            # potentially long, interruptible export of the annotated signal.
            session.info["annotation_pending"] = True
            try:
                session.checkpoint(valve)
            except Exception as exc:
                print(f"保存结束时间失败，完成标注后将重试。{exc}", file=sys.stderr, flush=True)
            try:
                from alignment import align_samples
                acquisition = session.respiration.status()
                if acquisition.get("state") in ("stopped", "error"):
                    count = align_samples(session.folder, session.timeline.events)
                    session.info["annotated_samples"] = count
                    if not count and not acquisition.get("error"):
                        print("呼吸采集警告：本批没有有效样本，请核对设备输出和串口格式。",
                              file=sys.stderr, flush=True)
            except Exception as exc:
                session.info["annotation_error"] = repr(exc)
                print(f"呼吸采集警告：阶段对齐表导出失败 {exc}，请核对原始记录和 events.csv。",
                      file=sys.stderr, flush=True)
            session.info["annotation_pending"] = False
        archived = False
        try:
            session.save(valve if valve is not None else ValveController())
        except Exception as save_error:
            print(f"退出时保存失败：{save_error}；请保留数据目录中的 JSON、CSV 和恢复文件。",
                  file=sys.stderr, flush=True)
            if primary_error is None:
                raise
        else:
            if args.output is None and session.info.get("startup_error"):
                try:
                    archived = session.archive_failed_startup()
                except Exception as exc:
                    print(f"启动诊断转存失败，保留本次原目录。{exc}", file=sys.stderr, flush=True)
        finally:
            samples = session.info.get("respiration", {}).get("valid_samples")
            if samples is not None:
                print(f"本批呼吸有效采样点：{samples}", flush=True)
            if session.info.get("valve_marker_errors"):
                print("阀门标记记录异常，请核对呼吸数据与指令日志。", flush=True)
            if archived:
                print(f"未进入试次，启动诊断已转存到 {session.folder}", flush=True)
            else:
                print(f"数据目录：{session.folder}", flush=True)
            for name, saved in session.saved_paths.items():
                if name not in session.export_errors and saved != session.folder/name:
                    print(f"{name} 最新恢复文件：{saved}", flush=True)
            for name, error in session.export_errors.items():
                print(f"{name} 尚未更新：{error}；请以 {session.saved_paths.get('session.json')} "
                      "中的完整数据为准。", flush=True)
            review = [t["trial"] for t in session.trials if t.get("timing_pass") is False]
            if review:
                print("时序需复核的试次：" + "、".join(map(str, review)) + "。请到数据目录查看时序明细。", flush=True)
            if session.info["status"] == "completed" and "shutdown_error" not in session.info:
                print("本批已完成并退出控制。", flush=True)
