"""Web search on the provider's side for OpenRouter, OpenAI and Gemini, headless: fake streams, no network, no
keys, no screen. Each adapter turns the one web search tool into its provider's own search; a question that
needs the web never reaches the browser tools."""
import queue
import threading
from types import SimpleNamespace

from novakit.brain import brain as nova_brain
from novakit.core.types import Origin, Turn
from novakit.brain import chat
from novakit.brain import tools as brain_tools
from novakit.brain.providers import chat_completions, gemini, responses, wire
from novakit.brain.providers.http import ProviderError
from novakit.settings import chat as chat_settings
from novakit import settings as settings_mod

WS_TOOL = {"type": "web_search_20260318", "name": "web_search", "max_uses": 3,
           "user_location": {"type": "approximate", "city": "Lisbon", "region": "Lisbon", "country": "PT",
                             "timezone": "Europe/Lisbon"}}
SEE = {"name": "see", "description": "Read an app.", "input_schema": {"type": "object", "properties": {}}}
OPEN_URL = {"name": "open_url", "description": "Open a web address.",
            "input_schema": {"type": "object", "properties": {"url": {"type": "string"}}}}


def ns(**kw):
    return SimpleNamespace(**kw)


def request(tools=(SEE, OPEN_URL), web=True, **kw):
    r = {"model": "m", "max_tokens": 100, "system": "Be brief.",
         "messages": [{"role": "user", "content": "What will the weather be like tomorrow in Lisbon?"}],
         "tools": list(tools) + ([WS_TOOL] if web else [])}
    r.update(kw)
    return wire.normalize(r)


def scripted(monkeypatch, module, script, seen):
    """Each request takes the next item of `script`: an exception to raise, or a list of events."""
    def sse(url, **kw):
        seen.append(kw)
        step = script.pop(0)
        if isinstance(step, Exception):
            raise step
        yield from step
    monkeypatch.setattr(module, "sse_json", sse)


def drain(stream):
    with stream as st:
        events = list(st)
        return events, st.get_final_message()


def starts(events):
    return [e.content_block.type for e in events if e.type == "content_block_start"]


# ------------------------------------------------------------------ settings: one switch per provider
def test_search_is_on_per_provider_with_a_safe_default(tmp_path):
    s = settings_mod.Settings(tmp_path / "s.json")
    cfg = s.get()
    assert cfg["web_search"]["providers"] == {"anthropic": True, "openrouter": True, "openai": True, "gemini": True}
    for v in ("anthropic", "openrouter", "openai", "gemini"):
        assert chat_settings.search_on(cfg, v) and chat_settings.web_search_tool(cfg, v)["name"] == "web_search"
    for v in ("openai-compatible", "chatgpt", "demo"):
        assert not chat_settings.search_on(cfg, v) and chat_settings.web_search_tool(cfg, v) is None
    assert "Changed web_search.providers.openrouter from on to off" in s.update(
        {"web_search.providers.openrouter": "off"})
    cfg = s.get()
    assert chat_settings.web_search_tool(cfg, "openrouter") is None
    assert chat_settings.web_search_tool(cfg, "openai") is not None
    assert chat_settings.validate("web_search.providers.gemini", "maybe")[1]
    s.update({"web_search.enabled": False, "web_search.providers.openrouter": True})
    assert chat_settings.web_search_tool(s.get(), "openrouter") is None        # the main switch wins


def test_the_brain_offers_search_per_provider_setting(tmp_path):
    b = nova_brain.Brain.__new__(nova_brain.Brain)
    b.settings = settings_mod.Settings(tmp_path / "s.json")
    b.keys = ns(vendor="openai")
    assert b.web_search_tool()["type"] == "web_search_20260318"
    b.settings.update({"web_search.providers.openai": "off"})
    assert b.web_search_tool() is None
    b.keys = ns(vendor="gemini")
    assert b.web_search_tool() is not None


def test_the_city_from_the_mac_goes_to_search_never_coordinates(tmp_path):
    b = nova_brain.Brain.__new__(nova_brain.Brain)
    b.settings = settings_mod.Settings(tmp_path / "s.json")
    b.keys = ns(vendor="openrouter")
    b.location = ns(search_location=lambda: {"city": "Porto", "region": "Porto", "country": "PT",
                                             "timezone": "Europe/Lisbon"})
    loc = b.web_search_tool()["user_location"]
    assert loc["city"] == "Porto" and "lat" not in loc and "lng" not in loc


