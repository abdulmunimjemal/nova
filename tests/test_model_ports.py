"""The model boundary's conformance suite: every adapter turns the same reply into the same ModelEvents, the same
failures into the same ModelError kinds, and says what its models take. Each adapter runs on a fake of what it wraps
(the SDK's client, or a provider adapter behind the compatibility client): nothing goes over the network."""
import json
import threading
from types import SimpleNamespace

import pytest

from novakit.brain.providers import wire
from novakit.brain.providers.http import ProviderError
from novakit.model import AnthropicPort, CompatPort, ModelError, port_for

# One script per reply: ("text", piece) | ("tool", id, name, input) | ("search", id, query) | ("stop", reason)
REPLIES = {
    "words": [("text", "Hello "), ("text", "there."), ("stop", "end_turn")],
    "a call": [("text", "On it."), ("tool", "tu_1", "act", {"steps": [{"do": "click", "id": "e3"}]}), ("stop", "tool_use")],
    "a search": [("search", "srch_1", "weather in Lisbon"), ("text", "Sunny."), ("stop", "end_turn")],
    "a refusal": [("text", "I can't help with that."), ("stop", "refusal")],
}
FAILURES = [((401, "invalid x-api-key"), "auth"), ((402, "out of credit"), "quota"), ((429, "slow down"), "rate"),
            ((429, "insufficient_quota: you exceeded your quota"), "quota"), ((400, "bad tool schema"), "bad_request"),
            ((500, "overloaded"), "server"), ((None, "no answer"), "network")]


# ------------------------------------------------------------------ fakes of what each adapter wraps
def ev(**k):
    return SimpleNamespace(**k)


class FakeSDKStream:
    """The SDK's stream for a script: the events the SDK sends, then its final message."""

    def __init__(self, script, fail=None):
        self.script, self.fail, self.content, self.stop = script, fail, [], None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        if self.fail:
            raise sdk_error(*self.fail)
        for step in self.script:
            i = len(self.content)
            if step[0] == "text":
                if not self.content or self.content[-1].type != "text":
                    self.content.append(wire.text_block(""))
                    i = len(self.content) - 1
                    yield ev(type="content_block_start", index=i, content_block=wire.text_block(""))
                i = len(self.content) - 1
                self.content[i]["text"] += step[1]
                yield ev(type="content_block_delta", index=i, delta=ev(type="text_delta", text=step[1]))
            elif step[0] == "tool":
                b = wire.tool_block(step[1], step[2], step[3])
                self.content.append(b)
                yield ev(type="content_block_start", index=i, content_block=wire.tool_block(step[1], step[2], {}))
                yield ev(type="content_block_delta", index=i, delta=ev(type="input_json_delta",
                                                                       partial_json=json.dumps(step[3])))
                yield ev(type="content_block_stop", index=i, content_block=b)
            elif step[0] == "search":
                yield ev(type="content_block_start", index=i, content_block=wire.Block(
                    type="server_tool_use", id=step[1], name="web_search", input={"query": step[2]}))
            elif step[0] == "stop":
                self.stop = step[1]

    def get_final_message(self):
        return SimpleNamespace(content=self.content, stop_reason=self.stop,
                               usage=SimpleNamespace(input_tokens=12, output_tokens=5))


def sdk_error(status, message):
    import anthropic
    import httpx2
    if status is None:
        return anthropic.APIConnectionError(message=message, request=httpx2.Request("POST", "https://api.invalid/"))
    cls = {401: anthropic.AuthenticationError, 429: anthropic.RateLimitError, 400: anthropic.BadRequestError,
           500: anthropic.InternalServerError}.get(status, anthropic.APIStatusError)
    return cls(message, response=wire._http_response(status, message), body=None)


class FakeSDKClient:
    def __init__(self, script, fail=None):
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=lambda **kw: FakeSDKStream(script, fail)))


class FakeProviderAdapter:
    """A provider adapter (as in novakit/brain/providers) for a script: Nova's internal events."""

    def __init__(self, script, fail=None):
        self.script, self.fail = script, fail

    def stream(self, model, req):
        if self.fail:
            raise ProviderError(self.fail[1], self.fail[0])
        for step in self.script:
            yield step
        yield ("usage", 12, 5)


