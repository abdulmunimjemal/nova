"""OpenAI Chat Completions streaming: OpenRouter, and any other server that speaks /v1/chat/completions.

Ported from Freefall providers/openai_compatible.py, openrouter.py, deepseek.py and vercel.py: the
same headers, payload extras and thinking switches, with Nova's tools sent as function tools and
streamed tool calls returned as tool_use blocks.
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Iterator

from .http import ProviderError, redact, sse_json
from .wire import SearchOff, data_url, prefix_key, result_text, schema_clean, search_source, system_text
from .wire import with_search_fallback
from novakit.core import paths

TEMPERATURE = 0.2   # Freefall build_payload
# What another server may refuse, and what it is sent instead, one after the other; after the last, nothing.
INSTEAD = {"reasoning_effort": ({"reasoning_effort": "none"}, {"reasoning_effort": "low"}), "temperature": (), "stream_options": (),
           "tool_choice": (), "max_tokens": ("max_completion_tokens",)}

# OpenRouter reasoning, per model. "off" ({enabled: false}) keeps the first word fast, but some models refuse it
# with HTTP 400 "Reasoning is mandatory for this endpoint and cannot be disabled" (Sonnet 5.5, Opus 5.5,
# Gemini 3.6 Flash and 3.5 Flash Lite, measured 16 Dec 2026). Nova then asks again once at "minimal" effort, then
# without the field, and remembers what worked (REASONING_MEMO) so later calls go right the first time.
# provider.reasoning overrides it: one mode for every model, or "model=mode" pairs separated by commas.
REASONING_MODES = ("off", "minimal", "low", "medium", "high", "omit")
SORTS = ("auto", "latency", "throughput", "price")
REASONING_MEMO = paths.data_dir() / "openrouter-reasoning.json"
_memo_lock = threading.Lock()
_memo: dict | None = None
_memo_path: Path | None = None


def _memo_load() -> dict:
    global _memo, _memo_path
    if _memo is None or _memo_path != REASONING_MEMO:
        _memo_path = REASONING_MEMO
        try:
            data = json.loads(REASONING_MEMO.read_text())
            _memo = {str(k): str(v) for k, v in data.items() if v in REASONING_MODES} if isinstance(data, dict) else {}
        except (OSError, ValueError):
            _memo = {}
    return _memo


def learned_reasoning(model: str) -> str | None:
    with _memo_lock:
        return _memo_load().get(model)


def learn_reasoning(model: str, mode: str) -> None:
    """Remember the reasoning mode `model` accepts (a small JSON file in Nova's data folder)."""
    with _memo_lock:
        memo = _memo_load()
        if memo.get(model) == mode:
            return
        memo[model] = mode
        try:
            REASONING_MEMO.parent.mkdir(parents=True, exist_ok=True)
            tmp = REASONING_MEMO.with_suffix(".tmp")
            tmp.write_text(json.dumps(memo, indent=1, sort_keys=True))
            tmp.replace(REASONING_MEMO)
        except OSError:
            pass


def parse_reasoning(text: str) -> dict:
    """provider.reasoning -> {model or "*": mode}. "minimal" applies to every model; "a/b=minimal, c/d=off" to
    those models. Unknown modes are dropped (novakit/settings refuses them before they get here)."""
    out: dict = {}
    for part in str(text or "").split(","):
        part = part.strip()
        if not part:
            continue
        model, _, mode = part.rpartition("=")
        mode = mode.strip().lower()
        if mode in REASONING_MODES:
            out[model.strip() or "*"] = mode
    return out


def reasoning_field(mode: str) -> dict | None:
    if mode == "omit":
        return None
    if mode == "off":
        return {"enabled": False}
    return {"effort": mode}


def next_reasoning(mode: str, err: ProviderError) -> str | None:
    """The mode to try after `err`, or None when the error is not about reasoning."""
    if err.status != 400:
        return None
    low = str(err).lower()
    if mode == "off" and "reasoning" in low and ("mandatory" in low or "cannot be disabled" in low
                                                 or "required" in low):
        return "minimal"
    if mode not in ("off", "omit") and ("reasoning" in low or "effort" in low):
        return "omit"
    return None


def route_sort(sort: str, model: str) -> str:
    """The provider.sort to send. "auto" (the default) is latency, except for anthropic/* models: their prompt cache
    lives with one serving company, and OpenRouter's own routing keeps a conversation there. Measured 16 Dec 2026
    (Haiku 5.5, a warm-up then two turns): with latency routing the turns hopped between Anthropic, Bedrock and
    Azure and 4 of 7 turns missed the cache; with OpenRouter's routing 6 of 6 read it."""
    if sort != "auto":
        return sort
    return "" if model.startswith("anthropic/") else "latency"


def cache_breakpoints(messages: list[dict], parts: list[str] | None = None) -> list[dict]:
    """Prompt caching for anthropic/* on OpenRouter: an hour-long breakpoint after each system block, as on the
    direct path (Brain.system_blocks: the part every conversation shares, then this conversation's part; Anthropic
    caches tools and system together, in that order). The conversation itself is cached by the request's top-level
    cache_control (payload), which OpenRouter puts on the last block, tool results included, so every tool round
    reads the rounds before it. A request that marks blocks of its own (a meeting's transcript) goes without that."""
    out = [dict(m) for m in messages]
    for m in out:
        if m["role"] == "system" and isinstance(m.get("content"), str):
            texts = [p for p in parts or [] if p]
            if not 1 < len(texts) <= 2 or system_text(texts) != m["content"]:
                texts = [m["content"]]
            m["content"] = [{"type": "text", "text": t, "cache_control": {"type": "ephemeral", "ttl": "1h"}}
                            for t in texts]
            break
    return out


def to_messages(req: dict, marks: bool = False) -> list[dict]:
    """marks: the provider knows cache_control."""
    out: list[dict] = []
    if req["system"]:
        out.append({"role": "system", "content": req["system"]})
    for m in req["messages"]:
        if m["role"] == "assistant":
            text = "".join(b["text"] for b in m["content"] if b["type"] == "text")
            calls = [{"id": b["id"], "type": "function",
                      "function": {"name": b["name"], "arguments": json.dumps(b["input"])}}
                     for b in m["content"] if b["type"] == "tool_use"]
            msg: dict = {"role": "assistant", "content": text or None}
            if calls:
                msg["tool_calls"] = calls
            out.append(msg)
            continue
        parts: list[dict] = []
        images_after: list[dict] = []
        for b in m["content"]:
            if b["type"] == "tool_result":
                out.append({"role": "tool", "tool_call_id": b["tool_use_id"],
                            "content": ("Error: " if b["is_error"] else "") + result_text(b["content"])})
                images_after += [p for p in b["content"] if p["type"] == "image"]
            elif b["type"] == "text":
                parts.append({k: b[k] for k in ("type", "text", *(("cache_control",) * marks)) if k in b})
            elif b["type"] == "image":
                parts.append({"type": "image_url", "image_url": {"url": data_url(b)}})
        if images_after:
            # Tool messages carry text only: screenshots from tools follow as a user message.
            parts = [{"type": "text", "text": "[images from the tool results above]"}] + \
                [{"type": "image_url", "image_url": {"url": data_url(p)}} for p in images_after] + parts
        if parts:
            if all(p["type"] == "text" and "cache_control" not in p for p in parts):
                out.append({"role": "user", "content": "\n".join(p["text"] for p in parts)})
            else:
                out.append({"role": "user", "content": parts})
    return out


def to_tools(tools: list[dict]) -> list[dict]:
    return [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                               "parameters": schema_clean(t["input_schema"])}} for t in tools]


