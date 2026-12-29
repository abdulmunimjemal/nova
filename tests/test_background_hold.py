"""One shared state for "the network is down" and "the provider refused for credit": background jobs wait for it, a
user's own request never does, and the first success anywhere ends it. Fake clock, fake model, no network."""
from datetime import timedelta
from types import SimpleNamespace

import pytest

from novakit.assistant import proactive as P
from novakit.brain import brain as brain_mod
from novakit.brain.decide import decide as decide_mod
from novakit.brain.memory import reflect
from novakit.brain.providers import keydoctor as kd
from novakit.brain.providers import runtime_errors as rt
from novakit.core.store import Store
from tests.test_proactive import FakeStore, FakeGoogle, Clock, MON, at


@pytest.fixture
def tracker():
    t = {"now": 1000.0}
    tr = rt.Tracker(clock=lambda: t["now"], key_hash=lambda v: "")
    tr.wall = lambda: 5000.0 + t["now"]
    tr.in_use = lambda: "anthropic"
    tr.t = t
    return tr


OFFLINE, NO_CREDIT = kd.explain("anthropic", kd.OFFLINE), kd.explain("anthropic", kd.NO_CREDIT)


def test_no_connection_defers_background_jobs_with_a_growing_back_off_and_one_success_ends_it(tracker):
    assert tracker.deferred() is None
    tracker.failed("anthropic", OFFLINE)
    assert tracker.deferred().code == kd.OFFLINE and tracker.status()[0]["since"] == 6000.0
    tracker.t["now"] += rt.DOWN_BASE_S + 1
    assert tracker.deferred() is None                       # the back-off ended: one look is allowed
    tracker.failed("anthropic", OFFLINE)                    # it failed again: twice as long now
    tracker.t["now"] += rt.DOWN_BASE_S + 1
    assert tracker.deferred() is not None
    tracker.t["now"] += rt.DOWN_BASE_S
    assert tracker.deferred() is None
    tracker.failed("anthropic", OFFLINE)
    tracker.succeeded("openai", "voice")                    # any provider's first success: retried at once
    assert tracker.deferred() is None and tracker.status() == []


def test_no_credit_defers_and_keeps_the_time_it_began_but_a_users_request_is_still_tried(tracker):
    tracker.failed("anthropic", NO_CREDIT)
    assert tracker.deferred().code == kd.NO_CREDIT
    assert tracker.status() == [{"vendor": "anthropic", "code": kd.NO_CREDIT, "since": 6000.0}]
    assert tracker.deferred("anthropic").code == kd.NO_CREDIT
    assert tracker.deferred("openrouter") is None           # another provider is not held
    tracker.failed("anthropic", OFFLINE)
    assert tracker.blocked("anthropic").code == kd.NO_CREDIT      # only a credit hold blocks the brain; offline never does
    tracker.succeeded("anthropic", "brain")
    assert tracker.deferred() is None


def test_a_background_failure_is_remembered_from_the_error_alone(monkeypatch):
    monkeypatch.setattr(rt.TRACKER, "in_use", lambda: "anthropic")
    rt.note_failure("anthropic", ConnectionError("could not reach the server"))
    assert rt.TRACKER.deferred().code == kd.OFFLINE
    rt.note_failure("anthropic", ValueError("a bug of ours"))         # not an account or connection problem: nothing kept
    rt.note_failure("anthropic", object())                              # never raises


def test_the_engine_skips_mail_and_the_model_while_deferred_but_a_manual_look_still_runs():
    clock, calls = Clock(at(MON, 9, 0)), []
    why = [NO_CREDIT]
    store, google = FakeStore(), FakeGoogle(clock)
    google.mail = [("work", {"id": "m1", "from": "Sam <s@x.com>", "subject": "Hi", "snippet": "x",
                             "date": clock().isoformat(), "unread": True})]
    reads = []
    google.new_mail = lambda account, since: reads.append(account) or []

    def think(kind, digest):
        calls.append(kind)
        return {"title": "Calm", "spoken": "Hi.", "written": "Hi.", "suggested_tasks": []}
    p = P.Proactive(store, {}, {"google": google}, think, lambda n: None, lambda: True, is_screen_on=lambda: True,
                    in_meeting_fn=lambda: False, now=clock, log_path=None, deferred=lambda: why[0])
    for _ in range(30):
        p.tick()
        clock.t += timedelta(minutes=1)
    assert calls == [] and reads == [] and p.last_error is None and p.status()["waiting_for"] == kd.NO_CREDIT
    p.run_brief_now(deliver=False)                          # the owner asked: never held back
    assert calls == ["brief"]
    why[0] = None                                           # credit is back
    p.tick()
    assert p.status()["waiting_for"] is None


