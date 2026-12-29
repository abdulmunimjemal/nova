"""Pointer lane frames: the screen as the grounder sees it (JPEG, cursor, the guard box that keeps other content out)."""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable
from novakit.hands.pointer_wire import PointerError, Rect


# ------------------------------------------------------------------ constants (Freefall dexter.py, gestures.py)
JPEG_QUALITY = 0.5         # what Dexter's own client sends
LIT = 24                   # gray level above which a pixel counts as content
MAX_LIT_OUTSIDE = 0.02     # the guard box refuses a frame with more of its pixels lit outside the box
CURSOR = [(0, 0), (0, 17), (4, 13), (7, 20), (10, 19), (7, 12), (12, 12)]


def parse_box(text: str) -> tuple[int, int, int, int] | None:
    if not text:
        return None
    try:
        x0, y0, x1, y1 = (int(v) for v in str(text).split(","))
    except ValueError:
        raise PointerError("pointer.guard_box must be x0,y0,x1,y1") from None
    if x1 <= x0 or y1 <= y0:
        raise PointerError("pointer.guard_box must be x0,y0,x1,y1 with x1 > x0 and y1 > y0")
    return x0, y0, x1, y1


# ------------------------------------------------------------------ images (Quartz, no Pillow in the venv)
class QuartzImages:
    """JPEG decode, gray levels, crop, cursor drawing and JPEG encode with CoreGraphics."""

    @staticmethod
    def decode(jpeg: bytes):
        import Quartz
        from Foundation import NSData
        src = Quartz.CGImageSourceCreateWithData(NSData.dataWithBytes_length_(jpeg, len(jpeg)), None)
        img = Quartz.CGImageSourceCreateImageAtIndex(src, 0, None) if src is not None else None
        if img is None:
            raise ValueError("not a JPEG frame")
        return img

    @staticmethod
    def size(img) -> tuple[int, int]:
        import Quartz
        return int(Quartz.CGImageGetWidth(img)), int(Quartz.CGImageGetHeight(img))

    def _lit(self, img):
        """A boolean mask of the pixels brighter than LIT."""
        import numpy as np
        import Quartz
        w, h = self.size(img)
        buf = bytearray(w * h)
        ctx = Quartz.CGBitmapContextCreate(buf, w, h, 8, w, Quartz.CGColorSpaceCreateDeviceGray(),
                                           Quartz.kCGImageAlphaNone)
        Quartz.CGContextDrawImage(ctx, Quartz.CGRectMake(0, 0, w, h), img)
        return np.frombuffer(bytes(buf), dtype=np.uint8).reshape(h, w) > LIT

    def lit_bbox(self, img) -> tuple[int, int, int, int] | None:
        """(x0, y0, x1, y1) exclusive, like PIL getbbox, of the lit pixels."""
        import numpy as np
        ys, xs = np.nonzero(self._lit(img))
        if not len(xs):
            return None
        return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1

    def lit_outside(self, img, box) -> float:
        """Share of the pixels outside box (x0, y0, x1, y1, inclusive) that are lit (Freefall privacy.lit_outside)."""
        g = self._lit(img)
        h, w = g.shape
        x0, y0, x1, y1 = box
        inside = g[max(y0, 0):min(y1, h - 1) + 1, max(x0, 0):min(x1, w - 1) + 1]
        return float(g.sum() - inside.sum()) / max(1, w * h - inside.size)

    def encode(self, img, capture: Rect, cursor: tuple[int, int] | None) -> bytes:
        """The capture part of img with an arrow cursor drawn at `cursor` (frame pixels), as a JPEG."""
        import Quartz
        from Foundation import NSMutableData
        crop = Quartz.CGImageCreateWithImageInRect(img, Quartz.CGRectMake(capture.x, capture.y, capture.w, capture.h))
        w, h = capture.w, capture.h
        ctx = Quartz.CGBitmapContextCreate(None, w, h, 8, 0, Quartz.CGColorSpaceCreateDeviceRGB(),
                                           Quartz.kCGImageAlphaNoneSkipLast)
        Quartz.CGContextDrawImage(ctx, Quartz.CGRectMake(0, 0, w, h), crop)
        if cursor is not None:
            cx, cy = cursor[0] - capture.x, cursor[1] - capture.y
            Quartz.CGContextBeginPath(ctx)
            for i, (dx, dy) in enumerate(CURSOR):
                px, py = cx + dx, h - (cy + dy)   # CoreGraphics y runs up
                (Quartz.CGContextMoveToPoint if i == 0 else Quartz.CGContextAddLineToPoint)(ctx, px, py)
            Quartz.CGContextClosePath(ctx)
            Quartz.CGContextSetRGBFillColor(ctx, 1, 1, 1, 1)
            Quartz.CGContextSetRGBStrokeColor(ctx, 0, 0, 0, 1)
            Quartz.CGContextDrawPath(ctx, Quartz.kCGPathFillStroke)
        out = Quartz.CGBitmapContextCreateImage(ctx)
        data = NSMutableData.data()
        dest = Quartz.CGImageDestinationCreateWithData(data, "public.jpeg", 1, None)
        Quartz.CGImageDestinationAddImage(dest, out, {Quartz.kCGImageDestinationLossyCompressionQuality: JPEG_QUALITY})
        Quartz.CGImageDestinationFinalize(dest)
        return bytes(data)


def make_guard(box, images) -> Callable[[bytes], None] | None:
    """A check against the guard box: raises when more than 2% of the frame outside it is lit."""
    if box is None:
        return None

    def guard(jpeg: bytes) -> None:
        frac = images.lit_outside(images.decode(jpeg), box)
        if frac > MAX_LIT_OUTSIDE:
            raise RuntimeError(f"frame shows content outside the allowed box ({frac:.1%} lit); refusing to continue")
    return guard


# ------------------------------------------------------------------ frames
@dataclass
class Frame:
    jpeg: bytes
    seq: int
    width: int
    height: int


class ScreenFrames:
    """Frames on demand from a capture function (Nova's computer.screenshot: no input is posted).
    A new capture at most every `min_interval` seconds; the same frame is served in between."""

    def __init__(self, capture: Callable[[], bytes], images=None, min_interval: float = 0.1, clock=time.monotonic):
        self.capture, self.images, self.min_interval, self.clock = capture, images or QuartzImages(), min_interval, clock
        self._last: Frame | None = None
        self._at = -1e9

    def newest(self) -> Frame | None:
        now = self.clock()
        if self._last is not None and now - self._at < self.min_interval:
            return self._last
        try:
            jpeg = self.capture()
        except Exception:
            jpeg = None
        if jpeg:
            w, h = self.images.size(self.images.decode(jpeg))
            self._last = Frame(jpeg, (self._last.seq + 1) if self._last else 1, w, h)
            self._at = now
        return self._last
