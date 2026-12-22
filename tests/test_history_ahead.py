"""The history searched ahead: when the local model says the words refer to something from before, matching past
conversations go with the request; the conversation going on now is never among them."""
import types

import pytest

from novakit.app import commands
from novakit.app.commands import CommandsMixin
from novakit.core.store import Store


def a_nova(tmp_path, got):
    st = Store(str(tmp_path / "nova.db"))
    old = st.start_session()
    st.add_message(old, "user", "Rename Little Bear in WhatsApp")
    st.add_message(old, "nova", "I renamed and saved the contact.")
    st.end_session(old, "Renaming a contact")
    now = st.start_session()
    st.add_message(now, "user", "Little Bear on WhatsApp, do you know her?")
    n = CommandsMixin.__new__(CommandsMixin)
    n.brain = types.SimpleNamespace(store=st, session_id=now,
                                    settings=types.SimpleNamespace(get=lambda: {"decider": {"past_cut": 0.5}}))
    n.ask_road = lambda text: types.SimpleNamespace(wait=lambda timeout=0.0: got)
    return n, now


@pytest.mark.parametrize("got, searched", [
    ({"road": "normal", "past": 0.9, "look": ["Little Bear", "know"]}, True),
    ({"road": "normal", "past": 0.4, "look": ["Little Bear"]}, False), (None, False)])
def test_matches_go_with_the_request_only_when_it_refers_to_the_past(tmp_path, monkeypatch, got, searched):
    monkeypatch.setattr(commands, "log", lambda *a: None)
    n, now = a_nova(tmp_path, got)
    out = n.history_ahead("Little Bear on WhatsApp, do you know her?")
    assert ("renamed and saved" in out) is searched and f"session {now}," not in out


def test_a_broken_search_never_stops_the_request(tmp_path, monkeypatch):
    monkeypatch.setattr(commands, "log", lambda *a: None)
    n, _ = a_nova(tmp_path, {"past": 0.9, "look": ["x"]})
    n.brain.store = None
    assert n.history_ahead("anything") == ""
