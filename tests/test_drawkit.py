"""The companion's pure drawing logic (novakit/ui/overlay/drawkit.py) and the offscreen draw-shots render. Nothing is
shown on screen and no input is posted."""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

from novakit.ui.overlay import drawkit as K
from novakit.ui.overlay import drawkit_cards as KC

BOUNDS = (0.0, 0.0, 1000.0, 600.0)


def measure(text, size, width):
    """A stand-in for the companion's font measure: 0.56 em per character, one line."""
    return (min(len(text) * size * 0.56, width), size * 1.25)


def item(spec, t=0.0, **kw):
    pl = K.place(spec, bounds=BOUNDS)
    return K.make_item(spec, pl, t, **kw)


# ---- the board and lifetimes -----------------------------------------------------------------------------------
def test_board_limits_replace_and_evict():
    b = K.Board()
    for i in range(K.MAX_ON_SCREEN):
        assert b.add(item({"id": f"d{i}", "shape": "box", "nums": [0, 0, 1, 1]})) == []
    out = b.add(item({"id": "dx", "shape": "box", "nums": [0, 0, 1, 1]}))
    assert out == ["d0"] and len(b.items) == K.MAX_ON_SCREEN
    b.clear()
    b.add(item({"id": "a", "name": "n", "shape": "box", "nums": [0, 0, 1, 1]}))
    assert b.add(item({"id": "b", "name": "n", "shape": "box", "nums": [5, 5, 1, 1]})) == ["a"]
    assert [i["id"] for i in b.items] == ["b"]
    b.clear()
    for i in range(K.MAX_KEPT):
        b.add(item({"id": f"k{i}", "shape": "box", "nums": [0, 0, 1, 1], "keep": True}))
    with pytest.raises(K.LimitError):
        b.add(item({"id": "k9", "shape": "box", "nums": [0, 0, 1, 1], "keep": True}))


def test_a_drawing_fades_in_holds_and_fades_out_unless_kept():
    it = item({"id": "d1", "shape": "box", "nums": [0, 0, 10, 10]}, t=100.0, dtime=0.5)
    assert K.opacity(it, 100.0) == 0.0 and K.opacity(it, 101.0) == 1.0
    fade_at = 100.0 + 0.5 + K.LIFE
    assert 0.0 < K.opacity(it, fade_at + K.FADE_OUT / 2) < 1.0
    assert not K.gone(it, fade_at + K.FADE_OUT - 0.01) and K.gone(it, fade_at + K.FADE_OUT + 0.01)
    kept = item({"id": "d2", "shape": "box", "nums": [0, 0, 10, 10], "keep": True}, t=100.0)
    answer = item({"id": "d3", "shape": "answer", "nums": [], "text": "hi"}, t=100.0)
    assert not K.gone(kept, 1e9) and not K.gone(answer, 1e9) and K.opacity(kept, 1e9) == 1.0
    b = K.Board()
    b.add(it)
    b.add(kept)
    assert [i["id"] for i in b.expire(fade_at + K.FADE_OUT + 1)] == ["d1"] and [i["id"] for i in b.items] == ["d2"]


def test_shapes_draw_on_quickly_and_ink_at_its_pace():
    box = item({"id": "d1", "shape": "box", "nums": [0, 0, 10, 10]})
    assert K.draw_time(box["spec"], box["place"]) == K.SHAPE_DRAW_TIME
    pen = {"id": "d2", "shape": "pen", "nums": [0, 0, 700, 0]}
    pl = K.place(pen)
    assert K.draw_time(pen, pl) == pytest.approx(1.0)                       # 700 points at 700 a second
    assert K.draw_time(pen, pl, speed_factor=2.0) == pytest.approx(0.5)
    ink = K.make_item(pen, pl, 0.0, dtime=1.0)
    assert K.progress(ink, 0.5) == pytest.approx(0.5) and K.progress(ink, 0.5, reduce_motion=True) == 1.0


