"""State for the four odor scales. Hover never changes an answer."""


def nearest_value(mx, my, y, x_start, x_end, count, vertical_margin=.06):
    if abs(my-y) > vertical_margin or mx < x_start-.05 or mx > x_end+.05:
        return None
    step = (x_end-x_start)/(count-1)
    return min(range(1, count+1), key=lambda value: abs(mx-(x_start+(value-1)*step)))


class RatingsState:
    def __init__(self, keys, onset):
        self.onset = onset
        self.rows = {key: dict(value=None, first_choice_rt_s=None, last_choice_rt_s=None,
                              selection_count=0, timeout=False, page_on_s=onset,
                              confirm_rt_s=None, confirmed=False, submit_via="") for key in keys}

    @property
    def missing(self):
        return [key for key, row in self.rows.items() if row["value"] is None]

    def choose(self, key, value, now):
        if type(value) is not int or not 1 <= value <= 7:
            raise ValueError("气味评分必须为 1–7 的整数。")
        row = self.rows[key]
        row["value"] = value
        row["selection_count"] += 1
        row["last_choice_rt_s"] = now-self.onset
        if row["first_choice_rt_s"] is None:
            row["first_choice_rt_s"] = now-self.onset

    def snapshot(self):
        return {key: dict(row) for key, row in self.rows.items()}

    def submit(self, now, via):
        if self.missing:
            return None
        if via not in ("space", "button"):
            raise ValueError("未知确认方式。")
        for row in self.rows.values():
            row.update(confirm_rt_s=now-self.onset, confirmed=True, submit_via=via)
        return self.snapshot()
