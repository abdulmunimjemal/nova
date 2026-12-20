"""Keys and typing are refused when a terminal the model did not look at is in front."""
from novakit.hands import apps
from novakit.hands import axtable
from novakit.hands import fasthands


def _fh(monkeypatch, front):
    f = fasthands.FastHands.__new__(fasthands.FastHands)
    f.web_only, f.mode, f.last_pid, f.last_mode, f.last_app = False, "drive", 1, "ax", "Terminal"
    monkeypatch.setattr(apps, "front_app", lambda: front)
    return f


def test_typing_into_another_terminal_is_refused(monkeypatch):
    f = _fh(monkeypatch, {"pid": 2, "name": "Warp"})
    out = f._wrong_front([{"do": "type", "text": "git log"}], None)
    assert out and "Warp is in front, not Terminal" in out


def test_same_app_or_non_terminal_or_named_passes(monkeypatch):
    assert _fh(monkeypatch, {"pid": 1, "name": "Terminal"})._wrong_front([{"do": "type"}], None) is None
    assert _fh(monkeypatch, {"pid": 2, "name": "Google Chrome"})._wrong_front([{"do": "key"}], None) is None
    assert _fh(monkeypatch, {"pid": 2, "name": "Warp"})._wrong_front([{"do": "type"}], 2) is None
    assert _fh(monkeypatch, {"pid": 2, "name": "Warp"})._wrong_front([{"do": "click", "id": "e1"}], None) is None


def test_id_pid_reads_the_owner():
    with axtable._lock:
        axtable._ids["e999999"] = {"el": None, "pid": 4242, "key": None, "snap": None, "t": 0, "tables": set()}
    try:
        assert axtable.id_pid("e999999") == 4242 and axtable.id_pid("e0") is None
    finally:
        with axtable._lock:
            axtable._ids.pop("e999999", None)
