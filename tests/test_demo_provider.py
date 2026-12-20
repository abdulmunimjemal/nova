"""The Demo model (Freefall providers/fake.py, "Just looking? Use the Demo model" in
OnboardingAgentStep.swift): no key, no network, scripted text in the SDK shapes the brain reads,
never a tool call. No network and no real input anywhere in these tests."""
import json
import socket
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from novakit.brain import providers  # noqa: E402
from novakit.brain.providers import demo, keys, wire  # noqa: E402
from novakit.core import paths  # noqa: E402


@pytest.fixture(autouse=True)
def no_keys_no_network(monkeypatch, tmp_path):
    """No key anywhere, and any socket use fails the test: the Demo model must never touch the network."""
    monkeypatch.setenv("NOVA_NO_KEYCHAIN", "1")
    monkeypatch.setattr(paths, "KEY_DIR", tmp_path / "keys")
    monkeypatch.setattr(keys, "ENV_DIR", tmp_path / "envs")
    for envs in keys.KEY_ENVS.values():
        for e in envs:
            monkeypatch.delenv(e, raising=False)
    keys.forget_cache()

    def no_net(*a, **k):
        raise AssertionError("the Demo model opened a network connection")
    monkeypatch.setattr(socket.socket, "connect", no_net)
    monkeypatch.setattr(socket, "create_connection", no_net)
    yield
    keys.forget_cache()


TOOLS = [{"name": "act", "description": "Click and type", "input_schema": {"type": "object", "properties": {}}},
         {"name": "see", "description": "Look", "input_schema": {"type": "object", "properties": {}}}]


def brain_request(text="open Safari and search for flights", history=()):
    return dict(model="any-model", max_tokens=4096, tools=TOOLS, thinking={"type": "adaptive"},
                output_config={"effort": "low"}, betas=["x"],
                system=[{"type": "text", "text": "You are Nova.", "cache_control": {"type": "ephemeral"}}],
                messages=[*history, {"role": "user", "content": [{"type": "text", "text": text}]}])


def drain(client, **kw):
    with client.beta.messages.stream(**kw) as st:
        events = list(st)
        return events, st.get_final_message()


# ------------------------------------------------------------------ the client
def test_demo_client_needs_no_key_and_is_the_scripted_client():
    c = providers.get_client("demo")
    assert isinstance(c, demo.DemoClient) and isinstance(c, wire.CompatClient)
    assert providers.missing_key("demo") is None
    assert providers.is_scripted("demo") and providers.is_scripted("Demo model") and not providers.is_scripted("openai")
    assert providers.display_name("demo") == "the Demo model"
    assert providers.DEFAULT_MODELS["demo"] == "demo" and "demo" in providers.NO_KEY and providers.VENDORS["demo"] == "demo"


def test_stream_gives_text_in_the_shapes_the_brain_reads_and_never_a_tool_call():
    events, msg = drain(providers.get_client("demo"), **brain_request())
    kinds = [e.type for e in events]
    assert kinds[0] == "content_block_start" and kinds[-1] == "message_stop"
    assert events[0].content_block.type == "text"
    deltas = [e for e in events if e.type == "content_block_delta"]
    assert len(deltas) > 3 and all(d.delta.type == "text_delta" for d in deltas)
    assert all(len(d.delta.text) <= demo.CHUNK for d in deltas)        # streamed in small chunks like a model
    text = "".join(d.delta.text for d in deltas)
    assert "Demo model" in text and "never click or type" in text
    assert 'You said: "open Safari and search for flights"' in text
    assert all(getattr(e, "content_block", None) is None or e.content_block.type == "text" for e in events)
    assert msg.stop_reason == "end_turn" and msg.model == "demo"
    assert [b.type for b in msg.content] == ["text"] and msg.content[0].text == text
    assert msg.usage.output_tokens > 0


def test_later_turns_get_the_short_reply_and_noise_is_not_echoed():
    history = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": [{"type": "text", "text": "Hello."}]}]
    _, msg = drain(providers.get_client("demo"), **brain_request("what time is it", history))
    assert msg.content[0].text.startswith("Demo model here.") and '"what time is it"' in msg.content[0].text
    _, msg = drain(providers.get_client("demo"), **brain_request("[notice] the screen changed"))
    assert "You said" not in msg.content[0].text
    _, msg = drain(providers.get_client("demo"), **brain_request("x" * 500))
    assert "You said" not in msg.content[0].text


