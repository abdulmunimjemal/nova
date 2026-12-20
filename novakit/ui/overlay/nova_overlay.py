"""Nova overlay: an animated mascot near the top of the screen.

Runs as its own process. The parent controls it with newline-delimited JSON on
stdin, one object per line, any subset of keys:

    {"state": "listening"}     sleeping | waking | listening | thinking |
                               speaking | acting | error
    {"level": 0.42}            0..1, mic level or the assistant's voice level
    {"caption": "Opening Safari"}   short text under the mascot, "" hides it
    {"mode": "active"}         active | passive: listening to everything shows a steady ring
    {"show": true}             end a "Hide for an hour" snooze early
    {"quit": true}

Malformed lines are ignored. The process exits when stdin closes.

The window is click-through except over the character itself. The user can
drag Nova anywhere; the position is saved and restored on the next start.
User actions are reported as JSON lines on stdout:

    {"event": "open_window"}               double-click on Nova
    {"event": "snooze", "minutes": 60}     right-click > Hide for an hour
                                           (the overlay hides itself too)
    {"event": "moved", "x": 100, "y": 40, "screen": "Built-in Retina Display"}
                                           drag ended (top-left, global coords)
    {"event": "reset_position"}            right-click > Move back to top

Flags:
    --debug-capturable   leave screen sharing on so screencapture can see it
    --debug              log to stderr
    --state-file PATH    where to keep the position (default:
                         ~/Library/Application Support/Nova/overlay.json)
"""

from __future__ import annotations

import argparse
import json
import math
import os
import signal
import stat
import sys
import threading

import objc
from AppKit import (
    NSApplication,
    NSApplicationActivationPolicyAccessory,
    NSBackingStoreBuffered,
    NSColor,
    NSCursor,
    NSEvent,
    NSMenu,
    NSMenuItem,
    NSPanel,
    NSScreen,
    NSStatusWindowLevel,
    NSView,
    NSWindowCollectionBehaviorCanJoinAllSpaces,
    NSWindowCollectionBehaviorFullScreenAuxiliary,
    NSWindowCollectionBehaviorIgnoresCycle,
    NSWindowCollectionBehaviorStationary,
    NSWindowSharingNone,
    NSWindowSharingReadOnly,
    NSWindowStyleMaskBorderless,
    NSWindowStyleMaskNonactivatingPanel,
)
from Foundation import (
    NSURL,
    NSMakePoint,
    NSMakeRect,
    NSNotificationCenter,
    NSObject,
    NSRunLoop,
    NSRunLoopCommonModes,
    NSTimer,
)
from PyObjCTools import AppHelper
from WebKit import WKUserContentController, WKWebView, WKWebViewConfiguration

try:
    from WebKit import WKInactiveSchedulingPolicyNone
except ImportError:  # older SDKs
    WKInactiveSchedulingPolicyNone = None

WIDTH, HEIGHT = 220, 140
HERE = os.path.dirname(os.path.abspath(__file__))
HTML_PATH = os.path.join(HERE, "nova.html")
DEFAULT_STATE_FILE = os.path.expanduser("~/Library/Application Support/Nova/overlay.json")
POLL_SECONDS = 0.05
HIT_PAD = 3
DRAG_THRESHOLD = 3.0

DEBUG = False


def log(*args):
    if DEBUG:
        print("[nova-overlay]", *args, file=sys.stderr, flush=True)


# ---- stdout events ------------------------------------------------------------
def _prepare_stdout():
    """Never let a parent that is not reading stdout block the UI thread."""
    try:
        fd = sys.stdout.fileno()
        if stat.S_ISFIFO(os.fstat(fd).st_mode):
            os.set_blocking(fd, False)
    except Exception:
        pass


def emit(event: dict):
    try:
        data = (json.dumps(event, separators=(",", ":")) + "\n").encode("utf-8")
        os.write(sys.stdout.fileno(), data)
        log("event", event)
    except Exception as exc:  # pipe full, closed, or no stdout
        log("event dropped", event, exc)


# ---- screens and positions ------------------------------------------------------
def menu_bar_screen():
    screens = NSScreen.screens()
    return screens[0] if screens and len(screens) else NSScreen.mainScreen()


def screen_id(screen):
    try:
        return int(screen.deviceDescription()["NSScreenNumber"])
    except Exception:
        return None


def screen_name(screen):
    try:
        return str(screen.localizedName())
    except Exception:
        return ""


