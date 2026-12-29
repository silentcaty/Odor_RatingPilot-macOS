"""Named parameter controls shared by the standalone editor and task startup."""
from __future__ import annotations
import json
import sys
from collections.abc import Mapping
from pathlib import Path
from participant import GENDERS, normalize_participant
from protocol import DEFAULT_AIRFLOW, load_protocol, number
from profiles import DEFAULT_CONFIG, connection_summary
from storage import atomic_write_text

NUMERIC_FIELDS = (
    ("white_s", "气味前白色十字（秒）"),
    ("yellow_s", "黄色准备（秒）"),
    ("green_s", "绿色吸气提示（秒）"),
    ("inter_trial_s", "试次间隔，含评分（秒）"),
    ("delay_ms", "delay：绿色前提前开阀（毫秒）"),
)
PERSISTED_FIELDS = [key for key, _ in NUMERIC_FIELDS] + [
    "delay_calibrated", "batch", "execute_hardware", "fullscreen", "port", "mapping_confirmed"]


def write_defaults(path, values):
    path = Path(path)
    original = json.loads(path.read_text(encoding="utf-8-sig"))
    if "active_profile" in original:
        keys = [k for k, _ in NUMERIC_FIELDS] + ["fullscreen", "port", "repeats", "randomize"]
        if original["active_profile"] == values["active_profile"]:
            keys.append("batch")
            if "reverse_order" in values:
                keys.append("reverse_order")
        original.update({key: values[key] for key in keys})
        original.update(execute_hardware=False, mapping_confirmed=False, delay_calibrated=False)
    else:
        original.update({key: values[key] for key in PERSISTED_FIELDS})
    atomic_write_text(path, json.dumps(original, ensure_ascii=False, indent=2)+"\n")


def write_starting_batch(path, profile_id, batch, reverse):
    path = Path(path)
    original = json.loads(path.read_text(encoding="utf-8-sig"))
    if original.get("active_profile") == profile_id:
        original.update(batch=batch, reverse_order=reverse)
        atomic_write_text(path, json.dumps(original, ensure_ascii=False, indent=2)+"\n")


