"""Nova's one internal message and tool format, and the client every adapter is wrapped in.

The internal format is the Messages shape Nova already keeps its history in: a system text, a list
of {"role", "content"} turns whose content blocks are text, image, tool_use and tool_result, and
tools as {"name", "description", "input_schema"}. `normalize()` turns a request (which may hold SDK
objects from earlier turns) into plain dicts; each adapter translates that to its wire and streams
back internal events:

    ("text", str)                      a piece of the reply
    ("tool", id, name, input_dict)     one complete tool call
    ("usage", input_tokens, output_tokens[, cache_read_tokens, cache_write_tokens[, dollars]])
    ("stop", reason)                   end_turn, tool_use, max_tokens or refusal
    ("search", id, query)              the provider started a web search on its side (query may be "")
    ("search_done", id, query, sources)   it finished: sources are [{"title", "url"}]

A web search runs on the provider's side, never in Nova: the request carries it as req["web_search"] (from
the Anthropic-shaped web_search server tool, see search_options) and each adapter turns it into its own search.

`CompatClient` turns those events into the same stream events and final message the current
brain reads (content_block_start / _delta / _stop, get_final_message()), so the Brain, compaction,
reflection and the proactive checks run unchanged on every provider. Provider errors become the
same exception classes the brain already handles.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
import time
import uuid
from types import SimpleNamespace
from typing import Any, Callable, Iterator

from .http import ProviderError
from novakit.core.log import log


# --------------------------------------------------------------------------- blocks
class Block(dict):
    """A content block that is both a plain dict (so any SDK can send it back as JSON) and an object
    with attributes (b.type, b.text, b.id, b.name, b.input), like the SDK's own blocks."""

    def __getattr__(self, k):
        if k.startswith("__"):
            raise AttributeError(k)
        return self.get(k)


def text_block(text: str) -> Block:
    return Block(type="text", text=text)


def tool_block(id: str, name: str, input: dict) -> Block:
    return Block(type="tool_use", id=id, name=name, input=input)


def _get(b: Any, k: str, default=None):
    if isinstance(b, dict):
        return b.get(k, default)
    return getattr(b, k, default)


def _plain_block(b: Any) -> dict | None:
    """One content block as a plain dict in the internal format, or None to drop it."""
    t = _get(b, "type")
    if t == "text":
        mark = _get(b, "cache_control")         # only a provider with cache breakpoints reads it
        return {"type": "text", "text": _get(b, "text") or "", **({"cache_control": mark} if mark else {})}
    if t == "image":
        src = _get(b, "source") or {}
        st = _get(src, "type")
        if st == "base64":
            return {"type": "image", "mime": _get(src, "media_type") or "image/jpeg", "data": _get(src, "data") or ""}
        if st == "url":
            return {"type": "image", "url": _get(src, "url")}
        return None
    if t == "tool_use":
        inp = _get(b, "input")
        return {"type": "tool_use", "id": _get(b, "id"), "name": _get(b, "name"),
                "input": inp if isinstance(inp, dict) else {}}
    if t == "tool_result":
        c = _get(b, "content")
        parts: list[dict] = []
        if isinstance(c, str):
            parts = [{"type": "text", "text": c}]
        elif isinstance(c, list):
            for x in c:
                p = _plain_block(x)
                if p and p["type"] in ("text", "image"):
                    parts.append(p)
        return {"type": "tool_result", "tool_use_id": _get(b, "tool_use_id"), "content": parts,
                "is_error": bool(_get(b, "is_error"))}
    if t == "document":
        src = _get(b, "source") or {}
        if _get(src, "type") == "text":
            return {"type": "text", "text": _get(src, "data") or ""}
        return None
    # thinking, redacted_thinking, server tool blocks: other providers cannot read them.
    return None


