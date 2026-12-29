"""Pure geometry and state for Nova's drawings, ported from Freefall's DrawGeometry.swift,
DrawLayer.swift (metrics), DrawOverlay.swift (hit test, secure fields), BuddyModel.swift (bubble,
confirmation timing) and CompanionNotice.swift. No AppKit here, so all of it is unit tested.

Coordinates are global screen points, top-left origin, the same space CGEvent and the companion use.

A drawing spec (what the brain sends in a {"cmd": "draw"} line), with geometry already in global points:

    shape  box|highlight|circle|ellipse|line|arrow|stroke|step|label|card|text|pen|marker|answer
    nums   box/highlight/ellipse: x y w h; circle: x y r; line/arrow: x1 y1 x2 y2;
           stroke/pen/marker: absolute points x1 y1 x2 y2 ...; step/label/card/text/answer: x y (or empty)
    el     {x, y, w, h}: the element's frame now, for drawings anchored to an element (nums empty)
    step, text, name (@id), color, keep, icon, width, speed, straight
"""
from __future__ import annotations

import math

from novakit.safety.drawing import COLORS, HEX_COLOR, MIN_ALPHA
from novakit.ui.overlay.geometry import bow, quad_point

# ---- Freefall's numbers (DrawLimits, DrawItem, DrawMetrics, Theme.Buddy) --------------------------
LIFE = 6.0                 # seconds a drawing stays before it fades, unless kept
FADE_IN, FADE_OUT = 0.15, 0.8
MAX_ON_SCREEN, MAX_KEPT = 24, 8
SHAPE_DRAW_TIME = 0.45     # a short stroke-in for shapes; ink takes its pace
BADGE = 26.0
CLOSE = 18.0
CARD_WIDTH = 260.0
ANSWER_WIDTH = 380.0
ANSWER_MAX_HEIGHT = 420.0
MARK, MARK_SPAN = 14.0, 18.0   # the Nova mark (an "N" disc) that starts every drawn word
CARD_HEADER = 20.0
NOTICE_LIMIT = 40          # the companion's notice label, in characters
SETTLE = 0.5               # a moved drawing is reported once it stood still this long
TRACK_EVERY = 0.125        # windows and elements re-read 8 times a second
REST_OFFSET = (24.0, 20.0)  # the idle companion sits this far below-right of the pointer
SPEEDS = {"slow": 0.65, "normal": 1.0, "fast": 1.6}
MAX_CONFIRM, DEFAULT_CONFIRM = 10.0, 10.0

DEFAULT_INK = (139 / 255, 120 / 255, 246 / 255, 1.0)   # Nova lavender
CARDS = ("card", "answer")
INK = ("pen", "marker")
PATHS = ("box", "highlight", "circle", "ellipse", "line", "arrow", "stroke", "pen", "marker")
def rgba(spec):
    """(r, g, b, a) 0..1 for a colour name or #RRGGBB[AA]; None for no colour. Never fainter than MIN_ALPHA."""
    if not spec:
        return None
    s = str(spec).lower()
    if s in COLORS:
        v = COLORS[s]
        return ((v >> 16) & 255) / 255, ((v >> 8) & 255) / 255, (v & 255) / 255, 1.0
    if not HEX_COLOR.fullmatch(s):
        return None
    v = int(s[1:], 16)
    if len(s) == 7:
        return ((v >> 16) & 255) / 255, ((v >> 8) & 255) / 255, (v & 255) / 255, 1.0
    a = max(v & 255, MIN_ALPHA) / 255
    v >>= 8
    return ((v >> 16) & 255) / 255, ((v >> 8) & 255) / 255, (v & 255) / 255, a


# ---- rects and points ---------------------------------------------------------------------------
def distance(a, b):
    return math.hypot(b[0] - a[0], b[1] - a[1])


def inset(r, dx, dy):
    x, y, w, h = r
    return (x + dx, y + dy, w - 2 * dx, h - 2 * dy)


def contains(r, p):
    x, y, w, h = r
    return x <= p[0] <= x + w and y <= p[1] <= y + h


def intersects(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah


def union(a, b):
    x0, y0 = min(a[0], b[0]), min(a[1], b[1])
    x1, y1 = max(a[0] + a[2], b[0] + b[2]), max(a[1] + a[3], b[1] + b[3])
    return (x0, y0, x1 - x0, y1 - y0)


def bounding(pts):
    if not pts:
        return (0.0, 0.0, 0.0, 0.0)
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))