def test_normalize_keeps_search_as_options_for_the_adapters():
    req = request()
    assert [t["name"] for t in req["tools"]] == ["see", "open_url"]
    assert req["web_search"] == {"max_uses": 3, "allowed_domains": [], "blocked_domains": [],
                                 "user_location": {"city": "Lisbon", "region": "Lisbon", "country": "PT",
                                                   "timezone": "Europe/Lisbon"}}
    assert request(web=False)["web_search"] is None


def test_a_search_streams_as_a_server_tool_start_and_never_enters_the_history():
    out = [("text", "One moment."), ("search", "s1", "gold price"),
           ("search_done", "s1", "", [{"title": "", "url": "https://g.example"}]),
           ("search_done", "s1", "", [{"title": "Gold today", "url": "https://g.example"}]),
           ("text", "About two thousand dollars."), ("stop", "end_turn")]
    client = wire.CompatClient(FakeAdapterOf(out), lambda m: "x", "openrouter")
    events, final = drain(client.beta.messages.stream(model="x", max_tokens=9, messages=[]))
    assert starts(events) == ["text", "server_tool_use", "text"]
    assert [b.type for b in final.content] == ["text", "text"]
    assert final.web_searches == [{"query": "gold price", "sources": [{"title": "Gold today",
                                                                       "url": "https://g.example"}]}]


def test_citation_links_are_never_spoken():
    assert chat.speakable("Sunny, 29 degrees ([apnews.com](https://apnews.com/x?utm_source=openai)).") == \
        "Sunny, 29 degrees."
    assert chat.speakable("Hot ([a.com](https://a.com), [b.org](https://b.org/x)) tomorrow.") == "Hot tomorrow."
    assert chat.speakable("Sunny [weather.com](https://weather.com/a) today.") == "Sunny today."
    assert chat.speakable("See [the forecast](https://x.example/a) now.") == "See the forecast now."


class FakeAdapterOf:
    def __init__(self, events):
        self.events = events

    def stream(self, model, req):
        return iter(self.events)


# ------------------------------------------------------------------ OpenRouter: the openrouter:web_search tool
def openrouter():
    return chat_completions.ChatCompletions("openrouter", "https://openrouter.ai/api/v1", "sk-or-test",
                                            sort="auto", reasoning="off")


def test_openrouter_request_shape():
    a = openrouter()
    p = a.payload("google/gemini-3.1-flash-lite", request())
    assert [t["type"] for t in p["tools"]] == ["function", "function", "openrouter:web_search"]
    assert p["tools"][-1] == {"type": "openrouter:web_search", "parameters": {
        "max_results": 5, "user_location": {"type": "approximate", "city": "Lisbon", "region": "Lisbon",
                                            "country": "PT", "timezone": "Europe/Lisbon"}}}
    assert "plugins" not in p                      # the old plugin searched on every request
    c = a.payload("anthropic/claude-haiku-5.5", request())["tools"][-1]["parameters"]
    assert c["max_uses"] == 3 and "country" not in c["user_location"]      # Anthropic refuses some codes
    blocked = request()
    blocked["web_search"]["blocked_domains"] = ["pinterest.com"]
    assert a.payload("x/y", blocked)["tools"][-1]["parameters"]["excluded_domains"] == ["pinterest.com"]
    only = a.payload("x/y", request(tools=()))
    assert only["tools"] == [chat_completions.search_tool(request()["web_search"], "x/y")]
    assert "tools" not in a.payload("x/y", request(tools=(), web=False))


def test_other_chat_providers_never_send_a_search_tool(monkeypatch):
    seen = []
    scripted(monkeypatch, chat_completions, [[{"choices": [{"delta": {"content": "Hi."}, "finish_reason": "stop"}]}]],
             seen)
    a = chat_completions.ChatCompletions("openai-compatible", "https://api.example.com", "sk-test")
    list(a.stream("some-model", request()))
    assert all(t["type"] == "function" for t in seen[0]["payload"]["tools"])


