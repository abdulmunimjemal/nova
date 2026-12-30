"""Control commands behind the menu bar box (ported from Freefall's PopoverView and AppState): the typed command
box, the mic button, Stop, Retry, the live step list and Nova's own permissions.

Nova's on_control hands these commands here. Each runs on the control socket's worker thread and returns fast.

    {"cmd": "ask", "text": "...", "dry_run": false}  typed request: the same path as speech (Nova's main loop)
    {"cmd": "listen", "on": true|false}              the mic button: start listening now, or go back to sleep
    {"cmd": "stop"}                                   Stop: the same as saying "stop"
    {"cmd": "retry"}                                  check the model connection again (one free request)
    {"cmd": "live"}                                   status plus problems and the live step list
    {"cmd": "permissions"}                            Nova's own macOS permissions (no prompt)
"""
from __future__ import annotations

import threading
import time

from novakit.setup import doctor
from novakit.brain.providers import runtime_errors      # the same check for every provider (free where possible)

MAX_TYPED = 2000          # Freefall's type length cap; a request longer than this is refused


def handle(nova, cmd: dict) -> dict:
    c = cmd.get("cmd")
    if c == "ask":
        return ask(nova, cmd.get("text", ""), bool(cmd.get("dry_run")))
    if c == "listen":
        return listen(nova, cmd.get("on", True) is not False)
    if c == "stop":
        return stop(nova)
    if c == "retry":
        return retry(nova)
    if c == "live":
        return live(nova)
    if c == "permissions":
        return {"ok": True, "permissions": doctor.permissions()}
    return {"ok": False, "error": f"Unknown command {c}."}


def typed(text) -> tuple[str, str]:
    """A typed request on one line, and why it cannot be sent ("" when it can)."""
    text = " ".join(str(text or "").split())
    if not text:
        return text, "Type what Nova should do."
    if len(text) > MAX_TYPED:
        return text, "That is too long for one request (2,000 characters at most)."
    return text, ""


def ask(nova, text, dry_run=False) -> dict:
    text, why = typed(text)
    if why:
        return {"ok": False, "error": why}
    hist = getattr(nova, "history", None)
    if hist is not None:
        hist.expect_typed(text, dry_run)
    elif dry_run:
        return {"ok": False, "error": "Dry runs need the task history, which is not running."}
    nova.events.put(("typed", text))
    return {"ok": True, "queued": True, "dry_run": dry_run}


def listen(nova, on: bool) -> dict:
    if getattr(nova, "paused", False):
        return {"ok": False, "error": "Listening is paused. Resume it from the menu first."}
    if not on:
        nova.brain.sleep_requested = True        # they asked for it: until called
        nova.go_to_sleep()
        nova.overlay.state("sleeping")
        return {"ok": True, "awake": False}
    nova.called()                     # the button ends a sleep or a silence, or it would look listening and drop all
    nova.quiet_until = 0.0
    nova.overlay.state("waking")
    if getattr(nova, "ack", None) is not None:
        nova.audio.play(nova.ack)
    nova.overlay.state("listening")
    nova.awake_until = time.time() + nova.follow_up_s()
    nova.listener.show_level = True
    return {"ok": True, "awake": True}


def stop(nova) -> dict:
    """What saying "stop" does: cut speech, stop the task, hide Nova's cursor, keep listening. Uses Nova's own
    stop (the one the stop shortcut runs) so the two never drift apart."""
    own = getattr(nova, "_hotkey_stop", None)
    if callable(own):
        own()
        return {"ok": True}
    nova.stop_note = "stop"
    nova.interrupt.set()
    try:
        nova.audio.flush()
    except Exception:
        pass
    return {"ok": True}


def retry(nova) -> dict:
    """Retry the model connection in the background; the problem clears or stays with a plain reason."""
    def work():
        keys = getattr(nova, "keys", None) or getattr(getattr(nova, "brain", None), "keys", None)
        vendor = str(getattr(keys, "vendor", "") or "anthropic")
        try:
            client = keys.client
        except Exception:
            client = None
        nova.problem("brain", runtime_errors.recheck(vendor, client))
    threading.Thread(target=work, daemon=True).start()
    return {"ok": True, "checking": True}


def live(nova) -> dict:
    with nova._problems_lock:
        problems = list(nova._problems.values())
    hist = getattr(nova, "history", None)
    return {"ok": True, "running": True, "listening": not getattr(nova, "paused", False),
            "state": getattr(nova, "ui_state", "sleeping"), "awake": time.time() < getattr(nova, "awake_until", 0),
            "busy": bool(getattr(nova, "busy", False)), "problems": problems,
            "task": hist.live() if hist is not None else None}
