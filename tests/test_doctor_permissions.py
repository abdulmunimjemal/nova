"""Opening a permission pane asks macOS first, so Nova is listed there on a new Mac."""
from novakit.setup import doctor


def test_open_pane_asks_before_opening(monkeypatch):
    calls = []
    monkeypatch.setattr(doctor.subprocess, "run", lambda *a, **k: calls.append(("open", a[0][1])) or type("R", (), {"returncode": 0})())
    assert doctor.open_pane("Screen Recording", asker=lambda n: calls.append(("ask", n)))
    assert calls[0] == ("ask", "Screen Recording") and calls[1][0] == "open" and "Privacy_ScreenCapture" in calls[1][1]


def test_unknown_pane_asks_nothing(monkeypatch):
    asked = []
    assert doctor.open_pane("Nothing", asker=asked.append) is False and asked == []
