"""Display-only calculations on the session clock. Never resample recorded data."""
from __future__ import annotations

import math
import sys


GAP_S = .5
BURST_S = .012
MEAN_RADIUS_S = .04


def _spread_bursts(rows, first, stop):
    """Estimate display times only. End each burst at its last host timestamp.

    One delayed read can be followed a few ms later by the rest of the same
    backlog. Group those reads, without moving individually timed streams.
    There is no earlier anchor for the first block after a gap.
    """
    start = rows[first][0]
    while first+1 < stop and rows[first+1][0] == start:
        first += 1
    times, values = [start], [rows[first][2]]
    i = first+1
    while i < stop:
        t = rows[i][0]
        end = i+1
        if end < stop and rows[end][0] == t:
            while end < stop and rows[end][0]-t <= BURST_S:
                end += 1
        last = rows[end-1][0]
        step = (last-start)/(end-i)
        for j in range(i, end):
            # Do not display a measurement later than its actual receipt.
            times.append(min(rows[j][0], last-(end-1-j)*step))
            values.append(rows[j][2])
        start, i = last, end
    return times, values


def _local_mean(times, values):
    """Centered time window, linear cost, no assumed device sample rate."""
    lo = hi = 0
    total = 0.
    out = []
    for t in times:
        while hi < len(times) and times[hi] <= t+MEAN_RADIUS_S:
            total += values[hi]
            hi += 1
        while times[lo] < t-MEAN_RADIUS_S:
            total -= values[lo]
            lo += 1
        if not math.isfinite(total):
            return values
        out.append(total/(hi-lo))
    return out


def breathing_trace(rows, start, end, width):
    """Input 2 only. Smooth before screen reduction and never filter across gaps.

    Include context outside the viewport in rows so zooming or scrolling
    does not move the first/last visible peak. Never change source rows.
    """
    lines = []
    first = 0
    for stop in range(1, len(rows)+1):
        if stop < len(rows) and 0 <= rows[stop][0]-rows[stop-1][0] <= GAP_S:
            continue
        times, values = _spread_bursts(rows, first, stop)
        first = stop
        # Two light, centered passes soften steps without a fixed one-sided lag.
        values = _local_mean(times, _local_mean(times, values))
        visible = [(t, y) for t, y in zip(times, values) if start <= t <= end]
        if visible:
            # Limit expensive antialiased vertices on long windows and high DPI.
            stride = max(1, len(visible)//max(1, 2*width))
            lines.append(visible[:-1:stride] + visible[-1:])
    return lines


def received_rate(rows):
    """Mean complete rows per second, excluding the unbounded first read."""
    if not rows or rows[-1][0]-rows[0][0] < 1:
        return None
    i = 1
    while rows[i][0] == rows[0][0]:
        i += 1
    return (len(rows)-i)/(rows[-1][0]-rows[0][0])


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
            if row[0] - previous > GAP_S:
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
        gap = t - previous > GAP_S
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
