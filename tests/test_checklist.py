"""The checklist (work_task plan), carrying on while items are left, and quiet rounds during a screen task."""
import threading
import time
from types import SimpleNamespace

from novakit.brain.decide import decide as dq
from novakit.hands import screen_run
from novakit.hands import screen_run_base as SRB
from novakit.hands import verify
from novakit.hands import worktasks

Mixin = screen_run.ScreenRunMixin


def store():
    return worktasks.TaskStore(":memory:")


def test_plan_makes_every_item_in_order_and_done_moves_on():
    s = store()
    s.run_tool({"action": "plan", "items": ["reply to Sam", "book the room", "reply to Sam", " "]})
    assert [t.title for t in s.list()] == ["reply to Sam", "book the room"]       # repeats and blanks left out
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
    s.run_tool({"action": "clear"})
    assert s.open_count() == 0 and s.active() is None and s.done_count() == 3


def test_carry_on_while_items_are_left_then_give_up_without_progress():
    ws = store()
    run = verify.TaskRun("one and two")
    run.checklist = True
    ws.plan(["one", "two"])
    obj = SimpleNamespace(run=run, worktasks=ws)
    assert all("#1 one" in Mixin.checklist_left(obj) for _ in range(3))   # the next item is named
    assert Mixin.checklist_left(obj) is None           # three nudges with no item done: stop nudging
    ws.done()
    assert "#2 two" in Mixin.checklist_left(obj)       # progress: nudging starts again
    ws.done()
    assert Mixin.checklist_left(obj) is None


def test_no_checklist_this_exchange_no_nudge():
    ws = store()
    ws.plan(["old item"])
    assert Mixin.checklist_left(SimpleNamespace(run=verify.TaskRun("x"), worktasks=ws)) is None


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
    result = {"message": SimpleNamespace(stop_reason="tool_use")}
    q = SRB.quiet_gate(None, result)
    marker = object()
    _feed(q, ["Placing X in the corner.", marker])
    assert _drain(q) == [marker]                       # the words are dropped, markers still pass


def test_a_closing_reply_that_gives_up_is_held_back():
    result = {"message": SimpleNamespace(stop_reason="end_turn")}
    q = SRB.quiet_gate(None, result, push=lambda words: "cannot" in words)
    _feed(q, ["I cannot do that."])
    assert _drain(q) == [] and result["pushed"]


def test_quiet_round_says_the_closing_reply():
    result = {}
    q = SRB.quiet_gate(None, result)

    def produce():
        q.put("I won, three in a row.")
        result["message"] = SimpleNamespace(stop_reason="end_turn")
        q.put(None)
    threading.Thread(target=produce).start()
    assert _drain(q) == ["I won, three in a row."]


class Working(Mixin):
    """Just enough of a Brain for the quick "is this for me?" check while a task runs."""

    def __init__(self, p, check=True):
        self.run, self.nova, self._srlog = verify.TaskRun("play tic tac toe"), None, lambda *a: None
        self.decider = dq.FakeDecider({"addressed_to_agent": p})
        self.check = check

    def _cfg(self, group):
        return {"addressed_check": self.check}


def test_speech_while_working_needs_the_quick_check():
    assert Working(0.1).side_speech_for_me("the river and the kitchen have a little bit of a lamp") is False
    assert Working(0.9).side_speech_for_me("use the top row instead") is True
    assert Working(None).side_speech_for_me("hm") is True               # no answer: it counts as for Nova
    assert Working(0.1, check=False).side_speech_for_me("hm") is True   # the check is off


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
