"""Act: what Nova does on the Mac: keyboard layout, the companion cursor and guide, notices, the accessibility
permission, the kill switch, the screen server for other agents, and the looks at services the user connected."""

import subprocess
import threading
import time
from novakit.core.log import log
from novakit.hands import ax
from novakit.hands import computer
from novakit.hands import guide as guide_mod
from novakit.hands import kblayout
from novakit.hands import notices as notices_mod
from novakit.hands import screen_run
from novakit.hands import wire as handswire
from novakit.integrations import delegate, mcp_server  # other agents use Nova's screen (off unless mcp.enabled)
from novakit.integrations import service_accounts  # what the user connected to programs of theirs
from novakit.platform.mac.notify import notify
from novakit.speech.gate import Say, SayKind
from novakit.settings import drawing as drawing_settings
from novakit.ui import companion_wiring
from novakit.app import notice_wiring
from novakit.ui.overlay_state import NullOverlay, StateTap
try:
    from novakit.ui.overlay.client import Overlay
except Exception:  # overlay not built yet
    Overlay = None
try:
    from novakit.ui.overlay.companion_client import Companion
except Exception:
    Companion = None


def setup_overlay(nova) -> None:
    """The mascot overlay, wrapped so the window and menu bar follow its state."""
    nova.overlay = NullOverlay()
    if Overlay and not nova.args.no_overlay:
        try:
            nova.overlay = Overlay(on_event=nova._overlay_event,
                                   debug_capturable=screen_run.own_windows_on())   # capture.own_windows
        except Exception as e:
            log(f"(overlay unavailable: {e})")
    nova.ui_state = "sleeping"
    nova.overlay = StateTap(nova.overlay, nova._publish_state)
    nova.overlay.state("sleeping")

def follow_look(overlay, settings) -> None:
    """The mascot gets its look now, and again whenever a mascot setting or the voice changes (an avatar may follow
    it), by voice or in a window."""
    def send(snap):
        overlay.look(drawing_settings.mascot_look(snap))
    send(settings.snapshot())
    settings.subscribe("mascot", send)
    settings.subscribe("voice.name", send)

def setup_keyboard_layout(nova) -> None:
    """The keyboard layout is read on the main thread only (Text Input Sources)."""
    try:
        kblayout.refresh()          # the keyboard layout is read on the main thread only (Text Input Sources)
    except Exception:
        pass
    nova._kb_checked = time.monotonic()

def start_notices(nova) -> None:
    """What other apps notified, read on the clockwork, and the watch over them."""
    def note_cfg() -> dict:
        return nova.brain.settings.snapshot().get("notifications") or {}
    notices_mod.start(nova.clockwork, lambda: bool(note_cfg().get("read", True)),
                      lambda: (min(int(note_cfg().get("context_items", 30)), 30) if note_cfg().get("context", True) else 30,
                               min(int(note_cfg().get("context_minutes", 60)), 60) * 60 if note_cfg().get("context", True) else 300))
    nova.notice_watch = notice_wiring.start(nova)

def setup_companion(nova) -> None:
    """The companion cursor, the guide, and the drawings."""
    nova.companion = None
    if Companion and not nova.args.no_overlay:
        try:
            nova.companion = Companion(debug_capturable=screen_run.own_windows_on())
            nova.brain.fast.companion = nova.companion
            nova.brain.guide = guide_mod.Guide(nova.brain.fast, nova.companion,
                                               say=lambda t: nova.events.put(("offer", Say(t, SayKind.GUIDE))),
                                               on_done=lambda r: nova.events.put(("guide_done", {**r, "at": time.time()})))
        except Exception as e:
            log(f"(companion cursor unavailable: {e})")
    nova.wiring = None                 # drawings, answer card, pills and bubble (novakit/ui/companion_wiring.py)
    if nova.companion:
        try:
            nova.wiring = nova.brain.wiring = companion_wiring.attach(nova)
        except Exception as e:
            log(f"(drawings unavailable: {e})")

def start_scans(nova) -> None:
    """Background looks: the web accessibility trees and the services the user connected."""
    threading.Thread(target=nova._enable_web_ax, daemon=True).start()
    threading.Thread(target=nova._learn_services, daemon=True, name="nova-services-scan").start()

def ask_accessibility(nova) -> None:
    """Setup asks for it at its own step; otherwise ask now for the mouse and keyboard."""
    if not computer.can_post_events() and not nova._setup_pending():   # setup asks for it at its own step
        computer.request_post_events()
        subprocess.run(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"])
        notify("Nova needs one switch", "In Accessibility, turn on Nova so I can use the mouse and keyboard.")
        log("(asked for Accessibility so Nova can use the mouse and keyboard)")

def wire_hands(nova) -> None:
    """The kill switch (Esc twice) runs from launch; started once the event queue and interrupt exist."""
    # Started last, once the event queue, interrupt and wiring they use exist. Each stays off unless its
    # setting is on (mcp.enabled); the kill switch (Esc twice) runs from launch.
    try:
        handswire.wire(nova.brain)
    except Exception as e:
        log(f"(kill switch unavailable: {type(e).__name__})")

def attach_mcp(nova) -> None:
    """The live session slot and the optional server for other agents; it never stops Nova from starting."""
    nova.live_session = None
    nova._live_armed, nova._live_retry_at = True, 0.0
    try:
        nova.mcp = mcp_server.attach(nova, log)
    except Exception as e:                 # an optional server never stops Nova from starting
        nova.mcp = None
        log(f"(MCP server unavailable: {type(e).__name__})")


class ActMixin:
    def _front_view(self):
        try:
            return self.brain.fast.see(max_items=70)
        except Exception:
            return None
    def _enable_web_ax(self):
        """Chrome, Slack and other Chromium apps build their page accessibility tree only when asked."""
        try:
            from AppKit import NSWorkspace
            for a in NSWorkspace.sharedWorkspace().runningApplications():
                bid = str(a.bundleIdentifier() or "")
                if any(k in bid for k in ("chrome", "Chrome", "slack", "Slack", "electron", "VSCode", "notion",
                                          "Notion", "discord", "brave", "Brave", "edgemac", "whatsapp", "Cursor")):
                    ax.enable_web_ax(int(a.processIdentifier()))
        except Exception:
            pass

    def _connections(self, do: str) -> dict:
        services = delegate.get(self.brain).services
        if do == "look":
            services.look_again()
        elif do == "due" and not services.scanning:
            threading.Thread(target=self._learn_services, daemon=True, name="nova-services-scan").start()
        return {"ok": True, "looking": do != "status" or services.scanning}

    def _learn_services(self):
        """Which services the user connected to a program of theirs, so Nova uses those and asks for no sign-in of its own.
        Looked at once and kept; only a place that changed is looked at again."""
        try:
            rows = delegate.get(self.brain).services.scan()
            if rows:
                log(f"  (their services: {service_accounts.summary(rows)})")
        except Exception as e:
            log(f"  (their services are unknown: {type(e).__name__})")

    def _cmd_connections(self, cmd: dict) -> dict:
        """What they connected in other programs: status | due (what was not looked at) | look (all)."""
        return self._connections(str(cmd.get("do") or "status"))
