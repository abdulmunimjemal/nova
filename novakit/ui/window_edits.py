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


def friendly_memory_message(msg: str) -> str:
    low = msg.lower()
    if "already remembered" in low:
        return "Nova already remembers that."
    if "is full" in low or "over its limit" in low:
        return "This part of memory is full. Remove or shorten a note first."
    if "chars" in low and ("keep" in low or "under" in low):
        return "That note is too long. Keep it to one short fact."
    if low.startswith("not saved:"):
        return _first_sentence(msg)
    if "matches" in low and "different entries" in low:
        return "That text matches more than one note."
    if "no entry" in low:
        return "That note has changed since you opened it. The list is refreshed."
    return _first_sentence(msg.replace("Nothing changed: ", "").replace("Nothing saved: ", "")) or \
        "Nothing changed."


def friendly_settings_message(msg: str) -> str:
    low = msg.lower()
    if "already" in low:
        return "Nothing to change."
    text = msg.replace("Nothing changed: ", "")
    return _first_sentence(text) or "Nothing changed."
