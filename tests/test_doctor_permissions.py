"""Opening a permission pane asks macOS first, so Nova is listed there on a new Mac."""
from novakit.setup import doctor


def test_open_pane_asks_before_opening(monkeypatch):
    calls = []
    monkeypatch.setattr(doctor.subprocess, "run", lambda *a, **k: calls.append("open") or type("R", (), {"returncode": 0})())
    assert doctor.open_pane("Screen Recording", asker=lambda n: calls.append("ask"))
    assert calls == ["ask", "open"]