def normalize(kw: dict) -> dict:
    """A Messages-shaped request -> the internal request (plain dicts only)."""
    system = kw.get("system") or ""
    parts = [system] if isinstance(system, str) and system else []
    if isinstance(system, list):
        parts = [_get(b, "text") or "" for b in system if _get(b, "type") == "text"]
        system = system_text(parts)
    msgs = []
    for m in kw.get("messages") or []:
        role = _get(m, "role")
        c = _get(m, "content")
        blocks = [{"type": "text", "text": c}] if isinstance(c, str) else [p for p in (_plain_block(b) for b in c or []) if p]
        if blocks:
            msgs.append({"role": role, "content": blocks})
    tools = []
    web = None
    for t in kw.get("tools") or []:
        if isinstance(t, dict) and "input_schema" not in t and str(t.get("type") or "").startswith("web_search"):
            web = search_options(t)       # each adapter runs the provider's own search
            continue
        if not isinstance(t, dict) or "input_schema" not in t:
            continue   # other server tools (code execution) belong to one company only
        tools.append({"name": t["name"], "description": t.get("description") or "",
                      "input_schema": t.get("input_schema") or {"type": "object", "properties": {}}})
    oc = kw.get("output_config") if isinstance(kw.get("output_config"), dict) else {}
    effort = oc.get("effort")
    fmt = oc.get("format") if isinstance(oc.get("format"), dict) else {}
    schema = fmt.get("schema") if fmt.get("type") == "json_schema" else None   # structured answers (reflection)
    return {"system": system, "messages": msgs, "tools": tools, "max_tokens": int(kw.get("max_tokens") or 4096),
            "tool_choice": kw.get("tool_choice"), "effort": effort, "temperature": kw.get("temperature"),
            "web_search": web, "system_parts": parts, "json_schema": schema}


def loads_json(text: str):
    """A JSON answer as a model wrote it: plain, in a ```json fence, or with a line before it. Raises ValueError
    when there is no JSON object in it (76 reflections lost to fenced answers)."""
    t = (text or "").strip()
    try:
        return json.loads(t)
    except ValueError:
        pass
    m = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    if m:
        try:
            return json.loads(m.group(1))
        except ValueError:
            pass
    a, b = t.find("{"), t.rfind("}")
    if a >= 0 and b > a:
        return json.loads(t[a:b + 1])
    raise ValueError("no JSON object in the answer")


def ask_json(client, out: dict, schema: dict, **kw) -> dict:
    """One low-effort request answered as JSON in `schema`; its usage line goes into out["usage"]."""
    resp = client.messages.create(output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}}, **kw)
    out["usage"] = usage_line(getattr(resp, "usage", None))
    text = next((b.text for b in getattr(resp, "content", []) if getattr(b, "type", "") == "text"), "")
    return loads_json(text) or {}


def prefix_key(model: str, req: dict) -> str:
    """A short id for requests that share a cached prefix: the model, the tools and the first system block (the
    part every conversation shares). OpenAI routes by it (prompt_cache_key), OpenRouter keeps such requests on one
    serving company (session_id), so a new conversation finds the prefix in the same cache. A hash: no prompt text
    leaves in it."""
    parts = req.get("system_parts") or [req.get("system") or ""]
    h = hashlib.sha256()
    for piece in (model, json.dumps(req.get("tools") or [], sort_keys=True), parts[0] if parts else ""):
        h.update(piece.encode("utf-8", "replace") + b"\0")
    return "nova-" + h.hexdigest()[:24]


def system_text(parts: list[str]) -> str:
    """System blocks as one text, read the way the Messages API reads them: a block that starts with its own
    separator (Brain.system_blocks) follows on directly, any other is set off by a blank line. "system_parts"
    keeps the blocks, so an adapter with prompt cache breakpoints can put one between them."""
    out = ""
    for p in parts:
        if not p:
            continue
        out += p if not out or p[:1].isspace() else "\n\n" + p
    return out


def search_options(tool: dict) -> dict:
    """The web search server tool (Anthropic shape, novakit/settings/chat.web_search_tool) as plain options:
    max_uses, allowed_domains, blocked_domains and user_location (city level: city, region, country, timezone;
    never coordinates)."""
    loc = tool.get("user_location") or {}
    return {"max_uses": int(tool.get("max_uses") or 3),
            "allowed_domains": list(tool.get("allowed_domains") or []),
            "blocked_domains": list(tool.get("blocked_domains") or []),
            "user_location": {k: str(v) for k, v in loc.items()
                              if v and k in ("city", "region", "country", "timezone")}}


def search_source(title, url) -> dict:
    return {"title": str(title or ""), "url": str(url or "")}


_SEARCH_WORDS = re.compile(r"web.?search|server.?tool|google.?search|grounding|openrouter:|built.?in tool|"
                           r"tool.?type|function calling", re.I)


def search_refused(err: ProviderError) -> bool:
    """The provider refused the request because of its web search (a model without it, a setting it does not
    take): Nova asks again without search instead of failing the turn."""
    return err.status in (400, 404, 422) and bool(_SEARCH_WORDS.search(str(err)))


