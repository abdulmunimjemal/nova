"""Copy part of the screen to the clipboard as a picture.

Ported from Freefall (`copy X Y W H`: commands.py, server/dispatch.py crop_png and
CLIPBOARD_NOTICE, FreefallClient/Executor.swift copyPicture; MIT,
github.com/walidboulanouar/freefall): the region is cut from the screen, checked (at least
8 x 8, a real PNG, at most 12 MB) and put on the general pasteboard as PNG. It replaces what
the user had copied, so the user is told once per task.
"""
from __future__ import annotations

MIN_PX = 8
MAX_PNG = 12 * 1024 * 1024
NOTICE = "I copied a picture to your clipboard. It replaced what you had copied before."
PNG_MAGIC = b"\x89PNG"
WRITER = None          # tests: callable(png bytes) -> bool


def check_png(png: bytes | None) -> str | None:
    """None when png can go to the clipboard, else the reason."""
    if not png:
        return "copy came without a picture"
    if len(png) > MAX_PNG:
        return "the picture is larger than 12 MB"
    if not png.startswith(PNG_MAGIC):
        return "not a PNG picture"
    return None


def write_png(png: bytes) -> bool:
    if WRITER is not None:
        return bool(WRITER(png))
    from AppKit import NSImage, NSPasteboard, NSPasteboardTypePNG
    from Foundation import NSData
    data = NSData.dataWithBytes_length_(png, len(png))
    if NSImage.alloc().initWithData_(data) is None:
        return False
    pb = NSPasteboard.generalPasteboard()
    pb.clearContents()
    return bool(pb.setData_forType_(data, NSPasteboardTypePNG))


def region_png(display_id: int, rect_points: tuple[float, float, float, float]) -> bytes | None:
    """A PNG of a display region (display-local points, full Retina resolution), or None."""
    import Quartz as Q
    from Foundation import NSMutableData
    x, y, w, h = rect_points
    img = Q.CGDisplayCreateImageForRect(display_id, Q.CGRectMake(x, y, w, h))
    if img is None:
        return None
    data = NSMutableData.data()
    dest = Q.CGImageDestinationCreateWithData(data, "public.png", 1, None)
    Q.CGImageDestinationAddImage(dest, img, None)
    if not Q.CGImageDestinationFinalize(dest):
        return None
    return bytes(data)


def copy_png(png: bytes | None, dry_run: bool = False) -> dict:
    """{"ok", "error"?, "bytes"}; dry_run checks only."""
    why = check_png(png)
    if why:
        return {"ok": False, "error": why}
    if dry_run:
        return {"ok": True, "dry_run": True, "bytes": len(png)}
    if not write_png(png):
        return {"ok": False, "error": "copy_failed"}
    return {"ok": True, "bytes": len(png)}


TEXT_IO = None         # tests: object with get() -> str | None and set(text) -> bool


def get_text() -> str | None:
    """The clipboard's text, or None when it holds none (a picture, a file, nothing)."""
    if TEXT_IO is not None:
        return TEXT_IO.get()
    from AppKit import NSPasteboard, NSPasteboardTypeString
    v = NSPasteboard.generalPasteboard().stringForType_(NSPasteboardTypeString)
    return None if v is None else str(v)


def set_text(text: str) -> bool:
    if TEXT_IO is not None:
        return bool(TEXT_IO.set(text))
    from AppKit import NSPasteboard, NSPasteboardTypeString
    pb = NSPasteboard.generalPasteboard()
    pb.clearContents()
    return bool(pb.setString_forType_(str(text), NSPasteboardTypeString))
