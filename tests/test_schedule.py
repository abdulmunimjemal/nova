"""Anything at a time: rules, exact and looked-up times, saying it again, sleep, requests that run later."""
import threading
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from novakit.app.commands import CommandsMixin
from novakit.speech import outbox
from novakit.core.types import Origin, Turn
from novakit.app.conversation import ConversationMixin
from novakit.assistant import schedule as S
from novakit.brain import tools
from novakit.core.store import Store


class Clock:
    def __init__(self, *at):
        self.t = datetime(*at)

    def __call__(self):
        return self.t


@pytest.fixture
def make(tmp_path):
    def build(clock, **kw):
        said = []
        s = S.Schedules(Store(tmp_path / "nova.db"), lambda i, at, words, kind: said.append((kind, i["title"], f"{at:%d %H:%M}", words)),
                        clock=clock, zone=lambda: "Asia/Dubai", **kw)
        return s, said
    return build


def walk(s, clock, until, step=timedelta(minutes=1)):
    while clock.t < until:
        clock.t += step
        s.tick()


def nexts(i, now, n=4):
    return [f"{t:%a %d %b %H:%M}" for t, _ in S.times({"made": now.isoformat(), **i}, now, now + S.LOOK_AHEAD, n)]


@pytest.mark.parametrize("rule, want", [
    ({"times": ["08:00", "21:30"]}, ["Sun 20 Dec 21:30", "Mon 21 Dec 08:00", "Mon 21 Dec 21:30", "Tue 22 Dec 08:00"]),
    ({"times": ["10:00"], "days": ["sat", "sun"]}, ["Sat 26 Dec 10:00", "Sun 27 Dec 10:00", "Sat 02 Jan 10:00", "Sun 03 Jan 10:00"]),
    ({"times": ["09:00"], "every_days": 2, "start": "2026-12-21"}, ["Mon 21 Dec 09:00", "Wed 23 Dec 09:00", "Fri 25 Dec 09:00", "Sun 27 Dec 09:00"]),
    ({"times": ["09:00"], "month_days": [1, -1]}, ["Thu 31 Dec 09:00", "Fri 01 Jan 09:00", "Sun 31 Jan 09:00", "Mon 01 Feb 09:00"]),
    ({"times": ["09:00"], "month_days": [5], "months": [3]}, ["Fri 05 Mar 09:00", "Sun 05 Mar 09:00"]),
    ({"every_min": 90, "between": ["09:00", "13:00"], "days": ["mon"]}, ["Mon 21 Dec 09:00", "Mon 21 Dec 10:30", "Mon 21 Dec 12:00", "Mon 28 Dec 09:00"]),
    ({"every_min": 60, "between": ["23:00", "01:00"]}, ["Sun 20 Dec 23:00", "Mon 21 Dec 00:00", "Mon 21 Dec 01:00", "Mon 21 Dec 23:00"]),
    ({"times": ["07:00"], "until": "2026-12-22", "skip": ["2026-12-21"]}, ["Tue 22 Dec 07:00"]),
    ({"dates": [{"at": "2026-12-24T18:00"}, {"at": "2026-12-01T18:00"}]}, ["Thu 24 Dec 18:00"]),
])
def test_when(rule, want):
    assert nexts(rule, datetime(2026, 12, 20, 12, 0)) == want


def test_a_daily_reminder_fires_each_day_once_and_survives_a_restart(make):
    c = Clock(2026, 12, 20, 6, 0)
    s, said = make(c)
    out = s.run_tool({"action": "add", "title": "Water the plants", "say": "Time to water the plants.", "times": ["7:30"]})
    assert out.startswith("Scheduled. 1. Water the plants") and "next: " in out
    walk(s, c, datetime(2026, 12, 20, 8, 0))
    again, said2 = make(c)                                     # Nova restarted: nothing is said twice
    walk(again, c, datetime(2026, 12, 21, 8, 0))
    assert [x[2] for x in said] == ["20 07:30"] and said2 == [("due", "Water the plants", "21 07:30", "Time to water the plants.")]