class SearchOff:
    """Which models had their web search refused, per adapter: off for `hold_s` (None: for this run), so a turn
    pays for the refusal once and later turns go straight to the model."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._until: dict[str, float] = {}
        self._clock = clock

    def off(self, model: str) -> bool:
        until = self._until.get(model)
        if until is None:
            return False
        if until and self._clock() >= until:
            del self._until[model]
            return False
        return True

    def hold(self, model: str, hold_s: float | None = None) -> None:
        self._until[model] = 0.0 if hold_s is None else self._clock() + hold_s


def with_search_fallback(run: Callable[[dict], Iterator[tuple]], req: dict, model: str, held: SearchOff,
                         vendor: str, hold_for: Callable[[ProviderError], float | None | bool] | None = None
                         ) -> Iterator[tuple]:
    """run(req) once; when it fails before anything streamed because of the web search, hold search off for
    the model and run again without it. hold_for(err): seconds to hold, None for this run, False when the
    error is not about search (default: search_refused, for this run)."""
    if not req.get("web_search") or held.off(model):
        yield from run(dict(req, web_search=None))
        return
    started = False
    try:
        for ev in run(req):
            started = True
            yield ev
        return
    except ProviderError as e:
        hold = (hold_for(e) if hold_for else (None if search_refused(e) else False))
        if started or hold is False:
            raise
        held.hold(model, hold)
        log(f"  (web search off for {vendor} {model} " + ("for this run" if hold is None else
            f"for {int(hold) // 60} minutes") + f": {str(e)[:160]})")
    yield from run(dict(req, web_search=None))


def tool_names(messages: list[dict]) -> dict[str, str]:
    """tool_use id -> tool name (Gemini and Chat Completions need the name next to a result)."""
    return {b["id"]: b["name"] for m in messages for b in m["content"] if b["type"] == "tool_use"}


def result_text(parts: list[dict]) -> str:
    return "\n".join(p["text"] for p in parts if p["type"] == "text") or ("(see image)" if parts else "(no output)")


def tool_args(raw: str) -> dict:
    """A streamed tool call's arguments; {} when there are none or they are not a JSON object."""
    try:
        args = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        return {}
    return args if isinstance(args, dict) else {}


def data_url(p: dict) -> str:
    return p.get("url") or f"data:{p.get('mime', 'image/jpeg')};base64,{p.get('data', '')}"


def schema_clean(schema: Any) -> Any:
    """A tool schema without keys some providers reject (strict-mode extras stay harmless elsewhere)."""
    if isinstance(schema, dict):
        return {k: schema_clean(v) for k, v in schema.items() if k not in ("$schema",)}
    if isinstance(schema, list):
        return [schema_clean(x) for x in schema]
    return schema


def new_tool_id() -> str:
    return "toolu_" + uuid.uuid4().hex[:24]


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def usage_line(usage: Any) -> str:
    """One log line for a reply's usage (an SDK usage object or CompatStream's): input tokens sent fresh, read from
    the prompt cache and written to it, and output tokens, so cache use can be checked per call in the log. Every
    provider reports the cached part (Anthropic, OpenRouter, OpenAI, Gemini); a missing field counts as 0."""
    def n(k):
        try:
            return int(_get(usage, k, 0) or 0)
        except (TypeError, ValueError):
            return 0
    if usage is None:
        return "tokens: not reported"
    fresh, read, write = n("input_tokens"), n("cache_read_input_tokens"), n("cache_creation_input_tokens")
    total = fresh + read + write
    share = f", {read * 100 // total}% from cache" if total else ""
    return (f"tokens: {total:,} in ({read:,} cached, {write:,} written, {fresh:,} fresh{share}), "
            f"{n('output_tokens'):,} out")


# --------------------------------------------------------------------------- errors
def _http_response(status: int, message: str):
    import httpx2
    req = httpx2.Request("POST", "https://provider.invalid/")
    return httpx2.Response(status, request=req, json={"error": {"message": message}})


def to_sdk_error(e: ProviderError) -> Exception:
    """A ProviderError -> the exception class the brain already handles."""
    import anthropic
    msg = str(e)
    st = e.status
    if st is None:
        import httpx2
        return anthropic.APIConnectionError(message=msg, request=httpx2.Request("POST", "https://provider.invalid/"))
    cls = {400: anthropic.BadRequestError, 401: anthropic.AuthenticationError, 403: anthropic.PermissionDeniedError,
           404: anthropic.NotFoundError, 429: anthropic.RateLimitError}.get(st)
    if cls is None:
        cls = anthropic.InternalServerError if st >= 500 else anthropic.APIStatusError
    if st == 402:   # out of credit: the brain treats it as an account problem and tries the next key
        return anthropic.BadRequestError(msg + " (credit balance)", response=_http_response(400, msg), body=None)
    return cls(msg, response=_http_response(st, msg), body=None)


