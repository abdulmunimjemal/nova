"""Windows on the screen: which one takes a click at a point, and moving or resizing one."""
from __future__ import annotations

import ApplicationServices as A
import Quartz as Q
from AppKit import NSScreen

from novakit.hands import apps
from novakit.hands import ax
from novakit.hands import axread

# System overlays that sit above every app while a banner or menu shows but let clicks through: a full-screen
# Notification Center window during a notification banner blocked every click by position as "another app".
CLICK_THROUGH_OWNERS = {"Notification Center", "Control Center", "Window Server", "Dock", "WindowManager",
                        "SystemUIServer"}


# ------------------------------------------------------------------ who takes a click
def click_through(w: dict) -> bool:
    """A system overlay window covering (nearly) a whole display: not a window that takes the click."""
    if (w.get("kCGWindowOwnerName") or "") not in CLICK_THROUGH_OWNERS:
        return False
    b = w.get("kCGWindowBounds") or {}
    return int(w.get("kCGWindowLayer") or 0) > 0 and b.get("Width", 0) >= 800 and b.get("Height", 0) >= 600


def click_stack(target_pid, own_pids) -> list[dict]:
    """Every on-screen window that can take a click, front to back (Executor.clickStack): Nova's own
    windows (own_pids) dropped, windows with alpha 0 dropped, the target app's marked."""
    info = Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements,
                                        Q.kCGNullWindowID) or []
    out = []
    for w in info:
        b = w.get("kCGWindowBounds") or {}
        if float(w.get("kCGWindowAlpha", 1) or 0) <= 0:
            continue
        owner = w.get("kCGWindowOwnerPID")
        if owner in own_pids or click_through(w):
            continue
        out.append({"x": b.get("X", 0), "y": b.get("Y", 0), "w": b.get("Width", 0), "h": b.get("Height", 0),
                    "target": owner == target_pid, "owner": w.get("kCGWindowOwnerName") or "",
                    "pid": owner, "layer": int(w.get("kCGWindowLayer") or 0)})
    return out


def pid_under(x, y):
    """The app macOS itself says is under a point: clicks pass through overlays it does not name."""
    try:
        return (axread.element_at(x, y) or {}).get("pid")
    except Exception:
        return None


def off_target(points, stack, app_name="the app", under=None) -> str | None:
    """CaptureSource.offTarget: the first point whose top window is not the target's, as Freefall's
    off_target_window error, or None. A floating window (layer above 0) counts only when `under` (point ->
    pid, what macOS finds there) names its app: screen tools keep invisible strips over the screen that let
    every click through (19 Dec: CleanShot's refused each click on a web page for minutes)."""
    for (x, y) in points:
        top = None
        for w in stack:
            if not (w["x"] <= x < w["x"] + w["w"] and w["y"] <= y < w["y"] + w["h"]):
                continue
            if not w["target"] and w.get("layer") and (under is None or under(x, y) != w.get("pid")):
                continue
            top = w
            break
        if top is None:
            return (f"off_target_window: that point is not on a visible part of {app_name}'s windows (a gap or "
                    "the border around them); aim inside a visible part of the app")
        if not top["target"]:
            who = top.get("owner") or "another app"
            return (f"off_target_window: {who}'s window is on top at that point, not {app_name}. Sort it out "
                    f"yourself: open_app {app_name} brings it to the front, or use the element's id, the keyboard "
                    "or a spot that is free. Never ask the user to move or close a window")
    return None


def pid_at(x, y, own_pids) -> int | None:
    """The app whose window is on top at a global point (Executor.targetPID: never Nova itself)."""
    try:
        for w in click_stack(None, own_pids):
            if w["x"] <= x < w["x"] + w["w"] and w["y"] <= y < w["y"] + w["h"]:
                if w.get("layer") and pid_under(x, y) != w.get("pid"):
                    continue                          # an overlay that lets clicks through
                return apps.app_pid(w["owner"]) if w["owner"] else None
    except Exception:
        pass
    return None


# ------------------------------------------------------------------ moving one
def screens() -> list[dict]:
    """Visible frames (top-left global points, menu bar and Dock excluded) of every display, main first."""
    found = NSScreen.screens()
    height = found[0].frame().size.height         # AppKit counts y from the bottom of the main display
    out = []
    for sc in found:
        v = sc.visibleFrame()
        out.append({"name": str(sc.localizedName()) if hasattr(sc, "localizedName") else "",
                    "x": v.origin.x, "y": height - v.origin.y - v.size.height, "w": v.size.width, "h": v.size.height})
    return out


