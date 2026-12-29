"""Change-gated screen capture with privacy (ported from Freefall Capture.swift, FrameGate.swift, CapturePlan.swift,
capture/ring.py and capture/capturer.py).

- FrameGate: a dense 256 x 160 luma grid per frame; a frame counts as changed when any point moves by more than
  the threshold (6). Returns the changed rect in frame pixels and keeps the baseline until a change is reported,
  so small successive updates accumulate.
- FrameRing: the last frames with sequence numbers, a change counter and wait_change_after (settle).
- Capturer: a background thread grabbing the chosen display at up to 4 fps, keeping changed frames plus a 1 s
  heartbeat, long edge 1280, JPEG quality 0.7. Runs only while a screen task runs.
- grab(): one frame through the privacy plan:
    private app   only that app's windows at their places, everything else black; no window, no frame (fails
                  closed, never falls back to the whole screen);
    hidden apps   their windows are left out of every frame;
    own windows   Nova's own windows are left out unless the own-windows setting is on.
- pick_display(): the display under the pointer (Freefall's default), the front window's, the main one, or a
  chosen number.

Pure parts (gate, ring, plan, display choice, small change) are unit tested with fakes; the Quartz backend is
only touched when a real capture runs.
"""
from __future__ import annotations

import os
import subprocess
import threading
import time
from dataclasses import dataclass, field

import numpy as np
from novakit.safety import redact
from novakit.core import autorelease

COLS, ROWS = 256, 160
DEFAULTS = {"fps": 4.0, "heartbeat_s": 1.0, "max_edge": 1280, "jpeg_quality": 70, "change_threshold": 6,
            "display": "front", "own_windows": False, "private_app": "", "hidden_apps": []}
HURRY_FPS = 20.0         # just after an action; a check of the screen takes about 20 ms


class CaptureRefused(RuntimeError):
    """Private mode could not limit the frame to the private app: nothing is captured."""


# ------------------------------------------------------------------ frames
@dataclass
class Frame:
    t: float                       # time.monotonic() when the pixels were grabbed
    width: int
    height: int
    jpeg: bytes | None = None
    changed: bool = True
    changed_rect: list | None = None    # [x, y, w, h] in frame pixels; [] = nothing changed
    seq: int = 0
    meta: dict = field(default_factory=dict)


class FrameGate:
    """Cheap change detection over a 256 x 160 luma grid (FrameGate.swift)."""

    def __init__(self, threshold: int = 6):
        self.threshold = threshold
        self.last: np.ndarray | None = None

    def feed(self, grid: np.ndarray, width: int, height: int) -> list | None:
        """None when unchanged, else the changed rect [x, y, w, h] in a width x height frame."""
        grid = np.asarray(grid, dtype=np.int16).reshape(ROWS, COLS)
        if self.last is None or self.last.shape != grid.shape:
            self.last = grid
            return [0, 0, width, height]
        moved = np.abs(grid - self.last) > self.threshold
        if not moved.any():
            return None
        self.last = grid
        rows = np.where(moved.any(axis=1))[0]
        cols = np.where(moved.any(axis=0))[0]
        cw, rh = width / COLS, height / ROWS
        x, y = int(cols[0] * cw), int(rows[0] * rh)
        return [x, y, int((cols[-1] + 1) * cw) - x, int((rows[-1] + 1) * rh) - y]

    def reset(self):
        self.last = None


