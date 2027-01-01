"""The lab mark as independent vector strokes. All times are seconds from first paint."""
from functools import lru_cache
from math import pi, sin

from qt_compat import C, G

INK = "#48494B"
LETTER = "#515254"
BLUE = "#60BDD8"
DURATION = 2.68
ART_WIDTH, ART_HEIGHT = 1200, 813
F = C.QPointF
R = C.QRectF
NO_PEN = C.Qt.PenStyle.NoPen
NO_FILL = C.Qt.BrushStyle.NoBrush


def ramp(value, start=0., end=1.):
    x = max(0., min(1., (value - start) / (end - start)))
    return x * x * (3 - 2 * x)


def path(points):
    result = G.QPainterPath(F(*points[0]))
    for segment in points[1:]:
        if len(segment) == 2:
            result.lineTo(*segment)
        elif len(segment) == 4:
            result.quadTo(*segment)
        else:
            result.cubicTo(*segment)
    return result


def pen(color, width):
    return G.QPen(G.QColor(color), width, C.Qt.PenStyle.SolidLine,
                  C.Qt.PenCapStyle.RoundCap, C.Qt.PenJoinStyle.RoundJoin)


def dot(p, x, y, radius, color):
    p.setPen(NO_PEN)
    p.setBrush(G.QColor(color))
    p.drawEllipse(F(x, y), radius, radius)


# Each curve runs from the mouth of the flask up through the air.
def _currents():
    return tuple(path(curve) for curve in (
        ((-5, 350), (35, 201, 207, 36, 410, 4)),
        ((100, 413), (128, 289, 240, 143, 412, 63)),
        ((421, 382), (242, 464, 137, 365, 327, 192), (361, 162, 385, 144, 412, 130)),
        ((419, 356), (284, 435, 255, 335, 350, 291), (378, 272, 398, 262, 414, 260)),
        ((415, 357), (337, 400, 332, 346, 415, 316)),
        ((405, 424), (329, 461, 260, 476, 135, 451)),
    ))


def _air(p, seconds, inhale):
    p.setBrush(NO_FILL)
    curves = _currents()
    for i, curve in enumerate(curves):
        p.setPen(pen("#e8ebec" if i else "#f6fafa", 4.4 if i else 8.0))
        p.drawPath(curve)
    for index, position, r, travel in ((2, .44, 11, .09), (3, .78, 10, .13),
                                        (4, .48, 7, .15), (5, .46, 9, -.22)):
        curve = curves[index]
        u = position - travel * inhale
        pt = curve.pointAtPercent(curve.percentAtLength(curve.length() * u))
        dot(p, pt.x(), pt.y(), r * (1 + .11 * inhale), BLUE)
    # Two short wisps converge just ahead of the nose and dissolve.
    for begin, duration in ((.30, .88), (1.40, .75)):
        for i in range(3):
            t = (seconds - begin - .095 * i) / duration
            if 0 < t < 1:
                pt = path(((317, 443), (330, 376 - 30 * i, 267, 376, 234, 418))).pointAtPercent(t)
                dot(p, pt.x(), pt.y(), (5 + i * 1.6) * sin(pi * t), "#96DEF1")


def _flask(p, seconds, inhale):
    p.save()
    p.translate(365, 734)
    p.rotate(-2.8 * inhale)
    p.translate(-365, -734)
    silhouette = path(((303, 476), (356, 463), (379, 537), (435, 624),
                       (432, 731), (398, 755, 339, 754, 321, 738),
                       (329, 551), (303, 476)))
    p.fillPath(silhouette, G.QColor("white"))
    p.setPen(pen("white", 8))
    p.drawLine(F(301, 476), F(359, 462))
    p.save()
    p.setClipPath(silhouette, C.Qt.ClipOperation.IntersectClip)
    wave = sin(10 * seconds) * (1 - ramp(seconds, 2.12, 2.55)) * 6
    liquid = path(((331, 596 + wave), (368, 595 - 2 * wave, 390, 607 + wave, 421, 595),
                   (420, 729), (394, 746, 346, 743, 326, 734), (331, 596 + wave)))
    p.fillPath(liquid, G.QColor(BLUE))
    for x, start, size in ((357, .18, 7), (382, .48, 4), (367, 1.18, 5), (344, 1.46, 4)):
        t = (seconds - start) / .91
        if 0 < t < 1:
            dot(p, x + 5 * sin(t * 7), 716 - 105 * t, size * sin(pi * t), "#BBEDFA")
    p.setPen(pen("#505357", 5))
    for x, y, length in ((314, 502, 17), (320, 534, 23), (327, 573, 23),
                         (326, 611, 44), (326, 661, 54), (323, 708, 64)):
        p.drawLine(F(x, y), F(x + length, y - length * .23))
    p.restore()
    p.restore()


