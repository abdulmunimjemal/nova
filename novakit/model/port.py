"""The boundary between Nova's agent and whatever model answers it.

The agent sends one request, in the Messages shape it keeps its history in (system, messages, tools, settings), and
reads back ModelEvents. What a model can take (thinking switched off, spoken progress notes, a server-side fallback,
fast mode) is its ModelCaps, filled in by the adapter that knows that provider; the agent never names a model. A
failure is a ModelError whose kind says what kind of problem it is; the provider's own exception stays on it as
`cause` for the key and account checks that read its details.

Events, in the order a reply streams:

    start       index, name        a text or thinking block begins (the first output of a reply)
    text        index, text        a piece of the reply
    thinking    index, text        a piece of spoken progress notes
    tool_start  index, id, name    a tool call begins
    tool_delta  index, text        a piece of that call's input, as JSON text
    tool        index, id, name, input, block    the call is complete (block: the call, as the history keeps it)
    search      index, id, name    the provider started its own web search
    stop        text, message      the reply ended: text is the stop reason, message the whole reply with usage
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterator, Literal, Protocol
import threading

Kind = Literal["start", "text", "thinking", "tool_start", "tool_delta", "tool", "search", "stop"]
ErrorKind = Literal["auth", "quota", "rate", "network", "refused", "bad_request", "server"]


@dataclass(frozen=True)
class ModelEvent:
    kind: Kind
    index: int | None = None
    text: str = ""
    id: str = ""
    name: str = ""
    input: dict | None = None
    block: Any = None
    message: Any = None


@dataclass(frozen=True)
class ModelCaps:
    """What one model takes. thinking_off: thinking can be switched off at Nova's effort; thinking_updates: progress
    notes between tool calls; fallbacks: the provider's own fallback model; fast_mode: the fast speed setting;
    web_search: the provider's own web search; cache: prompt caching."""
    thinking_off: bool = False
    thinking_updates: bool = False
    fallbacks: bool = False
    fast_mode: bool = False
    web_search: bool = False
    cache: bool = False


class ModelError(Exception):
    """A model request that failed. status: the HTTP status when there was one; cause: the provider's exception."""

    def __init__(self, kind: ErrorKind, message: str = "", status: int | None = None, cause: BaseException | None = None):
        super().__init__(message or kind)
        self.kind, self.status, self.cause = kind, status, cause


class ModelPort(Protocol):
    def caps(self, model: str) -> ModelCaps: ...

    def stream(self, request: dict, cancel: threading.Event | None = None) -> Iterator[ModelEvent]: ...


def error_kind(status: int | None, message: str = "") -> ErrorKind:
    """The kind of a failed request from its HTTP status (None: it never got an answer)."""
    low = (message or "").lower()
    if status is None:
        return "network"
    if status == 429:
        return "quota" if "quota" in low else "rate"
    if status == 402 or "credit balance" in low:
        return "quota"
    if status in (401, 403):
        return "auth"
    if status >= 500:
        return "server"
    return "bad_request"


def from_sdk(e: BaseException) -> ModelError | None:
    """The SDK's exception (also what the compatibility client raises for other providers) as a ModelError; None for
    anything that is not a failed request (a bug, a missing key: those keep their own type)."""
    import anthropic
    if isinstance(e, anthropic.APIConnectionError):
        return ModelError("network", str(e), None, e)
    if isinstance(e, anthropic.APIStatusError):
        msg = str(getattr(e, "message", "") or e)
        return ModelError(error_kind(e.status_code, msg), msg, e.status_code, e)
    return None


def sdk_events(stream) -> Iterator[ModelEvent]:
    """ModelEvents from a stream of the SDK's events (the SDK's own, or the compatibility client's), then stop."""
    for ev in stream:
        t, i = ev.type, getattr(ev, "index", None)
        if t == "content_block_start":
            b = ev.content_block
            if b.type == "tool_use":
                yield ModelEvent("tool_start", i, id=str(b.id), name=str(b.name))
            elif b.type == "server_tool_use":
                yield ModelEvent("search", i, id=str(getattr(b, "id", "") or ""), name=str(getattr(b, "name", "") or ""))
            else:
                yield ModelEvent("start", i, name=str(b.type))
        elif t == "content_block_delta":
            d = ev.delta
            if d.type == "text_delta":
                yield ModelEvent("text", i, text=d.text or "")
            elif d.type == "thinking_delta":
                yield ModelEvent("thinking", i, text=d.thinking or "")
            elif d.type == "input_json_delta":
                yield ModelEvent("tool_delta", i, text=d.partial_json or "")
        elif t == "content_block_stop":
            b = getattr(ev, "content_block", None)
            if b is not None and b.type == "tool_use":
                yield ModelEvent("tool", i, id=str(b.id), name=str(b.name),
                                 input=b.input if isinstance(b.input, dict) else {}, block=b)
    msg = stream.get_final_message()
    yield ModelEvent("stop", text=str(getattr(msg, "stop_reason", "") or ""), message=msg)


class SDKShapedPort:
    """An adapter over a client with the SDK's `beta.messages.stream` (the SDK itself, or the compatibility client
    that runs every other provider). Subclasses say what each model takes."""

    def __init__(self, client):
        self.client = client

    def caps(self, model: str) -> ModelCaps:
        return ModelCaps()

    def stream(self, request: dict, cancel: threading.Event | None = None) -> Iterator[ModelEvent]:
        try:
            with self.client.beta.messages.stream(**request) as s:
                for ev in sdk_events(s):
                    yield ev
                    if cancel is not None and cancel.is_set():
                        return
        except Exception as e:
            err = from_sdk(e)
            if err is None:
                raise
            raise err from e