def window_frame(pid) -> dict | None:
    """The frame of an app's front window, or None."""
    try:
        w = _front_window(pid)
        return ax.frame_of(ax.attrs(w)) if w is not None else None
    except Exception:
        return None


def _front_window(pid):
    app = ax.app_element(pid)
    return ax.attr(app, "AXFocusedWindow") or ax.attr(app, "AXMainWindow")


def _named_screen(found: list[dict], display: str) -> dict | None:
    """The display the user means: laptop, external, main or a part of its name."""
    if display in ("laptop", "built-in", "builtin", "macbook"):
        return next((c for c in found if "built" in c["name"].lower()), None)
    if display in ("external", "monitor", "big", "other", "main", "large"):     # users call the big monitor "main"
        external = [c for c in found if "built" not in c["name"].lower()]
        return max(external, key=lambda c: c["w"] * c["h"]) if external else None
    if display == "primary":
        return found[0]
    return next((c for c in found if display in c["name"].lower()), None)


def _placed(how: str, screen: dict, cur: dict, x, y, w, h, new_display: bool) -> tuple:
    """(x, y, w, h) the window should get on this screen."""
    X, Y, W, H = screen["x"], screen["y"], screen["w"], screen["h"]
    plans = {"left half": (X, Y, W / 2, H), "right half": (X + W / 2, Y, W / 2, H),
             "top half": (X, Y, W, H / 2), "bottom half": (X, Y + H / 2, W, H / 2),
             "left third": (X, Y, W / 3, H), "right third": (X + 2 * W / 3, Y, W / 3, H),
             "left two thirds": (X, Y, 2 * W / 3, H), "right two thirds": (X + W / 3, Y, 2 * W / 3, H),
             "maximize": (X, Y, W, H), "fill": (X, Y, W, H), "full": (X, Y, W, H)}
    if how in plans:
        return plans[how]
    if how == "center":
        nw, nh = min(cur["w"], W), min(cur["h"], H)
        return X + (W - nw) / 2, Y + (H - nh) / 2, nw, nh
    # "move", "resize", "set", or a display change keeping the size
    nw = float(w) if w else min(cur["w"], W)
    nh = float(h) if h else min(cur["h"], H)
    if x is not None or y is not None:
        return X + float(x or 0), Y + float(y or 0), nw, nh
    if new_display:
        return X + (W - nw) / 2, Y + (H - nh) / 2, nw, nh
    return cur["x"], cur["y"], nw, nh


def window_place(pid: int, how: str, x=None, y=None, w=None, h=None, display: str = "") -> str:
    """Move or resize an app's front window: left/right/top/bottom half, left/right third, maximize, center,
    or exact x, y, w, h (points); display picks the monitor (laptop, external, main or a name)."""
    win = _front_window(pid)
    if win is None:
        return "That app has no window to move."
    cur = ax.frame_of(ax.attrs(win)) or {"x": 0, "y": 0, "w": 800, "h": 600}
    found = screens()
    cx, cy = cur["x"] + cur["w"] / 2, cur["y"] + cur["h"] / 2
    screen = next((c for c in found if axread.contains(c, cx, cy)), found[0])
    wanted = (display or "").lower()
    if wanted:
        screen = _named_screen(found, wanted)
        if screen is None:
            return f"There is no {display} display. Displays: " + ", ".join(c["name"] for c in found)
    nx, ny, nw, nh = _placed((how or "").lower().replace("_", " "), screen, cur, x, y, w, h, bool(wanted))
    pos = A.AXValueCreate(A.kAXValueCGPointType, A.CGPoint(nx, ny))
    size = A.AXValueCreate(A.kAXValueCGSizeType, A.CGSize(nw, nh))
    # Position, size, then position again: macOS clamps a size that would cross a screen edge.
    e1 = A.AXUIElementSetAttributeValue(win, "AXPosition", pos)
    e2 = A.AXUIElementSetAttributeValue(win, "AXSize", size)
    A.AXUIElementSetAttributeValue(win, "AXPosition", pos)
    if e1 and e2:
        return "Could not move that window (the app does not allow it)."
    got = ax.frame_of(ax.attrs(win)) or {}
    return (f"Window now at {int(got.get('x', nx))},{int(got.get('y', ny))} size {int(got.get('w', nw))}x"
            f"{int(got.get('h', nh))} on {screen['name'] or 'the display'}.")
