"""The Mac's displays and screenshots: the layout the model is told about, which display a task works on, and
JPEG screenshots for the model."""

import base64
import subprocess
import tempfile
from pathlib import Path
from novakit.core import user as user_profile


# ---------------------------------------------------------------- screen context
def displays() -> list[dict]:
    """Connected monitors in global top-left points, main first: id, index (screencapture -D), name, frame, main."""
    try:
        import Quartz
        from AppKit import NSScreen
        names = {}
        for sc in NSScreen.screens() or []:
            num = sc.deviceDescription().get("NSScreenNumber")
            if num is not None:
                names[int(num)] = str(sc.localizedName())
        err, ids, n = Quartz.CGGetActiveDisplayList(16, None, None)
        out = []
        for i, did in enumerate(ids[:n]):
            b = Quartz.CGDisplayBounds(did)
            out.append({"id": int(did), "index": i + 1, "name": names.get(int(did), f"display {i + 1}"),
                        "main": bool(Quartz.CGDisplayIsMain(did)),
                        "x": b.origin.x, "y": b.origin.y, "w": b.size.width, "h": b.size.height})
        return out
    except Exception:
        return []


def _display_at(disps, x, y):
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
    windows, active = [], None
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
            d = _display_at(disps, b.get("X", 0) + b.get("Width", 0) / 2, b.get("Y", 0) + b.get("Height", 0) / 2)
            if active is None and d:
                active = d                       # the front window's display = where the user works
            windows.append((owner, title, d))
    except Exception:
        pass
    ptr = pointer_location()
    ptr_d = _display_at(disps, *ptr) if ptr else None
    active = active or ptr_d or (disps[0] if disps else None)
    return {"displays": disps, "windows": windows[:limit], "active": active, "pointer": ptr_d}


def describe_layout(lay) -> str:
    disps = lay["displays"]
    label = monitor_label
    lines = []
    if len(disps) > 1:
        lines.append(f"{len(disps)} monitors: " + "; ".join(
            f"{label(d)}, {int(d['w'])}x{int(d['h'])} at x={int(d['x'])} y={int(d['y'])}" for d in disps))
        lines.append(f"{user_profile.fill("{User}")} is working on {label(lay['active'])}; the pointer is on {label(lay['pointer'])}.")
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
    kind = "laptop screen" if "built-in" in d["name"].lower() else f"external monitor, {user_profile.name()}'s main monitor"
    return f"{d['name']} ({kind})"


def pick_display(which: str):
    """main, laptop, external, other, a number (1 = first), or words from the display's name."""
    disps = displays()
    w = str(which or "").lower().strip()
    if not disps:
        return None
    builtin = [d for d in disps if "built-in" in d["name"].lower()]
    external = [d for d in disps if d not in builtin]
    if w == "laptop":
        return (builtin or disps)[0]
    if w in ("main", "external", "other") and external:
        return external[0]                 # the user calls the external screen their main monitor
    if w.isdigit() and 1 <= int(w) <= len(disps):
        return disps[int(w) - 1]
    for d in disps:
        if w and any(t in d["name"].lower() for t in w.split() if len(t) > 2):
            return d
    return None


PREFERRED_DISPLAY = {"d": None}     # set by "use the main monitor"; browser work follows it until changed
