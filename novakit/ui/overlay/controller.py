"""The live companion: takes the checked commands, runs the 60 Hz frame timer while anything is on screen, and puts
the windows away when nothing is. The parts it drives: the cursor, the model's drawings, and the pills and bubble."""
from __future__ import annotations

import os

import objc
from AppKit import NSApplicationDidChangeScreenParametersNotification
from Foundation import NSNotificationCenter, NSObject, NSRunLoop, NSRunLoopCommonModes, NSTimer
from PyObjCTools import AppHelper

from novakit import setting_specs  # noqa: F401  (every area's setting rules: this process may change settings)
from novakit.ui.overlay import drawkit as K
from novakit.ui.overlay.chrome import Chrome
from novakit.ui.overlay.companion_io import log
from novakit.ui.overlay.cursor import FRAME, IDLE_SECONDS, Cursor
from novakit.ui.overlay.drawings import Drawings
from novakit.ui.overlay.paint import now
from novakit.ui.overlay.screens import Screens


class CompanionCallbacks(NSObject):
    """What macOS calls: the frame timer and the change of displays."""

    @objc.python_method
    def attach(self, controller):
        self.controller = controller
        return self

    def tick_(self, _timer):
        try:
            self.controller.step()
        except Exception as exc:  # never let a frame error kill the process
            log("frame error", exc)

    def screensChanged_(self, _note):
        self.controller.screens_changed()


class Controller:
    def __init__(self):
        self.cfg = {"drawing": True, "visible": True, "follow": False, "speed": "normal",
                    "confirm_seconds": K.DEFAULT_CONFIRM, "bubbles": True}      # shared with every part
        self.screens = Screens(lambda event, panel: self.drawings.panel_event(event, panel))
        self.cursor = Cursor(self.screens, self.cfg)
        self.drawings = Drawings(self.screens, self.cfg, self.cursor)
        self.chrome = Chrome(self.screens, self.cfg, self.cursor)
        self.callbacks = CompanionCallbacks.alloc().init().attach(self)
        self.timer = None
        self.last_step = None

    # ---- displays -----------------------------------------------------------------------------------------
    def build(self):
        """Windows for every display, with everything that was on screen drawn again."""
        if not self.screens.rebuild(self.cfg["visible"]):
            return
        self.cursor.rebuilt()
        self.drawings.rebuilt()
        self.chrome.rebuilt()
        log("screens", [(v.name, v.rect, v.scale) for v in self.screens.views])

    def watch_screens(self):
        NSNotificationCenter.defaultCenter().addObserver_selector_name_object_(
            self.callbacks, b"screensChanged:", NSApplicationDidChangeScreenParametersNotification, None)

    def screens_changed(self):
        log("screen parameters changed")
        self.build()
        if self.active():
            self.wake()

    # ---- the frame timer ------------------------------------------------------------------------------------
    def active(self):
        """Something is on screen, or will be."""
        return bool(self.cursor.active() or self.drawings.board.items or self.chrome.active() or self.cfg["follow"])

    def wake(self):
        for v in self.screens.views:
            v.show()
            if self.drawings.board.items:
                v.dshow()
        if self.timer is None:
            self.timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(
                FRAME, self.callbacks, b"tick:", None, True)
            NSRunLoop.currentRunLoop().addTimer_forMode_(self.timer, NSRunLoopCommonModes)

    def sleep(self):
        if self.timer is not None:
            self.timer.invalidate()
            self.timer = None
        for v in self.screens.views:
            v.hide()
        log("asleep")

    def step(self):
        t = now()
        dt = 1.0 / 60 if self.last_step is None else min(0.05, t - self.last_step)
        self.last_step = t
        pointer = self.screens.pointer()
        pose = self.cursor.step(t, dt, pointer, busy=self.chrome.busy())
        self.drawings.step(t, pointer)
        self.cursor.draw(pose)
        self.chrome.place(t, pointer)
        if not self.active():
            self.cursor.rest()
            self.sleep()

    # ---- commands -------------------------------------------------------------------------------------------
    def handle(self, msg):
        """One command, already checked by messages.clean_message."""
        t = now()
        log("cmd", msg)
        match msg["cmd"]:
            case "quit":
                AppHelper.stopEventLoop()
                os._exit(0)
            case "hide":
                self.cursor.hide(t)
            case "clear":
                self.cursor.clear()
            case "settings":
                self.apply_settings(msg)
                self.wake()
            case _ if self.screens.views:
                self._show(msg, t)
                self.cursor.stay_until(t + IDLE_SECONDS)
                self.wake()

    def _show(self, msg, t):
        """The commands that put something on screen, or change what is there."""
        match msg["cmd"]:
            case "point":
                self.cursor.point(msg, t)
            case "click":
                self.cursor.click(msg, t)
            case "typing":
                self.cursor.typing(msg, t)
            case "highlight" | "circle" | "arrow":
                self.cursor.mark(msg, t)
            case "preview":
                self.cursor.preview(msg)
            case "cancel_preview":
                self.cursor.cancel_preview()
            case "draw":
                self.drawings.add(msg["spec"])
            case "move":
                self.drawings.move(msg["id"], msg["el"])
            case "shift":
                self.drawings.shift(msg["id"], msg["dx"], msg["dy"])
            case "dismiss":
                self.drawings.dismiss(msg["id"], msg["by"])
            case "erase":
                self.drawings.erase(msg.get("name"), msg.get("rect"))
            case "clear_drawings":
                self.drawings.clear(msg["by"] == "user")
            case "status":
                self.chrome.set_status(msg["state"], msg.get("text"))
            case "confirm":
                self.chrome.show_confirm(msg)
            case "confirm_done":
                self.chrome.drop_confirm()
            case "bubble":
                self.chrome.show_bubble(msg, t)
            case "notice":
                self.chrome.show_notice(msg, t)

    def apply_settings(self, msg):
        self.cfg.update({k: msg[k] for k in self.cfg if k in msg})
        self.screens.set_drawings_visible(self.cfg["visible"])
        if not self.cfg["drawing"] and self.drawings.board.items:
            self.drawings.clear(False)
        if not self.cfg["bubbles"]:
            self.chrome.drop_bubble()
