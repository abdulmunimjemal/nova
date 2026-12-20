"""The /api/meetings part of the window's API.

Reads come from the store. A live meeting belongs to the running Nova (novakit/assistant/meeting/session.py), so what
touches it goes over the control socket as {"cmd": "meeting", "do": ...}; so does everything that needs the model.
ValueError is a bad request, LookupError an unknown id; None means no such endpoint.
"""
from __future__ import annotations

from pathlib import Path

from novakit.assistant.meeting.brief import view
from novakit.assistant.meeting.pages import forget
from novakit.brain.memory.wiki import Wiki

LIVE = ("start", "notes_only", "decline", "pause", "resume", "end", "keep_going", "not_a_call")
HELP = ("say", "catch_up", "recap", "questions", "explain", "ask", "screen", "follow")
CARD = ("dismiss", "pin", "unpin", "cancel", "retry")
OFF = {"meeting": None, "state": "off", "mode": "", "note": "", "consent_text": "", "muted": None, "problem": "",
       "problem_code": "", "channels": {"them": False, "me": False}, "partial": {"them": "", "me": ""}, "cards": [],
       "speakers": [], "brief": None, "reading_screen": False, "ends_at": None, "sure": True}


def _nova(b, do: str, timeout: float = 5.0, **args) -> dict:
    return b.command({"cmd": "meeting", "do": do, **args}, timeout=timeout)


def _live(b) -> dict:
    r = _nova(b, "live", timeout=1.5)
    return {**OFF, "running": not r.get("unreachable"), **(r if r.get("ok") else {})}


def _one_of(value, allowed: tuple) -> str:
    if value not in allowed:
        raise ValueError(f"Use one of: {', '.join(allowed)}.")
    return value


def _text(body: dict, key: str, limit: int = 4000, need: bool = True) -> str:
    v = " ".join(str(body.get(key) or "").split())
    if need and not v:
        raise ValueError(f"{key} is required.")
    if len(v) > limit:
        raise ValueError(f"{key} is too long ({limit} characters at most).")
    return v


def _id(s: str) -> int:
    try:
        return int(s)
    except ValueError:
        raise LookupError(s) from None


def _number(q: dict, key: str, default: float) -> float:
    try:
        return float(q.get(key) or default)
    except ValueError:
        raise ValueError(f"{key} must be a number.") from None


def detail(m, mid: int) -> dict:
    """One stored meeting with everything but its lines."""
    meeting = m.get(mid)
    if meeting is None:
        raise LookupError(mid)
    return {"meeting": meeting, "notes": m.notes(mid), "actions": m.actions(mid), "marks": m.marks(mid),
            "cards": m.cards(mid), "speakers": m.speakers(mid), "page": meeting["page"],
            "brief": view(m.brief_of(mid)), "cost_usd": meeting["cost_usd"]}


def _changes(body: dict) -> dict:
    out = {}
    if "title" in body:
        out.update(title=_text(body, "title", 200), title_by="user")
    if "about" in body:
        out["about"] = str(body["about"] or "").strip()[:4000]
    if "people" in body:
        if not isinstance(body["people"], list):
            raise ValueError("people must be a list of names.")
        out["people"] = [" ".join(str(p).split())[:80] for p in body["people"] if str(p).strip()][:50]
    if not out:
        raise ValueError("Send title, about or people.")
    return out


def _save_notes(b, m, mid: int, notes: dict) -> dict:
    """The user's version of the notes becomes the newest one."""
    v = m.add_notes(mid, notes, by="user")["version"]
    m.update(mid, notes_state="ready", summary_line=str(notes.get("summary_line") or "")[:300])
    b.publish("meeting.notes", {"meeting_id": mid, "state": "ready", "version": v})
    _nova(b, "edited", meeting_id=mid, others=True, timeout=1.5)       # its memory page follows
    return {"ok": True, "version": v}


def _delete(b, m, mid: int | None) -> int:
    """One meeting or every one, with the pages about it."""
    _nova(b, "forget", **({} if mid is None else {"meeting_id": mid}))     # a live one stops first and writes nothing more
    gone = [x for x in (m.page(limit=1_000_000) if mid is None else [m.get(mid)]) if x]
    n = m.delete(mid)
    if folder := getattr(b.memory, "dir", None):
        for x in gone:
            forget(Wiki(Path(folder) / "wiki"), x)
    b.publish("meeting.changed", {"meeting_id": mid, "deleted": True})
    return n


