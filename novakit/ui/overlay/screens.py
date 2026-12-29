"""The companion's windows, one pair per display: the cursor panel (cursor, pills, bubble) and, one level under it, the
drawing panel. Neither ever becomes key or main. Points are global, top-left origin."""
from __future__ import annotations

import objc
from AppKit import (
    NSBackingStoreBuffered, NSColor, NSEvent, NSPanel, NSScreen, NSScreenSaverWindowLevel, NSView,
    NSWindowCollectionBehaviorCanJoinAllSpaces, NSWindowCollectionBehaviorFullScreenAuxiliary,
    NSWindowCollectionBehaviorIgnoresCycle, NSWindowCollectionBehaviorStationary, NSWindowSharingNone,
    NSWindowSharingReadOnly, NSWindowStyleMaskBorderless, NSWindowStyleMaskNonactivatingPanel,
)
from Foundation import NSMakeRect
from Quartz import CALayer

from novakit.ui.overlay import companion_io, cursor_art, paint
from novakit.ui.overlay.geometry import nearest_screen
from novakit.ui.overlay.paint import scaled


class NonKeyPanel(NSPanel):
    """A panel that never takes the keyboard or becomes the main window, so the user's app keeps both."""

    def canBecomeKeyWindow(self):
        return False

    def canBecomeMainWindow(self):
        return False


class DrawPanel(NonKeyPanel):
    """The drawing layer of one display: takes the mouse only while the pointer is on a drawing or card (the
    controller toggles that every frame). on_event(event, panel) returns True when it used the event."""
    on_event = None

    def sendEvent_(self, event):
        try:
            if self.on_event is not None and self.on_event(event, self):
                return
        except Exception as exc:
            companion_io.log("click error", exc)
        objc.super(DrawPanel, self).sendEvent_(event)


def make_panel(cls, frame, level, sharing):
    """A clear, borderless, click-through panel on every Space, at this window level (the mascot uses it too)."""
    style = NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel
    win = cls.alloc().initWithContentRect_styleMask_backing_defer_(frame, style, NSBackingStoreBuffered, False)
    win.setOpaque_(False)
    win.setBackgroundColor_(NSColor.clearColor())
    win.setHasShadow_(False)
    win.setIgnoresMouseEvents_(True)
    win.setCollectionBehavior_(
        NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorStationary
        | NSWindowCollectionBehaviorFullScreenAuxiliary | NSWindowCollectionBehaviorIgnoresCycle)
    win.setHidesOnDeactivate_(False)
    win.setFloatingPanel_(True)
    win.setBecomesKeyOnlyIfNeeded_(True)
    win.setLevel_(level)  # after setFloatingPanel_, which resets it
    win.setReleasedWhenClosed_(False)
    win.setAnimationBehavior_(2)  # none
    win.setMovable_(False)
    win.setSharingType_(sharing)
    win.setFrame_display_(frame, False)
    return win


def _hosting(w, h, scale):
    """A layer-hosting view with a flipped root layer (top-left points), plus a flipped container for
    AppKit subviews above it: (content view, root layer, container)."""
    box = paint.FlippedView.alloc().initWithFrame_(NSMakeRect(0, 0, w, h))
    view = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, w, h))
    host = scaled(CALayer.layer(), scale)
    view.setLayer_(host)
    view.setWantsLayer_(True)
    root = scaled(CALayer.layer(), scale)
    root.setGeometryFlipped_(True)
    root.setAnchorPoint_((0, 0))
    root.setFrame_(((0, 0), (w, h)))
    host.addSublayer_(root)
    box.addSubview_(view)
    top = paint.FlippedView.alloc().initWithFrame_(NSMakeRect(0, 0, w, h))
    top.setWantsLayer_(True)
    box.addSubview_(top)
    return box, root, top


def _sharing(visible):
    return NSWindowSharingReadOnly if (companion_io.capturable or visible) else NSWindowSharingNone


