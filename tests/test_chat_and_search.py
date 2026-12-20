"""Everyday conversation and the model's own web search, headless: no model, no network, no screen, no input."""
import queue
import threading
from collections import deque
from types import SimpleNamespace

from novakit.brain import chat
from novakit.settings import chat as chat_settings
from novakit.brain import compact
from novakit.brain import brain as nova_brain  # noqa: E402
from novakit.ui import overlay_state as nova_overlay_state  # noqa: E402
from novakit.app import runtime as nova_runtime  # noqa: E402
from novakit import settings as settings_mod


# ------------------------------------------------------------------ a fake stream with server tool blocks
def ns(**kw):
    return SimpleNamespace(**kw)


SEARCH_USE = ns(type="server_tool_use", id="srvtoolu_1", name="web_search", input={"query": "weather Lisbon today"})
SEARCH_RESULT = ns(type="web_search_tool_result", tool_use_id="srvtoolu_1",
                   content=[ns(type="web_search_result", title="Lisbon weather", url="https://weather.example/lisbon",
                               encrypted_content="abc", page_age=None)])
TEXT = ns(type="text", text="It's about thirty one degrees and sunny in Lisbon today [1]. "
                            "See https://weather.example/lisbon for more.", citations=None)


class FakeStream:
    def __init__(self, events, final):
        self.events, self.final = events, final

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        return iter(self.events)

    def get_final_message(self):
        return self.final


def search_events():
    return [
        ns(type="content_block_start", index=0, content_block=SEARCH_USE),
        ns(type="content_block_stop", index=0, content_block=SEARCH_USE),
        ns(type="content_block_start", index=1, content_block=SEARCH_RESULT),
        ns(type="content_block_stop", index=1, content_block=SEARCH_RESULT),
        ns(type="content_block_start", index=2, content_block=ns(type="text", text="")),
        ns(type="content_block_delta", index=2, delta=ns(type="text_delta", text=TEXT.text[:40])),
        ns(type="content_block_delta", index=2, delta=ns(type="text_delta", text=TEXT.text[40:])),
        ns(type="content_block_stop", index=2, content_block=TEXT),
    ]


def stream_brain(final):
    b = nova_brain.Brain.__new__(nova_brain.Brain)
    client = ns(beta=ns(messages=ns(stream=lambda **kw: FakeStream(search_events(), final))))
    b.keys = ns(entries=[("anthropic", client)], client=client, label="main", rotate=lambda: None)
    b.request_kwargs = lambda: {}
    b.nova = None
    b.ran = []
    b.run_tool = lambda name, inp: b.ran.append(name) or "ran"
    b.early_tool = lambda *a: b.ran.append("early") or "ran"
    return b


def test_server_blocks_never_run_as_local_tools_and_stay_in_the_reply():
    final = ns(content=[SEARCH_USE, SEARCH_RESULT, TEXT], stop_reason="end_turn")
    b = stream_brain(final)
    out, result = queue.Queue(), {}
    b._stream(out, result, threading.Event())
    items = []
    while (s := out.get(timeout=2)) is not None:
        items.append(s)
    assert items[0] is nova_brain.SEARCH                     # "Let me see" while it searches
    assert b.ran == [] and not result.get("early")     # nothing ran here: the provider did the search
    assert result["message"].content == [SEARCH_USE, SEARCH_RESULT, TEXT]
    spoken = " ".join(chat.speakable(s) for s in items[1:])
    assert "thirty one degrees" in spoken and "http" not in spoken and "[1]" not in spoken


def test_speakable_drops_links_and_citation_marks_only():
    assert chat.speakable("It opens at nine [1][2]. Details at https://a.example/x.") == "It opens at nine. Details at."
    assert chat.speakable("Read [the BBC story](https://bbc.co.uk/x) now 【3】") == "Read the BBC story now"
    assert chat.speakable("Python is great, honestly.") == "Python is great, honestly."


def test_search_notes_keep_the_sources_for_the_transcript():
    notes = chat.search_notes([SEARCH_USE, SEARCH_RESULT, TEXT])
    assert notes == ["web_search 'weather Lisbon today': Lisbon weather (https://weather.example/lisbon)"]
    failed = ns(type="web_search_tool_result", tool_use_id="srvtoolu_1",
                content=ns(type="web_search_tool_result_error", error_code="max_uses_exceeded"))
    assert "max_uses_exceeded" in chat.search_notes([SEARCH_USE, failed])[0]


def test_compaction_tolerates_and_keeps_search_blocks():
    use = {"type": "server_tool_use", "id": "s1", "name": "web_search", "input": {"query": "gold price"}}
    res = {"type": "web_search_tool_result", "tool_use_id": "s1",
           "content": [{"type": "web_search_result", "title": "Gold today", "url": "https://g.example",
                        "encrypted_content": "x" * 3000}]}
    history = [{"role": "user", "content": "what's the gold price"},
               {"role": "assistant", "content": [use, res, {"type": "text", "text": "About two thousand dollars."}]}]
    t = compact.transcript(history)
    assert "searched the web" in t and "Gold today" in t
    compact.prune_stale(history)
    assert history[1]["content"][:2] == [use, res]          # sent back exactly as the provider wrote them
    assert compact.clean_tail(history)[1]["content"][:2] == [use, res]
    assert compact.estimate(history) > 0


