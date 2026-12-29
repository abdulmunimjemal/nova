"""The default provider's adapter: Anthropic's own API through its SDK. What each of its models takes lives here and
nowhere else (Claude API docs, 17 Dec 2026): a model outside these lists gets the plain request, which every model
takes, because the others refuse a field they do not know with a 400."""
from __future__ import annotations

from novakit.model.port import ModelCaps, SDKShapedPort

# thinking {"type": "disabled"} at Nova's effort (low): used when provider.think is off
NO_THINK_MODELS = {"claude-haiku-5-5", "claude-opus-5", "claude-opus-4-8", "claude-opus-4-7", "claude-sonnet-5"}
# progress notes between tool calls (thinking display "updates")
UPDATES_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-2", "claude-fable-5-1", "claude-fable-5",
                  "claude-mythos-5-2", "claude-mythos-5-1"}
FALLBACK_MODELS = {"claude-opus-5-5", "claude-opus-5", "claude-fable-5-1", "claude-fable-5-2"}
# speed "fast" on a plain request; any other model refuses it ("does not support the speed parameter")
FAST_MODELS = {"claude-opus-5-5", "claude-fable-5-2", "claude-mythos-5-2"}


class AnthropicPort(SDKShapedPort):
    def caps(self, model: str) -> ModelCaps:
        return ModelCaps(thinking_off=model in NO_THINK_MODELS, thinking_updates=model in UPDATES_MODELS,
                         fallbacks=model in FALLBACK_MODELS, fast_mode=model in FAST_MODELS, web_search=True, cache=True)