def tool_choice(tc) -> object | None:
    if not isinstance(tc, dict):
        return None
    t = tc.get("type")
    if t == "auto":
        return "auto"
    if t == "any":
        return "required"
    if t == "none":
        return "none"
    if t == "tool":
        return {"type": "function", "function": {"name": tc.get("name")}}
    return None


def usage_event(usage: dict) -> tuple:
    """("usage", input, output, cache_read, cache_write) in the Messages sense: input excludes the cached part
    (Chat Completions counts it inside prompt_tokens; OpenRouter reports cached_tokens and cache_write_tokens)."""
    det = usage.get("prompt_tokens_details") or {}
    read = int(det.get("cached_tokens") or 0)
    write = int(det.get("cache_write_tokens") or 0)
    prompt = usage.get("prompt_tokens")
    if prompt is not None:
        prompt = max(0, int(prompt) - read - write)
    cost = usage.get("cost")                    # OpenRouter says what the request took, in dollars
    return ("usage", prompt, usage.get("completion_tokens"), read, write, *(() if cost is None else (float(cost),)))


# OpenRouter's web search, a server tool the model calls when it needs the web (the older "web" plugin searched
# on every request, and is deprecated). engine auto: the model's own company's search where OpenRouter uses it by
# default (OpenAI, Anthropic, Perplexity, xAI), Exa otherwise, $0.007 a search (Exa auto, measured 17 Dec 2026:
# about one second). Docs: openrouter.ai/docs/guides/features/server-tools/web-search.
SEARCH_RESULTS = 5


