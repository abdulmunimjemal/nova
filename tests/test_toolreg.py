"""Each tool is declared once (schema, handler, effect); TOOLS, the dispatch and the effect table are read from there."""
import pytest

from novakit.agent import policy, toolreg
from novakit.brain import tools


def test_tools_are_what_was_declared_with_a_schema_in_declaration_order():
    assert tools.TOOLS == [d.schema for d in toolreg.DECLARED.values() if d.schema is not None]
    names = [t["name"] for t in tools.TOOLS]
    assert len(names) == len(set(names))


def test_every_declaration_has_a_handler_and_an_effect_the_policy_reads():
    for name, d in toolreg.DECLARED.items():
        assert callable(d.handler)
        assert policy.TOOL_EFFECTS[name] is d.effect
        assert policy.effect(name, {}) in policy.EFFECTS


def test_a_tool_cannot_be_declared_twice_and_a_strict_one_lists_every_property_as_required():
    with pytest.raises(AssertionError):
        toolreg.declare("see", lambda brain, inp: "", "read")
    loose = toolreg.schema("zz_loose", "x", {"a": {"type": "string"}}, [], strict=True)
    with pytest.raises(AssertionError):
        toolreg.declare(loose, lambda brain, inp: "", "read")
    assert "zz_loose" not in toolreg.DECLARED


def test_a_name_never_offered_has_a_handler_but_no_schema():
    assert toolreg.DECLARED["google_search"].schema is None
    assert "google_search" not in [t["name"] for t in tools.TOOLS]
