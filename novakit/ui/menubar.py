"""Nova's menu bar item, its command box and the Nova window.

Runs as its own process (PyObjC). A small sparkle in the menu bar:
    click                the command box (novakit/ui/web/popover.html): type a request (the same path as speech), the
                         mic button, connection status with Retry, the live step list with Stop, recent tasks.
                         Under the icon when the icon is visible and clear of the camera notch, else a floating
                         box under the menu bar (Freefall CommandBox).
    right-click          Open Nova, Morning brief now, Pause or Resume listening, Settings, History, Check for
                         Updates, Go back to the previous version, Quit Nova

Talks to Nova through DATA/control.sock (see novakit/ui/README.md). Listens on DATA/menubar.sock so
Nova can open the window ({"cmd": "open", "section": "tasks"}) or update the icon.

Window server: if a server is already running (DATA/ui.port and DATA/ui.token answer), the
window uses it. Otherwise this process starts one itself (real modules, or sample data with --fake).

    .venv/bin/python -m novakit.ui.menubar            # normal
    .venv/bin/python -m novakit.ui.menubar --fake     # sample data, for development
    .venv/bin/python -m novakit.ui.menubar --open     # open the window right away
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import threading
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import objc  # noqa: E402
from AppKit import (  # noqa: E402
    NSView,
    NSPanel,
    NSPopover,
    NSViewController,
    NSApplication,
    NSApplicationActivationPolicyAccessory,
    NSApplicationActivationPolicyRegular,
    NSAppearance,
    NSBackingStoreBuffered,
    NSBezierPath,
    NSColor,
    NSImage,
    NSMenu,
    NSMenuItem,
    NSScreen,
    NSStatusBar,
    NSVariableStatusItemLength,
    NSVisualEffectView,
    NSWindow,
    NSWorkspace,
)
from Foundation import NSURL, NSMakeRect, NSMakeSize, NSObject, NSURLRequest  # noqa: E402
from PyObjCTools import AppHelper  # noqa: E402
from WebKit import WKWebView, WKWebViewConfiguration  # noqa: E402

from novakit.ui import control  # noqa: E402
from novakit.ui import native  # noqa: E402
from novakit.ui import server as uiserver  # noqa: E402
from novakit import settings as settings_mod  # noqa: E402
from novakit.setup import flow as setup_flow  # noqa: E402
from novakit.setup import update as update_mod  # noqa: E402
from novakit.ui import panels  # noqa: E402
from novakit.ui import update_notice  # noqa: E402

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


class NovaMenuBar(NSObject):
    def initWithArgs_(self, args):
        self = objc.super(NovaMenuBar, self).init()
        if self is None:
            return None
        self.args = args
        self.srv = None          # UIServer when this process hosts it
        self.port = None
        self.token = None
        self.window = None
        self.webview = None
        self.status = {"ok": False}
        self.icon_kind = None
        self.control_server = None
        self._stop = threading.Event()
        return self

    # -- startup -------------------------------------------------------------
    @objc.python_method
    def start(self):
        self.ensure_server()
        bar = NSStatusBar.systemStatusBar()
        self.item = bar.statusItemWithLength_(NSVariableStatusItemLength)
        button = self.item.button()
        button.setImage_(make_icon("on"))
        button.setToolTip_("Nova")
        button.setTarget_(self)
        button.setAction_("statusClicked:")
        button.sendActionOn_(EVENT_LEFT_UP | EVENT_RIGHT_UP)
        self.icon_kind = "on"
        self.build_menu()
        self.build_main_menu()
        try:
            self.control_server = control.ControlServer(self.on_command, control.menubar_socket_path()).start()
        except Exception as exc:
            log("menubar socket not started:", exc)
        threading.Thread(target=self.poll_status, name="nova-status", daemon=True).start()
        if self.args.open:
            self.open_window(self.args.section)
        elif not self.args.fake and self.needs_setup():
            self.open_window("setup")                 # first run: the guided setup (Freefall onboarding)
        if self.args.box:
            AppHelper.callLater(0.3, self.open_box)
        threading.Thread(target=self.update_loop, name="nova-updates", daemon=True).start()

    @objc.python_method
    def ensure_server(self):
        if not self.args.fake:
            conn = uiserver.read_connection()
            if conn and _ping(*conn):
                self.port, self.token = conn
                log("using running server on port", self.port)
                return
        self.srv = uiserver.start_server(fake=self.args.fake)
        self.port, self.token = self.srv.port, self.srv.token
        log("started server on port", self.port, "sample data:", self.srv.backend.fake)

    @objc.python_method
    def send(self, cmd: str, timeout: float = 3.0) -> dict:
        if self.srv is not None:
            return self.srv.backend.control(cmd, timeout=timeout)
        return control.send({"cmd": cmd}, timeout=timeout)

    # -- menus ---------------------------------------------------------------
    @objc.python_method
    def build_menu(self):
        menu = NSMenu.alloc().init()
        menu.setAutoenablesItems_(False)
        menu.setDelegate_(self)
        self.info_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Nova is not running", None, "")
        self.info_item.setEnabled_(False)
        self.info_item.setHidden_(True)
        menu.addItem_(self.info_item)
        open_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Open Nova", "openNova:", "")
        open_item.setTarget_(self)
        menu.addItem_(open_item)
        menu.addItem_(NSMenuItem.separatorItem())
        self.brief_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Morning brief now", "briefNow:", "")
        self.brief_item.setTarget_(self)
        menu.addItem_(self.brief_item)
        self.listen_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Pause listening", "toggleListening:", "")
        self.listen_item.setTarget_(self)
        menu.addItem_(self.listen_item)
        # passive or active listening (listening.mode): checked while Nova listens to everything
        self.mode_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Listen to everything",
                                                                               "toggleListenMode:", "")
        self.mode_item.setTarget_(self)
        menu.addItem_(self.mode_item)
        menu.addItem_(NSMenuItem.separatorItem())
        menu.addItem_(NSMenuItem.separatorItem())
        for title, action in (("Settings\u2026", "openSettings:"), ("History", "openHistory:"),
                              ("Set Up Nova\u2026", "openSetup:")):
            it = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, "")
            it.setTarget_(self)
            menu.addItem_(it)
        self.update_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Check for Updates\u2026",
                                                                                   "checkUpdates:", "")
        self.update_item.setTarget_(self)
        menu.addItem_(self.update_item)
        self.rollback_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Go back", "rollbackUpdate:", "")
        self.rollback_item.setTarget_(self)
        self.rollback_item.setHidden_(True)
        menu.addItem_(self.rollback_item)
        menu.addItem_(NSMenuItem.separatorItem())
        quit_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Quit Nova", "quitNova:", "")
        quit_item.setTarget_(self)
        menu.addItem_(quit_item)
        self.menu = menu
        self.popover = None
        self.box_panel = None
        self.box_web = None
        self.refresh_menu()

    @objc.python_method
    def build_main_menu(self):
        """App and Edit menus, so Cmd+C, Cmd+V, Cmd+A and Cmd+W work inside the window."""
        main = NSMenu.alloc().init()

        def add(menu, title, action, key, target=None, mods=None):
            it = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, key)
            if target is not None:
                it.setTarget_(target)
            if mods is not None:
                it.setKeyEquivalentModifierMask_(mods)
            menu.addItem_(it)
            return it

        app_item = NSMenuItem.alloc().init()
        app_menu = NSMenu.alloc().initWithTitle_("Nova")
        add(app_menu, "Close Window", "performClose:", "w")
        app_menu.addItem_(NSMenuItem.separatorItem())
        add(app_menu, "Quit Nova", "quitNova:", "q", self)
        app_item.setSubmenu_(app_menu)
        main.addItem_(app_item)

        edit_item = NSMenuItem.alloc().init()
        edit = NSMenu.alloc().initWithTitle_("Edit")
        add(edit, "Undo", "undo:", "z")
        add(edit, "Redo", "redo:", "Z")
        edit.addItem_(NSMenuItem.separatorItem())
        add(edit, "Cut", "cut:", "x")
        add(edit, "Copy", "copy:", "c")
        add(edit, "Paste", "paste:", "v")
        add(edit, "Select All", "selectAll:", "a")
        edit_item.setSubmenu_(edit)
        main.addItem_(edit_item)

        win_item = NSMenuItem.alloc().init()
        win = NSMenu.alloc().initWithTitle_("Window")
        add(win, "Minimize", "performMiniaturize:", "m")
        win_item.setSubmenu_(win)
        main.addItem_(win_item)
        NSApplication.sharedApplication().setMainMenu_(main)

    def menuWillOpen_(self, _menu):
        threading.Thread(target=self.refresh_status_once, daemon=True).start()
        self.refresh_menu()
        self.refresh_update_items()

    def menuDidClose_(self, _menu):
        self.item.setMenu_(None)          # left clicks go back to the command box

    def statusClicked_(self, _sender):
        ev = NSApplication.sharedApplication().currentEvent()
        right = ev is not None and (ev.type() == 4 or ev.modifierFlags() & (1 << 18))   # right up, or control
        if right:
            self.close_box()
            self.item.setMenu_(self.menu)
            self.item.button().performClick_(None)
            return
        if self.popover is not None and self.popover.isShown():
            self.close_box()
        else:
            self.open_box()

    # -- the command box ---------------------------------------------------------------
    @objc.python_method
    def box_url(self):
        return f"http://127.0.0.1:{self.port}/popover.html?native=1#token={self.token}"

    @objc.python_method
    def make_box_web(self):
        config = WKWebViewConfiguration.alloc().init()
        web = WKWebView.alloc().initWithFrame_configuration_(NSMakeRect(0, 0, BOX_W, BOX_H), config)
        try:
            web.setValue_forKey_(False, "drawsBackground")
        except Exception:
            pass
        web.setNavigationDelegate_(self)
        web.loadRequest_(NSURLRequest.requestWithURL_(NSURL.URLWithString_(self.box_url())))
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

    def popoverDidClose_(self, _note):
        self.box_shown(False)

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

    # -- first run and updates -------------------------------------------------------------
    @objc.python_method
    def needs_setup(self) -> bool:
        """The guided setup opens on a first run (setup_flow.needs_setup). Finished setup is never asked again;
        it can be opened from the menu (Set Up Nova...) or Settings."""
        try:
            show = bool((settings_mod.Settings(control.data_dir() / "settings.json").get().get("setup") or {})
                        .get("show_on_first_run", True))
        except Exception:
            show = True
        # Only real use (something the user said, a voiceprint, memory) counts as set up: Nova writes settings.json
        # and an empty nova.db on its first start, so those never hide setup from a new user.
        return setup_flow.needs_setup(control.data_dir(), show_on_first_run=show)

    @objc.python_method
    def refresh_update_items(self):
        try:
            st = update_mod.status()
        except Exception:
            self.update_item.setHidden_(True)
            self.rollback_item.setHidden_(True)
            return
        self.update_item.setHidden_(False)
        can = bool(st.get("can_rollback") and st.get("previous"))
        self.rollback_item.setHidden_(not can)
        if can:
            self.rollback_item.setTitle_(f"Go back to Nova {st['previous']}\u2026")

    @objc.python_method
    def update_loop(self):
        """The opt-in daily check (updates.check_daily): it only tells, in the command box; installing is
        always the user's click. After Nova answers once, the update is confirmed as a good start."""
        confirmed = False
        while not self._stop.wait(60):
            try:
                pass
            except Exception:
                return
            try:
                if not confirmed and self.status.get("ok"):
                    if hasattr(update_mod, "record_start"):
                        update_mod.record_start(True)
                    confirmed = True
                if hasattr(update_mod, "should_check_daily") and update_mod.should_check_daily():
                    r = update_mod.check()
                    if r.get("available"):
                        self.write_update_notice(r)
            except Exception as exc:
                log("update check failed:", type(exc).__name__)
            self._stop.wait(3600)

    @objc.python_method
    def write_update_notice(self, r: dict):
        update_notice.write(control.data_dir(), r)

    def checkUpdates_(self, _sender):
        def work():
            try:
                r = update_mod.check()
            except Exception as exc:
                r = {"ok": False, "error": f"Updates are not available ({type(exc).__name__})."}
            if r.get("available"):
                self.write_update_notice(r)
                AppHelper.callAfter(self.open_box)
            else:
                AppHelper.callAfter(self.alert, "Nova is up to date." if r.get("ok") else
                                    (r.get("error") or "Nova could not check for updates."))
        threading.Thread(target=work, daemon=True).start()

    def rollbackUpdate_(self, _sender):
        try:
            prev = update_mod.status().get("previous")
        except Exception:
            return
        if not self.confirm(f"Go back to Nova {prev}?", "Nova goes back to the version you had before the last "
                            "update. Restart Nova afterwards."):
            return
        r = update_mod.rollback()
        self.alert(r.get("message") or ("Done." if r.get("ok") else "Nothing changed."))

    @objc.python_method
    def alert(self, text: str):
        from AppKit import NSAlert
        a = NSAlert.alloc().init()
        a.setMessageText_("Nova")
        a.setInformativeText_(text)
        NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        a.runModal()

    @objc.python_method
    def confirm(self, title: str, text: str) -> bool:
        from AppKit import NSAlert
        a = NSAlert.alloc().init()
        a.setMessageText_(title)
        a.setInformativeText_(text)
        a.addButtonWithTitle_("Go back")
        a.addButtonWithTitle_("Cancel")
        NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        return a.runModal() == 1000

    def openSettings_(self, _sender):
        self.open_window("settings")

    def openHistory_(self, _sender):
        self.open_window("history")

    def openSetup_(self, _sender):
        self.open_window("setup")

    @objc.python_method
    def refresh_menu(self):
        st = self.status or {}
        running = bool(st.get("ok"))
        listening = running and st.get("listening", True) is not False
        self.info_item.setHidden_(running)
        self.brief_item.setEnabled_(running)
        self.listen_item.setEnabled_(running)
        self.listen_item.setTitle_("Pause listening" if listening or not running else "Resume listening")
        kind = "on" if listening else ("paused" if running else "off")
        active = running and st.get("mode") == "active"
        self.mode_item.setEnabled_(listening)
        self.mode_item.setState_(1 if active and listening else 0)
        if kind != self.icon_kind or active != getattr(self, "mode_active", False):
            self.item.button().setImage_(make_icon(kind))
            self.icon_kind = kind
            self.mode_active = active
            self.item.button().setToolTip_(menu_tooltip(kind, active))

    # -- status polling (background thread) ------------------------------------
    @objc.python_method
    def refresh_status_once(self):
        st = self.send("status", timeout=0.8)
        self.status = st
        AppHelper.callAfter(self.refresh_menu)

    @objc.python_method
    def poll_status(self):
        while not self._stop.is_set():
            try:
                self.refresh_status_once()
            except Exception as exc:
                log("status failed:", exc)
            self._stop.wait(5)

    # -- menu actions ------------------------------------------------------------
    def openNova_(self, _sender):
        self.open_window(None)

    def briefNow_(self, _sender):
        threading.Thread(target=self._bg_command, args=("brief_now",), daemon=True).start()

    def toggleListening_(self, _sender):
        listening = self.status.get("listening", True) is not False
        cmd = "pause_listening" if listening else "resume_listening"
        self.status["listening"] = not listening  # feels instant; the poll corrects it
        self.refresh_menu()
        threading.Thread(target=self._bg_command, args=(cmd,), daemon=True).start()

    def toggleListenMode_(self, _sender):
        want = "passive" if self.status.get("mode") == "active" else "active"
        self.status["mode"] = want  # feels instant; the poll corrects it
        self.refresh_menu()
        threading.Thread(target=lambda: (self.send("listen_mode"), self.refresh_status_once()),
                         daemon=True).start()

    def quitNova_(self, _sender):
        self.send("quit", timeout=2.0)
        self.shutdown()

    @objc.python_method
    def _bg_command(self, cmd):
        reply = self.send(cmd)
        if not reply.get("ok"):
            log("command failed:", cmd, reply)
        self.refresh_status_once()

    # -- commands from Nova (menubar.sock), worker thread --------------------------
    @objc.python_method
    def on_command(self, cmd: dict) -> dict:
        name = cmd.get("cmd")
        if name == "ping":
            return {"ok": True, "port": self.port}
        if name == "open":
            section = cmd.get("section")
            if section is not None and section not in SECTIONS:
                return {"ok": False, "error": f"Unknown section. Use one of: {', '.join(SECTIONS)}."}
            AppHelper.callAfter(self.open_window, section)
            return {"ok": True}
        if name == "close":
            AppHelper.callAfter(self.close_window)
            return {"ok": True}
        if name == "open_box":
            AppHelper.callAfter(self.open_box)
            return {"ok": True}
        if name == "state":
            for k in ("ok", "listening", "state", "mode"):
                if k in cmd:
                    self.status[k] = cmd[k]
            self.status.setdefault("ok", True)
            AppHelper.callAfter(self.refresh_menu)
            if self.srv is not None and cmd.get("state"):
                self.srv.publish("state", {"state": cmd["state"]})
            return {"ok": True}
        if name == "quit":
            AppHelper.callAfter(self.shutdown)
            return {"ok": True}
        return {"ok": False, "error": f"Unknown command {name!r}."}

    # -- window --------------------------------------------------------------------
    @objc.python_method
    def window_url(self, section):
        frag = f"#token={self.token}" + (f"&section={section}" if section else "")
        return f"http://127.0.0.1:{self.port}/?native=1{frag}"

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
        web.loadRequest_(NSURLRequest.requestWithURL_(NSURL.URLWithString_(self.window_url(section))))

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

    # WKNavigationDelegate: keep the window on the local server; open other links in the browser
    def webView_decidePolicyForNavigationAction_decisionHandler_(self, web, action, handler):
        url = action.request().URL()
        if url is not None and url.scheme() == "nova":        # links in the command box
            self.box_link(url.host() or "", str(url.query() or ""))
            handler(0)
            return
        local = url is not None and url.host() in ("127.0.0.1", "localhost") and \
            (url.port() is not None and int(url.port()) == int(self.port))
        if local or url is None or url.scheme() in ("about", "blob", "data"):
            handler(1)  # allow
            return
        if url.scheme() in ("http", "https", "mailto"):
            NSWorkspace.sharedWorkspace().openURL_(url)
        handler(0)  # cancel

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

    # -- shutdown --------------------------------------------------------------------
    @objc.python_method
    def shutdown(self):
        self._stop.set()
        if self.control_server is not None:
            self.control_server.stop()
            self.control_server = None
        if self.srv is not None:
            try:
                self.srv.stop()
            except Exception:
                pass
            self.srv = None
        AppHelper.stopEventLoop()
        os._exit(0)