def show_settings(config_path, cfg, participant=None, room="1", include_identity=True,
                  for_execution=True, before_show=None, forced_execute=None, participant_details=None):
    from psychopy import gui
    values = dict(cfg)
    name, age, gender = "", "", ""
    airflow = f'{cfg.get("airflow_l_min", DEFAULT_AIRFLOW):g}'
    gender_prompt = "请选择"
    last_error = ""
    while True:
        dlg = gui.Dlg(title="气味实验参数设置", labelButtonOK="开始实验" if include_identity else "应用设置",
                      labelButtonCancel="取消")
        # Some PsychoPy Qt releases keep the stock OK/Cancel captions.
        if hasattr(dlg, "okBtn"):
            dlg.okBtn.setText("开始实验" if include_identity else "应用设置")
            dlg.cancelBtn.setText("取消")
        if last_error:
            dlg.addText(last_error, color="red")
        if "material_profile" in cfg:
            dlg.addText(f'材料版本  {cfg["material_profile"]["name"]}  ·  {cfg["batch"]} 批')
            dlg.addText(connection_summary(cfg["material_profile"], cfg["batch"]))
        dlg.addText("间隔从绿色结束计时，含评分；未满才补足，超时不再等。")
        if cfg["clean_air_channel"] is not None:
            dlg.addText(f'清洁空气 CH{cfg["clean_air_channel"]}：开始、评分及休息持续吹气；'
                        '递送时连续关空气、开气味，结束后立即切回。')
        fields = []
        private_readers = {}

        def add(key, label, initial, choices=None, tip="", private=False):
            widget = dlg.addField(label, initial=initial, choices=choices, tip=tip)
            fields.append((key, label))
            # PsychoPy Qt logs edited field values at DEBUG. Read identity
            # widgets directly on OK so keystrokes never enter those handlers.
            if private and hasattr(widget, "blockSignals"):
                widget.blockSignals(True)
                private_readers[key] = widget.currentText if choices else widget.text

        if include_identity:
            add("participant", "被试编号", participant or "", private=True)
            dlg.addText("姓名、年龄和性别选填，仅保存在本机。")
            add("name", "姓名", name, private=True)
            add("age", "年龄（周岁）", age, private=True)
            add("gender", "性别", gender or gender_prompt, choices=[gender_prompt, *GENDERS[1:]], private=True)
            add("room", "房间", room, choices=["1", "2"])
            add("airflow_l_min", "气流量（L/min）", airflow, tip="仅记录，请在仪器上手动设置。")
        for key, label in NUMERIC_FIELDS:
            add(key, label, str(values[key]))
        add("delay_calibrated", "全局 delay 已完成鼻端实测", bool(values["delay_calibrated"]),
            tip="尚未测量时请保持不勾选，使用演示模式。")
        dlg.addText("例：1200 ms = 1.2 秒，绿色出现前 1.2 秒发送开阀指令。")
        dlg.addText("通道延迟留空时使用全局值。真实控制和核对状态仅本次有效。" if "material_profile" in cfg
                    else "CSV 的通道 delay 留空时使用上面的全局 delay。")
        if "material_profile" not in cfg:
            add("batch", "当前气味批次", str(values["batch"]))
        preview, real = "演示（不连接仪器）", "真实控制"
        mode_choices = [preview, real] if forced_execute is None else [real if forced_execute else preview]
        add("mode", "运行模式", real if values["execute_hardware"] else preview, choices=mode_choices)
        port_tip = "填写完整设备路径，例如 /dev/cu.usbmodem1101" if sys.platform == "darwin" else "例如 COM5"
        add("port", "串口（留空自动查找）", values["port"] or "", tip=port_tip)
        add("fullscreen", "全屏呈现", bool(values["fullscreen"]))
        add("mapping_confirmed", "已核对当前批次的瓶子与通道", bool(values["mapping_confirmed"]))
        add("save_defaults", "保存参数，下次继续使用", True)
        if hasattr(dlg, "requiredMsg"):
            dlg.requiredMsg.hide()
        if before_show:
            before_show(dlg)
        dlg.show()
        if not dlg.OK:
            return None
        raw = {key: dlg.data[label] if isinstance(dlg.data, Mapping) else dlg.data[i]
               for i, (key, label) in enumerate(fields)}
        raw.update({key: read() for key, read in private_readers.items()})
        participant = str(raw.get("participant", participant or "")).strip()
        room = str(raw.get("room", room))
        if include_identity:
            airflow = str(raw["airflow_l_min"]).strip()
            name, age = str(raw["name"]), str(raw["age"])
            gender = "" if raw["gender"] == gender_prompt else raw["gender"]
        try:
            if include_identity and not participant:
                raise ValueError("请填写被试编号。")
            for key, _ in NUMERIC_FIELDS:
                values[key] = number(raw[key], key, strictly_positive=key in ("white_s", "yellow_s", "green_s"))
            values.update(delay_calibrated=bool(raw["delay_calibrated"]), batch=str(raw.get("batch", cfg["batch"])).strip(),
                          execute_hardware=raw["mode"] == real, port=str(raw["port"]).strip() or None,
                          fullscreen=bool(raw["fullscreen"]), mapping_confirmed=bool(raw["mapping_confirmed"]))
            if include_identity:
                details = normalize_participant(participant, name, age, gender)
            overrides = {key: values[key] for key in PERSISTED_FIELDS}
            if include_identity:
                overrides["airflow_l_min"] = airflow
            updated, odors = load_protocol(config_path,
                                           execute_override=forced_execute,
                                           overrides=overrides,
                                           profile_id=cfg.get("active_profile"),
                                           validate_hardware=for_execution)
            if raw["save_defaults"]:
                write_defaults(config_path, updated)
            if include_identity and participant_details is not None:
                participant_details.update(details)
            return updated, odors, participant, room
        except (ValueError, OSError) as exc:
            last_error = str(exc)


def main():
    import argparse
    parser = argparse.ArgumentParser(description="只设置气味实验参数，不连接设备或开始试次")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    args = parser.parse_args()
    cfg, _ = load_protocol(args.config, validate_hardware=False)
    result = show_settings(args.config, cfg, include_identity=False, for_execution=False)
    if result is not None:
        print("参数已应用。此工具没有连接串口或开始实验。")
