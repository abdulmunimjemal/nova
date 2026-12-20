"""Swappable model providers: internal format, adapters, error mapping, KeyRing, keys, key check,
catalog and the ChatGPT sign-in adapter. No network: every wire is faked."""
import json
import queue
import threading
from types import SimpleNamespace

import anthropic
import pytest


from novakit.brain import providers
from novakit.brain.providers import catalog, chat_completions, gemini, keycheck, keys, responses, wire
from novakit.brain.providers.http import ProviderError
from novakit.core import paths  # noqa: E402
from novakit.brain import brain as nova_brain  # noqa: E402


@pytest.fixture(autouse=True)
def no_keychain(monkeypatch, tmp_path):
    monkeypatch.setenv("NOVA_NO_KEYCHAIN", "1")
    monkeypatch.setattr(paths, "KEY_DIR", tmp_path / "keys")
    monkeypatch.setattr(keys, "ENV_DIR", tmp_path / "envs")
    for envs in keys.KEY_ENVS.values():
        for e in envs:
            monkeypatch.delenv(e, raising=False)
    keys.forget_cache()
    yield
    keys.forget_cache()


TOOLS = [{"name": "see", "description": "Look", "strict": True, "eager_input_streaming": True,
          "input_schema": {"type": "object", "properties": {"q": {"type": "string"}}}}]


def sample_request():
    return dict(
        model="claude-opus-5-5", max_tokens=4096,
        system=[{"type": "text", "text": "You are Nova.", "cache_control": {"type": "ephemeral"}}],
        tools=TOOLS, output_config={"effort": "low"}, thinking={"type": "adaptive"}, betas=["x"],
        messages=[
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": [
                SimpleNamespace(type="thinking", thinking="hmm", signature="s"),
                SimpleNamespace(type="text", text="Looking."),
                SimpleNamespace(type="tool_use", id="toolu_1", name="see", input={"q": "x"})]},
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "toolu_1", "content": [
                    {"type": "text", "text": "a screen"},
                    {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": "QUJD"}}]}]},
        ])


# ------------------------------------------------------------------ internal format
def test_normalize_keeps_one_internal_shape():
    r = wire.normalize(sample_request())
    assert r["system"] == "You are Nova."
    assert r["tools"] == [{"name": "see", "description": "Look", "input_schema": TOOLS[0]["input_schema"]}]
    asst = r["messages"][1]["content"]
    assert [b["type"] for b in asst] == ["text", "tool_use"]          # thinking dropped
    res = r["messages"][2]["content"][0]
    assert res["type"] == "tool_result" and res["content"][1] == {"type": "image", "mime": "image/jpeg", "data": "QUJD"}
    assert r["effort"] == "low"


def test_block_is_dict_and_object():
    b = wire.tool_block("t1", "see", {"q": 1})
    assert b.type == "tool_use" and b.input == {"q": 1} and json.loads(json.dumps(b))["name"] == "see"
    assert getattr(b, "toolset_name", None) is None


# ------------------------------------------------------------------ Chat Completions
def test_chat_payload_and_vendor_extras():
    req = wire.normalize(sample_request())
    a = chat_completions.ChatCompletions("openrouter", "https://openrouter.ai/api/v1", "k")
    p = a.payload("google/gemini-3.1-flash-lite", req)
    assert p["messages"][0] == {"role": "system", "content": "You are Nova."}
    assert p["messages"][2]["tool_calls"][0]["function"]["name"] == "see"
    assert p["messages"][3] == {"role": "tool", "tool_call_id": "toolu_1", "content": "a screen"}
    assert p["messages"][4]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert p["reasoning"] == {"enabled": False} and p["usage"] == {"include": True}
    assert p["tools"][0]["function"]["parameters"]["type"] == "object"
    assert a.headers()["x-title"] == "Nova"
    o = providers.get_client("openai-compatible", "qwen", "http://localhost:11434/v1").adapter
    assert o.payload("qwen", req)["reasoning_effort"] == "none" and "reasoning" not in o.payload("qwen", req)


