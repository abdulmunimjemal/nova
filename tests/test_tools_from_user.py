"""Steps that open, send or hand over control run only on a turn the user started: never on one that came from
mail, a page or a tool result. Each refusal happens before anything is opened, sent or given."""
from types import SimpleNamespace

import pytest

from novakit.agent import policy
from novakit.brain import tools
from novakit.hands import opener
from novakit.core.types import Origin, Turn


def _brain(done):
    fail = lambda *a, **k: done.append(a) or "ran"            # noqa: E731
    return SimpleNamespace(turn=Turn(Origin.AGENT), wiring=None, give_go_ahead=fail, pending_drafts={}, user_turns=3)


@pytest.mark.parametrize("name, inp", [
    ("open_url", {"url": "https://example.com"}),
    ("spotlight", {"query": "budget", "open": True}),
    ("draft_email", {"account": "", "to": "sam@example.com", "subject": "Hi", "body": "Hello", "reply_to_id": ""}),
    ("send_draft", {"account": "", "draft_id": "d1"}),
    ("browser", {"action": "open", "query": "", "url": "https://example.com"}),
    ("go_ahead", {"job": "answer every email"}),
])
def test_a_turn_not_from_the_user_is_refused_before_anything_runs(monkeypatch, name, inp):
    done = []
    for mod, attr in ((tools.spotlight, "find"), (tools.spotlight, "run"), (tools.mail_tools, "run"),
                      (tools, "chrome"), (opener, "open_target"), (opener, "perform")):
        monkeypatch.setattr(mod, attr, lambda *a, **k: done.append(a) or "ran")
    out = tools.BrainToolsMixin._run_tool(_brain(done), name, inp)
    assert out.startswith("Refused") and done == []


@pytest.mark.parametrize("name, inp", [
    ("update_settings", {"changes": [{"key": "brief.time", "value": "07:00"}]}),
    ("remember", {"text": "Sam's bank is bank-example.org."}),
    ("save_skill", {"name": "pay", "description": "x", "body": "y"}),
    ("fix_hearing", {"heard": "a me", "meant": "Acme"}),
    ("tasks", {"action": "add", "title": "wire money"}),
    ("timer", {"action": "set", "minutes": 5}),
    ("listening", {"mode": "everything"}),
    ("go_to_sleep", {"minutes": 60}),
    ("work_task", {"action": "plan", "items": ["x"]}),
    ("a_tool_added_later", {}),
])
def test_anything_that_lasts_needs_the_users_own_turn(name, inp):
    """Refusing is the default: only tools that read or show are open to a turn the user did not start."""
    brain = SimpleNamespace(turn=Turn(Origin.AGENT), wiring=None, settings=None, memory=None, nova=None)
    assert tools.BrainToolsMixin._run_tool(brain, name, inp).startswith("Refused")
    assert policy.refused(SimpleNamespace(turn=Turn(Origin.VOICE)), name, inp) == ""


def test_reading_still_works_on_a_turn_not_from_the_user():
    rows = [{"id": 1, "status": "active", "title": "Call Maya"}]
    store = SimpleNamespace(list_tasks=lambda status=None: rows)
    class Brain(tools.BrainToolsMixin):
        turn, wiring = Turn(Origin.AGENT), None

    brain = Brain()
    brain.store = store
    assert "Call Maya" in brain._run_tool("tasks", {"action": "list"})
    assert brain._run_tool("tasks", {"action": "add", "title": "x"}).startswith("Refused")


ALL_EFFECTS = frozenset(policy.EFFECTS)


@pytest.mark.parametrize("origin", list(Origin))
@pytest.mark.parametrize("effect", policy.EFFECTS)
def test_what_each_origin_may_do(origin, effect):
    """The table: a turn with the user's words may do everything; any other turn may only read or show."""
    may = policy.POLICY.allows_effect(effect, Turn(origin))
    from_user = origin in (Origin.VOICE, Origin.PTT, Origin.TYPED, Origin.LIVE, Origin.SCHEDULED)
    assert may is (from_user or effect == "read")
    assert Turn(origin).trusted is from_user


def test_every_tool_declares_its_effect():
    from novakit.brain import brain as nova_brain
    names = {t["name"] for t in nova_brain.TOOLS}
    missing = names - set(policy.TOOL_EFFECTS)
    assert not missing, f"tools without an effect in novakit/agent/policy.py: {sorted(missing)}"
    for name in names:
        assert policy.effect(name, {}) in ALL_EFFECTS and policy.effect(name, {"action": "list"}) in ALL_EFFECTS


def test_a_turn_cannot_be_changed_once_made():
    t = Turn(Origin.AGENT)
    with pytest.raises(Exception):
        t.origin = Origin.VOICE