def test_openrouter_search_streams_a_search_then_the_answer_with_sources(monkeypatch):
    seen = []
    scripted(monkeypatch, chat_completions, [[
        {"choices": [{"delta": {"content": "I'll check."}}]},
        {"_comment": "OPENROUTER PROCESSING"},
        {"_comment": "OPENROUTER PROCESSING"},
        {"choices": [{"delta": {"annotations": [{"type": "url_citation", "url_citation": {
            "url": "https://weather.example/lisbon", "title": "Lisbon weather", "content": "Sunny, 30"}}]}}]},
        {"choices": [{"delta": {"content": "Tomorrow is sunny, about 30 degrees."}, "finish_reason": "stop"}]},
        {"choices": [], "usage": {"prompt_tokens": 50, "completion_tokens": 9,
                                  "server_tool_use_details": {"web_search_requests": 1}}},
    ]], seen)
    client = wire.CompatClient(openrouter(), lambda m: "google/gemini-3.1-flash-lite", "openrouter")
    events, final = drain(client.beta.messages.stream(model="claude-haiku-5-5", max_tokens=100, system="x",
                                                      messages=[{"role": "user", "content": "weather?"}],
                                                      tools=[SEE, WS_TOOL]))
    assert seen[0]["comments"] is True
    assert starts(events) == ["text", "server_tool_use", "text"]          # the text before it is closed first
    assert [b.text for b in final.content] == ["I'll check.", "Tomorrow is sunny, about 30 degrees."]
    assert all(b.type == "text" for b in final.content)                  # nothing other providers cannot read
    assert final.stop_reason == "end_turn"
    assert final.web_searches == [{"query": "", "sources": [{"title": "Lisbon weather",
                                                             "url": "https://weather.example/lisbon"}]}]
    assert chat.search_notes(final.content, final.web_searches) == [
        "web_search '': Lisbon weather (https://weather.example/lisbon)"]


def test_one_wait_before_a_plain_reply_is_not_a_search(monkeypatch):
    seen = []
    scripted(monkeypatch, chat_completions, [
        [{"_comment": "OPENROUTER PROCESSING"}, {"choices": [{"delta": {"content": "Hi."}, "finish_reason": "stop"}]}],
        [{"_comment": "OPENROUTER PROCESSING"}, {"_comment": "OPENROUTER PROCESSING"},
         {"choices": [{"delta": {"content": "Sunny."}, "finish_reason": "stop"}]}]], seen)
    a = openrouter()
    assert [e[0] for e in a.stream("x/y", request())] == ["text", "stop"]
    out = list(a.stream("anthropic/claude-haiku-5.5", request()))        # its search sends no citations
    assert [e[0] for e in out] == ["search", "text", "stop"]
    client = wire.CompatClient(FakeAdapterOf(out), lambda m: "x", "openrouter")
    events, final = drain(client.beta.messages.stream(model="x", max_tokens=9, messages=[]))
    assert "server_tool_use" in starts(events) and final.web_searches == []    # nothing for the transcript


def test_openrouter_without_search_does_not_read_comments(monkeypatch):
    seen = []
    scripted(monkeypatch, chat_completions, [[{"choices": [{"delta": {"content": "Hi."}, "finish_reason": "stop"}]}]],
             seen)
    list(openrouter().stream("x/y", request(web=False)))
    assert seen[0]["comments"] is False


def test_a_refused_openrouter_search_is_asked_again_without_it_and_held(monkeypatch):
    seen = []
    ok = [{"choices": [{"delta": {"content": "Sunny."}, "finish_reason": "stop"}]}]
    scripted(monkeypatch, chat_completions, [
        ProviderError("HTTP 400 from openrouter.ai: openrouter:web_search is not supported for this model", 400),
        list(ok), list(ok)], seen)
    a = openrouter()
    out = list(a.stream("some/model", request()))
    assert ("text", "Sunny.") in out
    types = [[t["type"] for t in s["payload"]["tools"]] for s in seen]
    assert types[0][-1] == "openrouter:web_search" and "openrouter:web_search" not in types[1]
    list(a.stream("some/model", request()))
    assert "openrouter:web_search" not in [t["type"] for t in seen[2]["payload"]["tools"]]   # held: one refusal


