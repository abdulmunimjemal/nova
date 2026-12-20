"""OpenRouter: reasoning learned per model, latency routing, prompt caching for anthropic/*. Anthropic: the
least thinking each model family accepts (decide.quiet_thinking). No network, no keys."""
import json
from types import SimpleNamespace

import pytest

from novakit.brain.decide import decide
from novakit.brain import providers
from novakit.brain.providers import chat_completions, keys, responses
from novakit.brain.providers.http import ProviderError
from novakit.brain import brain as nova_brain  # noqa: E402

MANDATORY = ProviderError('HTTP 400 from openrouter.ai: Reasoning is mandatory for this endpoint and cannot be '
                          'disabled. (400)', 400)


def req(**kw):
    r = {"system": "You are Nova.", "messages": [{"role": "user", "content": [{"type": "text", "text": "hi"}]}],
         "tools": [], "max_tokens": 50, "tool_choice": None, "effort": None, "temperature": None}
    r.update(kw)
    return r


def scripted_sse(monkeypatch, script, seen):
    """Each request takes the next item of `script`: an exception to raise, or a list of events."""
    def sse(url, **kw):
        seen.append(kw["payload"])
        step = script.pop(0)
        if isinstance(step, Exception):
            raise step
        yield from step
    monkeypatch.setattr(chat_completions, "sse_json", sse)
    monkeypatch.setattr(responses, "sse_json", sse)


OK_EVENTS = [{"choices": [{"delta": {"content": "Hello."}, "finish_reason": "stop"}]}]


# ------------------------------------------------------------------ OpenRouter reasoning
def test_mandatory_reasoning_is_retried_at_minimal_and_remembered(monkeypatch):
    seen = []
    scripted_sse(monkeypatch, [MANDATORY, OK_EVENTS, OK_EVENTS], seen)
    a = chat_completions.ChatCompletions("openrouter", "https://openrouter.ai/api/v1", "k")
    events = list(a.stream("anthropic/claude-sonnet-5.5", req()))
    assert ("text", "Hello.") in events
    assert seen[0]["reasoning"] == {"enabled": False} and seen[1]["reasoning"] == {"effort": "minimal"}
    assert json.loads(chat_completions.REASONING_MEMO.read_text()) == {"anthropic/claude-sonnet-5.5": "minimal"}
    list(a.stream("anthropic/claude-sonnet-5.5", req()))          # later calls go right the first time
    assert len(seen) == 3 and seen[2]["reasoning"] == {"effort": "minimal"}


def test_a_refused_effort_falls_back_to_no_reasoning_field(monkeypatch):
    seen = []
    effort_refused = ProviderError("HTTP 400 from openrouter.ai: reasoning.effort minimal is not supported", 400)
    scripted_sse(monkeypatch, [MANDATORY, effort_refused, OK_EVENTS], seen)
    a = chat_completions.ChatCompletions("openrouter", "https://openrouter.ai/api/v1", "k")
    list(a.stream("google/gemini-3.6-flash", req()))
    assert "reasoning" not in seen[2] and chat_completions.learned_reasoning("google/gemini-3.6-flash") == "omit"


def test_other_errors_are_not_retried(monkeypatch):
    seen = []
    scripted_sse(monkeypatch, [ProviderError("HTTP 400 from openrouter.ai: bad tool schema", 400)], seen)
    a = chat_completions.ChatCompletions("openrouter", "https://openrouter.ai/api/v1", "k")
    with pytest.raises(ProviderError):
        list(a.stream("x/y", req()))
    assert len(seen) == 1 and chat_completions.learned_reasoning("x/y") is None


def test_reasoning_override_setting_per_model_and_for_all():
    a = chat_completions.ChatCompletions("openrouter", "https://openrouter.ai/api/v1", "k",
                                         reasoning="anthropic/claude-opus-5.5=low, x/y=omit")
    assert a.payload("anthropic/claude-opus-5.5", req())["reasoning"] == {"effort": "low"}
    assert "reasoning" not in a.payload("x/y", req())
    assert a.payload("other/model", req())["reasoning"] == {"enabled": False}
    b = chat_completions.ChatCompletions("openrouter", "https://openrouter.ai/api/v1", "k", reasoning="minimal")
    assert b.payload("any/model", req())["reasoning"] == {"effort": "minimal"}


