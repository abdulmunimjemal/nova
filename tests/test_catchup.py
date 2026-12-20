"""While you were away (novakit/assistant/catchup.py): a sleep or time Nova was not running is a gap; what came due
in it is told once, grouped, with the items in the model's context. Fakes only: a fake wall clock and monotonic
clock, a store in a temporary folder, fake presence and quiet hours. Nothing reads the live Mac."""
from datetime import datetime, timedelta
from types import SimpleNamespace


from novakit.app import commands, instant
from novakit.assistant import catchup, schedule, todo
from novakit.assistant import proactive as pro
from novakit.brain import tools
from novakit.core.store import Store

T0 = datetime(2026, 12, 16, 14, 55)          # a Wednesday afternoon


class Clock:
    """Wall clock and monotonic clock. sleep() moves only the wall clock (macOS: monotonic stops in sleep)."""

    def __init__(self, at=T0):
        self.wall, self.mono_t = at.timestamp(), 1000.0

    def time(self):
        return self.wall

    def mono(self):
        return self.mono_t

    def now(self):
        return datetime.fromtimestamp(self.wall)

    def run(self, seconds):
        self.wall += seconds
        self.mono_t += seconds

    def sleep(self, seconds):
        self.wall += seconds
        self.mono_t += 3


class Cfg:
    def __init__(self, **c):
        self.c = {"enabled": True, "grace_min": 2, **c}

    def get(self):
        return {"catch_up": dict(self.c)}


def _setup(tmp_path, clock, cfg=None, present=True, quiet=False, schedules=None, timers=None, proactive=None):
    store = Store(tmp_path / "nova.db")
    cfg = cfg or Cfg()
    away = catchup.Away(store, cfg, clock=clock.time, mono=clock.mono)
    td = todo.Todo(store)
    said, shown = [], []
    flags = {"present": present, "quiet": quiet}
    cu = catchup.CatchUp(store, cfg, away, todo=td, schedules=schedules, timers=timers, proactive=proactive,
                         emit=said.append, show=shown.append, present=lambda: flags["present"],
                         quiet=lambda: flags["quiet"], now=clock.now, user=lambda: "Sam")
    return SimpleNamespace(store=store, away=away, todo=td, cu=cu, said=said, shown=shown, flags=flags, cfg=cfg)


def _task(store, title, due):
    return store.add_task(title, source="voice", due_at=todo.iso(due))


def test_sleep_with_three_missed_reminders_is_one_grouped_line_and_context(tmp_path):
    c = Clock()
    s = _setup(tmp_path, c)
    ids = [_task(s.store, t, T0 + timedelta(minutes=m)) for t, m in
           (("Call Omar", 5), ("Send the invoice", 15), ("Water the plants", 25))]
    s.away.beat()
    c.sleep(45 * 60)                                   # asleep 14:55 to 15:40
    assert s.todo.due_reminders(now=c.now(), held=s.away.held) == []      # the reminder loop fires none of them
    out = s.cu.tick()
    assert len(s.said) == 1 and out is s.said[0]
    line = out["spoken"]
    assert line.startswith("While your Mac was asleep, three things came up: your 3 o'clock reminder, call Omar, "
                           "40 minutes ago")
    assert "send the invoice, 30 minutes ago" in line and "water the plants, 20 minutes ago" in line
    assert line.endswith(".") and "?" not in line          # no offer: the user asks for more if they want it
    for tid in ids:
        assert f"task id {tid}" in out["context"]
    assert "do nothing about them on your own" in out["context"] and "asleep from 14:55 to 15:40" in out["context"]
    assert out["asked"] and out["todo_id"] is None
    c.run(30)                                          # nothing repeats, from either path
    assert s.todo.due_reminders(now=c.now(), held=s.away.held) == []
    assert s.cu.tick() is None and len(s.said) == 1
    notices = s.store.list_notices()
    assert notices[0]["title"] == "While you were away" and "Call Omar" in notices[0]["body"]


def test_items_under_two_minutes_late_fire_as_normal(tmp_path):
    c = Clock()
    s = _setup(tmp_path, c)
    early = _task(s.store, "Call Omar", T0 + timedelta(minutes=10))
    just = _task(s.store, "Stretch", T0 + timedelta(minutes=44))      # 1 minute before the Mac woke
    s.away.beat()
    c.sleep(45 * 60)
    fired = s.todo.due_reminders(now=c.now(), held=s.away.held)
    assert [t["id"] for t, _ in fired] == [just]
    assert fired[0][1] == "Reminder: Stretch. Done, snooze, or drop it?"
    out = s.cu.tick()
    assert [i["task_id"] for i in out["items"]] == [early]