def parse_size(text: str):
    w, _, h = text.lower().partition("x")
    return int(w), int(h)


def main(argv=None):
    global DEBUG
    ap = argparse.ArgumentParser(description="Nova menu bar item and window")
    ap.add_argument("--fake", action="store_true", help="host the window server with sample data")
    ap.add_argument("--open", action="store_true", help="open the window at start")
    ap.add_argument("--section", choices=SECTIONS, help="section to open with --open")
    ap.add_argument("--size", default=None, help="window size, e.g. 1180x780")
    ap.add_argument("--appearance", choices=("light", "dark"), help="force light or dark (for screenshots)")
    ap.add_argument("--shot", help="debug: save a PNG of the window after it loads")
    ap.add_argument("--shot-delay", type=float, default=2.5)
    ap.add_argument("--quit-after-shot", action="store_true")
    ap.add_argument("--box", action="store_true", help="open the command box at start")
    ap.add_argument("--debug", action="store_true")
    args = ap.parse_args(argv)
    DEBUG = args.debug
    if not args.fake and native.binary():
        native.become_helper()               # the native app has the menu bar item and the window
    args.size_given = bool(args.size)
    args.size = parse_size(args.size) if args.size else (1180, 780)
    if args.shot:
        args.open = True

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    bar = NovaMenuBar.alloc().initWithArgs_(args)
    signal.signal(signal.SIGTERM, lambda *_: AppHelper.callAfter(bar.shutdown))
    AppHelper.callAfter(bar.start)
    AppHelper.runEventLoop(installInterrupt=True)


if __name__ == "__main__":
    main()
