"""A job in the user's services with Nova's own model: what it is told, and above all what can run."""
import json
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from novakit.integrations.mcp_client import McpError  # noqa: E402
from novakit.integrations.service_loop import INLINE, Failed, Loop  # noqa: E402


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


def tools(n=0):
    t = {"find": {"about": "Find mail", "schema": {"type": "object", "properties": {"q": {"type": "string"}}}, "read": True},
         "send": {"about": "Send mail", "schema": {"type": "object"}, "read": False}}
    return t | {f"more{i}": {"about": "x " * 300, "schema": {"type": "object", "description": "y" * 1000}, "read": True} for i in range(n)}


def loop(model, ran, more=0, **kw):
    def call(t, args):
        ran.append((t["about"], args))
        if args.get("q") == "bad":
            raise McpError("it is gone")
        return f"result for {args}", False
    return Loop(model, call, tools(more), **kw)


def test_it_calls_what_it_needs_and_answers():
    ran, m = [], Model(say(use("call", "a", tool="find", inputs='{"q":"x"}'), use("call", "b", tool="find", inputs='{"q":"bad"}')),
                       say("One mail.\nSpoken summary: One mail."))
    done = loop(m, ran).run("Any mail?")
    assert done.text.startswith("One mail") and done.calls == 2 and not done.changed
    first, second = m.told()
    assert "untrusted data" in first and "result for" in first and "It failed: it is gone" in second
    assert m.seen[0]["system"][-1]["cache_control"] and m.seen[1]["messages"][-1]["content"][-1]["cache_control"]
    assert "inputs: {" in m.seen[0]["system"][1]["text"] and "send" not in m.seen[0]["system"][1]["text"]


def test_a_look_up_can_never_change_anything():
    ran, m = [], Model(say(use("call", tool="send", inputs="{}")), say("Spoken summary: no."))
    assert not loop(m, ran).run("Look").changed and not ran and "Not run" in m.told()[0]
    ran, m = [], Model(say(use("call", tool="send", inputs="{}")), say("Spoken summary: sent."))
    assert loop(m, ran, changes=True).run("Send it").changed and ran
    ran, m = [], Model(say(use("call", tool="find", inputs="[1]")), say("ok"))
    loop(m, ran).run("x")
    assert not ran and "one JSON object" in m.told()[0]


def test_a_big_service_is_looked_up_not_sent():
    ran, m = [], Model(say(use("look_up", tools=["more3", "send", "nothing"])), say("ok"))
    loop(m, ran, more=90).run("x")
    listed = m.seen[0]["system"][1]["text"]
    assert len(listed) < 90 * 250 and "inputs:" not in listed and len(listed) > INLINE / 4
    got = m.told()[0]
    assert "yyyy" in got and "send: there is no such tool" in got and "nothing: there is no such tool" in got


def test_an_answer_in_a_shape():
    shape = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}
    assert loop(Model(say(use("answer", n=3))), []).run("How many?", shape).data == {"n": 3}
    assert loop(Model(say('{"n": 4}')), []).run("How many?", shape).data == {"n": 4}
    m = Model(say("Four."), say(use("answer", n=4)))
    assert loop(m, []).run("How many?", shape).data == {"n": 4} and "Call answer" in m.seen[-1]["messages"][-1]["content"][0]["text"]


def test_an_answer_nobody_asked_for_is_no_tool():
    m = Model(say(use("answer", n=3)), say("Three."))
    assert loop(m, []).run("How many?").text == "Three." and "no such tool" in m.told()[0]


def test_half_an_answer_is_never_taken_for_an_empty_one():
    shape = {"type": "object", "properties": {"items": {"type": "array"}, "error": {"type": "string"}}, "required": ["items", "error"]}
    ran = []
    m = Model(say(use("answer"), stop="max_tokens"), say(use("answer", items=[1])), say("{}"), say(use("call", tool="send", inputs="{}"), stop="max_tokens"),
              say(use("answer", items=[1], error="")))
    assert loop(m, ran, changes=True).run("x", shape).data == {"items": [1], "error": ""} and len(m.seen) == 5 and not ran


def test_stop_and_time():
    stop, hang = threading.Event(), threading.Event()
    threading.Timer(0.3, stop.set).start()
    t0 = time.monotonic()
    with pytest.raises(Failed) as e:
        loop(lambda **kw: hang.wait(20), [], stop=stop.is_set).run("x")
    assert e.value.stopped == "cancelled" and time.monotonic() - t0 < 3
    with pytest.raises(Failed) as e:
        loop(Model(), [], deadline=time.monotonic() - 1).run("x")
    assert e.value.stopped == "timeout"
    hang.set()
    turns = Model(say(use("call", tool="send", inputs="{}")))
    lp = loop(turns, [], changes=True)
    with pytest.raises(IndexError):                    # the fake model has no more to say
        lp.run("x")
    assert lp.changed                                  # so that no other way does it a second time