def default_frame():
    """Top center of the menu-bar screen, just below the menu bar or notch."""
    screen = menu_bar_screen()
    frame = screen.frame()
    visible = screen.visibleFrame()
    top = visible.origin.y + visible.size.height
    try:
        inset = screen.safeAreaInsets().top
    except Exception:
        inset = 0
    top = min(top, frame.origin.y + frame.size.height - inset)
    x = frame.origin.x + (frame.size.width - WIDTH) / 2.0
    return NSMakeRect(round(x), round(top - HEIGHT), WIDTH, HEIGHT)


def clamp_to_screen(x, y, screen):
    vf = screen.visibleFrame()
    x = min(max(x, vf.origin.x), vf.origin.x + vf.size.width - WIDTH)
    y = min(max(y, vf.origin.y), vf.origin.y + vf.size.height - HEIGHT)
    return round(x), round(y)


def screen_for_rect(x, y):
    """Screen that holds most of the window, else the nearest one."""
    best, best_area, nearest, nearest_d = None, 0, None, None
    cx, cy = x + WIDTH / 2.0, y + HEIGHT / 2.0
    for s in NSScreen.screens():
        f = s.frame()
        ix = max(0, min(x + WIDTH, f.origin.x + f.size.width) - max(x, f.origin.x))
        iy = max(0, min(y + HEIGHT, f.origin.y + f.size.height) - max(y, f.origin.y))
        if ix * iy > best_area:
            best, best_area = s, ix * iy
        sx = min(max(cx, f.origin.x), f.origin.x + f.size.width)
        sy = min(max(cy, f.origin.y), f.origin.y + f.size.height)
        d = math.hypot(cx - sx, cy - sy)
        if nearest_d is None or d < nearest_d:
            nearest, nearest_d = s, d
    return best or nearest or menu_bar_screen()


class OverlayPanel(NSPanel):
    def canBecomeKeyWindow(self):
        return False

    def canBecomeMainWindow(self):
        return False


class HitView(NSView):
    """Transparent view above the web view that takes the mouse.

    The window only accepts mouse events while the pointer is over the
    character, so this view only ever sees clicks meant for Nova.
    """

    def initWithFrame_controller_(self, frame, ctrl):
        self = objc.super(HitView, self).initWithFrame_(frame)
        if self is None:
            return None
        self.ctrl = ctrl
        return self

    def isOpaque(self):
        return False

    def acceptsFirstMouse_(self, _event):
        return True

    def shouldDelayWindowOrderingForEvent_(self, _event):
        return True

    def hitTest_(self, point):
        return self

    def mouseDown_(self, event):
        self.ctrl.mouse_down(event)

    def mouseDragged_(self, event):
        self.ctrl.mouse_dragged(event)

    def mouseUp_(self, event):
        self.ctrl.mouse_up(event)

    def rightMouseDown_(self, event):
        self.ctrl.right_mouse_down(event, self)