def test_no_gap_fires_as_before(tmp_path):
    c = Clock()
    s = _setup(tmp_path, c)
    tid = _task(s.store, "Call Omar", T0 + timedelta(seconds=20))
    for _ in range(4):
        c.run(15)
        s.cu.tick()
    assert [t["id"] for t, _ in s.todo.due_reminders(now=c.now(), held=s.away.held)] == [tid]
    assert s.said == []


def test_restart_gap_from_the_stored_last_alive_time(tmp_path):
    c = Clock()
    s = _setup(tmp_path, c)
    s.store.set_state(catchup.K_ALIVE, c.time() - 30 * 60)            # Nova last ran 30 minutes ago
    tid = _task(s.store, "Call Omar", c.now() - timedelta(minutes=20))
    gap = s.away.startup()
    assert gap["reason"] == "off"
    out = s.cu.tick()
    assert out["spoken"] == ("While I was off, one thing came up: your 2:35 reminder, call Omar, 20 minutes ago. "
                             "Done, snooze, or drop it?")
    assert out["todo_id"] == tid and "Nova was not running from 14:25 to 14:55" in out["context"]
    # Restarted again a moment later: nothing is said twice.
    c.run(20)
    s2 = _setup(tmp_path, c)
    assert s2.away.startup() is None
    assert s2.cu.tick() is None and s2.todo.due_reminders(now=c.now(), held=s2.away.held) == []


def test_waits_for_the_user_and_survives_a_restart(tmp_path):
    c = Clock()
    s = _setup(tmp_path, c, present=False)                            # a dark wake: the screen is off
    _task(s.store, "Call Omar", T0 + timedelta(minutes=5))
    s.away.beat()
    c.sleep(45 * 60)
    assert s.cu.tick() is None and len(s.cu.pending()) == 1
    s2 = _setup(tmp_path, c)                                          # Nova restarted before the user came back
    out = s2.cu.tick()
    assert out and "call Omar" in out["spoken"]


def test_quiet_hours_speak_what_he_set_and_hold_novas_own(tmp_path):
    c = Clock(datetime(2026, 12, 16, 5, 0))
    s = _setup(tmp_path, c, quiet=True)
    s.store.set_state(pro.K_CALENDAR, {"date": "2026-12-16", "events": [
        {"id": "e1", "title": "Standup", "start": "2026-12-16T05:20:00", "end": "2026-12-16T05:30:00",
         "link": "https://meet.example/x"}]})
    _task(s.store, "Take the pills", datetime(2026, 12, 16, 5, 10))
    s.away.beat()
    c.sleep(40 * 60)                                                  # 05:00 to 05:40, quiet hours
    out = s.cu.tick()
    assert [i["kind"] for i in out["items"]] == ["reminder"] and out["asked"]
    assert len(s.shown) == 1 and "Standup" in s.shown[0]["spoken"]
    assert s.cu.tick() is None and len(s.shown) == 1                  # shown once
    s.flags["quiet"] = False                                          # quiet hours are over
    later = s.cu.tick()
    assert later["spoken"].startswith("From earlier: while your Mac was asleep, one thing came up: Standup at 5:20")
    assert s.cu.tick() is None


def test_held_items_go_to_the_model_when_he_talks_first(tmp_path):
    c = Clock(datetime(2026, 12, 16, 5, 0))
    s = _setup(tmp_path, c, quiet=True)
    s.store.set_state(pro.K_CALENDAR, {"date": "2026-12-16", "events": [
        {"id": "e1", "title": "Standup", "start": "2026-12-16T05:20:00", "link": "https://meet.example/x"}]})
    s.away.beat()
    c.sleep(40 * 60)
    assert s.cu.tick() is None and len(s.shown) == 1
    text = s.cu.context_for_turn([])
    assert "Standup" in text and "mention them briefly once in your reply" in text
    s.flags["quiet"] = False
    assert s.cu.tick() is None                                        # the user has it already: not spoken later
    assert "Standup" not in s.cu.context_for_turn([{"role": "user", "content": [{"type": "text", "text": text}]}])


def test_fresh_conversation_gets_the_context_again(tmp_path):
    c = Clock()
    s = _setup(tmp_path, c)
    _task(s.store, "Call Omar", T0 + timedelta(minutes=5))
    s.away.beat()
    c.sleep(45 * 60)
    out = s.cu.tick()
    history = [{"role": "user", "content": [{"type": "text", "text": "[notice] " + out["context"]}]}]
    assert s.cu.context_for_turn(history) == ""                       # this conversation has it
    assert s.cu.context_for_turn([]) == ""                            # answered in that one: not again
    c.run(61 * 60)
    assert s.cu.context_for_turn([]) == ""                            # an hour later it is old news


def test_catch_up_is_not_repeated_after_one_request(tmp_path):
    c = Clock()
    s = _setup(tmp_path, c)
    _task(s.store, "Call Omar", T0 + timedelta(minutes=5))
    s.away.beat()
    c.sleep(45 * 60)
    s.cu.tick()
    first = s.cu.context_for_turn([])
    assert "Call Omar" in first                                       # the next request gets it to answer
    assert s.cu.context_for_turn([]) == ""                            # a later fresh one does not get it


