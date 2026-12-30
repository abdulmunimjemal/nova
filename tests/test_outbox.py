"""The Outbox: what saying or showing a line Nova says on its own does, the same for every path that offers one."""
import time
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from novakit.assistant import todo
from novakit.core.store import Store
from novakit.core.types import Presence
from novakit.speech import outbox
from novakit.speech.gate import Say, SayKind


class Nova:
    def __init__(self, **presence):
        self.said, self.shown, self.banners, self.moods, self.archived, self.after = [], [], [], [], [], 0
        self.pending_notices, self._presence = [], Presence(**presence)
        self.brain = SimpleNamespace(history=[], archive=lambda *a: self.archived.append(a))
        self.overlay = SimpleNamespace(caption=self.shown.append, state=self.moods.append)
        self._say = self.said.append
        self.outbox = outbox.Outbox(self)

    def presence(self):
        return self._presence

    def after_own_words(self):
        self.after += 1


@pytest.fixture(autouse=True)
def banners(monkeypatch):
    out = []
    monkeypatch.setattr(outbox, "notify", lambda title, body: out.append((title, body)))
    return out


def test_a_spoken_line_is_kept_in_the_conversation_as_its_own_words():
    n = Nova()
    assert n.outbox.offer(Say("tea: time is up.", SayKind.TIMER, asked=True)) == "speak"
    assert n.said == ["tea: time is up."] and n.moods == ["speaking"] and n.after == 1
    assert [m["role"] for m in n.brain.history] == ["user", "assistant"]
    assert n.brain.history[0]["content"][0]["text"] == "[notice] (you said this on your own) tea: time is up."
    assert n.archived == [("nova", "tea: time is up.")]


def test_after_the_users_words_only_nova_s_line_is_added():
    """The model is never shown two user messages in a row."""
    n = Nova()
    n.brain.history.append({"role": "user", "content": [{"type": "text", "text": "hi"}]})
    n.outbox.offer(Say("While you were away: one thing.", SayKind.CATCH_UP, context="[while you were away 1] task 7"))
    assert [m["role"] for m in n.brain.history] == ["user", "assistant"]


def test_a_schedule_wakes_the_mascot_and_tells_the_model_which_one(banners):
    n = Nova()
    n.outbox.offer(Say("Time to pray.", SayKind.SCHEDULE, asked=True, title="Prayer", context="schedule 3, Prayer: Time to pray."))
    assert n.moods == ["waking"] and banners == [("Prayer", "Time to pray.")]
    assert "schedule 3" in n.brain.history[0]["content"][0]["text"]
    assert n.archived == [("event", "[schedule] Time to pray.", None)]


def test_a_held_notice_waits_for_their_next_words_with_its_approvals(banners):
    n = Nova(in_call=True)
    say = outbox.notice_say({"id": 4, "title": "New email", "body": "Alex replied.", "spoken": "Alex replied.",
                             "meta": {"approvals": [{"draft_id": "d1"}]}})
    assert n.outbox.offer(say) == "hold"
    assert n.said == [] and n.shown == ["New email"] and banners == [("Nova: New email", "Alex replied.")]
    assert n.pending_notices == [{"title": "New email", "body": "Alex replied.",
                                  "meta": {"approvals": [{"draft_id": "d1"}], "notice_id": 4}}]
    assert n.brain.history == [] and n.after == 0


def test_a_line_only_shown_is_not_kept_for_later():
    n = Nova(in_call=True)
    assert n.outbox.offer(Say("Time to pray.", SayKind.SCHEDULE, asked=True, title="Prayer")) == "show"
    assert n.shown == ["Time to pray."] and n.pending_notices == []


def test_a_guide_step_and_a_mode_line_are_spoken_but_not_noted():
    n = Nova()
    n.outbox.offer(Say("Click Settings.", SayKind.GUIDE))
    n.outbox.offer(Say("Listening to everything.", SayKind.MODE))
    assert n.said == ["Click Settings.", "Listening to everything."]
    assert n.brain.history == [] and n.archived == [] and n.after == 0


def test_an_empty_line_does_nothing():
    n = Nova()
    assert n.outbox.offer(Say("", SayKind.NOTICE)) is None and n.said == n.shown == []


def test_only_the_reminder_at_its_time_counts_as_asked(tmp_path):
    """Quiet hours let the reminder at the time the user chose ring; the next day's nudge keeps them. Said by the
    item's stage, never read from the words."""
    td = todo.Todo(Store(tmp_path / "t.db"))
    a = td.store.add_task("Call Maya", source="voice", due_at=todo.iso(datetime.now() - timedelta(minutes=1)))
    [(t, _text, asked)] = td.due_reminders()
    assert t["id"] == a and asked is True
    [(_t, _text, asked)] = td.due_reminders(now=datetime.now() + timedelta(days=1, minutes=1))
    assert asked is False


def test_the_bookkeeping_of_an_own_line_lives_only_in_the_outbox():
    """One way to say something on its own: no other file keeps its own copy of the [notice] note or the held list."""
    root = Path(__file__).resolve().parent.parent / "novakit"
    for f in root.rglob("*.py"):
        if f.name == "outbox.py":
            continue
        src = f.read_text()
        assert "(you said this on your own" not in src and "pending_notices.append" not in src, f


def test_a_line_that_is_not_noted_ends_the_face_it_started():
    """Asleep, a spoken mode or guide line left the mascot talking until the next conversation."""
    n = Nova()
    n.outbox.offer(Say("Click Settings.", SayKind.GUIDE))
    assert n.moods == ["speaking", "sleeping"]
    n.moods.clear()
    n.awake_until = time.time() + 60
    n.outbox.offer(Say("Listening to everything.", SayKind.MODE))
    assert n.moods == ["speaking", "listening"]
    n.moods.clear()
    n.busy, n.ui_state = True, "acting"                    # a line during a task gives the task its face back
    n.outbox.offer(Say("Click Save.", SayKind.GUIDE))
    assert n.moods == ["speaking", "acting"]


def test_a_voice_that_fails_still_ends_the_face():
    n = Nova()

    def broken(_text):
        raise OSError("no speaker")
    n._say = broken
    with pytest.raises(OSError):
        n.outbox.offer(Say("Stretch.", SayKind.REMINDER, asked=True))
    assert n.moods == ["speaking", "sleeping"]


def test_paused_never_ends_on_a_listening_face():
    n = Nova()
    n.paused, n.awake_until = True, time.time() + 60
    n.outbox.offer(Say("Stretch.", SayKind.REMINDER, asked=True))
    assert n.moods[-1] == "sleeping" and n.after == 0