def _glint(p, x, y, radius):
    # A four-point highlight on the exhale. It disappears before the logo settles.
    p.save()
    p.translate(x, y)
    p.scale(radius * .82, radius)
    p.fillPath(path(((0, -1), (.12, -.12, 1, 0), (.12, .12, 0, 1),
                     (-.12, .12, -1, 0), (-.12, -.12, 0, -1))), G.QColor(BLUE))
    p.restore()


def _face(p, seconds, inhale):
    # A small tilt about the cheek moves the nose toward the vial. The eye
    # closes a fraction later than the head and relaxes before it settles.
    p.save()
    p.translate(16 * inhale, 523 - 3 * inhale)
    p.rotate(-3.0 * inhale)
    p.translate(0, -523)
    face = path(((-85, 212), (48, 225, 137, 341, 160, 420),
                 (226 + 6 * inhale, 438 - 3 * inhale),
                 (240 + 6 * inhale, 441, 202, 554, 191, 591),
                 (139, 722, 45, 772, -85, 768), (-85, 212)))
    p.fillPath(face, G.QColor("#ffffff"))
    blink = max(ramp(seconds, .54, .80) - ramp(seconds, 1.20, 1.56),
                ramp(seconds, 1.77, 1.94) - ramp(seconds, 2.02, 2.26))
    p.setBrush(NO_FILL)
    p.setPen(pen(INK, 20 - blink * 6))
    p.drawPath(path(((84 - 16 * blink, 352 + 39 * blink),
                     (93, 382 - 33 * blink, 102 + 16 * blink, 410 - 27 * blink))))
    if inhale > 0:
        p.setPen(NO_PEN)
        blush = G.QColor("#90D9EC")
        blush.setAlphaF(.50 * inhale)
        p.setBrush(blush)
        p.drawEllipse(F(65, 450), 27 * inhale, 12 * inhale)
    for x, y, radius, start in ((40, 344, 18, .77), (70, 307, 11, .92)):
        t = (seconds - start) / .65
        if 0 < t < 1:
            _glint(p, x, y - t * 24, radius * sin(pi * t))
    p.setBrush(NO_FILL)
    p.setPen(pen(INK, 12))
    p.drawPath(path(((44, 539 - 15 * inhale), (77, 577, 141, 615 + 8 * inhale, 199, 610))))
    p.restore()


def draw_mark(p, seconds):
    """Paint in the original 397 × 813 coordinate space."""
    a = ramp(seconds, .17, .94) - ramp(seconds, 1.11, 1.72)
    b = ramp(seconds, 1.60, 1.99) - ramp(seconds, 2.03, 2.56)
    inhale = a + .52 * b
    p.save()
    border = G.QPainterPath()
    border.addRoundedRect(R(0, 0, 397, 813), 78, 78)
    square = G.QPainterPath()
    square.addRect(R(180, 0, 217, 813))
    border = border.united(square)
    p.setClipPath(border, C.Qt.ClipOperation.IntersectClip)
    p.fillRect(R(0, 0, 397, 813), G.QColor(INK))
    _air(p, seconds, inhale)
    _flask(p, seconds, inhale)
    p.restore()
    # Let the white cheek merge seamlessly with the white paper.
    _face(p, seconds, inhale)