def test_a_parameter_a_server_refuses_is_put_right_and_remembered(monkeypatch):
    sent, refuse = [], [("Unsupported parameter: 'max_tokens'. Use 'max_completion_tokens' instead.", lambda p: "max_tokens" in p),
                        ("reasoning_effort does not support 'none'", lambda p: p.get("reasoning_effort") == "none"),
                        ("Unknown field: stream_options", lambda p: "stream_options" in p)]

    def sse(url, **kw):
        p = kw["payload"]
        sent.append(p)
        for said, wrong in refuse:
            if wrong(p):
                raise wire.ProviderError(f"HTTP 400: {said}", 400)
        yield {"choices": [{"delta": {"content": "Hi."}, "finish_reason": "stop"}]}
    monkeypatch.setattr(chat_completions, "sse_json", sse)
    a = chat_completions.ChatCompletions("openai-compatible", "http://localhost:1/v1", None, reasoning_effort="none")
    req = wire.normalize(sample_request())
    assert ("text", "Hi.") in list(a.stream("m", req))
    assert sent[-1]["max_completion_tokens"] == req["max_tokens"] and sent[-1]["reasoning_effort"] == "low"
    n = len(sent)
    list(a.stream("m", req))
    assert len(sent) == n + 1                                          # known from now on
    refuse[:] = [("the model is overloaded", lambda p: True)]
    with pytest.raises(wire.ProviderError):
        list(a.stream("m", req))
    assert len(sent) == n + 2                                          # nothing named: not asked again
    refuse[:] = [("reasoning_effort is unknown", lambda p: "reasoning_effort" in p)]
    list(a.stream("other", req))
    assert "reasoning_effort" not in sent[-1]                          # refused in every form: left out


def fake_sse(monkeypatch, module, events, seen=None):
    def sse(url, **kw):
        if seen is not None:
            seen.append((url, kw))
        for e in events:
            if isinstance(e, Exception):
                raise e
            yield e
    monkeypatch.setattr(module, "sse_json", sse)


def test_chat_stream_becomes_sdk_events(monkeypatch):
    fake_sse(monkeypatch, chat_completions, [
        {"choices": [{"delta": {"content": "Sure, "}}]},
        {"choices": [{"delta": {"content": "looking."}}]},
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_1", "function": {"name": "see", "arguments": "{\"q\""}}]}}]},
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": ": \"x\"}"}}]}, "finish_reason": "tool_calls"}]},
        {"choices": [], "usage": {"prompt_tokens": 12, "completion_tokens": 5}},
    ])
    monkeypatch.setattr(keys, "api_key", lambda v: "sk-or-test")
    c = providers.get_client("openrouter")
    with c.beta.messages.stream(**sample_request()) as st:
        evs = list(st)
        m = st.get_final_message()
    kinds = [e.type for e in evs]
    assert kinds[0] == "content_block_start" and "content_block_delta" in kinds
    stops = [e for e in evs if e.type == "content_block_stop" and e.content_block.type == "tool_use"]
    assert stops and stops[0].content_block.input == {"q": "x"} and stops[0].content_block.id == "call_1"
    starts = [e for e in evs if e.type == "content_block_start" and e.content_block.type == "tool_use"]
    assert starts and evs.index(starts[0]) < evs.index(stops[0])
    assert m.stop_reason == "tool_use" and m.content[0].text == "Sure, looking."
    assert m.usage.input_tokens == 12 and m.usage.output_tokens == 5 and m.usage.cache_read_input_tokens == 0
    assert m.model == "google/gemini-3.1-flash-lite"


