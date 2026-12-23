"""Test-only configuration, independent of the lab's real hardware settings."""
import csv
import json
from pathlib import Path


def write_test_protocol(folder):
    folder = Path(folder)
    cfg = dict(execute_hardware=False, mapping_confirmed=False, port=None,
               odors_file="odors.csv", batch="A", fullscreen=False, window_size=[1280,800],
               white_s=2.0, yellow_s=2.0, green_s=3.0, delay_ms=2000.0,
               delay_calibrated=False, inter_trial_s=15.0, question_gap_s=.8,
               response_timeout_s=0, rest_every=0, rest_s=0, repeats=1,
               randomize=True, seed_salt="offline_tests", timing_tolerance_s=.05,
               clean_air_channel=12, include_irritation=False,
               grouping_draft=dict(positive_min=5,negative_max=3,familiar_min=5,
                                   unfamiliar_max=3,irritation_max=2,
                                   memory_positive_min=4,memory_negative_max=2))
    config_path = folder/"config.json"
    config_path.write_text(json.dumps(cfg),encoding="utf-8")
    with (folder/"odors.csv").open("w",encoding="utf-8",newline="") as f:
        writer=csv.writer(f)
        writer.writerow(["batch","odor_id","operator_label","channel","onset_delay_ms"])
        for channel in range(1,12):
            writer.writerow(["A",f"O{channel:02d}",f"待填写实际气味{channel:02d}",channel,""])
    return config_path
