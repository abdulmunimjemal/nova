"""Hands: parsing the model's steps, held input always let go, the kill switch, and act in each mode.
Fakes only: no real input is ever posted."""
import pytest

from novakit.hands import actgrammar, apps, ax, axact, axpost, axread, axtable, computer, fasthands, inputs
from novakit.hands import keynames, mousefields, opener, stopping, streamguard, takeover, windows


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
    full = {"kCGWindowOwnerName": "Notification Center", "kCGWindowLayer": 21,
            "kCGWindowBounds": {"X": 0, "Y": 0, "Width": 1728, "Height": 1117}}
    assert windows.click_through(full) and not windows.click_through({**full, "kCGWindowOwnerName": "Safari", "kCGWindowLayer": 0})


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
    monkeypatch.setattr(h, "settle", lambda url0=None: None)
    monkeypatch.setattr(h, "front", lambda pid: None)
    monkeypatch.setattr(stopping, "takeover", None)
    return h


def downs(hands):
    return [e for e in hands.rec.posted if e["kind"] == "down"]


def test_held_keys_are_let_go_when_the_batch_ends(hands):
    assert "let go of shift" in hands.act(["hold shift", "click 10 10"])
    assert hands.rec.posted[-1]["kind"] == "key_up" and hands.rec.posted[-1]["key"] == "shift"


@pytest.mark.parametrize("do, button, clicks", [("click", "left", 1), ("double_click", "left", 2), ("right_click", "right", 1)])
def test_a_target_only_the_picture_shows_is_clicked_where_the_grounder_points(hands, monkeypatch, do, button, clicks):
    monkeypatch.setattr(hands, "resolve_target", lambda desc, pid, typing=False: {"point": (300.0, 400.0)})
    assert hands.act([{"do": do, "target": "the blue shape"}]).startswith("Done:")
    assert len(downs(hands)) == clicks and all(e.get("button", "left") == button for e in downs(hands))


@pytest.mark.parametrize("mode, starts", [("dry_run", "Dry run"), ("guide", "Refused")])
def test_dry_run_and_guide_send_nothing(hands, mode, starts):
    hands.mode = mode
    assert hands.act([{"do": "click", "id": "e1"}, "click 5 5", {"do": "type", "id": "e2", "text": "hi"}]).startswith(starts)
    assert FakeComputer.events == [] and hands.rec.posted == []


def test_esc_twice_stops_and_pixels_wait_for_a_new_look(hands):
    hands.killed_at = 10**9
    assert hands.act(["click 5 5", "click 6 6"]).startswith("Stopped")
    assert "new look" in hands.act(["click 5 5"])
    hands.killed_at = 0
    hands.note_look()
    assert hands.act(["click 5 5"]).startswith("Done:")


def test_takeover_stops_drive_but_not_background(hands, monkeypatch):
    t = type("T", (), {"mark": staticmethod(lambda: 0.0), "pointer": staticmethod(lambda: (1.0, 1.0)),
                       "user_active_since": staticmethod(lambda t, tolerance="standard": True)})
    monkeypatch.setattr(stopping, "takeover", t)
    assert hands.act(["click 5 5"]).startswith("Stopped")
    hands.mode = "background"
    monkeypatch.setattr(axpost, "background_click", lambda pid, x, y: {"ok": True})
    hands.note_look()
    assert hands.act(["click 5 5"]).startswith("Done:")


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
    assert sent or streamguard.failed(out)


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
    monkeypatch.setattr(axpost, "window_at", lambda pid, x, y: None)
    monkeypatch.setattr(mousefields, "_last", {})

    def fields(ev):
        n = lambda f: Q.CGEventGetIntegerValueField(ev, f)
        return (n(Q.kCGMouseEventDeltaX), n(Q.kCGMouseEventDeltaY), n(Q.kCGMouseEventClickState),
                Q.CGEventGetDoubleValueField(ev, Q.kCGMouseEventPressure))
    down, drag, up, move = Q.kCGEventLeftMouseDown, Q.kCGEventLeftMouseDragged, Q.kCGEventLeftMouseUp, Q.kCGEventMouseMoved
    c, hid = computer.Computer.__new__(computer.Computer), inputs._QuartzPoster()
    names = {move: "move", down: "down", drag: "drag", up: "up"}
    for build in (lambda k, x, y: c._mouse(k, Q.CGPointMake(x, y)), fasthands._mouse_event,
                  lambda k, x, y: axpost.post_mouse(42, k, x, y),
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
    assert hands.act([{"do": "click", "id": "e1"}, {"do": "click", "target": "Save"}]).startswith("Done:")
    assert [i for i, _ in pressed] == ["e1", "e_new"]


def test_a_short_wait_ends_once_the_screen_has_answered(hands, monkeypatch):
    import time
    press, _ = moving_screen(hands)
    monkeypatch.setattr(axact, "press", press)
    t = time.monotonic()
    hands.act([{"do": "click", "id": "e1"}, {"do": "wait", "seconds": 3}])
    assert time.monotonic() - t < 1.5
