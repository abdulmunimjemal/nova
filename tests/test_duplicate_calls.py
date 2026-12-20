"""One reply that repeats a tool call runs it once (the fast model sometimes sends the same call many times)."""
from novakit.app.conversation import duplicate_call


def test_exact_repeat_is_skipped():
    seen = set()
    assert duplicate_call("timer", {"action": "set", "minutes": 5}, seen) == ""
    assert duplicate_call("timer", {"minutes": 5, "action": "set"}, seen).startswith("Not run")
    assert duplicate_call("timer", {"action": "set", "minutes": 6}, seen) == ""


def test_long_jobs_run_once_per_reply_even_when_worded_differently():
    seen = set()
    assert duplicate_call("ask_agent", {"question": "a deck"}, seen) == ""
    assert duplicate_call("ask_agent", {"question": "a deck", "agent": "claude"}, seen).startswith("Not run")
    assert duplicate_call("open_app", {"name": "Notes"}, seen) == ""
