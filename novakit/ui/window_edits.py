"""Edits made in the window: tag them as made there, and say in plain words why one did not go through."""
from __future__ import annotations


def call_with_source(fn, *args):
    """Call a module method, tagging the change as made in the window when it supports that."""
    try:
        return fn(*args, source="window")
    except TypeError:
        return fn(*args)


def _first_sentence(msg: str, limit: int = 180) -> str:
    msg = msg.strip().split("\n")[0]
    for cut in (". Valid settings", ". Retry", ". Make room", ". Use more"):
        if cut in msg:
            msg = msg.split(cut)[0] + "."
    return msg if len(msg) <= limit else msg[: limit - 3].rstrip() + "..."


def friendly_settings_message(msg: str) -> str:
    low = msg.lower()
    if "already" in low:
        return "Nothing to change."
    text = msg.replace("Nothing changed: ", "")
    return _first_sentence(text) or "Nothing changed."
