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

LEVELS = ("relaxed", "careful", "off")
DEFAULT_LEVEL = "relaxed"

# The kinds of risky thing a control on the screen can be (remembered.py keeps a yes for one of these).
FAMILIES = {
    "send": r"send|sent|resend|repl|forward|publish|post|tweet|share",
    "submit": r"submit",                    # apart from send: a form goes to its page, not to a person
    "delete": r"delet|remov|eras|trash|uninstall|clear|drop",
    "pay": r"buy|purchas|pay|checkout|order|transfer|wire|subscri",
    "signin": r"sign[\s-]*in|log[\s-]*in|login",
    "close": r"quit|close",
}
_ALWAYS_ASK = re.compile(r"password|passcode|passphrase|credential|api key|secret key|private key", re.I)


def level(settings: dict | None) -> str:
    s = settings or {}
    v = str(s.get("level") or "").strip().lower()
    v = v if v in LEVELS else DEFAULT_LEVEL
    if s.get("confirmations") is False and v != "careful":
        return "off"                        # the older switch, still honoured
    return v


def screen_words(family: str) -> str:
    return FAMILIES[family]


def families(text: str) -> set[str]:
    """Every family with a word in `text`."""
    return {f for f in FAMILIES if re.search(rf"\b(?:{screen_words(f)})", text, re.I)}


def asked_for(verdict: dict, name: str, inp: dict, ctx: dict, asked) -> bool:
    """True when the user's own request asked for the risky thing this verdict asks about, as judged by asked(request, step).
    Passwords and other credentials are never judged: they always ask."""
    task = str(ctx.get("task") or "")
    if not task or asked is None or credential(verdict, name, inp, ctx):
        return False
    return bool(asked(task, step_words(verdict, name, inp, ctx)))


def credential(verdict: dict, name: str, inp: dict, ctx: dict) -> bool:
    """True when the step is about a password or another credential: those always ask."""
    what = [str(verdict.get("reason") or ""), _target_names((ctx or {}).get("target")), str((inp or {}).get("key") or ""), name]
    return any(_ALWAYS_ASK.search(w) for w in what)


def step_words(verdict: dict, name: str, inp: dict, ctx: dict) -> str:
    """The step as a person would say it: what is done to which control, in which app and window, with which words. The verdict's
    reason only where no named control is: "can send, delete, pay or sign in" would say more than the step does."""
    target, app = ctx.get("target"), str(ctx.get("front_app") or "")
    title = (rules.own_name(target) or str(target.get("name") or "")) if isinstance(target, dict) else ""
    if title:
        role = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", str(target.get("role") or "element").removeprefix("AX")).lower()
        dialog = rules.element_dialog(target)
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


def _target_names(t) -> str:
    if not isinstance(t, dict):
        return ""
    return " ".join(str(t.get(k) or "") for k in ("name", "title", "label", "description", "id", "dialog"))


def apply(verdict: dict, name: str, inp: dict, ctx: dict, lvl: str, asked=None) -> dict:
    """relaxed lets through an ask for what the user asked for (never credentials). A block stays a block."""
    if verdict.get("verdict") != "ask" or lvl == "careful":
        return verdict                          # careful asks as before
    if verdict.get("closes") and not credential(verdict, name, inp, ctx):
        return {**verdict, "verdict": "allow", "closes": False,
                "reason": f"{verdict.get('reason', '')} (the app itself asks if something would be lost)"}
    if lvl == "off":                            # off still asks for quitting or closing, unless the user asked for it
        return {**verdict, "verdict": "allow", "reason": f"{verdict.get('reason', '')} (you asked for it)"} \
            if asked_for(verdict, name, inp, ctx, asked) else verdict
    reason = str(verdict.get("reason") or "")
    if reason.startswith("Return runs the typed command") and rules.read_only_command((inp or {}).get("text", "")):
        return {**verdict, "verdict": "allow", "reason": reason + " (relaxed: a command that only reads)"}
    if reason.startswith("Return runs the command") and rules.read_only_command((ctx or {}).get("last_typed", "")):
        return {**verdict, "verdict": "allow", "reason": reason + " (relaxed: the typed command only reads)"}
    if reason.startswith("the risk check rates") and not _ALWAYS_ASK.search(reason):
        # Only the risk score asked (no rule named a send, delete, payment or sign in): relaxed trusts the task.
        return {**verdict, "verdict": "allow", "reason": reason + " (relaxed: a risk score alone does not ask)"}
    if asked_for(verdict, name, inp, ctx, asked):
        return {**verdict, "verdict": "allow", "reason": f"{verdict.get('reason', '')} (you asked for it)"}
    return verdict