def placement(r, points=(), anchor=None):
    x, y, w, h = r
    return {"rect": (float(x), float(y), float(w), float(h)), "points": [(float(a), float(b)) for a, b in points],
            "anchor": tuple(anchor) if anchor is not None else (x + w / 2, y + h)}


def offset(place, dx, dy):
    x, y, w, h = place["rect"]
    return {"rect": (x + dx, y + dy, w, h), "points": [(a + dx, b + dy) for a, b in place["points"]],
            "anchor": (place["anchor"][0] + dx, place["anchor"][1] + dy)}


# ---- DrawGeometry.place ------------------------------------------------------------------------------
def place(spec, element=None, bounds=None):
    """Where a spec lands (global points): {"rect", "points", "anchor"}. element: the element's frame now
    as (x, y, w, h) for anchored drawings. bounds: the display it is on. None when there is no place yet
    (an answer without one: the companion picks the top-right corner)."""
    shape, n = spec["shape"], [float(v) for v in spec.get("nums") or []]
    if element is not None:
        return place_on_element(shape, element, bounds)
    if shape == "answer" and not n:
        return None
    if shape in ("box", "highlight", "ellipse", "erase"):
        return placement(tuple(n[:4])) if len(n) == 4 else None
    if shape == "circle":
        if len(n) != 3:
            return None
        x, y, r = n
        return placement((x - r, y - r, 2 * r, 2 * r))
    if shape in ("line", "arrow"):
        if len(n) != 4:
            return None
        a, b = (n[0], n[1]), (n[2], n[3])
        return placement(bounding([a, b]), [a, b], a)
    if shape in ("stroke", "pen", "marker"):
        pts = [(n[i], n[i + 1]) for i in range(0, len(n) - 1, 2)]
        return placement(bounding(pts), pts) if len(pts) >= 2 else None
    if shape in ("step", "label", "card", "text", "answer"):
        if len(n) != 2:
            return None
        return placement((n[0] - 13, n[1] - 13, 26, 26), anchor=(n[0], n[1]))
    return None


def place_on_element(shape, el, bounds=None):
    x, y, w, h = el
    c = (x + w / 2, y + h / 2)
    if shape in ("box", "highlight"):
        return placement(inset(el, -4, -4))
    if shape == "ellipse":
        return placement(inset(el, -10, -8))
    if shape == "circle":
        r = math.hypot(w, h) / 2 + 4
        return placement((c[0] - r, c[1] - r, 2 * r, 2 * r))
    if shape == "arrow":
        a, b = arrow_to_element(el, bounds)
        return placement(bounding([a, b]), [a, b], a)
    if shape == "step":
        p = (x - 4, y + h / 2)   # pinned to the left edge, like a margin number
        return placement((p[0] - 13, p[1] - 13, 26, 26), anchor=p)
    if shape == "label":
        return placement(el, anchor=(x + w / 2, y + h + 6))
    if shape in CARDS:
        return placement(el, anchor=(x + w + 12, y))
    return None


def arrow_to_element(el, bounds=None, reach=90.0):
    """An arrow that comes in from outside the element (up-left first, then the other corners) and stops
    just short of its edge."""
    x, y, w, h = el
    c = (x + w / 2, y + h / 2)
    start = (x - reach, y - reach * 0.6)
    for dx, dy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
        s = ((x if dx < 0 else x + w) + dx * reach, (y if dy < 0 else y + h) + dy * reach * 0.6)
        if bounds is None or contains(inset(bounds, 12, 12), s):
            start = s
            break
    return start, edge_point(inset(el, -6, -6), start, c)


def edge_point(r, p, c):
    """Where the segment from p to the centre c enters r."""
    dx, dy = p[0] - c[0], p[1] - c[1]
    if dx == 0 and dy == 0:
        return c
    tx = math.inf if dx == 0 else (r[2] / 2) / abs(dx)
    ty = math.inf if dy == 0 else (r[3] / 2) / abs(dy)
    t = min(tx, ty, 1.0)
    return (c[0] + dx * t, c[1] + dy * t)


