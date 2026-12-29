"""Hands: parsing the model's steps, held input always let go, the kill switch, and act in each mode.
Fakes only: no real input is ever posted."""
import pytest

from novakit.hands import actgrammar, apps, ax, axact, axpost, axread, axtable, computer, fasthands, inputs
from novakit.hands import keynames, mousefields, opener, stopping, takeover, windows


def test_key_combos_parse_leniently_and_junk_is_refused():
    assert keynames.parse_combo("⌘⇧T") == ["cmd", "shift", "t"]
    assert keynames.parse_combo("cmd+nonsense") is None


def test_any_failure_lets_go_of_held_input():
    rec, n = inputs.RecordingPoster(), [0]

    def check():
        n[0] += 1
        if n[0] > 3:
            raise inputs.Stopped("user took over")
    i = inputs.Input("drive", poster=rec, check=check)
    i.hold("shift")
    with pytest.raises(inputs.Stopped):
        i.click(5, 5)
    assert i.held.empty and (rec.posted[-1]["kind"], rec.posted[-1]["key"]) == ("key_up", "shift")


def test_guide_mode_never_posts():
    i = inputs.Input("guide", poster=inputs.RecordingPoster())
    with pytest.raises(inputs.Stopped):
        i.click(1, 1)
    assert i.poster.posted == []


def test_model_steps_are_parsed_leniently():
    steps, bad = actgrammar.normalize("Sure:\n```\n- click(10, 20)\n2. double 5 6\n* type e12 “it’s ok”\n"
                                      "press ⌘⇧T\nclick 40 50 right x2\nwait 1500\n```\nDone.")
    assert not bad and [s["do"] for s in steps] == ["click", "click", "type", "key", "click", "wait"]
    assert steps[1]["count"] == 2 and steps[2]["text"] == "it's ok" and steps[4]["button"] == "right"
    steps, bad = actgrammar.normalize([{"action": "dblclick", "coordinate": [10, 20]}, {"do": "sleep", "duration": 2}])
    assert not bad and steps[0] == {"do": "click", "x": 10, "y": 20, "button": "left", "count": 2} and steps[1]["ms"] == 2000


def test_steps_over_the_limits_are_refused():
    _, bad = actgrammar.normalize(["wait 12000", 'type "unterminated', "click 1 2 x4", {"do": "type", "text": "x" * 2001}])
    assert len(bad) == 4


def test_links_open_only_web_and_mail():
    assert opener.link_url("https://example.com") == "https://example.com"
    for bad in ("javascript:alert(1)", "file:///etc/passwd"):
        with pytest.raises(opener.LinkError):
            opener.link_url(bad)


class FakeEsc:
    def __init__(self):
        self.queue, self.presses = [], []

    def poll(self):
        if self.queue:
            self.presses.append(self.queue.pop(0))
        return len(self.presses) >= 2


def test_esc_once_silences_twice_kills(monkeypatch):
    monkeypatch.setattr(takeover, "mod_flags", lambda: 0)
    w, seen = takeover.KillWatch(), []
    w.esc = FakeEsc()
    w.on_escape.append(lambda: seen.append("esc"))
    w.on_kill.append(lambda: seen.append("kill"))
    w.esc.queue = [1.0]
    assert w.tick(now=1.0) == "escape"
    w.esc.queue = [1.3]
    assert w.tick(now=1.3) == "kill" and seen == ["esc", "kill"]


def test_clicks_never_land_on_another_app_but_pass_invisible_overlays():
    stack = [{"x": 0, "y": 0, "w": 50, "h": 50, "target": False}, {"x": 0, "y": 0, "w": 500, "h": 500, "target": True}]
    assert "another app" in windows.off_target([(10, 10)], stack)
    assert windows.off_target([(100, 100)], stack) is None
    strip = {"x": 0, "y": 0, "w": 350, "h": 1400, "target": False, "owner": "Overlay", "pid": 7, "layer": 2147483628}
    page = {"x": 0, "y": 0, "w": 2560, "h": 1336, "target": True, "owner": "Google Chrome", "pid": 9, "layer": 0}
    assert windows.off_target([(107, 272)], [strip, page], "Google Chrome", lambda x, y: 9) is None
    assert windows.off_target([(107, 272)], [strip, page], "Google Chrome", lambda x, y: 7)
    overlay = {"x": 0, "y": 0, "w": 2560, "h": 1440, "target": False, "owner": "Banner", "pid": 5, "layer": 21}
    assert windows.off_target([(900, 700)], [overlay, page], "Google Chrome", lambda x, y: 9) is None