# ------------------------------------------------------------------ routing and caching
def test_latency_routing_is_the_default_and_a_setting(monkeypatch):
    monkeypatch.setattr(keys, "api_key", lambda v: "sk-or-test")
    c = providers.get_client("openrouter", "x/y")
    assert c.adapter.payload("x/y", req())["provider"] == {"sort": "latency"}
    assert "provider" not in c.adapter.payload("anthropic/claude-haiku-5.5", req())   # sticky: the cache hits
    _, c1 = providers.client_for_settings({"provider": {"name": "openrouter", "model": "x/y", "sort": "latency"}})
    assert c1.adapter.payload("anthropic/claude-haiku-5.5", req())["provider"] == {"sort": "latency"}
    _, c2 = providers.client_for_settings({"provider": {"name": "openrouter", "model": "x/y", "sort": "default"}})
    assert "provider" not in c2.adapter.payload("x/y", req())
    _, c3 = providers.client_for_settings({"provider": {"name": "openrouter", "model": "x/y", "sort": "price"}})
    assert c3.adapter.payload("x/y", req())["provider"] == {"sort": "price"}
    d = chat_completions.ChatCompletions("openai-compatible", "https://api.example.com", "k")
    assert "provider" not in d.payload("some-model", req())


def test_settings_validate_sort_and_reasoning():
    from novakit import settings as S
    assert S._validate("provider.sort", "Fastest") == ("latency", None)
    assert S._validate("provider.sort", "default") == ("default", None)
    assert S._validate("provider.sort", "random")[0] is None
    assert S._validate("provider.reasoning", "anthropic/claude-opus-5.5=minimal,x/y=off") == \
        ("anthropic/claude-opus-5.5=minimal, x/y=off", None)
    assert S._validate("provider.reasoning", "auto") == ("", None)
    assert S._validate("provider.reasoning", "x/y=loud")[0] is None
    assert S.DEFAULTS["provider"]["sort"] == "auto" and S.DEFAULTS["provider"]["reasoning"] == ""


def test_anthropic_models_get_cache_breakpoints_on_system_and_the_whole_request():
    a = chat_completions.ChatCompletions("openrouter", "https://openrouter.ai/api/v1", "k")
    p = a.payload("anthropic/claude-haiku-5.5", req())
    msgs = p["messages"]
    assert msgs[0]["content"][0]["cache_control"] == {"type": "ephemeral", "ttl": "1h"}
    assert p["cache_control"] == {"type": "ephemeral"} and "cache_control" not in json.dumps(msgs[1:])
    plain = a.payload("google/gemini-3.1-flash-lite", req())["messages"]
    assert plain[0]["content"] == "You are Nova." and "cache_control" not in json.dumps(plain)


def test_cached_tokens_reach_the_usage_like_the_sdk(monkeypatch):
    seen = []
    usage = {"prompt_tokens": 10300, "completion_tokens": 7,
             "prompt_tokens_details": {"cached_tokens": 10264, "cache_write_tokens": 0}}
    scripted_sse(monkeypatch, [OK_EVENTS + [{"choices": [], "usage": usage}]], seen)
    monkeypatch.setattr(keys, "api_key", lambda v: "sk-or-test")
    c = providers.get_client("openrouter", "anthropic/claude-haiku-5.5")
    with c.messages.stream(model="m", max_tokens=20, messages=[{"role": "user", "content": "hi"}]) as st:
        m = st.get_final_message()
    assert (m.usage.input_tokens, m.usage.cache_read_input_tokens, m.usage.output_tokens) == (36, 10264, 7)


# ------------------------------------------------------------------ Anthropic thinking per model
def test_quiet_thinking_per_family():
    assert decide.quiet_thinking("claude-haiku-5-5") == {"thinking": {"type": "disabled"}}
    assert decide.quiet_thinking("claude-sonnet-5-5") == {"thinking": {"type": "between_tools"}}
    assert decide.quiet_thinking("claude-opus-5-5") == {"output_config": {"effort": "low"}}
    assert decide.quiet_thinking("claude-sonnet-4-6") == {"thinking": {"type": "disabled"}}


def test_decider_corrects_thinking_from_the_refusal(monkeypatch):
    monkeypatch.setattr(decide, "_quiet_learned", {})
    sent = []
    good = SimpleNamespace(content=[SimpleNamespace(text='{"answers":[{"name":"step_done","type":"predicate",'
                                                         '"probability":0.8}]}')])

    class Messages:
        def create(self, **kw):
            sent.append(kw)
            if kw.get("thinking") == {"type": "disabled"}:
                raise RuntimeError('400 To turn thinking off on this model, send "thinking": {"type": '
                                   '"between_tools"} instead of {"type": "disabled"}.')
            return good
    d = decide.FastDecider(lambda: SimpleNamespace(messages=Messages()), lambda: "claude-sonnet-9-0")
    monkeypatch.setattr(decide, "quiet_thinking", lambda m: {"thinking": {"type": "disabled"}})
    assert d.decide([decide.step_done()])[0].probability == 0.8
    assert sent[-1]["thinking"] == {"type": "between_tools"}


