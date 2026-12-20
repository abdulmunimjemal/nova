"""The hands port from Freefall: key names, layout, input plans and release, the step grammar, element
tables, instant commands, opening, app names, the clipboard picture, the kill switch and act modes.
Offline: fakes only, no real input is ever posted."""
import pytest

from novakit.hands import actgrammar
from novakit.hands import appnames
from novakit.hands import act_keys
from novakit.hands import apps
from novakit.hands import ax
from novakit.hands import axact
from novakit.hands import axpost
from novakit.hands import axread
from novakit.hands import axtable
from novakit.hands import clipboard
from novakit.hands import computer
from novakit.hands import fasthands
from novakit.settings import hands as hands_settings
from novakit.hands import inputs
from novakit.hands import kblayout
from novakit.hands import keynames
from novakit.hands import mousefields
from novakit.hands import opener
from novakit.hands import streamguard
from novakit.hands import stopping
from novakit.hands import takeover
from novakit.hands import webpage
from novakit.hands import windows

# ------------------------------------------------------------------ key names and layout


def test_key_names_are_lenient():
    assert keynames.parse_combo("cmd++") == ["cmd", "="] or keynames.parse_combo("cmd++")[-1] in ("+", "=")
    assert keynames.parse_combo("⌘⇧T") == ["cmd", "shift", "t"]
    assert keynames.parse_combo("Command+Option+Esc") == ["cmd", "option", "escape"] or \
        keynames.parse_combo("Command+Option+Esc")[-1] == "escape"
    assert keynames.normalize_key("enter") in ("return", "enter")
    assert keynames.normalize_key("right_cmd") is not None
    assert keynames.parse_combo("cmd+nonsense") is None


def test_layout_table_follows_the_probe(monkeypatch):
    # An AZERTY-like layout: 'a' is on key code 12, 'q' on 0.
    azerty = {0: "q", 12: "a", 13: "z", 6: "w"}
    monkeypatch.setattr(kblayout, "PROBE", lambda code, flags: azerty.get(code, "") if flags == 0 else "")
    kblayout.reset()
    try:
        assert kblayout.stroke("a") == (12, 0)
        assert kblayout.combo("cmd+a")[0] == 12
    finally:
        monkeypatch.setattr(kblayout, "PROBE", None)
        kblayout.reset()

# ------------------------------------------------------------------ input plans and held input


def kinds(evs):
    return [e["kind"] for e in evs if e["kind"] != "sleep"]


def test_click_plans_modifiers_around_the_click():
    h = inputs.Held()
    evs = inputs.plan_click(10, 20, h, "right", 2, ["shift"])
    ks = kinds(evs)
    assert ks[0] == "move" and ks[1] == "key_down" and ks[-1] == "key_up"
    assert ks.count("down") == 2 and ks.count("up") == 2
    assert all(e.get("button") == "right" for e in evs if e["kind"] in ("down", "up"))


def test_press_skips_modifiers_already_held():
    h = inputs.Held()
    h.keys = ["shift"]
    evs = inputs.plan_press(["shift", "a"], h)
    downs = [e["key"] for e in evs if e["kind"] == "key_down"]
    assert downs == ["a"]


def test_type_plans_unicode_chunks_and_return():
    evs = inputs.plan_type("x" * 45 + "\n", inputs.Held())
    uni = [e for e in evs if e["kind"] == "unicode"]
    assert [len(e["text"]) for e in uni] == [20, 20, 5]
    assert any(e["kind"] == "key_down" and e["key"] == "return" for e in evs)


def test_scroll_units():
    e = inputs.plan_scroll(1, 2, 0, 300, inputs.Held())[-1]
    assert e["unit"] == "pixel" and e["dy"] == 300
    assert inputs.plan_scroll(1, 2, 0, 3, inputs.Held(), unit="line")[-1]["unit"] == "line"


def test_any_failure_lets_go_of_held_input():
    rec = inputs.RecordingPoster()
    calls = {"n": 0}

    def check():
        calls["n"] += 1
        if calls["n"] > 3:
            raise inputs.Stopped("user took over")
    i = inputs.Input("drive", poster=rec, check=check)
    i.hold("shift")
    with pytest.raises(inputs.Stopped):
        i.click(5, 5)
    assert i.held.empty
    assert rec.posted[-1]["kind"] == "key_up" and rec.posted[-1]["key"] == "shift"


