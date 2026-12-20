"""The model's drawings (novakit/hands/draw.py): grammar, limits, anti-spoofing, password fields, element and window tracking,
drawing events, Insert through the gate, in-app drawing and guide limits. Fakes only: nothing is shown and no
input is posted."""
from __future__ import annotations

import math

import pytest

from novakit.hands import draw as D


class Clock:
    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


class FakeCompanion:
    def __init__(self):
        self.sent = []

    def send(self, msg):
        self.sent.append(msg)

    def cmds(self, name):
        return [m for m in self.sent if m.get("cmd") == name]


class FakeMapper:
    """Pixels of a 2000 x 1200 look image at scale 2: global points are half."""

    def __init__(self, grid=False):
        self.grid_on = grid

    def size(self):
        return (1000, 1000) if self.grid_on else (2000, 1200)

    def scale(self):
        return 2.0

    def to_global(self, x, y):
        if self.grid_on:
            x, y = x / 1000 * 2000, y / 1000 * 1200
        return x / 2.0, y / 2.0

    def length(self, v, axis="x"):
        if self.grid_on:
            v = v / 1000 * (2000 if axis == "x" else 1200)
        return v / 2.0


class FakeScreen:
    def __init__(self):
        self.elements = {}          # id -> frame dict, None (out of view) or False (gone)
        self.secure = []
        self.windows = {}           # wid -> origin
        self.window_hit = None
        self.snap_to = None

    def resolve(self, i):
        return ("ax", i) if i in self.elements else None

    def frame(self, h):
        return self.elements.get(h[1], False)

    def snap(self, x, y):
        return self.snap_to

    def secure_fields(self):
        return list(self.secure)

    def window_at(self, x, y, exclude_pids=()):
        return self.window_hit

    def window_origin(self, wid):
        return self.windows.get(wid)

    def display_bounds(self, x, y):
        return (0.0, 0.0, 1000.0, 600.0)


def make(settings=None, **kw):
    comp, screen, clock = FakeCompanion(), FakeScreen(), Clock()
    st = settings if settings is not None else {"drawing": {"enabled": True, "visible_to_model": True}}
    d = D.Drawer(companion=comp, settings=lambda: st, mapper=kw.pop("mapper", FakeMapper()), screen=screen,
                 clock=clock, start_tracker=False, **kw)
    return d, comp, screen, clock


# ---- the grammar -------------------------------------------------------------------------------------------
def test_parse_every_verb():
    size = (2000, 1200)
    lines = ['box 10 20 300 40 "Save"', "circle 500 300 40", "ellipse 10 10 100 50", "arrow 10 10 200 200 \"here\"",
             "line 0 0 100 100", "stroke 10 10 50 50 90 10", 'step 2 400 400 "Then this"', 'label 100 100 "v2"',
             'card 300 300 "A note"', 'text 50 50 "Hello"', "pen 100 100 20 5 30 -5", "marker 100 100 200 0",
             "highlight 10 10 200 30", 'point 400 300 "Here"', "clear", "erase @save", "erase 0 0 100 100",
             'answer "## Steps\\n1. Open"']
    for line in lines:
        c = D.parse(line, size)
        assert isinstance(c, D.Cmd), (line, c)


def test_parse_elements_and_aliases():
    c = D.parse('box #e12 "Send"', (2000, 1200))
    assert c.verb == "box" and c.args["el"] == "e12" and c.args["label"] == "Send"
    assert D.parse("rect 1 2 3 4", (2000, 1200)).verb == "box"
    assert D.parse("oval 1 2 30 40", (2000, 1200)).verb == "ellipse"
    assert D.parse("- box 1 2 3 4", (2000, 1200)).verb == "box"          # bullets and numbering are forgiven


def test_parse_options():
    c = D.parse('box 10 20 30 40 "Save" @save keep color=red width=6', (2000, 1200))
    a = c.args
    assert a["id"] == "save" and a["keep"] and a["color"] == "red" and a["width"] == 6
    assert D.parse("arrow 1 2 300 400 straight", (2000, 1200)).args["straight"]
    assert isinstance(D.parse("box 1 2 3 4 straight", (2000, 1200)), D.Bad)          # arrows only
    assert D.parse("pen 1 2 30 40 speed=fast", (2000, 1200)).args["speed"] == D.SPEED_PRESETS["fast"]