def test_background_create_uses_background_model(monkeypatch):
    seen = []
    fake_sse(monkeypatch, chat_completions, [{"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}], seen)
    monkeypatch.setattr(keys, "api_key", lambda v: "sk-or-test")
    c = providers.get_client("openrouter", model="big/model", background_model="small/model")
    m = c.messages.create(model="claude-opus-5-5", max_tokens=50, messages=[{"role": "user", "content": "hi"}])
    assert m.content[0].text == "ok" and m.stop_reason == "end_turn"
    assert seen[0][1]["payload"]["model"] == "small/model"
    with c.beta.messages.stream(model="claude-opus-5-5", max_tokens=50, messages=[{"role": "user", "content": "hi"}]) as st:
        st.get_final_message()
    assert seen[1][1]["payload"]["model"] == "big/model"


# ------------------------------------------------------------------ errors
@pytest.mark.parametrize("status,cls", [(401, anthropic.AuthenticationError), (403, anthropic.PermissionDeniedError),
                                        (429, anthropic.RateLimitError), (500, anthropic.InternalServerError)])
def test_errors_map_to_sdk_classes(monkeypatch, status, cls):
    fake_sse(monkeypatch, chat_completions, [ProviderError(f"HTTP {status} from x: no", status)])
    monkeypatch.setattr(keys, "api_key", lambda v: "sk-or-test")
    c = providers.get_client("openrouter")
    with pytest.raises(cls):
        with c.beta.messages.stream(**sample_request()) as st:
            list(st)


def test_no_answer_is_a_connection_error_and_402_is_an_account_problem(monkeypatch):
    from novakit.brain.keyring import account_problem
    assert isinstance(wire.to_sdk_error(ProviderError("down", None)), anthropic.APIConnectionError)
    assert account_problem(wire.to_sdk_error(ProviderError("HTTP 402: pay", 402)))
    assert account_problem(wire.to_sdk_error(ProviderError("HTTP 401: bad", 401)))


def test_error_text_never_holds_the_key():
    e = ProviderError("HTTP 401: Incorrect key sk-proj-ABCDEFGHIJKLMNOPQRSTUV provided", 401, ("secretvalue123",))
    assert "ABCDEFGHIJ" not in str(e)


def test_missing_key_names_the_fix():
    c = providers.get_client("openrouter")
    with pytest.raises(wire.MissingKey) as ei:
        c.beta.messages.stream(**sample_request())
    msg = str(ei.value)
    assert "No key for OpenRouter" in msg and "nova key openrouter" in msg and "OPENROUTER_API_KEY" in msg
    assert ei.value.spoken and "Claude" not in msg


def test_local_providers_need_no_key_but_compatible_servers_need_a_model():
    assert isinstance(providers.get_client("openai-compatible", "m", "http://localhost:1/v1"), wire.CompatClient)
    with pytest.raises(wire.MissingKey) as ei:
        providers.get_client("openai-compatible", "", "http://localhost:1/v1").messages.create(max_tokens=5, messages=[])
    assert "needs a model" in str(ei.value)


def test_cleartext_base_url_to_another_host_is_refused():
    _, c = providers.client_for_settings({"provider": {"name": "openai-compatible", "model": "m", "base_url": "http://10.0.0.5:11434/v1"}})
    with pytest.raises(wire.MissingKey) as ei:
        c.messages.create(max_tokens=5, messages=[])
    assert "cleartext" in str(ei.value)


# ------------------------------------------------------------------ OpenAI Responses
def test_responses_payload_and_stream(monkeypatch):
    req = wire.normalize(sample_request())
    a = responses.Responses("https://api.openai.com/v1", "sk-test", effort="low")
    p = a.payload("gpt-6-luna", req)
    assert p["instructions"] == "You are Nova." and p["store"] is False and p["reasoning"] == {"effort": "low"}
    kinds = [i.get("type") or i.get("role") for i in p["input"]]
    assert kinds == ["user", "assistant", "function_call", "function_call_output", "user"]
    fake_sse(monkeypatch, responses, [
        {"type": "response.output_text.delta", "delta": "Hi"},
        {"type": "response.output_item.added", "item": {"type": "function_call", "id": "fc1", "call_id": "c1", "name": "see"}},
        {"type": "response.function_call_arguments.delta", "item_id": "fc1", "delta": "{\"q\":1}"},
        {"type": "response.output_item.done", "item": {"type": "function_call", "id": "fc1", "call_id": "c1", "name": "see",
                                                         "arguments": "{\"q\":1}"}},
        {"type": "response.completed", "response": {"usage": {"input_tokens": 3, "output_tokens": 4}}},
    ])
    out = list(a.stream("gpt-6-luna", req))
    assert ("text", "Hi") in out and ("tool", "c1", "see", {"q": 1}) in out and out[-1] == ("stop", "tool_use")


# ------------------------------------------------------------------ Gemini
def test_gemini_payload_signatures_and_retry(monkeypatch):
    calls = []

    def sse(url, *, headers, payload, secrets=()):
        calls.append(json.loads(json.dumps(payload)))
        if len(calls) == 1:
            raise ProviderError("HTTP 400 from x: thinking", 400)
        yield {"candidates": [{"content": {"parts": [
            {"text": "ok "},
            {"functionCall": {"name": "see", "args": {"q": "y"}}, "thoughtSignature": "SIG"}]},
            "finishReason": "STOP"}], "usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 2}}
    monkeypatch.setattr(gemini, "sse_json", sse)
    g = gemini.Gemini("https://generativelanguage.googleapis.com/v1beta", "AIzaTEST")
    req = wire.normalize(sample_request())
    out = list(g.stream("gemini-3.1-flash-lite", req))
    assert calls[0]["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "minimal"}
    assert "thinkingConfig" not in calls[1]["generationConfig"]          # retried once without thinking
    tool = [e for e in out if e[0] == "tool"][0]
    assert tool[2:] == ("see", {"q": "y"}) and out[-1] == ("stop", "tool_use")
    fd = calls[0]["tools"][0]["functionDeclarations"][0]
    assert fd["name"] == "see" and fd["parametersJsonSchema"]["type"] == "object"
    assert calls[0]["systemInstruction"] == {"parts": [{"text": "You are Nova."}]}
    resp = calls[0]["contents"][2]["parts"][0]["functionResponse"]
    assert resp["name"] == "see" and resp["response"] == {"result": "a screen"}
    # The signature goes back with the call on the next turn.
    req2 = dict(req)
    req2["messages"] = req["messages"] + [{"role": "assistant", "content": [
        {"type": "tool_use", "id": tool[1], "name": "see", "input": {"q": "y"}}]}]
    nxt = gemini.to_contents(req2)
    assert nxt[-1]["parts"][0]["thoughtSignature"] == "SIG"


def test_gemini_thinking_defaults():
    assert gemini.default_thinking("gemini-2.5-flash") == {"thinkingBudget": 0}
    assert gemini.default_thinking("gemini-3.8-flash") == {"thinkingLevel": "low"}
    assert gemini.default_thinking("gemini-3.1-pro") is None
    assert gemini.default_thinking("gemini-4-pro") == {"thinkingLevel": "low"}


# ------------------------------------------------------------------ KeyRing
class FakeSettings:
    def __init__(self, d):
        self.d = d

    def get(self):
        return json.loads(json.dumps(self.d))


def test_keyring_default_is_the_original_anthropic_path(tmp_path):
    from novakit.brain.keyring import KeyRing
    paths.KEY_DIR.mkdir(parents=True)
    (paths.KEY_DIR / "2-second").write_text("sk-ant-api03-bbbbbbbbbbbb")
    (paths.KEY_DIR / "1-first").write_text("sk-ant-api03-aaaaaaaaaaaa\n")
    (paths.KEY_DIR / "slack").write_text("xoxb-not-anthropic")
    kr = KeyRing(None, settings=FakeSettings({"provider": {"name": "anthropic"}, "keys": {"keychain": False}}))
    assert kr.vendor == "anthropic"
    assert [n for n, _ in kr.entries] == ["1-first", "2-second"]
    assert all(type(c) is anthropic.Anthropic for _, c in kr.entries)
    assert kr.entries[0][1].api_key == "sk-ant-api03-aaaaaaaaaaaa"
    kr.rotate()
    assert kr.label == "2-second"


def test_keyring_switches_provider_when_the_setting_changes(monkeypatch):
    from novakit.brain.keyring import KeyRing
    monkeypatch.setattr(keys, "api_key", lambda v: "sk-or-test" if v == "openrouter" else None)
    st = FakeSettings({"provider": {"name": "openrouter", "model": "x/y"}, "keys": {"keychain": False}})
    kr = KeyRing(None, settings=st)
    assert kr.vendor == "openrouter" and isinstance(kr.client, wire.CompatClient) and kr.label == "openrouter"
    st.d["provider"] = {"name": "anthropic"}
    c = kr.client
    assert kr.vendor == "anthropic" and not isinstance(c, wire.CompatClient)


def test_keyring_without_any_anthropic_key_names_the_fix(monkeypatch):
    from novakit.brain.keyring import KeyRing

    def boom(*a, **k):
        raise anthropic.AnthropicError("no key")
    monkeypatch.setattr(anthropic, "Anthropic", boom)
    kr = KeyRing(None, settings=FakeSettings({"provider": {"name": "anthropic"}, "keys": {"keychain": False}}))
    with pytest.raises(wire.MissingKey) as ei:
        kr.client.beta.messages.stream(model="m", max_tokens=1, messages=[])
    assert "ANTHROPIC_API_KEY" in str(ei.value)


# ------------------------------------------------------------------ the brain's stream loop on another provider
def test_brain_stream_runs_unchanged_on_another_provider(monkeypatch):
    fake_sse(monkeypatch, chat_completions, [
        {"choices": [{"delta": {"content": "Okay. Checking the screen now."}}]},
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c9", "function": {"name": "see", "arguments": "{}"}}]},
                      "finish_reason": "tool_calls"}]},
    ])
    monkeypatch.setattr(keys, "api_key", lambda v: "sk-or-test")
    client = providers.get_client("openrouter")
    b = nova_brain.Brain.__new__(nova_brain.Brain)
    b.keys = SimpleNamespace(entries=[("openrouter", client)], client=client, label="openrouter", rotate=lambda: None)
    b.request_kwargs = lambda: sample_request()
    b.nova = None
    ran = []
    b.run_tool = lambda name, inp: ran.append(name) or "seen"
    out, result = queue.Queue(), {}
    b._stream(out, result, threading.Event())
    said = []
    while (s := out.get(timeout=2)) is not None:
        said.append(s)
    assert "Okay." in said[0] and result["message"].stop_reason == "tool_use"
    assert result["key"] == "openrouter" and "early" in result and ran == ["see"]


def test_brain_stream_says_the_missing_key_fix():
    c = wire.MissingKeyClient(wire.MissingKey("openai-compatible", "OPENAI_COMPATIBLE_API_KEY", "your server"))
    b = nova_brain.Brain.__new__(nova_brain.Brain)
    b.keys = SimpleNamespace(entries=[("openai-compatible", c)], client=c, label="openai-compatible", rotate=lambda: None)
    b.request_kwargs = lambda: sample_request()
    b.nova = None
    out, result = queue.Queue(), {}
    b._stream(out, result, threading.Event())
    assert out.get(timeout=2).startswith("No key for your server")


# ------------------------------------------------------------------ keys
class FakeRun:
    def __init__(self):
        self.store = {}
        self.calls = []

    def __call__(self, argv, input=None, **kw):
        self.calls.append((list(argv), input))
        if argv[1:2] == ["-i"]:
            parts = input.split('"')
            acct = input.split(" -a ")[1].split()[0]
            self.store[acct] = parts[-2]
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if argv[1] == "find-generic-password":
            acct = argv[argv.index("-a") + 1]
            if acct in self.store:
                return SimpleNamespace(returncode=0, stdout=self.store[acct] + "\n", stderr="")
            return SimpleNamespace(returncode=44, stdout="", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")


def test_keychain_value_never_on_the_command_line(monkeypatch):
    monkeypatch.delenv("NOVA_NO_KEYCHAIN")
    run = FakeRun()
    assert keys.keychain_write("OPENAI_API_KEY", "sk-proj-abcdefghijklmnopqrstuv", run=run)
    argv, stdin = run.calls[0]
    assert all("abcdefghij" not in a for a in argv) and "abcdefghij" in stdin
    assert keys.keychain_read("OPENAI_API_KEY", run=run) == "sk-proj-abcdefghijklmnopqrstuv"
    assert not keys.keychain_write("X", 'bad" value', run=run)          # never a quote in the command


def test_migration_copies_keys_keeps_files_and_skips_other_tokens(monkeypatch, tmp_path):
    monkeypatch.delenv("NOVA_NO_KEYCHAIN")
    d = tmp_path / "k"
    d.mkdir()
    (d / "1-first").write_text("sk-ant-api03-aaaaaaaaaaaa")
    (d / "openrouter").write_text("sk-or-v1-zzzzzzzzzzzz")
    (d / "slack").write_text("xoxb-123")
    run = FakeRun()
    labels = tmp_path / "labels.json"
    moved = keys.migrate_files(run=run, key_dir=d, labels_path=labels)
    assert sorted(moved) == ["1-first", "openrouter"]
    assert run.store["nova-anthropic:1-first"].startswith("sk-ant-") and "OPENROUTER_API_KEY" in run.store
    assert (d / "1-first").exists() and json.loads(labels.read_text()) == {"anthropic": ["1-first"]}
    assert "sk-ant" not in labels.read_text()
    (d / "1-first").unlink()     # the file is gone: the Keychain copy keeps the KeyRing working
    got = keys.anthropic_keys(key_dir=d, run=run, labels_path=labels)
    assert got == [("1-first", "sk-ant-api03-aaaaaaaaaaaa")]


def test_key_lookup_order_and_env_file(monkeypatch):
    keys.ENV_DIR.mkdir(parents=True)
    (keys.ENV_DIR / "google.env").write_text("GOOGLE_API_KEY=AIzaFROMFILE\n")
    assert keys.api_key("gemini") == "AIzaFROMFILE"
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaFROMENV")
    assert keys.api_key("gemini") == "AIzaFROMENV"
    assert keys.key_source("gemini") == "GEMINI_API_KEY"


# ------------------------------------------------------------------ key check
def test_key_check_routes_and_verdicts():
    sent = []
    v = keycheck.check("openrouter", "sk-or-x", send=lambda u, h: sent.append((u, h)) or 200)
    assert v == keycheck.VALID and sent[0][0] == "https://openrouter.ai/api/v1/key"
    assert keycheck.check("anthropic", "k", send=lambda u, h: 401) == keycheck.REFUSED
    assert keycheck.check("gemini", "k", send=lambda u, h: 400) == keycheck.REFUSED
    assert keycheck.check("openai", "k", send=lambda u, h: 429) == keycheck.LIMITED
    assert keycheck.check("openai", "k", send=lambda u, h: None) == keycheck.UNREACHABLE
    assert keycheck.check("openai", "k", "http://10.1.1.1/v1", send=lambda u, h: 200) == keycheck.NOT_VERIFIED
    assert keycheck.check("openai", "k", "https://gw.example/v1", send=lambda u, h: 500) == keycheck.NOT_VERIFIED
    assert keycheck.saves(keycheck.NOT_VERIFIED) and not keycheck.saves(keycheck.REFUSED)


# ------------------------------------------------------------------ catalog
class Resp:
    def __init__(self, status, body):
        self.status_code = status
        self.content = json.dumps(body).encode()


def test_catalog_cache_ttl_and_stale_fallback(tmp_path):
    body = {"data": [
        {"id": "a/vision-tools", "name": "A", "architecture": {"input_modalities": ["text", "image"]},
         "supported_parameters": ["tools"], "context_length": 1000},
        {"id": "b/text", "architecture": {"input_modalities": ["text"]}, "supported_parameters": []},
        {"id": "c/image-out", "architecture": {"output_modalities": ["image"]}}]}
    hits = []

    def get(url, **kw):
        hits.append((url, kw["headers"]))
        return Resp(200, body)
    t = [1000.0]
    cat = catalog.load("openrouter", get=get, folder=tmp_path, now=lambda: t[0])
    assert cat.source == "network" and [m.id for m in cat.models] == ["a/vision-tools", "b/text"]
    assert hits[0][0] == "https://openrouter.ai/api/v1/models" and "authorization" not in {k.lower() for k in hits[0][1]}
    assert [m.id for m in cat.filtered(vision=True, tools=True)] == ["a/vision-tools"]
    t[0] += 3600
    assert catalog.load("openrouter", get=get, folder=tmp_path, now=lambda: t[0]).source == "cache" and len(hits) == 1
    t[0] += 24 * 3600

    def down(url, **kw):
        return Resp(503, {})
    stale = catalog.load("openrouter", get=down, folder=tmp_path, now=lambda: t[0])
    assert stale.source.startswith("stale cache") and len(stale.models) == 2
    with pytest.raises(catalog.CatalogError):
        catalog.load("openai", get=get, folder=tmp_path)


# ------------------------------------------------------------------ ChatGPT sign-in
class FakeCodex:
    """A fake `codex app-server`: answers the handshake, then plays a scripted turn."""

    def __init__(self, script):
        self.inbox: queue.Queue = queue.Queue()
        self.sent = []
        self.script = script

    def send(self, msg):
        self.sent.append(msg)
        m, rid = msg.get("method"), msg.get("id")
        res = {"initialize": {}, "account/read": {"account": {"type": "chatgpt"}},
               "mcpServerStatus/list": {"data": []}, "thread/start": {"thread": {"id": "th1"}},
               "turn/start": {"turn": {"id": "tu1"}}, "turn/interrupt": {}, "model/list": {"data": [
                   {"model": "big", "inputModalities": ["text"]}, {"model": "next", "inputModalities": ["text", "image"]},
                   {"model": "plan-default", "isDefault": True, "inputModalities": ["text", "image"]}]}}.get(m)
        if rid is not None and m in ("initialize", "account/read", "mcpServerStatus/list", "thread/start",
                                     "turn/start", "turn/interrupt", "model/list"):
            self.inbox.put({"id": rid, "result": res})
        if m == "turn/start":
            for s in self.script.pop(0):
                self.inbox.put(s)
        if m is None and "result" in msg and self.script:     # the answer to a tool call
            for s in self.script.pop(0):
                self.inbox.put(s)

    def recv(self):
        try:
            return self.inbox.get(timeout=5)
        except queue.Empty:            # nothing more from the fake app server: it closed (ends the read loop)
            return None

    def close(self):
        self.inbox.put(None)


def test_chatgpt_tool_call_round_trip():
    from novakit.brain.providers import chatgpt
    fake = FakeCodex([
        [{"method": "item/started", "params": {"threadId": "th1", "item": {"type": "agentMessage"}}},
         {"method": "item/agentMessage/delta", "params": {"threadId": "th1", "delta": "Let me look."}},
         {"method": "item/tool/call", "id": 77, "params": {"threadId": "th1", "tool": "see", "callId": "call-1",
                                                           "arguments": {"q": "x"}}}],
        [{"method": "item/agentMessage/delta", "params": {"threadId": "th1", "delta": "Done."}},
         {"method": "turn/completed", "params": {"threadId": "th1", "turn": {"status": "completed"}}}],
    ])
    chatgpt._CLIENTS.clear()
    a = chatgpt.ChatGPT(argv=["codex-fake", "app-server"], transport_factory=lambda argv, cwd: fake)
    c = wire.CompatClient(a, lambda r: "default", "chatgpt")
    req = sample_request()
    req["messages"] = [{"role": "user", "content": "what is on screen"}]
    with c.beta.messages.stream(**req) as st:
        m = st.get_final_message()
    assert m.content[0].text == "Let me look." and m.content[1].name == "see" and m.stop_reason == "tool_use"
    ts = [s for s in fake.sent if s.get("method") == "thread/start"][0]["params"]
    assert ts["sandbox"] == "read-only" and ts["approvalPolicy"] == "never" and ts["ephemeral"] is True
    assert [t["name"] for t in ts["dynamicTools"]] == ["see"]
    req["messages"] += [{"role": "assistant", "content": m.content},
                        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "call-1", "content": "a page"}]}]
    with c.beta.messages.stream(**req) as st:
        m2 = st.get_final_message()
    answer = [s for s in fake.sent if s.get("id") == 77][0]["result"]
    assert answer["success"] and answer["contentItems"][0]["text"] == "a page"
    assert m2.content[0].text == "Done." and m2.stop_reason == "end_turn"
    assert len([s for s in fake.sent if s.get("method") == "thread/start"]) == 1
    started = next(m for m in fake.sent if m.get("method") == "thread/start")["params"]
    assert started["model"] == "plan-default"                  # the plan's, not the one in the user's Codex settings


