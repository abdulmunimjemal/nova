"""OpenAI Responses API, streamed (Freefall providers/openai_responses.py), with function tools.

store=false as in Freefall: nothing is kept on OpenAI's side between turns; the whole conversation
is sent each time, as with every other provider.
"""
from __future__ import annotations

import json
import re
from typing import Iterator

from .http import ProviderError, safe_error_text, sse_json
from .wire import SearchOff, data_url, prefix_key, result_text, schema_clean, search_source, system_text
from .wire import with_search_fallback


def to_input(req: dict) -> list[dict]:
    items: list[dict] = []
    for m in req["messages"]:
        if m["role"] == "assistant":
            text = "".join(b["text"] for b in m["content"] if b["type"] == "text")
            if text:
                items.append({"role": "assistant", "content": [{"type": "output_text", "text": text}]})
            for b in m["content"]:
                if b["type"] == "tool_use":
                    items.append({"type": "function_call", "call_id": b["id"], "name": b["name"],
                                  "arguments": json.dumps(b["input"])})
            continue
        parts: list[dict] = []
        images_after: list[dict] = []
        for b in m["content"]:
            if b["type"] == "tool_result":
                items.append({"type": "function_call_output", "call_id": b["tool_use_id"],
                              "output": ("Error: " if b["is_error"] else "") + result_text(b["content"])})
                images_after += [p for p in b["content"] if p["type"] == "image"]
            elif b["type"] == "text":
                parts.append({"type": "input_text", "text": b["text"]})
            elif b["type"] == "image":
                parts.append({"type": "input_image", "image_url": data_url(b)})
        if images_after:
            parts = [{"type": "input_text", "text": "[images from the tool results above]"}] + \
                [{"type": "input_image", "image_url": data_url(p)} for p in images_after] + parts
        if parts:
            items.append({"role": "user", "content": parts})
    return items


def explicit_breakpoints(model: str) -> bool:
    """GPT-5.6 and later take explicit prompt cache breakpoints (prompt_cache_breakpoint); earlier models cache only
    implicitly (developers.openai.com prompt caching guide, 17 Dec 2026)."""
    m = re.match(r"gpt-(\d+)(?:\.(\d+))?(?![\d.])", (model or "").strip().lower())
    return bool(m) and (int(m.group(1)), int(m.group(2) or 0)) >= (5, 6)


def to_tools(tools: list[dict]) -> list[dict]:
    return [{"type": "function", "name": t["name"], "description": t["description"],
             "parameters": schema_clean(t["input_schema"]), "strict": False} for t in tools]


def search_tool(ws: dict) -> dict:
    """OpenAI's own web search (the Responses web_search tool) for the request's search options: $10 per 1,000
    searches plus the search content at the model's token price (developers.openai.com, 17 Dec 2026)."""
    tool: dict = {"type": "web_search"}
    loc = dict(ws.get("user_location") or {})
    if loc:
        tool["user_location"] = {"type": "approximate", **loc}
    if ws.get("allowed_domains"):
        tool["filters"] = {"allowed_domains": list(ws["allowed_domains"])}
    elif ws.get("blocked_domains"):
        tool["filters"] = {"blocked_domains": list(ws["blocked_domains"])}
    return tool


def search_sources(item: dict) -> tuple[str, list[dict]]:
    """(query, sources) of a finished web_search_call item."""
    action = item.get("action") or {}
    query = action.get("query") or next(iter(action.get("queries") or []), "") or ""
    found = [search_source(x.get("title") or x.get("name"), x.get("url"))
             for x in action.get("sources") or [] if isinstance(x, dict) and x.get("url")]
    return str(query), found


def usage_event(usage: dict) -> tuple:
    """("usage", input, output, cache_read, cache_write) in the Messages sense: input without the cached part.
    OpenAI counts reads (cached_tokens) and, from GPT-5.6 on, writes (cache_write_tokens) inside input_tokens."""
    det = usage.get("input_tokens_details") or {}
    read = int(det.get("cached_tokens") or 0)
    write = int(det.get("cache_write_tokens") or 0)
    inp = usage.get("input_tokens")
    if inp is not None:
        inp = max(0, int(inp) - read - write)
    return ("usage", inp, usage.get("output_tokens"), read, write)


def _event_reason(event: dict) -> str:
    err = event.get("error")
    if not isinstance(err, dict):
        response = event.get("response")
        err = (response.get("error") or response.get("incomplete_details")) if isinstance(response, dict) else None
    if not isinstance(err, dict):
        return ""
    text = safe_error_text(json.dumps({"error": err}), limit=200)
    return f": {text}" if text else ""


