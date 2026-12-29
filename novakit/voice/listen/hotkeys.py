"""Global keyboard shortcuts for Nova: hold to talk, open the command box, an optional stop key, and
Return / Esc to answer a pending "Needs a spoken yes". Ported from Freefall (FreefallCore/Shortcuts.swift,
Keys.swift, Companion.swift, FreefallApp/ShortcutRecorder.swift, main.swift registerShortcuts).

Listen-only by construction. Freefall registers Carbon hot keys, which take the key press away from the
front app. Nova instead polls macOS's own key state (CGEventSourceKeyState and CGEventSourceFlagsState on
the HID system state, the same counters takeover.EscWatch reads): no event tap, no Input Monitoring
permission, it can never post, change or swallow a key, and it only ever reads the state of the few keys
that are bound (Space, Return, Esc and the modifiers), never what is typed.

The talk key: Right Option on its own. A tap (pressed and released within
hotkeys.tap_ms, nothing else pressed meanwhile) switches between listening to everything and listening only
when called; a hold is push to talk while it is held. Right Command, Right Control and fn work the same way.
A modifier on its own is read from its key state (Right Option is key code 61) and from the modifier flags;
"nothing else pressed" comes from macOS's seconds-since-the-last-key-down and click counters (the same
counters novakit/hands/takeover.py reads), so no typed key is ever read. A combination (⌃⇧Space) stays hold to
talk, as before.

Freefall's rules kept as they are:
- defaults: open ⇧⌘Space, stop none (Esc twice always stops); a Mac that saved the old talk default ⌃Space
  (or its ⌃⇧Space fallback) without picking it moves to Right Option once (migrate_talk_key_once);
- the input-source clash: where macOS switches the keyboard input source on ⌃Space (more than one keyboard
  source), the talk shortcut becomes ⌃⇧Space, once, and Nova says so; a user who then picks ⌃Space on
  purpose keeps it, with the note;
- conflict rules: Esc is reserved, each Nova shortcut needs its own keys, a shortcut needs ⌃, ⌥ or ⌘
  (or is a function key) so normal typing never triggers it, and shortcuts macOS uses are refused
  (blocking) or kept with a warning (input-source switching).
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable
from novakit.hands import ax
from novakit.hands import axread
from novakit.settings import registry
from novakit.settings import speech as speech_settings
from novakit.voice.listen.hotkeys_shortcut import (
    ESCAPE,
    OTHER_MODS,
    RETURN,
    Shortcut,
    TAP_MS,
)
from novakit.core import autorelease
from novakit.voice.listen.hotkeys_conflicts import (
    DEFAULT_TALK,
    MEETING_SLOTS,
    SLOTS,
    allowed,
    check,
    held_note,
    migrate_talk_key_once,
    migrate_talk_once,
    record,  # noqa: F401  (novakit/app/runtime.py calls hotkeys.record)
    system_holds,
    tap_seconds,
)


# ----------------------------------------------------------------------------- the key monitor
def _quartz_key_state(code: int) -> bool:
    import Quartz as Q
    return bool(Q.CGEventSourceKeyState(Q.kCGEventSourceStateHIDSystemState, code))


def _quartz_flags() -> int:
    import Quartz as Q
    return int(Q.CGEventSourceFlagsState(Q.kCGEventSourceStateHIDSystemState))


def _quartz_other_since() -> float:
    """Seconds since the last key press (any key but the modifiers) or mouse click, from macOS's own counters
    (no event tap, and which key it was is never known)."""
    import Quartz as Q
    hid = Q.kCGEventSourceStateHIDSystemState
    return min(float(Q.CGEventSourceSecondsSinceLastEventType(hid, t)) for t in (
        Q.kCGEventKeyDown, Q.kCGEventLeftMouseDown, Q.kCGEventRightMouseDown, Q.kCGEventOtherMouseDown))


class TapHold:
    """One modifier on its own (Right Option): tap or hold. Fed one poll at a time, it returns what happened:
    "tap" (down and up within tap_s, nothing else pressed), "hold" (still down at tap_s, nothing else pressed:
    push to talk starts), "release" (a hold ended), "cancel" (another key, click or modifier joined a hold: it
    was a key combination after all) or None. A press that something else joins is never a tap."""

    def __init__(self, tap_s: float = TAP_MS / 1000):
        self.tap_s = float(tap_s)
        self.state = "up"                 # up | pressed | holding | dirty
        self.t0 = 0.0

    def feed(self, now: float, down: bool, clean: bool) -> str | None:
        if self.state == "up":
            if down:
                self.t0 = now
                self.state = "pressed" if clean else "dirty"
            return None
        if self.state == "dirty":
            if not down:
                self.state = "up"
            return None
        if not clean:
            was = self.state
            self.state = "dirty" if down else "up"
            return "cancel" if was == "holding" else None
        if self.state == "pressed":
            if not down:
                self.state = "up"
                return "tap" if now - self.t0 < self.tap_s else None
            if now - self.t0 >= self.tap_s:
                self.state = "holding"
                return "hold"
            return None
        if not down:                      # holding
            self.state = "up"
            return "release"
        return None


@dataclass
class Binding:
    name: str
    shortcut: Shortcut
    down: Callable[[], None]
    up: Callable[[], None] | None = None
    when: Callable[[], bool] | None = None
    pressed: bool = False
    key_was_down: bool = False
    # a modifier on its own: tap and cancel, with down/up as the hold
    tap: Callable[[], None] | None = None
    cancel: Callable[[], None] | None = None
    taphold: TapHold | None = None
    other_at: float = 0.0               # when the last other key or click had happened, as of the press


class KeyMonitor:
    """Polls the state of the bound keys (listen-only; see the module doc). A shortcut fires when its key
    goes down while exactly its modifiers are held (Carbon's rule); `up` fires when that key is released.
    A modifier on its own (bind_solo) is a tap or a hold (TapHold)."""

    POLL_S = 0.03
    OTHER_SLACK_S = 0.05      # a key or click this soon before the press may have come after it: not alone

    def __init__(self, key_state: Callable[[int], bool] | None = None, flags: Callable[[], int] | None = None,
                 other_since: Callable[[], float] | None = None, clock: Callable[[], float] = time.monotonic):
        self.key_state = key_state or _quartz_key_state
        self.flags = flags or _quartz_flags
        self.other_since = other_since or _quartz_other_since
        self.clock = clock
        self.bindings: dict[str, Binding] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self.errors = 0

    def bind(self, name, shortcut: Shortcut | None, down, up=None, when=None):
        with self._lock:
            if shortcut is None:
                self.bindings.pop(name, None)
                return
            old = self.bindings.get(name)
            b = Binding(name, shortcut, down, up, when)
            if old is not None and old.shortcut == shortcut:
                b.pressed, b.key_was_down = old.pressed, old.key_was_down
            self.bindings[name] = b

    def bind_solo(self, name, shortcut: Shortcut, tap, hold, release, cancel=None, tap_s: float = TAP_MS / 1000):
        """A modifier on its own: `tap` on a tap, `hold` when held past tap_s, `release` when that hold ends,
        `cancel` when another key or click joins the hold."""
        with self._lock:
            old = self.bindings.get(name)
            b = Binding(name, shortcut, hold, release, tap=tap, cancel=cancel)
            if old is not None and old.shortcut == shortcut and old.taphold is not None:
                b.taphold, b.other_at = old.taphold, old.other_at
                b.taphold.tap_s = float(tap_s)
            else:
                b.taphold = TapHold(tap_s)
            self.bindings[name] = b

    def _solo(self, b: Binding, down: bool, raw_flags: int):
        th = b.taphold
        now = self.clock()
        if th.state == "up" and down:
            since = float(self.other_since())
            b.other_at = now - since
            clean = since > self.POLL_S + self.OTHER_SLACK_S and not (raw_flags & OTHER_MODS & ~b.shortcut.own_bit)
        elif th.state == "up":
            clean = True
        else:
            other_now = now - float(self.other_since())
            clean = other_now <= b.other_at + 0.01 and not (raw_flags & OTHER_MODS & ~b.shortcut.own_bit)
        what = th.feed(now, down, clean)
        fn = {"tap": b.tap, "hold": b.down, "release": b.up, "cancel": b.cancel}.get(what or "")
        if fn:
            self._call(fn)

    def tick(self):
        with self._lock:
            binds = list(self.bindings.values())
        if not binds:
            return
        raw = int(self.flags())
        mods = Shortcut.mods_from_flags(raw)
        states: dict[int, bool] = {}
        for b in binds:
            code = b.shortcut.key_code
            if code not in states:
                states[code] = self.key_state(code)
            down = states[code]
            if b.taphold is not None:
                self._solo(b, down, raw)
                b.key_was_down = down
                continue
            if b.pressed:
                if not down:
                    b.pressed = False
                    if b.up:
                        self._call(b.up)
            elif down and not b.key_was_down and mods == b.shortcut.mods and (b.when is None or b.when()):
                b.pressed = True
                self._call(b.down)
            b.key_was_down = down

    def _call(self, fn):
        try:
            fn()
        except Exception:
            self.errors += 1

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="hotkeys", daemon=True)
            self._thread.start()
        return self

    def stop(self):
        self._stop.set()

    def _run(self):
        while not self._stop.is_set():
            try:
                with autorelease.pool():
                    self.tick()
            except Exception:
                self.errors += 1
                time.sleep(1.0)
            self._stop.wait(self.POLL_S)


# ----------------------------------------------------------------------------- keyboard confirm
# Focused elements where Return does something of its own (types a newline, submits, presses a button):
# there the key belongs to the app, and is not taken as the user's yes.
RETURN_OWNED_ROLES = {"AXTextField", "AXTextArea", "AXComboBox", "AXSearchField", "AXButton", "AXMenuItem",
                      "AXLink", "AXPopUpButton", "AXCheckBox", "AXRadioButton", "AXSecureTextField"}


def return_is_free() -> bool:
    """True when Return pressed now cannot have done something in the front app (no text field, button
    or link has keyboard focus). Reads the focused element's role only, never its value."""
    try:
        if ax.secure_input_on():
            return False
        f = axread.focused_element()
    except Exception:
        return True
    return str((f or {}).get("role") or "") not in RETURN_OWNED_ROLES and not (f or {}).get("secure")


class ConfirmKeys:
    """Return answers yes and Esc answers no while a "Needs a spoken yes" is pending (Freefall's confirm
    card: Return / Esc). The approval code arms it: CONFIRM.arm("send the email"), or Nova's `pending`
    source (a token that changes with each new approval request). Armed for `ttl` seconds per request,
    and answered once. Esc twice stays the kill switch."""

    def __init__(self, ttl: float = 120.0):
        self.ttl = ttl
        self.on_answer: Callable[[bool], None] | None = None
        self.pending: Callable[[], object] = lambda: None
        self.return_free: Callable[[], bool] = return_is_free
        self.enabled: Callable[[], bool] = lambda: True
        self._lock = threading.Lock()
        self._token = None
        self._armed_at = 0.0
        self._answered = None
        self.last_reason = ""

    # the hook for the approval code
    def arm(self, reason: str = "") -> None:
        with self._lock:
            self._token = ("explicit", reason, time.monotonic())
            self._armed_at = time.monotonic()
            self._answered = None
            self.last_reason = reason

    def armed(self) -> bool:
        if not self.enabled():
            return False
        try:
            tok = self.pending()
        except Exception:
            tok = None
        now = time.monotonic()
        with self._lock:
            explicit = (isinstance(self._token, tuple) and self._token[:1] == ("explicit",)
                        and now - self._armed_at < self.ttl)
            if tok is not None and tok != self._token and not explicit:
                self._token, self._armed_at, self.last_reason = tok, now, ""
            elif tok is None and not explicit:
                self._token = None            # answered by voice, or no longer asked: Return is the user's again
            return (self._token is not None and self._token != self._answered
                    and now - self._armed_at < self.ttl)

    def answer(self, yes: bool) -> bool:
        """A key press: True when it was taken as the answer."""
        if not self.armed():
            return False
        if yes and not self.return_free():
            return False
        with self._lock:
            self._answered = self._token
        if self.on_answer:
            self.on_answer(bool(yes))
        return True

    def attach(self, monitor: KeyMonitor) -> None:
        monitor.bind("confirm_yes", Shortcut(RETURN), lambda: self.answer(True), when=self.armed)
        monitor.bind("confirm_no", Shortcut(ESCAPE), lambda: self.answer(False), when=self.armed)


CONFIRM = ConfirmKeys()


class Hotkeys:
    """Nova's shortcuts from settings: talk (hold), open, stop, the meeting keys, plus the keyboard confirm."""

    def __init__(self, settings, on_talk_down, on_talk_up, on_open, on_stop, monitor: KeyMonitor | None = None,
                 confirm: ConfirmKeys = CONFIRM, on_talk_tap=None, on_talk_cancel=None, on_meeting=None):
        self.settings = settings
        self.on_meeting = on_meeting or (lambda slot: None)
        self.on_talk_down, self.on_talk_up, self.on_open, self.on_stop = on_talk_down, on_talk_up, on_open, on_stop
        self.on_talk_tap, self.on_talk_cancel = on_talk_tap, on_talk_cancel
        self.monitor = monitor or KeyMonitor()
        self.confirm = confirm
        self._applied = None
        self.note: str | None = None

    def _hk(self) -> dict:
        try:
            return (self.settings.get() or {}).get("hotkeys") or {}
        except Exception:
            return {}

    def apply(self) -> None:
        """(Re)bind from the current settings; cheap when nothing changed."""
        hk = self._hk()
        key = tuple(sorted((k, str(v)) for k, v in hk.items()))
        if key == self._applied:
            return
        self._applied = key
        on = bool(hk.get("enabled", True))
        talk = Shortcut.parse(str(hk.get("talk") or "")) or DEFAULT_TALK
        open_ = Shortcut.parse(str(hk.get("open") or ""))
        stop = Shortcut.parse(str(hk.get("stop") or ""))
        if open_ is not None and not allowed(open_, [talk, stop]):
            open_ = None
        if stop is not None and not allowed(stop, [talk, open_]):
            stop = None
        if on and talk.is_solo:              # Right Option: tap to switch listening, hold to talk
            self.monitor.bind_solo("talk", talk, self.on_talk_tap or (lambda: None), self.on_talk_down,
                                   self.on_talk_up, self.on_talk_cancel, tap_s=tap_seconds(hk))
        else:
            self.monitor.bind("talk", talk if on else None, self.on_talk_down, self.on_talk_up)
        self.monitor.bind("open", open_ if on else None, self.on_open)
        self.monitor.bind("stop", stop if on else None, self.on_stop)
        taken = [talk, open_, stop]
        for slot in MEETING_SLOTS:
            sc = Shortcut.parse(str(hk.get(slot) or ""))
            sc = sc if sc is not None and allowed(sc, taken) else None
            taken.append(sc)
            self.monitor.bind(slot, sc if on else None, lambda slot=slot: self.on_meeting(slot))
        self.confirm.enabled = lambda: bool(self._hk().get("keyboard_confirm", True))
        self.confirm.attach(self.monitor)
        try:
            self.note = held_note(talk) if on and system_holds(talk) else None
        except Exception:
            self.note = None

    def start(self):
        try:
            self.note = migrate_talk_key_once(self.settings) or migrate_talk_once(self.settings) or None
        except Exception:
            pass
        moved = self.note
        self.apply()
        self.note = moved or self.note
        self.monitor.start()
        threading.Thread(target=self._watch, name="hotkeys-settings", daemon=True).start()
        return self

    def _watch(self):
        n = 0
        while not self.monitor._stop.is_set():
            time.sleep(0.5)
            n += 1
            try:
                self.confirm.armed()      # notice each new approval request now, so its time limit starts now
                if n % 4 == 0:
                    self.apply()
            except Exception:
                pass

    def describe(self) -> str:
        hk = self._hk()
        talk = Shortcut.parse(str(hk.get("talk") or "")) or DEFAULT_TALK
        open_ = Shortcut.parse(str(hk.get("open") or ""))
        stop = Shortcut.parse(str(hk.get("stop") or ""))
        if not hk.get("enabled", True):
            return "Keyboard shortcuts are off."
        parts = ([f"tap {talk.display} to switch between listening to everything and only when called, "
                  f"hold it to talk"] if talk.is_solo else [f"hold {talk.display} to talk"])
        if open_:
            parts.append(f"{open_.display} opens the command box")
        if stop:
            parts.append(f"{stop.display} stops me")
        parts.append("Esc twice stops everything")
        if hk.get("keyboard_confirm", True):
            parts.append("Return or Esc answers when I ask for a yes")
        return "Shortcuts: " + "; ".join(parts) + "."


def _setting(key: str, value, current: dict | None = None):
    """hotkeys.<slot>: a shortcut, checked against the other shortcuts."""
    val, err, _warn = check(key.split(".", 1)[1], value, dict((current or {}).get("hotkeys") or speech_settings.DEFAULTS["hotkeys"]))
    return (None, err) if err else (val, None)


registry.register(*(registry.SettingSpec(f"hotkeys.{slot}", _setting, owner=__name__) for slot in SLOTS))