def arrow_control(a, b, straight=False):
    """Control point of a curved arrow, bending up the screen like the companion's flight; None when straight."""
    if straight or distance(a, b) <= 1:
        return None
    return bow(a[0], a[1], b[0], b[1], 0.2, 80.0)


def head_angle(a, b, control):
    f = control or a
    return math.atan2(b[1] - f[1], b[0] - f[0])


def head_corners(tip, angle, size=14.0):
    spread = math.pi / 7
    return ((tip[0] - math.cos(angle - spread) * size, tip[1] - math.sin(angle - spread) * size),
            (tip[0] - math.cos(angle + spread) * size, tip[1] - math.sin(angle + spread) * size))


def head_size(width):
    return 11 + float(width) * 1.6


def smooth_segments(pts):
    """Catmull-Rom: a cubic Bezier (c1, c2, end) per segment through every point."""
    out = []
    for i in range(len(pts) - 1):
        p0, p1, p2, p3 = pts[max(0, i - 1)], pts[i], pts[i + 1], pts[min(len(pts) - 1, i + 2)]
        c1 = (p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6)
        c2 = (p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6)
        out.append((c1, c2, p2))
    return out


def polyline_length(pts):
    return sum(distance(a, b) for a, b in zip(pts, pts[1:]))


def polyline_point(pts, fraction):
    if not pts:
        return None
    total = polyline_length(pts)
    if total <= 0:
        return pts[0]
    left = min(max(fraction, 0.0), 1.0) * total
    for a, b in zip(pts, pts[1:]):
        d = distance(a, b)
        if left <= d:
            k = 0 if d == 0 else left / d
            return (a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k)
        left -= d
    return pts[-1]


def ink_duration(pts, speed):
    """How long ink takes at `speed` points per second (0.2 to 6 s)."""
    return min(max(polyline_length(pts) / max(float(speed), 1.0), 0.2), 6.0)


def bezier_points(a, c, b, n=24):
    return [quad_point(a, c, b, i / n) for i in range(n + 1)]


def cubic_points(p0, c1, c2, p1, n=8):
    out = []
    for i in range(n + 1):
        t = i / n
        u = 1 - t
        out.append((u ** 3 * p0[0] + 3 * u * u * t * c1[0] + 3 * u * t * t * c2[0] + t ** 3 * p1[0],
                    u ** 3 * p0[1] + 3 * u * u * t * c1[1] + 3 * u * t * t * c2[1] + t ** 3 * p1[1]))
    return out


def path_points(spec, place_):
    """The stroked path of a shape as a polyline (global points); [] for badges, text and cards.
    Rendering draws the same shapes; the click test uses this polyline."""
    shape, p = spec["shape"], place_
    x, y, w, h = p["rect"]
    if shape in ("box", "highlight"):
        return [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]
    if shape in ("circle", "ellipse"):
        cx, cy, rx, ry = x + w / 2, y + h / 2, w / 2, h / 2
        return [(cx + rx * math.cos(-math.pi / 2 + 2 * math.pi * i / 72),
                 cy + ry * math.sin(-math.pi / 2 + 2 * math.pi * i / 72)) for i in range(73)]
    if shape == "line" and len(p["points"]) >= 2:
        return [p["points"][0], p["points"][-1]]
    if shape == "arrow" and len(p["points"]) >= 2:
        a, b = p["points"][0], p["points"][-1]
        c = arrow_control(a, b, bool(spec.get("straight")))
        return bezier_points(a, c, b) if c else [a, b]
    if shape in ("stroke", "pen", "marker") and p["points"]:
        pts = p["points"]
        out = [pts[0]]
        for (c1, c2, end), start in zip(smooth_segments(pts), pts):
            out += cubic_points(start, c1, c2, end)[1:]
        return out
    return []


def line_width(spec):
    if spec.get("width"):
        return float(spec["width"])
    return {"marker": 16.0, "arrow": 3.5, "stroke": 3.5, "pen": 3.5}.get(spec["shape"], 3.0)


def dist_to_segment(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = dx * dx + dy * dy
    t = 0.0 if L == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L))
    return math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))


def near_path(p, pts, band):
    return any(dist_to_segment(p, a, b) <= band / 2 for a, b in zip(pts, pts[1:]))


