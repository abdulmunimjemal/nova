"""The Mac's displays and screenshots: the layout the model is told about, which display a task works on, and
JPEG screenshots for the model."""

import base64
import subprocess
import tempfile
from pathlib import Path


# ---------------------------------------------------------------- screen context
def displays() -> list[dict]:
    """Connected monitors in global top-left points, main first: id, index (screencapture -D), name, main, builtin
    (the computer's own screen), the frame (x, y, w, h) and visible (the frame without the menu bar and Dock)."""
    try:
        import Quartz
        from AppKit import NSScreen
        found = NSScreen.screens() or []
        top = found[0].frame().size.height if found else 0.0     # AppKit counts y from the bottom of the main display
        named = {}
        for sc in found:
            num, v = sc.deviceDescription().get("NSScreenNumber"), sc.visibleFrame()
            if num is not None:
                named[int(num)] = (str(sc.localizedName()), {"x": v.origin.x, "y": top - v.origin.y - v.size.height,
                                                             "w": v.size.width, "h": v.size.height})
        err, ids, n = Quartz.CGGetActiveDisplayList(16, None, None)
        out = []
        for i, did in enumerate(ids[:n]):
            b = Quartz.CGDisplayBounds(did)
            frame = {"x": b.origin.x, "y": b.origin.y, "w": b.size.width, "h": b.size.height}
            name, visible = named.get(int(did), (f"display {i + 1}", frame))
            out.append({"id": int(did), "index": i + 1, "name": name, "main": bool(Quartz.CGDisplayIsMain(did)),
                        "builtin": bool(Quartz.CGDisplayIsBuiltin(did)), **frame, "visible": visible})
        return out
    except Exception:
        return []


def display_at(disps, x, y):
    for d in disps:
        if d["x"] <= x < d["x"] + d["w"] and d["y"] <= y < d["y"] + d["h"]:
            return d
    return None


def pointer_location():
    try:
        import Quartz
        p = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        return p.x, p.y
    except Exception:
        return None


def screen_layout(limit=12):
    """Monitors, the windows on each (front to back), where the pointer is, and which display the user is on.
    Titles need Screen Recording permission."""
    disps = displays()
    windows, active, under = [], None, None
    ptr = pointer_location()
    try:
        import Quartz
        opts = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
        seen = set()
        for w in Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []:
            if w.get("kCGWindowLayer", 1) != 0:
                continue
            owner, title = w.get("kCGWindowOwnerName", ""), w.get("kCGWindowName", "") or ""
            b = w.get("kCGWindowBounds") or {}
            if not owner or (owner, title) in seen or b.get("Width", 0) < 80 or b.get("Height", 0) < 60:
                continue
            seen.add((owner, title))
            if under is None and ptr and b.get("X", 0) <= ptr[0] < b.get("X", 0) + b.get("Width", 0) \
                    and b.get("Y", 0) <= ptr[1] < b.get("Y", 0) + b.get("Height", 0):
                under = (owner, title)           # the topmost window under the pointer
            d = display_at(disps, b.get("X", 0) + b.get("Width", 0) / 2, b.get("Y", 0) + b.get("Height", 0) / 2)
            if active is None and d:
                active = d                       # the front window's display = where the user works
            windows.append((owner, title, d))
    except Exception:
        pass
    ptr_d = display_at(disps, *ptr) if ptr else None
    active = active or ptr_d or (disps[0] if disps else None)
    return {"displays": disps, "windows": windows[:limit], "active": active, "pointer": ptr_d, "under_pointer": under}


def describe_layout(lay) -> str:
    disps = lay["displays"]
    label = monitor_label
    lines = []
    if len(disps) > 1:
        lines.append(f"{len(disps)} monitors: " + "; ".join(
            f"{label(d)}, {int(d['w'])}x{int(d['h'])} at x={int(d['x'])} y={int(d['y'])}" for d in disps))
        lines.append(f"The front window is on {label(lay['active'])}; the mouse is on {label(lay['pointer'])}, which is "
                     "where they are most likely looking, so 'this', 'here' and what is on the screen mean that monitor.")
    under = lay.get("under_pointer")
    if under:
        lines.append("Under the mouse: " + (f"{under[0]}: {under[1]}" if under[1] else under[0]) + ".")
    if lay["windows"]:
        lines.append("Front app and open windows (front first): " + "; ".join(
            (f"{o}: {t}" if t else o) + (f" [on {d['name']}]" if len(disps) > 1 and d else "")
            for o, t, d in lay["windows"]))
    return "\n".join(lines)


def screenshot_jpeg(max_side=1568, display_index=None) -> bytes | None:
    """One display, downscaled: the one the user is working on unless display_index (1 = main) is given.
    Nova's own overlay is excluded from capture."""
    if display_index is None:
        act = screen_layout()["active"]
        display_index = act["index"] if act else 1
    with tempfile.TemporaryDirectory() as d:
        raw, small = Path(d) / "s.png", Path(d) / "s.jpg"
        try:
            subprocess.run(["screencapture", "-x", "-D", str(display_index), "-t", "png", str(raw)],
                           check=True, timeout=5)
            subprocess.run(["sips", "-Z", str(max_side), "-s", "format", "jpeg", "-s", "formatOptions", "70",
                            str(raw), "--out", str(small)], check=True, timeout=5, capture_output=True)
            return small.read_bytes()
        except Exception:
            return None


def smaller_jpeg(jpeg: bytes, width: int) -> bytes:
    """The picture at most `width` pixels wide (fewer tokens for the model to read). The same bytes when it is narrower."""
    import io
    from PIL import Image
    im = Image.open(io.BytesIO(jpeg))
    if im.width <= width:
        return jpeg
    im = im.convert("RGB").resize((width, round(im.height * width / im.width)), Image.LANCZOS)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=80)
    return out.getvalue()


def image_block(jpeg: bytes):
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                        "data": base64.standard_b64encode(jpeg).decode()}}


def monitor_label(d) -> str:
    if not d:
        return "unknown display"
    return f"{d['name']} ({'built-in' if d.get('builtin') else 'external'})"


def pick_display(which: str, disps: list[dict] | None = None) -> dict | None:
    """The display the model names: a number (1 = the first), "built-in" (the computer's own screen), "external"
    (the largest other one), or part of a display's name. None when no display fits."""
    disps = displays() if disps is None else disps
    w = str(which or "").lower().strip()
    if not w:
        return None
    if w.isdigit():
        return disps[int(w) - 1] if 1 <= int(w) <= len(disps) else None
    if w == "built-in":
        return next((d for d in disps if d.get("builtin")), None)
    if w == "external":
        return max((d for d in disps if not d.get("builtin")), key=lambda d: d["w"] * d["h"], default=None)
    return next((d for d in disps if w in d["name"].lower()), None)


PREFERRED_DISPLAY = {"d": None}     # set by "use the main monitor"; browser work follows it until changed
