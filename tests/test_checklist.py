"""The checklist (work_task plan), carrying on while items are left, and quiet rounds during a screen task."""
import threading
import time
from types import SimpleNamespace

from novakit.hands import worktasks
from novakit.hands import screen_run


def store():
    return worktasks.TaskStore(":memory:")


def test_plan_makes_every_item_in_order_and_done_moves_on():
    s = store()
    out = s.run_tool({"action": "plan", "items": ["reply to Sam", "book the room", "reply to Sam", " "]})
    assert "Checklist of 2 items" in out
    assert s.active().title == "reply to Sam" and s.open_count() == 2
    s.run_tool({"action": "done"})
    assert s.active().title == "book the room"
    s.run_tool({"action": "done"})
    assert s.open_count() == 0


def test_a_thousand_items_and_the_context_stays_short():
    s = store()
    s.plan([f"item {i}" for i in range(1000)])
    ctx = s.context()
    assert "999 still to do" in ctx and "991 more" in ctx and len(ctx) < 600


def test_clear_drops_the_rest():
    s = store()
    s.plan(["a", "b", "c"])
    assert s.run_tool({"action": "clear"}) == "Cleared 3 open items."
    assert s.open_count() == 0


def _find_method(name):
    for v in vars(screen_run).values():
        if isinstance(v, type) and name in vars(v):
            return vars(v)[name]
    raise AssertionError(name)


def test_carry_on_while_items_are_left_then_give_up_without_progress():
    ws = store()
    run = SimpleNamespace(checklist=True)
    ws.plan(["one", "two"])
    left = _find_method("checklist_left")
    obj = SimpleNamespace(run=run, worktasks=ws)
    assert "2 items still open" in left(obj) and "#1 one" in left(obj)
    assert left(obj) and left(obj) is None            # three nudges with no item done: stop nudging
    ws.done()
    assert "1 item still open" in left(obj)           # progress: nudging starts again
    ws.done()
    assert left(obj) is None


def test_no_checklist_this_exchange_no_nudge():
    ws = store()
    ws.plan(["old item"])
    left = _find_method("checklist_left")
    assert left(SimpleNamespace(run=SimpleNamespace(checklist=False), worktasks=ws)) is None


def _feed(q, items):
    for x in items:
        q.put(x)
    q.put(None)


def _drain(q):
    out = []
    while True:
        x = q.get()
        if x is None:
            return out
        out.append(x)


def test_quiet_round_drops_narration_before_a_move():
    said = []
    result = {"message": SimpleNamespace(stop_reason="tool_use")}
    q = screen_run.QuietQueue(None, result, log=said.append)
    _feed(q, ["Placing X in the corner."])
    assert _drain(q) == [] and "narration" in said[0]


def test_quiet_round_says_the_closing_reply():
    result = {}
    q = screen_run.QuietQueue(None, result)

    def produce():
        q.put("I won, three in a row.")
        result["message"] = SimpleNamespace(stop_reason="end_turn")
        q.put(None)
    threading.Thread(target=produce).start()
    assert _drain(q) == ["I won, three in a row."]


def test_speech_while_working_needs_the_quick_check():
    from novakit.brain.decide import decide as dq
    method = _find_method("side_speech_for_me")

    def brain(p):
        return SimpleNamespace(run=SimpleNamespace(request="play tic tac toe"), nova=None,
                               decider=dq.FakeDecider({"addressed_to_agent": p}), _srlog=lambda *a: None,
                               _cfg=lambda g: {"addressed_check": True}, _fast_timeout=lambda: 2.0)
    assert method(brain(0.1), "the river and the kitchen have a little bit of a lamp") is False
    assert method(brain(0.9), "use the top row instead") is True


def test_quiet_round_keeps_markers_that_are_not_words():
    marker = object()
    q = screen_run.QuietQueue(None, {"message": SimpleNamespace(stop_reason="tool_use")}, log=lambda *a: None)
    _feed(q, [marker, "Taking the center."])
    assert _drain(q) == [marker]


def test_work_nobody_touched_for_hours_is_left_over():
    s = store()
    s.plan(["check the server", "write the report"])
    s.note("half way")
    now = time.time()
    assert s.leave_old(now + 3600) == 0 and s.active().title == "check the server"
    assert s.leave_old(now + worktasks.STALE_S + 60) == 2
    assert s.active() is None and s.context() == "" and s.open_count() == 0 and s.leave_old(now + 10**6) == 0
    assert "#1 [left over] check the server" in s.summary()
    assert s.add("open the mail").status == "active"       # the old work is not in its way
    s.done()
    assert s.active() is None                              # and does not come back by itself
    s.activate(1)
    assert s.active().title == "check the server" and s.open_count() == 2