# ------------------------------------------------------------------ the fast model, warm-up, voice settings
def test_a_named_model_is_honoured_and_placeholders_are_mapped(monkeypatch):
    seen = []
    scripted_sse(monkeypatch, [OK_EVENTS] * 5, seen)
    monkeypatch.setattr(keys, "api_key", lambda v: "sk-or-test")
    c = providers.get_client("openrouter", model="deepseek/deepseek-v4.1-flash", background_model="small/model")
    for m in ("google/gemini-3.1-flash-lite", "claude-haiku-5-5", ""):
        c.messages.create(model=m, max_tokens=5, messages=[{"role": "user", "content": "hi"}])
    for m in ("claude-haiku-5-5", "anthropic/claude-opus-5.5"):         # the usual model, then the smart one
        with c.beta.messages.stream(model=m, max_tokens=5, messages=[{"role": "user", "content": "hi"}]) as st:
            st.get_final_message()
    assert [p["model"] for p in seen] == ["google/gemini-3.1-flash-lite", "small/model", "small/model",
                                          "deepseek/deepseek-v4.1-flash", "anthropic/claude-opus-5.5"]


def test_the_decider_sends_the_fast_model_on_openrouter(monkeypatch):
    from novakit.hands import screen_run
    seen = []
    answer = {"choices": [{"delta": {"content": '{"answers":[{"name":"for_us","type":"predicate","probability":0.9}]}'},
                           "finish_reason": "stop"}]}
    scripted_sse(monkeypatch, [[answer], [answer]], seen)
    monkeypatch.setattr(keys, "api_key", lambda v: "sk-or-test")
    client = providers.get_client("openrouter", model="deepseek/deepseek-v4.1-flash")
    fast = {"model": "claude-haiku-5-5"}
    b = SimpleNamespace(keys=SimpleNamespace(vendor="openrouter"), _cfg=lambda name: fast)
    model = lambda: screen_run.ScreenRunMixin.fast_model_id(b)      # noqa: E731
    d = decide.FastDecider(lambda: client, model, vendor_fn=lambda: "openrouter")
    assert d.decide([decide.for_us()], text="open mail")[0].probability == 0.9
    fast["model"] = "google/gemini-3.1-flash-lite"
    d.decide([decide.for_us()], text="open mail")
    assert [p["model"] for p in seen] == ["anthropic/claude-haiku-5.5", "google/gemini-3.1-flash-lite"]


def test_cache_warm_up_only_where_it_pays(monkeypatch):
    monkeypatch.setattr(keys, "api_key", lambda v: "sk-test")
    assert providers.cache_warmable("anthropic", None)
    assert providers.cache_warmable("openrouter", providers.get_client("openrouter", "anthropic/claude-haiku-5.5"))
    assert not providers.cache_warmable("openrouter", providers.get_client("openrouter", "google/gemini-3.1-flash-lite"))
    assert not providers.cache_warmable("openai", providers.get_client("openai", "gpt-6-luna"))


def test_warm_primes_claude_on_openrouter(monkeypatch):
    seen = []
    scripted_sse(monkeypatch, [OK_EVENTS], seen)
    monkeypatch.setattr(keys, "api_key", lambda v: "sk-or-test")
    client = providers.get_client("openrouter", "anthropic/claude-haiku-5.5")
    b = nova_brain.Brain.__new__(nova_brain.Brain)
    b.keys = SimpleNamespace(vendor="openrouter", client=client)
    b.request_kwargs = lambda: dict(model="claude-haiku-5-5", max_tokens=4096, system="You are Nova.", messages=[])
    b.warm()
    assert len(seen) == 1 and seen[0]["messages"][0]["content"][0]["cache_control"]["ttl"] == "1h"
    b.keys = SimpleNamespace(vendor="openrouter", client=providers.get_client("openrouter", "x/y"))
    b.warm()
    assert len(seen) == 1


def test_sort_and_reasoning_can_be_set_by_voice(tmp_path):
    from novakit import settings as S
    st = S.Settings(tmp_path / "settings.json")
    out = S.run_settings_tool("update_settings", {"changes": [
        {"key": "provider.sort", "value": "throughput"},
        {"key": "provider.reasoning", "value": "anthropic/claude-opus-5.5=low"}]}, st)
    assert "error" not in out.lower() and "cannot" not in out.lower()
    p = st.get()["provider"]
    assert p["sort"] == "throughput" and p["reasoning"] == "anthropic/claude-opus-5.5=low"
    assert providers.settings_block(st.get())["sort"] == "throughput"


def test_marks_for_the_cache_go_only_to_a_provider_that_knows_them():
    req = {"system": "s", "max_tokens": 5, "tools": [], "messages": [{"role": "user", "content": [
        {"type": "text", "text": "a", "cache_control": {"type": "ephemeral"}}, {"type": "text", "text": "b"}]}]}

    def sent(vendor, model):
        return chat_completions.ChatCompletions(vendor, "https://example.com", "k").payload(model, req)["messages"][-1]["content"]
    assert sent("openrouter", "anthropic/claude-haiku-5.5")[0]["cache_control"] == {"type": "ephemeral"}
    assert sent("openrouter", "google/gemini-3.1-flash-lite") == sent("openai-compatible", "some-model") == "a\nb"