class FrameRing:
    """Thread-safe ring of the newest frames (capture/ring.py)."""

    def __init__(self, size: int = 8):
        self.size = size
        self._frames: list[Frame] = []
        self._cv = threading.Condition()
        self._seq = 0
        self.changes = 0               # frames marked changed; never ties with a clock reading
        self.last_changed_t: float | None = None

    def push(self, f: Frame) -> Frame:
        with self._cv:
            self._seq += 1
            f.seq = self._seq
            self._frames = (self._frames + [f])[-self.size:]
            if f.changed:
                self.changes += 1
                self.last_changed_t = f.t
            self._cv.notify_all()
        return f

    def newest(self) -> Frame | None:
        with self._cv:
            return self._frames[-1] if self._frames else None

    def latest(self, n: int = 1) -> list[Frame]:
        with self._cv:
            return list(self._frames[-n:]) if n > 0 else []

    def changed_after(self, t: float) -> Frame | None:
        with self._cv:
            return next((f for f in self._frames if f.changed and f.t > t), None)

    def wait_for(self, pred, timeout: float) -> Frame | None:
        deadline = time.monotonic() + max(0.0, timeout)
        with self._cv:
            while True:
                hit = next((f for f in self._frames if pred(f)), None)
                if hit is not None:
                    return hit
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                self._cv.wait(left)

    def wait_change_after(self, t: float, timeout: float) -> Frame | None:
        """First changed frame captured after `t` (settle: the screen reacted to an action at t)."""
        return self.wait_for(lambda f: f.changed and f.t > t, timeout)

    def wait_newer(self, t: float, timeout: float) -> Frame | None:
        """Any frame captured after `t` (a fresh frame after a stop)."""
        return self.wait_for(lambda f: f.t > t, timeout)


def small_change(f: Frame, base: Frame | None, min_area: float = 0.02) -> bool:
    """Only a small region changed (a caret, a counter, the pointer), so the plan still holds. Never small when a
    window appeared or closed, or the frame size changed: a dialog matters however few pixels it covers."""
    if base is not None and (f.meta.get("windows") != base.meta.get("windows")
                             or (f.width, f.height) != (base.width, base.height)):
        return False
    r = f.changed_rect
    if not isinstance(r, list):
        return False
    if not r:
        return True
    if len(r) != 4:
        return False
    return r[2] * r[3] < min_area * f.width * f.height


class ChangingAreas:
    """Areas that changed on their own earlier in a task (a video, a ticker): loop.py _already_changing."""

    def __init__(self, margin: int = 8):
        self.areas: list[list] = []
        self.margin = margin

    def already(self, f: Frame) -> bool:
        r = f.changed_rect
        if not (isinstance(r, list) and len(r) == 4):
            return False
        x, y, w, h = r
        m = self.margin
        known = any(x >= ax - m and y >= ay - m and x + w <= ax + aw + m and y + h <= ay + ah + m
                    for ax, ay, aw, ah in self.areas)
        if not known:
            self.areas = (self.areas + [list(r)])[-16:]
        return known


# ------------------------------------------------------------------ privacy plan (CapturePlan.swift)
def app_key(name: str) -> str:
    key = str(name or "").strip().lower()
    for s in (".app", ".exe"):
        key = key.removesuffix(s)
    return key.strip()


def same_app(a: str, b: str) -> bool:
    return bool(app_key(a)) and app_key(a) == app_key(b)


DRAWINGS_TITLE = "Nova drawings"     # the companion's drawing layer (novakit/ui/overlay/screens.py DrawPanel)
DRAWINGS_LEVEL = 999                 # NSScreenSaverWindowLevel - 1: one level under the companion cursor


def is_drawings(w: dict) -> bool:
    """The companion's drawing window: shareable only while drawing.visible_to_model is on."""
    return w.get("name") == DRAWINGS_TITLE or (not w.get("name") and w.get("layer") == DRAWINGS_LEVEL)


def plan(windows: list[dict], private_app: str = "", hidden: list | tuple = (), own_pids=(), include_own=False,
         keep_drawings=False):
    """Which windows a frame may show. `windows`: on-screen windows front to back with owner, pid, id, layer,
    sharing. Returns ("display", None) for the plain whole display, ("windows", [ids]) to composite only
    those, or ("refuse", why). keep_drawings (drawing.visible_to_model): Nova's own drawing windows stay in,
    so the model can check what it drew (Freefall Capture.swift: the drawing layer is shown to the model)."""
    hidden_keys = {app_key(h) for h in hidden or () if app_key(h)}
    own = set(own_pids or ())
    if private_app:
        ids = [w["id"] for w in windows if same_app(w.get("owner", ""), private_app) and w.get("layer", 0) == 0
               and w.get("sharing", 1) != 0]
        if not ids:
            return "refuse", (f"Private mode: {private_app} has no window on screen, so nothing is captured. "
                              f"Bring {private_app} up, or turn private mode off.")
        return "windows", ids
    drop = [w for w in windows if app_key(w.get("owner", "")) in hidden_keys
            or (not include_own and w.get("pid") in own and not (keep_drawings and is_drawings(w)))]
    if not drop:
        return "display", None
    gone = {w["id"] for w in drop}
    return "windows", [w["id"] for w in windows if w["id"] not in gone and w.get("sharing", 1) != 0]