class FakeComputer:
    events: list = []
    size, scale = (1000, 800), 1.0
    display = {"x": 0, "y": 0, "w": 1000, "h": 800, "id": 1}

    def key(self, combo, repeat=1, hold_s=0.0):
        FakeComputer.events.append(("key", combo))

    def type_text(self, text, check=None):
        FakeComputer.events.append(("type", text))

    def scroll_front(self, d, n=3):
        FakeComputer.events.append(("scroll", d))

    def to_global(self, xy):
        return type("P", (), {"x": float(xy[0]), "y": float(xy[1])})()


@pytest.fixture
def hands(monkeypatch):
    FakeComputer.events = []
    rec = inputs.RecordingPoster()
    monkeypatch.setattr(fasthands.computer, "Computer", FakeComputer)
    monkeypatch.setattr(inputs, "HIDPoster", lambda: rec)
    monkeypatch.setattr(inputs, "PidPoster", lambda pid: rec)
    monkeypatch.setattr(axtable, "lookup", lambda i: (object(), {}) if i.startswith("e") else None)
    monkeypatch.setattr(axtable, "frame_of", lambda i: {"x": 10, "y": 20, "w": 100, "h": 30})
    monkeypatch.setattr(apps, "bring_forward", lambda el: None)
    monkeypatch.setattr(axread, "describe", lambda el: {"role": "AXButton", "title": "OK"})
    monkeypatch.setattr(ax, "pid_of", lambda el: 42)
    monkeypatch.setattr(apps, "front_app", lambda: {"pid": 42, "name": "Test"})
    monkeypatch.setattr(axread, "element_at", lambda x, y: {"role": "AXButton", "title": "Here", "pid": 42})
    monkeypatch.setattr(ax, "secure_input_on", lambda: False)
    monkeypatch.setattr(axact, "press", lambda i: FakeComputer.events.append(("press", i)) or True)
    monkeypatch.setattr(apps, "app_pid", lambda name: 42)
    h = fasthands.FastHands()
    h.screen, h.restrict_clicks, h.rec = FakeComputer(), False, rec
    monkeypatch.setattr(h, "see", lambda app="", query="", max_items=90: "VIEW")
    monkeypatch.setattr(h, "settle", lambda url0=None, since=None: None)
    monkeypatch.setattr(h, "front", lambda pid: None)
    monkeypatch.setattr(stopping, "takeover", None)
    return h


def downs(hands):
    return [e for e in hands.rec.posted if e["kind"] == "down"]


def test_held_keys_are_let_go_when_the_batch_ends(hands):
    assert "let go of shift" in hands.act(["hold shift", "click 10 10"]).body
    assert hands.rec.posted[-1]["kind"] == "key_up" and hands.rec.posted[-1]["key"] == "shift"


@pytest.mark.parametrize("do, button, clicks", [("click", "left", 1), ("double_click", "left", 2), ("right_click", "right", 1)])
def test_a_target_only_the_picture_shows_is_clicked_where_the_grounder_points(hands, monkeypatch, do, button, clicks):
    monkeypatch.setattr(hands, "resolve_target", lambda desc, pid, typing=False: {"point": (300.0, 400.0)})
    assert hands.act([{"do": do, "target": "the blue shape"}]).status == "done"
    assert len(downs(hands)) == clicks and all(e.get("button", "left") == button for e in downs(hands))