def route(b, method: str, rest: list[str], q: dict, body: dict):
    m = b._need("store").meetings
    match (method, rest):
        case ("GET", []):
            limit = int(min(max(_number(q, "limit", 50), 1), 200))
            text = (q.get("q") or "").strip()
            found = m.find(text) if text else {}
            rows = m.page(_number(q, "before", 0) or None, limit + 1, ids=list(found) if text else None)
            return {"items": [{**r, "match": found.get(r["id"])} for r in rows[:limit]],
                    "next": rows[limit - 1]["started"] if len(rows) > limit else None, "size": m.size()}
        case ("DELETE", []):
            if body.get("confirm") is not True:
                raise ValueError('Send {"confirm": true} to delete every meeting.')
            return {"ok": True, "deleted": _delete(b, m, None)}
        case ("GET", ["coming"]):
            return {"meetings": _nova(b, "coming", timeout=3.0).get("meetings") or []}
        case ("POST", ["brief"]):                            # made or read again; it comes as a meeting.brief event
            return _nova(b, "brief", key=_text(body, "key", 400, need=False))
        case ("DELETE", ["brief"]):
            return _nova(b, "brief_away")
        case ("GET", ["live"]):
            return _live(b)
        case ("POST", ["live", "command"]):
            return _nova(b, "command", what=_one_of(body.get("cmd"), LIVE))
        case ("POST", ["live", "help"]):
            return _nova(b, "help", kind=_one_of(body.get("kind"), HELP), text=_text(body, "text", need=False),
                         card_id=body.get("card_id"), screen=bool(body.get("screen")),
                         length=_one_of(body.get("length") or "", ("", "short", "auto", "long")),
                         think=bool(body.get("think")), confirm_cost=bool(body.get("confirm_cost")))
        case ("POST", ["live", "marks"]):
            return _nova(b, "mark", text=_text(body, "text"), t=body.get("t"))
        case ("POST", ["ask"]):
            return _nova(b, "ask", text=_text(body, "text"), meeting_id=body.get("meeting_id"))
        case (_, [mid, *more]):
            return _meeting(b, m, method, _id(mid), more, q, body)
    return None


def _meeting(b, m, method: str, mid: int, more: list[str], q: dict, body: dict):
    match (method, more):
        case ("GET", []):
            return detail(m, mid)
        case ("GET", ["lines"]):
            after, limit = int(_number(q, "after", 0)), int(min(max(_number(q, "limit", 500), 1), 2000))
            r = _nova(b, "lines", meeting_id=mid, after=after, limit=min(limit, 300), timeout=1.5)
            lines = r["lines"] if "lines" in r else m.lines(mid, after, limit)     # a live meeting answers for itself
            return {"lines": lines, "next": lines[-1]["id"] if len(lines) >= (min(limit, 300) if "lines" in r else limit)
                    else None}
        case ("PATCH", []):
            changes = _changes(body)
            if m.get(mid) is None and not _nova(b, "change", meeting_id=mid, changes=changes).get("ok"):
                raise LookupError(mid)
            if m.get(mid) is not None:
                m.update(mid, **changes)
                _nova(b, "change", meeting_id=mid, changes=changes, timeout=1.5)
                _nova(b, "edited", meeting_id=mid, others=False, timeout=1.5)
            b.publish("meeting.changed", {"meeting_id": mid})
            return {"ok": True, "meeting": m.get(mid)}
        case ("DELETE", []):
            if not _delete(b, m, mid):
                raise LookupError(mid)
            return {"ok": True}
        case ("POST", ["cards", card]):
            return _nova(b, "card", meeting_id=mid, card_id=_id(card), action=_one_of(body.get("action"), CARD))
        case ("PATCH", ["notes"]):
            if not isinstance(body.get("body"), dict) or not body["body"]:
                raise ValueError("Send the notes under body.")
            if m.get(mid) is None:
                raise LookupError(mid)
            return _save_notes(b, m, mid, body["body"])
        case ("POST", ["speakers", sid]):
            name = _text(body, "name", 80, need=False)
            r = _nova(b, "speaker", meeting_id=mid, speaker_id=_id(sid), name=name, timeout=1.5)
            if not r.get("ok"):                               # not running now: the store alone
                if _id(sid) not in [s["id"] for s in m.speakers(mid)]:
                    raise LookupError(sid)
                m.save_speaker(mid, _id(sid), name, bool(name), "user" if name else "")
                _nova(b, "edited", meeting_id=mid, others=False, timeout=1.5)
            speakers = r.get("speakers") or m.speakers(mid)
            b.publish("meeting.speakers", {"meeting_id": mid, "speakers": speakers})
            return {"ok": True, "speakers": speakers}
        case ("GET", ["notes"]):
            return {"versions": m.versions(mid)}
        case ("GET", ["notes", version]):
            notes = m.notes(mid, _id(version))
            if notes is None:
                raise LookupError(version)
            return {"notes": notes}
        case ("POST", ["notes", version, "restore"]):
            old = m.notes(mid, _id(version))
            if old is None:
                raise LookupError(version)
            return _save_notes(b, m, mid, old["body"])
        case ("POST", ["notes", "rewrite"]):
            return _nova(b, "rewrite", meeting_id=mid, instruction=_text(body, "instruction", 1000, need=False))
        case ("POST", ["actions", aid]):
            a = m.answer_action(mid, _id(aid), _one_of(body.get("action"), ("accept", "decline")) == "accept")
            if a is None:
                raise LookupError(aid)
            b.publish("meeting.changed", {"meeting_id": mid})
            if a["state"] == "accepted":
                b.bump("tasks")
            return {"ok": True, "action": a}
    return None
