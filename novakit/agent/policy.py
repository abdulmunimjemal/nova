"""ToolPolicy: the one check of what a turn may do with a tool.

Every tool has an effect, what it changes. A turn from the user may use every effect (the task is the yes). A turn that
did not come from the user (a guide that ended on its own, a task from another program, Nova's first talk) may only
read or show something. A tool declared without an effect counts as acting, so a new tool is refused to those turns until
its declaration says what it does: the table names what each tool does, never a list of what is forbidden.
"""
from __future__ import annotations

from novakit.agent.toolreg import EFFECTS as EFFECTS_DECLARED
from novakit.core import user as user_profile
from novakit.core.types import FROM_USER, NO_TURN, Origin, Turn

EFFECTS = ("read", "memory_write", "memory_forget", "settings", "schedule", "act", "send")


# What each tool does is declared with the tool (novakit/brain/tools.py): the table is filled from those declarations.
TOOL_EFFECTS = EFFECTS_DECLARED
# Tools whose result is private to the turn: the conversation archive keeps only that they ran, never what they returned.
PRIVATE_RESULTS = frozenset({"recent_notifications"})
COMPUTER_READS = frozenset({"screenshot", "zoom", "cursor_position", "wait"})   # the computer tool's actions that only look


def effect(name: str, inp: dict | None = None) -> str:
    e = TOOL_EFFECTS.get(name, "act")
    return e(inp if isinstance(inp, dict) else {}) if callable(e) else e


class ToolPolicy:
    """allows: origin -> the effects a turn from there may use."""

    def __init__(self, allows: dict[Origin, frozenset] | None = None):
        self.allows_by_origin = allows or {o: frozenset(EFFECTS) if o in FROM_USER else frozenset({"read"})
                                           for o in Origin}

    def allows_effect(self, what: str, turn: Turn | None) -> bool:
        return what in self.allows_by_origin.get((turn or NO_TURN).origin, frozenset())

    def allows(self, name: str, inp: dict | None, turn: Turn | None) -> bool:
        return self.allows_effect(effect(name, inp), turn)


POLICY = ToolPolicy()


def refusal() -> str:
    return f"Refused: this turn did not come from {user_profile.name()}. Ask them first."


def refused(brain, name: str, inp: dict | None) -> str:
    """The refusal when this turn of the brain may not make this call; else ""."""
    return "" if POLICY.allows(name, inp, getattr(brain, "turn", None)) else refusal()