def test_board_erase_and_windows():
    b = K.Board()
    b.add(item({"id": "a", "name": "x", "shape": "box", "nums": [0, 0, 10, 10]}))
    it = item({"id": "w", "shape": "box", "nums": [100, 100, 10, 10]}, window=7)
    b.add(it)
    assert b.erase_name("x")["id"] == "a"
    assert b.move_window(7, 5, 5) == ["w"] and b.get("w")["place"]["rect"][0] == 105.0
    assert [i["id"] for i in b.dismiss_window(7)] == ["w"] and not b.items


# ---- clicks: only outlines, labels, badges, cards and close buttons take the mouse ---------------------------
def test_hit_outline_not_inside():
    it = item({"id": "d1", "shape": "box", "nums": [100, 100, 200, 100]}, t=-1.0)
    bounds = lambda a: BOUNDS  # noqa: E731
    assert KC.hit((100, 150), [it], {}, None, 0.5, bounds, measure) == ("shape", "d1")
    assert KC.hit((200, 150), [it], {}, None, 0.5, bounds, measure) is None          # the app under it keeps the click
    cr = KC.close_rect(it)
    assert KC.hit((cr[0] + 9, cr[1] + 9), [it], {}, "d1", 0.5, bounds, measure) == ("close", "d1")
    card = item({"id": "c1", "shape": "card", "nums": [500, 300], "text": "note"}, t=-1.0)
    assert KC.hit((510, 310), [card], {"c1": (500, 300, 100, 50)}, None, 0.5, bounds, measure) == ("card", "c1")


def test_password_fields_are_never_covered():
    pl = K.place({"shape": "box", "nums": [100, 100, 50, 20]})
    assert KC.covers(pl, "box", [(120, 105, 100, 20)])
    assert not KC.covers(pl, "box", [(400, 400, 100, 20)])


def test_card_placement_stays_on_screen():
    r = KC.place_card((380, 200), (900, 100, 50, 20), BOUNDS)
    assert r[0] + r[2] <= 1000 - 16 and r[0] >= 16


def test_cards_sit_beside_what_they_are_about():
    note = item({"id": "c1", "shape": "card", "nums": [300, 200], "text": "note"})
    r = KC.card_rect(note, KC.card_size("A short note", measure), BOUNDS)
    assert r[0] > 300 and r[1] == pytest.approx(199.0)                      # to the right of its point
    lone = item({"id": "c2", "shape": "answer", "nums": [], "text": "hi"})
    assert K.place(lone["spec"]) is None                                    # the companion puts it at the pointer
    lone["place"] = K.placement((500, 300, 0, 0), anchor=(500, 300))
    assert KC.card_rect(lone, (380, 200), BOUNDS)[:2] == (1000 - 16 - 380, 40)   # about nothing: top right


# ---- the answer card's text ---------------------------------------------------------------------------------------
def test_answer_markdown_becomes_blocks_and_runs():
    text = "# Title\nFirst line\nstill first\n\n- one\n2) two\n---\n```\ncode  kept\n```"
    assert KC.answer_blocks(text) == [("heading", 1, "Title"), ("paragraph", "First line still first"),
                                     ("bullet", "one"), ("numbered", 2, "two"), ("rule",), ("code", "code  kept")]
    assert KC.inline_runs("a **b** `c` *d*") == [("a ", "plain"), ("b", "bold"), (" ", "plain"), ("c", "code"),
                                                (" ", "plain"), ("d", "italic")]


# ---- notice fitting, bubble, confirm, follow -----------------------------------------------------------------------
def test_fit_never_cuts_mid_word():
    s = KC.fit("Insert did not run because the field went away", 40)
    assert len(s) <= 40 and s.endswith("…") and s[:-1].split()[-1] in "Insert did not run because the field"
    assert KC.fit("short", 40) == "short"


