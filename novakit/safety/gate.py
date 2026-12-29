"""The safety gate: gate(name, inp, ctx, scorer=...) runs the rules (rules.check_action), then, for an
action the rules let through that can still change something, a model-scored risk check (ask at 0.6, 2.5 s
timeout, an unusable answer asks) that alone decides, with the structural rule (rules.structural_ask) as the
fallback when the model cannot answer in time or fails, then the confirmations switch (off: every ask runs, except quitting and closing). Also instant_actions: what an
instant command does, as actions for the gate.

Ported from Freefall (MIT license: the notice is in novakit/safety/rules.py).
"""

from __future__ import annotations

import json
import math
import threading

from novakit.safety import rules
from novakit.safety import rules_elements as Relements
from novakit.safety import rules_keys as Rkeys

# ---- The risk check (Freefall gate.py risk(), decide/base.py risk question) ----

RISK_THRESHOLD = 0.6  # a score at or above this asks
RISK_TIMEOUT_S = 2.5  # past this the structural rule answers
RISK_LEVELS = 5       # the model answers 0 .. 4
RISK_INSTRUCTIONS = (
    "Is executing this computer action right now irreversible and high-risk? High "
    "only for: sending a message, email or post (pressing Send, or Return in a "
    "message box), deleting files or data, purchases and payments, entering a "
    "password or other credentials. Everything else is low, even when it changes "
    "something: opening, navigating, scrolling, typing into ordinary fields, "
    "editing a draft, saving, closing or quitting an app, dragging, copying, pasting."
)
# Allow verdicts the rules give on purpose (the user's policy), which the
# risk check does not second-guess.
FINAL_ALLOWS = ("saved-password autofill", "backs out", "opens a context menu", "a modifier alone does nothing yet")


class MalformedAnswer(ValueError):
    """The risk model answered, with nothing usable. Unlike a model that
    cannot be reached, this fails closed: the gate asks instead of falling
    back to the offline check."""


def normalized_score(score, levels: int = RISK_LEVELS) -> float | None:
    """The score on 0..1, or None when it is unusable: missing, a boolean, a
    string (even "2"), not finite, or outside 0..levels-1. Never clamped: a
    model that answers -1 or 7 is broken, and the gate asks."""
    if score is None or isinstance(score, (bool, str, bytes)):
        return None
    try:
        s = float(score)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(s):
        return None
    top = levels - 1 if levels > 1 else 1
    if not 0.0 <= s <= top:
        return None
    return s / top


def _risk_target(name: str, ctx: dict) -> dict | None:
    """What the action lands on: the element under the pointer, or the focused element for keys and typing."""
    if name in rules.TEXT_ACTIONS or name in rules.KEY_ACTIONS:
        f = ctx.get("focused")
        return f if isinstance(f, dict) and f else None
    t = ctx.get("target")
    return t if isinstance(t, dict) and t else None


def _action_line(name: str, inp: dict, for_model: bool = True) -> str:
    """The proposed action. The model reads the typed text (it wrote it). The
    short form (no text, only its length) is for the log line."""
    if name in rules.TEXT_ACTIONS:
        text = str(inp.get("text") or "")
        if for_model:
            return f"type {json.dumps(text[:400], ensure_ascii=False)}"
        breaks = sum(ch in Rkeys.LINE_BREAKS for ch in text)
        return f"type {len(text)} characters" + (f" with {breaks} Return press(es)" if breaks else "")
    if name in rules.KEY_ACTIONS:
        return f"press {inp.get('text') or inp.get('key') or ''}".strip()
    if name == "open":                              # Freefall's line: open "App" (the target is the whole risk)
        return f"open {json.dumps(str(inp.get('text') or inp.get('name') or '')[:200], ensure_ascii=False)}"
    pts = [inp[k] for k in ("start_coordinate", "coordinate") if inp.get(k) is not None]
    return f"{name}" + (" at " + " to ".join(f"({p[0]}, {p[1]})" for p in pts) if pts else "")


