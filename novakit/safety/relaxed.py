"""How strict Nova's safety check is, per user: the safety.level setting.

  relaxed   (default) What the user asked for runs without asking: "send Omar a message" presses Send, "delete
            that file" deletes it. Something risky they did not ask for asks once (Return is yes). Passwords
            and credentials always ask. Whether they asked for it is judged by the quick
            model (novakit/brain/safety_glue.py _asked_for), only for a step that would have to ask. Quitting or
            closing an app or a window never asks: an app that would lose something asks itself, and that
            question is answered like any other.
  careful   Nova's earlier behaviour: every send, delete, payment, sign-in, quit or close asks, scored by the risk model.
  off       Nothing asks.
"""
from __future__ import annotations

import re

from novakit.safety import rules
from novakit.safety import rules_elements as Relements

LEVELS = ("relaxed", "careful", "off")
DEFAULT_LEVEL = "relaxed"

def level(settings: dict | None) -> str:
    s = settings or {}
    v = str(s.get("level") or "").strip().lower()
    v = v if v in LEVELS else DEFAULT_LEVEL
    if s.get("confirmations") is False and v != "careful":
        return "off"                        # the older switch, still honoured
    return v


def asked_for(verdict: dict, name: str, inp: dict, ctx: dict, asked) -> bool:
    """True when the user's own request asked for the risky thing this verdict asks about, as judged by asked(request, step).
    Passwords and other credentials are never judged: they always ask."""
    task = str(ctx.get("task") or "")
    if not task or asked is None or credential(verdict, name, inp, ctx):
        return False
    return bool(asked(task, step_words(verdict, name, inp, ctx)))


def credential(verdict: dict, name: str, inp: dict, ctx: dict) -> bool:
    """True when the step is about a password or another credential: those always ask. Read from structure, never
    from words: the judge marked the verdict (judged.py), or the field the step lands on is a secure one (a secure
    text field, an input of type password, a one-time-code or card autocomplete, or macOS secure input)."""
    ctx = ctx or {}
    return bool(verdict.get("credential") or ctx.get("secure_input")
                or any(rules._is_secure(ctx.get(k)) for k in ("target", "focused")))


def step_words(verdict: dict, name: str, inp: dict, ctx: dict) -> str:
    """The step as a person would say it: what is done to which control, in which app and window, with which words. The verdict's
    reason only where no named control is: "can send, delete, pay or sign in" would say more than the step does."""
    target, app = ctx.get("target"), str(ctx.get("front_app") or "")
    title = (Relements.own_name(target) or str(target.get("name") or "")) if isinstance(target, dict) else ""
    if title:
        role = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", str(target.get("role") or "element").removeprefix("AX")).lower()
        dialog = Relements.element_dialog(target)
        near = str(target.get("near") or "")
        step = f'{name.removeprefix("left_").replace("_", " ")} the {role} "{title[:80]}"' + (f' in the dialog "{dialog[:200]}"' if dialog else "") \
            + (f' under "{near[:160]}"' if near and near != title else "") \
            + (f' (its form has {str(target.get("filled"))[:300]})' if target.get("filled") else "")
    else:
        step = "; ".join(w for w in (str(verdict.get("reason") or ""), str(inp.get("key") or ""), name.replace("_", " ")) if w)
    typed = str(inp.get("text") or ctx.get("last_typed") or "")[:200]
    page = target.get("page") if isinstance(target, dict) else ""     # a web control's own page says more than its window
    window = str(page or ctx.get("window_title") or "")[:80]
    return step + (f" in {app}" if app else "") + (f', window "{window}"' if window else "") + (f", with the words: {typed}" if typed else "")


def apply(verdict: dict, name: str, inp: dict, ctx: dict, lvl: str, asked=None) -> dict:
    """The last word on a rules verdict (gate.py) below the careful level: quitting or closing never asks (the app
    itself asks if something would be lost), and what the user asked for runs. Credentials always ask and a block
    stays a block. The relaxed level judges its own steps (judged.py); it comes here only for instant commands."""
    if verdict.get("verdict") != "ask" or lvl == "careful":
        return verdict
    if verdict.get("closes") and not credential(verdict, name, inp, ctx):
        return {**verdict, "verdict": "allow", "closes": False,
                "reason": f"{verdict.get('reason', '')} (the app itself asks if something would be lost)"}
    if asked_for(verdict, name, inp, ctx, asked):
        return {**verdict, "verdict": "allow", "reason": f"{verdict.get('reason', '')} (you asked for it)"}
    return verdict