def test_the_brain_stream_loop_reads_it():
    """The same loop shape nova.py Brain._stream runs: content_block_stop with a tool_use never comes."""
    events, _ = drain(providers.get_client("demo"), **brain_request())
    for ev in events:
        if ev.type == "content_block_start":
            assert ev.content_block.type != "tool_use"
        if ev.type == "content_block_delta":
            assert ev.delta.type != "input_json_delta"


def test_create_works_for_compaction_reflection_and_checks():
    c = providers.get_client("demo")
    for messages in (c.messages, c.beta.messages):
        r = messages.create(model="m", max_tokens=3000, system="Summarise.",
                            messages=[{"role": "user", "content": "a long transcript"}], tools=TOOLS)
        assert r.stop_reason == "end_turn"
        assert [b.type for b in r.content] == ["text"] and r.content[0].text == demo.BACKGROUND_REPLY
    # Structured requests (reflection, proactive checks) get a refusal: callers treat it as nothing to do.
    r = c.messages.create(model="m", max_tokens=100, system="Reflect.", messages=[{"role": "user", "content": "x"}],
                          output_config={"effort": "low", "format": {"type": "json_schema", "schema": {}}})
    assert r.stop_reason == "refusal" and r.content == []
    # create(stream=True) is a stream too.
    with c.messages.create(stream=True, model="m", max_tokens=10, messages=[{"role": "user", "content": "x"}]) as st:
        assert st.get_final_message().content[0].text == demo.BACKGROUND_REPLY


def test_the_adapter_never_yields_a_tool_event():
    a = providers.adapter_for("demo")
    evs = list(a.stream("demo", wire.normalize(brain_request())))
    assert {e[0] for e in evs} <= {"text", "usage", "stop"} and evs[-1] == ("stop", "end_turn")
    evs = list(a.events(brain_request(), background=False))
    assert {e[0] for e in evs} <= {"text", "usage", "stop"}


# ------------------------------------------------------------------ settings and KeyRing
def test_client_for_settings_gives_the_demo_client_with_no_key_and_no_model():
    name, c = providers.client_for_settings({"provider": {"name": "demo"}})
    assert name == "demo" and isinstance(c, demo.DemoClient)
    name, c = providers.client_for_settings({"provider": {"name": "Demo model", "model": "whatever",
                                                          "base_url": "http://10.0.0.1/v1"}})
    assert name == "demo" and isinstance(c, demo.DemoClient)        # model and base_url do not apply


class FakeSettings:
    def __init__(self, d):
        self.d = d

    def get(self):
        return json.loads(json.dumps(self.d))


def test_keyring_builds_the_demo_client():
    from novakit.brain.keyring import KeyRing
    kr = KeyRing(None, settings=FakeSettings({"provider": {"name": "demo"}, "keys": {"keychain": False}}))
    assert kr.vendor == "demo" and kr.label == "demo" and isinstance(kr.client, demo.DemoClient)
    _, msg = drain(kr.client, **brain_request())
    assert msg.content[0].type == "text"


def test_settings_accept_demo(tmp_path):
    from novakit.settings import Settings
    s = Settings(tmp_path / "settings.json")
    out = s.update({"provider.name": "demo"})
    assert out.startswith("Changed"), out
    assert s.get()["provider"]["name"] == "demo"
    s.update({"provider.name": "anthropic"})
    assert s.update({"provider.name": "Demo model"}).startswith("Changed")
    assert s.get()["provider"]["name"] == "demo"


def test_saving_a_key_on_demo_moves_to_that_provider_only_from_demo():
    assert providers.provider_after_saving_key("demo", "openrouter") == "openrouter"
    assert providers.provider_after_saving_key("demo", "Open Router") == "openrouter"
    assert providers.provider_after_saving_key("openai", "openrouter") is None     # the user's own choice stays
    assert providers.provider_after_saving_key("demo", "openai-compatible") is None           # no key to save there
    assert providers.provider_after_saving_key("demo", "skynet") is None
