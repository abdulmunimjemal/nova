"""The JSON shapes the window reads: sessions, messages, search hits, tasks, notices, memory items and skills, from what the
store (novakit/core/store.py, or the sample store in dev_fake.py) returns."""
from __future__ import annotations

from datetime import datetime


def to_ts(value) -> float | None:
    """Epoch seconds from epoch seconds or milliseconds, or an ISO 8601 or SQLite 'YYYY-MM-DD HH:MM:SS' time."""
    if value is None or value == "" or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value / 1000.0 if value > 1e11 else float(value)
    s = str(value).strip()
    try:
        return to_ts(float(s))
    except ValueError:
        pass
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def norm_session(s: dict) -> dict:
    return {"id": s["id"], "title": s.get("title") or "", "summary": s.get("summary") or "",
            "started": to_ts(s.get("started_at")), "ended": to_ts(s.get("ended_at")), "message_count": s.get("message_count")}


def norm_message(m: dict) -> dict:
    return {"id": m["id"], "session_id": m["session_id"], "ts": to_ts(m.get("ts")), "role": str(m.get("role") or "nova"),
            "text": str(m.get("text") or ""), "meta": m.get("meta") if isinstance(m.get("meta"), dict) else {}}


def norm_hit(h: dict) -> dict:
    return {"session_id": h.get("session_id"), "message_id": h.get("message_id"), "ts": to_ts(h.get("ts")),
            "role": h.get("role") or "", "snippet": str(h.get("snippet") or ""), "session_title": h.get("session_title") or ""}


def norm_task(t: dict) -> dict:
    return {"id": t["id"], "title": str(t.get("title") or ""), "details": str(t.get("details") or ""),
            "status": str(t.get("status") or "active"), "source": str(t.get("source") or ""), "due_at": to_ts(t.get("due_at")),
            "created_at": to_ts(t.get("created_at")), "updated_at": to_ts(t.get("updated_at") or t.get("created_at"))}


def norm_notice(n: dict) -> dict:
    return {"id": n["id"], "kind": str(n.get("kind") or "update"), "title": str(n.get("title") or ""),
            "body": str(n.get("body") or ""), "urgency": str(n.get("urgency") or "normal"), "ts": to_ts(n.get("ts")),
            "read": bool(n.get("read_at")), "delivered_via": n.get("delivered_via")}


def norm_memory_item(it: dict, strength: float) -> dict:
    """One thing Nova knows, as the memory page shows it."""
    about = [a for a in it.get("about") or [] if a.get("type") != "self"]
    state = "ended" if it.get("valid_until") else ("faded" if it.get("status") == "faded" else "live")
    return {
        "id": it["id"],
        "text": it["text"],
        "kind": it.get("kind") or "fact",
        "date": (it.get("happens_at") or it.get("valid_from") or it.get("created_at") or "")[:10],
        "about": [{"id": a["id"], "name": a["name"], "relation": a.get("relation") or ""} for a in about],
        "strength": round(float(strength), 2),
        "pinned": bool(it.get("pinned")),
        "state": state,
        "session": it.get("source_session") or None,
    }


def norm_skill(s: dict) -> dict:
    return {
        "name": str(s.get("name", "")),
        "description": str(s.get("description", "") or ""),
        "uses": s.get("uses") or 0,
        "updated": to_ts(s.get("updated")),
    }
