"""Prepare the four scales before odor onset, then reveal them at green offset."""
from protocol import ODOR_QUESTIONS
from rating_state import RatingsState
from scale_widgets import DiscreteScale


class OdorRatingsPage:
    def __init__(self, ui, trial_number):
        self.ui, self.trial_number = ui, trial_number
        self.capture_prefix = "practice_" if trial_number is None else ""
        self.names = ["强度", "愉悦度", "唤醒度", "熟悉度"]
        title = "练习 · 请任意试选和改选，分数不计入结果" if trial_number is None else f"第 {trial_number} 个气味 · 请完成以下四项评分"
        self.title = ui.text(title, (0, .38), .032)
        ys = [.25, .075, -.10, -.275]
        self.scales = [DiscreteScale(ui, options, y) for (_, _, options), y in zip(ODOR_QUESTIONS, ys)]
        self.labels = [ui.text(name, (-.665, y-.014), .032, wrap=.19) for name, y in zip(self.names, ys)]
        self.hint = ui.text("四项均评分后，按空格键或点击继续", (-.16, -.413), .023, "#DCDCDC", wrap=.95)
        self.warning = ui.text("", (0, -.469), .023, "#FFD0D0")
        self.button = ui.visual.Rect(ui.win, width=.30, height=.064, pos=(.51, -.411),
                                    fillColor="#6C6C6C", lineColor="#9A9A9A", autoLog=False)
        self.button_label = ui.text("继续", (.51, -.411), .029, "#DCDCDC")
        self.state = None
        self._first_frame = None
        self.timing = None

    def practice_intro(self):
        """Display the untouched scales with the Continue button still disabled."""
        ui = self.ui
        ui.mouse.setVisible(False)
        ui.event.clearEvents(eventType="keyboard")
        title, hint = self.title.text, self.hint.text
        try:
            self.title.text = "练习预览 · 全程仅清洁空气"
            self.hint.text = "先看看四条量表，按空格开始白、黄、绿十字练习"
            onset = self.draw(capture="practice_intro")
            ui.timeline.phase("practice_intro", onset)
            while not ui.smoke and "space" not in ui.keys():
                ui.core.wait(.005, hogCPUperiod=0)
            return onset
        finally:
            self.title.text, self.hint.text = title, hint

    def prepare(self):
        """Warm the empty page before the trial, without a visible flip."""
        win = self.ui.win
        if not hasattr(win, "clearBuffer"):
            return
        self._first_frame = None
        win.clearBuffer()
        try:
            for stim in self.stimuli():
                stim.draw()
            # Capture just the scales. ui.flip adds the live mode banner once.
            frames = getattr(win, "movieFrames", None)
            if (frames is None or not hasattr(win, "getMovieFrame")
                    or not hasattr(self.ui.visual, "ImageStim")):
                return
            previous = len(frames)
            try:
                image = win.getMovieFrame(buffer="back")
                # Retina captures contain backing pixels, but PsychoPy draws
                # ImageStim's "pix" in logical points. Keep the full texture
                # and fit it to the client area so the first frame is not cropped.
                size = tuple(win.clientSize) if getattr(win, "useRetina", False) else image.size
                texture = self.ui.visual.ImageStim(
                    win, image=image, units="pix", size=size,
                    interpolate=False, autoLog=False)
                texture.draw()  # Pay the first texture upload cost here.
                self._first_size = tuple(image.size)
                self._first_frame = texture
            except Exception as exc:
                # Some backends cannot read the hidden buffer or upload this
                # texture. The original, already warmed stimuli still work.
                print(f"评分页首帧缓存不可用，改用逐项绘制。{exc}", flush=True)
            finally:
                del frames[previous:]
        finally:
            win.clearBuffer()

    def stimuli(self, hover_row=None, hover_value=None, over_button=False):
        complete = self.state is not None and not self.state.missing
        self.button.fillColor = "#909090" if complete and over_button else "#787878" if complete else "#626262"
        self.button.lineColor = "white" if complete else "#9A9A9A"
        self.button_label.color = "white" if complete else "#B8B8B8"
        stims = [self.title, *self.labels]
        for i, (spec, scale) in enumerate(zip(ODOR_QUESTIONS, self.scales)):
            selected = None if self.state is None else self.state.rows[spec[0]]["value"]
            stims.extend(scale.stimuli(selected, hover_value if hover_row == i else None))
        return [*stims, self.hint, self.button, self.button_label, self.warning]

    def draw(self, hover_row=None, hover_value=None, over_button=False, capture=None):
        return self.ui.flip(self.stimuli(hover_row, hover_value, over_button), capture)

    def begin(self):
        ui = self.ui
        ui.mouse.setVisible(True)
        ui.event.clearEvents(eventType="keyboard")
        self.previous_down = ui.mouse.getPressed()[0]
        first = self._first_frame
        capture = self.capture_prefix + "four_scales_initial"
        cached = first is not None and tuple(ui.win.size) == self._first_size
        stims = [first] if cached else self.stimuli()
        if self.timing is not None and hasattr(ui.win, "callOnFlip"):
            self.timing["ratings_cached"] = cached
            onset = ui.flip(stims, capture=capture, rating_record=self.timing)
        else:
            onset = ui.flip(stims, capture=capture)
        self.state = RatingsState([key for key, _, _ in ODOR_QUESTIONS], onset)
        return onset

    def run(self, on_change):
        ui = self.ui
        timeline = getattr(ui, "timeline", None)
        if self.state is None:
            self.begin()
        state = self.state
        on_change(state.snapshot())
        smoke_step = 0
        while True:
            keys = ui.keys()
            pos = ui.mouse.getPos()
            hover_row, hover_value = None, None
            for i, scale in enumerate(self.scales):
                value = scale.value_at(pos)
                if value is not None:
                    hover_row, hover_value = i, value
                    break
            down = ui.mouse.getPressed()[0]
            clicked = down and not self.previous_down
            self.previous_down = down
            over_button = self.button.contains(ui.mouse)
            if clicked and hover_row is not None:
                state.choose(ODOR_QUESTIONS[hover_row][0], hover_value, ui.now())
                if timeline:
                    timeline.action(self.names[hover_row], "鼠标", hover_value)
                self.warning.text = ""
                on_change(state.snapshot())
            via = "space" if "space" in keys else "button" if clicked and over_button else None
            capture = None
            if ui.smoke:
                if smoke_step == 0:
                    hover_row, hover_value = 0, 2
                    capture = self.capture_prefix + "four_scales_hover"
                elif smoke_step <= 4:
                    i = smoke_step-1
                    state.choose(ODOR_QUESTIONS[i][0], [3, 5, 4, 6][i], ui.now())
                    if timeline:
                        timeline.action(self.names[i], "模拟", [3, 5, 4, 6][i])
                    on_change(state.snapshot())
                else:
                    via = getattr(ui, "smoke_submit_via", "space")
                smoke_step += 1
            if via:
                result = state.submit(ui.now(), via)
                if timeline:
                    timeline.action("提交四项评分" if result is not None else "评分尚未填全",
                                    "模拟" if ui.smoke else "鼠标" if via == "button" else "space")
                if result is not None:
                    self.draw(hover_row, hover_value, over_button,
                              capture=self.capture_prefix + "four_scales_selected")
                    on_change(result)
                    return result
                missing_names = [self.names[i] for i, spec in enumerate(ODOR_QUESTIONS) if spec[0] in state.missing]
                self.warning.text = "请完成四项评分，还差：" + "、".join(missing_names)
            self.draw(hover_row, hover_value, over_button, capture)
