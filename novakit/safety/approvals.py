"""One spoken yes per action: Approvals holds the one action waiting for it (60 s, dropped by a stop), and
step_key, match_step and action_key name an action or act step for its approval.

Ported from Freefall (MIT license: the notice is in novakit/safety/rules.py).
"""

from __future__ import annotations

import json
import time

from novakit.safety import rules_keys as Rkeys

# ---- One spoken yes per action (Freefall dispatch.py confirm, test_stop_before_send.py) ----

APPROVAL_EXPIRES_S = 60.0  # no answer within a minute counts as no


class Approvals:
    """The one action waiting for a spoken yes. Each action is asked about
    on its own; the yes must be the user's next utterance, clear, and come
    within APPROVAL_EXPIRES_S of the question; a stop drops it, so a yes
    after a stop approves nothing."""

    def __init__(self, expires_s: float = APPROVAL_EXPIRES_S, clock=time.time):
        self.expires_s = expires_s
        self.clock = clock
        self.pending: dict | None = None

    def ask(self, key: str, reason: str, turn: int, payload=None, heard=None) -> None:
        """heard(yes): called once: True for the clear yes `answer` accepts, False for other words or a stop."""
        self.pending = {"key": key, "reason": reason, "turn": int(turn), "at": self.clock(), "payload": payload,
                        "heard": heard}

    def _heard(self, yes: bool) -> None:
        heard = self.pending.pop("heard", None) if self.pending else None
        if heard:
            heard(yes)

    def note(self, turn: int, yes: bool) -> None:
        """The user's utterance number `turn`: their next words after the question, when not a clear yes, are a no."""
        if self.pending and turn == self.pending["turn"] + 1 and not self.expired() and not yes:
            self._heard(False)

    def drop(self) -> None:
        self._heard(False)
        self.pending = None

    def expired(self, now: float | None = None) -> bool:
        p = self.pending
        return bool(p) and (self.clock() if now is None else now) - p["at"] > self.expires_s

    def answer(self, keys, turn: int, yes: bool, said_at: float | None = None) -> str | None:
        """The approved key when `keys` holds the pending one and the user's
        utterance number `turn` (said at `said_at`) is a clear yes to it (novakit/brain/decide/orders.py),
        given right after the question; else None. A pending approval that
        expired, or that a later utterance passed by, is dropped."""
        p = self.pending
        if not p:
            return None
        said_at = self.clock() if said_at is None else said_at
        if said_at - p["at"] > self.expires_s or turn > p["turn"] + 1:
            self.pending = None
            return None
        if turn != p["turn"] + 1 or not yes:
            self.note(turn, yes)
            return None
        keys = [keys] if isinstance(keys, str) else list(keys or ())
        if p["key"] not in keys:
            return None
        self._heard(True)
        self.pending = None
        return p["key"]


def step_key(step: dict | None) -> str:
    """The identity of one act step for its approval: what it does and to
    what, without the cosmetic label, the expected result or a model-set approved flag."""
    if not isinstance(step, dict):
        return ""
    s = {k: v for k, v in step.items() if k not in ("approved", "label", "expect")}
    if str(s.get("do") or s.get("action") or "") == "key":
        s["keys"] = str(s.get("keys") or s.get("text") or "")
        s.pop("text", None)
    return "step:" + json.dumps(s, sort_keys=True, default=str, ensure_ascii=False)


def match_step(steps: list, asked: dict | None) -> int | None:
    """The index of the step in `steps` that `asked` (the copy the gate saw,
    with keys joined to held ones or normalized) stands for, or None."""
    if not isinstance(asked, dict):
        return None
    want = step_key(asked)
    for i, st in enumerate(steps or []):
        if isinstance(st, dict) and step_key(st) == want:
            return i
    ident = ("do", "action", "id", "x", "y", "to", "to_text", "button")
    asked_keys = Rkeys.keys_of(str(asked.get("keys") or asked.get("key") or asked.get("text") or ""))
    for i, st in enumerate(steps or []):
        if not isinstance(st, dict) or any(st.get(k) != asked.get(k) for k in ident):
            continue
        do = str(st.get("do") or st.get("action") or "")
        if do in ("key", "hold"):
            own = Rkeys.keys_of(str(st.get("keys") or st.get("key") or st.get("text") or ""))
            if not own or not own <= asked_keys:
                continue
        return i
    return None


def action_key(name: str, inp: dict | None) -> str:
    """The identity of one computer-use action for its approval."""
    return f"action:{name}:" + json.dumps(inp or {}, sort_keys=True, default=str, ensure_ascii=False)
