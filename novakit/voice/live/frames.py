"""Change-gated screen frames for Live mode (Freefall live/agent.py diff_box and _crop).

Nova has no pixel library in its venv, so JPEG decode, the 160 px luma thumbnail and the crop are done
with Quartz (pyobjc, already installed). Without Quartz every frame counts as changed and no crops are
made, which is what Freefall does for its first frame.
"""
from __future__ import annotations

import numpy as np

try:
    import Quartz
    from Foundation import NSData, NSMutableData
    # pyobjc resolves names lazily and that lookup is not thread-safe (KeyError when two threads ask
    # for the same name at once): resolve every name used here once, at import.
    for _n in ("CGColorSpaceCreateDeviceGray", "CGDataProviderCreateWithData", "CGImageCreate", "kCGImageAlphaNone",
               "kCGRenderingIntentDefault", "CGImageSourceCreateWithData", "CGImageSourceCreateImageAtIndex",
               "CGImageGetHeight", "CGImageGetWidth", "CGBitmapContextCreate", "CGContextDrawImage", "CGRectMake",
               "CGBitmapContextCreateImage", "CGDataProviderCopyData", "CGImageGetDataProvider",
               "CGImageGetBytesPerRow", "CGImageDestinationCreateWithData", "CGImageDestinationAddImage",
               "kCGImageDestinationLossyCompressionQuality", "CGImageDestinationFinalize",
               "CGImageCreateWithImageInRect"):
        getattr(Quartz, _n)
except Exception:       # not on a Mac, or pyobjc missing
    Quartz = None

THUMB_W = 160
DIFF_THRESHOLD = 24
CROP_PAD = 24
CROP_QUALITY = 0.75


def _image(jpeg: bytes):
    src = Quartz.CGImageSourceCreateWithData(NSData.dataWithBytes_length_(jpeg, len(jpeg)), None)
    if src is None:
        return None
    return Quartz.CGImageSourceCreateImageAtIndex(src, 0, None)


def size(jpeg: bytes) -> tuple[int, int] | None:
    if Quartz is None:
        return None
    img = _image(jpeg)
    if img is None:
        return None
    return int(Quartz.CGImageGetWidth(img)), int(Quartz.CGImageGetHeight(img))


def luma(jpeg: bytes, w: int = THUMB_W) -> tuple[np.ndarray, int, int] | None:
    """(h x w uint8 grayscale thumbnail, full width, full height), or None."""
    if Quartz is None:
        return None
    img = _image(jpeg)
    if img is None:
        return None
    fw, fh = int(Quartz.CGImageGetWidth(img)), int(Quartz.CGImageGetHeight(img))
    h = max(1, round(fh * w / max(1, fw)))
    cs = Quartz.CGColorSpaceCreateDeviceGray()
    ctx = Quartz.CGBitmapContextCreate(None, w, h, 8, w, cs, Quartz.kCGImageAlphaNone)
    Quartz.CGContextDrawImage(ctx, Quartz.CGRectMake(0, 0, w, h), img)
    out = Quartz.CGBitmapContextCreateImage(ctx)
    data = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(out))
    row = int(Quartz.CGImageGetBytesPerRow(out))
    arr = np.frombuffer(bytes(data), dtype=np.uint8).reshape(h, row)[:, :w]
    return arr.copy(), fw, fh


def diff_box(prev, cur, threshold: int = DIFF_THRESHOLD):
    """(changed fraction 0..1, bounding box in full-frame pixels) between two `luma()` results."""
    if cur is None:
        return 1.0, None
    a_cur, fw, fh = cur
    if prev is None or prev[1:] != cur[1:] or prev[0].shape != a_cur.shape:
        return 1.0, (0, 0, fw, fh)
    d = np.abs(prev[0].astype(np.int16) - a_cur.astype(np.int16)) > threshold
    if not d.any():
        return 0.0, None
    rows, cols = np.where(d.any(axis=1))[0], np.where(d.any(axis=0))[0]
    y0, y1, x0, x1 = int(rows[0]), int(rows[-1]) + 1, int(cols[0]), int(cols[-1]) + 1
    h, w = a_cur.shape
    sx, sy = fw / w, fh / h
    full = (int(x0 * sx), int(y0 * sy), int(x1 * sx) + 1, int(y1 * sy) + 1)
    frac = (x1 - x0) * (y1 - y0) / (w * h)
    return frac, full


def encode_jpeg(img, quality: float = CROP_QUALITY) -> bytes | None:
    data = NSMutableData.data()
    dest = Quartz.CGImageDestinationCreateWithData(data, "public.jpeg", 1, None)
    if dest is None:
        return None
    Quartz.CGImageDestinationAddImage(dest, img, {Quartz.kCGImageDestinationLossyCompressionQuality: quality})
    if not Quartz.CGImageDestinationFinalize(dest):
        return None
    return bytes(data)


def crop(jpeg: bytes, box, full_w: int, full_h: int, pad: int = CROP_PAD):
    """(jpeg bytes of the padded region, (x, y, w, h)) or None."""
    if Quartz is None:
        return None
    img = _image(jpeg)
    if img is None:
        return None
    x0, y0, x1, y1 = box
    x0, y0 = max(0, x0 - pad), max(0, y0 - pad)
    x1, y1 = min(full_w, x1 + pad), min(full_h, y1 + pad)
    part = Quartz.CGImageCreateWithImageInRect(img, Quartz.CGRectMake(x0, y0, x1 - x0, y1 - y0))
    if part is None:
        return None
    out = encode_jpeg(part)
    return (out, (x0, y0, x1 - x0, y1 - y0)) if out else None


def gray_jpeg(arr: np.ndarray) -> bytes | None:
    """Encode an h x w uint8 array as JPEG (tests and benches)."""
    if Quartz is None:
        return None
    arr = np.ascontiguousarray(arr, dtype=np.uint8)
    h, w = arr.shape
    cs = Quartz.CGColorSpaceCreateDeviceGray()
    provider = Quartz.CGDataProviderCreateWithData(None, arr.tobytes(), w * h, None)
    img = Quartz.CGImageCreate(w, h, 8, 8, w, cs, Quartz.kCGImageAlphaNone, provider, None, False,
                               Quartz.kCGRenderingIntentDefault)
    return encode_jpeg(img, 0.9)
