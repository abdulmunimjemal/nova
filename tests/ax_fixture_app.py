"""A tiny window for live AX tests: a text field and a button, nearly
transparent, owned by this process only. Prints its pid and the button
press count changes to stdout; exits after 20 s or on stdin close.

It never takes focus: the app is a background (accessory) app that is never activated, and the window is a
non-activating panel that refuses key and main status, so the user's front app and typing stay where they
are while the AX tests press its button and fill its field."""

import sys
import threading

from AppKit import (NSApp, NSApplication, NSApplicationActivationPolicyAccessory, NSBackingStoreBuffered, NSButton,
                    NSMakeRect, NSObject, NSPanel, NSTextField, NSWindowStyleMaskNonactivatingPanel,
                    NSWindowStyleMaskTitled)
from PyObjCTools import AppHelper


class FirstMouseButton(NSButton):
    def acceptsFirstMouse_(self, event):
        return True


class QuietPanel(NSPanel):
    """Never key, never main: clicks and AX presses on it leave the front app in front."""

    def canBecomeKeyWindow(self):
        return False

    def canBecomeMainWindow(self):
        return False


class Target(NSObject):
    def pressed_(self, sender):
        print("PRESSED", flush=True)


app = NSApplication.sharedApplication()
app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
win = QuietPanel.alloc().initWithContentRect_styleMask_backing_defer_(
    NSMakeRect(40, 40, 260, 90), NSWindowStyleMaskTitled | NSWindowStyleMaskNonactivatingPanel,
    NSBackingStoreBuffered, False)
win.setBecomesKeyOnlyIfNeeded_(True)
win.setHidesOnDeactivate_(False)
win.setTitle_("Nova AX fixture")
win.setAlphaValue_(float(__import__("os").environ.get("NOVA_FIXTURE_ALPHA", "0.02")))
field = NSTextField.alloc().initWithFrame_(NSMakeRect(10, 50, 240, 24))
field.setPlaceholderString_("Fixture search")
button = FirstMouseButton.alloc().initWithFrame_(NSMakeRect(10, 10, 120, 30))
button.setTitle_("Fixture OK")
target = Target.alloc().init()
button.setTarget_(target)
button.setAction_("pressed:")
win.contentView().addSubview_(field)
win.contentView().addSubview_(button)
win.orderFrontRegardless()


def watch():
    sys.stdin.read()
    AppHelper.callAfter(NSApp().terminate_, None)


threading.Thread(target=watch, daemon=True).start()
AppHelper.callLater(20, NSApp().terminate_, None)
print("READY", flush=True)
AppHelper.runEventLoop()