def test_once_is_gone_after_it_fired(make):
    c = Clock(2026, 12, 20, 6, 0)
    s, said = make(c)
    s.run_tool({"action": "add", "title": "Call Maya", "say": "Call Maya now.", "dates": [{"at": "2026-12-20T06:10"}]})
    walk(s, c, datetime(2026, 12, 20, 7, 0))
    assert len(said) == 1 and s.items() == []
    s.run_tool({"action": "add", "title": "New", "say": "x", "times": ["09:00"]})
    assert s.items()[0]["id"] == 2                             # an id is never used again


def test_again_until_they_say_it_is_done(make):
    c = Clock(2026, 12, 20, 6, 0)
    s, said = make(c)
    s.run_tool({"action": "add", "title": "Medicine", "say": "Take your medicine.", "times": ["07:00"], "again_min": 10})
    walk(s, c, datetime(2026, 12, 20, 7, 35))
    assert [(x[0], x[2]) for x in said] == [("due", "20 07:00"), ("again", "20 07:00"), ("again", "20 07:00")]
    assert "Medicine (said 07:00)" in s.waiting_line()
    out = s.run_tool({"action": "done", "id": 1})
    walk(s, c, datetime(2026, 12, 20, 9, 0))
    assert len(said) == 3 and "they said done for: 2026-12-20 07:00" in out and s.waiting_line() == ""
    s.run_tool({"action": "done", "id": 1, "dates": [{"at": "2026-12-19T07:00"}, {"at": "2026-12-18T07:00"}]})
    assert [d["for"][:10] for d in s.get(1)["done"]] == ["2026-12-20", "2026-12-18", "2026-12-19"]


def test_change_pause_skip_remove(make):
    c = Clock(2026, 12, 20, 6, 0)
    s, said = make(c)
    s.run_tool({"action": "add", "title": "Stretch", "say": "Stretch.", "times": ["07:00"]})
    assert "06:30" in s.run_tool({"action": "update", "id": 1, "times": ["06:30"], "days": ["mon", "sun"]})
    s.run_tool({"action": "pause", "id": 1})
    walk(s, c, datetime(2026, 12, 20, 12, 0))
    assert said == [] and "(paused)" in s.run_tool({"action": "list"})
    s.run_tool({"action": "resume", "id": 1})
    s.tick()
    assert said == []                                          # what passed in the pause is not made up for
    s.run_tool({"action": "update", "id": 1, "skip": ["2026-12-21"]})
    walk(s, c, datetime(2026, 12, 27, 7, 0), timedelta(minutes=10))
    assert [x[2] for x in said] == ["27 06:30"]
    assert s.run_tool({"action": "remove", "id": 1}) == "Removed: Stretch." and s.items() == []
    assert "no schedule 9" in s.run_tool({"action": "remove", "id": 9})


@pytest.mark.parametrize("inp, why", [
    ({"title": "x", "say": "x", "times": ["25:00"]}, "not a time of day"),
    ({"title": "x", "say": "x"}, "no time from now on"),
    ({"title": "x", "times": ["09:00"]}, "what should happen"),
    ({"say": "x", "times": ["09:00"]}, "title"),
    ({"title": "x", "say": "x", "dates": [{"at": "2020-01-01T10:00"}]}, "no time from now on"),
])
def test_what_cannot_be_scheduled_says_why(make, inp, why):
    s, _ = make(Clock(2026, 12, 20, 6, 0))
    out = s.run_tool({"action": "add", **inp})
    assert out.startswith("Not scheduled") and why in out and s.items() == []


def finding(days, calls, empty=False):
    """A look-up that gives two times a day for some days from the clock's day on."""
    def find(item):
        calls.append(item["find_times"])
        if empty and empty[0]:
            return {"dates": [], "source": "", "problem": "the site is down"}
        d0 = days[1]().replace(hour=0, minute=0)
        return {"source": "tides.example", "problem": "", "dates": [
            {"at": (d0 + timedelta(days=n, hours=h, minutes=n)).isoformat(), "say": f"{w} tide now."}
            for n in range(days[0]) for h, w in ((5, "Low"), (17, "High"))]}
    return find


def settle(calls, n):
    for _ in range(200):
        if len(calls) >= n and not any(t.name == "schedule-find" for t in threading.enumerate()):
            return
        threading.Event().wait(0.01)
    raise AssertionError(calls)