# ---- items: lifetimes (DrawItem) ------------------------------------------------------------------------
def draw_time(spec, place_, speed_factor=1.0):
    """Draw-on time: ink at its pace (points per second, default 700), shapes a short stroke-in."""
    if spec["shape"] in ("stroke", "pen", "marker") and place_:
        return ink_duration(place_["points"], (spec.get("speed") or 700) * speed_factor)
    return SHAPE_DRAW_TIME


def make_item(spec, place_, start, life=LIFE, dtime=SHAPE_DRAW_TIME, window=None, on_element=False):
    keep = bool(spec.get("keep")) or spec["shape"] == "answer"
    return {"id": spec["id"], "name": spec.get("name"), "spec": spec, "place": place_, "start": start,
            "until": math.inf if keep else start + dtime + life, "draw_time": dtime, "window": window,
            "on_element": on_element}


def is_kept(item):
    return item["until"] == math.inf


def opacity(item, t):
    """0..1: fades in, holds, fades out over its last FADE_OUT seconds."""
    k_in = min(1.0, max(0.0, (t - item["start"]) / FADE_IN))
    k_out = 1.0 if item["until"] == math.inf else min(1.0, max(0.0, (item["until"] + FADE_OUT - t) / FADE_OUT))
    return k_in * k_out


def progress(item, t, reduce_motion=False):
    """0..1 of the stroke drawn (ease-out for shapes, linear for ink); 1 with Reduce Motion."""
    if reduce_motion or item["draw_time"] <= 0:
        return 1.0
    u = min(1.0, max(0.0, (t - item["start"]) / item["draw_time"]))
    return u if item["spec"]["shape"] in ("stroke", "pen", "marker") else 1 - (1 - u) ** 3


def gone(item, t):
    return t > item["until"] + FADE_OUT


class LimitError(Exception):
    pass


class Board:
    """Every drawing on screen with its limits (DrawBoard). Ids are unique per drawing; names are @ids."""

    def __init__(self, max_on_screen=MAX_ON_SCREEN, max_kept=MAX_KEPT):
        self.items: list[dict] = []
        self.max_on_screen, self.max_kept = max_on_screen, max_kept

    @property
    def kept(self):
        return sum(1 for i in self.items if is_kept(i))

    def add(self, item):
        """Add, or replace the drawing with the same name. Returns the ids it pushed out (oldest not kept)."""
        name = item.get("name")
        if name:
            for k, old in enumerate(self.items):
                if old.get("name") == name:
                    if is_kept(item) and not is_kept(old) and self.kept >= self.max_kept:
                        raise LimitError(f"draw_limit: at most {self.max_kept} kept drawings")
                    self.items[k] = item
                    return [old["id"]] if old["id"] != item["id"] else []
        if is_kept(item) and self.kept >= self.max_kept:
            raise LimitError(f"draw_limit: at most {self.max_kept} kept drawings; erase some first")
        evicted = []
        while len(self.items) >= self.max_on_screen:
            k = next((k for k, i in enumerate(self.items) if not is_kept(i)), None)
            if k is None:
                raise LimitError(f"draw_limit: {self.max_on_screen} drawings on screen; clear first")
            evicted.append(self.items.pop(k)["id"])
        self.items.append(item)
        return evicted

    def get(self, i):
        return next((it for it in self.items if it["id"] == i), None)

    def erase_name(self, name):
        for k, it in enumerate(self.items):
            if it.get("name") == name:
                return self.items.pop(k)
        return None

    def erase_touching(self, r):
        hit = [it for it in self.items if intersects(inset(it["place"]["rect"], -2, -2), r)
               or contains(r, it["place"]["anchor"])]
        self.items = [it for it in self.items if it not in hit]
        return hit

    def dismiss(self, i):
        it = self.get(i)
        if it is not None:
            self.items.remove(it)
        return it

    def dismiss_window(self, window):
        hit = [it for it in self.items if it.get("window") == window]
        self.items = [it for it in self.items if it.get("window") != window]
        return hit

    def clear(self):
        n = len(self.items)
        self.items = []
        return n

    def expire(self, t):
        out = [it for it in self.items if gone(it, t)]
        if out:
            self.items = [it for it in self.items if not gone(it, t)]
        return out

    def move_window(self, window, dx, dy):
        moved = []
        for it in self.items:
            if it.get("window") == window and not it.get("on_element"):
                it["place"] = offset(it["place"], dx, dy)
                moved.append(it["id"])
        return moved