# --------------------------------------------------------------------------- stream shim
def _ev(**k):
    return SimpleNamespace(**k)


class CompatStream:
    """Iterates SDK-shaped events from an adapter's internal events, and keeps the final message."""

    def __init__(self, events: Iterator[tuple], model: str):
        self._events = events
        self.model = model
        self.content: list[Block] = []
        self.stop_reason = None
        self.usage = SimpleNamespace(input_tokens=0, output_tokens=0, cache_read_input_tokens=0,
                                     cache_creation_input_tokens=0, cost=None)
        self.searches: dict[str, dict] = {}    # the provider's own web searches: id -> {"query", "sources"}
        self._done = False

    def __enter__(self):
        return self

    def __exit__(self, *a):
        close = getattr(self._events, "close", None)
        if close:
            try:
                close()
            except Exception:
                pass
        return False

    def __iter__(self):
        open_text = None
        try:
            for ev in self._events:
                kind = ev[0]
                if kind == "text":
                    if not ev[1]:
                        continue
                    if open_text is None:
                        open_text = text_block("")
                        self.content.append(open_text)
                        yield _ev(type="content_block_start", index=len(self.content) - 1,
                                  content_block=text_block(""))
                    open_text["text"] += ev[1]
                    yield _ev(type="content_block_delta", index=len(self.content) - 1,
                              delta=_ev(type="text_delta", text=ev[1]))
                elif kind == "tool":
                    if open_text is not None:
                        yield _ev(type="content_block_stop", index=len(self.content) - 1, content_block=open_text)
                        open_text = None
                    _, tid, name, inp = ev
                    b = tool_block(tid or new_tool_id(), name, inp if isinstance(inp, dict) else {})
                    self.content.append(b)
                    i = len(self.content) - 1
                    yield _ev(type="content_block_start", index=i, content_block=tool_block(b.id, name, {}))
                    yield _ev(type="content_block_delta", index=i,
                              delta=_ev(type="input_json_delta", partial_json=json.dumps(b.input)))
                    yield _ev(type="content_block_stop", index=i, content_block=b)
                elif kind in ("search", "search_done"):
                    # The provider searches on its side. The brain sees a server_tool_use start (it says "Let me
                    # see" and speaks any text so far) but the block never enters the history: other providers
                    # could not read it back. Queries and sources go on the final message (web_searches).
                    sid = str(ev[1] or "") or "srch_" + uuid.uuid4().hex[:20]
                    query = str(ev[2] or "") if len(ev) > 2 else ""
                    rec = self.searches.get(sid)
                    if rec is None:
                        rec = self.searches[sid] = {"query": query, "sources": []}
                        if kind == "search" or open_text is None:
                            if open_text is not None:
                                yield _ev(type="content_block_stop", index=len(self.content) - 1,
                                          content_block=open_text)
                                open_text = None
                            yield _ev(type="content_block_start", index=len(self.content),
                                      content_block=Block(type="server_tool_use", id=sid, name="web_search",
                                                          input={"query": query}))
                    if query:
                        rec["query"] = query
                    if kind == "search_done":
                        seen = {x["url"]: x for x in rec["sources"]}
                        for src in (ev[3] if len(ev) > 3 else None) or []:
                            if not src.get("url"):
                                continue
                            if src["url"] in seen:          # a citation may name a source the search listed bare
                                seen[src["url"]]["title"] = seen[src["url"]]["title"] or str(src.get("title") or "")
                                continue
                            seen[src["url"]] = search_source(src.get("title"), src["url"])
                            rec["sources"].append(seen[src["url"]])
                elif kind == "usage":
                    if ev[1] is not None:
                        self.usage.input_tokens = int(ev[1])
                    if ev[2] is not None:
                        self.usage.output_tokens = int(ev[2])
                    if len(ev) > 3:
                        self.usage.cache_read_input_tokens = int(ev[3] or 0)
                        self.usage.cache_creation_input_tokens = int(ev[4] or 0) if len(ev) > 4 else 0
                    if len(ev) > 5:
                        self.usage.cost = ev[5]         # what the provider says it took, in dollars
                elif kind == "stop":
                    self.stop_reason = ev[1]
        except ProviderError as e:
            raise to_sdk_error(e) from None
        if open_text is not None:
            yield _ev(type="content_block_stop", index=len(self.content) - 1, content_block=open_text)
        if self.stop_reason is None:
            self.stop_reason = "tool_use" if any(b.type == "tool_use" for b in self.content) else "end_turn"
        if self.stop_reason == "end_turn" and any(b.type == "tool_use" for b in self.content):
            self.stop_reason = "tool_use"
        self._done = True
        yield _ev(type="message_stop")

    @property
    def text_stream(self):
        for ev in self:
            if ev.type == "content_block_delta" and ev.delta.type == "text_delta":
                yield ev.delta.text

    def until_done(self):
        if not self._done:
            for _ in self:
                pass

    def get_final_message(self):
        self.until_done()
        return SimpleNamespace(id="msg_" + uuid.uuid4().hex[:20], type="message", role="assistant",
                               model=self.model, content=self.content, stop_reason=self.stop_reason,
                               usage=self.usage,
                               web_searches=[x for x in self.searches.values() if x["query"] or x["sources"]])