def test_times_that_are_looked_up_are_kept_ahead(make):
    c, calls = Clock(2026, 12, 20, 6, 0), []
    s, said = make(c, find=finding((3, c), calls))
    out = s.run_tool({"action": "add", "title": "Tides", "find_times": "low and high tide at their beach"})
    assert len(calls) == 1 and "times from tides.example" in out and "High tide now." in out
    walk(s, c, datetime(2026, 12, 20, 18, 0))
    assert said == [("due", "Tides", "20 17:00", "High tide now.")] and len(calls) == 1
    walk(s, c, datetime(2026, 12, 21, 18, 0), timedelta(minutes=5))
    settle(calls, 2)                                           # a day is left: looked up again
    walk(s, c, datetime(2026, 12, 22, 18, 0), timedelta(minutes=5))
    assert [x[2] for x in said] == ["20 17:00", "21 05:01", "21 17:01", "22 05:01", "22 17:01"]


def test_looked_up_again_when_they_are_elsewhere(make):
    c, calls = Clock(2026, 12, 20, 6, 0), []
    s, _ = make(c, find=finding((5, c), calls))
    s.run_tool({"action": "add", "title": "Tides", "find_times": "tides"})
    s.tick()
    assert len(calls) == 1
    s.place_changed(None, {"city": "Lisbon"})
    s.tick()
    settle(calls, 2)
    s.zone = lambda: "Europe/Lisbon"                           # only the time zone is known to have changed
    c.t += timedelta(hours=1)
    s.tick()
    settle(calls, 3)
    s.tick()
    assert len(calls) == 3


def test_a_look_up_that_fails_is_kept_on_the_item_never_said_and_tried_again(make):
    c, calls, down = Clock(2026, 12, 20, 6, 0), [], [True]
    s, said = make(c, find=finding((3, c), calls, down))
    out = s.run_tool({"action": "add", "title": "Tides", "find_times": "tides"})
    assert "could not be found: the site is down" in out
    for n in (2, 3):
        c.t += S.TRY_AGAIN
        s.tick()
        settle(calls, 2)
        c.t += S.TRY_AGAIN * (n - 2)                           # each wait is twice the last
        s.tick()
        settle(calls, n)
    assert said == [] and "the site is down" in s.run_tool({"action": "list"})
    down[0] = False
    c.t += S.TRY_AGAIN * 4
    s.tick()
    settle(calls, 4)
    assert s.get(1)["problem"] == "" and "High tide now." in s.run_tool({"action": "list"})


def test_held_in_a_sleep_goes_to_the_catch_up_but_a_request_is_done_late(make):
    c = Clock(2026, 12, 20, 6, 0)
    s, said = make(c, held=lambda at: True)
    s.run_tool({"action": "add", "title": "Vitamins", "say": "Take your vitamins.", "times": ["07:00"], "again_min": 15})
    s.run_tool({"action": "add", "title": "Report", "do": "Read me the report.", "times": ["07:00"]}, asked="read me the report at seven")
    c.t = datetime(2026, 12, 20, 9, 0)
    s.tick()
    assert [x[:2] for x in said] == [("due", "Report")]
    got = s.missed(lambda at: True)
    assert [(i["title"], f"{at:%H:%M}") for i, at, _ in got] == [("Vitamins", "07:00")] and s.missed(lambda at: True) == []
    assert s.get(1)["waiting"] and s.get(2)["asked"] == "read me the report at seven"


def test_the_tool_keeps_later_requests_for_the_user(make):
    s, _ = make(Clock(2026, 12, 20, 6, 0))
    b = SimpleNamespace(schedules=s, turn=Turn(Origin.AGENT), task_words=lambda: "open my notes every day at nine")
    add = {"action": "add", "title": "Notes", "do": "Open Notes.", "times": ["09:00"]}
    assert tools.BrainToolsMixin.run_schedule_tool(b, add).startswith("Refused")
    b.turn = Turn(Origin.VOICE)
    assert tools.BrainToolsMixin.run_schedule_tool(b, add).startswith("Scheduled.")
    assert s.get(1)["asked"] == "open my notes every day at nine"
    assert S.TOOL in tools.TOOLS


