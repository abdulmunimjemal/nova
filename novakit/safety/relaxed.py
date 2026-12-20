"""How strict Nova's safety check is, per user: the safety.level setting.

  relaxed   (default) What the user asked for runs without asking: "send Omar a message" presses Send, "delete
            that file" deletes it. Something risky they did not ask for asks once (Return is yes). Passwords
            and credentials always ask. Whether they asked for it is judged by the quick
            model (novakit/brain/safety_glue.py _asked_for), only for a step that would have to ask.
  careful   Nova's earlier behaviour: every send, delete, payment or sign-in asks, scored by the risk model.
  off       Nothing asks, except quitting or closing an app the user did not ask to quit or close, and signing.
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


_READ_CMDS = {"clear", "cd", "ls", "pwd", "cat", "head", "tail", "wc", "echo", "grep", "rg", "which", "date", "whoami",
              "df", "du", "uptime", "tree", "file", "stat", "find", "less", "more", "sw_vers", "uname", "env"}
_READ_GIT = {"log", "status", "diff", "show", "branch", "remote", "blame", "shortlog", "describe", "rev-parse", "tag"}
_UNSAFE_SHELL = re.compile(r"[>`]|\$\(|<\(|\bsudo\b|-delete\b|-exec\b|-execdir\b|-ok\b|--output\b|\benv\s+\w+=")


def read_only_command(text: str) -> bool:
    """A terminal command that only reads: every part (split on && ; | and newlines) starts with a reading
    command (git only with a reading subcommand), with no redirect, command substitution, sudo, or find
    -exec/-delete. Anything else is not read-only."""
    t = str(text or "").strip()
    if not t or _UNSAFE_SHELL.search(t):
        return False
    for part in re.split(r"&&|\|\||[;|\n\r]", t):
        words = part.split()
        if not words:
            continue
        cmd = words[0]
        if cmd == "git":
            sub_ = next((w for w in words[1:] if not w.startswith("-")), "")
            if sub_ not in _READ_GIT or (sub_ in ("branch", "tag", "remote") and len(words) > 2
                                         and not all(w.startswith("-") for w in words[2:])):
                return False
        elif cmd not in _READ_CMDS:
            return False
    return True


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
    what = [str(verdict.get("reason") or ""), _target_names(ctx.get("target")), str(inp.get("key") or ""), name]
    if not task or asked is None or any(_ALWAYS_ASK.search(w) for w in what):
        return False
    return bool(asked(task, step_words(verdict, name, inp, ctx)))


def step_words(verdict: dict, name: str, inp: dict, ctx: dict) -> str:
    """The step as a person would say it: what is done to which control, in which app and window, with which words. The verdict's
    reason only where no named control is: "can send, delete, pay or sign in" would say more than the step does."""
    target, app = ctx.get("target"), str(ctx.get("front_app") or "")
    title = (rules.own_name(target) or str(target.get("name") or "")) if isinstance(target, dict) else ""
    if title:
        role = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", str(target.get("role") or "element").removeprefix("AX")).lower()
        dialog = rules.element_dialog(target)
        step = f'{name.removeprefix("left_").replace("_", " ")} the {role} "{title[:80]}"' + (f' in the dialog "{dialog[:200]}"' if dialog else "")
    else:
        step = "; ".join(w for w in (str(verdict.get("reason") or ""), str(inp.get("key") or ""), name.replace("_", " ")) if w)
    typed = str(inp.get("text") or ctx.get("last_typed") or "")[:200]
    window = str(ctx.get("window_title") or "")[:80]           # "Send" in a browser says nothing; on which page does
    return step + (f" in {app}" if app else "") + (f', window "{window}"' if window else "") + (f", with the words: {typed}" if typed else "")


def _target_names(t) -> str:
    if not isinstance(t, dict):
        return ""
    return " ".join(str(t.get(k) or "") for k in ("name", "title", "label", "description", "id", "dialog"))


def apply(verdict: dict, name: str, inp: dict, ctx: dict, lvl: str, asked=None) -> dict:
    """relaxed lets through an ask for what the user asked for (never credentials). A block stays a block."""
    if verdict.get("verdict") != "ask" or lvl == "careful":
        return verdict                          # careful asks as before
    if lvl == "off":                            # off still asks for quitting or closing, unless the user asked for it
        return {**verdict, "verdict": "allow", "reason": f"{verdict.get('reason', '')} (you asked for it)"} \
            if asked_for(verdict, name, inp, ctx, asked) else verdict
    reason = str(verdict.get("reason") or "")
    if reason.startswith("Return runs the typed command") and read_only_command((inp or {}).get("text", "")):
        return {**verdict, "verdict": "allow", "reason": reason + " (relaxed: a command that only reads)"}
    if reason.startswith("Return runs the command") and read_only_command((ctx or {}).get("last_typed", "")):
        return {**verdict, "verdict": "allow", "reason": reason + " (relaxed: the typed command only reads)"}
    if reason.startswith("the risk check rates") and not _ALWAYS_ASK.search(reason):
        # Only the risk score asked (no rule named a send, delete, payment or sign in): relaxed trusts the task.
        return {**verdict, "verdict": "allow", "reason": reason + " (relaxed: a risk score alone does not ask)"}
    if asked_for(verdict, name, inp, ctx, asked):
        return {**verdict, "verdict": "allow", "reason": f"{verdict.get('reason', '')} (you asked for it)"}
    return verdict
