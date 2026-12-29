"""Reading back what was said: a conversation session, a stretch of time, the latest conversations and the words that match a question."""
from __future__ import annotations

from datetime import datetime
from novakit.core import user as user_profile
from novakit.core import store as store_mod
from novakit.brain.memory.threats import threat_reason
from novakit.brain.memory.items import SELF_ID
from novakit.brain.memory.render import (_clip, _day_or_none, stamp)


def _format_hits(hits: list[dict]) -> str:
    lines = []
    for h in hits:
        title = h.get("session_title") or "untitled conversation"
        who = "summary" if h["role"] == "summary" else (user_profile.fill("{User}") if h["role"] == "user" else h["role"])
        lines.append(f"- [session {h['session_id']}, {stamp(h['ts'], full=True)}, {title}] "
                     f"{who}: {_clip(h['snippet'], 300)}")
    return "\n".join(lines)


def _read_session(store, sid: int, max_chars: int = 12000, around: int = 0) -> str:
    """A whole conversation, every part of it when compaction split it, so either part's id reads
    the same thing. With around (a message id): only the messages around that one."""
    window = store.messages_around(around) if around and hasattr(store, "messages_around") else None
    if around and not window:
        return f"No message with id {around}."
    if window:
        sid = window[0]["session_id"]
    sess = store.get_session(sid) if hasattr(store, "get_session") else None
    if not sess:
        return f"No conversation with id {sid}."
    ids = store.lineage(sid) if hasattr(store, "lineage") else [sid]
    parts = [store.get_session(i) or {} for i in ids] if len(ids) > 1 else [sess]
    first = parts[0] or sess
    head = (f"Conversation {sid}: {sess.get('title') or 'untitled'} "
            f"(started {stamp(first.get('started_at') or sess['started_at'], full=True)})")
    if len(ids) > 1:
        head += (f"\nOne conversation in {len(ids)} parts (sessions {', '.join(map(str, ids))}), "
                 "split when it grew long; read as one.")
    summaries = [p["summary"] for p in parts if p.get("summary")]
    if summaries:
        head += "\nSummary: " + " ".join(summaries)
    if window:
        head += f"\nMessages around [{around}]:"
    lines = []
    for m in window or (store.lineage_messages(sid) if hasattr(store, "lineage_messages")
                        else store.session_messages(sid)):
        if m["role"] == "tool":
            continue
        who = user_profile.fill("{User}") if m["role"] == "user" else ("Nova" if m["role"] == "nova" else "event")
        lines.append(f"[{m['id']}] {who}: {_clip(m['text'], 1200)}")
    body = "\n".join(lines)
    if len(body) > max_chars:  # keep the start and the end, where decisions usually are
        body = body[: max_chars // 3] + "\n... (middle omitted) ...\n" + body[-(max_chars * 2 // 3):]
    return head + "\n" + body


def _recent(store, limit: int, skip: int | None) -> list[dict]:
    """The newest conversations, newest first, without the one going on now (skip, its whole chain)."""
    here = store.lineage_root(skip) if skip else None
    return [x for x in store.recent_sessions(limit + 8 if skip else limit)
            if here is None or store.lineage_root(x["id"]) != here][:limit]


TIMELINE_SHOWN = 8          # conversations the time line lists for a period or a person


def timeline(memory, lo: str = "", hi: str = "", about: str = "", skip: int | None = None,
             limit: int = TIMELINE_SHOWN) -> list[dict]:
    """The conversations of a period (from lo to hi) or about someone (about: a name), in time order, each with its
    summary: what recall answers by when as well as by what. The one going on now is left out."""
    lo, hi = _day_or_none(lo), _day_or_none(hi)
    where, args = ["s.summary != ''"], []
    if lo or hi:
        where.append("substr(s.started_at, 1, 10) BETWEEN ? AND ?")
        args += [lo or "0000-01-01", hi or "9999-12-31"]
    if (about or "").strip():
        eids = [e for e in memory.entity_hits(about) or [] if e != SELF_ID]
        if not eids:
            return []
        where.append(f"s.id IN (SELECT session_id FROM session_entities WHERE entity_id IN ({','.join('?' * len(eids))}))")
        args += eids
    if len(where) == 1:
        return []
    here = memory.store.lineage_root(skip) if skip else None
    rows = memory.store._all(f"SELECT s.id, s.started_at, s.title, s.summary FROM sessions s WHERE {' AND '.join(where)} "
                             "ORDER BY s.started_at DESC LIMIT ?", (*args, limit + 4))
    rows = [r for r in rows if here is None or memory.store.lineage_root(r["id"]) != here][:limit]
    return sorted(rows, key=lambda r: r["started_at"])


def day_of(ts: str) -> str:
    """A stored timestamp as a short day: "Mon 2 Nov 2026"."""
    try:
        d = datetime.fromisoformat(ts)
    except (TypeError, ValueError):
        return (ts or "")[:10]
    return f"{d:%a} {d.day} {d:%b %Y}"


def lately_block(store, skip: int | None, n: int = 3, limit: int = 1600) -> str:
    """The last few conversations with the person, each with its day, title and summary, oldest first: what a friend
    has in mind of lately. skip: the conversation going on now. limit: the most characters it may take; older ones go
    first."""
    try:
        rows = [s for s in _recent(store, n + 8, skip)
                if (s.get("summary") or "").strip() and s.get("source", "voice") in store_mod.INTERACTIVE_SOURCES][:n]
    except Exception:
        return ""
    lines = [f"- {day_of(s['started_at'])}: {_clip(s.get('title') or 'untitled', 80)}. {_clip(s['summary'], 400)}"
             for s in reversed(rows) if not threat_reason(f"{s.get('title')} {s.get('summary')}")]
    head = user_profile.fill("Lately: your last conversations with {user}\n")
    while lines and len(head) + sum(len(x) + 1 for x in lines) > limit:
        lines.pop(0)
    return head + "\n".join(lines) if lines else ""


NOTHING_MORE = "[Looked up for this request: nothing more you know bears on it.]"
LOOSE_CUT = 3      # a word of the request said in this few lines at most is looked for in the talk even when items matched


def rare_words(store, words: list[str], cut: int | None = None) -> list[str]:
    """The words that say which earlier talk is meant: found in at most a tenth of all messages (and at least 3), or
    in at most cut. Each count stops at that cut, so it stays fast however long the history is."""
    if not words:
        return []
    try:
        n = store._one("SELECT MAX(rowid) AS n FROM messages_fts")["n"] or 0
        cut = cut or max(3, n // 10)
        seen = _RARE.setdefault(id(store), {})
        if seen.get("n") != n:              # counts hold until a line is added
            seen.clear()
            seen["n"] = n

        def count(w: str) -> int:
            key = (w, cut)
            if key not in seen:
                seen[key] = store._one("SELECT COUNT(*) AS c FROM (SELECT rowid FROM messages_fts WHERE messages_fts "
                                       "MATCH ? LIMIT ?)", (f'"{w}"', cut + 1))["c"]
            return seen[key]
        return [w for w in words if count(w) <= cut]
    except Exception:
        return []


_RARE: dict[int, dict] = {}      # per store: how often each word was said, as of the last line


def history_matches(store, query: str, session_id: int = 0, skip: int | None = None, read_first: bool = False) -> str:
    """Lines of past conversations matching query, as the recall tool shows them, or "" when nothing matches. skip: a conversation (its whole chain) left out,
    the one going on now, whose own words would match themselves. read_first: the messages around the best match follow,
    as around_message_id reads them, since a match is one line and what came of it is in the next ones."""
    hits = store.search(query, limit=8, session_id=session_id or None, skip=skip or None)
    if not hits:
        return ""
    for h in hits:  # ids for around_message_id, and how many more matches the conversation holds
        h["session_title"] = ((h.get("session_title") or "untitled conversation")
                              + (f", message {h['message_id']}" if h.get("message_id") else "")
                              + (f", {h['matches']} matches" if (h.get("matches") or 1) > 1 else ""))
    found = (f"Past conversation matches for '{query}' (open one with session_id to read it, or "
             "around_message_id to read around one message):\n" + _format_hits(hits))
    if read_first and hits[0].get("message_id"):
        found += "\n\n" + _read_session(store, 0, around=hits[0]["message_id"])
    return found