class Responses:
    def __init__(self, base_url: str, key: str | None, *, effort: str = "", vendor: str = "openai"):
        self.base_url, self._key, self.effort, self.vendor = base_url.rstrip("/"), key, effort, vendor
        self.no_effort: set[str] = set()    # models that refused the effort: asked without it
        self.search_held = SearchOff()      # models whose web search was refused (asked again without it)

    def payload(self, model: str, req: dict) -> dict:
        body = {"model": model, "input": to_input(req), "stream": True, "store": False,
                "max_output_tokens": req["max_tokens"], "prompt_cache_key": prefix_key(model, req)}
        if req.get("json_schema"):        # a structured answer: the provider holds the model to the shape
            body["text"] = {"format": {"type": "json_schema", "name": "answer", "strict": False,
                                       "schema": req["json_schema"]}}
        parts = [p for p in req.get("system_parts") or [] if p]
        if len(parts) == 2 and explicit_breakpoints(model) and system_text(parts) == req["system"]:
            # The system prompt as a developer message (what instructions are), with a cache breakpoint after the
            # part every conversation shares: a new conversation reads tools and that part from the cache.
            body["input"] = [{"role": "developer", "content": [
                {"type": "input_text", "text": parts[0], "prompt_cache_breakpoint": {"mode": "explicit"}},
                {"type": "input_text", "text": parts[1]}]}] + body["input"]
        elif req["system"]:
            body["instructions"] = req["system"]
        if req["tools"]:
            body["tools"] = to_tools(req["tools"])
            tc = req.get("tool_choice")
            if isinstance(tc, dict) and tc.get("type") == "tool":
                body["tool_choice"] = {"type": "function", "name": tc.get("name")}
            elif isinstance(tc, dict) and tc.get("type") == "any":
                body["tool_choice"] = "required"
        if req.get("web_search"):
            body["tools"] = body.get("tools", []) + [search_tool(req["web_search"])]
            body["max_tool_calls"] = int(req["web_search"].get("max_uses") or 3)    # built-in tool calls only
            body["include"] = ["web_search_call.action.sources"]
        if self.effort and model not in self.no_effort:
            body["reasoning"] = {"effort": self.effort}
        return body

    def stream(self, model: str, req: dict) -> Iterator[tuple]:
        if not self._key:
            raise ProviderError("no OpenAI API key", 401)
        return with_search_fallback(lambda r: self._fitting(model, r), req, model, self.search_held, self.vendor)

    def _fitting(self, model: str, req: dict) -> Iterator[tuple]:
        """Not every model takes every effort: one that refuses is asked again at its own, before anything was streamed."""
        try:
            yield from self._run(model, req)
        except ProviderError as e:
            if e.status != 400 or "reasoning.effort" not in str(e) or not self.effort or model in self.no_effort:
                raise
            self.no_effort.add(model)
            yield from self._run(model, req)

    def _run(self, model: str, req: dict) -> Iterator[tuple]:
        secrets = (self._key,)
        calls: dict[str, dict] = {}
        order: list[str] = []
        stop = "end_turn"
        saw = False
        last_search = ""
        for event in sse_json(f"{self.base_url}/responses", headers={"authorization": f"Bearer {self._key}",
                                                                     "content-type": "application/json"},
                              payload=self.payload(model, req), secrets=secrets):
            saw = True
            kind = event.get("type")
            if kind == "response.output_text.delta":
                yield ("text", event.get("delta") or "")
            elif kind == "response.output_item.added":
                item = event.get("item") or {}
                if item.get("type") == "web_search_call":       # runs on OpenAI's side
                    last_search = item.get("id") or "ws"
                    yield ("search", last_search, "")
                if item.get("type") == "function_call":
                    iid = item.get("id") or item.get("call_id")
                    calls[iid] = {"call_id": item.get("call_id"), "name": item.get("name") or "",
                                  "arguments": item.get("arguments") or ""}
                    order.append(iid)
            elif kind == "response.function_call_arguments.delta":
                c = calls.get(event.get("item_id"))
                if c is not None:
                    c["arguments"] += event.get("delta") or ""
            elif kind == "response.output_item.done":
                item = event.get("item") or {}
                if item.get("type") == "web_search_call":
                    last_search = item.get("id") or last_search or "ws"
                    query, found = search_sources(item)
                    yield ("search_done", last_search, query, found)
                elif item.get("type") == "message" and last_search:
                    cited = [search_source(a.get("title"), a.get("url")) for c in item.get("content") or []
                             for a in (c.get("annotations") or []) if isinstance(a, dict) and a.get("url")]
                    if cited:
                        yield ("search_done", last_search, "", cited)
                if item.get("type") == "function_call":
                    iid = item.get("id") or item.get("call_id")
                    c = calls.setdefault(iid, {"call_id": item.get("call_id"), "name": "", "arguments": ""})
                    if iid not in order:
                        order.append(iid)
                    c["name"] = item.get("name") or c["name"]
                    c["arguments"] = item.get("arguments") or c["arguments"]
                    try:
                        args = json.loads(c["arguments"]) if c["arguments"].strip() else {}
                    except json.JSONDecodeError:
                        args = {}
                    c["sent"] = True
                    yield ("tool", c["call_id"], c["name"], args if isinstance(args, dict) else {})
            elif kind == "response.completed":
                usage = (event.get("response") or {}).get("usage") or {}
                yield usage_event(usage)
                break
            elif kind == "response.incomplete":
                stop = "max_tokens"
                break
            elif kind == "response.refusal.done":
                stop = "refusal"
            elif kind in ("error", "response.failed"):
                raise ProviderError(f"OpenAI Responses: {kind}" + _event_reason(event), 500)
        if not saw:
            raise ProviderError("the OpenAI stream sent no events", None)
        if any(c.get("sent") for c in calls.values()):
            stop = "tool_use"
        yield ("stop", stop)
