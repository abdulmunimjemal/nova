"""Prompt caching on every provider: cache use is reported per call. Offline, with fakes: no network, no keys."""
from types import SimpleNamespace

from novakit.brain.providers import gemini, responses, wire


def test_openai_usage_reports_cache_reads_and_writes_apart_from_fresh_input():
    ev = responses.usage_event({"input_tokens": 14206, "output_tokens": 37,
                                "input_tokens_details": {"cached_tokens": 14079, "cache_write_tokens": 124}})
    assert ev == ("usage", 3, 37, 14079, 124)
    assert responses.usage_event({"input_tokens": 50, "output_tokens": 2}) == ("usage", 50, 2, 0, 0)


def test_gemini_usage_reports_the_implicit_cache():
    ev = gemini.usage_event({"promptTokenCount": 12003, "candidatesTokenCount": 63, "cachedContentTokenCount": 10076})
    assert ev == ("usage", 1927, 63, 10076, 0)
    assert gemini.usage_event({"promptTokenCount": 9, "candidatesTokenCount": 1}) == ("usage", 9, 1, 0, 0)


def test_cached_tokens_reach_the_final_message_like_the_sdk():
    s = wire.CompatStream(iter([("text", "Hi."), responses.usage_event(
        {"input_tokens": 1000, "output_tokens": 5, "input_tokens_details": {"cached_tokens": 900}})]), "m")
    u = s.get_final_message().usage
    assert (u.input_tokens, u.cache_read_input_tokens, u.cache_creation_input_tokens, u.output_tokens) == (100, 900, 0, 5)


def test_usage_line_shows_cache_use_for_any_usage_object():
    line = wire.usage_line(SimpleNamespace(input_tokens=4, cache_read_input_tokens=22336,
                                           cache_creation_input_tokens=240, output_tokens=85))
    assert line == "tokens: 22,580 in (22,336 cached, 240 written, 4 fresh, 98% from cache), 85 out"
    assert wire.usage_line({"input_tokens": 10, "output_tokens": 2}).startswith("tokens: 10 in (0 cached")
    assert wire.usage_line(None) == "tokens: not reported"
    assert "None" not in wire.usage_line(SimpleNamespace(input_tokens=3, output_tokens=None))


# ------------------------------------------------------------------ stable prefix, breakpoints in the right places
import json  # noqa: E402
import threading  # noqa: E402
from argparse import Namespace  # noqa: E402

import pytest  # noqa: E402

from novakit.brain import brain as nova_brain  # noqa: E402
from novakit.brain.memory.memory import Memory  # noqa: E402
from novakit.brain.memory.wiki import Wiki
from novakit.brain.memory.skills import Skills  # noqa: E402
from novakit.brain.providers import chat_completions  # noqa: E402
from novakit.settings import Settings  # noqa: E402

HOUR = {"type": "ephemeral", "ttl": "1h"}
CONTEXT = "[context] Thursday 17 December 2026, 14:05\nFront app and open windows (front first): Figma: Checkout"


@pytest.fixture
def brain(tmp_path):
    b = nova_brain.Brain.__new__(nova_brain.Brain)
    b.memory = Memory(tmp_path / "memory")
    b.wiki = Wiki(b.memory.dir / "wiki")
    b.skills = Skills(tmp_path / "skills")
    b.settings = Settings(tmp_path / "settings.json")
    b.memory.add("user", "Lives in Lisbon and likes short answers.")
    b.args = Namespace(model="claude-opus-5-5", effort="low", fast=False)
    b.keys = SimpleNamespace(vendor="anthropic", client=None)
    b.nova = b.location = None
    b.history = []
    b._sys_lock = threading.RLock()
    return b


def turn(b, words):
    b.history.append({"role": "user", "content": [{"type": "text", "text": CONTEXT}, {"type": "text", "text": words}]})


def reply(b, words):
    b.history.append({"role": "assistant", "content": [{"type": "text", "text": words}]})


def breakpoints(kw) -> list:
    """Every cache_control in the request, in the order the API reads them (tools, system, messages, top level)."""
    out = [t["cache_control"] for t in kw.get("tools") or [] if "cache_control" in t]
    out += [b["cache_control"] for b in kw["system"] if "cache_control" in b]
    for m in kw["messages"]:
        c = m["content"] if isinstance(m["content"], list) else []
        out += [x["cache_control"] for x in c if isinstance(x, dict) and "cache_control" in x]
    return out + ([kw["cache_control"]] if "cache_control" in kw else [])