def test_setting_off_restores_the_old_behaviour(tmp_path):
    c = Clock()
    s = _setup(tmp_path, c, cfg=Cfg(enabled=False))
    ids = [_task(s.store, t, T0 + timedelta(minutes=m)) for t, m in (("A", 5), ("B", 15), ("C", 25))]
    s.away.beat()
    c.sleep(45 * 60)
    assert s.cu.tick() is None and s.said == []
    assert [t["id"] for t, _ in s.todo.due_reminders(now=c.now(), held=s.away.held)] == ids


def test_settings_by_voice():
    from novakit.settings import Settings
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as d:
        st = Settings(Path(d) / "settings.json")
        assert st.get()["catch_up"] == {"enabled": True, "grace_min": 2}
        assert "While-you-were-away catch-up: on" in st.describe()
        from novakit.settings import run_settings_tool
        out = run_settings_tool("update_settings", {"changes": [{"key": "catch_up.enabled", "value": "off"},
                                                                {"key": "catch_up.grace_min", "value": "5"}]}, st)
        assert "catch_up.enabled from on to off" in out
        assert st.get()["catch_up"] == {"enabled": False, "grace_min": 5.0}
        assert "Nothing changed" in st.update({"catch_up.grace_min": 90})


def test_the_models_tasks_tool_snoozes_a_missed_item(tmp_path):
    c = Clock()
    s = _setup(tmp_path, c)
    tid = _task(s.store, "Call Omar", T0 + timedelta(minutes=5))
    s.away.beat()
    c.sleep(45 * 60)
    s.cu.tick()
    assert str(tid) in s.store.get_state("todo_reminded")
    brain = SimpleNamespace(store=s.store)
    out = tools.BrainToolsMixin.run_tasks_tool(brain, {"action": "update", "id": tid, "title": "", "details": "",
                                                       "status": "", "due": (datetime.now() + timedelta(hours=1)).isoformat(timespec="seconds")})
    assert out.startswith(f"Task {tid} updated, I'll remind them in ")
    due = todo.to_dt(s.store.get_task(tid)["due_at"])
    assert abs((due - datetime.now()).total_seconds() - 3600) < 120
    assert str(tid) not in (s.store.get_state("todo_reminded") or {})   # it reminds again at the new time
    fired = s.todo.due_reminders(now=due + timedelta(seconds=5))
    assert [t["id"] for t, _ in fired] == [tid]
    dropped = tools.BrainToolsMixin.run_tasks_tool(brain, {"action": "update", "id": tid, "title": "", "details": "",
                                                           "status": "dropped", "due": ""})
    assert dropped == f"Task {tid} updated." and s.store.get_task(tid)["status"] == "dropped"
    assert "is not a time" in tools.BrainToolsMixin.run_tasks_tool(
        brain, {"action": "update", "id": tid, "title": "", "details": "", "status": "", "due": "whenever-ish"})


def test_schedules_in_the_gap_are_told_in_their_own_words(tmp_path):
    c = Clock(datetime(2026, 12, 16, 11, 0))
    said = []
    sch = schedule.Schedules(Store(tmp_path / "s.db"), lambda *due: said.append(due), clock=c.now)
    sch.run_tool({"action": "add", "title": "Tides", "dates": [{"at": "2026-12-16T12:30", "say": "Low tide now."}]})
    sch.run_tool({"action": "add", "title": "Vitamins", "say": "Take your vitamins.", "times": ["15:00"]})
    s = _setup(tmp_path, c, schedules=sch)
    sch.held = s.away.held
    s.away.beat()
    c.sleep(int(4.5 * 3600))
    sch.tick()
    assert said == []                                                 # nothing fires on its own
    out = s.cu.tick()
    assert out["spoken"] == ("While your Mac was asleep, two things came up: tides at 12:30, low tide now, about 3 hours ago; "
                             "and vitamins at 3 o'clock, take your vitamins, 30 minutes ago.")
    assert "schedule id 2" in out["context"] and [i["title"] for i in sch.items()] == ["Vitamins"]
    sch.tick()
    assert said == []


