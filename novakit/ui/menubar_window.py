"""The settings window of the menu bar: opening and building it, closing it, links from the box, and the screenshot of it."""
from __future__ import annotations

import json
import objc  # noqa: E402
from AppKit import (  # noqa: E402
    NSApplication,
    NSApplicationActivationPolicyAccessory,
    NSApplicationActivationPolicyRegular,
    NSAppearance,
    NSBackingStoreBuffered,
    NSColor,
    NSScreen,
    NSVisualEffectView,
    NSWindow,
)
from Foundation import NSURL, NSMakeRect, NSMakeSize, NSURLRequest  # noqa: E402
from PyObjCTools import AppHelper  # noqa: E402
from WebKit import WKWebView, WKWebViewConfiguration  # noqa: E402
from novakit import setting_specs  # noqa: F401  (every area's setting rules: this process may change settings)
from novakit.ui import server as uiserver  # noqa: E402
from novakit.ui.menubar_parts import (
    AUTORESIZE_WH,
    DragStrip,
    SECTIONS,
    STYLE_CLOSABLE,
    STYLE_FULL_SIZE_CONTENT,
    STYLE_MINI,
    STYLE_RESIZABLE,
    STYLE_TITLED,
    TITLE_HIDDEN,
    VE_BEHIND_WINDOW,
    VE_MATERIAL_SIDEBAR,
    VE_STATE_ACTIVE,
    WindowDelegate,
    log,
)


class MenuBarWindow:
    """The settings window of the menu bar: opening and building it, closing it, links from the box, and the screenshot of it."""

    # -- window --------------------------------------------------------------------
    @objc.python_method
    def open_window(self, section=None):
        app = NSApplication.sharedApplication()
        app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
        if self.window is None:
            self.build_window(section)
        elif section:
            self.webview.evaluateJavaScript_completionHandler_(f"location.hash = {json.dumps(section)};", None)
        self.window.makeKeyAndOrderFront_(None)
        app.activateIgnoringOtherApps_(True)

    @objc.python_method
    def build_window(self, section):
        w, h = self.args.size
        screen = NSScreen.mainScreen().visibleFrame()
        w, h = min(w, screen.size.width - 40), min(h, screen.size.height - 40)
        style = STYLE_TITLED | STYLE_CLOSABLE | STYLE_MINI | STYLE_RESIZABLE | STYLE_FULL_SIZE_CONTENT
        win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, w, h), style, NSBackingStoreBuffered, False)
        win.setTitle_("Nova")
        win.setTitlebarAppearsTransparent_(True)
        win.setTitleVisibility_(TITLE_HIDDEN)
        win.setMinSize_(NSMakeSize(720, 520))
        win.setReleasedWhenClosed_(False)
        win.setFrameAutosaveName_("NovaWindow")
        if self.args.appearance:
            name = "NSAppearanceNameDarkAqua" if self.args.appearance == "dark" else "NSAppearanceNameAqua"
            win.setAppearance_(NSAppearance.appearanceNamed_(name))
        if not win.setFrameUsingName_("NovaWindow") or self.args.size_given:
            win.setContentSize_(NSMakeSize(w, h))
            win.center()

        effect = NSVisualEffectView.alloc().initWithFrame_(NSMakeRect(0, 0, w, h))
        effect.setMaterial_(VE_MATERIAL_SIDEBAR)
        effect.setBlendingMode_(VE_BEHIND_WINDOW)
        effect.setState_(VE_STATE_ACTIVE)
        effect.setAutoresizingMask_(AUTORESIZE_WH)
        win.setContentView_(effect)

        config = WKWebViewConfiguration.alloc().init()
        web = WKWebView.alloc().initWithFrame_configuration_(effect.bounds(), config)
        web.setAutoresizingMask_(AUTORESIZE_WH)
        try:
            web.setValue_forKey_(False, "drawsBackground")
        except Exception as exc:
            log("drawsBackground not settable:", exc)
        if web.respondsToSelector_(b"setUnderPageBackgroundColor:"):
            web.setUnderPageBackgroundColor_(NSColor.clearColor())
        web.setNavigationDelegate_(self)
        effect.addSubview_(web)
        strip_h = 28
        strip = DragStrip.alloc().initWithFrame_(NSMakeRect(78, h - strip_h, w - 78, strip_h))
        strip.setAutoresizingMask_(2 | 8)  # flexible width, stays at the top
        effect.addSubview_(strip)
        url = uiserver.page_url(self.port, self.token, "?native=1", section)
        web.loadRequest_(NSURLRequest.requestWithURL_(NSURL.URLWithString_(url)))

        self.win_delegate = WindowDelegate.alloc().initWithApp_(self)
        win.setDelegate_(self.win_delegate)
        self.window, self.webview = win, web
        if self.args.shot:
            AppHelper.callLater(self.args.shot_delay, self.take_shot)

    @objc.python_method
    def window_closed(self):
        if self.window is not None and not self.window.isVisible():
            NSApplication.sharedApplication().setActivationPolicy_(NSApplicationActivationPolicyAccessory)

    @objc.python_method
    def close_window(self):
        if self.window is not None:
            self.window.performClose_(None)

    @objc.python_method
    def box_link(self, what: str, query: str):
        from urllib.parse import parse_qs
        q = {k: v[0] for k, v in parse_qs(query).items()}
        if what == "open":
            self.close_box()
            sec = q.get("section")
            self.open_window(sec if sec in SECTIONS else None)
        elif what == "quit":
            self.quitNova_(None)
        elif what == "close":
            self.close_box()
        elif what == "size" and q.get("h", "").isdigit():
            self.resize_box(int(q["h"]))

    # -- debug screenshot of the real window (vibrancy included) ----------------------
    @objc.python_method
    def take_shot(self):
        import subprocess
        wid = int(self.window.windowNumber())
        out = self.args.shot
        try:
            import Quartz
            img = Quartz.CGWindowListCreateImage(Quartz.CGRectNull, Quartz.kCGWindowListOptionIncludingWindow,
                                                 wid, Quartz.kCGWindowImageBoundsIgnoreFraming)
            if img is not None:
                url = NSURL.fileURLWithPath_(out)
                dest = Quartz.CGImageDestinationCreateWithURL(url, "public.png", 1, None)
                Quartz.CGImageDestinationAddImage(dest, img, None)
                Quartz.CGImageDestinationFinalize(dest)
                print("saved", out, flush=True)
            else:
                raise RuntimeError("no image")
        except Exception as exc:
            log("CGWindowListCreateImage failed, trying screencapture:", exc)
            subprocess.run(["screencapture", "-x", "-o", "-l", str(wid), out], timeout=10)
            print("saved (screencapture)", out, flush=True)
        if self.args.quit_after_shot:
            self.shutdown()