def allows_app(app: str, private_app: str = "", hidden: list | tuple = ()) -> str | None:
    """None when Nova may read `app` (text views too), else why not, in plain words."""
    if not app:
        return None
    if private_app and not same_app(app, private_app):
        return f"Private mode is on for {private_app}, so I don't read {app}."
    if any(same_app(app, h) for h in hidden or ()):
        return f"{app} is hidden from me in your privacy settings."
    return None


# ------------------------------------------------------------------ displays
def pick_display(mode: str, displays: list[dict], pointer=None, front_display_id=None) -> dict | None:
    """The display to capture and act on. mode: pointer (the one under the pointer, Freefall's default),
    front (the front window's), main, or a 1-based number. Falls back to the main display."""
    if not displays:
        return None
    main = next((d for d in displays if d.get("main")), displays[0])
    mode = str(mode or "pointer").strip().lower()
    if mode.isdigit():
        n = int(mode)
        return next((d for d in displays if d.get("index") == n), main)
    if mode == "main":
        return main
    if mode == "front" and front_display_id is not None:
        return next((d for d in displays if d.get("id") == front_display_id), main)
    if mode in ("pointer", "front") and pointer is not None:
        x, y = pointer
        for d in displays:
            if d["x"] <= x < d["x"] + d["w"] and d["y"] <= y < d["y"] + d["h"]:
                return d
    return main


def fit_size(w: int, h: int, max_edge: int) -> tuple[int, int]:
    long_edge = max(w, h)
    if long_edge <= max_edge:
        return w, h
    s = max_edge / long_edge
    return max(1, round(w * s)), max(1, round(h * s))


# ------------------------------------------------------------------ Quartz backend
def own_pids() -> set[int]:
    """Nova's own process and its children (the overlay, the companion cursor, the window)."""
    me = os.getpid()
    out = {me}
    try:
        r = subprocess.run(["pgrep", "-P", str(me)], capture_output=True, text=True, timeout=2)
        out |= {int(x) for x in r.stdout.split() if x.isdigit()}
    except Exception:
        pass
    return out


def list_windows() -> list[dict]:
    import Quartz
    opts = Quartz.kCGWindowListOptionOnScreenOnly
    out = []
    for w in Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []:
        b = w.get("kCGWindowBounds") or {}
        out.append({"id": int(w.get("kCGWindowNumber", 0)), "owner": w.get("kCGWindowOwnerName", "") or "",
                    "name": str(w.get("kCGWindowName", "") or ""),
                    "pid": int(w.get("kCGWindowOwnerPID", 0) or 0), "layer": int(w.get("kCGWindowLayer", 0) or 0),
                    "sharing": int(w.get("kCGWindowSharingState", 1)),
                    "x": b.get("X", 0), "y": b.get("Y", 0), "w": b.get("Width", 0), "h": b.get("Height", 0)})
    return out


def _cg_image(display: dict, how: str, ids, size=None):
    import Quartz
    rect = Quartz.CGRectMake(display["x"], display["y"], display["w"], display["h"])
    # Points are enough up to the display's own size in points; a larger frame needs the full pixels.
    res = (Quartz.kCGWindowImageDefault if size and max(size) > max(display["w"], display["h"])
           else Quartz.kCGWindowImageNominalResolution)
    if how == "display":
        # The window list path leaves out windows that refuse sharing (Nova's overlay) like a screenshot does.
        return Quartz.CGWindowListCreateImage(rect, Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID, res)
    if not ids:
        return None
    try:
        return Quartz.CGWindowListCreateImageFromArray(rect, [int(i) for i in ids], res)
    except Exception:
        return None