def anthropic_port(script, fail=None):
    return AnthropicPort(FakeSDKClient(script, fail))


def compat_port(script, fail=None):
    return CompatPort(wire.CompatClient(FakeProviderAdapter(script, fail), lambda m: "some/model", "openrouter"))


ADAPTERS = {"anthropic": anthropic_port, "compat": compat_port}


def events(port):
    return list(port.stream({"model": "m", "messages": [{"role": "user", "content": "hi"}], "max_tokens": 50}))


# ------------------------------------------------------------------ the suite, run on every adapter
@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("reply", REPLIES)
def test_the_reply_comes_through_as_the_same_events(adapter, reply):
    got = events(ADAPTERS[adapter](REPLIES[reply]))
    text = "".join(e.text for e in got if e.kind == "text")
    assert text == "".join(s[1] for s in REPLIES[reply] if s[0] == "text")
    calls = [(e.id, e.name, e.input) for e in got if e.kind == "tool"]
    assert calls == [s[1:] for s in REPLIES[reply] if s[0] == "tool"]
    assert [e.kind for e in got].count("search") == sum(s[0] == "search" for s in REPLIES[reply])
    stop = got[-1]
    assert stop.kind == "stop" and stop.text == next(s[1] for s in REPLIES[reply] if s[0] == "stop")
    assert stop.message.usage.input_tokens == 12 and stop.message.usage.output_tokens == 5
    assert [b.type for b in stop.message.content] == (["text"] if text else []) + ["tool_use"] * len(calls)


@pytest.mark.parametrize("adapter", ADAPTERS)
def test_a_call_starts_streams_its_input_and_completes_in_that_order(adapter):
    got = [e for e in events(ADAPTERS[adapter](REPLIES["a call"])) if e.kind.startswith("tool")]
    assert [e.kind for e in got] == ["tool_start", "tool_delta", "tool"]
    assert got[0].name == got[2].name == "act" and got[0].index == got[1].index == got[2].index
    assert json.loads(got[1].text) == got[2].input and got[2].block.id == "tu_1"


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("failure, kind", FAILURES)
def test_each_failure_becomes_the_same_kind_of_error(adapter, failure, kind):
    with pytest.raises(ModelError) as got:
        events(ADAPTERS[adapter](REPLIES["words"], failure))
    status = failure[0]
    assert got.value.kind == kind and got.value.cause is not None
    assert got.value.status == (400 if status == 402 and adapter == "compat" else status)  # credit: a 400 there


@pytest.mark.parametrize("adapter", ADAPTERS)
def test_a_cancelled_reply_stops_at_once(adapter):
    cancel = threading.Event()
    port = ADAPTERS[adapter](REPLIES["words"])
    got = []
    for e in port.stream({"model": "m", "messages": [], "max_tokens": 5}, cancel):
        got.append(e)
        cancel.set()
    assert len(got) == 1


def test_only_the_default_provider_takes_its_own_request_fields():
    a = anthropic_port([])
    assert a.caps("claude-haiku-5-5").thinking_off and not a.caps("claude-haiku-5-5").fast_mode
    assert a.caps("claude-opus-5-5").fast_mode and a.caps("claude-opus-5-5").thinking_updates
    unknown = a.caps("claude-some-new-model")
    assert not (unknown.thinking_off or unknown.thinking_updates or unknown.fallbacks or unknown.fast_mode)
    c = compat_port([]).caps("claude-opus-5-5")                 # a gateway serving the same id gets none of them
    assert not (c.thinking_off or c.thinking_updates or c.fallbacks or c.fast_mode) and c.web_search


def test_the_key_ring_picks_the_port():
    compat = wire.CompatClient(FakeProviderAdapter([]), lambda m: "x", "gemini")
    assert isinstance(port_for(SimpleNamespace(client=object(), vendor="anthropic")), AnthropicPort)
    assert isinstance(port_for(SimpleNamespace(client=compat, vendor="gemini")), CompatPort)
    assert isinstance(port_for(None), AnthropicPort)            # no keys yet: the default provider's rules
