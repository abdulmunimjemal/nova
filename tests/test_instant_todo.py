"""Instant command grammar, to-do times and reminders, and fast hands' step logic (offline: no real input)."""
from datetime import datetime, timedelta

import pytest

from novakit.hands import act_state
from novakit.hands import apps
from novakit.hands import ax
from novakit.hands import axact
from novakit.hands import axread
from novakit.hands import axtable
from novakit.hands import fasthands
from novakit.hands import stopping
from novakit.app import instant
from novakit.assistant import todo
from novakit.core.store import Store

NOW = datetime(2026, 12, 16, 14, 0)


def test_reminders_fire_once_per_due_time_and_never_for_closed_items(tmp_path):
    st = Store(tmp_path / "t.db")
    td = todo.Todo(st)
    a = st.add_task("Call mom", source="voice", due_at=todo.iso(datetime.now() - timedelta(minutes=1)))
    st.add_task("Buy milk", source="voice")                          # no time: never reminded
    due = td.due_reminders()
    assert [t["id"] for t, *_ in due] == [a] and "Call mom" in due[0][1]
    assert td.due_reminders() == []            # once per due time
    td.set_due(a, datetime.now() - timedelta(seconds=5))
    assert [t["id"] for t, *_ in td.due_reminders()] == [a]          # a new due time reminds again
    assert [t["id"] for t, *_ in td.due_reminders(now=datetime.now() + timedelta(days=1, minutes=1))] == [a]   # next day
    st.update_task(a, status="done")
    td.set_due(a, datetime.now() - timedelta(seconds=5))
    assert td.due_reminders() == []            # done: not reminded


def test_a_reminder_state_from_an_older_version_does_not_stop_reminders(tmp_path):
    st = Store(tmp_path / "t.db")
    a = st.add_task("Call mom", source="voice", due_at=todo.iso(datetime.now() - timedelta(minutes=1)))
    st.set_state("todo_reminded", {str(a): "2026-12-01T10:00:00"})
    assert [t["id"] for t, *_ in todo.Todo(st).due_reminders()] == [a]


class FakeComputer:
    events: list = []

    def key(self, combo, repeat=1, hold_s=0.0):
        FakeComputer.events.append(("key", combo))

    def type_text(self, text):
        FakeComputer.events.append(("type", text))

    def scroll_front(self, d, n=3):
        FakeComputer.events.append(("scroll", d))


@pytest.fixture
def hands(monkeypatch):
    FakeComputer.events = []
    monkeypatch.setattr(fasthands.computer, "Computer", FakeComputer)
    monkeypatch.setattr(axtable, "lookup", lambda i: (object(), {}) if i.startswith("e") else None)
    monkeypatch.setattr(axtable, "frame_of", lambda i: {"x": 10, "y": 20, "w": 100, "h": 30})
    monkeypatch.setattr(apps, "bring_forward", lambda el: None)
    monkeypatch.setattr(axread, "describe", lambda el: {"role": "AXButton", "title": "OK"})
    monkeypatch.setattr(ax, "pid_of", lambda el: 42)
    monkeypatch.setattr(apps, "front_app", lambda: {"pid": 42, "name": "Test"})
    monkeypatch.setattr(ax, "secure_input_on", lambda: False)
    monkeypatch.setattr(ax, "settable", lambda el, name: True)          # ordinary fields: their text can be replaced
    monkeypatch.setattr(axact, "press", lambda i: FakeComputer.events.append(("press", i)) or True)
    h = fasthands.FastHands()
    monkeypatch.setattr(h, "see", lambda app="", query="", max_items=90: "VIEW")
    monkeypatch.setattr(h, "focus_field", lambda i: FakeComputer.events.append(("focus", i)) or True)
    monkeypatch.setattr(stopping, "takeover", None)
    return h


def test_act_runs_steps_in_order(hands, monkeypatch):
    monkeypatch.setattr(ax, "attr", lambda el, name: "hi")
    out = hands.act([{"do": "click", "id": "e1"}, {"do": "type", "id": "e2", "text": "hi", "submit": True}])
    assert FakeComputer.events == [("press", "e1"), ("focus", "e2"), ("key", "cmd+a"), ("type", "hi"), ("key", "return")]
    assert out.ok and out.view == "VIEW"


def test_act_refuses_password_fields(hands, monkeypatch):
    monkeypatch.setattr(axread, "describe", lambda el: {"role": "AXTextField", "secure": True})
    out = hands.act([{"do": "type", "id": "e2", "text": "hunter2"}])
    assert out.status == "failed" and "password" in out.body and ("type", "hunter2") not in FakeComputer.events


def test_act_stops_when_user_takes_over(hands, monkeypatch):
    class T:
        @staticmethod
        def mark():
            return 0.0

        @staticmethod
        def user_active_since(t, tolerance="standard"):
            return True
    monkeypatch.setattr(stopping, "takeover", T)
    out = hands.act([{"do": "click", "id": "e1"}])
    assert out.status == "stopped" and FakeComputer.events == []


def test_act_stale_id_stops(hands):
    out = hands.act([{"do": "click", "id": "x9"}, {"do": "key", "keys": "return"}])
    assert out.status == "failed" and "gone or changed" in out.body and FakeComputer.events == []


def test_safety_ask_raises_needs_approval(hands):
    hands.safety = lambda name, inp, ctx: {"verdict": "ask", "reason": "sends a message"}
    with pytest.raises(fasthands.computer.NeedsApproval):
        hands.act([{"do": "click", "id": "e1"}])
    out = hands.act([{"do": "click", "id": "e1", "approved": True}])
    assert out.ok


def test_act_stops_when_text_lands_elsewhere(hands, monkeypatch):
    monkeypatch.setattr(ax, "attr", lambda el, name: "sam@examp")     # half the text arrived
    monkeypatch.setattr(act_state, "wait_typed", lambda read, text, replace, timeout=1.5: (False, read()))
    out = hands.act([{"do": "type", "id": "e1", "text": "sam@example.com"},
                     {"do": "type", "id": "e2", "text": "me@example.com"}])
    assert out.status == "failed" and "instead of what I typed" in out.body
    assert ("type", "me@example.com") not in FakeComputer.events


def test_timers_end_at_a_clock_time_and_survive_a_restart(tmp_path):
    t = [1_000_000.0]
    store = Store(tmp_path / "nova.db")
    rung = []
    tm = instant.Timers(rung.append, store=store, clock=lambda: t[0])
    tm.add(600, "tea")
    tm.add(1200, "pasta")
    t[0] += 300
    assert tm.tick() == []
    tm2 = instant.Timers(rung.append, store=store, clock=lambda: t[0])     # Nova restarted
    t[0] += 301
    assert tm2.tick() == ["tea"] and rung == ["tea"]
    assert [i["label"] for i in instant.Timers(rung.append, store=store).items] == ["pasta"]
    assert tm2.cancel_all() == 1 and store.get_state("timers") == []
    tm2.stop()
