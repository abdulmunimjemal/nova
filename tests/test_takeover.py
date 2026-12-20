import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from novakit.hands import takeover  # noqa: E402

pytestmark = pytest.mark.skipif(takeover.Q is None, reason="needs macOS Quartz")


@pytest.fixture
def fake(monkeypatch):
    """Seconds since the last event per type, and the pointer, under test control."""
    state = {"since": {}, "pointer": (100.0, 100.0)}
    monkeypatch.setattr(takeover, "_since", lambda et: state["since"].get(et, 1e9))
    monkeypatch.setattr(takeover, "pointer", lambda: state["pointer"])
    takeover._own.clear()
    takeover._own_recent.clear()
    monkeypatch.setattr(takeover, "_own_point", None)
    return state


def test_quiet_user_is_not_active(fake):
    t = takeover.mark()
    assert not takeover.user_active_since(t)


def test_key_click_scroll_interrupt_at_once(fake):
    for et in (takeover.Q.kCGEventKeyDown, takeover.Q.kCGEventLeftMouseDown, takeover.Q.kCGEventScrollWheel,
               takeover.Q.kCGEventFlagsChanged):
        t = takeover.mark()
        fake["since"] = {et: 0.0}
        assert takeover.user_active_since(t), et
        fake["since"] = {}


def test_a_key_of_novas_own_that_is_counted_late_is_not_the_user(fake, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(takeover.time, "monotonic", lambda: now[0])
    t = takeover.mark()
    now[0] += 1
    takeover.note_posted("key")
    now[0] += 0.8
    fake["since"] = {takeover.Q.kCGEventKeyDown: 0.5}                 # an app looked at it for 0.3 s first
    assert not takeover.user_active_since(t)
    fake["since"] = {takeover.Q.kCGEventKeyDown: 0.1}                 # 0.7 s after Nova's: somebody typed
    assert takeover.activity(t) == {"kind": "key", "ago": 0.1, "after_own": 0.7}


def test_motion_needs_travel(fake):
    t = takeover.mark()
    fake["since"] = {takeover.Q.kCGEventMouseMoved: 0.0}
    fake["pointer"] = (101.0, 100.5)  # jitter
    assert not takeover.user_active_since(t)
    fake["pointer"] = (110.0, 100.0)
    assert takeover.activity(t)["kind"] == "move"
    assert not takeover.user_active_since(t, "assistive")  # 10 points < 48
    fake["pointer"] = (200.0, 100.0)
    assert takeover.user_active_since(t, "assistive")


def test_novas_own_hid_events_are_ignored(fake, monkeypatch):
    t = takeover.mark()
    now = takeover.time.monotonic()
    monkeypatch.setattr(takeover.time, "monotonic", lambda: now + 0.5)
    takeover._own["click"] = now + 0.49  # Nova clicked 10 ms before the counter's event
    takeover._own["move"] = now + 0.49
    monkeypatch.setattr(takeover, "_own_point", (300.0, 300.0))
    fake["pointer"] = (300.0, 300.0)
    fake["since"] = {takeover.Q.kCGEventLeftMouseDown: 0.0, takeover.Q.kCGEventMouseMoved: 0.0}
    assert not takeover.user_active_since(t)
    fake["since"] = {takeover.Q.kCGEventKeyDown: 0.0}  # Nova never typed: the user did
    assert takeover.user_active_since(t)


def test_novas_own_drag_is_not_a_user_click(fake, monkeypatch):
    """A drag posts mouse down, then mouse up half a second later: both are Nova's (a chess move once
    stopped itself as "you took over the mouse")."""
    t = takeover.mark()
    clock = {"now": takeover.time.monotonic()}
    monkeypatch.setattr(takeover.time, "monotonic", lambda: clock["now"])
    down = clock["now"] = clock["now"] + 0.1
    takeover.note_posted("click", (300.0, 300.0))        # mouse down
    clock["now"] += 0.5
    takeover.note_posted("click", (300.0, 200.0))        # mouse up at the end of the drag
    fake["pointer"] = (300.0, 200.0)
    fake["since"] = {takeover.Q.kCGEventLeftMouseDown: clock["now"] - down}
    assert not takeover.user_active_since(t)
    fake["since"] = {takeover.Q.kCGEventLeftMouseDown: 0.2}   # a click nobody posted: the user
    assert takeover.user_active_since(t)


def test_events_before_t_do_not_count(fake):
    fake["since"] = {takeover.Q.kCGEventKeyDown: 5.0}
    t = takeover.mark()
    assert not takeover.user_active_since(t)


def test_real_counters_are_cheap():
    import time

    t0 = time.perf_counter()
    for _ in range(100):
        takeover.user_active_since(takeover.mark())
    assert (time.perf_counter() - t0) / 100 * 1000 < 2
    assert takeover.idle_seconds() >= 0


def test_esc_twice(monkeypatch):
    w = takeover.EscWatch()
    seq = iter([True, False, True])
    monkeypatch.setattr(takeover.Q, "CGEventSourceKeyState", lambda *_: next(seq))
    assert not w.poll()
    assert not w.poll()
    assert w.poll()