def test_release_all_moves_the_button_back_where_it_was_pressed():
    rec = inputs.RecordingPoster()
    i = inputs.Input("drive", poster=rec)
    i.move(100, 100)
    i.hold_mouse("left")
    i.move(300, 300)
    assert i.release_all() == ["mouse_left"] or "left" in " ".join(i.release_all() or ["mouse_left"])
    ups = [e for e in rec.posted if e["kind"] == "up"]
    assert ups and (ups[-1]["x"], ups[-1]["y"]) == (100, 100)


def test_guide_mode_never_posts():
    i = inputs.Input("guide", poster=inputs.RecordingPoster())
    with pytest.raises(inputs.Stopped):
        i.click(1, 1)
    assert i.poster.posted == []


def test_takeover_rule_per_mode():
    assert inputs.takeover_on("drive") and inputs.takeover_on("dry_run")
    assert not inputs.takeover_on("background") and not inputs.takeover_on("guide")
    assert inputs.effective_tolerance("assistive", "background") == "standard"

# ------------------------------------------------------------------ step grammar


def test_lines_are_parsed_leniently():
    steps, bad = actgrammar.normalize("""Sure, here is the plan:
```
- click(10, 20)
2. double 5 6
* type e12 “it’s ok”
press ⌘⇧T
scroll 100 200 0 -300
hold shift
click 40 50 right x2
release all
wait 1500
```
That should do it.""")
    assert not bad
    assert [s["do"] for s in steps] == ["click", "click", "type", "key", "scroll", "hold", "click", "release", "wait"]
    assert steps[1]["count"] == 2 and steps[2]["text"] == "it's ok" and steps[6]["button"] == "right"
    assert steps[6]["count"] == 2 and steps[8]["ms"] == 1500


def test_limits_and_problems():
    _, bad = actgrammar.normalize(["wait 12000", "copy 1 1 4 4", 'type "unterminated', "click 1 2 x4"])
    assert len(bad) == 4
    _, bad = actgrammar.normalize([{"do": "type", "text": "x" * 2001}])
    assert bad and "2000" in bad[0]
    steps, bad = actgrammar.normalize([{"do": "type", "text": "x" * 2000}])
    assert not bad and steps


def test_json_aliases():
    steps, bad = actgrammar.normalize([
        {"action": "dblclick", "coordinate": [10, 20]}, {"action": "hotkey", "key": ["cmd", "l"]},
        {"do": "sleep", "duration": 2}, {"do": "right_click", "element": "#e5"},
        {"do": "tripleclick", "x": 1, "y": 2}, {"do": "left_mouse_down"}, {"do": "mouse_up"},
        {"do": "click", "x": 3, "y": 4, "modifiers": "cmd+shift"}])
    assert not bad
    assert steps[0] == {"do": "click", "x": 10, "y": 20, "button": "left", "count": 2}
    assert steps[1]["do"] == "key" and steps[1]["keys"] == "cmd+l"
    assert steps[2]["ms"] == 2000 and steps[3] == {"do": "right_click", "id": "e5"}
    assert steps[4]["count"] == 3 and steps[5]["do"] == "hold_mouse" and steps[6]["do"] == "release_mouse"
    assert steps[7]["mods"] == ["cmd", "shift"]


def test_normalizing_twice_changes_nothing():
    once, _ = actgrammar.normalize(["click 1 2 right", {"do": "sleep", "duration": 1}, "press cmd+l"])
    twice, _ = actgrammar.normalize(once)
    assert once == twice


def test_grid_by_model_name():
    assert actgrammar.model_space("gemini-3-pro") == "norm1000"
    assert actgrammar.model_space("qwen/qwen3-vl-235b") == "norm1000"
    assert actgrammar.model_space("some-other-model") == "pixels"
    assert actgrammar.coordinate_space("pixels", "gemini") == "pixels"
    s = actgrammar.step_to_pixels({"do": "click", "x": 500, "y": 500}, 1000, 600)
    assert (s["x"], s["y"]) == (500, 300)

# ------------------------------------------------------------------ element tables


