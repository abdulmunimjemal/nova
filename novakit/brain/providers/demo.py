"""The Demo model: a scripted model for a first look (Freefall providers/fake.py and the "Demo"
provider in app/Sources/FreefallCore/BrainLaunch.swift).

Freefall's Demo model needs no key, makes no network call and never acts: its script is replayed in
a dry run only, so nothing on the screen is ever clicked or typed. Nova has no dry-run switch on its
direct path, so the Demo model here is safe by construction instead: it answers with scripted text
and never returns a tool call, so the brain has nothing to run. Everything else matches Freefall:
the reply streams in small chunks like a real model (fake.py chunk=7), and the wording comes from
ModelChoice.swift (demoNotice) and OnboardingAgentStep.swift (demoLine, the "Just looking?" button).

The client speaks the same shapes as the SDK client the brain uses: `.beta.messages.stream(**kw)`
as a context manager yielding content_block_start / _delta / _stop events with get_final_message(),
and `.messages.create(...)` / `.beta.messages.create(...)` returning a message with `.content`
blocks (compaction, reflection, checks). A create() that asks for structured JSON (output_config
format json_schema: reflection, the proactive checks) gets a refusal, which those callers already
treat as "nothing to do", so the Demo model never writes made-up memories or decisions.
"""
from __future__ import annotations

import re
from typing import Iterator

from .wire import CompatClient, CompatStream, normalize

NAME = "demo"
MODEL = "demo"
CHUNK = 7          # Freefall FakeProvider chunk

# Wording (Freefall ModelChoice.swift demoNotice).
# Freefall's Demo shows a plan and where it would act; Nova's Demo only answers, so the lines say that.
TAG = "Demo model"
NOTICE = ("This is the Demo model. It is a scripted demo: it answers, but it never clicks or types. "
          "Pick a real model to get work done.")

FIRST_REPLY = ("This is the Demo model, a scripted demo with no key and no network. {heard}"
               "I never click or type, so nothing on your screen changes. "
               "To get real work done, pick a real model in Settings, under Provider and model.")
LATER_REPLY = ("Demo model here. {heard}This is a scripted reply: I never click or type. "
               "Pick a real model in Settings to get work done.")
BACKGROUND_REPLY = "This is the Demo model. It gives scripted replies only and never acts."

_ECHO_MAX = 160


def heard(req: dict) -> str:
    """What the user said last, short and plain, for the reply to echo back; "" when there is nothing
    plain to echo (notices and context blocks start with "[", long blocks are screen text)."""
    for m in reversed(req.get("messages") or []):
        if m.get("role") != "user":
            continue
        texts = [b.get("text") or "" for b in m.get("content") or [] if b.get("type") == "text"]
        for t in reversed(texts):
            t = " ".join(t.split())
            if not t or t.startswith(("[", "(")):
                continue
            if len(t) > _ECHO_MAX:
                return ""
            return t.replace('"', "'")
        return ""
    return ""


def reply_text(req: dict) -> str:
    """The scripted reply for one conversation turn: an introduction first, a shorter line after."""
    said = heard(req)
    echo = f'You said: "{said}". ' if said else ""
    earlier = any(m.get("role") == "assistant" for m in req.get("messages") or [])
    return (LATER_REPLY if earlier else FIRST_REPLY).format(heard=echo)


def wants_json(kw: dict) -> bool:
    oc = kw.get("output_config")
    fmt = oc.get("format") if isinstance(oc, dict) else None
    return isinstance(fmt, dict) and fmt.get("type") == "json_schema"


def chunks(text: str, size: int = CHUNK) -> list[str]:
    return [text[i:i + size] for i in range(0, len(text), size)]


class DemoAdapter:
    """Turns a request into the internal events CompatStream reads: text pieces, usage, stop.
    Never a ("tool", ...) event. No network, no key, no state between calls."""

    def events(self, kw: dict, background: bool = False) -> Iterator[tuple]:
        if background and wants_json(kw):
            yield ("usage", 0, 0)
            yield ("stop", "refusal")       # callers treat a refusal as "nothing to do"
            return
        req = normalize(kw)
        text = BACKGROUND_REPLY if background else reply_text(req)
        for piece in chunks(text):
            yield ("text", piece)
        yield ("usage", 0, max(1, len(text) // 4))
        yield ("stop", "end_turn")

    def stream(self, model: str, req: dict) -> Iterator[tuple]:
        """The adapter interface the other providers share (an already normalized request)."""
        text = reply_text(req)
        for piece in chunks(text):
            yield ("text", piece)
        yield ("usage", 0, max(1, len(text) // 4))
        yield ("stop", "end_turn")


class DemoClient(CompatClient):
    """The Demo model behind the SDK client shapes. The model id sent is always "demo"."""

    scripted = True

    def __init__(self):
        super().__init__(DemoAdapter(), lambda requested: MODEL, NAME)

    def _open(self, kw: dict, background: bool = False) -> CompatStream:
        return CompatStream(self.adapter.events(kw, background), MODEL)


def client() -> DemoClient:
    return DemoClient()


def is_demo(name: str | None) -> bool:
    return re.sub(r"\s+", " ", str(name or "")).strip().lower() in (NAME, "demo model")


__all__ = ["NAME", "MODEL", "TAG", "NOTICE",
           "DemoAdapter", "DemoClient", "client", "is_demo", "reply_text", "heard"]