class Controller(NSObject):
    def initWithCapturable_stateFile_(self, capturable, state_file):
        self = objc.super(Controller, self).init()
        if self is None:
            return None
        self.capturable = capturable
        self.state_file = state_file
        self.lock = threading.Lock()
        self.pending = {}
        self.flush_scheduled = False
        self.page_ready = False
        self.window = None
        self.webview = None
        self.hit = (WIDTH / 2 - 40, 10, 80, 92)  # updated by the page
        self.accepting = False
        self.hovering = False
        self.pressed = False
        self.dragging = False
        self.drag_start = None
        self.drag_origin = None
        self.snoozed = False
        self.snooze_token = 0
        return self

    # ---- window -------------------------------------------------------------
    @objc.python_method
    def build(self):
        style = NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel
        win = OverlayPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            self.initial_frame(), style, NSBackingStoreBuffered, False
        )
        win.setOpaque_(False)
        win.setBackgroundColor_(NSColor.clearColor())
        win.setHasShadow_(False)
        win.setIgnoresMouseEvents_(True)
        win.setCollectionBehavior_(
            NSWindowCollectionBehaviorCanJoinAllSpaces
            | NSWindowCollectionBehaviorStationary
            | NSWindowCollectionBehaviorFullScreenAuxiliary
            | NSWindowCollectionBehaviorIgnoresCycle
        )
        win.setHidesOnDeactivate_(False)
        win.setFloatingPanel_(True)
        win.setBecomesKeyOnlyIfNeeded_(True)
        win.setLevel_(NSStatusWindowLevel)  # after setFloatingPanel_, which resets the level
        win.setReleasedWhenClosed_(False)
        win.setAnimationBehavior_(2)  # NSWindowAnimationBehaviorNone
        win.setMovable_(False)  # we move it ourselves
        win.setSharingType_(NSWindowSharingReadOnly if self.capturable else NSWindowSharingNone)

        config = WKWebViewConfiguration.alloc().init()
        prefs = config.preferences()
        if WKInactiveSchedulingPolicyNone is not None and prefs.respondsToSelector_(
            b"setInactiveSchedulingPolicy:"
        ):
            prefs.setInactiveSchedulingPolicy_(WKInactiveSchedulingPolicyNone)
        ucc = WKUserContentController.alloc().init()
        ucc.addScriptMessageHandler_name_(self, "nova")
        config.setUserContentController_(ucc)

        bounds = NSMakeRect(0, 0, WIDTH, HEIGHT)
        container = NSView.alloc().initWithFrame_(bounds)
        web = WKWebView.alloc().initWithFrame_configuration_(bounds, config)
        try:
            web.setValue_forKey_(False, "drawsBackground")
        except Exception as exc:  # pragma: no cover
            log("drawsBackground not settable:", exc)
        if web.respondsToSelector_(b"setUnderPageBackgroundColor:"):
            web.setUnderPageBackgroundColor_(NSColor.clearColor())
        web.setNavigationDelegate_(self)
        web.setAutoresizingMask_(18)  # width + height sizable
        container.addSubview_(web)
        hitview = HitView.alloc().initWithFrame_controller_(bounds, self)
        hitview.setAutoresizingMask_(18)
        container.addSubview_(hitview)
        win.setContentView_(container)

        url = NSURL.fileURLWithPath_(HTML_PATH)
        web.loadFileURL_allowingReadAccessToURL_(url, NSURL.fileURLWithPath_(HERE))

        self.window = win
        self.webview = web
        self.hitview = hitview
        win.orderFrontRegardless()
        log("window frame", win.frame())

        NSNotificationCenter.defaultCenter().addObserver_selector_name_object_(
            self, b"screensChanged:", "NSApplicationDidChangeScreenParametersNotification", None
        )
        timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(
            POLL_SECONDS, self, b"pollPointer:", None, True
        )
        NSRunLoop.currentRunLoop().addTimer_forMode_(timer, NSRunLoopCommonModes)
        self.timer = timer

    # ---- position persistence ---------------------------------------------------
    @objc.python_method
    def load_saved(self):
        try:
            with open(self.state_file) as f:
                data = json.load(f)
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    @objc.python_method
    def initial_frame(self):
        data = self.load_saved()
        if not data:
            return default_frame()
        try:
            screens = list(NSScreen.screens())
            match = [s for s in screens if screen_id(s) == data.get("screen_id")]
            if not match and data.get("screen_name"):
                match = [s for s in screens if screen_name(s) == data.get("screen_name")]
            if not match:
                log("saved screen gone, using default")
                return default_frame()
            s = match[0]
            f = s.frame()
            x = f.origin.x + float(data["rel_x"])
            y = f.origin.y + f.size.height - float(data["rel_top"]) - HEIGHT
            x, y = clamp_to_screen(x, y, s)
            return NSMakeRect(x, y, WIDTH, HEIGHT)
        except Exception as exc:
            log("bad saved position", exc)
            return default_frame()

    @objc.python_method
    def save_position(self):
        fr = self.window.frame()
        s = screen_for_rect(fr.origin.x, fr.origin.y)
        sf = s.frame()
        primary_h = menu_bar_screen().frame().size.height
        top_global = primary_h - (fr.origin.y + fr.size.height)
        data = {
            "x": int(fr.origin.x),
            "y": int(top_global),
            "screen_id": screen_id(s),
            "screen_name": screen_name(s),
            "rel_x": fr.origin.x - sf.origin.x,
            "rel_top": (sf.origin.y + sf.size.height) - (fr.origin.y + fr.size.height),
        }
        try:
            os.makedirs(os.path.dirname(self.state_file), exist_ok=True)
            tmp = self.state_file + ".tmp"
            with open(tmp, "w") as f:
                json.dump(data, f, indent=2)
            os.replace(tmp, self.state_file)
            log("saved position", data)
        except Exception as exc:
            log("could not save position", exc)
        emit({"event": "moved", "x": data["x"], "y": data["y"], "screen": data["screen_name"]})

    @objc.python_method
    def reset_position(self):
        try:
            os.remove(self.state_file)
        except FileNotFoundError:
            pass
        except Exception as exc:
            log("could not remove state file", exc)
        self.window.setFrame_display_(default_frame(), True)
        emit({"event": "reset_position"})

    def screensChanged_(self, _note):
        if self.window is not None and not self.dragging:
            self.window.setFrame_display_(self.initial_frame(), True)

    # ---- pointer tracking: click-through except over the character -----------------
    @objc.python_method
    def pointer_over_character(self):
        loc = NSEvent.mouseLocation()
        fr = self.window.frame()
        wx = loc.x - fr.origin.x
        wy = fr.size.height - (loc.y - fr.origin.y)  # top-left origin, like the page
        x, y, w, h = self.hit
        return (x - HIT_PAD) <= wx <= (x + w + HIT_PAD) and (y - HIT_PAD) <= wy <= (y + h + HIT_PAD)

    def pollPointer_(self, _timer):
        if self.window is None or self.snoozed:
            return
        if self.pressed:
            return  # keep the mouse while a press or drag is in progress
        over = self.pointer_over_character()
        if over != self.accepting:
            self.accepting = over
            self.window.setIgnoresMouseEvents_(not over)
            log("accepting mouse" if over else "click-through")
        if over != self.hovering:
            self.hovering = over
            self.send_js({"hover": over})
            try:
                (NSCursor.openHandCursor() if over else NSCursor.arrowCursor()).set()
            except Exception:
                pass

    # ---- mouse ---------------------------------------------------------------------
    @objc.python_method
    def mouse_down(self, event):
        log("mouse down, clicks", event.clickCount(), "over", self.pointer_over_character())
        if not self.pointer_over_character():
            return
        if event.clickCount() >= 2:
            self.pressed = False
            emit({"event": "open_window"})
            return
        self.pressed = True
        self.dragging = False
        self.drag_start = NSEvent.mouseLocation()
        self.drag_origin = self.window.frame().origin

    @objc.python_method
    def mouse_dragged(self, _event):
        if not self.pressed or self.drag_start is None:
            return
        cur = NSEvent.mouseLocation()
        dx, dy = cur.x - self.drag_start.x, cur.y - self.drag_start.y
        if not self.dragging:
            if math.hypot(dx, dy) < DRAG_THRESHOLD:
                return
            self.dragging = True
            self.send_js({"drag": True})
            try:
                NSCursor.closedHandCursor().set()
            except Exception:
                pass
        self.window.setFrameOrigin_(NSMakePoint(self.drag_origin.x + dx, self.drag_origin.y + dy))

    @objc.python_method
    def mouse_up(self, _event):
        was_dragging = self.dragging
        drag_start = self.drag_start
        self.pressed = False
        self.dragging = False
        self.drag_start = None
        if was_dragging:
            if self.drag_origin is not None and drag_start is not None:
                cur = NSEvent.mouseLocation()  # the last dragged event can lag the release point
                self.window.setFrameOrigin_(NSMakePoint(self.drag_origin.x + cur.x - drag_start.x,
                                                        self.drag_origin.y + cur.y - drag_start.y))
            fr = self.window.frame()
            s = screen_for_rect(fr.origin.x, fr.origin.y)
            x, y = clamp_to_screen(fr.origin.x, fr.origin.y, s)
            if (x, y) != (fr.origin.x, fr.origin.y):
                self.window.setFrameOrigin_(NSMakePoint(x, y))
            self.send_js({"drag": False})
            self.save_position()
            try:
                NSCursor.openHandCursor().set()
            except Exception:
                pass

    @objc.python_method
    def right_mouse_down(self, event, view):
        if not self.pointer_over_character():
            return
        menu = NSMenu.alloc().initWithTitle_("Nova")
        menu.setAutoenablesItems_(False)
        for title, sel in (("Move back to top", b"menuReset:"), ("Hide for an hour", b"menuSnooze:")):
            item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, sel, "")
            item.setTarget_(self)
            item.setEnabled_(True)
            menu.addItem_(item)
        NSMenu.popUpContextMenu_withEvent_forView_(menu, event, view)

    def menuReset_(self, _sender):
        self.reset_position()

    def menuSnooze_(self, _sender):
        self.snooze(60)

    @objc.python_method
    def snooze(self, minutes):
        emit({"event": "snooze", "minutes": minutes})
        self.snoozed = True
        self.snooze_token += 1
        token = self.snooze_token
        self.window.setIgnoresMouseEvents_(True)
        self.accepting = self.hovering = False
        self.send_js({"hover": False})
        self.window.orderOut_(None)
        AppHelper.callLater(minutes * 60.0, lambda: self.unsnooze(token))

    @objc.python_method
    def unsnooze(self, token=None):
        if not self.snoozed or (token is not None and token != self.snooze_token):
            return
        self.snoozed = False
        self.window.orderFrontRegardless()

    # ---- messages from the page -----------------------------------------------------
    def userContentController_didReceiveScriptMessage_(self, _ucc, message):
        try:
            body = message.body()
            hit = body.get("hit") if body is not None else None
            if hit is not None and len(hit) == 4:
                self.hit = tuple(float(v) for v in hit)
        except Exception as exc:
            log("bad page message", exc)

    # ---- WKNavigationDelegate ------------------------------------------------
    def webView_didFinishNavigation_(self, _web, _nav):
        log("page loaded")
        with self.lock:
            self.page_ready = True
        self.flush()

    @objc.python_method
    def send_js(self, payload):
        if self.page_ready and self.webview is not None:
            js = "window.nova && window.nova.apply(%s);" % json.dumps(payload)
            self.webview.evaluateJavaScript_completionHandler_(js, None)

    # ---- messages from the stdin thread ---------------------------------------
    @objc.python_method
    def enqueue(self, msg):
        """Called on the reader thread. Coalesces updates and hops to main."""
        with self.lock:
            if msg.get("quit"):
                self.pending["quit"] = True
            for key in ("state", "level", "caption", "show", "alarm", "mode"):
                if key in msg:
                    self.pending[key] = msg[key]
            if self.flush_scheduled:
                return
            self.flush_scheduled = True
        AppHelper.callAfter(self.flush)

    @objc.python_method
    def flush(self):
        with self.lock:
            self.flush_scheduled = False
            if self.pending.get("quit"):
                self.pending = {}
                quit_now = True
            else:
                quit_now = False
                if not self.page_ready:
                    return
                payload, self.pending = self.pending, {}
        if quit_now:
            log("quit")
            AppHelper.stopEventLoop()
            os._exit(0)
        if payload.pop("show", False):
            self.unsnooze()
        if payload:
            self.send_js(payload)


