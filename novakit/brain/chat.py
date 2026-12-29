"""Everyday conversation: keep chat turns light, and keep web search answers speakable.

- light_context(blocks): the context block without the monitors and windows list (time, notices and alerts stay), for a turn
  that is only talk (ConversationMixin.light_chat decides that).
- speakable(text): what the voice may say: no links, no citation markers (sources stay in the history).
- search_notes(content): one line per web search in a reply (query and source titles), for the transcript.
"""
from __future__ import annotations

import re

# Lines of the context block that are about the screen (dropped for plain chat).
_KEEP = ("[context]", "[location]", "[your nightly", "Notifications you showed", "Draft waiting", "A screen task")


def light_context(blocks: list) -> list:
    """The context blocks with the monitors and window list taken out of the text (screen views never added)."""
    out = []
    for b in blocks or []:
        if not (isinstance(b, dict) and b.get("type") == "text"):
            continue
        lines = [ln for ln in str(b.get("text") or "").split("\n") if ln.startswith(_KEEP)]
        if lines:
            out.append({"type": "text", "text": "\n".join(lines)})
    return out


_URL = re.compile(r"\(?\b(?:https?://|www\.)[^\s)]*[^\s).,;:!?'\"]\)?", re.I)   # keeps the sentence's own full stop
_CITE = re.compile(r"\s*(?:\[\^?\d+(?:[,\-]\s*\d+)*\]|【[^】]*】|\[(?:source|cite)[^\]]*\])", re.I)
_LINK = r"\[[^\]]+\]\((?:https?://|www\.)[^)]*\)"
_MD_LINK = re.compile(r"\[([^\]]+)\]\((?:https?://|www\.)[^)]*\)", re.I)       # _LINK with its words kept
# A citation: links alone in brackets ("([apnews.com](https://...))", as OpenAI's search writes them), or a link
# whose words are only a site name ("[weather.com](https://...)").
_CITE_LINKS = re.compile(r"\s*\(\s*" + _LINK + r"(?:\s*[,;]?\s*" + _LINK + r")*\s*\)", re.I)
_SITE_LINK = re.compile(r"\s*\[(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}\]\((?:https?://|www\.)[^)]*\)", re.I)


def speakable(text: str) -> str:
    """Links and citation markers out of what is spoken ("[1]", "【3】", markdown links keep their words, links
    that only cite a site go)."""
    s = _SITE_LINK.sub("", _CITE_LINKS.sub("", str(text or "")))
    s = _MD_LINK.sub(r"\1", s)
    s = _CITE.sub("", s)
    s = _URL.sub("", s)
    return re.sub(r"\s+([,.;:!?])", r"\1", re.sub(r"[ \t]{2,}", " ", s)).strip()


def _get(b, key, default=None):
    return b.get(key, default) if isinstance(b, dict) else getattr(b, key, default)


def search_notes(content, searches=None) -> list[str]:
    """One line per web search in a reply: the query and the titles and links it found. `searches`: the searches
    another provider ran on its side (the final message's web_searches: [{"query", "sources"}])."""
    out, queries = [], {}
    for s in searches or []:
        found = [f"{x.get('title') or ''} ({x.get('url') or ''})" for x in (s.get("sources") or [])[:5]]
        out.append(f"web_search {str(s.get('query') or '')!r}: " + ("; ".join(found) or "no sources listed"))
    for b in content or []:
        t = _get(b, "type")
        if t == "server_tool_use" and _get(b, "name") == "web_search":
            inp = _get(b, "input") or {}
            queries[_get(b, "id")] = str((inp.get("query") if isinstance(inp, dict) else "") or "")
        elif t == "web_search_tool_result":
            res = _get(b, "content")
            q = queries.get(_get(b, "tool_use_id"), "")
            if isinstance(res, list):
                found = [f"{_get(r, 'title') or ''} ({_get(r, 'url') or ''})" for r in res[:5]]
                out.append(f"web_search {q!r}: " + "; ".join(found))
            else:
                out.append(f"web_search {q!r}: failed ({_get(res, 'error_code') or 'error'})")
    return out