def test_an_error_that_is_not_about_search_still_fails(monkeypatch):
    seen = []
    scripted(monkeypatch, chat_completions, [ProviderError("HTTP 401 from openrouter.ai: bad key", 401)], seen)
    try:
        list(openrouter().stream("x/y", request()))
        raise AssertionError("expected the error")
    except ProviderError as e:
        assert e.status == 401
    assert len(seen) == 1


# ------------------------------------------------------------------ OpenAI: the Responses web_search tool
def test_openai_request_shape():
    body = responses.Responses("https://api.openai.com/v1", "sk-test").payload("gpt-6-luna", request())
    assert body["tools"][-1] == {"type": "web_search", "user_location": {
        "type": "approximate", "city": "Lisbon", "region": "Lisbon", "country": "PT", "timezone": "Europe/Lisbon"}}
    assert [t["type"] for t in body["tools"]] == ["function", "function", "web_search"]
    assert body["max_tool_calls"] == 3 and body["include"] == ["web_search_call.action.sources"]
    allowed = request()
    allowed["web_search"]["allowed_domains"] = ["bbc.com"]
    assert responses.Responses("u", "k").payload("m", allowed)["tools"][-1]["filters"] == {"allowed_domains": ["bbc.com"]}
    plain = responses.Responses("u", "k").payload("m", request(web=False))
    assert "include" not in plain and "max_tool_calls" not in plain


def test_openai_search_streams_as_a_search_with_sources(monkeypatch):
    seen = []
    scripted(monkeypatch, responses, [[
        {"type": "response.created"},
        {"type": "response.output_item.added", "item": {"id": "ws_1", "type": "web_search_call", "status": "in_progress"}},
        {"type": "response.web_search_call.searching", "item_id": "ws_1"},
        {"type": "response.output_item.done", "item": {"id": "ws_1", "type": "web_search_call", "action": {
            "type": "search", "query": "weather Lisbon tomorrow",
            "sources": [{"type": "url", "url": "https://w.example/d"}, {"type": "api", "name": "oai-weather"}]}}},
        {"type": "response.output_item.added", "item": {"id": "msg_1", "type": "message"}},
        {"type": "response.output_text.delta", "delta": "Sunny tomorrow, 29 degrees "},
        {"type": "response.output_text.delta", "delta": "([w.example](https://w.example/d))."},
        {"type": "response.output_item.done", "item": {"id": "msg_1", "type": "message", "content": [
            {"type": "output_text", "text": "...", "annotations": [
                {"type": "url_citation", "url": "https://w.example/d", "title": "Lisbon forecast"},
                {"type": "url_citation", "url": "https://other.example/", "title": "Other"}]}]}},
        {"type": "response.completed", "response": {"usage": {"input_tokens": 40, "output_tokens": 12}}},
    ]], seen)
    client = wire.CompatClient(responses.Responses("https://api.openai.com/v1", "sk-test"), lambda m: "gpt-6-luna",
                               "openai")
    events, final = drain(client.beta.messages.stream(model="x", max_tokens=100, system="x", tools=[SEE, WS_TOOL],
                                                      messages=[{"role": "user", "content": "weather?"}]))
    assert starts(events) == ["server_tool_use", "text"]
    assert events[0].content_block.name == "web_search"
    assert final.stop_reason == "end_turn" and [b.type for b in final.content] == ["text"]
    assert final.web_searches == [{"query": "weather Lisbon tomorrow", "sources": [
        {"title": "Lisbon forecast", "url": "https://w.example/d"}, {"title": "Other", "url": "https://other.example/"}]}]
    assert chat.speakable(final.content[0].text) == "Sunny tomorrow, 29 degrees."


# ------------------------------------------------------------------ Gemini: Google Search grounding
def test_gemini_request_shape():
    p = gemini.build_payload(request(), {"thinkingLevel": "minimal"})
    assert p["tools"][0] == {"googleSearch": {}}
    assert [d["name"] for d in p["tools"][1]["functionDeclarations"]] == ["see", "open_url"]
    assert p["toolConfig"] == {"includeServerSideToolInvocations": True,
                               "functionCallingConfig": {"mode": "VALIDATED"}}     # AUTO is refused with it
    forced = request(tool_choice={"type": "tool", "name": "see"})
    assert gemini.build_payload(forced, None)["toolConfig"]["functionCallingConfig"] == {
        "mode": "ANY", "allowedFunctionNames": ["see"]}
    only = gemini.build_payload(request(tools=()), None)
    assert only["tools"] == [{"googleSearch": {}}] and "toolConfig" not in only
    plain = gemini.build_payload(request(web=False), None)
    assert plain["tools"] == [{"functionDeclarations": plain["tools"][0]["functionDeclarations"]}]
    assert "toolConfig" not in plain


