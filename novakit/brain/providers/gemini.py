"""Google Gemini streamGenerateContent (SSE), with function calling.

Ported from Freefall providers/gemini.py: the same lowest-latency thinking setting per model family,
and the same one-time retry without thinkingConfig when a request is refused with HTTP 400 before
any output. Tool schemas go as parametersJsonSchema (full JSON Schema). Gemini 3 hands back a
thought signature with each function call that must be returned with it on the next turn; Nova keeps
those beside the call id (never inside the history, which stays provider-neutral).
"""
from __future__ import annotations

import re
from collections import OrderedDict
from typing import Iterator

from .http import ProviderError, redact, sse_json
from .wire import SearchOff, new_tool_id, result_text, schema_clean, search_refused, search_source, tool_names
from .wire import with_search_fallback

_SIGNATURES: "OrderedDict[str, str]" = OrderedDict()
_MAX_SIGNATURES = 2000

# Google Search grounding (the googleSearch tool) runs on Google's side. With Nova's function tools in the same
# request, Gemini 3 and later need toolConfig.includeServerSideToolInvocations and the VALIDATED calling mode
# (AUTO is refused), and the search's toolCall and toolResponse parts must go back, signatures and all, before
# a function call of the same turn (_SERVER_PARTS, keyed by that call's id). Billing: per search query, the first
# 5,000 a month free on Gemini 3+, then $14 per 1,000 (aistudio.google.com/docs/google-search, 17 Dec 2026).
_SERVER_PARTS: "OrderedDict[str, list]" = OrderedDict()
SEARCH_QUOTA_HOLD_S = 3600      # a 429 on a search request: the search quota is used up, ask without it for an hour


def default_thinking(model: str) -> dict | None:
    """Freefall: 2.x Flash thinkingBudget 0; 3.x Flash (except 3.8) minimal; 4.x and 3.8 Flash low;
    Pro models keep their defaults."""
    m = re.search(r"gemini-(\d+)(?:\.(\d+))?", model)
    major = int(m.group(1)) if m else 2
    minor = int(m.group(2)) if m and m.group(2) is not None else 0
    if major >= 4:
        if any(tag in model for tag in ("live", "image", "tts", "embedding", "decision")):
            return None
        return {"thinkingLevel": "low"}
    if "flash" not in model:
        return None
    if major < 3:
        return {"thinkingBudget": 0}
    if major == 3 and minor >= 8:
        return {"thinkingLevel": "low"}
    return {"thinkingLevel": "minimal"}


def _remember(tid: str, sig: str) -> None:
    _SIGNATURES[tid] = sig
    while len(_SIGNATURES) > _MAX_SIGNATURES:
        _SIGNATURES.popitem(last=False)


def _remember_server_parts(tid: str, parts: list) -> None:
    _SERVER_PARTS[tid] = list(parts)
    while len(_SERVER_PARTS) > _MAX_SIGNATURES:
        _SERVER_PARTS.popitem(last=False)


def grounding_sources(meta: dict) -> tuple[str, list[dict]]:
    """(first query, sources) of a candidate's groundingMetadata."""
    queries = meta.get("webSearchQueries") or []
    found = [search_source((c.get("web") or {}).get("title"), (c.get("web") or {}).get("uri"))
             for c in meta.get("groundingChunks") or [] if isinstance(c, dict) and (c.get("web") or {}).get("uri")]
    return str(queries[0] if queries else ""), found


