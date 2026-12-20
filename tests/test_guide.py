"""Guide mode with fakes only: a fake clock, fake screen readers and a recording companion.
Nothing here reads the real screen, posts input or starts the overlay."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from novakit.hands import guide  # noqa: E402
from novakit.hands.guide import Guide  # noqa: E402
from novakit.hands.webpage import web_to_screen  # noqa: E402

BTN = {"x": 100.0, "y": 200.0, "w": 80.0, "h": 24.0}


class Clock:
    def __init__(self):
        self.t = 1000.0
        self.hooks = []  # (time, fn) run once when the clock passes time

    def __call__(self):
        return self.t

    def sleep(self, dt):
        self.t += dt
        for item in list(self.hooks):
            if self.t >= item[0]:
                self.hooks.remove(item)
                item[1]()


class Readers:
    """A scripted screen. probes: id -> fn(t) returning a probe dict or None (gone)."""

    def __init__(self, clock):
        self.clock = clock
        self.probes = {}
        self.clicks = []  # (time, (x, y))
        self.keys = []  # times
        self.activity_at = None
        self.unresolvable = set()

    def resolve(self, i):
        return None if i in self.unresolvable or i not in self.probes else i

    def probe(self, h):
        return self.probes[h](self.clock.t)

    def pointer(self):
        past = [c for c in self.clicks if c[0] <= self.clock.t]
        return past[-1][1] if past else (5.0, 5.0)

    def last_input(self, kind):
        times = [c[0] for c in self.clicks] if kind == "click" else self.keys
        past = [x for x in times if x <= self.clock.t]
        return max(past) if past else None

    def mark(self):
        return self.clock.t

    def active_since(self, t):
        return self.activity_at is not None and t < self.activity_at <= self.clock.t


class Companion:
    def __init__(self):
        self.calls = []

    def highlight(self, x, y, w, h, label=None, seconds=3):
        self.calls.append(("highlight", (x, y, w, h), label))

    def clear(self):
        self.calls.append(("clear",))

    def hide(self):
        self.calls.append(("hide",))

    def boxes(self):
        return [c for c in self.calls if c[0] == "highlight"]


def make(**kw):
    clock = Clock()
    r = Readers(clock)
    comp = Companion()
    said, done = [], []
    g = Guide(None, comp, said.append, r, clock=clock, sleep=clock.sleep, on_done=done.append, **kw)
    return g, r, clock, comp, said, done


def still(frame=BTN, value=None, focused=False, location="https://a.test/"):
    return lambda t: {"frame": dict(frame) if frame else None, "value": value, "focused": focused, "location": location}


def run(g, steps, **kw):
    out = g.start(steps, **kw)
    assert out.startswith("Guiding"), out
    g.join(10)
    assert not g.status()["running"]
    return out


# ------------------------------------------------------------ frame conversion
def test_web_rect_to_screen_at_zoom_1_uses_window_frame():
    m = {"iw": 1200, "ih": 700, "ow": 1200, "oh": 800, "sx": 0, "sy": 0, "dpr": 2}
    win = {"x": 100, "y": 50, "w": 1200, "h": 800}
    assert web_to_screen({"l": 10, "t": 20, "w": 100, "h": 30}, m, win) == {"x": 110, "y": 170, "w": 100, "h": 30}


def test_web_rect_to_screen_with_page_zoom():
    m = {"iw": 960, "ih": 560, "ow": 1200, "oh": 800, "sx": 0, "sy": 0, "dpr": 2.5}  # Retina, 125%
    win = {"x": 100, "y": 50, "w": 1200, "h": 800}
    assert web_to_screen({"l": 8, "t": 16, "w": 80, "h": 24}, m, win) == {"x": 110, "y": 170, "w": 100, "h": 30}


def test_web_rect_to_screen_side_panel_does_not_fake_a_zoom():
    m = {"iw": 880, "ih": 700, "ow": 1200, "oh": 800, "sx": 0, "sy": 0, "dpr": 2}  # 320 pt side panel
    win = {"x": 0, "y": 25, "w": 1200, "h": 800}
    assert web_to_screen({"l": 10, "t": 10, "w": 50, "h": 20}, m, win) == {"x": 10, "y": 135, "w": 50, "h": 20}


def test_web_rect_to_screen_non_retina_200_percent_and_js_fallback():
    m = {"iw": 600, "ih": 350, "ow": 1200, "oh": 800, "sx": 40, "sy": 30, "dpr": 2}  # 1x screen, 200%
    assert web_to_screen({"l": 10, "t": 10, "w": 50, "h": 20}, m) == {"x": 60, "y": 150, "w": 100, "h": 40}


# ------------------------------------------------------------ steps
def test_highlights_exact_frame_with_label_and_says_line():
    g, r, clock, comp, said, done = make()
    r.probes["w1"] = still()
    r.clicks.append((1001.0, (140.0, 210.0)))
    run(g, [{"id": "w1", "say": "Click Settings", "expect": "click", "label": "Settings"}])
    assert comp.boxes()[0] == ("highlight", (100.0, 200.0, 80.0, 24.0), "Settings")
    assert said == ["Click Settings", "That's it."]
    assert done[0]["status"] == "done" and g.status()["state"] == "done"
    assert comp.calls[-2:] == [("clear",), ("hide",)]


def test_pad_is_capped_at_4_points():
    g, r, clock, comp, said, done = make(pad=10)
    r.probes["e3"] = still()
    r.activity_at = 1000.5
    run(g, [{"id": "e3", "say": "Look here", "expect": "any"}])
    assert comp.boxes()[0][1] == (96.0, 196.0, 88.0, 32.0)


def test_click_outside_does_not_count_then_inside_does():
    g, r, clock, comp, said, done = make()
    r.probes["w1"] = still()
    r.clicks += [(1002.0, (500.0, 500.0)), (1010.0, (101.0, 223.0))]
    run(g, [{"id": "w1", "say": "Click it", "expect": "click"}])
    assert done[0]["status"] == "done"
    assert 1010.0 <= clock.t < 1011.0


def test_click_before_the_step_started_is_ignored():
    g, r, clock, comp, said, done = make(max_wait=5, step_timeout=100)
    r.probes["w1"] = still()
    r.clicks.append((990.0, (120.0, 210.0)))
    run(g, [{"id": "w1", "say": "Click it", "expect": "click"}])
    assert done[0]["status"] == "timeout"


def test_click_detected_by_focus_change():
    g, r, clock, comp, said, done = make()
    r.probes["e2"] = lambda t: {"frame": dict(BTN), "value": "", "focused": t >= 1003, "location": "Mail"}
    run(g, [{"id": "e2", "say": "Click the search field", "expect": "click"}])
    assert done[0]["status"] == "done" and clock.t < 1004


def test_click_that_navigates_away_counts_as_done():
    g, r, clock, comp, said, done = make()
    r.probes["w1"] = lambda t: {"frame": dict(BTN), "value": None, "focused": False, "location": "a"} if t < 1004 else None
    r.clicks.append((1003.9, (900.0, 900.0)))  # pointer sample missed the button, but the page moved on
    run(g, [{"id": "w1", "say": "Click Next", "expect": "click"}])
    assert done[0]["status"] == "done"


def test_type_waits_for_the_value_to_settle():
    g, r, clock, comp, said, done = make(type_settle=1.5)
    r.probes["w5"] = lambda t: {"frame": dict(BTN), "focused": True, "location": "a",
                                "value": "" if t < 1002 else "he" if t < 1003 else "hello"}
    run(g, [{"id": "w5", "say": "Type your name", "expect": "type"}])
    assert done[0]["status"] == "done"
    assert 1004.5 <= clock.t < 1005.0  # 1.5 s after the last change at about 1003


def test_type_hint_match_finishes_early():
    g, r, clock, comp, said, done = make(type_settle=5)
    r.probes["w5"] = lambda t: {"frame": dict(BTN), "focused": True, "location": "a",
                                "value": "" if t < 1002 else "Lisbon"}
    run(g, [{"id": "w5", "say": "Type Lisbon", "expect": "type", "text": "lisbon"}])
    assert done[0]["status"] == "done" and clock.t < 1003


def test_type_in_unreadable_field_uses_keystrokes():
    g, r, clock, comp, said, done = make(type_settle=1.0)
    r.probes["e9"] = still(value=None)
    r.keys += [1002.0, 1002.5]
    run(g, [{"id": "e9", "say": "Type your password", "expect": "type"}])
    assert done[0]["status"] == "done" and 1003.5 <= clock.t < 1004


def test_any_input_completes_a_step_without_an_element():
    g, r, clock, comp, said, done = make()
    r.activity_at = 1001.0
    run(g, [{"say": "Press Command S", "expect": "any"}])
    assert done[0]["status"] == "done" and comp.boxes() == []


def test_timeout_nudges_once_then_stops():
    g, r, clock, comp, said, done = make(step_timeout=10, max_wait=30)
    r.probes["w1"] = still()
    run(g, [{"id": "w1", "say": "Click Save", "expect": "click"}])
    assert said == ["Click Save", "Take your time. Click Save"]
    assert done[0]["status"] == "timeout" and "Click Save" in done[0]["reason"]


def test_stop_cancels_and_clears_without_on_done():
    g, r, clock, comp, said, done = make()
    r.probes["w1"] = still()
    clock.hooks.append((1005.0, g.stop))
    g.start([{"id": "w1", "say": "Click it", "expect": "click"}, {"id": "w1", "say": "Again"}])
    g.join(10)
    st = g.status()
    assert st["state"] == "stopped" and not st["running"] and st["step"] == 1
    assert done == [] and said == ["Click it"]
    assert ("clear",) in comp.calls


def test_vanished_element_stops_and_reports():
    g, r, clock, comp, said, done = make()
    r.probes["w1"] = lambda t: still()(t) if t < 1003 else None
    run(g, [{"id": "w1", "say": "Click it", "expect": "click"}])
    assert done[0]["status"] == "vanished" and "w1" in done[0]["reason"]
    assert said == ["Click it"]


def test_steps_advance_and_status_counts():
    g, r, clock, comp, said, done = make()
    r.probes["w1"] = still()
    r.probes["w2"] = still(frame={"x": 300.0, "y": 40.0, "w": 20.0, "h": 20.0})
    r.clicks += [(1001.0, (110.0, 210.0)), (1003.0, (310.0, 50.0))]
    seen = []
    clock.hooks.append((1002.0, lambda: seen.append(g.status())))
    run(g, [{"id": "w1", "say": "One"}, {"id": "w2", "say": "Two"}])
    assert seen[0]["step"] == 2 and seen[0]["total"] == 2
    assert [b[1] for b in comp.boxes()] == [(100.0, 200.0, 80.0, 24.0), (300.0, 40.0, 20.0, 20.0)]
    assert said == ["One", "Two", "That's it."]


def test_box_follows_a_moving_element():
    g, r, clock, comp, said, done = make()
    r.probes["w1"] = lambda t: {"frame": {**BTN, "y": 200.0 if t < 1002 else 120.0}, "value": None,
                                "focused": False, "location": "a"}
    r.clicks.append((1004.0, (110.0, 130.0)))
    run(g, [{"id": "w1", "say": "Click it"}])
    assert [b[1][1] for b in comp.boxes()] == [200.0, 120.0]
    assert done[0]["status"] == "done"


def test_bad_steps_are_rejected_before_anything_shows():
    g, r, clock, comp, said, done = make()
    r.probes["w1"] = still()
    r.unresolvable.add("e4")
    r.probes["e4"] = still()
    assert g.start([]).startswith("Error")
    assert "id" in g.start([{"id": "x; alert(1)", "say": "Hi"}])
    assert "expect" in g.start([{"id": "w1", "say": "Hi", "expect": "drag"}])
    assert "needs an id" in g.start([{"say": "Click", "expect": "click"}])
    assert "not on screen" in g.start([{"id": "w1", "say": "A"}, {"id": "e4", "say": "B"}])
    assert g.start([{"id": "w1"}] * (guide.MAX_STEPS + 1)).startswith("Error")
    assert comp.boxes() == [] and said == []


def test_chat_box_that_empties_on_enter_still_counts():
    g, r, clock, comp, said, done = make(type_settle=1.0)
    r.probes["w5"] = lambda t: {"frame": dict(BTN), "focused": True, "location": "a",
                                "value": "hi there" if 1002 <= t < 1002.5 else ""}
    run(g, [{"id": "w5", "say": "Type a message and press return", "expect": "type"}])
    assert done[0]["status"] == "done" and clock.t < 1004


def test_box_is_taken_away_when_the_control_scrolls_out_of_view():
    g, r, clock, comp, said, done = make()
    r.probes["w1"] = lambda t: still(frame=None if 1002 <= t < 1003 else BTN)(t)
    r.clicks.append((1004.0, (110.0, 210.0)))
    run(g, [{"id": "w1", "say": "Click it"}])
    kinds = [c[0] for c in comp.calls]
    first = kinds.index("highlight")
    assert kinds[first:first + 3] == ["highlight", "clear", "highlight"]
    assert done[0]["status"] == "done"
