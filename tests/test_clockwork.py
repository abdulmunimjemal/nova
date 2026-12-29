"""The clockwork: one timer thread for every scheduled feature. Due times run on a fake clock (run_due, no thread);
the last test registers every scheduled feature Nova has and counts the threads once they are idle."""
import threading
import time
from datetime import datetime
from types import SimpleNamespace

from novakit.app import instant
from novakit.assistant import activity, catchup, schedule, todo
from novakit.core.clockwork import MAX_BACKOFF_S, Clockwork
from novakit.core.store import Store
from tests.test_location import make as make_locator
from tests.test_proactive import MON, Harness, at


def fake():
    t = [0.0]
    return t, Clockwork(clock=lambda: t[0])


def settle(cw, s=2.0):
    end = time.monotonic() + s
    while any(j.running for j in cw.jobs) and time.monotonic() < end:
        time.sleep(0.005)


def test_a_job_runs_on_its_interval_and_once_jobs_run_once():
    t, cw = fake()
    ran = []
    cw.every("tick", 5, lambda: ran.append(("tick", t[0])))
    cw.after(7, "once", lambda: ran.append(("once", t[0])))
    for t[0] in range(0, 21):
        cw.run_due()
    assert ran == [("tick", 5), ("once", 7), ("tick", 10), ("tick", 15), ("tick", 20)]
    assert [j.name for j in cw.jobs] == ["tick"]


def test_a_job_says_when_it_is_next_due():
    t, cw = fake()
    ran = []
    cw.every("timers", 30, lambda: ran.append(t[0]) or 2, first=0)     # it knows something is due in 2 s
    for t[0] in range(0, 7):
        cw.run_due()
    assert ran == [0, 2, 4, 6]


def test_a_failing_job_waits_longer_each_time_and_the_others_keep_going():
    t, cw = fake()
    ran = []
    bad = cw.every("bad", 10, lambda: 1 / 0)
    cw.every("good", 10, lambda: ran.append(t[0]))
    waits = []
    while len(waits) < 7:
        t[0] = min(j.next_at for j in cw.jobs)
        before = bad.next_at
        cw.run_due()
        if bad.next_at != before:
            waits.append(round(bad.next_at - t[0]))
    assert waits == [20, 40, 80, 160, 320, 640, MAX_BACKOFF_S]
    assert bad.last_error.startswith("ZeroDivisionError") and len(ran) > 100


def test_poke_runs_a_job_now_or_right_after_the_run_in_progress():
    t, cw = fake()
    ran, gate = [], threading.Event()
    job = cw.every("look", 60, lambda: ran.append(t[0]))
    t[0] = 3
    job.poke()
    assert cw.run_due() == ["look"] and ran == [3]
    slow = cw.every("slow", 60, lambda: gate.wait(2), slow=True, first=0)
    cw.run_due()                                   # starts on its own thread
    slow.poke()                                    # while it runs: again as soon as it ends
    assert cw.run_due() == []                      # never two runs of one job at once
    gate.set()
    settle(cw)
    assert slow.next_at == t[0]


def test_a_cancelled_job_never_runs_again():
    t, cw = fake()
    ran = []
    job = cw.every("x", 1, lambda: ran.append(t[0]))
    t[0] = 1
    cw.run_due()
    job.cancel()
    t[0] = 5
    assert cw.run_due() == [] and ran == [1] and cw.jobs == []


def test_the_thread_wakes_for_a_new_job_and_stops_at_once():
    cw = Clockwork().start()
    done = threading.Event()
    cw.every("long", 3600, lambda: None)           # the thread sleeps until this one
    cw.after(0.01, "soon", done.set)               # a new, earlier job wakes it
    assert done.wait(1)
    t0 = time.monotonic()
    cw.stop()
    assert time.monotonic() - t0 < 0.5 and not cw._thread.is_alive()


def test_every_scheduled_feature_idles_on_one_thread(tmp_path, monkeypatch):
    monkeypatch.setattr(catchup, "TICK_S", 0.05)
    monkeypatch.setattr("novakit.assistant.location.TICK_S", 0.05)
    store = Store(tmp_path / "nova.db")
    away = catchup.Away(store, None)
    h = Harness(at(MON, 10, 0), settings={"brief": {"enabled": False}})
    h.p.tick_seconds, h.p.log_path = 0.05, None
    base = threading.active_count()
    cw = Clockwork().start()
    features = [
        activity.Activity(reader=lambda: {}, every_s=0.05, path=tmp_path / "a.json").start(cw),
        todo.Reminders(todo.Todo(store), lambda *a: None, every_s=0.05).start(cw),
        schedule.Schedules(store, lambda *due: None, clock=lambda: datetime.now().astimezone()).start(cw, 0.05),
        make_locator(tmp_path).start(cw),
        instant.Timers(lambda label: None, poll_s=0.05).start(cw),
        catchup.CatchUp(store, None, away, present=lambda: False, user=lambda: "Sam").start(cw),
    ]
    h.p.start(cw)
    warm = SimpleNamespace(n=0)
    cw.every("keep warm", 0.05, lambda: setattr(warm, "n", warm.n + 1), slow=True, first=0)
    time.sleep(0.4)                                # every job has run several times
    assert {j.name for j in cw.jobs} >= {"activity", "to-do reminders", "schedules", "location", "timers",
                                         "catch-up", "proactive", "keep warm"}
    assert all(j.errors == 0 for j in cw.jobs) and warm.n >= 3
    for _ in range(50):                            # between runs: only the clock's own thread
        if threading.active_count() == base + 1:
            break
        time.sleep(0.01)
    assert threading.active_count() == base + 1
    for f in features:
        f.stop()
    h.p.stop()
    cw.stop()
