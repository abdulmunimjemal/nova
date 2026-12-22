"""The companion's pure drawing logic (novakit/ui/overlay/drawkit.py), its message checks, the offscreen draw-shots render
and the client's event reader. Nothing is shown on screen and no input is posted."""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

from novakit.ui.overlay import drawkit as K

BOUNDS = (0.0, 0.0, 1000.0, 600.0)


def item(spec, t=0.0, **kw):
    pl = K.place(spec, bounds=BOUNDS)
    return K.make_item(spec, pl, t, **kw)


# ---- placement and geometry ----------------------------------------------------------------------------
# ---- the board ------------------------------------------------------------------------------------------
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
    assert K.hit((100, 150), [it], {}, None, 0.5, bounds) == ("shape", "d1")
    assert K.hit((200, 150), [it], {}, None, 0.5, bounds) is None          # the app under it keeps the click
    cr = K.close_rect(it)
    assert K.hit((cr[0] + 9, cr[1] + 9), [it], {}, "d1", 0.5, bounds) == ("close", "d1")
    card = item({"id": "c1", "shape": "card", "nums": [500, 300], "text": "note"}, t=-1.0)
    assert K.hit((510, 310), [card], {"c1": (500, 300, 100, 50)}, None, 0.5, bounds) == ("card", "c1")


def test_password_fields_are_never_covered():
    pl = K.place({"shape": "box", "nums": [100, 100, 50, 20]})
    assert K.covers(pl, "box", [(120, 105, 100, 20)])
    assert not K.covers(pl, "box", [(400, 400, 100, 20)])


def test_card_placement_stays_on_screen():
    r = K.place_card((380, 200), (900, 100, 50, 20), BOUNDS)
    assert r[0] + r[2] <= 1000 - 16 and r[0] >= 16
    top_right = K.place_card((380, 200), None, BOUNDS)
    assert top_right[:2] == (1000 - 16 - 380, 40)


# ---- answer text ------------------------------------------------------------------------------------------------
# ---- notice fitting, bubble, confirm, follow -----------------------------------------------------------------------
def test_fit_never_cuts_mid_word():
    s = K.fit("Insert did not run because the field went away", 40)
    assert len(s) <= 40 and s.endswith("…") and s[:-1].split()[-1] in "Insert did not run because the field"
    assert K.fit("short", 40) == "short"


def test_confirm_wait_and_hover_pauses():
    assert K.confirm_wait(None, 3) == 3.0
    assert K.confirm_wait(30, 30) == K.MAX_CONFIRM
    c = {"total": 5.0, "start": 0.0, "paused_for": 0.0, "hover_start": None}
    assert K.confirm_remaining(c, 2.0) == pytest.approx(3.0)
    K.confirm_hover(c, True, 2.0)
    K.confirm_hover(c, False, 4.0)                      # two seconds of hover do not count
    assert K.confirm_remaining(c, 4.0) == pytest.approx(3.0)


# ---- the companion's message checks -------------------------------------------------------------------------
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


# ---- the client's event reader ---------------------------------------------------------------------------------