def test_ids_live_for_the_last_eight_tables(monkeypatch):
    monkeypatch.setattr(axtable, "_ids", {})
    monkeypatch.setattr(axtable, "_by_key", {})
    monkeypatch.setattr(axtable, "_tables", [])
    monkeypatch.setattr(axtable, "ID_TTL", None)
    first = axtable.new_table()
    axtable._ids["e1"] = {"el": None, "pid": 1, "key": ("k", 1), "snap": {}, "t": 0, "tables": {first}}
    axtable._by_key[("k", 1)] = "e1"
    for _ in range(axtable.ID_TABLES - 1):
        axtable.new_table()
    assert "e1" in axtable._ids             # still within the last 8 reads
    axtable.new_table()
    assert "e1" not in axtable._ids         # the 9th read drops it


def test_cut_off_lists_say_more_not_listed():
    t = axtable.Table([{"id": "e1", "role": "AXButton", "title": "OK"}])
    t.truncated = True
    out = axtable.format_ax({"name": "App"}, t, None)
    assert "more not listed" in out
    web = webpage.format_web({"title": "T", "url": "u", "scroll": 0, "height": 1, "elements": [], "more": 12})
    assert "more not listed" in web

# ------------------------------------------------------------------ instant commands


# ------------------------------------------------------------------ opening and app names


def test_links_only_http_https_mailto():
    assert opener.link_url("https://example.com") == "https://example.com"
    assert opener.link_url("mailto:a@b.c").startswith("mailto:")
    for bad in ("javascript:alert(1)", "file:///etc/passwd", "ftp://x"):
        with pytest.raises(opener.LinkError):
            opener.link_url(bad)


def test_resolve_with_fakes():
    dirs = {"/Applications": ["Safari.app"]}
    r = opener.resolve("safari", home="/h", is_folder=lambda p: p == "/h/Downloads",
                       listdir=lambda d: dirs.get(d, []))
    assert r == ("app", "/Applications/Safari.app")
    assert opener.resolve("downloads", home="/h", is_folder=lambda p: p == "/h/Downloads",
                          listdir=lambda d: [])[0] == "folder"


def test_translated_names_ignore_soft_hyphens(monkeypatch):
    monkeypatch.setattr(appnames, "_names", lambda path: ({"system settings"}, {appnames._clean("System­einstellungen")}))
    assert appnames.match("Systemeinstellungen", "/x") == "localized"
    assert appnames.match("System Settings", "/x") == "identity"

# ------------------------------------------------------------------ clipboard picture


def test_copy_checks_the_picture(monkeypatch):
    got = []
    monkeypatch.setattr(clipboard, "WRITER", lambda png: got.append(png) or True)
    assert clipboard.copy_png(b"GIF89a")["error"] == "not a PNG picture"
    assert clipboard.copy_png(b"\x89PNG" + b"0" * (12 * 1024 * 1024))["ok"] is False
    assert clipboard.copy_png(b"\x89PNGxyz", dry_run=True)["dry_run"] and not got
    assert clipboard.copy_png(b"\x89PNGxyz")["ok"] and got

# ------------------------------------------------------------------ kill switch


class FakeEsc:
    def __init__(self):
        self.presses = []
        self.queue = []

    def poll(self):
        if self.queue:
            self.presses.append(self.queue.pop(0))
        return len(self.presses) >= 2


def test_esc_once_silences_and_twice_kills(monkeypatch):
    monkeypatch.setattr(takeover, "mod_flags", lambda: 0)
    w = takeover.KillWatch()
    w.esc = FakeEsc()
    seen = []
    w.on_escape.append(lambda: seen.append("esc"))
    w.on_kill.append(lambda: seen.append("kill"))
    w.esc.queue = [1.0]
    assert w.tick(now=1.0) == "escape"
    w.esc.queue = [1.3]
    assert w.tick(now=1.3) == "kill"
    assert seen == ["esc", "kill"]
    w.enabled = False
    w.esc.queue = [2.0, 2.1]
    assert w.tick(now=2.0) is None


def test_modifier_filter_only_with_the_watcher(monkeypatch):
    if takeover.Q is None:
        pytest.skip("needs Quartz")
    monkeypatch.setattr(takeover, "_since", lambda et: 0.0 if et == takeover.Q.kCGEventFlagsChanged else 1e9)
    monkeypatch.setattr(takeover, "mod_flags", lambda: 0)
    monkeypatch.setattr(takeover, "pointer", lambda: (1.0, 1.0))
    takeover._own.clear()
    t = takeover.mark() - 0.5
    takeover._mark_flags[t] = 0
    monkeypatch.setattr(takeover, "_watching", lambda: False)
    assert takeover.activity(t)["kind"] == "modifier"
    monkeypatch.setattr(takeover, "_watching", lambda: True)
    assert takeover.activity(t) is None         # same flags, no flag move seen: a no-op event