def clean_message(obj):
    if not isinstance(obj, dict):
        return None
    out = {}
    if obj.get("quit") is True:
        out["quit"] = True
    if obj.get("show") is True:
        out["show"] = True
    state = obj.get("state")
    if isinstance(state, str) and len(state) < 32:
        out["state"] = state
    level = obj.get("level")
    if isinstance(level, (int, float)) and not isinstance(level, bool) and level == level:
        out["level"] = max(0.0, min(1.0, float(level)))
    mode = obj.get("mode")
    if mode in ("active", "passive"):
        out["mode"] = mode
    if "alarm" in obj:
        al = obj.get("alarm")
        out["alarm"] = "" if al is None else str(al)[:120]
    if "caption" in obj:
        cap = obj.get("caption")
        out["caption"] = "" if cap is None else str(cap)[:120]
    return out or None


def reader(ctrl):
    stream = sys.stdin.buffer
    while True:
        try:
            raw = stream.readline()
        except Exception:
            break
        if not raw:
            break
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = clean_message(json.loads(raw))
        except Exception:
            continue
        if msg:
            ctrl.enqueue(msg)
    log("stdin closed")
    ctrl.enqueue({"quit": True})


def main(argv=None):
    global DEBUG
    parser = argparse.ArgumentParser(description="Nova mascot overlay")
    parser.add_argument("--debug-capturable", action="store_true",
                        help="allow screen capture of the overlay (for visual checks)")
    parser.add_argument("--debug", action="store_true", help="log to stderr")
    parser.add_argument("--state-file", default=DEFAULT_STATE_FILE,
                        help="where the dragged position is saved")
    args = parser.parse_args(argv)
    DEBUG = args.debug
    _prepare_stdout()

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)

    ctrl = Controller.alloc().initWithCapturable_stateFile_(args.debug_capturable, args.state_file)
    ctrl.build()

    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))
    threading.Thread(target=reader, args=(ctrl,), daemon=True).start()
    AppHelper.runEventLoop(installInterrupt=True)


if __name__ == "__main__":
    main()