@pytest.mark.parametrize("mode, status", [("dry_run", "dry"), ("guide", "refused")])
def test_dry_run_and_guide_send_nothing(hands, mode, status):
    hands.mode = mode
    assert hands.act([{"do": "click", "id": "e1"}, "click 5 5", {"do": "type", "id": "e2", "text": "hi"}]).status == status
    assert FakeComputer.events == [] and hands.rec.posted == []


def test_esc_twice_stops_and_pixels_wait_for_a_new_look(hands):
    hands.killed_at = 10**9
    assert hands.act(["click 5 5", "click 6 6"]).status == "stopped"
    assert "new look" in hands.act(["click 5 5"]).body
    hands.killed_at = 0
    hands.note_look()
    assert hands.act(["click 5 5"]).status == "done"


def test_takeover_stops_drive_but_not_background(hands, monkeypatch):
    t = type("T", (), {"mark": staticmethod(lambda: 0.0), "pointer": staticmethod(lambda: (1.0, 1.0)),
                       "user_active_since": staticmethod(lambda t, tolerance="standard": True)})
    monkeypatch.setattr(stopping, "takeover", t)
    assert hands.act(["click 5 5"]).status == "stopped"
    hands.mode = "background"
    monkeypatch.setattr(axpost, "background_click", lambda pid, x, y: {"ok": True})
    hands.note_look()
    assert hands.act(["click 5 5"]).status == "done"


def test_grid_coordinates_are_converted_to_pixels(hands):
    hands.coord_space = "norm1000"
    hands.act(["click 500 500"])
    assert (downs(hands)[0]["x"], downs(hands)[0]["y"]) == (500, 400)


def test_every_verb_passes_the_safety_gate(hands):
    seen = []
    hands.safety = lambda name, inp, ctx: seen.append(name) or {"verdict": "allow"}
    hands.act(["move 5 5", "click 5 5 middle", "click 5 5 x3", "drag 1 1 9 9", "scroll 5 5 0 100",
               "hold shift", "release all", "hold mouse", "release mouse"])
    assert {"mouse_move", "middle_click", "triple_click", "left_click_drag", "scroll", "hold_key",
            "left_mouse_down", "left_mouse_up"} <= set(seen)


def watch(hands, *answers):
    left = list(answers)
    hands.changed_since = lambda t, seconds=0: left.pop(0)


@pytest.mark.parametrize("answers, sent", [((False, False), False), ((True,), True), ((None, None), True)])
def test_keys_after_a_click_that_changed_nothing_are_held_back(hands, answers, sent):
    watch(hands, *answers)
    out = hands.act([{"do": "click", "id": "e1"}, {"do": "key", "keys": "return"}])
    assert (("key", "return") in FakeComputer.events) == sent
    assert sent or out.failed


def test_keys_go_out_when_a_text_field_has_the_focus(hands, monkeypatch):
    watch(hands, False)
    monkeypatch.setattr(axread, "focused_element", lambda pid=None: {"role": "AXTextArea"})
    hands.act([{"do": "click", "id": "e1"}, {"do": "key", "keys": "return"}])
    assert ("key", "return") in FakeComputer.events


def test_all_mouse_event_builders_carry_the_same_movement_and_click_fields(monkeypatch):
    Q = pytest.importorskip("Quartz")
    posted = []
    monkeypatch.setattr(Q, "CGEventPost", lambda tap, ev: posted.append(ev))
    monkeypatch.setattr(Q, "CGEventPostToPid", lambda pid, ev: posted.append(ev))
    monkeypatch.setattr(computer, "_note", lambda ev: None)
    monkeypatch.setattr(inputs, "window_at", lambda pid, x, y: None)
    monkeypatch.setattr(mousefields, "_last", {})

    def fields(ev):
        n = lambda f: Q.CGEventGetIntegerValueField(ev, f)
        return (n(Q.kCGMouseEventDeltaX), n(Q.kCGMouseEventDeltaY), n(Q.kCGMouseEventClickState),
                Q.CGEventGetDoubleValueField(ev, Q.kCGMouseEventPressure))
    down, drag, up, move = Q.kCGEventLeftMouseDown, Q.kCGEventLeftMouseDragged, Q.kCGEventLeftMouseUp, Q.kCGEventMouseMoved
    c, hid = computer.Computer.__new__(computer.Computer), inputs._QuartzPoster()
    names = {move: "move", down: "down", drag: "drag", up: "up"}
    pid = inputs.PidPoster(42)
    for build in (lambda k, x, y: c._mouse(k, Q.CGPointMake(x, y)), fasthands._mouse_event,
                  lambda k, x, y: pid.post({"kind": names[k], "x": x, "y": y}),
                  lambda k, x, y: posted.append(hid.build({"kind": names[k], "x": x, "y": y}, set()))):
        mousefields._last.clear()
        posted.clear()
        for k, x, y in ((move, 100, 100), (move, 107, 96), (down, 107, 96), (drag, 110, 90), (up, 110, 90)):
            build(k, x, y)
        assert [fields(e) for e in posted[1:]] == [(7, -4, 0, 0.0), (0, 0, 1, 1.0), (3, -6, 1, 1.0), (0, 0, 1, 0.0)]