def test_gemini_grounded_reply_streams_a_search_and_sources(monkeypatch):
    seen = []
    scripted(monkeypatch, gemini, [[
        {"candidates": [{"content": {"parts": [
            {"toolCall": {"toolType": "GOOGLE_SEARCH_WEB", "args": {"queries": ["Lisbon weather tomorrow"]},
                          "id": "s1"}, "thoughtSignature": "sig-a"}]}}]},
        {"candidates": [{"content": {"parts": [
            {"toolResponse": {"toolType": "GOOGLE_SEARCH_WEB", "response": {}, "id": "s1"},
             "thoughtSignature": "sig-b"}]}}]},
        {"candidates": [{"content": {"parts": [{"text": "Sunny, about 30 degrees."}]}, "finishReason": "STOP",
                         "groundingMetadata": {"webSearchQueries": ["Lisbon weather tomorrow"], "groundingChunks": [
                             {"web": {"uri": "https://vertexaisearch.example/r1", "title": "accuweather.com"}}]}}],
         "usageMetadata": {"promptTokenCount": 30, "candidatesTokenCount": 8}},
    ]], seen)
    client = wire.CompatClient(gemini.Gemini("https://g.example/v1beta", "AIza-test"),
                               lambda m: "gemini-3.1-flash-lite", "gemini")
    events, final = drain(client.beta.messages.stream(model="x", max_tokens=100, system="x", tools=[SEE, WS_TOOL],
                                                      messages=[{"role": "user", "content": "weather?"}]))
    assert starts(events) == ["server_tool_use", "text"]
    assert events[0].content_block.input == {"query": "Lisbon weather tomorrow"}
    assert [b.text for b in final.content] == ["Sunny, about 30 degrees."] and final.stop_reason == "end_turn"
    assert final.web_searches == [{"query": "Lisbon weather tomorrow", "sources": [
        {"title": "accuweather.com", "url": "https://vertexaisearch.example/r1"}]}]


def test_gemini_search_parts_go_back_before_a_call_of_the_same_turn(monkeypatch):
    seen = []
    call = {"functionCall": {"name": "see", "args": {}, "id": "fc1"}, "thoughtSignature": "sig-c"}
    search = [{"toolCall": {"toolType": "GOOGLE_SEARCH_WEB", "args": {"queries": ["q"]}, "id": "s9"},
               "thoughtSignature": "sig-a"},
              {"toolResponse": {"toolType": "GOOGLE_SEARCH_WEB", "response": {}, "id": "s9"},
               "thoughtSignature": "sig-b"}]
    scripted(monkeypatch, gemini, [[{"candidates": [{"content": {"parts": search + [call]}}]}]], seen)
    out = list(gemini.Gemini("https://g.example/v1beta", "AIza-test").stream("gemini-3.1-flash-lite", request()))
    assert ("tool", "fc1", "see", {}) in out and out[0] == ("search", "s9", "q")
    history = request(messages=[
        {"role": "user", "content": "weather and look"},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "fc1", "name": "see", "input": {}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "fc1", "content": "ok"}]}])
    model_turn = gemini.to_contents(history)[1]
    assert model_turn["role"] == "model"
    assert model_turn["parts"][:2] == search                                   # exactly as Google sent them
    assert model_turn["parts"][2]["functionCall"]["name"] == "see"
    assert model_turn["parts"][2]["thoughtSignature"] == "sig-c"