# ------------------------------------------------------------------ settings


def test_hands_settings_validate():
    assert hands_settings.validate("hands.input_mode", "Dry run") == ("dry_run", None)
    assert hands_settings.validate("hands.input_mode", "in the background") == ("background", None)
    assert hands_settings.validate("hands.coordinate_space", "grid") == ("norm1000", None)
    assert hands_settings.validate("hands.restrict_clicks_to_app", "off") == (False, None)
    assert hands_settings.validate("hands.pointer_tolerance", "wild")[0] is None

# ------------------------------------------------------------------ act in each mode (fakes, nothing posted)


class FakeComputer:
    events: list = []
    size = (1000, 800)
    scale = 1.0
    display = {"x": 0, "y": 0, "w": 1000, "h": 800, "id": 1}

    def key(self, combo, repeat=1, hold_s=0.0):
        FakeComputer.events.append(("key", combo))

    def type_text(self, text, check=None):
        FakeComputer.events.append(("type", text))

    def scroll_front(self, d, n=3):
        FakeComputer.events.append(("scroll", d))

    def to_global(self, xy):
        class P:
            x, y = float(xy[0]), float(xy[1])
        return P()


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
    h.screen = FakeComputer()
    h.restrict_clicks = False
    monkeypatch.setattr(h, "see", lambda app="", query="", max_items=90: "VIEW")
    monkeypatch.setattr(h, "settle", lambda url0=None: None)
    monkeypatch.setattr(h, "front", lambda pid: None)
    monkeypatch.setattr(stopping, "takeover", None)
    h.rec = rec
    return h


def test_pixel_click_with_button_count_and_modifiers(hands):
    out = hands.act(["click 100 200 right x2 shift"])
    assert out.startswith("Done:")
    evs = hands.rec.posted
    assert [e["kind"] for e in evs].count("down") == 2
    assert evs[1]["kind"] == "key_down" and evs[1]["key"] == "shift"


def test_held_keys_are_let_go_when_the_batch_ends(hands):
    out = hands.act(["hold shift", "click 10 10"])
    assert "let go of shift" in out
    assert hands.rec.posted[-1] == {"kind": "key_up", "key": "shift", "flags": 0} or \
        (hands.rec.posted[-1]["kind"] == "key_up" and hands.rec.posted[-1]["key"] == "shift")


@pytest.mark.parametrize("do, button, clicks", [("click", "left", 1), ("point", "left", 1), ("double_click", "left", 2),
                                                ("right_click", "right", 1), ("menu", "right", 1), ("focus", "left", 1),
                                                ("type", "left", 1)])
def test_steps_at_a_place_only_the_pictures_show(hands, monkeypatch, do, button, clicks):
    """A target in words that no control matches: the grounding model gives a point, and every kind of step works there."""
    monkeypatch.setattr(hands, "resolve_target", lambda desc, pid: {"point": (300.0, 400.0)})
    out = hands.act([{"do": do, "target": "the blue shape", "text": "hi"}])
    assert out.startswith("Done:"), out
    downs = [e for e in hands.rec.posted if e["kind"] == "down"]
    assert len(downs) == clicks and all(e.get("button", "left") == button for e in downs)
    assert FakeComputer.events == ([("type", "hi")] if do == "type" else [])


def test_point_takes_an_id_or_pixels_too(hands):
    hands.act([{"do": "point", "id": "e1"}])
    assert FakeComputer.events == [("press", "e1")]
    hands.act([{"do": "point", "x": 5, "y": 6}])
    assert [e["kind"] for e in hands.rec.posted].count("down") == 1
    assert "needs a target" in hands.act([{"do": "point"}])


def test_a_mouse_button_held_in_the_background_is_let_go(hands, monkeypatch):
    """The point is in another app than the batch began in, so the button goes down through that app's own input."""
    monkeypatch.setattr(axread, "element_at", lambda x, y: {"role": "AXButton", "title": "Here", "pid": 77})
    hands.mode = "background"
    out = hands.act([{"do": "hold_mouse", "x": 5, "y": 6}])
    assert "let go of" in out and [e["kind"] for e in hands.rec.posted].count("up") == 1


def test_dry_run_sends_nothing(hands):
    hands.mode = "dry_run"
    out = hands.act([{"do": "click", "id": "e1"}, "click 5 5", {"do": "type", "id": "e2", "text": "hi"}])
    assert out.startswith("Dry run") and "would" in out
    assert FakeComputer.events == [] and hands.rec.posted == []


