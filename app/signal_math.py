"""Display-only calculations on the session clock. Never resample recorded data."""
from __future__ import annotations

import math
import sys


def _bucket(segment, rows, begin, stop):
    """Keep endpoints and each input's extrema in original sample order."""
    if stop - begin <= 2:
        segment.extend(rows[begin:stop])
        return
    a0 = a1 = b0 = b1 = c0 = c1 = begin
    # Track row indices, not timestamps. One serial read can contain multiple
    # samples with the same receive time, including opposite peaks.
    for i in range(begin + 1, stop):
        _, a, b, c = rows[i]
        if a < rows[a0][1]:
            a0 = i
        elif a > rows[a1][1]:
            a1 = i
        if b < rows[b0][2]:
            b0 = i
        elif b > rows[b1][2]:
            b1 = i
        if c < rows[c0][3]:
            c0 = i
        elif c > rows[c1][3]:
            c1 = i
    for index in sorted({begin, a0, a1, b0, b1, c0, c1, stop - 1}):
        segment.append(rows[index])


def compact(rows, start, end, width) -> list[list[tuple]]:
    """Split a visible time-ordered list on gaps, then reduce dense pixel buckets."""
    if not rows:
        return []
    width = max(1, int(width))
    span = end - start
    if not math.isfinite(span) or span < 0:
        raise ValueError("Invalid time range")
    segments = []
    begin = 0
    previous = rows[0][0]
    if len(rows) <= max(8, width * 2):
        for i, row in enumerate(rows):
            if row[0] - previous > .5:
                segments.append(rows[begin:i])
                begin = i
            previous = row[0]
        segments.append(rows[begin:])
        return segments

    scale = width / span if span else 0
    pixel = -1
    current = []
    for i, row in enumerate(rows):
        t = row[0]
        column = min(width - 1, int((t - start) * scale))
        gap = t - previous > .5
        if column != pixel or gap:
            _bucket(current, rows, begin, i)
            if gap:
                segments.append(current)
                current = []
            begin, pixel = i, column
        previous = t
    _bucket(current, rows, begin, len(rows))
    segments.append(current)
    return segments


def ticks(start, end, width) -> list[float]:
    """Choose clock-aligned tick marks near 80 logical pixels apart."""
    span = end - start
    if not math.isfinite(span) or not math.isfinite(width) or span <= 0 or width <= 0:
        return []
    steps = (.125, .25, .5, 1., 2., 3., 4., 5., 6., 10., 12., 15., 20., 30., 60., 120.)
    # Reserve enough space for long elapsed times and for subsecond labels.
    digits = len(str(int(max(abs(start), abs(end)))))
    spacing = max(56, (digits + (4 if span < 10 else 1)) * 8)
    target = 80 * span / width
    minimum = max(1. if span >= 10 else 0., spacing * span / width)
    candidates = [step for step in steps if step >= minimum]
    if not candidates:
        return [float(math.floor(end))] if math.floor(end) >= start else []
    step = min(candidates, key=lambda value: abs(value - target))
    return [i * step for i in range(math.ceil(start / step), math.floor(end / step) + 1)]


def auto_limits(low, high) -> tuple[float, float]:
    """Pad both ends by about 10% and round outwards to readable decimal limits."""
    if not math.isfinite(low) or not math.isfinite(high):
        return -1., 1.
    # Keep both the padded span and its reciprocal finite even for outliers.
    bound = sys.float_info.max / 4
    low, high = sorted(max(-bound, min(bound, x)) for x in (low, high))
    magnitude = max(abs(low), abs(high))
    pad = (high - low) * .1 if high > low else (magnitude * .1 or 1.)
    pad = max(pad, magnitude * 1e-13, 1e-280)
    exponent = math.floor(math.log10(pad)) - 1
    quantum = 10. ** exponent
    lower = math.floor((low - pad) / quantum) * quantum
    upper = math.ceil((high + pad) / quantum) * quantum
    return round(lower, -exponent), round(upper, -exponent)