def test_chatgpt_refuses_other_tools_and_steps():
    from novakit.brain.providers import chatgpt
    fake = FakeCodex([[{"method": "item/started", "params": {"threadId": "th1", "item": {"type": "commandExecution"}}}]])
    chatgpt._CLIENTS.clear()
    a = chatgpt.ChatGPT(argv=["codex-fake2", "app-server"], transport_factory=lambda argv, cwd: fake)
    c = wire.CompatClient(a, lambda r: "default", "chatgpt")
    with pytest.raises(anthropic.APIStatusError):
        with c.beta.messages.stream(**dict(sample_request(), messages=[{"role": "user", "content": "x"}])) as st:
            list(st)


def test_chatgpt_lockdown_argv():
    from novakit.brain.providers import chatgpt

    def run(argv, timeout=15):
        if argv[1:3] == ["features", "list"]:
            return SimpleNamespace(returncode=0, stdout="shell_tool stable true\napps beta false\n")
        if "mcp" in argv:
            return SimpleNamespace(returncode=0, stdout=json.dumps([{"name": "github"}]))
        return SimpleNamespace(returncode=1, stdout="")
    argv = chatgpt.launch_argv("/opt/codex", run)
    assert argv[:2] == ["/opt/codex", "app-server"] and "--disable" in argv and "shell_tool" in argv
    assert "mcp_servers.github.enabled=false" in argv
    with pytest.raises(ProviderError):
        chatgpt.launch_argv("/opt/codex", lambda a, timeout=15: SimpleNamespace(returncode=0, stdout="apps x\n"))
    env = chatgpt.child_env("/usr/bin/true", env={"OPENAI_API_KEY": "s", "HOME": "/h", "PATH": "/x"})
    assert "OPENAI_API_KEY" not in env and env["HOME"] == "/h"


# ------------------------------------------------------------------ settings
def test_provider_settings_validate(tmp_path):
    from novakit.settings import Settings
    s = Settings(tmp_path / "s.json")
    assert s.get()["provider"]["name"] == "anthropic"
    s.update({"provider.name": "Open Router", "provider.model": "google/gemini-3.1-flash-lite"})
    assert s.get()["provider"]["name"] == "openrouter"
    assert "must be one of" in s.update({"provider.name": "skynet"})
    assert "cleartext" in s.update({"provider.base_url": "http://example.com/v1"})
    s.update({"provider.base_url": "http://localhost:1234/v1/"})
    assert s.get()["provider"]["base_url"] == "http://localhost:1234/v1"


def test_openai_brain_reasons_low_by_default(monkeypatch):
    from novakit.brain import providers as prov
    monkeypatch.setattr(prov.keys, "api_key", lambda v: "sk-test")
    a = prov.adapter_for("openai")
    assert a.effort == "low"
    assert prov.adapter_for("openai", effort="high").effort == "high"
    assert prov.adapter_for("openai", think=True).effort == "medium"