def search_tool(ws: dict, model: str) -> dict:
    """The openrouter:web_search tool for the request's search options (wire.search_options)."""
    params: dict = {"max_results": SEARCH_RESULTS}
    claude = model.startswith("anthropic/")
    if claude:
        params["max_uses"] = int(ws.get("max_uses") or 3)      # forwarded only to Anthropic's own search
    if ws.get("allowed_domains"):
        params["allowed_domains"] = list(ws["allowed_domains"])
    elif ws.get("blocked_domains"):
        params["excluded_domains"] = list(ws["blocked_domains"])
    loc = dict(ws.get("user_location") or {})
    if claude:
        loc.pop("country", None)        # Anthropic's search refuses some codes (AE among them) and fails the turn
    if loc:
        params["user_location"] = {"type": "approximate", **loc}
    return {"type": "openrouter:web_search", "parameters": params}


def citation_sources(annotations) -> list[dict]:
    out = []
    for a in annotations or []:
        c = (a or {}).get("url_citation") if isinstance(a, dict) else None
        if isinstance(c, dict) and c.get("url"):
            out.append(search_source(c.get("title"), c["url"]))
    return out


FINISH = {"stop": "end_turn", "tool_calls": "tool_use", "function_call": "tool_use", "length": "max_tokens",
          "content_filter": "refusal"}


