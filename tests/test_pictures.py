"""Screenshots for the user, and a look that shows every monitor. Nothing real is captured."""
from types import SimpleNamespace

from novakit.hands import computer, pictures, screen_run


def win(name, number, w=800, h=600, layer=0):
    return {"kCGWindowOwnerName": name, "kCGWindowNumber": number, "kCGWindowLayer": layer, "kCGWindowBounds": {"Width": w, "Height": h}}


def test_the_window_is_found_by_the_apps_name():
    windows = [win("Notes", 1, layer=25), win("Notes", 2, h=20), win("Notes Helper", 3), win("Notes", 4), win("Notes", 5)]
    assert pictures.window_of("notes", windows) == 4 and pictures.window_of("notes h", windows) == 3
    assert pictures.window_of("Mail", windows) is None


def fake_run(tmp_path, seen, works=True):
    def run(cmd, **_kw):
        seen.append(cmd)
        if cmd[0] == "screencapture" and works:
            (tmp_path / cmd[-1].rsplit("/", 1)[-1]).write_bytes(b"png")
        return SimpleNamespace(returncode=0, stdout=f"{tmp_path}\n")
    return run


def test_a_window_or_a_monitor_is_saved_where_screenshots_go(tmp_path):
    seen = []
    out = pictures.take("Notes", 1, run=fake_run(tmp_path, seen), find=lambda app: 42, copy=lambda p: True)
    assert out.startswith("Taken: Notes's window") and "clipboard" in out and seen[-1][1:5] == ["-x", "-o", "-l", "42"]
    assert "monitor 2" in pictures.take("", 2, run=fake_run(tmp_path, seen), copy=lambda p: True) and seen[-1][2:4] == ["-D", "2"]


def test_it_says_when_there_is_no_picture(tmp_path):
    assert "no window" in pictures.take("Mail", 1, run=fake_run(tmp_path, []), find=lambda app: None)
    assert "Screen Recording" in pictures.take("", 1, run=fake_run(tmp_path, [], works=False), copy=lambda p: True)


def test_every_other_monitor_is_seen_too(monkeypatch):
    screens = [{"id": i, "index": i, "name": f"d{i}", "main": i == 1, "x": 0, "y": 0, "w": 100, "h": 100} for i in (1, 2, 3)]
    monkeypatch.setattr(computer, "_displays", lambda: screens)
    monkeypatch.setattr(computer.Computer, "screenshot", lambda self: f"shot {self.display['index']}".encode())
    c = computer.Computer()
    c.target(2)
    asked, cfg = [], {}

    class Brain(screen_run.ScreenRunMixin):
        computer = c

        def _cfg(self, name):
            return cfg
    assert Brain().other_monitors() == [(1, b"shot 1"), (3, b"shot 3")] and c.display["index"] == 2

    def filtered(display, plan, size):
        asked.append(plan)
        if display["index"] == 3:
            raise screen_run.capture_mod.CaptureRefused("nothing of it may be shown")
        return b"without the hidden app"
    monkeypatch.setattr(screen_run.capture_mod, "screenshot", filtered)
    for cfg in ({"hidden_apps": ["Some Chat"]}, {"private_app": "Notes"}):       # the plan holds on every monitor
        assert Brain().other_monitors() == [(1, b"without the hidden app")] and asked[-1] == cfg


def test_an_app_nova_just_worked_in(monkeypatch):
    b = SimpleNamespace(moves=[("open_app", {"name": "Some Recorder"}, "")], last_view="App: Notes | window: x", moved_at=100.0)
    monkeypatch.setattr(screen_run.time, "time", lambda: 105.0)
    worked = screen_run.ScreenRunMixin.worked_in
    assert worked(b, "some recorder") and worked(b, "Notes") and not worked(b, "Some Dictation")
    b.moved_at = 60.0
    assert not worked(b, "Some Recorder")


def test_reading_an_app_says_what_is_open_on_the_other_monitors(monkeypatch):
    one, two = {"index": 1, "name": "a"}, {"index": 2, "name": "b"}
    lay = {"active": one, "windows": [("Notes", "Shopping", one), ("Preview", "Invoice", two), ("Some Chat", "", two)]}
    monkeypatch.setattr(screen_run, "screen_layout", lambda: lay)

    class Brain(screen_run.ScreenRunMixin):
        def visible_layout(self, lay):
            return {**lay, "windows": [w for w in lay["windows"] if w[0] != "Some Chat"]}       # a hidden app
    said = Brain().on_other_monitors()
    assert said.endswith("look shows: Preview: Invoice (monitor 2).")
    assert "Notes: Shopping (monitor 1)" in Brain().on_other_monitors("preview") and "Preview" not in Brain().on_other_monitors("preview")
    lay["windows"] = lay["windows"][:1]
    assert Brain().on_other_monitors() == ""
