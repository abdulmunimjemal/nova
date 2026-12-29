"""The one declaration of each tool: its schema (what the model sees), its handler (what runs) and its effect (what it
changes, which ToolPolicy checks). TOOLS, the dispatch of Brain._run_tool and policy.TOOL_EFFECTS are all read from
here, so adding a tool is one `declare` call (novakit/brain/tools.py). This module imports nothing of Nova's own, so
every module may use it.

An effect is a word of policy.EFFECTS, or a function of the call's input for a tool that only reads for some actions.
A tool declared without an effect counts as acting. A handler is called as handler(brain, inp)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

Effect = str | Callable[[dict], str]


@dataclass(frozen=True)
class Declared:
    name: str
    schema: dict | None          # None: a name the model may call but is never offered (the provider's own search)
    handler: Callable[[Any, dict], Any]
    effect: Effect
    port: bool = False           # run before the screen checks, by the screen task's own tools (screen_run.run_port_tool)


DECLARED: dict[str, Declared] = {}
EFFECTS: dict[str, Effect] = {}          # name -> effect, as policy.TOOL_EFFECTS


def schema(name, description, props=None, required=None, strict=True) -> dict:
    """The wire schema of one tool. A strict tool must list every property as required (the API's rule)."""
    return {"name": name, "description": description, "strict": strict, "eager_input_streaming": True,
            "input_schema": {"type": "object", "properties": props or {}, "required": required or [],
                             "additionalProperties": False}}


def declare(what: dict | str, handler: Callable[[Any, dict], Any], effect: Effect = "act", port: bool = False) -> dict | None:
    """Declare one tool: what is its schema (a name alone: not offered). Returns the schema."""
    name = what if isinstance(what, str) else what["name"]
    assert name not in DECLARED, f"tool {name} is declared twice"
    if not isinstance(what, str) and what.get("strict"):
        sch = what["input_schema"]
        assert set(sch["properties"]) <= set(sch["required"]), f"strict tool {name} must list every property as required"
    DECLARED[name] = Declared(name, None if isinstance(what, str) else what, handler, effect, port)
    EFFECTS[name] = effect
    return None if isinstance(what, str) else what


def offered() -> list[dict]:
    """The schemas of every tool the model may be offered, in the order they were declared."""
    return [d.schema for d in DECLARED.values() if d.schema is not None]


def by_action(reads: tuple, otherwise: str, key: str = "action", default: str = "") -> Callable[[dict], str]:
    """The effect of a tool that only reads for some of its actions."""
    return lambda inp: "read" if str(inp.get(key) or default) in reads else otherwise