class CompatMessages:
    def __init__(self, owner: "CompatClient"):
        self._o = owner

    def stream(self, **kw) -> CompatStream:
        return self._o._open(kw)

    def create(self, **kw):
        if kw.pop("stream", False):
            return self._o._open(kw, background=True)
        s = self._o._open(kw, background=True)
        with s:
            return s.get_final_message()


def is_placeholder(model: str) -> bool:
    """True for a model id that only names Anthropic's own default, never a model this provider serves: empty, or
    an Anthropic API id like "claude-haiku-5-5" (OpenRouter and gateways write "anthropic/claude-haiku-5.5").
    Nova's background callers pass `background_model or args.model`, which is such an id unless the user
    picked a model for this provider."""
    m = (model or "").strip()
    return not m or (m.startswith("claude-") and "/" not in m)


class CompatClient:
    """Looks like the SDK client the brain uses (`.messages`, `.beta.messages`), runs any adapter.

    stream() is the conversation: it sends the provider setting's model (`model_for`), because the brain asks for its
    default model id by name, or the smart model when the brain names that one. create() is the background path (compaction, reflection, checks, the
    fast decision): it sends the model the caller names, so the decision runs on fast_model.model and not on the
    brain; a placeholder (is_placeholder) gets the configured background model (`bg_model_for`)."""

    def __init__(self, adapter, model_for: Callable[[str], str], vendor: str,
                 bg_model_for: Callable[[str], str] | None = None):
        self.adapter = adapter
        self.vendor = vendor
        self._model_for = model_for
        self._bg_model_for = bg_model_for or model_for
        self.messages = CompatMessages(self)
        self.beta = SimpleNamespace(messages=self.messages)
        self.lock = threading.Lock()

    def conversation_model(self) -> str:
        """The model the conversation (stream) sends."""
        return self._model_for("")

    def _open(self, kw: dict, background: bool = False) -> CompatStream:
        """`background`: create() calls (compaction, reflection, checks) may use a cheaper model."""
        requested = str(kw.get("model") or "").strip()
        if not is_placeholder(requested):
            model = requested                                  # named on purpose: the fast check, the smart model
        else:
            model = (self._bg_model_for if background else self._model_for)(requested)
        req = normalize(kw)
        try:
            events = self.adapter.stream(model, req)
        except ProviderError as e:
            raise to_sdk_error(e) from None
        return CompatStream(events, model)


class MissingKey(Exception):
    """The chosen provider needs an API key that is not set. The message names the fix and is meant to
    be said to the user as is (`spoken`)."""

    spoken = True

    def __init__(self, vendor: str, env: str, name: str):
        self.vendor, self.env = vendor, env
        super().__init__(f"No key for {name}. Add it with: nova key {vendor}, or set {env}.")


class MissingKeyClient:
    """Stands in for a client when no key exists: every call raises MissingKey (before anything is
    sent), so the brain can say exactly what to do instead of a generic server error."""

    def __init__(self, err: MissingKey):
        self.err = err
        self.messages = self
        self.beta = SimpleNamespace(messages=self)

    def stream(self, **kw):
        raise self.err

    def create(self, **kw):
        raise self.err


def now() -> float:
    return time.perf_counter()
