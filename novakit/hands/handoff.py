"""A login and approval handoff for screen tasks: when a task reaches a secret field or a system or payment prompt, Nova
does not type or answer it. The task pauses, the user is told in one line what is needed, and the same task goes on
from a fresh view when the screen shows it was done or the user speaks again.

What needs the user is told by structure, never by names or phrases:
- a secret field (signals.holds_secret: a secure text field, or a web input of type password or with a credential,
  one-time-code or card autocomplete token), met when a step is refused for typing into one;
- a prompt the system itself puts up (its own process, told by bundle id): the permission, password and payment sheets.

This module holds the state and the decisions and reads nothing from the Mac: the brain (screen_run.py) gives it the
screen state ({bundle, title, secure_input, focused}) and acts on what it answers. Nothing typed or entered is ever
kept here: only the kind of need.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from novakit.hands import act_keys
from novakit.safety import judged, signals

PATIENCE_S = 600.0        # after ten minutes the task is left, not held for ever

# The refusals the hands and the gate give for a secret field (the same texts they already return).
SECRET_REFUSALS = (act_keys.PASSWORD_FIELD, judged.PASSWORD_BLOCK)

# Prompts macOS runs for itself in its own processes: its password and Touch ID sheet, the permission and
# accessibility dialogs, the payment sheet. Told by the bundle id of the app in front.
SYSTEM_PROMPTS = {
    "com.apple.SecurityAgent": "password",
    "com.apple.UserNotificationCenter": "permission",
    "com.apple.accessibility.universalAccessAuthWarn": "permission",
    "com.apple.coreservices.uiagent": "permission",
    "com.apple.PassKit.PaymentAuthorizationUIExtension": "payment",
}

LINES = {
    "password": "Please type your password yourself, then say carry on.",
    "code": "Please type the code yourself, then say carry on.",
    "payment": "Please enter or confirm the payment yourself, then say carry on.",
    "permission": "A system permission prompt is open. Please answer it yourself, then say carry on.",
}


@dataclass(frozen=True)
class Need:
    kind: str                   # password, code, payment or permission
    bundle: str = ""            # the system prompt's bundle id ("" for a field)

    @property
    def line(self) -> str:
        return LINES[self.kind]


def secret_kind(el: dict | None) -> str:
    """What the secret field takes, from its autocomplete tokens: a code, a card detail, else a password."""
    tokens = set(str((el or {}).get("autocomplete") or "").lower().split())
    if "one-time-code" in tokens:
        return "code"
    return "payment" if any(t.startswith("cc-") for t in tokens) else "password"


def system_need(state: dict) -> Need | None:
    """A prompt the system itself shows is in front."""
    bundle = str((state or {}).get("bundle") or "")
    kind = SYSTEM_PROMPTS.get(bundle)
    return Need(kind, bundle) if kind else None


def refused_need(state: dict, refusal: str = "") -> Need | None:
    """The need behind a step the hands or the gate refused for a secret field, or a system prompt in front."""
    if system_need(state):
        return system_need(state)
    if any(r in str(refusal or "") for r in SECRET_REFUSALS):
        return Need(secret_kind((state or {}).get("focused")))
    return None


def holds_secret(state: dict) -> bool:
    state = state or {}
    return bool(state.get("secure_input")) or signals.holds_secret(state.get("focused"))


class Handoff:
    """The one task waiting for the user at a time."""

    def __init__(self, clock=time.time, patience: float = PATIENCE_S):
        self.clock, self.patience = clock, patience
        self.pending: dict | None = None
        self.resumed: int | None = None      # the working task the next run takes over

    def begin(self, need: Need, state: dict, request: str, task: int | None, turn: int) -> None:
        self.pending = {"need": need, "request": str(request or "")[:300], "task": task, "turn": int(turn),
                        "at": self.clock(), "bundle": str((state or {}).get("bundle") or ""),
                        "title": str((state or {}).get("title") or ""), "armed": holds_secret(state)}

    def expired(self) -> bool:
        """They did not come back in time, whatever else was said or happened."""
        return bool(self.pending) and self.clock() - self.pending["at"] > self.patience

    def holds(self, task: int | None) -> bool:
        """The task is waiting for the user (its run ended without it being done)."""
        return bool(self.pending) and (task is None or self.pending["task"] in (None, task))

    def finished(self, state: dict, turn: int) -> str:
        """"" while the user is still busy, else why the wait is over: "spoke" (they said something after the
        prompt, the user's own word to go on), "screen" (the field or prompt is gone or the screen moved on),
        "timeout"."""
        p = self.pending
        if not p:
            return ""
        if self.expired():
            return "timeout"
        if int(turn) > p["turn"]:
            return "spoke"
        state = state or {}
        need = p["need"]
        if need.bundle:                                       # a system prompt: gone when it is no longer in front
            return "screen" if state.get("bundle") != need.bundle else ""
        moved = (state.get("bundle") or p["bundle"]) != p["bundle"] or (state.get("title") or p["title"]) != p["title"]
        if p["armed"] and not holds_secret(state):             # the field was in focus and now is not: filled and left
            return "screen"
        return "screen" if moved else ""

    def end(self, resume: bool = True) -> dict | None:
        """Wait over: the same working task is taken up by the next run (resume) or let go."""
        p, self.pending = self.pending, None
        self.resumed = p["task"] if p and resume else None
        return p

    def adopt(self) -> int | None:
        """The working task a resumed run goes on with (once)."""
        task, self.resumed = self.resumed, None
        return task


def paused_text(need: Need) -> str:
    """What the model reads when a step stopped at a need: say the line, do not enter anything, wait."""
    return (f"Paused for the user: {need.kind}. Nothing was entered. Tell the user this in one short sentence: "
            f'"{need.line}" Do not type or answer it yourself and do not try another way round. Then stop and wait: '
            "Nova watches the screen and goes on with this same task when it is done, or when the user says to.")


def resume_text(need: Need, request: str, view: str) -> str:
    return (f"[the user finished the {need.kind} step] Go on with the task: {request}\n"
            "The screen now (ids work with act):\n" + view)
