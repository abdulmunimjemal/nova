"""The real screen as drawings need it: elements and windows to follow, password fields to stay off, and the model's numbers as global points. Never posts input."""
from __future__ import annotations

import time
from novakit.hands import actgrammar_space as AGS
from novakit.hands import apps
from novakit.hands import ax
from novakit.hands import axread
from novakit.hands import guide


# ------------------------------------------------------------------ live readers (real screen, read only)
class LiveScreen:
    """Reads the real screen for drawings. Never posts input."""

    def __init__(self):
        self._readers = None
        self._secure_cache: dict = {}

    def readers(self):
        if self._readers is None:
            self._readers = guide.LiveReaders()
        return self._readers

    def resolve(self, i: str):
        """A lasting handle for an element id from see (ids themselves expire in seconds)."""
        try:
            return self.readers().resolve(i)
        except Exception:
            return None

    def frame(self, handle):
        """{x, y, w, h} now, None when off screen, False when the element is gone."""
        try:
            p = self.readers().probe(handle)
        except Exception:
            return False
        return False if p is None else p.get("frame")

    def snap(self, x: float, y: float):
        """The smallest element under a global point and its frame, for `point X Y` (loop._snap)."""
        try:
            h = axread.hit(x, y)
            if h is None:
                return None
            d = ax.attrs(h)
            f = ax.frame_of(d)
            if not f or f["w"] < 2 or f["h"] < 2 or f["w"] * f["h"] > 600 * 400:
                return None
            name = ax.best_name(ax.as_text(d.get("AXTitle")), "", ax.as_text(d.get("AXPlaceholderValue")), "") or \
                ax.as_text(d.get("AXDescription"))
            return {"frame": f, "name": name[:40]}
        except Exception:
            return None

    def secure_fields(self, pid=None, max_nodes: int = 3000, budget_s: float = 0.25):
        """Frames of the front app's password fields (never their values), cached 1.5 s."""
        try:
            pid = pid or apps.front_app().get("pid")
            if not pid:
                return []
            hit = self._secure_cache.get(pid)
            if hit and time.monotonic() - hit[0] < 1.5:
                return hit[1]
            out, seen, t0 = [], 0, time.monotonic()
            stack = list(axread.windows_of(ax.app_element(pid)))
            while stack and seen < max_nodes and time.monotonic() - t0 < budget_s:
                n = stack.pop()
                seen += 1
                d = ax.attrs(n)
                if ax.is_secure(ax.as_text(d.get("AXRole")), ax.as_text(d.get("AXSubrole"))):
                    f = ax.frame_of(d)
                    if f:
                        out.append((f["x"], f["y"], f["w"], f["h"]))
                    continue          # nothing under a password field is read
                stack.extend(ax.children(n, d))
            self._secure_cache[pid] = (time.monotonic(), out)
            return out
        except Exception:
            return []

    def window_at(self, x: float, y: float, exclude_pids=()):
        """The frontmost normal window under a global point that is not Nova's: (window id, (x, y))."""
        try:
            import Quartz as Q
            info = Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements,
                                                Q.kCGNullWindowID) or []
            for w in info:
                if int(w.get("kCGWindowLayer", 1)) != 0 or int(w.get("kCGWindowOwnerPID", 0)) in exclude_pids:
                    continue
                if float(w.get("kCGWindowAlpha", 1)) <= 0:
                    continue
                b = w.get("kCGWindowBounds") or {}
                bx, by, bw, bh = (float(b.get(k, 0)) for k in ("X", "Y", "Width", "Height"))
                if bx <= x <= bx + bw and by <= y <= by + bh:
                    return int(w["kCGWindowNumber"]), (bx, by)
        except Exception:
            pass
        return None

    def window_origin(self, wid: int):
        """The window's top-left now; None when it closed or was minimized."""
        try:
            import Quartz as Q
            info = Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionIncludingWindow, wid) or []
            if not info or not info[0].get("kCGWindowIsOnscreen"):
                return None
            b = info[0].get("kCGWindowBounds") or {}
            return float(b.get("X", 0)), float(b.get("Y", 0))
        except Exception:
            return None

    def display_bounds(self, x: float, y: float):
        try:
            import Quartz as Q
            err, ids, n = Q.CGGetDisplaysWithPoint(Q.CGPointMake(x, y), 1, None, None)
            if n:
                r = Q.CGDisplayBounds(ids[0])
                return (r.origin.x, r.origin.y, r.size.width, r.size.height)
        except Exception:
            pass
        return None


class Mapper:
    """The model's numbers to global points, through Nova's computer tool state. Numbers are pixels of the
    last look screenshot, or the 0-1000 grid for models that write on it (the same space as the hands'
    click_xy: AGS.coordinate_space)."""

    def __init__(self, computer, space=None):
        self.c = computer
        self.space = space or (lambda: "pixels")     # callable -> "pixels" | "norm1000"

    def grid(self) -> bool:
        try:
            return self.space() == "norm1000"
        except Exception:
            return False

    def _pixels(self):
        try:
            return self.c.size
        except Exception:
            return (None, None)

    def size(self):
        return (1000, 1000) if self.grid() else self._pixels()

    def to_global(self, x, y):
        if self.grid():
            w, h = self._pixels()
            x, y = AGS.grid_to_px(x, w), AGS.grid_to_px(y, h)
        p = self.c.to_global([x, y])
        return float(p.x), float(p.y)

    def length(self, v, axis="x"):
        """A length (a width, a height, a radius) in points."""
        if self.grid():
            w, h = self._pixels()
            v = AGS.grid_len_to_px(v, w if axis == "x" else h)
        return float(v) / float(getattr(self.c, "scale", 1.0) or 1.0)