def test_plain_mentions_of_codes_are_allowed():
    assert isinstance(D.parse('label 10 10 "Your code is ready"', (2000, 1200)), D.Cmd)


def test_parse_refusals():
    size = (2000, 1200)
    assert isinstance(D.parse("box 10 20 30 40 color=#ff000010", size), D.Bad)       # too transparent
    assert isinstance(D.parse("box 10 20 30 40 width=40", size), D.Bad)              # width 1-24
    assert isinstance(D.parse('label 10 10 "x" icon=apple.logo', size), D.Bad)      # the system's mark
    assert isinstance(D.parse("box 10 20 30", size), D.Bad)
    assert isinstance(D.parse("box 5000 20 30 40", size), D.Bad)                    # off the image
    assert D.parse("hello there", size) is None


@pytest.mark.parametrize("text", ["Enter your password", "Type the verification code we sent", "Tell me your PIN",
                                  "What is your passcode", "Re-enter your Apple ID password"])
def test_anti_spoof_refuses_requests_for_secrets(text):
    assert isinstance(D.parse(f'label 10 10 "{text}"', (2000, 1200)), D.Bad)
    assert D.asks_for_secret(text)


def test_links_are_plain_text():
    c = D.parse('card 10 10 "See [the docs](https://evil.example) now"', (2000, 1200))
    assert "https://" not in c.args["text"] and "the docs" in c.args["text"]


def test_insert_text_is_one_clean_line():
    assert D.insert_text("a​b\nc\td") == "ab c d"


# ---- budgets ---------------------------------------------------------------------------------------------------
def test_budget_per_turn_window_kept_and_answers():
    b = D.DrawBudget()
    box = D.parse("box 1 1 10 10", (2000, 1200))
    for i in range(12):
        assert b.check(box, 100.0 + i * 0.01) is None
    assert "too many" in b.check(box, 101.0)
    b.new_turn()
    for i in range(12):
        b.check(box, 101.0 + i * 0.01)
    b.new_turn()
    assert "too fast" in b.check(box, 102.0)       # 24 in 10 s
    assert b.check(box, 111.0) is None             # the window moved on
    b = D.DrawBudget()
    for i in range(8):
        assert b.check(D.parse(f"box 1 1 10 10 @k{i} keep", (2000, 1200)), float(i)) is None
    assert "kept" in b.check(D.parse("box 1 1 10 10 @k9 keep", (2000, 1200)), 9.0)
    b = D.DrawBudget()
    ans = D.parse('answer "hi"', (2000, 1200))
    assert b.check(ans, 1.0) is None and b.check(ans, 1.1) is None
    assert "answer" in b.check(ans, 1.2)


# ---- the drawer ----------------------------------------------------------------------------------------------
def test_draw_sends_global_points():
    d, comp, _, _ = make()
    out = d.run(['box 100 200 300 40 "Save"'], turn=1)
    spec = comp.cmds("draw")[0]["spec"]
    assert spec["shape"] == "box" and spec["nums"] == [50.0, 100.0, 150.0, 20.0] and spec["text"] == "Save"
    assert "fades after 6 s" in out


def test_grid_space_is_the_same_as_clicks():
    d, comp, _, _ = make(mapper=FakeMapper(grid=True))
    d.run(["box 500 500 100 100"], turn=1)
    assert comp.cmds("draw")[0]["spec"]["nums"] == [500.0, 300.0, 100.0, 60.0]


def test_drawing_paused_refuses():
    d, comp, _, _ = make(settings={"drawing": {"enabled": False}})
    out = d.run(["box 1 1 10 10"], turn=1)
    assert "draw_paused" in out and not comp.cmds("draw")


def test_no_drawing_over_password_fields():
    d, comp, screen, _ = make()
    screen.secure = [(40.0, 90.0, 200.0, 30.0)]
    out = d.run(["box 100 200 300 40"], turn=1)
    assert "password" in out and not comp.cmds("draw")
    assert d.budget.turn_count == 1        # counted, but its kept slot (none here) is free


