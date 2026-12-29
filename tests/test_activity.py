from novakit.assistant import activity
from novakit.assistant.activity import Activity


def test_timeline_merges_visits_and_survives_a_restart(tmp_path):
    t = [1_000_000.0]
    a = Activity(reader=lambda: None, path=tmp_path / "a.json", clock=lambda: t[0])
    for cur in [{"app": "Google Chrome", "title": "Tax form", "url": "docs.google.com/forms/x"}] * 3 + \
               [None, {"app": "Slack", "title": "Priya", "url": ""}]:
        a.note(cur)
        t[0] += 5
    out = a.recent(30)
    assert "Tax form" in out and "Slack: Priya" in out
    assert out.count("Tax form") == 1                          # one visit, not three readings
    a.save()
    assert "Tax form" in Activity(reader=lambda: None, path=tmp_path / "a.json", clock=lambda: t[0]).recent(30)


def test_old_visits_are_forgotten(tmp_path):
    t = [1_000_000.0]
    a = Activity(reader=lambda: None, path=tmp_path / "a.json", clock=lambda: t[0])
    a.note({"app": "Notes", "title": "Groceries", "url": ""})
    t[0] += activity.KEEP_S + 60
    a.note({"app": "Mail", "title": "Inbox", "url": ""})
    assert [v["app"] for v in a.visits] == ["Mail"]


def test_nothing_is_read_while_a_password_is_typed_the_screen_is_locked_or_nova_is_in_front(monkeypatch):
    state = {"secure": False, "screen": True, "pid": 7}
    monkeypatch.setattr(activity.ax, "secure_input_on", lambda: state["secure"])
    monkeypatch.setattr(activity.proactive, "screen_is_on", lambda: state["screen"])
    monkeypatch.setattr(activity.capture, "own_pids", lambda: {1})
    monkeypatch.setattr(activity, "_own", {"at": -activity.OWN_EVERY_S, "pids": set()})
    monkeypatch.setattr(activity.apps, "front_app", lambda: {"name": "Notes", "pid": state["pid"], "window_title": "Groceries"})
    assert activity.read_front() == {"app": "Notes", "title": "Groceries", "url": ""}
    for key, value in (("secure", True), ("screen", False), ("pid", 1)):
        before = state[key]
        state[key] = value
        assert activity.read_front() == {}
        state[key] = before