def test_confirm_wait_and_hover_pauses():
    assert KC.confirm_wait(None, 3) == 3.0
    assert KC.confirm_wait(30, 30) == K.MAX_CONFIRM
    c = {"total": 5.0, "start": 0.0, "paused_for": 0.0, "hover_start": None}
    assert KC.confirm_remaining(c, 2.0) == pytest.approx(3.0)
    KC.confirm_hover(c, True, 2.0)
    KC.confirm_hover(c, False, 4.0)                      # two seconds of hover do not count
    assert KC.confirm_remaining(c, 4.0) == pytest.approx(3.0)


def test_a_reply_types_on_then_fades_and_a_transcript_stays():
    text = "Sure, it is done"
    assert KC.bubble_visible(text, "say", 10.0, 10.0) == 0
    assert KC.bubble_visible(text, "say", 10.0, 11.0) == len(text)           # typed on within 0.9 s
    assert KC.bubble_visible(text, "transcript", 10.0, 10.0) == len(text)
    assert KC.bubble_opacity(text, "say", 10.0, 12.0) == 1.0
    assert KC.bubble_expired(text, "say", 10.0, 20.0) and not KC.bubble_expired(text, "transcript", 10.0, 1e6)


def test_the_idle_companion_settles_beside_the_pointer():
    tip, vel = (0.0, 0.0), (0.0, 0.0)
    for _ in range(240):                                                    # four seconds at 60 frames
        tip, vel = KC.follow_step(tip, vel, (500.0, 300.0), 1 / 60)
    assert tip == pytest.approx((500 + K.REST_OFFSET[0], 300 + K.REST_OFFSET[1]), abs=0.5)


# ---- offscreen draw-shots (Freefall's idea): real AppKit rendering, no windows ---------------------------------------
@pytest.mark.skipif(sys.platform != "darwin", reason="AppKit")
def test_draw_shots_render_offscreen(tmp_path):
    pytest.importorskip("AppKit")
    from novakit.ui.overlay import draw_shots
    paths = draw_shots.draw_shots(str(tmp_path), size=(400, 300), scale=1.0, shots={
        "one": [{"id": "d1", "shape": "box", "nums": [20, 20, 100, 50], "text": "Save", "color": "red"},
                {"id": "d2", "shape": "step", "nums": [200, 150], "step": 1, "text": "Here"}],
        "card": [{"id": "c1", "shape": "answer", "nums": [], "text": "## Hi\n- one"}]})
    assert [os.path.basename(p) for p in paths] == ["one.png", "card.png"]
    import Quartz
    from Foundation import NSURL
    src = Quartz.CGImageSourceCreateWithURL(NSURL.fileURLWithPath_(paths[0]), None)
    img = Quartz.CGImageSourceCreateImageAtIndex(src, 0, None)
    assert Quartz.CGImageGetWidth(img) == 400
    prov = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(img))
    data = bytes(prov)
    bpr = Quartz.CGImageGetBytesPerRow(img)
    x, y = 20, 45                                       # on the box's left edge: red ink, not the page
    r, g, b = data[y * bpr + x * 4], data[y * bpr + x * 4 + 1], data[y * bpr + x * 4 + 2]
    assert r > 180 and g < 140 and b < 140


@pytest.mark.skipif(sys.platform != "darwin", reason="AppKit")
def test_the_companion_starts_by_path(tmp_path):
    """Nova starts companion.py by path, from any folder: it must find the rest of its own code."""
    pytest.importorskip("AppKit")
    script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "novakit/ui/overlay/companion.py")
    r = subprocess.run([sys.executable, script, "--draw-shots", str(tmp_path / "out")], capture_output=True, text=True,
                       timeout=90, cwd=tmp_path)
    assert r.returncode == 0, r.stderr[-2000:]
    assert [os.path.basename(p) for p in r.stdout.split()] == ["shapes.png", "cards.png"]
