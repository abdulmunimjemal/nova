"""{do: react, x, y} or {do: react, target: words}: click every target like the one pointed at, or every control
named so, as soon as it shows, with no model call in between. For work that wants reflexes rather than thought:
things that keep popping up, a button to hit the moment it appears or that keeps coming back ("Load more", "Skip",
"Next"), a stream of the same thing to click through. The model thinks once to set it up; Nova reacts; whatever does
not fit (nothing like it, a change under it, a stop) hands the work back to the model with why.

Repeats notices the other way round: the model spending call after call on one quick click, and says react exists.

The model points once at a target it sees in the last look. Nova reads the colour there and the size of the patch
of that colour around it, then grabs only that window again and again (about 15 ms a frame), finds the patches that
match, and clicks the biggest. A target just clicked is left alone for a moment so it is not clicked twice while the
screen catches up. It ends at `count` clicks, after `seconds` (at most 120), when no target has shown for `idle`
seconds, or on the run's usual stops (Esc twice, "stop", the user taking the mouse, another app in front).

Only the first click goes through the safety gate with what is under the point; every later click stays inside the
same window of the same app. Nothing here knows any site, game or app.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from novakit.core import autorelease
from novakit.hands import apps, axread, windows
from novakit.hands.act_state import NEXT, STOP, ActRun, Step

MAX_SECONDS = 120
MAX_COUNT = 500
TOLERANCE = 60            # summed difference over the three colour channels that still counts as the same colour
STRIDE = 2                # the colour mix of a box is read on every second pixel each way
CELL = 4                  # one cell of the patch grid is CELL * STRIDE pixels a side; every pixel in it counts, so a
CELL_MIN = 3              # line one pixel thin is never lost; a cell needs this many pixels of the colour
SIZE_RANGE = (0.3, 3.0)   # a patch counts as a target from this much smaller to this much bigger than the example
MAX_SHARE = 0.25          # a patch bigger than this share of the window is its background, not a target
MAX_UNLIKE = 1.2          # a patch less like the example than this (see likeness) is never clicked
AREA_KEPT = 0.5           # the play area losing more than half its background means the screen changed
RECLICK_S = 0.25          # a spot just clicked is skipped until it is gone, at most this long (then it was a miss)
NAMED_POLL_S = 0.15       # between looks for a control named in words that is not there yet
ONE_CLICKS = {"click", "click_xy", "double_click", "right_click"}
REPEATS, REPEAT_WINDOW_S = 3, 20.0
POLL_STOP_EVERY = 5       # frames between the slower stop checks (the app in front)


@dataclass
class Area:
    """The window the targets are in, in global screen points, and its pixels per point in a grab."""
    x: float
    y: float
    w: float
    h: float
    scale: float = 1.0

    def to_screen(self, col: float, row: float) -> tuple[float, float]:
        return self.x + col / self.scale, self.y + row / self.scale


@dataclass
class Target:
    colour: np.ndarray                  # BGR of the example
    size: int                           # sampled pixels in the example's patch
    radius: float                       # half the example patch's longer side, in grab pixels
    mix: np.ndarray                     # the average colour of the box around it
    box: tuple = (0, 0, 0, 0)           # where the example is in the first grab (rows, columns)


@dataclass
class Tally:
    clicks: int = 0
    first_at: float | None = None
    last_click: float = 0.0
    last_seen: float = 0.0
    recent: list = field(default_factory=list)     # [(col, row, at)] of the latest clicks
    why: str = ""


# ------------------------------------------------------------------ seeing
def grab(area: Area) -> np.ndarray:
    """The area's pixels as rows x cols x 4 (BGRA), at the screen's point resolution."""
    import Quartz
    rect = Quartz.CGRectMake(area.x, area.y, area.w, area.h)
    img = Quartz.CGWindowListCreateImage(rect, Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID,
                                         Quartz.kCGWindowImageNominalResolution)
    if img is None:
        raise RuntimeError("could not capture the screen (Screen Recording permission?)")
    w, h, bpr = Quartz.CGImageGetWidth(img), Quartz.CGImageGetHeight(img), Quartz.CGImageGetBytesPerRow(img)
    data = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(img))
    return np.frombuffer(bytes(data), dtype=np.uint8).reshape(h, bpr)[:, : w * 4].reshape(h, w, 4)


def _cells(pixels: np.ndarray, colour: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(how many sampled pixels of `colour` each cell holds, which cells count as part of a patch)."""
    mask = np.abs(pixels[..., :3].astype(np.int16) - colour.astype(np.int16)).sum(axis=2) < TOLERANCE
    unit = CELL * STRIDE
    rows, cols = mask.shape[0] // unit, mask.shape[1] // unit
    cells = mask[: rows * unit, : cols * unit].reshape(rows, unit, cols, unit).sum(axis=(1, 3))
    return cells, cells >= CELL_MIN


