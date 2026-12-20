"""front_running reads the active app fresh (window list + per-pid), not NSWorkspace's cached answer."""
from novakit.hands import apps


class _App:
    def __init__(self, pid, active):
        self.pid, self.active = pid, active

    def isActive(self):
        return self.active

    def processIdentifier(self):
        return self.pid


def test_front_running_takes_the_active_window_owner(monkeypatch):
    wins = [{"kCGWindowOwnerPID": 10, "kCGWindowLayer": 25}, {"kCGWindowOwnerPID": 11, "kCGWindowLayer": 0},
            {"kCGWindowOwnerPID": 12, "kCGWindowLayer": 0}]
    monkeypatch.setattr(apps.Q, "CGWindowListCopyWindowInfo", lambda *a: wins)
    by_pid = {10: _App(10, True), 11: _App(11, False), 12: _App(12, True)}
    monkeypatch.setattr(apps, "running", by_pid.get)
    assert apps.front_running().pid == 12          # layer 25 overlay skipped; inactive 11 skipped