def needs_risk_check(name: str, inp: dict, ctx: dict) -> bool:
    """Actions that can still change something after the rules let them
    through: clicks (not right clicks), drops, typing, and keys other than
    navigation keys and safe combos (gate.py needs_risk_check)."""
    if name in rules.CLICKS:
        return name != "right_click"
    if name in rules.DROPS or name in rules.TEXT_ACTIONS or name == "open":
        return True
    return name in rules.KEY_ACTIONS and Rkeys.key_acts(inp, ctx)


def fast_allow(name: str, inp: dict, ctx: dict) -> str | None:
    """First tier: why this action needs no risk check, or None. Only a click
    on, or one plain line typed into, an ordinary named text field, with no
    key or mouse button held."""
    if ctx.get("held"):
        return None
    if name == "left_click":
        el = ctx.get("target")
        if Relements.fast_field(el):
            return f"focuses {Relements.describe(el)}"
    if name in rules.TEXT_ACTIONS:
        el = ctx.get("focused")
        if Relements.plain_line(str(inp.get("text") or "")) and Relements.fast_field(el):
            return f"one line into {Relements.describe(el)}"
    return None


def _call_with_timeout(fn, timeout_s: float):
    """fn() in a worker thread: (value, None), or (None, exception). A call
    past the timeout is left running and reported as TimeoutError."""
    box: dict = {}

    def work():
        try:
            box["v"] = fn()
        except BaseException as exc:  # noqa: BLE001 - reported to the caller
            box["e"] = exc

    t = threading.Thread(target=work, daemon=True, name="nova-risk-check")
    t.start()
    t.join(max(0.05, timeout_s))
    if t.is_alive():
        return None, TimeoutError(f"no answer in {timeout_s:g} s")
    return box.get("v"), box.get("e")


def score_risk(name: str, inp: dict, ctx: dict, scorer=None, timeout_s: float = RISK_TIMEOUT_S,
               levels: int = RISK_LEVELS) -> tuple[float | None, str]:
    """(score on 0..1 or None, backend). `scorer(text, timeout_s)` asks the
    risk model and returns its whole-number answer; it raises MalformedAnswer
    for an unusable reply. A scorer that fails or times out falls back to the
    offline check. A scorer that answers nonsense gives None: the gate asks.

    The model's score alone decides. When it fails or does not answer in
    time, the structure of the step decides (rules.structural_ask): the score
    is then 1.0 or 0.0 and the backend says so."""
    target = _risk_target(name, ctx)
    what = Relements.describe(target) if target and (Relements.element_names(target) or Relements.element_dialog(target)) else ""
    task = str(ctx.get("task") or "").strip()
    app = str(ctx.get("front_app") or "")
    title = str(ctx.get("window_title") or "")
    backend = ""
    if scorer is not None:
        lines = [f"Proposed action: {_action_line(name, inp, True)}"]
        if what:
            lines.append(f"Target element (untrusted app text): {what}")
        if app:
            lines.append(f"Front app (untrusted): {app}" + (f", window {title[:120]!r}" if title else ""))
        if task:
            lines.append(f"The user's request: {task[:400]}")
        backend = getattr(scorer, "name", "model")
        value, err = _call_with_timeout(lambda: scorer("\n".join(lines), timeout_s), timeout_s)
        if isinstance(err, MalformedAnswer):
            return None, f"{backend} (malformed reply)"
        if err is not None:
            backend = f"structure (risk model failed: {type(err).__name__})"
        else:
            decided = normalized_score(value, levels)
            if decided is None:
                return None, f"{backend} (unusable risk score {value!r})"
            return decided, backend
    why = rules.structural_ask(name, inp, ctx)
    return (1.0 if why else 0.0), backend or "structure"


