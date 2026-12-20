"""Context compaction: keep long working sessions fast and sharp.

When the conversation grows past a threshold, the older part is replaced by a structured summary
(goal, done, current state, decisions, open items, facts), the recent turns stay word for word,
and stale screen views and screenshots in what is kept are cleared (context rot: an old view of a
page that has since changed misleads the model). Runs in the background between turns; the swap
happens at the start of the next turn, so the user never waits for it.

Approach adapted from Hermes Agent's context compressor, Copyright (c) 2025 Nous Research, MIT
License: protect the recent tail, summarize the middle into a fixed template, never split a tool
call from its result.
"""
from __future__ import annotations

import json
import threading

from novakit.core import user as user_profile
from novakit.brain.providers import wire

PROMPT = """You compact the working memory of Nova, a voice assistant that controls {user}'s Mac.
Below is the older part of the conversation. Write a summary that lets Nova continue seamlessly.
Use exactly these headings, short lines, no filler:

GOAL: what {user} is trying to get done right now (and any larger goal)
DONE: what has been completed, with concrete values (names, emails, numbers, URLs, file names)
STATE: where things stand on screen (which app, page, form, what is filled, what is open)
DECISIONS: choices {user} made or preferences they stated
OPEN: what is still left to do, in order, and anything Nova promised
FACTS: details that may be needed again (account names, addresses, ids)
MISTAKES: anything that went wrong and how it was fixed or what to avoid

Write only what the conversation shows. Never include passwords or secrets."""


def estimate(history: list) -> int:
    """Rough token count of a message list (4 characters a token; images ~1600)."""
    n = 0
    for m in history:
        c = m.get("content")
        if isinstance(c, str):
            n += len(c) // 4
            continue
        for b in c or []:
            t = b.get("type") if isinstance(b, dict) else getattr(b, "type", "")
            if t == "image":
                n += 1600
            else:
                n += len(json.dumps(b if isinstance(b, dict) else b.model_dump(), default=str)) // 4
    return n


def _blk(b) -> dict:
    return b if isinstance(b, dict) else b.model_dump(exclude_none=True)


def transcript(msgs: list) -> str:
    out = []
    for m in msgs:
        c = m.get("content")
        blocks = [{"type": "text", "text": c}] if isinstance(c, str) else [_blk(b) for b in c or []]
        for b in blocks:
            t = b.get("type")
            if t == "text" and b.get("text", "").strip():
                who = user_profile.fill("{User}") if m["role"] == "user" else "Nova"
                out.append(f"{who}: {b['text'][:2500]}")
            elif t == "tool_use":
                out.append(f"(Nova used {b.get('name')}: {json.dumps(b.get('input'), default=str)[:400]})")
            elif t == "server_tool_use":       # the model's own web search (kept exactly in the history)
                out.append(f"(Nova searched the web: {json.dumps(b.get('input'), default=str)[:300]})")
            elif t == "web_search_tool_result":
                r = b.get("content")
                titles = [x.get("title", "") for x in r if isinstance(x, dict)] if isinstance(r, list) else []
                out.append(f"(search found: {'; '.join(titles)[:400] or 'nothing'})")
            elif t == "tool_result":
                r = b.get("content")
                txt = r if isinstance(r, str) else " ".join(x.get("text", "[image]") if isinstance(x, dict) else str(x)
                                                           for x in (r or []))
                out.append(f"(result: {str(txt)[:500]})")
    s = "\n".join(out)
    return s if len(s) < 120_000 else s[:30_000] + "\n...\n" + s[-90_000:]


def cut_point(history: list, keep: int = 6) -> int | None:
    """Index where the kept tail starts: a user message with plain text (never a tool result),
    so no tool call is separated from its result."""
    i = max(0, len(history) - keep)
    while i > 0:
        m = history[i]
        c = m.get("content")
        if m["role"] == "user" and not any(_blk(b).get("type") == "tool_result" for b in (c if isinstance(c, list) else [])):
            return i
        i -= 1
    return None


