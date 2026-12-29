"""The command box of the menu bar: its web view, popover or panel, showing, closing and resizing."""
from __future__ import annotations

import objc  # noqa: E402
from AppKit import (  # noqa: E402
    NSView,
    NSPanel,
    NSPopover,
    NSViewController,
    NSApplication,
    NSBackingStoreBuffered,
    NSScreen,
)
from Foundation import NSURL, NSMakeRect, NSMakeSize, NSURLRequest  # noqa: E402
from WebKit import WKWebView, WKWebViewConfiguration  # noqa: E402
from novakit import setting_specs  # noqa: F401  (every area's setting rules: this process may change settings)
from novakit.ui import server as uiserver  # noqa: E402
from novakit.ui import panels  # noqa: E402
from novakit.ui.menubar_parts import (
    AUTORESIZE_WH,
    BOX_H,
    BOX_W,
    LEVEL_FLOATING,
    OCCLUSION_VISIBLE,
    POPOVER_TRANSIENT,
    STYLE_CLOSABLE,
    STYLE_FULL_SIZE_CONTENT,
    STYLE_TITLED,
    TITLE_HIDDEN,
)


class MenuBarBox:
    """The command box of the menu bar: its web view, popover or panel, showing, closing and resizing."""

    # -- the command box ---------------------------------------------------------------
    @objc.python_method
    def make_box_web(self):
        config = WKWebViewConfiguration.alloc().init()
        web = WKWebView.alloc().initWithFrame_configuration_(NSMakeRect(0, 0, BOX_W, BOX_H), config)
        try:
            web.setValue_forKey_(False, "drawsBackground")
        except Exception:
            pass
        web.setNavigationDelegate_(self)
        url = uiserver.page_url(self.port, self.token, "popover.html?native=1")
        web.loadRequest_(NSURLRequest.requestWithURL_(NSURL.URLWithString_(url)))
        return web

    @objc.python_method
    def presentation(self) -> str:
        b = self.item.button()
        w = b.window() if b is not None else None
        if w is None:
            return "floating"
        f = w.convertRectToScreen_(b.convertRect_toView_(b.bounds(), None))
        sc = w.screen()
        rect = lambda r: (r.origin.x, r.origin.y, r.size.width, r.size.height)   # noqa: E731
        notch = None
        if sc is not None and hasattr(sc, "auxiliaryTopLeftArea"):
            notch = panels.notch(rect(sc.auxiliaryTopLeftArea()), rect(sc.auxiliaryTopRightArea()))
        visible = bool(w.occlusionState() & OCCLUSION_VISIBLE)
        return panels.presentation(rect(f), visible, rect(sc.frame()) if sc is not None else None, notch)

    @objc.python_method
    def open_box(self):
        """The command box: the popover under the icon, or a floating box when the icon is hidden or behind
        the notch (also from the open shortcut and when Nova.app is opened again)."""
        app = NSApplication.sharedApplication()
        app.activateIgnoringOtherApps_(True)
        if self.presentation() == "popover":
            if self.box_panel is not None:
                self.box_panel.orderOut_(None)
            self.box_web = self.box_web or self.make_box_web()
            if self.box_panel is not None and self.box_panel.contentView() is self.box_web:
                self.box_panel.setContentView_(NSView.alloc().init())
            if self.popover is None:
                vc = NSViewController.alloc().init()
                vc.setView_(self.box_web)
                pop = NSPopover.alloc().init()
                pop.setContentViewController_(vc)
                pop.setContentSize_(NSMakeSize(BOX_W, BOX_H))
                pop.setBehavior_(POPOVER_TRANSIENT)
                pop.setDelegate_(self)
                self.popover = pop
            elif self.popover.contentViewController().view() is not self.box_web:
                self.popover.contentViewController().setView_(self.box_web)
            b = self.item.button()
            self.popover.showRelativeToRect_ofView_preferredEdge_(b.bounds(), b, 1)
        else:
            self.show_box_panel()
        self.box_shown(True)

    @objc.python_method
    def show_box_panel(self):
        if self.popover is not None and self.popover.isShown():
            self.popover.performClose_(None)
        if self.box_panel is None:
            style = STYLE_TITLED | STYLE_CLOSABLE | STYLE_FULL_SIZE_CONTENT
            p = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
                NSMakeRect(0, 0, BOX_W, BOX_H), style, NSBackingStoreBuffered, False)
            p.setTitle_("Nova")
            p.setTitleVisibility_(TITLE_HIDDEN)
            p.setTitlebarAppearsTransparent_(True)
            p.setLevel_(LEVEL_FLOATING)
            p.setHidesOnDeactivate_(False)
            p.setReleasedWhenClosed_(False)
            p.setCollectionBehavior_((1 << 1) | (1 << 8))   # move to the active space, full-screen auxiliary
            p.setAccessibilityLabel_("Nova command box")
            self.box_panel = p
        self.box_web = self.box_web or self.make_box_web()
        if self.popover is not None and self.popover.contentViewController().view() is self.box_web:
            self.popover.contentViewController().setView_(NSView.alloc().init())
        if self.box_panel.contentView() is not self.box_web:
            self.box_web.setAutoresizingMask_(AUTORESIZE_WH)
            self.box_panel.setContentView_(self.box_web)
        scr = NSScreen.mainScreen()
        if scr is not None:
            v = scr.visibleFrame()
            fr = self.box_panel.frame()
            x, y = panels.floating_origin((fr.size.width, fr.size.height),
                                          (v.origin.x, v.origin.y, v.size.width, v.size.height))
            self.box_panel.setFrameOrigin_((x, y))
        self.box_panel.makeKeyAndOrderFront_(None)

    @objc.python_method
    def close_box(self):
        if self.popover is not None and self.popover.isShown():
            self.popover.performClose_(None)
        if self.box_panel is not None:
            self.box_panel.orderOut_(None)
        self.box_shown(False)

    @objc.python_method
    def box_shown(self, shown: bool):
        if self.box_web is not None:
            self.box_web.evaluateJavaScript_completionHandler_(
                f"window.novaShown && window.novaShown({'true' if shown else 'false'})", None)

    @objc.python_method
    def resize_box(self, height: int):
        h = max(240, min(int(height), 760))
        if self.popover is not None:
            self.popover.setContentSize_(NSMakeSize(BOX_W, h))
        if self.box_panel is not None:
            fr = self.box_panel.frame()
            top = fr.origin.y + fr.size.height
            self.box_panel.setContentSize_(NSMakeSize(BOX_W, h))
            self.box_panel.setFrameTopLeftPoint_((fr.origin.x, top))