def moving_screen(hands, start_after=0.1, moves_for=0.3):
    """A screen that answers each press: it starts moving a moment later and keeps moving for a while."""
    import time
    pressed = []
    real_press = axact.press

    def press(i):
        pressed.append((i, time.monotonic()))
        return real_press(i)

    def changed(t, seconds=0.0):
        if not pressed:
            return None
        begin = pressed[-1][1] + start_after
        moves = [begin + k * 0.02 for k in range(int(moves_for / 0.02))]
        hit = next((m for m in moves if m > t), None)
        if hit is None or hit > time.monotonic() + seconds:
            time.sleep(max(0.0, min(seconds, (hit or 0) - time.monotonic())) if hit else seconds)
            return False
        time.sleep(max(0.0, hit - time.monotonic()))
        return True
    hands.changed_since = changed
    return press, pressed


def test_a_step_on_the_next_screen_acts_on_that_screen_not_the_one_before(hands, monkeypatch):
    import time
    press, pressed = moving_screen(hands)
    monkeypatch.setattr(axact, "press", press)
    shown = lambda: pressed and time.monotonic() > pressed[-1][1] + 0.4     # the new screen once it is still
    monkeypatch.setattr(hands, "resolve_target", lambda desc, pid, typing=False: {"id": "e_new" if shown() else "e_old"})
    assert hands.act([{"do": "click", "id": "e1"}, {"do": "click", "target": "Save"}]).status == "done"
    assert [i for i, _ in pressed] == ["e1", "e_new"]


def test_a_short_wait_ends_once_the_screen_has_answered(hands, monkeypatch):
    import time
    press, _ = moving_screen(hands)
    monkeypatch.setattr(axact, "press", press)
    t = time.monotonic()
    hands.act([{"do": "click", "id": "e1"}, {"do": "wait", "seconds": 3}])
    assert time.monotonic() - t < 1.5


@pytest.mark.parametrize("page_in_front", [True, False])
def test_a_scroll_goes_to_the_page_only_when_its_browser_is_in_front(hands, monkeypatch, page_in_front):
    from novakit.hands import webpage
    sent = []
    monkeypatch.setattr(webpage, "in_front", lambda: page_in_front)
    monkeypatch.setattr(webpage, "web_js_allowed", lambda: True)
    monkeypatch.setattr(webpage, "web_act", lambda steps: sent.append(steps) or ["scrolled down"])
    hands.act([{"do": "scroll", "direction": "down"}])
    assert bool(sent) == page_in_front and (("scroll", "down") in FakeComputer.events) != page_in_front


@pytest.mark.parametrize("settable, selects", [(True, True), (False, False)])
def test_typing_replaces_the_old_text_only_where_the_value_can_be_set(hands, monkeypatch, settable, selects):
    from novakit.hands import act_state
    monkeypatch.setattr(hands, "focus_field", lambda i: True)
    monkeypatch.setattr(ax, "settable", lambda el, name: settable)
    monkeypatch.setattr(act_state, "wait_typed", lambda read, text, replace, timeout=1.5: (True, text))
    assert hands.act([{"do": "type", "id": "e2", "text": "ls"}]).status == "done"
    assert (("key", "cmd+a") in FakeComputer.events) == selects and ("type", "ls") in FakeComputer.events


