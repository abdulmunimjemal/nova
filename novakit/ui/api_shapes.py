"""The JSON shapes the window reads: sessions, messages, search hits, tasks, notices, memory sections and skills. Each
norm_* function accepts what the store or its sample stand-in returns and always gives the same keys."""
from __future__ import annotations

import json
from datetime import datetime

SECTION_LABELS = {"user": "About you", "people": "People", "projects": "Projects", "tools": "Tools and accounts", "nova": "Nova's notes"}
SECTION_HINTS = {
    "user": "Who you are, how you like things, your routines.",
    "people": "The people in your life and work, and how to deal with each.",
    "projects": "What you are working on and where each thing stands.",
    "tools": "Which tools and accounts you use for what, what failed and what worked.",
    "nova": "Lessons Nova has learned about working with you.",
}


def to_ts(value) -> float | None:
    """Accept epoch seconds or milliseconds, ISO 8601, or SQLite 'YYYY-MM-DD HH:MM:SS'."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        v = float(value)
        return v / 1000.0 if v > 1e11 else v
    if isinstance(value, datetime):
        return value.timestamp()
    s = str(value).strip()
    try:
        return to_ts(float(s))
    except ValueError:
        pass
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt.timestamp()
    except ValueError:
        return None


def first(d: dict, *keys, default=None):
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    return default


def _meta(value):
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip().startswith("{"):
        try:
            v = json.loads(value)
            return v if isinstance(v, dict) else {}
        except ValueError:
            return {}
    return {}


def norm_session(s: dict) -> dict:
    return {
        "id": first(s, "id", "session_id"),
        "title": first(s, "title", default="") or "",
        "summary": first(s, "summary", default="") or "",
        "started": to_ts(first(s, "started_at", "start", "ts", "created_at")),
        "ended": to_ts(first(s, "ended_at", "end")),
        "message_count": first(s, "message_count", "messages", default=None),
    }


def norm_message(m: dict) -> dict:
    return {
        "id": first(m, "id", "message_id"),
        "session_id": first(m, "session_id", "sid"),
        "ts": to_ts(first(m, "ts", "created_at", "time")),
        "role": str(first(m, "role", default="nova")),
        "text": str(first(m, "text", "content", default="")),
        "meta": _meta(m.get("meta")),
    }


def norm_hit(h: dict) -> dict:
    return {
        "session_id": h.get("session_id"),
        "message_id": h.get("message_id"),
        "ts": to_ts(h.get("ts")),
        "role": h.get("role") or "",
        "snippet": str(h.get("snippet") or h.get("text") or ""),
        "session_title": h.get("session_title") or "",
    }


def norm_task(t: dict) -> dict:
    return {
        "id": first(t, "id", "task_id"),
        "title": str(first(t, "title", default="")),
        "details": str(first(t, "details", default="") or ""),
        "status": str(first(t, "status", default="active")),
        "source": str(first(t, "source", default="nova") or ""),
        "due_at": to_ts(t.get("due_at")),
        "created_at": to_ts(first(t, "created_at", "ts")),
        "updated_at": to_ts(first(t, "updated_at", "created_at", "ts")),
    }


def norm_notice(n: dict) -> dict:
    read = n.get("read")
    if read is None:
        read = bool(n.get("read_at"))
    return {
        "id": first(n, "id", "notice_id"),
        "kind": str(first(n, "kind", default="update")),
        "title": str(first(n, "title", default="")),
        "body": str(first(n, "body", default="") or ""),
        "urgency": str(first(n, "urgency", default="normal")),
        "ts": to_ts(first(n, "created_at", "ts")),
        "read": bool(read),
        "delivered_via": n.get("delivered_via"),
    }


def _split_entries(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(e) for e in value if str(e).strip()]
    s = str(value)
    if "§" in s:
        parts = s.split("§")
    else:
        parts = s.splitlines()
    return [p.strip().lstrip("-* ").strip() for p in parts if p.strip()]


def norm_memory(raw) -> list[dict]:
    raw = raw or {}
    order = [k for k in SECTION_LABELS if k in raw] + [k for k in raw if k not in SECTION_LABELS]
    out = []
    for key in order:
        val = raw[key]
        limit = None
        chars = None
        if isinstance(val, dict):
            entries = _split_entries(first(val, "entries", "items", "text", default=[]))
            limit = first(val, "limit", "max_chars", "cap")
            chars = first(val, "chars", "used", "size")
        else:
            entries = _split_entries(val)
        if chars is None:
            chars = sum(len(e) for e in entries)
        out.append({
            "key": key,
            "label": SECTION_LABELS.get(key, key.replace("_", " ").capitalize()),
            "hint": SECTION_HINTS.get(key, ""),
            "entries": entries,
            "chars": chars,
            "limit": limit or 2500,
        })
    return out


def norm_skill(s: dict) -> dict:
    return {
        "name": str(s.get("name", "")),
        "description": str(s.get("description", "") or ""),
        "uses": s.get("uses") or 0,
        "updated": to_ts(s.get("updated")),
    }