class ScreenView:
    """One display: its two panels, and the layers and containers the rest of the companion draws into."""

    def __init__(self, screen, primary_h, visible, on_draw_event):
        f = screen.frame()
        self.rect = (float(f.origin.x), float(primary_h - (f.origin.y + f.size.height)),
                     float(f.size.width), float(f.size.height))
        self.scale = float(screen.backingScaleFactor())
        self.name = str(screen.localizedName()) if screen.respondsToSelector_(b"localizedName") else ""
        w, h = f.size.width, f.size.height
        self.win = make_panel(NonKeyPanel, f, NSScreenSaverWindowLevel, _sharing(False))
        box, self.root, self.chrome = _hosting(w, h, self.scale)      # chrome: pills, bubble, notice
        self.win.setContentView_(box)
        self.dwin = make_panel(DrawPanel, f, NSScreenSaverWindowLevel - 1, _sharing(visible))
        self.dwin.on_event = on_draw_event
        self.dwin.setTitle_("Nova drawings")     # novakit/hands/capture.py keeps this window when drawings are visible
        box, self.droot, self.cards = _hosting(w, h, self.scale)      # cards: the note and answer cards
        self.dwin.setContentView_(box)
        self.ink = scaled(CALayer.layer(), self.scale)       # the cursor's own marks (Guide's step box)
        self.fx = scaled(CALayer.layer(), self.scale)        # ripples, caret
        self.top = scaled(CALayer.layer(), self.scale)       # trail + cursor
        for layer in (self.ink, self.fx, self.top):
            layer.setFrame_(((0, 0), (w, h)))
            self.root.addSublayer_(layer)
        self.dots = cursor_art.make_trail(self.scale)
        for dot in self.dots:
            self.top.addSublayer_(dot)
        self.cursor, self.art = cursor_art.make_cursor(self.scale)
        self.cursor.setOpacity_(0)
        self.top.addSublayer_(self.cursor)
        self.label = None
        self.label_key = None
        self.shown = False
        self.dshown = False
        self.mouse = False
        self.dmouse = False

    def local(self, x, y):
        return x - self.rect[0], y - self.rect[1]

    def near(self, x, y, pad=80):
        sx, sy, sw, sh = self.rect
        return sx - pad <= x <= sx + sw + pad and sy - pad <= y <= sy + sh + pad

    def show(self):
        if not self.shown:
            self.win.orderFrontRegardless()
            self.shown = True

    def dshow(self):
        if not self.dshown:
            self.dwin.orderFrontRegardless()
            self.dshown = True

    def hide(self):
        if self.shown:
            self.win.orderOut_(None)
            self.shown = False
        if self.dshown:
            self.dwin.orderOut_(None)
            self.dshown = False

    def set_mouse(self, on):
        """Let the cursor panel take the mouse (the pointer is on a pill)."""
        if on != self.mouse:
            self.mouse = on
            self.win.setIgnoresMouseEvents_(not on)

    def set_dmouse(self, on):
        """Let the drawing panel take the mouse (the pointer is on a drawing or card)."""
        if on != self.dmouse:
            self.dmouse = on
            self.dwin.setIgnoresMouseEvents_(not on)

    def close(self):
        for w in (self.win, self.dwin):
            w.orderOut_(None)
            w.close()


class Screens:
    """Every display's ScreenView, and which display a point is on."""

    def __init__(self, on_draw_event):
        self.views = []
        self.on_draw_event = on_draw_event     # a mouse event on a drawing panel: (event, panel) -> used

    def rebuild(self, drawings_visible):
        """New windows for the displays there are now. False when there is none."""
        for v in self.views:
            v.close()
        screens = list(NSScreen.screens() or [])
        primary_h = float(screens[0].frame().size.height) if screens else 0.0
        self.views = [ScreenView(s, primary_h, drawings_visible, self.on_draw_event) for s in screens]
        return bool(screens)

    def set_drawings_visible(self, visible):
        """Let screen capture (and so the model) see the drawings, or not."""
        for v in self.views:
            v.dwin.setSharingType_(_sharing(visible))

    def index_at(self, x, y):
        return nearest_screen(x, y, [v.rect for v in self.views]) if self.views else None

    def rect_at(self, x, y):
        k = self.index_at(x, y)
        return (0, 0, 1e5, 1e5) if k is None else self.views[k].rect

    def clamp(self, x, y):
        sx, sy, sw, sh = self.rect_at(x, y)
        return min(max(x, sx), sx + sw - 1), min(max(y, sy), sy + sh - 1)

    def pointer(self):
        loc = NSEvent.mouseLocation()
        ph = self.views[0].rect[3] if self.views else 0
        return float(loc.x), float(ph - loc.y)
