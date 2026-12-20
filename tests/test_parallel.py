"""Lookups run at the same time; screen steps run in order; a stop does not wait."""
import threading
import time
from types import SimpleNamespace
from novakit.app.conversation import duplicate_call
from novakit.brain import parallel


def call(i, name, **inp):
    return SimpleNamespace(id=i, name=name, input=inp, type="tool_use")


def run(brain, blocks, result=None, interrupt=None):
    seen = set()
    return [(b.id, out) for b, _, out, _ in parallel.run_calls(brain, blocks, result or {}, interrupt or threading.Event(),
                                                               lambda n, i: duplicate_call(n, i, seen))]


def test_three_lookups_run_together_beside_the_screen_steps():
    together, order = threading.Barrier(3, timeout=5), []

    def run_tool(name, inp):
        if name in parallel.TOGETHER:
            together.wait()                  # passes only when all three run at once
        else:
            order.append(inp["n"])
        return name
    out = run(SimpleNamespace(run_tool=run_tool), [
        call("a", "check_email"), call("b", "act", n=1), call("c", "calendar"), call("d", "act", n=2),
        call("e", "search_history"), call("f", "calendar")])
    assert order == [1, 2] and [i for i, _ in out] == list("abcdef")
    assert out[0][1] == "check_email" and out[5][1].startswith("Not run")     # the repeat


def test_a_lookup_starts_while_the_reply_is_still_written_and_runs_once():
    ran = []
    brain = SimpleNamespace(run_tool=lambda name, inp: ran.append(name) or "mail")
    result, b = {}, call("a", "check_email")
    parallel.early(brain, b, result)
    parallel.early(brain, call("z", "send_draft"), result)                    # never early
    assert run(brain, [b], result) == [("a", "mail")] and ran == ["check_email"]


def test_nothing_early_in_a_retried_reply_or_when_not_for_nova():
    ran = []
    brain = SimpleNamespace(run_tool=lambda name, inp: ran.append(name) or "mail")
    parallel.early(brain, call("a", "check_email"), {"guard": SimpleNamespace(attempt=1)})
    box = {"event": threading.Event(), "p": 0.1}
    box["event"].set()
    fut = parallel.start(brain, "check_email", {}, {"addressed": box})
    assert fut.result(2).startswith("Not run") and ran == []


def test_a_stop_does_not_wait_for_a_lookup_and_an_error_is_an_answer():
    stop, hold = threading.Event(), threading.Event()
    brain = SimpleNamespace(run_tool=lambda name, inp: hold.wait(5))
    threading.Timer(0.1, stop.set).start()
    t0 = time.monotonic()
    out = run(brain, [call("a", "check_email"), call("b", "calendar")], interrupt=stop)
    hold.set()
    assert time.monotonic() - t0 < 2 and [o for _, o in out] == [parallel.STOPPED] * 2

    def broken(name, inp):
        raise ValueError("no network")
    assert parallel.start(SimpleNamespace(run_tool=broken), "calendar", {}).result(2).startswith("Error")