class ChatCompletions:
    """One adapter for every Chat Completions vendor; vendor-specific bits are switched by `vendor`."""

    def __init__(self, vendor: str, base_url: str, key: str | None, *, think: bool = False,
                 reasoning_effort: str = "", app_title: str = "Nova", sort: str = "", reasoning: str = ""):
        self.vendor, self.base_url, self._key = vendor, base_url.rstrip("/"), key
        self.think = think
        self.reasoning_effort = reasoning_effort.strip()
        self.app_title = app_title
        s = (sort or "").strip().lower()
        self.sort = s if s in SORTS else ""        # OpenRouter provider.sort; empty = OpenRouter's own routing
        self.reasoning_overrides = parse_reasoning(reasoning)
        self.changed: dict[str, dict] = {}         # model -> {a parameter this server refused: what it gets instead}
        self.tried: dict[tuple, list] = {}
        self.search_held = SearchOff()             # models whose web search was refused (asked again without it)

    def reasoning_mode(self, model: str) -> str:
        """The reasoning mode for `model` on OpenRouter: the setting, else what Nova learned, else off."""
        o = self.reasoning_overrides
        return o.get(model) or o.get("*") or learned_reasoning(model) or "off"

    def headers(self) -> dict:
        h = {"content-type": "application/json"}
        if self._key:
            h["authorization"] = f"Bearer {self._key}"
        if self.vendor == "openrouter":
            h["x-title"] = self.app_title
        return h

    def payload(self, model: str, req: dict, reasoning: str | None = None) -> dict:
        marks = self.vendor == "openrouter" and model.startswith("anthropic/")
        p: dict = {"model": model, "messages": to_messages(req, marks), "stream": True, "max_tokens": req["max_tokens"],
                   "temperature": TEMPERATURE if req.get("temperature") is None else req["temperature"],
                   "stream_options": {"include_usage": True}}
        if req["tools"]:
            p["tools"] = to_tools(req["tools"])
            tc = tool_choice(req.get("tool_choice"))
            p["tool_choice"] = tc or "auto"
        if req.get("json_schema"):        # a structured answer: the provider holds the model to the shape
            p["response_format"] = {"type": "json_schema",
                                    "json_schema": {"name": "answer", "strict": False, "schema": req["json_schema"]}}
        if self.vendor == "openrouter" and req.get("web_search"):
            p["tools"] = p.get("tools", []) + [search_tool(req["web_search"], model)]
        if self.vendor == "openrouter":
            sort = route_sort(self.sort, model)
            if not self.think:     # keep latency low: no reasoning tokens unless asked or required
                field = reasoning_field(reasoning or self.reasoning_mode(model))
                if field is not None:
                    p["reasoning"] = field
            p["usage"] = {"include": True}
            if sort:
                p["provider"] = {"sort": sort}
            p["session_id"] = prefix_key(model, req)    # sticky from the first request: the prefix stays in one cache
            if marks:
                p["messages"] = cache_breakpoints(p["messages"], req.get("system_parts"))
                if not any("cache_control" in b for m in req["messages"] for b in m["content"]):
                    p["cache_control"] = {"type": "ephemeral"}
        elif self.reasoning_effort:
            p["reasoning_effort"] = self.reasoning_effort
        for name, change in self.changed.get(model, {}).items():
            p.pop(name, None)
            p.update(change)
        return p

    def stream(self, model: str, req: dict) -> Iterator[tuple]:
        if not self.base_url:
            raise ProviderError(f"no base URL for {self.vendor}")
        if self.vendor != "openrouter":
            return self._run(model, dict(req, web_search=None))     # no web search on this provider's side
        return with_search_fallback(lambda r: self._run(model, r), req, model, self.search_held, self.vendor)

    def _run(self, model: str, req: dict) -> Iterator[tuple]:
        """One request; on OpenRouter a model that refuses the reasoning mode is asked again (at most twice,
        always before anything was streamed) and the mode that worked is remembered."""
        if self.vendor != "openrouter" or self.think:
            yield from self._adapting(model, req)
            return
        first = mode = self.reasoning_mode(model)
        while True:
            started = False
            try:
                for ev in self._once(model, req, mode):
                    started = True
                    yield ev
            except ProviderError as e:
                nxt = None if started else next_reasoning(mode, e)
                if nxt is None:
                    raise
                mode = nxt
                continue
            if mode != first:
                learn_reasoning(model, mode)
            return

    def _adapting(self, model: str, req: dict) -> Iterator[tuple]:
        """Servers differ in the parameters they take. One that names the parameter it refuses is asked again with the next
        thing in INSTEAD, always before anything was streamed, and what it took is remembered."""
        while True:
            started = False
            try:
                for ev in self._once(model, req, None):
                    started = True
                    yield ev
                return
            except ProviderError as e:
                if started or e.status not in (400, 422) or not self._change(model, str(e), self.payload(model, req)):
                    raise

    def _change(self, model: str, error: str, sent: dict) -> bool:
        """Put right the parameter that `error` names. False: it names none, or there is nothing left to try."""
        done = self.changed.setdefault(model, {})
        for name, options in INSTEAD.items():
            if not re.search(rf"\b{name}\b", error):
                continue
            left = [{o: sent.get(name)} if isinstance(o, str) else o for o in options]
            left = [o for o in left if o.get(name) != sent.get(name, "") and o not in self.tried.get((model, name), [])]
            if left:
                done[name] = left[0]
                self.tried.setdefault((model, name), []).extend([left[0], {name: sent.get(name)}])
                return True
            if name in sent:
                done[name] = {}
                return True
        return False

    def _once(self, model: str, req: dict, reasoning: str | None) -> Iterator[tuple]:
        calls: dict[int, dict] = {}
        finish = None
        secrets = (self._key,) if self._key else ()
        searching = bool(req.get("web_search"))
        sid, got_data, waits = "", False, 0     # the search under way, whether the reply had begun, waits seen
        for ev in sse_json(f"{self.base_url}/chat/completions", headers=self.headers(),
                           payload=self.payload(model, req, reasoning), secrets=secrets, comments=searching):
            if "_comment" in ev:
                # OpenRouter keeps the stream open with these while it waits, about every 0.4 s. After the reply has
                # begun, or from the second one on before it (a plain reply waits at most one),
                # the wait is the web search running: say so now and speak what was said before it.
                waits += "PROCESSING" in str(ev["_comment"]).upper()
                if not sid and waits and (got_data or waits >= 2):
                    sid = "srch_" + os.urandom(8).hex()
                    yield ("search", sid, "")
                continue
            got_data = True
            if "error" in ev:
                err = ev["error"]
                msg = err.get("message", "") if isinstance(err, dict) else str(err)
                code = err.get("code") if isinstance(err, dict) else None
                raise ProviderError(f"{self.vendor} error: {redact(str(msg), secrets)[:200]}",
                                    code if isinstance(code, int) else 500)
            for choice in ev.get("choices") or []:
                delta = choice.get("delta") or {}
                found = citation_sources(delta.get("annotations")) if searching else []
                if found:
                    if not sid:     # results came without a wait: the search still splits the text around it
                        sid = "srch_" + os.urandom(8).hex()
                        yield ("search", sid, "")
                    yield ("search_done", sid, "", found)
                text = delta.get("content")
                if text:
                    yield ("text", text)
                for tc in delta.get("tool_calls") or []:
                    idx = int(tc.get("index", len(calls)))
                    slot = calls.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                    slot["id"] = slot["id"] or tc.get("id") or ""
                    fn = tc.get("function") or {}
                    slot["name"] += fn.get("name") or ""
                    slot["arguments"] += fn.get("arguments") or ""
                if choice.get("finish_reason"):
                    finish = choice["finish_reason"]
            usage = ev.get("usage")
            if usage:
                yield usage_event(usage)
        for _, c in sorted(calls.items()):
            if not c["name"]:
                continue
            try:
                args = json.loads(c["arguments"]) if c["arguments"].strip() else {}
            except json.JSONDecodeError:
                args = {}
            yield ("tool", c["id"] or None, c["name"], args if isinstance(args, dict) else {})
        yield ("stop", "tool_use" if any(c["name"] for c in calls.values()) else FINISH.get(finish or "stop", "end_turn"))
