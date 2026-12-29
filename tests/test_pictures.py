"""A look at every monitor keeps the privacy plan on each of them. Nothing real is captured."""
from novakit.hands import computer, screen_run


def test_hidden_and_private_apps_stay_hidden_on_every_monitor(monkeypatch):
    screens = [{"id": i, "index": i, "name": f"d{i}", "main": i == 1, "x": 0, "y": 0, "w": 100, "h": 100} for i in (1, 2, 3)]
    monkeypatch.setattr(computer, "_displays", lambda: screens)
    c = computer.Computer()
    c.target(2)
    asked, cfg = [], {}

    class Brain(screen_run.ScreenRunMixin):
        computer = c

        def _cfg(self, name):
            return cfg

    def filtered(display, plan, size):
        asked.append(plan)
        if display["index"] == 3:
            raise screen_run.capture_mod.CaptureRefused("nothing of it may be shown")
        return b"filtered"
    monkeypatch.setattr(screen_run.capture_mod, "screenshot", filtered)
    for cfg in ({"hidden_apps": ["Some Chat"]}, {"private_app": "Notes"}):
        assert Brain().other_monitors() == [(1, b"filtered")] and asked[-1] == cfg and c.display["index"] == 2