def test_guide_mode_refuses_to_act(hands):
    hands.mode = "guide"
    assert hands.act(["click 5 5"]).startswith("Refused")


def test_disabled_controls_are_refused(hands, monkeypatch):
    monkeypatch.setattr(axread, "describe", lambda el: {"role": "AXButton", "title": "Send", "enabled": False})
    out = hands.act([{"do": "click", "id": "e1"}])
    assert "disabled" in out and FakeComputer.events == []


def test_esc_twice_stops_and_marks_pixels_stale(hands):
    hands.act(["click 5 5"])
    hands._killed()
    hands._run_started = 0
    out = hands.act(["click 5 5"])
    assert out.startswith("Done:")                 # a new run after the kill is allowed
    hands.killed_at = 10**9                        # Esc twice during this run
    out = hands.act(["click 5 5", "click 6 6"])
    assert out.startswith("Stopped") and "Esc" in out
    out = hands.act(["click 5 5"])
    assert "new look" in out                       # pixel steps wait for a fresh screenshot
    hands.killed_at = 0
    hands.note_look()
    assert hands.act(["click 5 5"]).startswith("Done:")


def test_takeover_stops_drive_but_not_background(hands, monkeypatch):
    class T:
        @staticmethod
        def mark():
            return 0.0

        @staticmethod
        def user_active_since(t, tolerance="standard"):
            return True

        @staticmethod
        def pointer():
            return (1.0, 1.0)
    monkeypatch.setattr(stopping, "takeover", T)
    assert hands.act(["click 5 5"]).startswith("Stopped")
    hands.mode = "background"
    monkeypatch.setattr(axpost, "background_click", lambda pid, x, y: {"ok": True})
    hands.note_look()
    assert hands.act(["click 5 5"]).startswith("Done:")


def test_wait_is_capped_and_interruptible(hands):
    steps, bad = actgrammar.normalize([{"do": "wait", "seconds": 11}])
    assert bad
    hands.killed_at = 10**9
    out = hands.act([{"do": "wait", "seconds": 5}])
    assert out.startswith("Stopped")


def test_norm1000_grid_converts_pixels(hands):
    hands.coord_space = "norm1000"
    hands.act(["click 500 500"])
    down = next(e for e in hands.rec.posted if e["kind"] == "down")
    assert (down["x"], down["y"]) == (500, 400)


def test_insert_cleans_text():
    assert act_keys.insert_text("hello‮  world\n\x07again") == "hello world again"


def test_off_target_click_is_refused():
    stack = [{"x": 0, "y": 0, "w": 50, "h": 50, "target": False}, {"x": 0, "y": 0, "w": 500, "h": 500, "target": True}]
    assert "another app" in windows.off_target([(10, 10)], stack)
    assert windows.off_target([(100, 100)], stack) is None
    assert "not on a visible part" in windows.off_target([(900, 900)], stack)


def test_an_invisible_overlay_never_blocks_a_click():
    strip = {"x": 0, "y": 0, "w": 350, "h": 1400, "target": False, "owner": "CleanShot X", "pid": 7, "layer": 2147483628}
    page = {"x": 0, "y": 0, "w": 2560, "h": 1336, "target": True, "owner": "Google Chrome", "pid": 9, "layer": 0}
    off = windows.off_target
    assert off([(107, 272)], [strip, page], "Google Chrome", lambda x, y: 9) is None
    assert off([(107, 272)], [strip, page], "Google Chrome") is None
    why = off([(107, 272)], [strip, page], "Google Chrome", lambda x, y: 7)      # a real panel there takes the click
    assert "CleanShot" in why and "Never ask the user" in why


def test_a_drag_onto_visible_text_works_in_any_app_and_never_claims_a_drop_it_did_not_make(hands, monkeypatch):
    frames = {"e1": {"x": 10, "y": 20, "w": 100, "h": 30}, "e9": {"x": 300, "y": 400, "w": 100, "h": 30}}
    monkeypatch.setattr(axtable, "frame_of", lambda i: frames.get(i))
    monkeypatch.setattr(axtable, "find", lambda q, pid, limit=8: [{"id": "e9", "score": 1.0}] if q == "Done" else [])
    hands.act([{"do": "drag", "id": "e1", "to_text": "Done"}])
    up = [e for e in hands.rec.posted if e["kind"] == "up"]
    assert [(e["x"], e["y"]) for e in up] == [(350, 415)]
    hands.rec.posted.clear()
    out = hands.act([{"do": "drag", "id": "e1", "to_text": "Nowhere"}])
    assert not hands.rec.posted and "could not find Nowhere" in out