def to_contents(req: dict) -> list[dict]:
    names = tool_names(req["messages"])
    contents: list[dict] = []
    for m in req["messages"]:
        role = "model" if m["role"] == "assistant" else "user"
        parts: list[dict] = []
        tail: list[dict] = []
        for b in m["content"]:
            if b["type"] == "text" and b["text"]:
                parts.append({"text": b["text"]})
            elif b["type"] == "image":
                if b.get("data"):
                    parts.append({"inline_data": {"mime_type": b.get("mime", "image/jpeg"), "data": b["data"]}})
                elif b.get("url"):
                    parts.append({"text": f"[image: {b['url']}]"})
            elif b["type"] == "tool_use":
                parts += _SERVER_PARTS.get(b["id"], [])     # the search that ran before this call, as sent
                p: dict = {"functionCall": {"name": b["name"], "args": b["input"]}}
                if b["id"] and not str(b["id"]).startswith("toolu_"):
                    p["functionCall"]["id"] = b["id"]
                sig = _SIGNATURES.get(b["id"])
                if sig:
                    p["thoughtSignature"] = sig
                parts.append(p)
            elif b["type"] == "tool_result":
                name = names.get(b["tool_use_id"], "tool")
                key = "error" if b["is_error"] else "result"
                fr: dict = {"name": name, "response": {key: result_text(b["content"])}}
                if b["tool_use_id"] and not str(b["tool_use_id"]).startswith("toolu_"):
                    fr["id"] = b["tool_use_id"]     # an id Gemini gave the call goes back with its answer
                parts.append({"functionResponse": fr})
                tail += [{"inline_data": {"mime_type": p.get("mime", "image/jpeg"), "data": p["data"]}}
                         for p in b["content"] if p["type"] == "image" and p.get("data")]
        parts += tail
        if not parts:
            continue
        if contents and contents[-1]["role"] == role:
            contents[-1]["parts"] += parts
        else:
            contents.append({"role": role, "parts": parts})
    return contents


def build_payload(req: dict, thinking: dict | None) -> dict:
    """The request. req["web_search"] adds Google Search grounding (its options have nothing Gemini takes: no
    site lists or location; the city is in the context line the model reads)."""
    gen: dict = {"maxOutputTokens": req["max_tokens"], "temperature": 0.2 if req.get("temperature") is None
                 else req["temperature"]}
    if thinking:
        gen["thinkingConfig"] = dict(thinking)
    if req.get("json_schema"):            # a structured answer: plain JSON, no fences
        gen["responseMimeType"] = "application/json"
    payload: dict = {"contents": to_contents(req), "generationConfig": gen}
    if req["system"]:
        payload["systemInstruction"] = {"parts": [{"text": req["system"]}]}
    search = bool(req.get("web_search"))
    if search:
        payload["tools"] = [{"googleSearch": {}}]
    if req["tools"]:
        payload["tools"] = payload.get("tools", []) + [{"functionDeclarations": [
            {"name": t["name"], "description": t["description"], "parametersJsonSchema": schema_clean(t["input_schema"])}
            for t in req["tools"]]}]
        tc = req.get("tool_choice")
        cfg: dict | None = None
        if isinstance(tc, dict) and tc.get("type") in ("any", "tool"):
            cfg = {"mode": "ANY"}
            if tc.get("type") == "tool":
                cfg["allowedFunctionNames"] = [tc.get("name")]
        if search:
            payload["toolConfig"] = {"includeServerSideToolInvocations": True,
                                     "functionCallingConfig": cfg or {"mode": "VALIDATED"}}
        elif cfg:
            payload["toolConfig"] = {"functionCallingConfig": cfg}
    return payload


def usage_event(usage: dict) -> tuple:
    """("usage", input, output, cache_read, 0) in the Messages sense: promptTokenCount includes the tokens read
    from the implicit cache (cachedContentTokenCount); Gemini charges no separate write."""
    read = int(usage.get("cachedContentTokenCount") or 0)
    prompt = usage.get("promptTokenCount")
    if prompt is not None:
        prompt = max(0, int(prompt) - read)
    return ("usage", prompt, usage.get("candidatesTokenCount"), read, 0)


def _search_hold(err: ProviderError):
    """How long to keep search off after `err` (wire.with_search_fallback): an hour on a 429 (the search quota
    is per project and day, and a plain request still goes through), this run when search is refused."""
    if err.status == 429:
        return SEARCH_QUOTA_HOLD_S
    return None if search_refused(err) else False


