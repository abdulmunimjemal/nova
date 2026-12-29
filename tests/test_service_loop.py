"""A job in the user's services with Nova's own model: above all, what can run."""
import json
import threading
import time
from types import SimpleNamespace as NS

import pytest

from novakit.integrations.mcp_client import McpError
from novakit.integrations.service_loop import Failed, Loop


def use(name, i="1", **inp):
    return NS(type="tool_use", id=i, name=name, input=inp)


def say(*blocks, stop="end_turn"):
    return NS(stop_reason=stop, content=[NS(type="text", text=b) if isinstance(b, str) else b for b in blocks])


class Model:
    """Answers as written, and keeps what it was sent."""

    def __init__(self, *turns):
        self.turns, self.seen = list(turns), []

    def __call__(self, **kw):
        self.seen.append(json.loads(json.dumps(kw, default=lambda o: vars(o))))
        return self.turns.pop(0)

    def told(self, n=-1):
        return [b["content"][0]["text"] for b in self.seen[n]["messages"][-1]["content"]]


def loop(model, ran, **kw):
    def call(t, args):
        ran.append((t["about"], args))
        if args.get("q") == "bad":
            raise McpError("it is gone")
        return f"result for {args}", False
    tools = {"find": {"about": "Find mail", "schema": {"type": "object"}, "read": True},
             "send": {"about": "Send mail", "schema": {"type": "object"}, "read": False}}
    return Loop(model, call, tools, **kw)


def test_a_failed_call_is_told_to_the_model():
    m = Model(say(use("call", "a", tool="find", inputs='{"q":"bad"}')), say("Spoken summary: none."))
    done = loop(m, []).run("Any mail?")
    assert done.calls == 1 and not done.changed and "it is gone" in m.told()[0]


def test_a_look_up_can_never_change_anything():
    ran = []
    assert not loop(Model(say(use("call", tool="send", inputs="{}")), say("no")), ran).run("Look").changed and not ran
    assert loop(Model(say(use("call", tool="send", inputs="{}")), say("sent")), ran, changes=True).run("Send").changed and ran


def test_tool_input_that_is_not_one_object_is_not_run():
    ran = []
    loop(Model(say(use("call", tool="find", inputs="[1]")), say("ok")), ran).run("x")
    assert not ran


def test_an_answer_in_a_shape_and_half_an_answer_is_never_taken():
    shape = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}
    assert loop(Model(say('{"n": 4}')), []).run("How many?", shape).data == {"n": 4}
    m = Model(say(use("answer"), stop="max_tokens"), say("{}"), say(use("answer", n=3)))
    assert loop(m, []).run("How many?", shape).data == {"n": 3} and len(m.seen) == 3


def test_stop_and_deadline_end_the_job_and_a_change_is_remembered():
    stop, hang = threading.Event(), threading.Event()
    threading.Timer(0.3, stop.set).start()
    t0 = time.monotonic()
    with pytest.raises(Failed) as e:
        loop(lambda **kw: hang.wait(20), [], stop=stop.is_set).run("x")
    assert e.value.stopped == "cancelled" and time.monotonic() - t0 < 3
    hang.set()
    with pytest.raises(Failed) as e:
        loop(Model(), [], deadline=time.monotonic() - 1).run("x")
    assert e.value.stopped == "timeout"
    lp = loop(Model(say(use("call", tool="send", inputs="{}"))), [], changes=True)
    with pytest.raises(IndexError):                    # the model is gone after the send
        lp.run("x")
    assert lp.changed                                  # so no other way does it a second time