# Single-line Latin lettering. The advance includes the space to the next
# glyph. A tuple with four/six coordinates denotes a quadratic/cubic curve.
_ROUND = ((65, 66), (65, 21, 2, 21, 2, 66), (2, 111, 65, 111, 65, 66))
_LATIN = {
    " ": (74,),
    "H": (101, ((3, 3), (3, 98)), ((3, 49), (72, 49)), ((72, 3), (72, 98))),
    "u": (80, ((2, 33), (2, 73), (2, 111, 56, 104, 56, 68)), ((56, 33), (56, 98))),
    "m": (131, ((2, 33), (2, 98)), ((2, 61), (2, 25, 54, 18, 54, 57), (54, 98)),
          ((54, 61), (54, 25, 106, 18, 106, 57), (106, 98))),
    "a": (78, ((6, 40), (28, 25, 55, 31, 55, 56), (55, 98)),
          ((54, 61), (27, 61), (-13, 61, -3, 105, 28, 99), (51, 97, 55, 77))),
    "n": (82, ((2, 33), (2, 98)), ((2, 61), (2, 25, 58, 18, 58, 57), (58, 98))),
    "O": (119, ((97, 51), (97, -15, 1, -15, 1, 51), (1, 117, 97, 117, 97, 51))),
    "l": (32, ((4, 0), (4, 98))),
    "f": (60, ((45, 3), (32, -6, 12, 0, 12, 21), (12, 98)), ((0, 33), (37, 33))),
    "c": (78, ((59, 43), (38, 18, 2, 36, 2, 66), (2, 96, 38, 111, 59, 88))),
    "t": (60, ((14, 13), (14, 78), (14, 101, 31, 103, 43, 95)), ((0, 33), (39, 33))),
    "i": (32, ((4, 6), (4, 8)), ((4, 33), (4, 98))),
    "o": (86, _ROUND),
    "r": (58, ((2, 33), (2, 98)), ((2, 62), (7, 32, 36, 32))),
    "y": (81, ((1, 33), (32, 99)), ((63, 33), (24, 119), (18, 134, 3, 131, -3, 127))),
    "L": (85, ((3, 3), (3, 98), (61, 98))),
    "b": (86, ((2, 0), (2, 98)), _ROUND),
    "I": (44, ((4, 3), (4, 98))),
    "P": (98, ((3, 98), (3, 3), (39, 3), (84, 3, 84, 65, 39, 65), (3, 65))),
    "C": (105, ((82, 16), (51, -13, 2, 5, 2, 51), (2, 96, 51, 115, 82, 86))),
    "A": (111, ((0, 98), (44, 3), (47, 3), (90, 98)), ((18, 66), (73, 66))),
    "S": (90, ((65, 11), (39, -8, 5, 3, 5, 25), (5, 56, 68, 42, 68, 74),
              (68, 102, 28, 107, 2, 89))),
}