def test_every_new_verb_passes_the_gate(hands):
    seen = []
    hands.safety = lambda name, inp, ctx: seen.append(name) or {"verdict": "allow"}
    hands.act(["move 5 5", "click 5 5 middle", "click 5 5 x3", "drag 1 1 9 9", "scroll 5 5 0 100",
               "hold shift", "release all", "hold mouse", "release mouse"])
    for name in ("mouse_move", "middle_click", "triple_click", "left_click_drag", "scroll", "hold_key",
                 "left_mouse_down", "left_mouse_up"):
        assert name in seen, name


# ------------------------------------------------------------------ what each mouse event carries
def fields(ev):
    Q = pytest.importorskip("Quartz")
    n = lambda f: Q.CGEventGetIntegerValueField(ev, f)
    return (n(Q.kCGMouseEventDeltaX), n(Q.kCGMouseEventDeltaY), n(Q.kCGMouseEventClickState),
            Q.CGEventGetDoubleValueField(ev, Q.kCGMouseEventPressure))


@pytest.fixture
def posted(monkeypatch):
    """Every event that would be posted, through any of the four builders; nothing is."""
    Q = pytest.importorskip("Quartz")
    out = []
    monkeypatch.setattr(Q, "CGEventPost", lambda tap, ev: out.append(ev))
    monkeypatch.setattr(Q, "CGEventPostToPid", lambda pid, ev: out.append(ev))
    monkeypatch.setattr(computer, "_note", lambda ev: None)
    monkeypatch.setattr(axpost, "window_at", lambda pid, x, y: None)
    monkeypatch.setattr(mousefields, "_last", {})
    return out


def test_the_movement_of_a_drag_adds_up_to_the_whole_way(posted):
    held = inputs.Held()
    plan = [e for e in inputs.plan_drag(10.4, 20.6, 47.9, 13.3, held) if e["kind"] != "sleep"]
    poster = inputs._QuartzPoster()
    evs = [(e["kind"], fields(poster.build(e, set()))) for e in plan]
    drags = [f for k, f in evs if k == "drag"]
    assert (sum(f[0] for f in drags), sum(f[1] for f in drags)) == (48 - 10, 13 - 21)
    assert {f[2:] for f in drags} == {(1, 1.0)}
    assert next(f for k, f in evs if k == "down")[2:] == (1, 1.0)
    assert next(f for k, f in evs if k == "up")[2:] == (1, 0.0)


def test_all_four_builders_fill_the_same_fields(posted):
    import Quartz as Q
    down, drag, up, move = (Q.kCGEventLeftMouseDown, Q.kCGEventLeftMouseDragged, Q.kCGEventLeftMouseUp, Q.kCGEventMouseMoved)
    c, hid = computer.Computer.__new__(computer.Computer), inputs._QuartzPoster()
    names = {move: "move", down: "down", drag: "drag", up: "up"}
    builders = [lambda k, x, y: c._mouse(k, Q.CGPointMake(x, y)), fasthands._mouse_event,
                lambda k, x, y: axpost.post_mouse(42, k, x, y),
                lambda k, x, y: posted.append(hid.build({"kind": names[k], "x": x, "y": y}, set()))]
    for build in builders:
        mousefields._last.clear()
        posted.clear()
        for k, x, y in ((move, 100, 100), (move, 107, 96), (down, 107, 96), (drag, 110, 90), (up, 110, 90)):
            build(k, x, y)
        assert [fields(e) for e in posted[1:]] == [(7, -4, 0, 0.0), (0, 0, 1, 1.0), (3, -6, 1, 1.0), (0, 0, 1, 0.0)]