def test_system_is_two_hour_blocks_shared_part_first_and_reads_the_same(brain):
    blocks = brain.system_blocks()
    assert [b["cache_control"] for b in blocks] == [HOUR, HOUR]
    assert "".join(b["text"] for b in blocks) == brain.system()          # the model reads the same text
    assert blocks[0]["text"] == brain._stable_system() and "Lisbon" not in blocks[0]["text"]
    assert "Lisbon" in blocks[1]["text"] and blocks[1]["text"].startswith("\n\n")
    kw = brain.request_kwargs()
    assert kw["system"] == blocks and kw["cache_control"] == {"type": "ephemeral"}
    assert breakpoints(kw) == [HOUR, HOUR, {"type": "ephemeral"}]       # at most 4; an hour before 5 minutes


def test_volatile_context_stays_out_of_the_cached_prefix(brain):
    turn(brain, "what time is it?")
    kw = brain.request_kwargs()
    cached = json.dumps(kw["tools"]) + json.dumps(kw["system"])
    assert "14:05" not in cached and "Figma" not in cached              # time and screen go in the user turn
    assert kw["messages"][-1]["content"][0]["text"] == CONTEXT


def test_two_turns_share_a_byte_identical_prefix_up_to_the_last_breakpoint(brain):
    turn(brain, "hello")
    first = json.loads(json.dumps(brain.request_kwargs(), default=str))
    reply(brain, "Hi.")
    turn(brain, "what's the weather?")
    second = json.loads(json.dumps(brain.request_kwargs(), default=str))
    assert json.dumps(first["tools"]) == json.dumps(second["tools"])
    assert json.dumps(first["system"]) == json.dumps(second["system"])
    n = len(first["messages"])
    assert json.dumps(second["messages"][:n]) == json.dumps(first["messages"])


def test_a_new_conversation_after_learning_keeps_tools_and_the_shared_block(brain):
    turn(brain, "hello")
    before = brain.request_kwargs()
    brain.memory.add("user", "Favourite dinner is chicken pilaf.")
    brain._system_cache, brain.history = None, []
    turn(brain, "good morning")
    after = brain.request_kwargs()
    assert json.dumps(before["tools"]) == json.dumps(after["tools"])
    assert before["system"][0] == after["system"][0]                    # read from the cache
    assert before["system"][1] != after["system"][1] and "pilaf" in after["system"][1]["text"]


def test_a_prompt_that_does_not_start_with_the_shared_part_stays_one_block(brain):
    brain._system_cache = "An older prompt."
    assert brain.system_blocks() == [{"type": "text", "text": "An older prompt.", "cache_control": HOUR}]


def openrouter_payload(b, model="anthropic/claude-haiku-5.5"):
    a = chat_completions.ChatCompletions("openrouter", "https://openrouter.ai/api/v1", "k")
    return a.payload(model, wire.normalize(b.request_kwargs()))


def test_claude_on_openrouter_gets_the_same_system_blocks_and_a_moving_breakpoint(brain):
    turn(brain, "open notes")
    brain.history += [{"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "open_app",
                                                         "input": {"name": "Notes"}}]},
                      {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "opened"}]}]
    p = openrouter_payload(brain)
    sys_msg = p["messages"][0]
    assert [x["cache_control"] for x in sys_msg["content"]] == [HOUR, HOUR]
    assert "".join(x["text"] for x in sys_msg["content"]) == brain.system()
    assert p["cache_control"] == {"type": "ephemeral"}              # OpenRouter puts it on the last block: the tool result
    assert p["messages"][-1]["role"] == "tool"
    assert "cache_control" not in json.dumps(p["messages"][1:])       # history bytes never change between turns


def test_claude_on_openrouter_two_turns_share_the_prefix(brain):
    turn(brain, "hello")
    first = openrouter_payload(brain)
    reply(brain, "Hi.")
    turn(brain, "and now?")
    second = openrouter_payload(brain)
    assert json.dumps(first["tools"]) == json.dumps(second["tools"])
    n = len(first["messages"])
    assert json.dumps(second["messages"][:n]) == json.dumps(first["messages"])


def test_other_models_on_openrouter_get_the_plain_system_text(brain):
    turn(brain, "hello")
    p = openrouter_payload(brain, "google/gemini-3.1-flash-lite")
    assert p["messages"][0]["content"] == brain.system() and "cache_control" not in json.dumps(p)