# Pen lifts follow the stroke order of the seven characters. Separating
# the strokes keeps the counters open as the brush turns a corner.
_ROOF = (((45, 6), (58, 9)), ((9, 20), (8, 33)), ((9, 20), (92, 20), (89, 33)))
_HAN = {
    "人": (14, ((48, 9), (49, 54, 38, 73, 7, 91)), ((48, 38), (62, 70, 92, 91))),
    "类": (10.5, ((17, 9), (29, 15)), ((83, 8), (72, 15)), ((9, 25), (91, 25)),
          ((50, 5), (50, 47)), ((40, 26), (30, 39, 11, 46)),
          ((61, 26), (73, 39, 89, 45)), ((8, 62), (92, 62)),
          ((50, 54), (45, 80, 8, 94)), ((54, 63), (67, 84, 92, 94))),
    "嗅": (8.4, ((6, 22), (6, 61)), ((6, 22), (26, 22), (26, 61)), ((6, 61), (26, 61)),
          ((63, 5), (58, 13)), ((40, 14), (40, 52)), ((40, 14), (88, 14), (88, 52)),
          ((41, 27), (87, 27)), ((41, 40), (87, 40)), ((40, 52), (88, 52)),
          ((36, 68), (95, 68)), ((63, 58), (61, 84, 33, 95)),
          ((64, 68), (74, 86, 94, 94)), ((80, 59), (84, 61))),
    "觉": (10, ((20, 9), (27, 17)), ((45, 6), (51, 15)), ((81, 6), (71, 18)),
          ((9, 28), (8, 42)), ((9, 28), (92, 28), (90, 42)),
          ((23, 45), (23, 70)), ((23, 45), (76, 45), (76, 70)),
          ((50, 56), (50, 78, 31, 88, 9, 94)),
          ((57, 70), (57, 86), (57, 94, 67, 94), (84, 94), (92, 94, 93, 83))),
    "实": (10, *_ROOF, ((31, 34), (42, 40)), ((20, 48), (32, 54)),
          ((58, 33), (58, 79, 16, 94)), ((8, 65), (92, 65)),
          ((54, 70), (66, 84, 89, 93))),
    "验": (8.5, ((6, 12), (32, 12), (27, 49)), ((13, 24), (9, 49), (36, 49),
             (35, 83), (34, 95, 17, 93)), ((4, 74), (25, 70)),
          ((68, 6), (57, 24, 43, 34)), ((68, 7), (80, 23, 97, 32)),
          ((51, 41), (87, 41)), ((48, 56), (54, 73)), ((66, 53), (72, 70)),
          ((92, 54), (85, 73, 74, 89)), ((43, 90), (96, 90))),
    "室": (9.8, *_ROOF, ((23, 36), (78, 36)), ((42, 36), (22, 56), (78, 53)),
          ((68, 45), (84, 60)), ((15, 72), (85, 72)), ((50, 61), (50, 92)),
          ((8, 92), (92, 92))),
}


@lru_cache(maxsize=40)
def _glyph(letter):
    spec = _HAN.get(letter) or _LATIN[letter]
    width = spec[0] if letter in _HAN else 9
    strokes = [path(s) for s in spec[1:]]
    # A minimum time per dot/corner leaves room for lifting the pen.
    lengths = [stroke.length() for stroke in strokes]
    return width, tuple(zip(strokes, lengths)), sum(lengths) + len(strokes) * 12


def _ink(p, letter, fraction):
    width, strokes, duration = _glyph(letter)
    left = fraction * duration
    color = BLUE if letter in "嗅觉" else LETTER
    for stroke, length in strokes:
        if left <= 0:
            break
        brush = pen(color, width)
        if left < length:
            brush.setDashPattern([max(.001, left / width), 10000.])
        p.setPen(brush)
        p.drawPath(stroke)
        left -= length + 12


def _line(p, word, x, y, width, height, t, start, end):
    if t <= start:
        return
    chinese = word[0] in _HAN
    advances = [112 if chinese else _LATIN[c][0] for c in word]
    p.save()
    p.translate(x, y)
    p.scale(width / (sum(advances) - (12 if chinese else 20)), height / 100)
    p.setBrush(NO_FILL)
    # Stagger consecutive letters slightly, like a wet brush lifting.
    overlap = .33 if chinese else .64
    progress = (t - start) / (end - start) * (len(word) + overlap)
    for index, (char, step) in enumerate(zip(word, advances)):
        if index >= progress:
            break
        if char != " ":
            _ink(p, char, min(1., (progress - index) / (1 + overlap)))
        p.translate(step, 0)
    p.restore()


def draw_logo(p, bounds, seconds):
    """Fit the original composition at any screen scale, without a bitmap reveal."""
    p.save()
    scale = min(bounds.width() / ART_WIDTH, bounds.height() / ART_HEIGHT)
    p.translate(bounds.center().x() - ART_WIDTH * scale / 2,
                bounds.center().y() - ART_HEIGHT * scale / 2)
    p.scale(scale, scale)
    draw_mark(p, seconds)
    _line(p, "Human Olfaction", 433, 53, 750, 55, seconds, .04, .98)
    _line(p, "Laboratory", 433, 126, 454, 55, seconds, .76, 1.48)
    _line(p, "人类嗅觉", 438, 249, 711, 145, seconds, .48, 1.69)
    _line(p, "实验室", 438, 430, 526, 145, seconds, 1.25, 2.23)
    _line(p, "IPCAS", 441, 723, 241, 51, seconds, 1.86, 2.39)
    p.restore()
