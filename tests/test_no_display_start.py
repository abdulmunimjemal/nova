"""Nova starts when macOS reports no displays (screen locked or asleep) and picks the real one up later."""
from novakit.hands import computer


def test_computer_starts_without_displays(monkeypatch):
    monkeypatch.setattr(computer, "_displays", lambda: [])
    c = computer.Computer()
    assert c.display["main"] and c.display["w"] > 0


def test_real_display_is_used_once_reported(monkeypatch):
    monkeypatch.setattr(computer, "_displays", lambda: [])
    c = computer.Computer()
    real = {"id": 5, "index": 1, "x": 0.0, "y": 0.0, "w": 3024.0, "h": 1964.0, "main": True}
    monkeypatch.setattr(computer, "_displays", lambda: [real])
    assert c.target(None)["id"] == 5
