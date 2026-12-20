"""The live bench's fixture app: Freefall's FixtureApp (app/Sources/FixtureApp/main.swift) in PyObjC.

A search field, a Search button, a result label, three result buttons that appear after a search
and an "opened" label, each with the same accessibility identifier as Freefall's. The window is
borderless, fully transparent, placed far off every screen and ignores the mouse; the process is
prohibited from activating (no Dock icon, never frontmost; an accessory app was measured taking
the front when started from Python), so it never takes focus and never shows on the user's
screen. Only Accessibility reaches it.

    python bench/fixture_app.py [--busy] [--on-screen] [--seconds 120]

--busy adds a "LIVE n" label that changes every 250 ms (the busy-screen banner).
--on-screen puts the window at (40, 40), tiny and nearly transparent, for a check by eye only.
Prints "READY <pid>" once up, then one line per state change (SEARCH <query>, OPENED <title>).
Exits when stdin closes or after --seconds.
"""
from __future__ import annotations

import argparse
import os
import sys
import threading

from AppKit import (NSApp, NSApplication, NSApplicationActivationPolicyProhibited, NSBackingStoreBuffered, NSButton,
                    NSMakeRect, NSObject, NSTextField, NSWindow, NSWindowStyleMaskBorderless)
from PyObjCTools import AppHelper

OFFSCREEN = (-32000.0, -32000.0)          # bottom-left origin, far outside every display
W, H = 420.0, 340.0
BUSY_S = 0.25                             # Freefall's --busy-ms default


class Target(NSObject):
    """Button and field actions (PyObjC selectors); the state lives in Fixture."""

    def submit_(self, sender):
        FIXTURE.search()

    def search_(self, sender):
        FIXTURE.search()

    def open_(self, sender):
        FIXTURE.open(str(sender.title()))


FIXTURE = None


class Fixture:
    def __init__(self, busy: bool, on_screen: bool):
        self.query = ""
        self.searches = 0
        self.results = []
        self.tick = 0
        self.target = Target.alloc().init()
        x, y = (40.0, 40.0) if on_screen else OFFSCREEN
        win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(x, y, W, H), NSWindowStyleMaskBorderless, NSBackingStoreBuffered, False)
        win.setTitle_("FixtureApp")
        win.setAlphaValue_(0.02 if on_screen else 0.0)
        win.setIgnoresMouseEvents_(True)       # nothing the user does can land on it
        win.setReleasedWhenClosed_(False)
        self.win = win
        view = win.contentView()

        def label(text, ident, rect):
            t = NSTextField.labelWithString_(text)
            t.setFrame_(NSMakeRect(*rect))
            t.setAccessibilityIdentifier_(ident)
            view.addSubview_(t)
            return t

        label("Fixture", "title-label", (16, H - 40, 200, 24))
        self.field = NSTextField.alloc().initWithFrame_(NSMakeRect(16, H - 76, 280, 24))
        self.field.setPlaceholderString_("Search")
        self.field.setAccessibilityIdentifier_("search-field")
        self.field.setTarget_(self.target)
        self.field.setAction_("submit:")          # Return (AXConfirm) in the field searches, like onSubmit
        view.addSubview_(self.field)
        self.button = NSButton.alloc().initWithFrame_(NSMakeRect(304, H - 78, 96, 28))
        self.button.setTitle_("Search")
        self.button.setAccessibilityIdentifier_("search-button")
        self.button.setTarget_(self.target)
        self.button.setAction_("search:")
        view.addSubview_(self.button)
        self.result = label("No search yet", "result-label", (16, H - 110, 380, 20))
        self.result_buttons = []
        for i in range(3):
            b = NSButton.alloc().initWithFrame_(NSMakeRect(16, H - 144 - 30 * i, 220, 26))
            b.setTitle_(f"result {i + 1}")
            b.setAccessibilityIdentifier_(f"result-{i + 1}")
            b.setTarget_(self.target)
            b.setAction_("open:")
            b.setHidden_(True)
            view.addSubview_(b)
            self.result_buttons.append(b)
        self.opened = label("Nothing opened", "opened-label", (16, H - 240, 380, 20))
        self.live = label("LIVE 0", "live-label", (16, 12, 200, 20)) if busy else None
        win.orderFrontRegardless()                # ordered in (Accessibility sees it), never made key
        if busy:
            AppHelper.callLater(BUSY_S, self.do_tick)

    def do_tick(self):
        self.tick += 1
        self.live.setStringValue_(f"LIVE {self.tick}")
        AppHelper.callLater(BUSY_S, self.do_tick)

    def search(self):
        self.query = q = str(self.field.stringValue() or "")
        self.searches += 1
        self.result.setStringValue_(f"Results for {q}" if q else "Type something first")
        self.results = [f"{q} result {i}" for i in (1, 2, 3)] if q else []
        for i, b in enumerate(self.result_buttons):
            if q:
                b.setTitle_(self.results[i])
            b.setHidden_(not q)
        self.opened.setStringValue_("Nothing opened")
        print(f"SEARCH {q}", flush=True)

    def open(self, title: str):
        self.opened.setStringValue_(f"Opened {title}")
        print(f"OPENED {title}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--busy", action="store_true")
    ap.add_argument("--on-screen", action="store_true")
    ap.add_argument("--seconds", type=float, default=120)
    args = ap.parse_args()
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyProhibited)
    global FIXTURE
    FIXTURE = Fixture(args.busy, args.on_screen)

    def watch():
        sys.stdin.read()
        AppHelper.callAfter(NSApp().terminate_, None)

    threading.Thread(target=watch, daemon=True).start()
    AppHelper.callLater(args.seconds, NSApp().terminate_, None)
    print(f"READY {os.getpid()}", flush=True)
    AppHelper.runEventLoop()


if __name__ == "__main__":
    main()
