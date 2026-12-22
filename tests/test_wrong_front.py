"""Keys and typing are refused when a terminal the model did not look at is in front."""
from novakit.hands import apps, fasthands


def _fh(monkeypatch, front):
    f = fasthands.FastHands.__new__(fasthands.FastHands)
    f.web_only, f.mode, f.last_pid, f.last_mode, f.last_app = False, "drive", 1, "ax", "Terminal"
    monkeypatch.setattr(apps, "front_app", lambda: front)
    return f


def test_typing_into_a_terminal_that_was_not_looked_at_is_refused(monkeypatch):
    assert _fh(monkeypatch, {"pid": 2, "name": "Warp"})._wrong_front([{"do": "type", "text": "git log"}], None)
    assert _fh(monkeypatch, {"pid": 1, "name": "Terminal"})._wrong_front([{"do": "type"}], None) is None
    assert _fh(monkeypatch, {"pid": 2, "name": "Warp"})._wrong_front([{"do": "type"}], 2) is None