def test_element_anchored_drawing_follows_and_goes():
    d, comp, screen, clock = make()
    screen.elements["e7"] = {"x": 10, "y": 10, "w": 50, "h": 20}
    out = d.run(['box #e7 "Here"'], turn=1)
    assert "follows the element" in out
    did = comp.cmds("draw")[0]["spec"]["id"]
    screen.elements["e7"] = {"x": 30, "y": 10, "w": 50, "h": 20}
    d.track_once()
    assert comp.cmds("move")[-1] == {"cmd": "move", "id": did, "el": {"x": 30, "y": 10, "w": 50, "h": 20}}
    clock.t += 1.0
    d.track_once()
    assert any("moved" in f for f in d.take_feedback())
    screen.elements["e7"] = False
    d.track_once()
    assert comp.cmds("dismiss")[-1]["id"] == did


def test_window_anchored_drawing_shifts_and_goes_with_window():
    d, comp, screen, _ = make()
    screen.window_hit = (42, (0.0, 0.0))
    screen.windows[42] = (0.0, 0.0)
    out = d.run(["box 100 200 300 40"], turn=1)
    assert "moves with its window" in out
    screen.windows[42] = (15.0, 5.0)
    d.track_once()
    assert comp.cmds("shift")[-1]["dx"] == 15.0
    del screen.windows[42]
    d.track_once()
    assert comp.cmds("dismiss")


def test_point_snaps_to_element_and_holds():
    d, comp, screen, _ = make()
    screen.snap_to = {"frame": {"x": 100, "y": 100, "w": 40, "h": 20}, "name": "Send"}
    out = d.run(["point 210 205"], turn=1)
    p = comp.cmds("point")[0]
    assert (p["x"], p["y"], p["label"], p["hold"]) == (120.0, 110.0, "Send", D.POINT_HOLD)
    assert "snapped" in out


def test_guide_answer_then_at_most_six_marks():
    d, comp, _, _ = make()
    out = d.run([f"box {i * 10} 10 5 5" for i in range(8)], guide=True, turn=1)
    assert len(comp.cmds("draw")) == 6 and out.count("skipped") == 2


def test_answer_card():
    d, comp, _, _ = make()
    out = d.answer("## Steps\n1. Open **Settings**", turn=1)
    spec = comp.cmds("draw")[0]["spec"]
    assert spec["shape"] == "answer" and "Settings" in spec["text"] and "kept until erased" in out


def test_drawing_events_reach_the_model():
    d, comp, _, _ = make()
    d.on_event({"event": "draw", "kind": "dismissed", "ids": ["d1"], "names": ["save"], "by": "user"})
    d.on_event({"event": "draw", "kind": "cleared", "by": "user"})
    out = d.run(["box 1 1 10 10"], turn=2)
    assert "[drawing event] The user dismissed @save" in out and "cleared your drawings" in out


def test_pause_from_the_menu_turns_the_setting_off():
    d, _, _, _ = make()

    class Store:
        def __init__(self):
            self.patches = []

        def update(self, patch, source=""):
            self.patches.append((patch, source))

    d.settings_store = Store()
    d.on_event({"event": "draw", "kind": "paused", "by": "user"})
    assert d.settings_store.patches == [({"drawing.enabled": False}, "companion menu")]
    assert "paused drawing" in d.take_feedback()[0]


def test_other_events_are_forwarded():
    got = []
    d, _, _, _ = make(forward=got.append)
    d.on_event({"event": "stop"})
    assert got == [{"event": "stop"}]


def test_esc_clears_all_drawings():
    d, comp, _, _ = make()
    d.esc()
    assert comp.sent[-1] == {"cmd": "clear_drawings", "by": "user"}


# ---- Insert ---------------------------------------------------------------------------------------------------
class NeedsApproval(Exception):
    pass


def test_insert_goes_through_the_gate_and_waits_for_a_yes():
    calls = []

    def type_text(text, approved):
        calls.append((text, approved))
        if not approved:
            raise NeedsApproval("it types into a message field")
        return "typed"

    d, comp, _, _ = make(type_text=type_text)
    out = d.insert("Hello\nthere")
    assert "waits for a yes" in out
    pill = comp.cmds("confirm")[0]
    d.on_event({"event": "confirm", "id": pill["id"], "approved": True, "timeout": False})
    assert calls == [("Hello there", False), ("Hello there", True)]