def patches(pixels: np.ndarray, colour: np.ndarray) -> list[dict]:
    """The connected patches of `colour` in a grab: [{"count", "col", "row", "radius"}] in grab pixels."""
    cells, active = _cells(pixels, colour)
    seen = np.zeros_like(active)
    out = []
    for r0, c0 in zip(*np.nonzero(active)):
        if seen[r0, c0]:
            continue
        out.append(_flood(active, seen, cells, int(r0), int(c0)))
    return out


def _flood(active, seen, cells, r0: int, c0: int) -> dict:
    """One patch of touching cells, from (r0, c0)."""
    todo, count, sr, sc, rmin, rmax, cmin, cmax = [(r0, c0)], 0, 0.0, 0.0, r0, r0, c0, c0
    seen[r0, c0] = True
    while todo:
        r, c = todo.pop()
        n = int(cells[r, c])
        count, sr, sc = count + n, sr + r * n, sc + c * n
        rmin, rmax, cmin, cmax = min(rmin, r), max(rmax, r), min(cmin, c), max(cmax, c)
        for nr, nc in ((r + 1, c), (r - 1, c), (r, c + 1), (r, c - 1),           # diagonals too: a ring
                       (r + 1, c + 1), (r + 1, c - 1), (r - 1, c + 1), (r - 1, c - 1)):  # stays one piece
            if 0 <= nr < active.shape[0] and 0 <= nc < active.shape[1] and active[nr, nc] and not seen[nr, nc]:
                seen[nr, nc] = True
                todo.append((nr, nc))
    unit = CELL * STRIDE
    return {"count": count, "row": (sr / count + 0.5) * unit, "col": (sc / count + 0.5) * unit,
            "radius": (max(rmax - rmin, cmax - cmin) + 1) * unit / 2,
            "box": (rmin * unit, (rmax + 1) * unit, cmin * unit, (cmax + 1) * unit)}


def mix(pixels: np.ndarray, patch: dict) -> np.ndarray:
    """The average colour of the box around a patch: what it is drawn with, its fill and what shows between."""
    r0, r1, c0, c1 = patch["box"]
    return pixels[r0:r1:STRIDE, c0:c1:STRIDE, :3].reshape(-1, 3).mean(axis=0)


