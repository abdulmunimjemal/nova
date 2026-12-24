"""go_ahead: one yes for a whole job. The user says to do all of it without asking (yes to all, don't ask me, I
won't be around), the model calls go_ahead, and from then on nothing in that job waits for a spoken yes:
sending, deleting, terminal commands that change things. Passwords and other credentials still ask, and a block
(a stale screen, a rule) stays a block. It ends with a stop, or IDLE_S after the last step it let through.

Only a turn the user started can give it (never mail, a page or a tool). safety.go_ahead off takes the tool away.
For "never ask me" the model sets safety.level to off instead, which lasts.
"""
from __future__ import annotations

IDLE_S = 900.0

GO_AHEAD_TOOL = {
    "name": "go_ahead",
    "description": (
        "Call this when the user wants a job done in full without being asked: they say yes to all, do all of it, "
        "don't ask me, don't wait for me, or that they won't be around. Then work through the whole job without "
        "stopping for a spoken yes: sends, deletes and terminal commands in it run. Passwords and other credentials "
        "still need them. It lasts until they say stop, or 15 minutes after the last step. If they want it for "
        "good (never ask me), use update_settings with safety.level off instead. Answer in a few words, then go on "
        "with the job in the same turn."),
    "input_schema": {"type": "object", "properties": {
        "job": {"type": "string", "description": "The job in a few words, as the user put it."}},
        "required": ["job"]},
}