def test_timers_that_end_in_a_sleep_are_told_and_survive_a_restart(tmp_path):
    c = Clock()
    store = Store(tmp_path / "nova.db")
    rung = []
    tm = instant.Timers(rung.append, store=store, clock=c.time, start=False)
    tm.add(10 * 60, "tea")
    tm.add(60 * 60, "oven")
    tm2 = instant.Timers(rung.append, store=store, clock=c.time, start=False)    # Nova restarted
    assert [t["label"] for t in tm2.items] == ["tea", "oven"]
    s = _setup(tmp_path, c, timers=tm2)
    tm2.held = s.away.held
    s.away.beat()
    c.sleep(45 * 60)
    assert tm2.tick() == [] and rung == []                            # held for the catch-up
    out = s.cu.tick()
    assert out["spoken"] == "While your Mac was asleep, one thing came up: the tea timer, done 35 minutes ago."
    assert [t["label"] for t in tm2.items] == ["oven"]
    for _ in range(40):                                               # awake: the watch beats every few seconds
        c.run(30)
        s.away.beat()
    assert tm2.tick() == ["oven"] and rung == ["oven"]               # no gap: rings as normal
    assert tm2.cancel_all() == 0


def test_brief_missed_in_a_sleep_is_offered_not_given(tmp_path):
    c = Clock(datetime(2026, 12, 16, 7, 50))
    store = Store(tmp_path / "nova.db")
    google = SimpleNamespace(configured=lambda: True, signed_in=lambda: ["home"])
    settings = SimpleNamespace(get=lambda: {"brief": {"enabled": True, "time": "08:30"},
                                            "quiet_hours": ["22:00", "07:00"], "catch_up": {"enabled": True}})
    briefs = []
    engine = pro.Proactive(store, settings, {"google": google}, lambda k, d: briefs.append(k) or {},
                           lambda n: None, is_user_active=lambda: True, is_screen_on=lambda: True,
                           in_meeting_fn=lambda: False, now=c.now, log_path=None)
    engine._refresh_calendar = lambda now, force=False: None
    s = _setup(tmp_path, c, proactive=engine)
    engine.held = s.away.held
    s.away.beat()
    c.sleep(60 * 60)                                                  # 07:50 to 08:50
    assert engine._brief_due(c.now(), engine.cfg()) is False
    out = s.cu.tick()
    assert out["spoken"] == ("While your Mac was asleep, one thing came up: your morning brief, ready when you "
                             "want it. Want it now?")
    c.run(60)
    assert engine._brief_due(c.now(), engine.cfg()) is False           # offered: given when the user asks
    assert briefs == []


def test_most_important_first_and_at_most_three_named():
    now = datetime(2026, 12, 16, 15, 40)
    base = {"reason": "asleep", "asked": True}
    items = [{**base, "kind": "nudge", "rank": 7, "title": "Taxes", "at": "2026-12-16T15:00:00",
              "due": "2026-12-14T15:00:00", "task_id": 1},
             {**base, "kind": "reminder", "rank": 2, "title": "Call Omar", "at": "2026-12-16T15:00:00", "task_id": 2},
             {**base, "kind": "meeting_on", "rank": 1, "title": "Standup", "at": "2026-12-16T15:20:00"},
             {**base, "kind": "timer", "rank": 3, "title": "tea", "at": "2026-12-16T15:15:00"},
             {**base, "kind": "brief", "rank": 6, "title": "Morning brief", "at": "2026-12-16T08:30:00"}]
    line = catchup.spoken(items, now)
    assert line == ("While your Mac was asleep, five things came up: Standup at 3:20, still going; "
                    "your 3 o'clock reminder, call Omar, 40 minutes ago; the tea timer, done 25 minutes ago; and 2 more.")
    assert chr(0x2014) not in line and "Claude" not in line


def test_gap_reason_sleep_or_stall():
    c = Clock()
    store = SimpleNamespace(get_state=lambda k, d=None: d, set_state=lambda k, v: None)
    a = catchup.Away(store, Cfg(), clock=c.time, mono=c.mono)
    c.sleep(600)
    assert a.beat()["reason"] == "asleep"
    c.run(600)                                                        # both clocks moved: Nova was stalled
    assert a.beat()["reason"] == "away"
    c.run(60)
    assert a.beat() is None


def _nova():
    said = []
    n = SimpleNamespace(_say=said.append, todo_pending=None, overlay=SimpleNamespace(state=lambda s: None),
                        brain=SimpleNamespace(archive=lambda *a: None, history=[]),
                        listener=SimpleNamespace(show_level=False), follow_up_s=lambda: 8, in_quiet_hours=lambda: False)
    return n, said


def test_nova_says_it_once_and_keeps_the_items_in_context(monkeypatch):
    monkeypatch.setattr(commands, "notify", lambda *a: None)
    n, said = _nova()
    p = {"spoken": "While your Mac was asleep, one thing came up: your 3 o'clock reminder, call Omar, 40 minutes ago. "
                   "Done, snooze, or drop it?", "context": "[while you were away 1] ... task id 7 ...", "asked": True,
         "todo_id": 7}
    commands.CommandsMixin.on_catch_up(n, p)
    assert said == [p["spoken"]]
    assert "task id 7" in n.brain.history[0]["content"][0]["text"] and n.brain.history[1]["role"] == "assistant"
