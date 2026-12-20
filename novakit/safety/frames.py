"""Stale-frame refusal for pixel actions: FrameWatch remembers the last look and refuses a click on an
area that changed since then.

Ported from Freefall (MIT license: the notice is in novakit/safety/rules.py).
"""

from __future__ import annotations

import time

# ---- Stale-frame refusal for pixel actions (FreefallCore Safety.swift FrameHistory, dispatch.py stale) ----

STALE_S = 1.5        # a frame older than this is checked against the screen now
STALE_RADIUS = 48    # screenshot pixels around the target that count
# A pixel counts as changed when a channel moved more than this, and the area
# as changed past this share of its pixels: JPEG noise and a blinking caret
# stay under it (Nova: Freefall compares change rectangles from its capture
# stream; Nova compares the two images it has).
PIXEL_DELTA = 32
CHANGED_SHARE = 0.01


def _crop_rgba(jpeg: bytes, box: tuple[int, int, int, int]) -> bytes | None:
    """RGBA bytes of box (x0, y0, x1, y1, top-left origin) of a JPEG, decoded with Quartz."""
    try:
        import Quartz
        from Foundation import NSData
    except Exception:
        return None
    src = Quartz.CGImageSourceCreateWithData(NSData.dataWithBytes_length_(jpeg, len(jpeg)), None)
    img = Quartz.CGImageSourceCreateImageAtIndex(src, 0, None) if src is not None else None
    if img is None:
        return None
    iw, ih = Quartz.CGImageGetWidth(img), Quartz.CGImageGetHeight(img)
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    if w < 1 or h < 1:
        return None
    ctx = Quartz.CGBitmapContextCreate(None, w, h, 8, w * 4, Quartz.CGColorSpaceCreateDeviceRGB(),
                                       Quartz.kCGImageAlphaPremultipliedLast)
    Quartz.CGContextDrawImage(ctx, Quartz.CGRectMake(-x0, -(ih - y1), iw, ih), img)
    out = Quartz.CGBitmapContextCreateImage(ctx)
    return bytes(Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(out)))


def area_changed(a: bytes | None, b: bytes | None) -> bool:
    if a is None or b is None or len(a) != len(b):
        return True
    if a == b:
        return False
    n = len(a) // 4
    changed = 0
    for i in range(0, n * 4, 4):
        if abs(a[i] - b[i]) > PIXEL_DELTA or abs(a[i + 1] - b[i + 1]) > PIXEL_DELTA or \
                abs(a[i + 2] - b[i + 2]) > PIXEL_DELTA:
            changed += 1
    return changed > CHANGED_SHARE * max(1, n)


class FrameWatch:
    """The last screenshot the model saw, and the stale-frame check: a pixel
    action whose screenshot is older than STALE_S is refused when the screen
    around its target changed since (or the monitor or its size did)."""

    def __init__(self, crop=_crop_rgba, clock=time.monotonic):
        self.crop = crop
        self.clock = clock
        self.last: dict | None = None
        self.capture = None        # () -> (jpeg, display_id, (w, h)) of the screen now, not recorded

    def record(self, jpeg: bytes, display_id, size) -> None:
        self.last = {"jpeg": jpeg, "display": display_id, "size": tuple(size), "t": self.clock()}

    def watch(self, computer) -> None:
        """Record every screenshot `computer` takes; the check captures through the original."""
        orig = computer.screenshot

        def screenshot():
            jpeg = orig()
            try:
                self.record(jpeg, (computer.display or {}).get("id"), computer.size)
            except Exception:
                pass
            return jpeg

        computer.screenshot = screenshot
        self.capture = lambda: (orig(), (computer.display or {}).get("id"), tuple(computer.size))

    def stale(self, points, now: float | None = None) -> str | None:
        """Why the pixel action is refused, or None."""
        f = self.last
        pts = [(float(p[0]), float(p[1])) for p in points or ()]
        if not f or not pts or self.capture is None:
            return None
        now = self.clock() if now is None else now
        if now - f["t"] <= STALE_S:
            return None
        jpeg, display, size = self.capture()
        if display != f["display"] or tuple(size) != f["size"]:
            return "the screen changed (another monitor or size) since the last look: look again first"
        if jpeg == f["jpeg"]:
            return None
        w, h = f["size"]
        for x, y in pts:
            box = (max(0, int(x) - STALE_RADIUS), max(0, int(y) - STALE_RADIUS),
                   min(int(w), int(x) + STALE_RADIUS + 1), min(int(h), int(y) + STALE_RADIUS + 1))
            if box[2] - box[0] < 2 or box[3] - box[1] < 2:
                continue
            if area_changed(self.crop(f["jpeg"], box), self.crop(jpeg, box)):
                return (f"the screen around ({int(x)}, {int(y)}) changed since the last look "
                        f"{now - f['t']:.1f} s ago: look again before clicking there")
        return None