FINISH = {"STOP": "end_turn", "MAX_TOKENS": "max_tokens", "SAFETY": "refusal", "RECITATION": "refusal",
          "PROHIBITED_CONTENT": "refusal", "BLOCKLIST": "refusal", "SPII": "refusal"}


class Gemini:
    def __init__(self, base_url: str, key: str | None, thinking="auto"):
        self.base_url, self._key, self.thinking_opt = base_url.rstrip("/"), key, thinking
        self.search_held = SearchOff()      # models whose search was refused or out of quota

    def stream(self, model: str, req: dict) -> Iterator[tuple]:
        if not self._key:
            raise ProviderError("no Gemini API key", 401)
        model = model.removeprefix("models/")
        return with_search_fallback(lambda r: self._run(model, r), req, model, self.search_held, "gemini",
                                    hold_for=_search_hold)

    def _run(self, model: str, req: dict) -> Iterator[tuple]:
        thinking = default_thinking(model) if self.thinking_opt == "auto" else self.thinking_opt
        url = f"{self.base_url}/models/{model}:streamGenerateContent?alt=sse"
        headers = {"x-goog-api-key": self._key, "content-type": "application/json"}
        secrets = (self._key,)
        payload = build_payload(req, thinking)
        retried = False
        while True:
            yielded = False
            finish = None
            made_call = False
            server: list = []           # this reply's search parts (toolCall, toolResponse), for a call after them
            sid = ""
            try:
                for ev in sse_json(url, headers=headers, payload=payload, secrets=secrets):
                    if "error" in ev:
                        err = ev["error"] if isinstance(ev["error"], dict) else {}
                        detail = redact(str(err.get("message") or ""), secrets)[:200]
                        raise ProviderError(f"Gemini error: {err.get('status', 'unknown')}" +
                                            (f": {detail}" if detail else ""), int(err.get("code") or 500))
                    for cand in ev.get("candidates", []):
                        for part in (cand.get("content") or {}).get("parts", []):
                            if part.get("toolCall") or part.get("toolResponse"):
                                server.append(part)         # Google ran it; sent back as is before a call
                                tc = part.get("toolCall")
                                if tc and not sid:
                                    sid = str(tc.get("id") or "") or "gsearch_" + new_tool_id()[6:]
                                    queries = (tc.get("args") or {}).get("queries") or [""]
                                    yielded = True
                                    yield ("search", sid, str(queries[0]))
                                continue
                            if part.get("thought"):
                                continue
                            fc = part.get("functionCall")
                            if fc:
                                tid = fc.get("id") or new_tool_id()
                                if server:
                                    _remember_server_parts(tid, server)
                                if part.get("thoughtSignature"):
                                    _remember(tid, part["thoughtSignature"])
                                yielded = made_call = True
                                args = fc.get("args")
                                yield ("tool", tid, fc.get("name") or "", args if isinstance(args, dict) else {})
                                continue
                            text = part.get("text")
                            if text:
                                if not yielded:
                                    yielded = not retried or not text.isspace()
                                yield ("text", text)
                        meta = cand.get("groundingMetadata")
                        if isinstance(meta, dict) and (meta.get("webSearchQueries") or meta.get("groundingChunks")):
                            query, found = grounding_sources(meta)
                            sid = sid or "gsearch_" + new_tool_id()[6:]
                            yield ("search_done", sid, query, found)
                        if cand.get("finishReason"):
                            finish = cand["finishReason"]
                    usage = ev.get("usageMetadata")
                    if usage:
                        yield usage_event(usage)
            except ProviderError as exc:
                if not yielded and not retried and exc.status == 400 and payload["generationConfig"].pop(
                        "thinkingConfig", None) is not None:
                    retried = True
                    continue
                raise
            if retried and yielded:
                self.thinking_opt = None
            yield ("stop", "tool_use" if made_call else FINISH.get(finish or "STOP", "end_turn"))
            return
