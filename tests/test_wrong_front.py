"""Keys and typing are refused when the app in front is not the one the model last looked at. No real input."""
from novakit.hands import apps, fasthands


def _fh(monkeypatch, front):
    f = fasthands.FastHands.__new__(fasthands.FastHands)
    f.web_only, f.mode, f.last_pid, f.last_mode, f.last_app = False, "drive", 1, "ax", "Terminal"
    monkeypatch.setattr(apps, "front_app", lambda: front)
    return f


def test_typing_into_an_app_that_was_not_looked_at_is_refused(monkeypatch):
    assert _fh(monkeypatch, {"pid": 2, "name": "Warp"})._wrong_front([{"do": "type", "text": "git log"}], None)
    assert _fh(monkeypatch, {"pid": 3, "name": "Notes"})._wrong_front([{"do": "key", "keys": "return"}], None)


def test_keys_go_ahead_where_the_model_looked_or_named_or_opened(monkeypatch):
    assert _fh(monkeypatch, {"pid": 1, "name": "Terminal"})._wrong_front([{"do": "type"}], None) is None
    assert _fh(monkeypatch, {"pid": 2, "name": "Warp"})._wrong_front([{"do": "type"}], 2) is None
    opened = [{"do": "open", "name": "Notes"}, {"do": "type", "text": "hi"}]
    assert _fh(monkeypatch, {"pid": 2, "name": "Warp"})._wrong_front(opened, None) is None
    assert _fh(monkeypatch, {"pid": 2, "name": "Warp"})._wrong_front([{"do": "click", "id": "e3"}], None) is None


def test_a_page_read_through_the_browser_counts_as_the_app_looked_at(monkeypatch):
    # 24 Dec 2026: the last view was a Chrome page, then WhatsApp came forward; the address-bar typing went into a chat.
    f = _fh(monkeypatch, {"pid": 9, "name": "WhatsApp"})
    f.last_mode, f.last_pid, f.last_app = "web", 4, "Google Chrome"
    steps = [{"do": "key", "keys": "cmd+l"}, {"do": "insert", "text": "a link"}, {"do": "key", "keys": "return"}]
    assert "WhatsApp is in front" in f._wrong_front(steps, None)


def _stopper(said_stop):
    f = fasthands.FastHands.__new__(fasthands.FastHands)
    f.killed_at, f._run_started, f.mode, f.web_only = 0.0, 1.0, "drive", False
    f.voice_stopped = lambda: said_stop
    return f


def test_a_spoken_stop_stops_the_steps_already_running():
    assert "said stop" in _stopper(True)._stop_reason(None)
    assert _stopper(False)._stop_reason(None) is None