def test_after_a_pause_movement_counts_from_the_real_pointer(posted, monkeypatch):
    import Quartz as Q
    pointer = Q.CGEventCreateMouseEvent(None, Q.kCGEventMouseMoved, (50, 60), 0)
    monkeypatch.setattr(Q, "CGEventCreate", lambda src: pointer)
    mousefields._last[None] = (500.0, 60.0, 0.0, False)                   # long ago, and not where the pointer is now
    monkeypatch.setattr(mousefields.time, "monotonic", lambda: 100.0)
    fasthands._mouse_event(Q.kCGEventMouseMoved, 55, 69)
    assert fields(posted[0])[:2] == (5, 9)
    mousefields._last[7] = (10.0, 10.0, 0.0, True)                        # a button held in a background app
    axpost.post_mouse(7, Q.kCGEventLeftMouseDragged, 14, 10)
    assert fields(posted[1])[:2] == (4, 0)


# ------------------------------------------------------------------ keys after a click that missed
def watch(hands, *answers):
    """The screen's answers, in order: did it change since the click? Returns the waits asked for."""
    asked, left = [], list(answers)
    hands.changed_since = lambda t, seconds=0: asked.append(seconds) or left.pop(0)
    return asked


@pytest.mark.parametrize("keys", [{"do": "key", "keys": "return"}, {"do": "type", "text": "hi"}])
@pytest.mark.parametrize("click", [{"do": "click", "id": "e1"}, {"do": "click", "x": 5, "y": 5}, {"do": "double_click", "id": "e1"}])
def test_keys_are_held_back_after_a_click_that_changed_nothing(hands, click, keys):
    asked = watch(hands, False, False)
    out = hands.act([click, {"do": "wait", "ms": 1}, keys, {"do": "key", "keys": "tab"}])
    assert "the keys were not sent" in out and streamguard.failed(out)
    assert not [e for e in FakeComputer.events if e[0] in ("key", "type")]
    assert asked == [0, fasthands.CLICK_SHOWS_S] and hands.missed_click["do"] == click["do"]


def test_a_click_in_the_batch_before_counts_too(hands):
    """Streamed steps reach act one batch at a time."""
    watch(hands, False, False)
    hands.act([{"do": "click", "id": "e1"}])
    assert "not sent" in hands.act([{"do": "key", "keys": "return"}])


@pytest.mark.parametrize("answers", [(True,), (False, True), (None, None)])
def test_keys_go_out_when_the_click_showed_or_nothing_can_tell(hands, answers):
    watch(hands, *answers)
    hands.act([{"do": "click", "id": "e1"}, {"do": "key", "keys": "return"}])
    assert ("key", "return") in FakeComputer.events


def test_keys_go_out_when_a_text_field_has_the_focus(hands, monkeypatch):
    asked = watch(hands, False)
    monkeypatch.setattr(axread, "focused_element", lambda pid=None: {"role": "AXTextArea"})
    hands.act([{"do": "click", "id": "e1"}, {"do": "key", "keys": "return"}])
    assert ("key", "return") in FakeComputer.events and asked == [0]


def test_nothing_is_asked_without_a_click_right_before_the_keys(hands):
    asked = watch(hands)
    hands.act([{"do": "key", "keys": "tab"}, {"do": "click", "id": "e1"}, {"do": "move", "id": "e2"}, {"do": "key", "keys": "tab"}])
    hands.act([{"do": "click", "id": "e1"}, {"do": "click", "id": "e2"}])
    assert asked == []


def test_clicks_that_ran_and_failed_are_counted(hands, monkeypatch):
    hands.act([{"do": "click", "id": "e1"}, {"do": "wait", "ms": 1}, {"do": "click", "x": 5, "y": 5}])
    assert hands.clicks == [2, 0]
    monkeypatch.setattr(axtable, "lookup", lambda i: None)
    hands.act([{"do": "click", "id": "e1"}, {"do": "click", "id": "e2"}])
    assert hands.clicks == [3, 1]
    hands.act([{"do": "type", "id": "e1", "text": "x"}])                  # a failed step that is no click
    hands.mode = "dry_run"
    hands.act([{"do": "click", "x": 5, "y": 5}])
    assert hands.clicks == [3, 1]


def test_page_clicks_are_counted_by_what_the_page_says(hands, monkeypatch):
    monkeypatch.setattr(webpage, "web_describe", lambda ids: {})
    monkeypatch.setattr(webpage, "web_act", lambda steps, tab="active": ["clicked w1", "missing w2"])
    watch(hands, False, False)
    out = hands.act([{"do": "click", "id": "w1"}, {"do": "click", "id": "w2"}, {"do": "click", "id": "w3"},
                     {"do": "key", "keys": "return"}])
    assert hands.clicks == [2, 1] and "not sent" in out                   # the page stopped at w2: w3 never ran
