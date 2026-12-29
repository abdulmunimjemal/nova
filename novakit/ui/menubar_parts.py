"""The pieces the menu bar is built from: window style constants, the logger, the icons and tooltips, the drag strip and the window delegate."""
from __future__ import annotations

import sys
import urllib.request
import objc  # noqa: E402
from AppKit import (  # noqa: E402
    NSView,
    NSBezierPath,
    NSColor,
    NSImage,
)
from Foundation import NSMakeSize, NSObject  # noqa: E402
from PyObjCTools import AppHelper  # noqa: E402
from novakit import setting_specs  # noqa: F401  (every area's setting rules: this process may change settings)


STYLE_TITLED, STYLE_CLOSABLE, STYLE_MINI, STYLE_RESIZABLE = 1, 2, 4, 8
STYLE_FULL_SIZE_CONTENT = 1 << 15
TITLE_HIDDEN = 1
VE_MATERIAL_SIDEBAR, VE_BEHIND_WINDOW, VE_STATE_ACTIVE = 7, 0, 1
AUTORESIZE_WH = 2 | 16
SECTIONS = ("thread", "today", "tasks", "memory", "skills", "rules", "history", "settings", "setup")
BOX_W, BOX_H = 360, 560
EVENT_LEFT_UP, EVENT_RIGHT_UP, OCCLUSION_VISIBLE = 4, 16, 2
POPOVER_TRANSIENT = 1
LEVEL_FLOATING = 3
DEBUG = False


def log(*args):
    if DEBUG:
        print("[nova-menubar]", *args, file=sys.stderr, flush=True)


# --------------------------------------------------------------------- icon
def _sparkle(cx, cy, r, pinch=0.16):
    """A four-point sparkle like the star on Nova's antenna."""
    p = NSBezierPath.bezierPath()
    k = r * pinch
    p.moveToPoint_((cx, cy + r))
    p.curveToPoint_controlPoint1_controlPoint2_((cx + r, cy), (cx + k, cy + k), (cx + k, cy + k))
    p.curveToPoint_controlPoint1_controlPoint2_((cx, cy - r), (cx + k, cy - k), (cx + k, cy - k))
    p.curveToPoint_controlPoint1_controlPoint2_((cx - r, cy), (cx - k, cy - k), (cx - k, cy - k))
    p.curveToPoint_controlPoint1_controlPoint2_((cx, cy + r), (cx - k, cy + k), (cx - k, cy + k))
    p.closePath()
    return p


def menu_tooltip(kind: str, active: bool = False) -> str:
    """The menu bar icon's tooltip: whether Nova runs, is paused, or listens to everything (active mode)."""
    if kind == "on" and active:
        return "Nova: listening to everything"
    return {"on": "Nova", "paused": "Nova: listening paused", "off": "Nova is not running"}[kind]


def make_icon(kind: str = "on") -> NSImage:
    """18 x 18 template image. on: filled sparkle. paused: outlined. off: outlined and faint."""
    img = NSImage.alloc().initWithSize_(NSMakeSize(18, 18))
    img.lockFocus()
    NSColor.blackColor().set()
    big = _sparkle(8.0, 8.4, 6.9)
    small = _sparkle(14.3, 14.6, 2.9, 0.2)
    if kind == "on":
        big.fill()
        small.fill()
    else:
        big.setLineWidth_(1.25)
        big.setLineJoinStyle_(1)
        if kind == "off":
            NSColor.colorWithCalibratedWhite_alpha_(0, 0.45).set()
        big.stroke()
        small.fill()
    img.unlockFocus()
    img.setTemplate_(True)
    return img


# ------------------------------------------------------------------ helpers
def _ping(port: int, token: str) -> bool:
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/ping", headers={"X-Nova-Token": token})
        with urllib.request.urlopen(req, timeout=0.6) as r:
            return r.status == 200
    except Exception:
        return False


class DragStrip(NSView):
    """Invisible strip over the top of the window: drag to move, double-click to zoom.
    The web page keeps this area free of controls in native mode."""

    def mouseDownCanMoveWindow(self):
        return True

    def acceptsFirstMouse_(self, _event):
        return True

    def mouseDown_(self, event):
        if event.clickCount() == 2:
            self.window().performZoom_(None)
            return
        self.window().performWindowDragWithEvent_(event)


class WindowDelegate(NSObject):
    def initWithApp_(self, app):
        self = objc.super(WindowDelegate, self).init()
        if self is None:
            return None
        self.app = app
        return self

    def windowWillClose_(self, _note):
        AppHelper.callLater(0.05, self.app.window_closed)
