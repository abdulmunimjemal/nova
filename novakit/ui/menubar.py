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
import os
import signal
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import objc  # noqa: E402
from AppKit import (  # noqa: E402
    NSApplication,
    NSApplicationActivationPolicyAccessory,
    NSStatusBar,
    NSVariableStatusItemLength,
    NSWorkspace,
)
from Foundation import NSObject  # noqa: E402
from PyObjCTools import AppHelper  # noqa: E402

from novakit import setting_specs  # noqa: F401  (every area's setting rules: this process may change settings)
from novakit.ui import control  # noqa: E402
from novakit.ui import native  # noqa: E402
from novakit.ui import server as uiserver  # noqa: E402
from novakit.setup import update as update_mod  # noqa: E402
from novakit.ui import update_notice  # noqa: E402
from novakit.ui.menubar_box import MenuBarBox
from novakit.ui.menubar_window import MenuBarWindow
from novakit.ui.menubar_menus import MenuBarMenus
from novakit.ui.menubar_parts import EVENT_LEFT_UP, EVENT_RIGHT_UP, SECTIONS, _ping, log, make_icon


class NovaMenuBar(NSObject, MenuBarMenus, MenuBarWindow, MenuBarBox):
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
        elif not self.args.fake and native.needs_setup():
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
            return self.srv.backend.command({"cmd": cmd}, timeout=timeout)
        return control.send({"cmd": cmd}, timeout=timeout)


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


    def popoverDidClose_(self, _note):
        self.box_shown(False)


    def checkUpdates_(self, _sender):
        def work():
            try:
                r = update_mod.check()
            except Exception as exc:
                r = {"ok": False, "error": f"Updates are not available ({type(exc).__name__})."}
            if r.get("available"):
                update_notice.write(control.data_dir(), r)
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


    def openSettings_(self, _sender):
        self.open_window("settings")

    def openHistory_(self, _sender):
        self.open_window("history")

    def openSetup_(self, _sender):
        self.open_window("setup")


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