def _draw(cg, w: int, h: int, gray: bool):
    import Quartz
    cs = Quartz.CGColorSpaceCreateDeviceGray() if gray else Quartz.CGColorSpaceCreateDeviceRGB()
    info = Quartz.kCGImageAlphaNone if gray else Quartz.kCGImageAlphaNoneSkipLast
    ctx = Quartz.CGBitmapContextCreate(None, w, h, 8, 0, cs, info)
    Quartz.CGContextSetRGBFillColor(ctx, 0, 0, 0, 1) if not gray else Quartz.CGContextSetGrayFillColor(ctx, 0, 1)
    Quartz.CGContextFillRect(ctx, Quartz.CGRectMake(0, 0, w, h))      # anything not drawn stays black
    Quartz.CGContextSetInterpolationQuality(ctx, Quartz.kCGInterpolationMedium)
    Quartz.CGContextDrawImage(ctx, Quartz.CGRectMake(0, 0, w, h), cg)
    return ctx


def _luma(cg) -> np.ndarray:
    import Quartz
    ctx = _draw(cg, COLS, ROWS, gray=True)
    bpr = Quartz.CGBitmapContextGetBytesPerRow(ctx)
    buf = Quartz.CGBitmapContextGetData(ctx)
    raw = bytes(buf.as_buffer(bpr * ROWS)) if hasattr(buf, "as_buffer") else bytes(buf[: bpr * ROWS])
    return np.frombuffer(raw, dtype=np.uint8).reshape(ROWS, bpr)[:, :COLS].copy()


def _jpeg(cg, w: int, h: int, quality: float) -> bytes:
    import Quartz
    from Foundation import NSMutableData
    ctx = _draw(cg, w, h, gray=False)
    small = Quartz.CGBitmapContextCreateImage(ctx)
    data = NSMutableData.data()
    dest = Quartz.CGImageDestinationCreateWithData(data, "public.jpeg", 1, None)
    Quartz.CGImageDestinationAddImage(dest, small, {Quartz.kCGImageDestinationLossyCompressionQuality: quality})
    Quartz.CGImageDestinationFinalize(dest)
    return bytes(data)


class QuartzBackend:
    """Grabs one display through the privacy plan. Window lists are re-read at most every 0.5 s."""

    def __init__(self):
        self._wins, self._wins_at, self._own, self._own_at = [], 0.0, set(), 0.0

    def windows(self):
        now = time.monotonic()
        if now - self._wins_at > 0.5:
            self._wins, self._wins_at = list_windows(), now
        if now - self._own_at > 5.0:
            self._own, self._own_at = own_pids(), now
        return self._wins, self._own

    def grab(self, display: dict, cfg: dict, size: tuple[int, int], want_jpeg=True):
        """(luma grid, jpeg or a function making it, meta). Raises CaptureRefused in private mode without the
        app on screen. With want_jpeg False the JPEG is encoded only when the caller keeps the frame."""
        wins, own = self.windows()
        how, ids = plan(wins, cfg.get("private_app") or "", cfg.get("hidden_apps") or [], own,
                        bool(cfg.get("own_windows")), keep_drawings=bool(cfg.get("keep_drawings")))
        if how == "refuse":
            raise CaptureRefused(ids)
        cg = _cg_image(display, how, ids, size)
        if cg is None:
            if how == "windows" and cfg.get("private_app"):
                raise CaptureRefused(f"Private mode: could not capture only {cfg['private_app']}, so nothing "
                                     "is captured.")
            raise RuntimeError("Could not capture the screen (Screen Recording permission?).")
        meta = {"windows": sum(1 for w in wins if w["layer"] == 0), "plan": how}
        q = float(cfg.get("jpeg_quality", 70)) / 100.0
        encode = (lambda: _jpeg(cg, size[0], size[1], q))
        return _luma(cg), (encode() if want_jpeg else encode), meta


def shoot_window(w: dict, cfg: dict):
    """(luma grid, a function making the JPEG) of one window from list_windows, also when others cover it. The caller asks
    allows_app first. None: it may not be shared, or there is nothing to see."""
    size = fit_size(round(w["w"]), round(w["h"]), int(cfg.get("max_edge") or 1280))
    cg = _cg_image(w, "windows", [w["id"]], size) if w["sharing"] else None
    return cg and (_luma(cg), lambda: _jpeg(cg, *size, float(cfg.get("jpeg_quality", 70)) / 100.0))


