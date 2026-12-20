def test_in_two_minutes_is_two_whole_minutes_and_says_so():
    from datetime import datetime
    from novakit.assistant import todo as t
    now = datetime(2026, 12, 17, 1, 12, 37)
    due = t.to_dt("2026-12-17T01:14:37")
    assert t.say_when(due, now) == "in 2 minutes"


def test_the_models_tasks_tool_sets_snoozes_and_drops(tmp_path):
    from datetime import datetime, timedelta
    from types import SimpleNamespace
    from novakit.assistant import todo as t
    from novakit.brain import tools
    from novakit.core.store import Store
    store = Store(tmp_path / "nova.db")
    b = SimpleNamespace(store=store)
    hours = lambda n: (datetime.now() + timedelta(hours=n)).isoformat(timespec="seconds")  # noqa: E731
    run = lambda **k: tools.BrainToolsMixin.run_tasks_tool(b, {"action": "update", "id": 0, "title": "", "details": "",  # noqa: E731
                                                               "status": "", "due": "", **k})
    out = run(action="add", title="Call Omar", due=hours(2))
    assert out.startswith("Added task 1: Call Omar. I'll remind them ")
    first = t.to_dt(store.get_task(1)["due_at"])
    assert abs((first - datetime.now()).total_seconds() - 7200) < 120
    store.set_state("todo_reminded", {"1": {"stage": 1, "due": store.get_task(1)["due_at"]}})
    assert run(id=1, due=hours(1)).startswith("Task 1 updated, I'll remind them in ")
    assert "1" not in store.get_state("todo_reminded")         # it reminds again at the new time
    assert run(id=1, due="none") == "Task 1 updated, no reminder time." and store.get_task(1)["due_at"] is None
    assert run(id=1, status="waiting") == "Task 1 updated." and store.get_task(1)["status"] == "waiting_on_user"
    assert run(id=1, status="dropped") == "Task 1 updated." and store.get_task(1)["status"] == "dropped"
    assert "is not a time" in run(id=1, due="sometime-ish")
    assert run(id=99, status="done") == "There is no task 99."
