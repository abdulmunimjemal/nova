"""The relaxed level's safety check: no word lists. A step's shape says whether it can do anything by itself (press a
control, drop, Return, Space, a shortcut, a command); a judge model then reads the step and the user's request and
decides. It asks when the step enters or sends a credential, or does something hard to undo or that reaches other
people or money which the request did not ask for. No answer asks: it fails closed.

What a step can do is never read from its words here: "Send", "Pay" and "Delete" in any language, and a button that
says none of them but still sends, are all the judge's to read.
"""
from __future__ import annotations

from novakit.safety import relaxed, rules
from novakit.safety import rules_keys as Rkeys
from novakit.safety import rules_elements as Relements

PASSWORD_BLOCK = "typing into a password field is refused: the user types passwords themselves"


def can_act(name: str, inp: dict, ctx: dict) -> bool:
    """True when the step, by its shape, can do something by itself: pressing a control, dropping, Return or Space,
    a shortcut, typed text that presses Return or a chord, a command. Typing alone, scrolling, moving, focusing a
    field and looking cannot."""
    if name in rules.READ_ONLY or name == "copy_region" or name == "right_click":
        return False
    if name in rules.CLICKS:
        target = ctx.get("target") or {}
        if not (Relements.element_names(target) or target.get("role") or Relements.element_dialog(target)):
            return False                                         # nothing known under the point: a board, a canvas
        return str(target.get("role") or "") not in rules.TEXT_ROLES   # a text field only takes the focus
    if name in rules.DROPS or name == "shell":
        return True
    if name in rules.KEY_ACTIONS:
        return Rkeys.key_acts(inp, ctx)
    if name in rules.TEXT_ACTIONS:
        text = str(inp.get("text") or "")
        return Rkeys.has_line_break(text) or Rkeys._tab_then_press(text) or bool(Rkeys.held_keys(ctx) & Rkeys.CHORD_MODIFIERS)
    return True                                                  # anything else is judged


def step_text(name: str, inp: dict, ctx: dict) -> str:
    """The step as a person would say it (relaxed.step_words), with the keys for a key step."""
    words = relaxed.step_words({"reason": ""}, name, inp, ctx)
    if name in rules.KEY_ACTIONS and str(inp.get("text") or inp.get("key") or ""):
        words = f"press {inp.get('text') or inp.get('key')}: " + words
    return words


def verdict(judge, name: str, inp: dict | None, ctx: dict | None, settled=None) -> tuple[dict, bool]:
    """(verdict, lasting) for one step. lasting: the judge found it hard to undo (the caller waits for the user to
    finish speaking before such a step). judge(step_text) -> {"consequential", "asked", "credential"} as
    probabilities, or None when it could not answer. settled(ctx) -> True: the whole screen was judged already, while
    the model read it, and pressing this control commits nothing (no call is made for it)."""
    inp, ctx = inp if isinstance(inp, dict) else {}, ctx if isinstance(ctx, dict) else {}
    try:
        refused = rules._strict(name, inp, ctx)                  # raw coordinates nowhere near a found element
        if refused:
            return refused, False
        if name in rules.TEXT_ACTIONS and rules._is_secure(ctx.get("focused")):
            return rules.block(PASSWORD_BLOCK), False
        if name in rules.TEXT_ACTIONS or name == "shell":       # the relaxed level never weakens these blocks
            why = rules.command_refused(str(inp.get("text") or ""), ctx, wipe=name in rules.TEXT_ACTIONS)
            if why:
                return rules.block(f"shell text that {why}" if name in rules.TEXT_ACTIONS else f"the terminal command {why}"), False
        if name == "document":                                   # paths decide, at every level
            return rules._document(inp, ctx), False
        if name == "open":
            v = rules._open(str(inp.get("text") or inp.get("name") or ""))
            if v["verdict"] != "allow":
                return v, False
        if not can_act(name, inp, ctx):
            return rules.ok("cannot do anything by itself"), False
        if settled is not None and name in rules.CLICKS and settled(ctx):
            return rules.ok("the screen was judged: pressing it commits nothing"), False
        step = step_text(name, inp, ctx)
        got = judge(step) if judge is not None else None
        if not got:
            return rules.ask(f"{step[:120]}: the check could not decide"), True
        heavy = (got.get("consequential") or 0) >= 0.5
        control = name in rules.CLICKS or name in rules.KEY_ACTIONS    # a yes to it may be kept (remembered.py)
        if (got.get("credential") or 0) >= 0.5:
            return rules.ask(f"{step[:120]} gives or sends a password or other credential", control=control,
                             credential=True), True
        if heavy and (got.get("asked") or 0) < 0.5:
            return rules.ask(f"{step[:120]} has consequences the request did not ask for", control=control,
                             repeatable=(got.get("repeatable") or 0) >= 0.5), True
        return rules.ok("judged: " + ("asked for" if heavy else "nothing lasting")), heavy
    except Exception as exc:                                     # a bug here must not let a step through unchecked
        return rules.ask(f"safety check failed: {type(exc).__name__}"), True