def test_normalize_reads_system_blocks_like_the_messages_api():
    assert wire.system_text(["A", "\n\nB"]) == "A\n\nB"
    assert wire.system_text(["A", "B", ""]) == "A\n\nB"           # blocks without their own separator: a blank line
    r = wire.normalize({"system": [{"type": "text", "text": "A"}, {"type": "text", "text": "\n\nB"}], "messages": []})
    assert r["system"] == "A\n\nB" and r["system_parts"] == ["A", "\n\nB"]
    assert wire.normalize({"system": "S", "messages": []})["system_parts"] == ["S"]


# ------------------------------------------------------------------ OpenAI and OpenRouter: one cache for one prefix
from novakit.brain.providers import responses as responses_mod  # noqa: E402


def openai_payload(b, model="gpt-6-luna"):
    return responses_mod.Responses("https://api.openai.com/v1", "k").payload(model, wire.normalize(b.request_kwargs()))


def test_openai_gets_a_prompt_cache_key_and_a_breakpoint_after_the_shared_part(brain):
    turn(brain, "hello")
    p = openai_payload(brain)
    assert p["prompt_cache_key"].startswith("nova-") and len(p["prompt_cache_key"]) <= 64
    dev = p["input"][0]
    assert dev["role"] == "developer" and "instructions" not in p
    assert dev["content"][0]["prompt_cache_breakpoint"] == {"mode": "explicit"}
    assert "Lisbon" not in dev["content"][0]["text"] and "Lisbon" in dev["content"][1]["text"]
    assert "".join(x["text"] for x in dev["content"]) == brain.system()
    assert "prompt_cache_breakpoint" not in json.dumps(p["input"][1:])     # the implicit one caches the conversation


def test_openai_before_5_6_keeps_instructions_and_only_the_key():
    assert responses_mod.explicit_breakpoints("gpt-6-luna") and responses_mod.explicit_breakpoints("gpt-5.6-sol")
    assert not responses_mod.explicit_breakpoints("gpt-5.5") and not responses_mod.explicit_breakpoints("gpt-5.4-mini")
    assert not responses_mod.explicit_breakpoints("o4-mini")
    r = wire.normalize({"system": [{"type": "text", "text": "A"}, {"type": "text", "text": "\n\nB"}],
                        "messages": [{"role": "user", "content": "hi"}]})
    p = responses_mod.Responses("https://api.openai.com/v1", "k").payload("gpt-5.5", r)
    assert p["instructions"] == "A\n\nB" and "prompt_cache_breakpoint" not in json.dumps(p) and p["prompt_cache_key"]


def test_openai_two_turns_and_a_new_conversation_share_the_prefix(brain):
    turn(brain, "hello")
    first = openai_payload(brain)
    reply(brain, "Hi.")
    turn(brain, "and now?")
    second = openai_payload(brain)
    assert json.dumps(first["tools"]) == json.dumps(second["tools"])
    n = len(first["input"])
    assert json.dumps(second["input"][:n]) == json.dumps(first["input"])
    brain.memory.add("user", "Favourite dinner is chicken pilaf.")
    brain._system_cache, brain.history = None, []
    turn(brain, "good morning")
    third = openai_payload(brain)
    assert third["input"][0]["content"][0] == first["input"][0]["content"][0]
    assert third["prompt_cache_key"] == first["prompt_cache_key"]


def test_openrouter_session_follows_the_shared_prefix_not_the_conversation(brain):
    turn(brain, "hello")
    a = openrouter_payload(brain, "google/gemini-3.1-flash-lite")
    brain.memory.add("user", "Favourite dinner is chicken pilaf.")
    brain._system_cache, brain.history = None, []
    turn(brain, "good morning")
    b = openrouter_payload(brain, "google/gemini-3.1-flash-lite")
    c = openrouter_payload(brain)
    assert a["session_id"] == b["session_id"] and a["session_id"].startswith("nova-")
    assert c["session_id"] != b["session_id"]                          # another model: another cache
    assert "Lisbon" not in a["session_id"]


# ------------------------------------------------------------------ fast mode only where the model takes it
def test_fast_mode_is_sent_only_to_models_that_take_it(brain):
    brain.args.fast = True
    assert brain.request_kwargs()["speed"] == "fast"                    # claude-opus-5-5
    brain.args.model = "claude-haiku-5-5"                              # the API refuses speed here with a 400
    assert "speed" not in brain.request_kwargs()
    brain.args.model, brain.args.fast = "claude-opus-5-5", False
    assert "speed" not in brain.request_kwargs()