SCREENS = [{"id": 1, "index": 1, "name": "Built-in Retina Display", "builtin": True, "main": True,
            "x": 0, "y": 0, "w": 1512, "h": 982, "visible": {"x": 0, "y": 25, "w": 1512, "h": 957}},
           {"id": 2, "index": 2, "name": "LG HDR 4K", "builtin": False, "main": False,
            "x": 1512, "y": 0, "w": 2560, "h": 1440, "visible": {"x": 1512, "y": 25, "w": 2560, "h": 1415}},
           {"id": 3, "index": 3, "name": "Sidecar", "builtin": False, "main": False,
            "x": -1180, "y": 0, "w": 1180, "h": 820, "visible": {"x": -1180, "y": 0, "w": 1180, "h": 820}}]


@pytest.mark.parametrize("which, got", [("built-in", 1), ("external", 2), ("3", 3), ("lg hdr", 2), ("9", None),
                                        ("projector", None), ("", None)])
def test_the_display_the_model_names_is_found_in_any_language_of_its_name(which, got):
    from novakit.hands import displays
    d = displays.pick_display(which, SCREENS)
    assert (d or {}).get("id") == got


def test_a_window_goes_to_the_named_display_inside_its_menu_bar_and_dock(monkeypatch):
    from novakit.hands import displays
    set_to = {}
    monkeypatch.setattr(displays, "displays", lambda: SCREENS)
    monkeypatch.setattr(windows, "_front_window", lambda pid: "win")
    monkeypatch.setattr(ax, "attrs", lambda el: {})
    monkeypatch.setattr(ax, "frame_of", lambda d: {"x": 100, "y": 100, "w": 800, "h": 600})
    monkeypatch.setattr(windows.A, "AXValueCreate", lambda kind, v: v)
    monkeypatch.setattr(windows.A, "AXUIElementSetAttributeValue", lambda win, k, v: set_to.__setitem__(k, v) or 0)
    windows.window_place(5, "left half", display="external")
    assert (set_to["AXPosition"].x, set_to["AXPosition"].y, set_to["AXSize"].width) == (1512, 25, 1280)
    assert "LG HDR 4K (external)" in windows.window_place(5, "maximize", display="projector")


def test_a_name_opens_the_folder_of_that_name_at_home_or_on_the_disk_before_an_app():
    tree = {"/Users/sam": ["Downloads", "Projekte", "notes.txt"], "/": ["Applications", "Users"],
            "/Applications": ["Notes.app"]}
    is_folder = lambda p: p in ("/Users/sam", "/Users/sam/Downloads", "/Users/sam/Projekte", "/Applications", "/")
    find = lambda name: opener.resolve(name, home="/Users/sam", is_folder=is_folder, listdir=lambda d: tree.get(d, []))
    assert find("downloads") == ("folder", "/Users/sam/Downloads")
    assert find("projekte") == ("folder", "/Users/sam/Projekte")
    assert find("Applications") == ("folder", "/Applications")
    assert find("~") == ("folder", "/Users/sam") and find("notes.txt") is None
    assert find("notes") == ("app", "/Applications/Notes.app")


def test_spotlight_ranks_the_exact_name_first_and_skips_what_the_finder_hides(tmp_path, monkeypatch):
    import os
    import stat
    import subprocess
    from novakit.hands import spotlight
    doc, lock, other = tmp_path / "Budget.docx", tmp_path / "~$Budget.docx", tmp_path / "Budget notes old.txt"
    for f in (doc, lock, other):
        f.write_text("x")
    os.chflags(lock, stat.UF_HIDDEN)
    found = "\n".join(map(str, (other, lock, doc)))
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=found))
    assert [h["name"] for h in spotlight.find("budget.docx")] == ["Budget.docx", "Budget notes old.txt"]
