"""Shared presentation timing. UI and clock are injected for offline checks."""
from protocol import timing_plan


def present_odor(ui, valve, odor, cfg, previous_end=None, record=None):
    # Update the in-memory row at each transition so an aborted presentation
    # retains the visual onsets already observed. No disk writes during cues.
    record = record if record is not None else {}
    timeline = getattr(ui, "timeline", None)
    delay = odor["onset_delay_s"]
    # The interval runs from the preceding green end/close to this white cue.
    # Ratings are inside the interval, so only the remainder is waited out.
    earliest_white = ui.now()
    if previous_end is not None:
        earliest_white = max(earliest_white, previous_end + cfg["inter_trial_s"])
    wait_on = ui.now()
    if earliest_white > wait_on:
        ui.inter_odor_wait(earliest_white)
    record.update(inter_odor_wait_on_s=wait_on, inter_odor_wait_duration_s=ui.now()-wait_on)
    white = ui.fixation("white")
    if timeline:
        timeline.phase("white", white)
    record["white_on_s"] = white
    record["previous_trial_end_s"] = previous_end
    yellow_target = white + cfg["white_s"]
    # Keep clean air through white/yellow until the actual odor delivery target.
    ui.hold_until(yellow_target)
    yellow = ui.fixation("yellow")
    if timeline:
        timeline.phase("yellow", yellow)
    record["yellow_on_s"] = yellow
    plan = timing_plan(yellow, delay, cfg)
    record.update(plan)
    ui.hold_until(plan["valve_target_s"])
    air_closed, opened = valve.switch_channel(odor["channel"])
    if air_closed is not None:
        record.update(clean_air_off_before_s=air_closed["command_before_s"],
                      clean_air_off_after_s=air_closed["command_after_s"],
                      air_to_odor_gap_ms=(opened["command_before_s"]-air_closed["command_after_s"])*1000)
    record.update(valve_on_before_s=opened["command_before_s"], valve_on_after_s=opened["command_after_s"])
    ui.hold_until(plan["green_target_s"])
    green = ui.fixation("green")
    if timeline:
        timeline.phase("green", green)
    record["green_on_s"] = green
    close_target = green + cfg["green_s"]
    ui.hold_until(close_target)
    closed, air_opened = valve.switch_channel(cfg["clean_air_channel"])
    record.update(valve_off_before_s=closed["command_before_s"], valve_off_after_s=closed["command_after_s"])
    if air_opened is not None:
        record.update(clean_air_on_before_s=air_opened["command_before_s"],
                      clean_air_on_after_s=air_opened["command_after_s"],
                      odor_to_air_gap_ms=(air_opened["command_before_s"]-closed["command_after_s"])*1000)
    # Reveal the pre-built ratings page directly. No intervening white frame.
    green_off = ui.begin_odor_ratings()
    if timeline:
        timeline.phase("odor_ratings", green_off)
    record["green_off_s"] = green_off
    record["odor_ratings_on_s"] = green_off
    record["rating_transition_s"] = green_off - closed["command_after_s"]
    arrival_estimate = opened["command_before_s"] + delay
    alignment_error = arrival_estimate - green
    open_lateness = opened["command_before_s"] - plan["valve_target_s"]
    close_lateness = closed["command_before_s"] - close_target
    close_completion_lateness = closed["command_after_s"] - close_target
    green_duration = green_off - green
    green_duration_error = green_duration - cfg["green_s"]
    tolerance = cfg["timing_tolerance_s"]
    record.update(dict(white_on_s=white, yellow_on_s=yellow, green_on_s=green,
                green_off_s=green_off, **plan, close_target_actual_green_s=close_target,
                valve_on_before_s=opened["command_before_s"],
                valve_on_after_s=opened["command_after_s"],
                valve_off_before_s=closed["command_before_s"],
                valve_off_after_s=closed["command_after_s"],
                valve_open_lateness_s=open_lateness, valve_close_lateness_s=close_lateness,
                valve_close_completion_lateness_s=close_completion_lateness,
                valve_open_duration_s=closed["command_before_s"] - opened["command_before_s"],
                estimated_arrival_s=arrival_estimate,
                estimated_arrival_minus_green_s=alignment_error,
                green_visual_duration_s=green_duration,
                green_visual_duration_error_s=green_duration_error,
                timing_pass=abs(alignment_error) <= tolerance and
                    abs(open_lateness) <= tolerance and abs(close_lateness) <= tolerance and
                    abs(close_completion_lateness) <= tolerance and
                    abs(green_duration_error) <= tolerance,
                timing_evidence="command_and_flip_only_not_measured_arrival"))
    return record