# ------------------------------------------------------------------ pause_turn continues the same turn
class TurnBrain:
    sleep_requested = False

    def __init__(self, replies):
        self.replies, self.history, self.archived, self.calls = list(replies), [], [], 0

    def round_cap(self):
        return 5

    def round_start(self):
        return None

    def round_queue(self, *a):
        return queue.Queue()

    def _stream(self, out, result, cancel):
        self.calls += 1
        result["message"] = self.replies.pop(0)
        out.put("Here you go.")
        out.put(None)

    def watch_round(self, result, cancel):
        return threading.Event()

    def archive(self, kind, text, meta=None):
        self.archived.append((kind, text))

    def done_check(self, spoken):
        return "done"

    def run_tool(self, name, inp):
        raise AssertionError("no local tool may run")


def turn_nova(brain):
    n = nova_runtime.Nova.__new__(nova_runtime.Nova)
    n.brain, n.overlay, n.fillers, n.no_name = brain, nova_overlay_state.NullOverlay(), [], False
    n.recent_said, n.hush, n.interrupt = deque(), threading.Event(), threading.Event()
    n.problem = lambda *a, **k: None
    n.take_injected = lambda: []

    def speak(q, cancel, wait=None):
        said = []
        while (s := q.get()) is not None:
            said.append(s)
        return " ".join(said), False
    n.speak_stream = speak
    return n


def test_pause_turn_sends_the_reply_back_and_continues():
    usage = ns(input_tokens=1, output_tokens=1, cache_read_input_tokens=0, cache_creation_input_tokens=0)
    paused = ns(content=[SEARCH_USE], stop_reason="pause_turn", usage=usage)
    done = ns(content=[SEARCH_RESULT, TEXT], stop_reason="end_turn", usage=usage)
    b = TurnBrain([paused, done])
    turn_nova(b)._converse_rounds([{"type": "text", "text": "weather?"}], None)
    assert b.calls == 2
    assert [m["role"] for m in b.history] == ["user", "assistant", "assistant"]
    assert b.history[1]["content"] == [SEARCH_USE] and b.history[2]["content"] == [SEARCH_RESULT, TEXT]
    assert any("web_search" in t for k, t in b.archived if k == "tool")


# ------------------------------------------------------------------ the web search tool and its settings
def test_web_search_tool_from_settings(tmp_path):
    s = settings_mod.Settings(tmp_path / "s.json")
    tool = chat_settings.web_search_tool(s.get())
    assert tool["type"] == "web_search_20260318" and tool["name"] == "web_search" and tool["max_uses"] == 3
    assert "user_location" not in tool                                  # empty until the Mac's location is known
    s.update({"web_search.user_location.city": "Lisbon", "web_search.user_location.timezone": "Europe/Lisbon"})
    tool = chat_settings.web_search_tool(s.get())
    assert tool["user_location"] == {"type": "approximate", "city": "Lisbon", "timezone": "Europe/Lisbon"}
    assert "allowed_domains" not in tool and "blocked_domains" not in tool
    s.update({"web_search.max_uses": "5", "web_search.blocked_domains": "pinterest.com and quora.com"})
    tool = chat_settings.web_search_tool(s.get())
    assert tool["max_uses"] == 5 and tool["blocked_domains"] == ["pinterest.com", "quora.com"]
    assert chat_settings.validate("web_search.allowed_domains", "bbc.com", s.get())[1]   # not both
    s.update({"web_search.enabled": "off"})
    assert chat_settings.web_search_tool(s.get()) is None


def test_web_search_validation():
    v = chat_settings.validate
    assert v("web_search.max_uses", "0")[1] and v("web_search.max_uses", "11")[1]
    assert v("web_search.blocked_domains", "https://www.Example.com/")[0] == ["www.example.com"]
    assert v("web_search.blocked_domains", "not a site!")[1]
    assert v("web_search.user_location.country", "ae")[0] == "AE"
    assert v("web_search.user_location.country", "UAE")[1]
    assert v("web_search.user_location.timezone", "Europe/Lisbon")[0] == "Europe/Lisbon"


def test_web_search_on_every_provider_with_its_own_search(tmp_path):
    b = nova_brain.Brain.__new__(nova_brain.Brain)
    b.settings = settings_mod.Settings(tmp_path / "s.json")
    for vendor in ("anthropic", "openrouter", "openai", "gemini"):
        b.keys = ns(vendor=vendor)
        assert b.web_search_tool()["name"] == "web_search", vendor
    for vendor in ("demo", "openai-compatible", "chatgpt"):       # no search on their side: the browser stays
        b.keys = ns(vendor=vendor)
        assert b.web_search_tool() is None, vendor


