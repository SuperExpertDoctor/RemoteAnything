"""Monotone cubic Hermite interpolation, using the PCHIP slope rules."""

import math


def number(value):
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (ValueError, TypeError):
        return None


def slopes(points):
    if len(points) < 2:
        return [0.0] * len(points)
    h = [b[0] - a[0] for a, b in zip(points, points[1:])]
    if min(h) <= 0:
        raise ValueError("采样时间必须递增。")
    d = [(b[1] - a[1]) / dt for a, b, dt in zip(points, points[1:], h)]
    if len(points) == 2:
        return [d[0], d[0]]

    def edge(a, b, u, v):
        m = ((2 * a + b) * u - a * v) / (a + b)
        if m * u <= 0:
            return 0.0
        return 3 * u if u * v < 0 and abs(m) > 3 * abs(u) else m

    result = [edge(h[0], h[1], d[0], d[1])]
    for i in range(1, len(d)):
        u, v = d[i - 1], d[i]
        w1, w2 = 2 * h[i] + h[i - 1], h[i] + 2 * h[i - 1]
        result.append(0.0 if u * v <= 0 else (w1 + w2) / (w1 / u + w2 / v))
    result.append(edge(h[-1], h[-2], d[-1], d[-2]))
    return result


def cubics(points):
    """Yield cubic Bezier controls equivalent to the Hermite interpolant."""
    m = slopes(points)
    for i, ((x, y), (u, v)) in enumerate(zip(points, points[1:])):
        r = (u - x) / 3
        yield (x + r, y + r * m[i]), (u - r, v - r * m[i + 1]), (u, v)


def segment(samples, column, gap):
    chunks, current = [], []
    for sample in samples:
        t, value = sample[0], sample[column]
        if value is None or (
            current and (t - current[-1][0] > gap or t <= current[-1][0])
        ):
            if current:
                chunks.append(current)
            current = []
        if value is not None:
            current.append((t, value))
    if current:
        chunks.append(current)
    return chunks