def test_the_engine_keeps_its_last_error_for_the_status_view_and_says_nothing():
    clock, spoken = Clock(at(MON, 9, 0)), []

    def think(kind, digest):
        raise RuntimeError("the model is away")
    p = P.Proactive(FakeStore(), {}, {"google": FakeGoogle(clock)}, think, spoken.append, lambda: True,
                    is_screen_on=lambda: True, in_meeting_fn=lambda: False, now=clock, log_path=None, deferred=lambda: None)
    p.tick()
    st = p.status()
    assert "RuntimeError" in st["last_error"] and st["last_error_at"] and spoken == []
    p.think = lambda kind, digest: {"title": "t", "spoken": "s", "written": "w", "suggested_tasks": []}
    clock.t += timedelta(minutes=11)
    p.tick()
    assert p.status()["last_error"] is None and st["last_error"].startswith("brief") and p.status()["last_brief_at"]


def test_a_notice_of_an_unknown_kind_is_kept_as_a_general_one(tmp_path):
    s = Store(tmp_path / "n.db")
    nid = s.add_notice("reminder-of-something", "A title", "A body", urgency="whenever")
    row = s.list_notices()[0]
    assert row["id"] == nid and row["kind"] == "update" and row["urgency"] == "normal"


def test_the_engine_keeps_a_notice_of_an_unknown_kind_and_delivers_it(tmp_path):
    clock, got = Clock(at(MON, 9, 0)), []
    p = P.Proactive(Store(tmp_path / "n.db"), {}, {}, lambda k, d: {}, got.append, lambda: True, is_screen_on=lambda: True,
                    in_meeting_fn=lambda: False, now=clock, log_path=None, deferred=lambda: None)
    n = p._make_notice("something-new", "normal", "T", "B", "S", p.cfg(), True)
    assert n["id"] is not None and p.store.list_notices()[0]["kind"] == "update"


def test_warm_up_waits_while_deferred_and_a_failed_one_is_remembered(monkeypatch):
    monkeypatch.setattr(brain_mod.providers, "cache_warmable", lambda v, c: True)
    asked, logs = [], []
    monkeypatch.setattr(brain_mod, "log", logs.append)
    b = SimpleNamespace(keys=SimpleNamespace(vendor="anthropic", client=None))

    def ask():
        asked.append(1)
        raise ConnectionError("could not reach the server")
    b.ask_once = ask
    rt.TRACKER.in_use = lambda: "anthropic"
    brain_mod.Brain.warm(b)
    assert asked == [1] and rt.TRACKER.deferred("anthropic").code == kd.OFFLINE
    brain_mod.Brain.warm(b)
    assert asked == [1]                                     # the second one did not even ask


def test_reflection_waits_without_using_up_an_attempt(tmp_path):
    s = Store(tmp_path / "n.db")
    sid = s.start_session()
    s.add_message(sid, "user", "hello there")
    rt.TRACKER.in_use = lambda: "anthropic"
    rt.TRACKER.failed("anthropic", NO_CREDIT)
    made = []
    out = reflect.reflect(s, SimpleNamespace(forget_gen=lambda: 0, by=lambda p: __import__("contextlib").nullcontext(),
                                             related=lambda *a: []), SimpleNamespace(index=lambda: []),
                          lambda: made.append(1), sid)
    assert out.get("deferred") is True and made == [] and not s.get_state(f"reflect_attempts:{sid}", 0)


def test_the_quick_decision_is_always_tried_and_its_error_is_remembered_for_background_jobs():
    """The quick decision serves what the user just said: never skipped while offline, but its failure tells the jobs
    in the background to wait."""
    calls = []

    def create(**kw):
        calls.append(1)
        raise ConnectionError("could not reach the server")
    d = decide_mod.FastDecider(client_fn=lambda: SimpleNamespace(messages=SimpleNamespace(create=create)),
                               model_fn=lambda: "m", vendor_fn=lambda: "openrouter", timeout_s=1)
    q = decide_mod.Question("a", "predicate", "is it?")
    for _ in range(2):
        with pytest.raises(ConnectionError):
            d.decide([q], text="x")
    assert calls == [1, 1]
    assert rt.TRACKER.deferred("openrouter") is not None
