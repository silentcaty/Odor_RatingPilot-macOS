"""A participant-facing reference for the four odor scales, before practice."""
from protocol import ODOR_QUESTIONS


# The short explanations sit below the actual response labels. Keep each on
# one line, including on the 5:4 and 4:3 displays used with older lab PCs.
_GUIDE = {
    "odor_intensity": (
        "强度", "气味有多强？",
        ("一生中闻过的最淡气味", "不强也不弱", "一生中闻过的最强气味")),
    "odor_pleasantness": (
        "愉悦度", "气味好闻吗？",
        ("您觉得最不好闻的气味", "说不上好闻或不好闻", "您觉得最好闻的气味")),
    "odor_arousal": (
        "唤醒度", "平静还是兴奋？",
        ("气味让您十分平静", "既不平静也不兴奋", "气味让您十分兴奋")),
    "odor_familiarity": (
        "熟悉度", "气味有多熟悉？",
        ("从未闻过，也认不出", "只能说出大致的类别", "闻过多次，能准确辨认")),
}
_SCORES = (1, 4, 7)


def _stimuli(ui):
    # PsychoPy uses window height as the unit on both axes. Let the text
    # columns spread on a wide screen without pushing the outer pairs apart.
    width, height = getattr(ui.win, "size", (1280, 800))
    span = min(1.54, .95 * width / height)
    detail_size = min(.030, span / 44)
    muted = "#E8E8E8"
    title_x = -.405 * span
    scores_x = [fraction * span for fraction in (-.175, .095, .365)]
    stims = [
        ui.text("如何给气味评分", (0, .370), .043),
        ui.text("请分别按自己的感受评分。介于下列描述之间时，可选 2、3、5 或 6 分。",
                (0, .301), detail_size, muted, wrap=span),
        ui.text("评分内容", (title_x, .222), .032),
        ui.text("按空格键继续", (0, -.415), .032),
    ]
    for x, score in zip(scores_x, _SCORES):
        stims.append(ui.text(f"{score} 分", (x, .222), .036))

    for row, (key, _, options) in enumerate(ODOR_QUESTIONS):
        top = .181 - row * .134
        stims.append(ui.visual.Line(ui.win, start=(-span/2, top), end=(span/2, top),
                                    lineColor="#BDBDBD" if row == 0 else "#838383",
                                    lineWidth=1, autoLog=False))
        name, question, notes = _GUIDE[key]
        stims.append(ui.text(name, (title_x, top-.040), .036))
        stims.append(ui.text(question, (title_x, top-.093), detail_size, muted))
        for x, score, note in zip(scores_x, _SCORES, notes):
            stims.append(ui.text(options[score-1], (x, top-.040), .033))
            stims.append(ui.text(note, (x, top-.093), detail_size, muted))
    return stims


def show_rating_guide(ui):
    """Show a static page and use the experiment's normal Escape handling."""
    ui.mouse.setVisible(False)
    stims = _stimuli(ui)
    ui.event.clearEvents(eventType="keyboard")
    onset = ui.flip(stims, capture="rating_guide")
    if getattr(ui, "timeline", None):
        ui.timeline.phase("rating_guide", onset)
    while "space" not in ui.keys() and not ui.smoke:
        ui.core.wait(.005, hogCPUperiod=0)
