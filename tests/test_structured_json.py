"""Structured answers (reflection, proactive checks) reach every provider as a JSON request, and a fenced or
prefixed JSON answer still parses (17 Dec: 76 reflections failed on OpenRouter because the format was dropped)."""
import pytest

from novakit.brain.providers import wire
from novakit.brain.providers.chat_completions import ChatCompletions
from novakit.brain.providers import gemini, responses

SCHEMA = {"type": "object", "properties": {"title": {"type": "string"}}}
KW = {"messages": [{"role": "user", "content": "hi"}], "max_tokens": 50,
      "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}}}


def test_the_schema_survives_normalizing():
    assert wire.normalize(KW)["json_schema"] == SCHEMA
    assert wire.normalize({"messages": [], "max_tokens": 5})["json_schema"] is None


def test_each_adapter_asks_for_json():
    req = wire.normalize(KW)
    cc = ChatCompletions("openrouter", "https://openrouter.ai/api/v1", "k")
    p = cc.payload("google/gemini-3.1-flash-lite", req, reasoning="omit")
    assert p["response_format"]["json_schema"]["schema"] == SCHEMA
    assert gemini.build_payload(req, None)["generationConfig"]["responseMimeType"] == "application/json"
    r = responses.Responses.__new__(responses.Responses)
    r.effort = ""
    assert r.payload("gpt-5-mini", req)["text"]["format"]["schema"] == SCHEMA


@pytest.mark.parametrize("text", ['{"title": "a"}', '```json\n{"title": "a"}\n```', 'Here it is:\n{"title": "a"}'])
def test_loads_json_takes_what_models_write(text):
    assert wire.loads_json(text) == {"title": "a"}


def test_loads_json_rejects_prose():
    with pytest.raises(ValueError):
        wire.loads_json("I could not do that.")
