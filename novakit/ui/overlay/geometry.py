"""The companion's geometry: its flight, where labels go, which display a point is on, the hand-drawn loop and arrow of
its own marks, and the bow every drawn curve shares. Pure math on global screen points (top-left origin), no AppKit."""
from __future__ import annotations

import math

FLIGHT_MIN, FLIGHT_MAX = 0.12, 0.20
LABEL_GAP = (20.0, 25.0)    # label pill offset from the tip, below-right of the arrow


def flight_duration(d):
    """120 ms for a hop, up to 200 ms across a big screen."""
    return FLIGHT_MIN + (FLIGHT_MAX - FLIGHT_MIN) * min(1.0, max(0.0, d) / 900.0)


def bow(sx, sy, ex, ey, k, cap):
    """The control point of a curve from s to e that bows up the screen (y down) by k of its length, at most cap."""
    dx, dy = ex - sx, ey - sy
    d = math.hypot(dx, dy)
    nx, ny = -dy / d, dx / d
    if ny > 0 or (ny == 0 and nx > 0):
        nx, ny = -nx, -ny
    lift = min(d * k, cap)
    return ((sx + ex) / 2 + nx * lift, (sy + ey) / 2 + ny * lift)


def plan_flight(sx, sy, ex, ey, t0):
    """A quadratic arc that bows up the screen (top-left origin, y down)."""
    d = math.hypot(ex - sx, ey - sy)
    if d < 1.0:
        return {"s": (ex, ey), "c": (ex, ey), "e": (ex, ey), "t0": t0, "dur": 0.0}
    return {"s": (sx, sy), "c": bow(sx, sy, ex, ey, 0.14, 56.0), "e": (ex, ey), "t0": t0, "dur": flight_duration(d)}


def ease_out(u):
    return 1.0 - (1.0 - u) ** 3


def flight_progress(f, t):
    if f["dur"] <= 0:
        return 1.0
    return min(1.0, max(0.0, (t - f["t0"]) / f["dur"]))


def quad_point(s, c, e, t):
    """The point at t (0..1) of the quadratic curve from s to e with control point c."""
    a, b, k = (1 - t) ** 2, 2 * (1 - t) * t, t * t
    return (a * s[0] + b * c[0] + k * e[0], a * s[1] + b * c[1] + k * e[1])


def bezier(f, e):
    return quad_point(f["s"], f["c"], f["e"], e)


def flight_pose(f, t):
    """(x, y, tilt degrees, scale) at time t."""
    u = flight_progress(f, t)
    e = ease_out(u)
    x, y = bezier(f, e)
    (sx, sy), (cx, cy), (ex, ey) = f["s"], f["c"], f["e"]
    tx = 2 * (1 - e) * (cx - sx) + 2 * e * (ex - cx)
    ty = 2 * (1 - e) * (cy - sy) + 2 * e * (ey - cy)
    w = math.sin(math.pi * u)
    tilt = 0.0
    if abs(tx) + abs(ty) > 1e-6:
        # The arrow points up-left (-135 deg) at rest: lean toward travel, a little.
        ang = math.degrees(math.atan2(ty, tx)) + 135.0
        while ang > 180:
            ang -= 360
        while ang < -180:
            ang += 360
        tilt = max(-20.0, min(20.0, ang * 0.35)) * w
    return x, y, tilt, 1.0 + 0.10 * w


def place_label(tip_x, tip_y, lw, lh, screen, prefer=(1, 1)):
    """Top-left of the label pill, relative to the tip, kept on the tip's screen.

    screen = (x, y, w, h) in global top-left points. prefer = (+1 right or -1
    left, +1 below or -1 above); the default sits below-right of the arrow.
    """
    sx, sy, sw, sh = screen
    right = (tip_x + LABEL_GAP[0], tip_x - lw - 8.0)
    below = (tip_y + LABEL_GAP[1], tip_y - lh - 10.0)
    ox = right[0] if prefer[0] >= 0 else right[1]
    oy = below[0] if prefer[1] >= 0 else below[1]
    if ox + lw > sx + sw - 6:
        ox = right[1]
    elif ox < sx + 6:
        ox = right[0]
    if oy + lh > sy + sh - 6:
        oy = below[1]
    elif oy < sy + 6:
        oy = below[0]
    return ox - tip_x, oy - tip_y


def arrow_label_side(x0, y0, x1, y1):
    """Put an arrow's label on the side of the tail away from the shaft."""
    return (-1 if x1 > x0 else 1, -1 if y1 > y0 else 1)


def nearest_screen(x, y, screens):
    """Index of the screen holding (x, y), else the nearest one. screens: [(x, y, w, h)]."""
    best, best_d = 0, None
    for i, (sx, sy, sw, sh) in enumerate(screens):
        cx, cy = min(max(x, sx), sx + sw), min(max(y, sy), sy + sh)
        d = math.hypot(x - cx, y - cy)
        if d == 0:
            return i
        if best_d is None or d < best_d:
            best, best_d = i, d
    return best


def circle_points(cx, cy, r, n=72):
    """A loose, hand-drawn loop: starts top-left, goes round once and overshoots a bit."""
    pts = []
    a0 = math.radians(-150)
    turn = 2 * math.pi * 1.12
    for i in range(n + 1):
        k = i / n
        a = a0 + turn * k
        rr = r * (1.0 + 0.06 * math.sin(k * math.pi) - 0.05 * k)
        pts.append((cx + rr * 1.04 * math.cos(a), cy + rr * math.sin(a)))
    return pts


def arrow_geometry(x0, y0, x1, y1):
    """Control point of a gently bent shaft, and the head angle at (x1, y1)."""
    dx, dy = x1 - x0, y1 - y0
    d = math.hypot(dx, dy)
    nx, ny = -dy / d, dx / d
    if ny > 0:
        nx, ny = -nx, -ny
    bend = min(d * 0.12, 36.0)
    cx, cy = (x0 + x1) / 2 + nx * bend, (y0 + y1) / 2 + ny * bend
    ang = math.atan2(y1 - cy, x1 - cx)
    return (cx, cy), ang