def test_gemini_out_of_search_quota_answers_without_search_for_an_hour(monkeypatch):
    seen = []
    ok = [{"candidates": [{"content": {"parts": [{"text": "I can't look that up right now."}]},
                           "finishReason": "STOP"}]}]
    scripted(monkeypatch, gemini, [ProviderError("Gemini error: RESOURCE_EXHAUSTED: quota", 429), list(ok),
                                   list(ok), list(ok)], seen)
    clock = [1000.0]
    a = gemini.Gemini("https://g.example/v1beta", "AIza-test")
    a.search_held = wire.SearchOff(clock=lambda: clock[0])
    assert ("text", "I can't look that up right now.") in list(a.stream("gemini-3.1-flash-lite", request()))
    assert "googleSearch" in str(seen[0]["payload"]["tools"]) and "googleSearch" not in str(seen[1]["payload"]["tools"])
    list(a.stream("gemini-3.1-flash-lite", request()))
    assert "googleSearch" not in str(seen[2]["payload"]["tools"])              # held
    clock[0] += gemini.SEARCH_QUOTA_HOLD_S + 1
    list(a.stream("gemini-3.1-flash-lite", request()))
    assert "googleSearch" in str(seen[3]["payload"]["tools"])                  # tried again after the hour


# ------------------------------------------------------------------ the brain: no browser when search is native
class FakeAdapter:
    """A provider whose search runs on its side: a search, its sources, then the spoken answer."""

    def __init__(self):
        self.reqs = []

    def stream(self, model, req):
        self.reqs.append(req)
        return iter([("search", "s1", "weather Lisbon tomorrow"),
                     ("search_done", "s1", "", [{"title": "Forecast", "url": "https://w.example"}]),
                     ("text", "Tomorrow is sunny. About thirty degrees."), ("stop", "end_turn")])


def test_native_search_never_calls_a_browser_tool(tmp_path):
    b = nova_brain.Brain.__new__(nova_brain.Brain)
    b.settings = settings_mod.Settings(tmp_path / "s.json")
    b.nova = None
    b.location = None
    adapter = FakeAdapter()
    client = wire.CompatClient(adapter, lambda m: "google/gemini-3.1-flash-lite", "openrouter")
    b.keys = ns(vendor="openrouter", entries=[("openrouter", client)], client=client, label="openrouter",
                rotate=lambda: None)
    b.ran = []
    b.run_tool = lambda name, inp: b.ran.append(name) or "ran"
    b.early_tool = lambda blk, *a: b.ran.append(blk.name) or "ran"
    b.request_kwargs = lambda: {"model": "x", "max_tokens": 100, "system": "x",
                                "messages": [{"role": "user", "content": "weather?"}],
                                "tools": [OPEN_URL, {"name": "browser", "description": "Chrome.",
                                                     "input_schema": {"type": "object"}}]
                                + ([b.web_search_tool()] if b.web_search_tool() else [])}
    out, result = queue.Queue(), {}
    b._stream(out, result, threading.Event())
    items = []
    while (s := out.get(timeout=2)) is not None:
        items.append(s)
    assert items[0] is nova_brain.SEARCH                     # "Let me see" while the provider searches
    assert "sunny" in " ".join(x for x in items[1:] if isinstance(x, str)).lower()
    assert adapter.reqs[0]["web_search"] is not None          # the provider was asked to search
    msg = result["message"]
    assert b.ran == [] and msg.stop_reason == "end_turn"      # no tool call, so nothing opens on screen
    assert not any(blk.type == "tool_use" for blk in msg.content)
    assert msg.web_searches[0]["sources"][0]["url"] == "https://w.example"


def test_providers_without_search_keep_the_browser(tmp_path):
    b = nova_brain.Brain.__new__(nova_brain.Brain)
    b.settings = settings_mod.Settings(tmp_path / "s.json")
    b.location = None
    b.keys = ns(vendor="openai-compatible")
    assert b.web_search_tool() is None
    assert "open_url" in [t["name"] for t in nova_brain.TOOLS] and "browser" in [t["name"] for t in nova_brain.TOOLS]


def test_a_call_to_a_missing_web_search_gets_a_plain_answer():
    b = nova_brain.Brain.__new__(nova_brain.Brain)
    assert b._run_tool("web_search", {"query": "weather"}) == brain_tools.NO_SEARCH
    assert b._run_tool("no_such_tool", {}).startswith("Refused")          # not a turn of the user's: nothing unknown runs
    b.turn = Turn(Origin.VOICE)
    assert b._run_tool("no_such_tool", {}) == "Unknown tool no_such_tool."