def clean_tail(tail: list) -> list:
    """Kept turns without thinking blocks (they belong to the old prefix) and without stale views."""
    out = []
    results = [j for j, m in enumerate(tail) if m["role"] == "user" and isinstance(m.get("content"), list)
               and any(_blk(b).get("type") == "tool_result" for b in m["content"])]
    fresh = set(results[-2:])
    for j, m in enumerate(tail):
        c = m.get("content")
        if not isinstance(c, list):
            out.append(m)
            continue
        blocks = []
        for b in (_blk(x) for x in c):
            t = b.get("type")
            if t in ("thinking", "redacted_thinking"):
                continue
            if t == "image" and j not in fresh:
                blocks.append({"type": "text", "text": "[old screenshot removed]"})
                continue
            if t == "tool_result" and j not in fresh:
                r = b.get("content")
                long = (isinstance(r, str) and len(r) > 600) or isinstance(r, list)
                if long:
                    b = {**b, "content": "[old screen view removed; read the app again if needed]"}
            blocks.append(b)
        if m["role"] == "assistant" and not blocks:
            blocks = [{"type": "text", "text": "(acted)"}]
        out.append({"role": m["role"], "content": blocks})
    return out


class Compactor:
    """Summarize in the background; apply between turns."""

    def __init__(self, client_factory, model_fn, threshold_fn, log=print):
        self.client_factory, self.model_fn, self.threshold_fn, self.log = client_factory, model_fn, threshold_fn, log
        self.running = False
        self.ready = None          # (cut index, prefix length when cut, summary)

    def maybe_start(self, history: list):
        """The conversation is measured, not the whole request: the instructions and tools in it (some 25k tokens) never
        shrink, and counting them compacted short talks over and over."""
        if self.running or self.ready or estimate(history) < self.threshold_fn():
            return False
        cut = cut_point(history)
        if not cut or cut < 4:
            return False
        middle = list(history[:cut])
        self.running = True
        threading.Thread(target=self._work, args=(middle, cut), daemon=True).start()
        return True

    def _work(self, middle, cut):
        try:
            r = self.client_factory().messages.create(
                model=self.model_fn(), max_tokens=3000, output_config={"effort": "low"},
                system=user_profile.fill(PROMPT), messages=[{"role": "user", "content": transcript(middle)}])
            summary = "".join(b.text for b in r.content if getattr(b, "type", "") == "text").strip()
            self.log(f"  (compaction summary: {wire.usage_line(getattr(r, 'usage', None))})")
            if summary:
                self.ready = (cut, summary)
        except Exception as e:
            self.log(f"  (compaction failed: {type(e).__name__}; will retry later)")
        finally:
            self.running = False

    def apply(self, history: list) -> list | None:
        """The new history if a summary is ready (call between turns only), else None."""
        if not self.ready:
            return None
        cut, summary = self.ready
        self.ready = None
        if cut > len(history):
            return None
        head = [{"role": "user", "content": [{"type": "text", "text":
                 "[Earlier in this conversation (compacted summary; the recent turns follow word for word)]\n" + summary}]},
                {"role": "assistant", "content": [{"type": "text", "text": "Got it, continuing from there."}]}]
        return head + clean_tail(history[cut:])


def prune_stale(history: list) -> int:
    """At the start of a new request: earlier screen views and screenshots are out of date (the screen has
    changed), and they are most of the context. Replace them with a short note, and drop thinking from
    finished turns. Only messages not already pruned change, so the cached prefix stays valid."""
    n = 0
    for m in history:
        c = m.get("content")
        if not isinstance(c, list):
            continue
        new, changed = [], False
        for b in (_blk(x) for x in c):
            t = b.get("type")
            if m["role"] == "assistant" and t in ("thinking", "redacted_thinking"):
                changed = True
                continue
            if t == "image":
                new.append({"type": "text", "text": "[old screenshot removed]"})
                changed = True
                continue
            if t == "tool_result":
                r = b.get("content")
                if isinstance(r, list) and any((x.get("type") if isinstance(x, dict) else "") == "image" for x in r):
                    txt = " ".join(x.get("text", "") for x in r if isinstance(x, dict) and x.get("type") == "text")
                    b = {**b, "content": (txt[:300] + " [old screenshot removed]").strip()}
                    changed = True
                elif isinstance(r, str) and len(r) > 700 and not r.endswith("[old view removed]"):
                    head = r.split("\n\nNow:\n", 1)[0] if "\n\nNow:\n" in r else r[:300]
                    b = {**b, "content": head[:400] + " [old view removed]"}
                    changed = True
            new.append(b)
        if m["role"] == "assistant" and not new:
            new = [{"type": "text", "text": "(acted)"}]
        if changed:
            m["content"] = new
            n += 1
    return n
