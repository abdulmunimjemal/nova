"""The model calls of one meeting and what they cost."""
from __future__ import annotations

import threading
from dataclasses import dataclass, field

from novakit.brain.decide.decide import quiet_thinking
from novakit.brain.providers.wire import loads_json

# Dollars per million tokens (in, out, cache write, cache read), for a provider that does not say what a call took.
PRICES = {"haiku-5-5": (0.10, 0.50, 0.125, 0.01), "sonnet-5-5": (2, 10, 2.5, 0.10), "opus-5-5": (4, 20, 5, 0.20)}
LONG_PROMPT, LONG_TIMES = 100_000, {"haiku-5-5": 5}
SEARCH_USD = 0.01


# The shapes of answers to a schema: every field is required and nothing else is allowed.
TEXT, BOOL, INT = {"type": "string"}, {"type": "boolean"}, {"type": "integer"}


def obj(**props) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def arr(items: dict) -> dict:
    return {"type": "array", "items": items}


IDS = arr(INT)


@dataclass
class Reply:
    text: str = ""
    data: dict | None = None                       # the answer to a schema
    sources: list = field(default_factory=list)    # web pages: {title, url}
    prompt_tokens: int = 0
    cached_tokens: int = 0
    stopped: bool = False                          # nobody wants it any more: text is what came so far


def price(model: str, u, searches: int = 0) -> float | None:
    """What one call took in dollars; None when nobody knows."""
    if getattr(u, "cost", None) is not None:
        return float(u.cost)
    name = next((k for k in PRICES if k in model.replace(".", "-")), None)
    if name is None:
        return None
    fresh, out, write, read = u.input_tokens, u.output_tokens, u.cache_creation_input_tokens or 0, u.cache_read_input_tokens or 0
    a, b, w, r = PRICES[name]
    times = LONG_TIMES.get(name, 1) if fresh + write + read > LONG_PROMPT else 1
    return (fresh * a + out * b + write * w + read * r) * times / 1e6 + searches * SEARCH_USD


class Model:
    """client_fn, vendor_fn, fast_fn and smart_fn are Nova's own: the provider and both models stay swappable."""

    def __init__(self, client_fn, vendor_fn, fast_fn, smart_fn):
        self.client_fn, self.vendor_fn, self.fast_fn, self.smart_fn = client_fn, vendor_fn, fast_fn, smart_fn
        self.usd, self.calls = 0.0, 0                  # a call nobody can price counts as free
        self._lock = threading.Lock()

    def ask(self, system, content, *, smart: bool = False, schema: dict | None = None, effort: str = "", tools=None,
            max_tokens: int = 700, on_text=None, wanted=lambda: True, timeout: float = 30.0) -> Reply:
        """One request, read as it comes: on_text(all text so far). When wanted() turns false it stops. Errors are the
        provider's own exceptions."""
        model = (self.smart_fn if smart else self.fast_fn)()
        direct = (self.vendor_fn() or "anthropic") == "anthropic"
        extra = quiet_thinking(model) if direct and not effort else {}
        config = dict(extra.pop("output_config", {}))
        if effort:
            config["effort"] = effort
        if schema:
            config["format"] = {"type": "json_schema", "schema": schema}
        if config:
            extra["output_config"] = config
        if tools:
            extra["tools"] = tools
        kw = dict(model=model, max_tokens=max_tokens, system=system, timeout=timeout,
                  messages=[{"role": "user", "content": content}], **extra)
        m, text, stopped = self.client_fn().messages, "", False
        with (m.stream(**kw) if direct else m.create(stream=True, **kw)) as s:
            for piece in s.text_stream:
                text += piece
                if not wanted():
                    stopped = True
                    break
                if on_text:
                    on_text(text)
            if stopped:
                return Reply(text=text, stopped=True)
            last = s.get_final_message()
        self._count(model, last)
        pages = [src for w in getattr(last, "web_searches", None) or [] for src in w["sources"]]
        u = last.usage
        cached = u.cache_read_input_tokens or 0
        return Reply(text=text.strip(), data=loads_json(text) if schema else None, sources=pages or _pages(last),
                     prompt_tokens=u.input_tokens + cached + (u.cache_creation_input_tokens or 0), cached_tokens=cached)

    def charge(self, store, mid: int) -> None:
        """Adds what these calls cost to a kept meeting, if it is still there."""
        if self.usd and (row := store.get(mid)):
            store.update(mid, cost_usd=round(row["cost_usd"] + self.usd, 4))

    def _count(self, model: str, last) -> None:
        use = getattr(last.usage, "server_tool_use", None)
        usd = price(model, last.usage, getattr(use, "web_search_requests", 0) or 0)
        with self._lock:
            self.calls += 1
            self.usd += usd or 0.0


def _pages(message) -> list[dict]:
    """The pages a direct answer cites, each once."""
    out = {}
    for b in message.content:
        for c in getattr(b, "citations", None) or []:
            if getattr(c, "url", None):
                out[c.url] = {"title": getattr(c, "title", "") or c.url, "url": c.url}
    return list(out.values())