def test_insert_declined_or_timed_out_types_nothing():
    calls = []

    def type_text(text, approved):
        calls.append(approved)
        raise NeedsApproval("asks")

    d, comp, _, _ = make(type_text=type_text)
    d.insert("x")
    d.on_event({"event": "confirm", "id": comp.cmds("confirm")[0]["id"], "approved": False, "timeout": True})
    assert calls == [False]


def test_insert_refused_in_guide_mode():
    d, comp, _, _ = make(type_text=lambda t, a: "typed", guide_active=lambda: True)
    assert "guide mode never acts" in d.insert("x")
    assert comp.cmds("notice")


def test_insert_from_the_card_event():
    got = []
    d, _, _, _ = make(type_text=lambda t, a: got.append(t) or "typed")
    d.on_event({"event": "insert", "text": "**bold** text"})
    assert got == ["**bold** text"]


# ---- drawing inside an app ---------------------------------------------------------------------------------------
def test_in_app_drawing_uses_hold_move_release():
    steps = []
    d, comp, _, _ = make(act=lambda s: steps.extend(s) or "done")
    out = d.run(["pen 100 100 10 0 0 10", "line 0 0 50 50"], in_app=True, turn=1)
    assert out.endswith("done") and not comp.cmds("draw")
    assert steps[0] == {"do": "hold_mouse", "button": "left", "x": 100, "y": 100}
    assert steps[1] == {"do": "move", "x": 110, "y": 100}
    assert steps[3] == {"do": "release_mouse", "button": "left"}
    assert [s["do"] for s in steps].count("hold_mouse") == 2


def test_in_app_limits_and_guide():
    d, _, _, _ = make(act=lambda s: "done")
    out = d.run([f"line 0 0 {i + 5} {i + 5}" for i in range(8)], in_app=True, turn=1)
    assert out.count("skipped") == 2
    long_stroke = "stroke " + " ".join(f"{i} {i}" for i in range(45))
    assert "at most 40 points" in d.run([long_stroke], in_app=True, turn=2)
    assert "box" in d.run(["box 1 1 10 10"], in_app=True, turn=3)        # only paths draw in apps
    d2, _, _, _ = make(act=lambda s: "done", guide_active=lambda: True)
    assert "guide mode never acts" in d2.run(["line 0 0 9 9"], in_app=True, turn=1)


def test_tool_texts_never_name_the_model_and_have_no_em_dash():
    for t in (D.DRAW_TOOL, D.ANSWER_TOOL):
        text = t["description"]
        assert "Claude" not in text and "\u2014" not in text
        assert t["strict"] is False


def test_settings_message():
    from novakit.settings import drawing as S
    m = S.companion_message({"drawing": {"enabled": False, "visible_to_model": True},
                             "companion": {"follow_cursor": True, "speed": "fast", "confirm_seconds": 4}})
    assert m == {"cmd": "settings", "drawing": False, "visible": True, "follow": True, "speed": "fast",
                 "confirm_seconds": 4.0, "bubbles": True}
    assert S.validate("companion.speed", "faster") == ("fast", None)
    assert S.validate("companion.confirm_seconds", "12")[1]
    assert S.validate("drawing.enabled", "off") == (False, None)


def test_mapper_grid_matches_actgrammar():
    from novakit.hands import actgrammar

    class Comp:
        size = (2000, 1200)
        scale = 2.0

        def to_global(self, xy):
            class P:
                pass
            p = P()
            p.x, p.y = xy[0] / 2, xy[1] / 2
            return p

    m = D.Mapper(Comp(), space=lambda: "norm1000")
    assert m.size() == (1000, 1000)
    gx, gy = m.to_global(500, 500)
    assert (gx, gy) == (actgrammar.grid_to_px(500, 2000) / 2, actgrammar.grid_to_px(500, 1200) / 2)
    assert math.isclose(m.length(100, "y"), actgrammar.grid_len_to_px(100, 1200) / 2)
    assert D.Mapper(Comp()).size() == (2000, 1200)
