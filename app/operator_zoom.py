"""Operator-only zoom. Do not change the process DPI or participant display."""
from functools import lru_cache
import re

from qt_compat import C, W
from theme import STYLE


@lru_cache(maxsize=24)
def scaled_style(percent):
    """Start with the original sizes each time so going back to 100% is exact."""
    if percent == 100:
        return STYLE

    def scale(match):
        value = int(match[2])
        minimum = 11 if match[1] else 1
        return (match[1] or "") + str(max(minimum, round(value*percent/100))) + "px"

    return re.sub(r"(font-size:\s*)?(\d+)px", scale, STYLE)


class WindowZoom(C.QObject):
    """Handle keys and wheel before an editor, spin box or scroll area can use them."""
    changed = C.pyqtSignal(int)

    def __init__(self, window, minimum=70, maximum=140):
        super().__init__(window)
        self.minimum = minimum
        self.maximum = maximum
        self.percent = 100
        self._wheel = 0
        self._input = _ZoomInput(self)
        window.installEventFilter(self)
        W.QApplication.instance().aboutToQuit.connect(self.detach)

    def eventFilter(self, target, event):
        # Only while the window is visible. In particular, never leave a
        # Python application-wide filter installed during Qt teardown.
        if event.type() == C.QEvent.Type.Show:
            W.QApplication.instance().installEventFilter(self._input)
        elif event.type() == C.QEvent.Type.Hide:
            self.detach()
        return False

    def detach(self):
        app = W.QApplication.instance()
        if app is not None:
            app.removeEventFilter(self._input)

    def set_percent(self, percent):
        # A specific zoom also exits automatic fit, even at the same size.
        self.percent = max(self.minimum, min(self.maximum, percent))
        self.changed.emit(self.percent)

    def step(self, direction):
        # Fitting a window can yield arbitrary percentages between the stops.
        current = self.percent
        target = (current//10+1)*10 if direction > 0 else ((current-1)//10)*10
        self.set_percent(target + (direction - (1 if direction > 0 else -1))*10)


class _ZoomInput(C.QObject):
    """Only this top-level window, even when an input field has focus."""
    def eventFilter(self, target, event):
        kind = event.type()
        events = C.QEvent.Type
        if kind not in (events.Wheel, events.ShortcutOverride, events.KeyPress):
            return False
        zoom = self.parent()
        if not isinstance(target, W.QWidget) or target.window() is not zoom.parent():
            return False
        # On macOS Qt maps Command to ControlModifier by default.
        mods = event.modifiers()
        flags = C.Qt.KeyboardModifier
        if not mods & flags.ControlModifier or mods & (flags.AltModifier | flags.MetaModifier):
            return False
        if kind == events.Wheel:
            # A high-resolution wheel may deliver several small deltas per notch.
            delta = event.angleDelta().y() or event.pixelDelta().y()*3
            if not delta:
                return False
            if zoom._wheel*delta < 0:
                zoom._wheel = 0
            zoom._wheel += delta
            steps = int(zoom._wheel/120)
            zoom._wheel -= steps*120
            if steps:
                zoom.step(steps)
        else:
            key = C.Qt.Key
            sign = {key.Key_Plus: 1, key.Key_Equal: 1, key.Key_Minus: -1, key.Key_0: 0}.get(event.key())
            if sign is None:
                return False
            if kind == events.KeyPress:
                zoom._wheel = 0
                if sign:
                    zoom.step(sign)
                else:
                    zoom.set_percent(100)
        event.accept()
        return True