# ------------------------------------------------------------------ chat style and plain conversation
def test_chat_style_is_a_setting_in_the_prompt(tmp_path):
    s = settings_mod.Settings(tmp_path / "s.json")
    assert chat_settings.DEFAULT_STYLE in s.describe()
    s.update({"chat.style": "Dry British humour, very short."})
    assert "Dry British humour, very short." in s.describe()
    s.update({"chat.style": "default"})
    assert s.get()["chat"]["style"] == chat_settings.DEFAULT_STYLE
    assert chat_settings.validate("chat.style", "x" * 500)[1]


def test_light_context_keeps_the_time_and_drops_the_screen():
    blocks = [{"type": "text", "text": "[context] Monday 14 December 2026, 09:00\nMonitors: 2\nOpen windows: Chrome, "
                                       "Slack\nA screen task is running (id 3)."},
              {"type": "text", "text": "The front app right now (ids work with act):\nVIEW"}]
    out = chat.light_context(blocks)
    assert out == [{"type": "text", "text": "[context] Monday 14 December 2026, 09:00\n"
                                            "A screen task is running (id 3)."}]


def test_a_refused_web_search_is_dropped_and_the_request_asked_again(tmp_path, monkeypatch):
    import anthropic
    import httpx2 as httpx
    b = nova_brain.Brain.__new__(nova_brain.Brain)
    b.settings = settings_mod.Settings(tmp_path / "s.json")
    b.nova = None
    sent = []
    final = ns(content=[TEXT], stop_reason="end_turn")
    events = [ns(type="content_block_delta", index=0, delta=ns(type="text_delta", text="Hello there."))]

    def stream(**kw):
        sent.append(kw)
        if any(t.get("name") == "web_search" for t in kw["tools"]):
            req = httpx.Request("POST", "https://api.example/v1/messages")
            raise anthropic.BadRequestError("tools.37.web_search_20260318: Country code AE is not supported.",
                                            response=httpx.Response(400, request=req), body=None)
        return FakeStream(events, final)
    client = ns(beta=ns(messages=ns(stream=stream)))
    b.keys = ns(vendor="anthropic", entries=[("anthropic", client)], client=client, label="main", rotate=lambda: None)
    b.request_kwargs = lambda: {"tools": [{"name": "see"}] + ([b.web_search_tool()] if b.web_search_tool() else [])}
    out, result = queue.Queue(), {}
    b._stream(out, result, threading.Event())
    assert len(sent) == 2 and result.get("message") is final and "error" not in result
    assert out.get(timeout=2) == "Hello there."
    assert b.web_search_tool() is None                       # off until the settings change
    b.settings.update({"web_search.max_uses": 4})
    assert b.web_search_tool()["max_uses"] == 4


def test_a_refused_country_is_dropped_but_search_stays(tmp_path):
    import anthropic
    import httpx2 as httpx
    b = nova_brain.Brain.__new__(nova_brain.Brain)
    b.settings = settings_mod.Settings(tmp_path / "s.json")
    b.settings.update({"web_search.user_location.country": "AE", "web_search.user_location.city": "Lisbon"})
    b.nova = None
    b.location = None
    sent = []
    final = ns(content=[TEXT], stop_reason="end_turn")

    def stream(**kw):
        sent.append(kw)
        ws = [t for t in kw["tools"] if t.get("name") == "web_search"]
        if ws and (ws[0].get("user_location") or {}).get("country") == "AE":
            req = httpx.Request("POST", "https://api.example/v1/messages")
            raise anthropic.BadRequestError("tools.37.web_search_20260318: Country code AE is not supported.",
                                            response=httpx.Response(400, request=req), body=None)
        return FakeStream([], final)
    client = ns(beta=ns(messages=ns(stream=stream)))
    b.keys = ns(vendor="anthropic", entries=[("anthropic", client)], client=client, label="main", rotate=lambda: None)
    b.request_kwargs = lambda: {"tools": [b.web_search_tool()] if b.web_search_tool() else []}
    out, result = queue.Queue(), {}
    b._stream(out, result, threading.Event())
    assert len(sent) == 2 and result.get("message") is final
    loc = b.web_search_tool()["user_location"]
    assert "country" not in loc and loc["city"] == "Lisbon"


def test_the_macs_city_goes_to_web_search_and_the_context(tmp_path):
    class FakeLocator:
        def search_location(self):
            return {"city": "Porto", "region": "Porto", "country": "PT", "timezone": "Europe/Lisbon"}

        def context_line(self):
            return "[location] The user is in Porto, PT (this Mac's location). Use it for 'near me'."
    b = nova_brain.Brain.__new__(nova_brain.Brain)
    b.settings = settings_mod.Settings(tmp_path / "s.json")
    b.keys = ns(vendor="anthropic")
    b.location = FakeLocator()
    assert b.web_search_tool()["user_location"]["city"] == "Porto"
    blocks = [{"type": "text", "text": "[context] Monday\n" + b.location.context_line() + "\nMonitors: 1"}]
    assert "[location] The user is in Porto" in chat.light_context(blocks)[0]["text"]
