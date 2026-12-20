import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

import os  # noqa: E402

from novakit.hands import apps, ax, axact, axmatch, axpost, axread, axtable  # noqa: E402

# Live parts read the real screen's apps and the fixture test drives a
# window: opt-in only (NOVA_AX_LIVE=1), never while someone uses the Mac.
live = pytest.mark.skipif(os.environ.get("NOVA_AX_LIVE") != "1" or not ax.trusted(),
                          reason="live AX test: set NOVA_AX_LIVE=1 on an idle Mac")


def el(role, title, x, y, w=80, h=20, **kw):
    return dict(role=role, title=title, frame=dict(x=x, y=y, w=w, h=h), **kw)


TABLE = [
    el("AXStaticText", "Search results", 10, 40),
    el("AXTextField", "Search", 10, 10, 300),
    el("AXButton", "Send", 400, 500),
    el("AXButton", "Send", 400, 300, layer="dialog"),
    el("AXLink", "First result", 10, 60), el("AXLink", "Second result", 10, 90), el("AXLink", "Third result", 10, 120),
    el("AXButton", "", 5, 5, ancestor="Compose"),
]


def test_rank_like_freefall():
    assert axmatch.rank("the search field", TABLE)[0]["title"] == "Search"
    top = axmatch.rank("Send button", TABLE)
    assert top[0]["layer"] == "dialog" and top[0]["score"] == 1.0  # the one on top wins the tie
    assert axmatch.rank("second result", TABLE)[0]["title"] == "Second result"
    assert axmatch.rank("last result", TABLE)[0]["title"] == "Third result"
    assert axmatch.rank("compose", TABLE)[0]["ancestor"] == "Compose"
    assert axmatch.rank("nothing like it", TABLE) == []


def test_parse_combo():
    assert axpost.parse_combo("cmd+t")[0] == 17
    code, flags = axpost.parse_combo("cmd+shift+]")
    assert code == 30 and flags & axpost.Q.kCGEventFlagMaskCommand and flags & axpost.Q.kCGEventFlagMaskShift
    assert axpost.parse_combo("pagedown")[0] == 121
    assert axpost.parse_combo("Return")[0] == 36
    assert axpost.parse_combo("cmd+nope") is None


def test_secure_and_layers():
    assert ax.is_secure("AXTextField", "AXSecureTextField") and ax.is_secure("AXSecureTextField", "")
    assert ax.layer_of("AXMenu", "") == "menu" and ax.layer_of("AXGroup", "AXApplicationDialog") == "dialog"
    assert ax.layer_of("AXGroup", "") is None


def test_unknown_id_fails_cleanly():
    assert axact.press("e999999") is False and "id" in ax.last_error
    assert axact.set_text("nope", "x") is False


@live
def test_read_the_front_app_fast():
    t = time.perf_counter()
    app = apps.front_app()
    assert app.get("pid")
    f = axread.focused_element()
    assert set(f) >= {"role", "subrole", "title", "secure"} or f == {}
    els = axtable.elements(max_items=60)
    assert all(e["role"] != "AXSecureTextField" and "id" in e and set(e["frame"]) == {"x", "y", "w", "h"} for e in els)
    again = axtable.elements(max_items=60)
    assert [e["id"] for e in els] == [e["id"] for e in again]  # stable within the window
    if els:
        c = els[0]["frame"]
        assert axread.element_at(c["x"] + c["w"] / 2, c["y"] + c["h"] / 2).get("role")
    assert (time.perf_counter() - t) < 2.0
    assert isinstance(ax.secure_input_on(), bool)


@live
def test_press_and_set_text_on_a_fixture_window():
    """Acts only on a nearly transparent window this test owns."""
    import subprocess

    p = subprocess.Popen([sys.executable, str(Path(__file__).with_name("ax_fixture_app.py"))],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout.readline().strip() == "READY"
        time.sleep(0.3)
        t = time.perf_counter()
        found = axtable.find("Fixture OK button", app_pid=p.pid)
        find_ms = (time.perf_counter() - t) * 1000
        assert found and found[0]["title"] == "Fixture OK"
        t = time.perf_counter()
        assert axact.press(found[0]["id"]), ax.last_error
        press_ms = (time.perf_counter() - t) * 1000
        assert p.stdout.readline().strip() == "PRESSED"
        field = axtable.find("fixture search field", app_pid=p.pid)
        assert field and field[0]["role"] == "AXTextField"
        t = time.perf_counter()
        assert axact.set_text(field[0]["id"], "hello nova"), ax.last_error
        set_ms = (time.perf_counter() - t) * 1000
        assert any(e.get("value") == "hello nova" for e in axtable.elements(app_pid=p.pid))
        f = found[0]["frame"]
        cx, cy = f["x"] + f["w"] / 2, f["y"] + f["h"] / 2
        before = axpost.Q.CGEventGetLocation(axpost.Q.CGEventCreate(None))
        t = time.perf_counter()
        r = axpost.background_click(p.pid, cx, cy)
        click_ms = (time.perf_counter() - t) * 1000
        assert r["ok"] and r["via"] == "ax-press", r
        assert p.stdout.readline().strip() == "PRESSED"
        # Text as Unicode key events to this one app (Background mode's fallback).
        assert axact.focus(field[0]["id"]), ax.last_error
        t = time.perf_counter()
        assert axpost.post_to_app(p.pid, [{"type": "text", "text": " ok"}]), ax.last_error
        post_ms = (time.perf_counter() - t) * 1000
        time.sleep(0.3)
        values = [e.get("value", "") for e in axtable.elements(app_pid=p.pid) if e["role"] == "AXTextField"]
        assert any(v.endswith(" ok") for v in values), values
        after = axpost.Q.CGEventGetLocation(axpost.Q.CGEventCreate(None))
        assert (before.x, before.y) == (after.x, after.y)  # the real pointer never moved
        print(f"find {find_ms:.1f} ms, press {press_ms:.1f} ms, set_text {set_ms:.1f} ms, "
              f"background_click {click_ms:.1f} ms, post_to_app text {post_ms:.1f} ms")
    finally:
        p.stdin.close()
        p.wait(5)