class Nova(ConversationMixin, CommandsMixin):
    def __init__(self, schedules):
        self.schedules, self._later, self.said, self.turns = schedules, [], [], []
        self.call = self.night = False
        self.brain = SimpleNamespace(history=[], archive=lambda *a: None, drop_approval=lambda *a: None,
                                     note_user_turn=lambda w: self.turns.append(w), turn=Turn(Origin.AGENT))
        self.states = []
        self.overlay = SimpleNamespace(state=self.states.append, caption=lambda t: self.said.append(("shown", t)))
        self.listener = SimpleNamespace(show_level=False)
        self._say = lambda t: self.said.append(("said", t))
        self.converse = lambda content: self.turns.append(content[-1]["text"])
        self.context_block = lambda shot: [{"type": "text", "text": "[context]"}]
        self.follow_up_s, self.other_listener, self.listening_active = lambda: 8, lambda: "", lambda: False
        self.quiet_for_call, self.quiet_hours_now = lambda: self.call, lambda: self.night


@pytest.fixture
def nova(make, monkeypatch):
    from novakit.app import commands
    monkeypatch.setattr(outbox, "notify", lambda *a: None)
    monkeypatch.setattr(commands.proactive, "screen_is_on", lambda: True)
    c = Clock(2026, 12, 20, 6, 0)
    s, _ = make(c)
    return Nova(s), s, c


def test_said_at_its_time_shown_in_a_call_and_quiet_at_night(nova):
    n, s, c = nova
    s.run_tool({"action": "add", "title": "Tea", "say": "Tea time.", "times": ["07:00"], "again_min": 5})
    item, at = s.get(1), datetime(2026, 12, 20, 7, 0)
    n.on_schedule(item, at, "Tea time.", "due")
    assert n.said == [("said", "Tea time.")] and "schedule 1, Tea" in n.brain.history[0]["content"][0]["text"]
    n.on_schedule(item, at, "Tea time.", "again")              # nothing waits (any more): said done meanwhile
    c.t = datetime(2026, 12, 20, 7, 1)
    s.tick()
    n.call = True
    n.on_schedule(item, at, "Tea time.", "again")
    n.call, n.night = False, True
    n.on_schedule(item, at, "Tea time.", "again")              # what they set rings at night, its repeats do not
    n.on_schedule(item, at, "Tea time.", "due")
    assert n.said[1:] == [("shown", "Still open: Tea time.")] * 2 + [("said", "Tea time.")]


def test_told_to_sleep_only_what_they_let_wake_it_is_said_and_it_sleeps_on(nova):
    n, s, _ = nova
    s.run_tool({"action": "add", "title": "Tea", "say": "Tea time.", "times": ["07:00"]})
    s.run_tool({"action": "add", "title": "Fajr", "say": "Time to pray.", "times": ["05:00"], "wakes": True})
    n.asleep_until = float("inf")
    n.on_schedule(s.get(1), datetime(2026, 12, 20, 7, 0), "Tea time.", "due")
    n.on_schedule(s.get(2), datetime(2026, 12, 20, 5, 0), "Time to pray.", "due")
    assert n.said == [("shown", "Tea time."), ("said", "Time to pray.")]
    assert n.told_asleep() and n.states[-1] == "sleeping" and not n.listener.show_level
    n.reminders_wake = True                                    # "you may wake me for my reminders"
    n.on_schedule(s.get(1), datetime(2026, 12, 21, 7, 0), "Tea time.", "due")
    assert n.said[-1] == ("said", "Tea time.") and n.told_asleep()


def test_a_request_runs_as_their_own_turn_and_waits_for_the_end_of_a_call(nova):
    n, s, _ = nova
    s.run_tool({"action": "add", "title": "Standup", "do": "Read my tasks for today.", "times": ["07:00"]}, asked="every morning read my tasks")
    item, at = s.get(1), datetime.now() - timedelta(minutes=20)
    n.call = True
    n.on_schedule(item, at, "", "due")
    n.on_schedule(item, at, "", "due")
    assert n.turns == [] and len(n._later) == 1 and not n.free_for_work()
    n.call = False
    n.on_schedule(*n._later.pop(0))
    assert n.turns[0] == "every morning read my tasks" and n.brain.turn.trusted
    assert "20 minutes ago" in n.turns[1] and n.turns[1].endswith("Read my tasks for today.")