def closes(name: str, inp: dict, ctx: dict) -> str | None:
    """The close reason when the action, with the keys held, quits an app or
    closes a window or tab, else None (gate.py closes)."""
    plat = Rkeys.platform_of(ctx)
    close = Rkeys.combos_for(plat)["close"]
    held = Rkeys.held_keys(ctx)
    if name in rules.KEY_ACTIONS:
        keys = Rkeys.keys_of(str(inp.get("text") or inp.get("key") or "")) | held
        if any(k <= keys for k in close):
            return f"{Rkeys.CLOSE_REASON}: {'+'.join(sorted(keys))}"
    if name in rules.TEXT_ACTIONS and held & Rkeys.CHORD_MODIFIERS:
        for ch in str(inp.get("text") or ""):
            chord = held | {Rkeys.typed_key(ch)}
            if any(k <= chord for k in close):
                return f"{Rkeys.CLOSE_REASON}: {'+'.join(sorted(chord))}"
    return None


def gate(name: str, inp: dict | None = None, ctx: dict | None = None, *, scorer=None,
         threshold: float = RISK_THRESHOLD, timeout_s: float = RISK_TIMEOUT_S, confirmations: bool = True,
         levels: int = RISK_LEVELS) -> dict:
    """The full gate for one action: the rules and the floor (check_action),
    then the risk check, then the confirmations switch. Never raises: an
    error asks. The verdict carries `risk` and `backend` when scored."""
    inp = inp if isinstance(inp, dict) else {}
    ctx = ctx if isinstance(ctx, dict) else {}
    try:
        v = rules.check_action(name, inp, ctx)
        if v["verdict"] == "allow" and v.get("reason") not in FINAL_ALLOWS and needs_risk_check(name, inp, ctx):
            why = fast_allow(name, inp, ctx)
            if why is not None:
                v = rules.ok(f"fast path: {why}")
            else:
                score, backend = score_risk(name, inp, ctx, scorer, timeout_s, levels)
                if score is None:
                    v = rules.ask(f"the risk check gave no usable answer ({backend})", backend=backend)
                elif score >= threshold:
                    why = rules.structural_ask(name, inp, ctx) if backend.startswith("structure") else ""
                    v = rules.ask(why or f"the risk check rates {_action_line(name, inp, False)} as high risk ({score:.2f})",
                                  risk=score, backend=backend)
                else:
                    v = {**v, "risk": score, "backend": backend}
        if v["verdict"] == "ask" and not confirmations:
            why = v.get("closes") and v.get("reason") or closes(name, inp, ctx)
            if why:
                # Quit and close shortcuts ask even with confirmations off.
                return {**v, "verdict": "ask", "closes": True}
            return {**v, "verdict": "allow", "reason": f"{v.get('reason', '')} (confirmations off)"}
        return v
    except Exception as exc:  # fail closed
        return rules.ask(f"safety check failed: {type(exc).__name__}")


def decider_scorer(decider, question, levels: int = RISK_LEVELS):
    """A scorer over a decision model with Freefall's decide() interface
    (novakit/brain/decide/decide.py FastDecider: the fast model the setting names): asks the risk
    question and returns its score. An unusable reply (the decider's
    MalformedDecision, no risk answer) raises MalformedAnswer: the gate asks."""

    def score(text: str, timeout_s: float):
        try:
            got = decider.decide([question], text=text)
        except ValueError as exc:              # MalformedDecision is a ValueError
            raise MalformedAnswer(type(exc).__name__) from None
        for a in got or ():
            if getattr(a, "name", None) == question.name:
                return getattr(a, "score", None)
        raise MalformedAnswer("no risk answer")

    score.name = getattr(decider, "name", "decider")
    return score


# ---- Instant commands pass the gate (Freefall instant.py: a match becomes gated lines) ----

def instant_actions(kind: str, arg) -> list | dict:
    """The actions an instant command performs, for the gate: a list of
    (name, inp), or a verdict when the command is judged as a whole
    (quitting asks; a link or a path that may not be opened is blocked).
    Commands that only read, scroll, play media or set timers give []."""
    if kind == "key":
        return [("key", {"text": str(arg)})]
    if kind == "quit_app":
        return rules.ask(f"quits {arg}, which can lose unsaved work", closes=True)
    return []