# ------------------------------------------------------------------ capturer
class Capturer:
    """Continuous change-gated capture on a thread while a screen task runs (capturer.py + Capture.swift)."""

    def __init__(self, display_fn, cfg_fn, backend=None, ring: FrameRing | None = None, clock=time.monotonic):
        self.display_fn, self.cfg_fn = display_fn, cfg_fn
        self.backend = backend or QuartzBackend()
        self.ring = ring or FrameRing()
        self.clock = clock
        self.gate = FrameGate()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._display_id = None
        self.last_error: str | None = None
        self.refused: str | None = None
        self._hurry_until = 0.0
        self._wake = threading.Event()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def capture_once(self, cfg: dict | None = None) -> Frame | None:
        """Grab one frame; keep it when it changed or the heartbeat is due. `cfg`: capture settings already read."""
        cfg = cfg if cfg is not None else {**DEFAULTS, **(self.cfg_fn() or {})}
        d = self.display_fn()
        if not d:
            return None
        if d.get("id") != self._display_id:
            self._display_id = d.get("id")
            self.gate.reset()
        size = fit_size(int(d["w"] * d.get("scale", 2.0)), int(d["h"] * d.get("scale", 2.0)), int(cfg["max_edge"]))
        t = self.clock()
        self.gate.threshold = int(cfg["change_threshold"])
        try:
            grid, jpeg, meta = self.backend.grab(d, cfg, size, want_jpeg=False)
        except CaptureRefused as e:
            self.refused = str(e)
            self.gate.reset()
            return None
        self.refused = None
        rect = self.gate.feed(grid, size[0], size[1])
        newest = self.ring.newest()
        heartbeat = newest is None or t - newest.t >= float(cfg["heartbeat_s"])
        if rect is None and not heartbeat:
            if newest is not None:
                newest.meta["verified_t"] = t
            return None
        if callable(jpeg):
            jpeg = jpeg()
        meta = {**meta, "display": d.get("id")}
        return self.ring.push(Frame(t, size[0], size[1], jpeg, changed=rect is not None,
                                    changed_rect=rect if rect is not None else [], meta=meta))

    def _run(self):
        while not self._stop.is_set():
            start = time.monotonic()
            fps = DEFAULTS["fps"]
            try:
                cfg = {**DEFAULTS, **(self.cfg_fn() or {})}     # read once per frame
                fps = float(cfg["fps"] or DEFAULTS["fps"])
                if start < self._hurry_until:
                    fps = max(fps, HURRY_FPS)
                with autorelease.pool():           # each frame's window list and image are freed
                    self.capture_once(cfg)
            except Exception as e:
                try:
                    self.last_error = redact.error_text(e, 160)
                except Exception:
                    self.last_error = type(e).__name__
            self._wake.wait(max(0.0, 1.0 / max(fps, 0.1) - (time.monotonic() - start)))
            self._wake.clear()

    def hurry(self, seconds: float = 2.0) -> None:
        """Nova is about to act: watch closely for a moment, so its effect is seen within a few hundredths."""
        self._hurry_until = time.monotonic() + seconds
        self._wake.set()

    def start(self) -> "Capturer":
        if not self.running:
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="nova-capture", daemon=True)
            self._thread.start()
        return self

    def stop(self):
        self._stop.set()
        self._wake.set()
        t, self._thread = self._thread, None
        if t is not None:
            t.join(timeout=2.0)

    def fresh(self, after: float, timeout: float = 5.0) -> Frame | None:
        """A frame captured after `after` (session.py fresh(): the next action waits for a frame after a stop)."""
        if not self.running:
            self.start()
        return self.ring.wait_newer(after, timeout)


def screenshot(display: dict, cfg: dict, size: tuple[int, int], backend=None) -> bytes:
    """One privacy-filtered JPEG of `display` at `size` (the pixels the look tool and click_xy use)."""
    _, jpeg, _ = (backend or QuartzBackend()).grab(display, {**DEFAULTS, **(cfg or {})}, size)
    return jpeg