@pytest.mark.parametrize("place, want", [({"city": "Lisbon", "lat": 38.7, "lng": -9.1, "source": "device"}, "Lisbon"), (None, "time zone's city")])
def test_the_look_up_knows_the_place_but_never_the_coordinates(monkeypatch, place, want):
    monkeypatch.setattr(S, "mac_timezone", lambda: "Europe/Lisbon")
    asked = []

    def create(**kw):
        asked.append(kw["messages"][0]["content"])
        return SimpleNamespace(stop_reason="tool_use", content=[SimpleNamespace(type="tool_use", name="set_times", input={
            "dates": [], "source": "x", "problem": ""})])
    client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create)))
    brain = SimpleNamespace(keys=SimpleNamespace(client=client), location=SimpleNamespace(place=lambda: place, config=lambda: {}),
                            web_search_tool=lambda: {"name": "web_search"}, model_in_use=lambda: "m")
    assert S.finder(brain)({"title": "Walk", "find_times": "sunset"})["source"] == "x"
    assert want in asked[0] and "Europe/Lisbon" in asked[0] and "38.7" not in asked[0]


def test_the_model_sees_what_was_due_today_apart_from_what_is_still_to_come(make):
    clock = Clock(2026, 3, 14, 15, 0)
    s, _ = make(clock)
    s.run_tool({"action": "add", "title": "Stretch", "say": "Time to stretch.", "times": ["09:00", "13:00", "18:00"]})
    item = s.items()[0]
    s._change(item["id"], done=[{"at": "2026-03-14T13:05:00", "for": "2026-03-14T13:00:00"}])
    line = S.words(s.items()[0], clock())
    earlier = line.split("due earlier today: ")[1]
    assert "09:00 not done" in earlier and "13:00 done" in earlier and "18:00" not in earlier


def test_an_unanswered_repeat_grows_its_gap_up_to_a_cap_and_keeps_the_first_interval(make):
    c = Clock(2026, 12, 20, 6, 0)
    s, said = make(c)
    s.run_tool({"action": "add", "title": "Medicine", "say": "Take it.", "times": ["07:00"], "again_min": 10})
    seen = []
    while c.t < datetime(2026, 12, 20, 18, 0):
        c.t += timedelta(minutes=1)
        before = len(said)
        s.tick()
        if len(said) > before and said[-1][0] == "again":
            seen.append(c.t)
    gaps = [int((b - a).total_seconds() // 60) for a, b in zip([datetime(2026, 12, 20, 7, 0), *seen], seen)]
    assert gaps[:4] == [10, 20, 40, 60] and set(gaps[3:]) == {60}          # doubles, then stays at the cap
    assert len(seen) < 20                                                  # 12 hours of every 10 minutes would be 70


def test_a_repeat_waits_while_the_owner_is_talking_or_in_a_call_and_is_said_after(make):
    c = Clock(2026, 12, 20, 6, 0)
    busy = [False]
    s, said = make(c, hold=lambda: busy[0])
    s.run_tool({"action": "add", "title": "Tea", "say": "Tea.", "times": ["07:00"], "again_min": 5})
    walk(s, c, datetime(2026, 12, 20, 7, 1))
    busy[0] = True
    walk(s, c, datetime(2026, 12, 20, 7, 40))
    assert [x[0] for x in said] == ["due"]                                 # nothing nagged during the call
    busy[0] = False
    s.tick()
    assert [x[0] for x in said] == ["due", "again"]
    c.t += timedelta(minutes=9)
    s.tick()
    assert len(said) == 2                                                  # the next gap is 10, not 5


def test_a_look_up_nobody_asked_for_waits_while_the_model_cannot_be_asked_but_the_users_own_request_runs(make):
    c, calls, down = Clock(2026, 12, 20, 6, 0), [], [False]
    why = [object()]
    s, _ = make(c, find=finding((3, c), calls, down), deferred=lambda: why[0])
    s.run_tool({"action": "add", "title": "Tides", "find_times": "tides"})
    settle(calls, 1)                                                       # the user's own add looked up at once
    c.t += S.AHEAD * 2
    s.tick()
    assert len(calls) == 1                                                 # on its own: waits for the back-off
    why[0] = None
    s.tick()
    settle(calls, 2)