def learn(pixels: np.ndarray, col: float, row: float) -> Target | None:
    """The target at (col, row) of a grab: its colour (the middle of the 5 x 5 around the point) and the patch of that
    colour the point itself is in (not one that only surrounds it)."""
    r, c = int(round(row)), int(round(col))
    box = pixels[max(0, r - 2): r + 3, max(0, c - 2): c + 3, :3].reshape(-1, 3)
    if not len(box):
        return None
    colour = np.median(box, axis=0).astype(np.uint8)
    cells, active = _cells(pixels, colour)
    unit = CELL * STRIDE
    near = [(cr, cc) for cr in range(r // unit - 1, r // unit + 2) for cc in range(c // unit - 1, c // unit + 2)
            if 0 <= cr < active.shape[0] and 0 <= cc < active.shape[1] and active[cr, cc]]
    if not near:
        return None
    best = _flood(active, np.zeros_like(active), cells, *min(near, key=lambda p: abs(p[0] * unit - r) + abs(p[1] * unit - c)))
    if best["count"] > pixels.shape[0] * pixels.shape[1] * MAX_SHARE:
        return None
    return Target(colour, best["count"], best["radius"], mix(pixels, best), best["box"])


def likeness(pixels: np.ndarray, patch: dict, target: Target) -> float:
    """How far a patch is from the example: size, extent and colour mix together (0 is the same)."""
    return (abs(np.log(patch["count"] / target.size)) + abs(np.log(patch["radius"] / target.radius))
            + float(np.abs(mix(pixels, patch) - target.mix).sum()) / 100)


def pick(pixels: np.ndarray, found: list[dict], target: Target, tally: Tally, now: float) -> dict | None:
    """The patch to click: of a target's size, not where a click just landed, the one most like the example.
    A spot just clicked is skipped until a frame shows it gone (then at once) or RECLICK_S passes (a miss)."""
    lo, hi = target.size * SIZE_RANGE[0], target.size * SIZE_RANGE[1]
    keep = target.radius + CELL * STRIDE
    sized = [p for p in found if lo <= p["count"] <= hi]

    def at(p, c, r):
        return abs(p["col"] - c) <= keep and abs(p["row"] - r) <= keep
    tally.recent = [(c, r, t) for c, r, t in tally.recent if now - t < RECLICK_S and any(at(p, c, r) for p in sized)]
    ok = [p for p in sized if not any(at(p, c, r) for c, r, _ in tally.recent)]
    scored = [(likeness(pixels, p, target), p) for p in ok]
    best = min(scored, key=lambda sp: sp[0], default=None)
    return best[1] if best and best[0] <= MAX_UNLIKE else None


def play_area(pixels: np.ndarray, target: Target) -> tuple[tuple[int, int, int, int], np.ndarray, int] | None:
    """Where targets can show: the connected region of the colour just around the example (what it is drawn on).
    Returns ((top, bottom, left, right) in grab pixels, that colour, how many cells of it there were), or None
    when nothing plain surrounds the example."""
    r0, r1, c0, c1 = target.box
    pad = CELL * STRIDE
    h, w = pixels.shape[:2]
    ring = np.concatenate([pixels[max(0, r0 - pad), max(0, c0 - pad):c1 + pad, :3],
                           pixels[min(h - 1, r1 + pad), max(0, c0 - pad):c1 + pad, :3],
                           pixels[max(0, r0 - pad):r1 + pad, max(0, c0 - pad), :3],
                           pixels[max(0, r0 - pad):r1 + pad, min(w - 1, c1 + pad), :3]])
    back = np.median(ring, axis=0).astype(np.uint8)
    cells, active = _cells(pixels, back)
    seeds = [(rr, cc) for rr, cc in zip(*np.nonzero(active))
             if r0 - 2 * pad <= rr * pad <= r1 + 2 * pad and c0 - 2 * pad <= cc * pad <= c1 + 2 * pad]
    if not seeds:
        return None
    seen = np.zeros_like(active)
    region = max((_flood(active, seen, cells, int(a), int(b)) for a, b in seeds if not seen[a, b]),
                 key=lambda p: p["count"])
    top, bottom, left, right = region["box"]          # whole cells: one cell in, so nothing outside joins in
    top, bottom, left, right = top + pad, bottom - pad, left + pad, right - pad
    return (min(top, r0), max(bottom, r1), min(left, c0), max(right, c1)), back, int(region["count"])


def _narrow(area: Area, box: tuple[int, int, int, int]) -> Area:
    """The part of the area inside a box of its grab pixels."""
    top, bottom, left, right = box
    return Area(area.x + left / area.scale, area.y + top / area.scale, (right - left) / area.scale,
                (bottom - top) / area.scale, area.scale)


def _still_there(pixels: np.ndarray, back: np.ndarray, cells_at_start: int) -> bool:
    """The play area still shows most of its background (the page did not change under the run)."""
    return int(_cells(pixels, back)[0].sum()) >= cells_at_start * AREA_KEPT


# ------------------------------------------------------------------ the step
def _area_at(x: float, y: float, own) -> tuple[Area, int] | None:
    """The front-most ordinary window under the global point, and its app."""
    for w in windows.click_stack(None, own):
        if w["layer"] == 0 and w["x"] <= x < w["x"] + w["w"] and w["y"] <= y < w["y"] + w["h"]:
            return Area(w["x"], w["y"], w["w"], w["h"]), int(w["pid"] or 0)
    return None


def _limits(step: Step) -> tuple[int, float, float]:
    count = max(1, min(int(step.get("count") or MAX_COUNT), MAX_COUNT))
    seconds = max(1.0, min(float(step.get("seconds") or 30), MAX_SECONDS))
    idle = max(0.5, min(float(step.get("idle") or 3), 30.0))
    return count, seconds, idle


def react(run: ActRun, step: Step, click_step: Callable[[ActRun, Step], str | None] | None = None) -> str | None:
    """Run the step: learn the target at x, y (or take the control named by target), then click each one that shows
    until a limit or a stop. click_step runs one ordinary click step (the act runner's, with its checks)."""
    if step.get("target") and "x" not in step.fields:
        if click_step is None:
            return run.stop("react by words is not available here")
        return react_named(run, step, click_step)
    if not run.pixel_ok:
        return run.stop("the screen may have changed since the stop: take a new look before react")
    hands = run.hands
    try:
        gx, gy = hands._to_global(float(step.get("x")), float(step.get("y")))
    except (TypeError, ValueError):
        return run.stop("react needs x and y on a target in the last look")
    at = _area_at(gx, gy, hands._own_pids())
    if at is None:
        return run.stop("react: no window under that point")
    area, pid = at
    try:
        under = axread.element_at(gx, gy)
    except Exception:
        under = {}
    hands._check("click", {**step.fields, "do": "click"}, under or None)     # the first click, judged as any click
    if run.dry:
        run.log.append(f"would have reacted to targets like the one at {int(step.get('x'))},{int(step.get('y'))}")
        return NEXT
    if run.mode == "drive":
        hands.front(pid)
    with autorelease.pool():
        first = grab(area)
    area.scale = first.shape[1] / area.w if area.w else 1.0
    target = learn(first, (gx - area.x) * area.scale, (gy - area.y) * area.scale)
    if target is None:
        return run.stop("react: could not make out a target at that point; aim at its middle")
    found = play_area(first, target)
    if found is None:
        return run.stop("react: could not tell what the target is drawn on; aim at its middle")
    box, back, cells_at_start = found
    tally = _loop(run, _narrow(area, box), target, pid, (back, cells_at_start), *_limits(step))
    run.log.append(_summary(tally))
    return STOP if tally.why.startswith("stopped:") else NEXT


def _loop(run: ActRun, area: Area, target: Target, pid: int, ground: tuple, count: int, seconds: float,
          idle: float) -> Tally:
    hands, tally = run.hands, Tally()
    start = tally.last_seen = time.monotonic()
    frame = 0
    while tally.clicks < count:
        now = time.monotonic()
        if now - start > seconds:
            tally.why = f"the {seconds:.0f} s limit"
            break
        if now - tally.last_seen > idle:
            tally.why = f"no target for {idle:.1f} s"
            break
        why = hands._stop_reason(run.t_mark, pid, deep=frame % POLL_STOP_EVERY == 0)
        if why:
            tally.why = f"stopped: {why}"
            break
        frame += 1
        with autorelease.pool():
            pixels = grab(area)
        if not _still_there(pixels, *ground):
            tally.why = "stopped: the screen changed under it"
            break
        best = pick(pixels, patches(pixels, target.colour), target, tally, now)
        if best is None:
            continue
        tally.last_seen = now
        run.input.click(*area.to_screen(best["col"], best["row"]))
        tally.first_at = tally.first_at or now
        tally.clicks += 1
        tally.last_click = time.monotonic()
        tally.recent = [*tally.recent[-8:], (best["col"], best["row"], tally.last_click)]
    else:
        tally.why = f"{count} clicks"
    return tally


def _summary(tally: Tally) -> str:
    if not tally.clicks:
        return f"react: no target showed ({tally.why})"
    spent = (tally.last_click - tally.first_at) if tally.first_at else 0.0
    each = spent / (tally.clicks - 1) * 1000 if tally.clicks > 1 else 0
    return (f"reacted {tally.clicks} times in {spent:.1f} s ({each:.0f} ms between clicks), ended by "
            f"{tally.why}; look to see the result")


def react_named(run: ActRun, step: Step, click_step: Callable[[ActRun, Step], str | None]) -> str | None:
    """Click the control named by step["target"] each time it is there, as an ordinary checked click step. Only a
    control the app itself lists counts (never a guessed point), so a page without it is simply waited on."""
    hands, words = run.hands, str(step.get("target"))
    count, seconds, idle = _limits(step)
    tally = Tally()
    start = tally.last_seen = time.monotonic()
    while tally.clicks < count:
        now = time.monotonic()
        if now - start > seconds or now - tally.last_seen > idle:
            tally.why = f"the {seconds:.0f} s limit" if now - start > seconds else f"no {words!r} for {idle:.1f} s"
            break
        why = hands._stop_reason(run.t_mark, run.work_pid, deep=True)
        if why:
            tally.why = f"stopped: {why}"
            break
        found = hands.resolve_target(words, run.work_pid or _front_pid(), typing=False)
        if not found.get("id"):
            time.sleep(NAMED_POLL_S)
            continue
        if click_step(run, Step({"do": "click", "id": found["id"]}, "click", found["id"])) == STOP:
            tally.why = f"stopped: {run.log[-1] if run.log else 'the click failed'}"
            break
        tally.last_seen = tally.last_click = time.monotonic()
        tally.first_at = tally.first_at or tally.last_click
        tally.clicks += 1
        run.until_still()                       # the screen answers the click before the next look
    else:
        tally.why = f"{count} clicks"
    run.log.append(_summary(tally))
    return STOP if tally.why.startswith("stopped:") else NEXT


def _front_pid() -> int | None:
    return apps.front_app().get("pid")


HINT = ("That is {n} calls in a row spent on one quick click each. If what comes next is more of the same (things that "
        "keep showing up, a button that keeps coming back, items to go through), one react step does them all without "
        "a call each: {{do: react, x, y}} on one of them, or {{do: react, target: 'its words'}}; when each needs a small "
        "choice, {{do: react, choose: 'the question', options: [...], x, y}}.")


class Repeats:
    """Notices the model spending whole calls on one quick click, again and again, and says so once."""

    def __init__(self, clock=time.monotonic):
        self.clock, self.times = clock, []

    def note(self, steps: list, ok: bool) -> str:
        now = self.clock()
        one_click = ok and len(steps) == 1 and isinstance(steps[0], dict) and str(steps[0].get("do")) in ONE_CLICKS
        self.times = [t for t in self.times if now - t < REPEAT_WINDOW_S] + [now] if one_click else []
        if len(self.times) < REPEATS:
            return ""
        n, self.times = len(self.times), []
        return HINT.format(n=n)
