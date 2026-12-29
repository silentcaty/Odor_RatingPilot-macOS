"""Qt-only drawing primitives shared by the two non-activating monitors."""
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple
from qt_compat import C, G, W, font_families

INK = "#233238"
MUTED = "#576971"
BLUE = "#066F86"
TEAL = "#067656"
RED = "#B13044"
AMBER = "#925500"
LINE = "#DDE6EA"
PAPER = "#F5F8F9"
TRACES = ("#086FE1", "#00897D", "#8A4CC6")


class Tone(NamedTuple):
    ink: str
    line: str
    wash: str


NEUTRAL = Tone("#465870", "#899AAF", "#E9EEF5")
YELLOW = Tone("#895100", "#E7A000", "#FFF0B7")
GREEN = Tone("#00693F", "#09A065", "#CBF4DE")
WHITE = Tone("#415574", "#95A6BC", "#EDF1F8")
RATING = Tone("#384DA7", "#5F71D3", "#E7EBFF")
MEMORY = Tone("#6744A3", "#9270C6", "#F1EAFD")
AIR = Tone("#25608B", "#679EC9", "#E4F2FC")
ODOR = Tone("#A14523", "#D76A38", "#FFEADB")
FAIL = Tone("#982F3F", "#C73850", "#FFE1E6")


def phase_tone(key):
    if key.startswith("practice_"):
        key = key[len("practice_"):]
        if key in ("ratings", "intro", "done"):
            return RATING
    if key.startswith("memory_"):
        return MEMORY
    return {"white": WHITE, "yellow": YELLOW, "green": GREEN, "odor_ratings": RATING,
            "odor_irritation": RATING}.get(key, NEUTRAL)


@lru_cache(maxsize=1)
def ui_family():
    available = font_families()
    for name in ("PingFang SC", "Heiti SC", "Microsoft YaHei UI", "Microsoft YaHei", "微软雅黑",
                 "Noto Sans CJK SC", "Source Han Sans SC", "Source Han Sans CN", "SimHei", "SimSun"):
        if name in available:
            return name
    return W.QApplication.font().family()


@lru_cache(maxsize=40)
def face(size, bold=False):
    font = G.QFont(ui_family())
    font.setPixelSize(size)
    font.setStyleStrategy(G.QFont.StyleStrategy.PreferAntialias)
    font.setHintingPreference(G.QFont.HintingPreference.PreferVerticalHinting)
    font.setWeight(G.QFont.Weight.DemiBold if bold else G.QFont.Weight.Normal)
    return font


def text(p, x, y, w, h, label, color=INK, size=13, bold=False, align=C.Qt.AlignmentFlag.AlignLeft):
    if w < 1 or h < 1:
        return
    p.setFont(face(size, bold))
    p.setPen(G.QColor(color))
    value = p.fontMetrics().elidedText(str(label), C.Qt.TextElideMode.ElideRight, int(w))
    p.drawText(C.QRect(int(x), int(y), int(w), int(h)), align | C.Qt.AlignmentFlag.AlignVCenter, value)


def rounded(p, rect, fill, radius=5, border=None):
    p.save()
    p.setRenderHint(G.QPainter.RenderHint.Antialiasing)
    p.setBrush(G.QColor(fill))
    p.setPen(G.QColor(border) if border else C.Qt.PenStyle.NoPen)
    p.drawRoundedRect(C.QRectF(rect), radius, radius)
    p.restore()


def dot(p, x, y, color, radius=3):
    p.save()
    p.setRenderHint(G.QPainter.RenderHint.Antialiasing)
    p.setPen(C.Qt.PenStyle.NoPen)
    p.setBrush(G.QColor(color))
    p.drawEllipse(C.QPointF(x, y), radius, radius)
    p.restore()


def badge(p, rect, label, tone):
    rounded(p, rect, tone.wash, 5)
    text(p, rect.x()+4, rect.y(), rect.width()-8, rect.height(), label, tone.ink, 12, True, C.Qt.AlignmentFlag.AlignCenter)


def icon(p, x, y, signal=False):
    rounded(p, C.QRect(x, y, 27, 27), "#E1F4F8", 7)
    p.save()
    p.setRenderHint(G.QPainter.RenderHint.Antialiasing)
    p.setPen(G.QPen(G.QColor(BLUE), 1.75, C.Qt.PenStyle.SolidLine, C.Qt.PenCapStyle.RoundCap, C.Qt.PenJoinStyle.RoundJoin))
    if signal:
        path = G.QPainterPath(C.QPointF(x+4, y+14))
        path.cubicTo(x+9, y+14, x+8, y+6, x+11, y+6)
        path.cubicTo(x+14, y+6, x+13, y+21, x+16, y+21)
        path.cubicTo(x+19, y+21, x+18, y+13, x+23, y+13)
        p.drawPath(path)
    else:
        p.drawRoundedRect(x+5, y+6, 17, 12, 2, 2)
        p.drawLine(x+14, y+18, x+14, y+21)
        p.drawLine(x+10, y+21, x+18, y+21)
    p.restore()


@lru_cache(maxsize=1)
def lab_art():
    """The original IPCAS artwork is bundled verbatim with both distributions."""
    return G.QPixmap(str(Path(__file__).resolve().parents[1] / "docs" / "lab_logo.png"))


@lru_cache(maxsize=1)
def lab_icon():
    # The title bar is only a few pixels high. Show the pictogram without the wordmark.
    source = lab_art()
    if source.isNull():
        return W.QApplication.style().standardIcon(W.QStyle.StandardPixmap.SP_ComputerIcon)
    mark = G.QPixmap(512, 512)
    mark.fill(C.Qt.GlobalColor.transparent)
    painter = G.QPainter(mark)
    painter.setRenderHint(G.QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(G.QPainter.RenderHint.SmoothPixmapTransform)
    mask = G.QPainterPath()
    mask.addRoundedRect(C.QRectF(0, 0, 512, 512), 96, 96)
    painter.setClipPath(mask)
    painter.drawPixmap(mark.rect(), source, C.QRect(57, 705, 619, 619))
    painter.end()
    return G.QIcon(mark)


class Monitor(W.QWidget):
    def __init__(self, source, title):
        super().__init__(None, C.Qt.WindowType.Window | C.Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(C.Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFocusPolicy(C.Qt.FocusPolicy.NoFocus)
        self.setWindowTitle(title)
        self.setWindowIcon(lab_icon())
        self.source = source
        self.setMinimumSize(420, 215)
