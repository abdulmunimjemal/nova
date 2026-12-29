"""The meeting tool the model calls: look at the calendar, read notes, ask for help in a call."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from novakit.assistant.meeting.calls import event_key, times
from novakit.assistant.meeting.context import clock
from novakit.assistant.meeting.record import PART, brief_text, index_line, parts
from novakit.assistant.meeting.record import text as record_text
from novakit.safety import redact
from novakit.assistant.meeting.session import Meetings


_BEFORE = (
    "BEFORE. brief: what the next meeting is about, where it was left, what is open; it also shows on a card. For another one "
    "than the next, coming lists the meetings of the next days with their event, then brief with that event. ")


_AHEAD = ("brief", "coming")                             # they need a calendar
TOOL = {
    "name": "meeting",
    "description": (
        "The user's meetings: before, during and after. " + _BEFORE +
        "DURING a call, silent help on the screen. start: help in this call, also a yes to the offer; notes_only, pause, resume, "
        "end; decline: no help in this call; not_a_call: the user says this app is not in a call. help: a card, with kind say "
        "(words they can say now), catch_up (what they missed), recap, questions (worth asking), explain or ask, and text for what "
        "it is about. transcript: what was said in the last minutes, for you. note: keep text as the user's own note. "
        "AFTER. find: which meeting they mean, text is how they refer to it, empty for the newest; when more than one fits, ask "
        "which, never guess. read: the whole record of one meeting, by its number: notes, decisions, actions, people, brief, "
        "help, linked pages and the transcript, in parts. With it you can do anything they want about a meeting: a summary, "
        "minutes, an analysis, a comparison, a follow-up draft, a document. Read every part before you write about the whole. "
        "Only what stands in the record; write what they want yourself with your other tools, or hand it over with ask_agent, with "
        "what you read and the file paths. ask: a quick answer to a question about any past meetings, text is the question. "
        "Keep to the same meeting in follow-up questions. Settings meetings.* say how help starts and how much it does."),
    "input_schema": {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["brief", "coming", "start", "notes_only", "decline", "not_a_call", "pause", "resume", "end",
                                              "help", "transcript", "note", "find", "read", "ask"]},
        "kind": {"type": "string", "enum": ["say", "catch_up", "recap", "questions", "explain", "ask"]},
        "text": {"type": "string"},
        "event": {"type": "string", "description": "for brief: from coming, empty for the next meeting"},
        "meeting": {"type": "integer", "description": "for read: the number from find"},
        "part": {"type": "integer", "description": "for read: 1 when left out"},
        "minutes": {"type": "number", "description": "for transcript: how far back, 5 when left out"}},
        "required": ["action"]},
}


def tool(calendar: bool) -> dict:
    """The tool as it is offered: without a connected calendar there is nothing to come for it to list."""
    if calendar:
        return TOOL
    schema = TOOL["input_schema"]
    props = {k: v for k, v in schema["properties"].items() if k != "event"}
    props["action"] = {**props["action"], "enum": [a for a in props["action"]["enum"] if a not in _AHEAD]}
    return {**TOOL, "description": TOOL["description"].replace(_BEFORE, ""), "input_schema": {**schema, "properties": props}}


def run_tool(meetings: Meetings | None, inp: dict) -> str:
    """The voice's way in; the answer is for the model."""
    if meetings is None:
        return "Help in calls is not available."
    action, text = inp.get("action"), str(inp.get("text") or "").strip()
    if action in _AHEAD:
        return _coming(meetings, action, str(inp.get("event") or "").strip())
    if action == "help":
        r = meetings.help(inp.get("kind") or ("ask" if text else "say"), "voice", text)
        return "The card is on the screen." if r["ok"] else r["error"]
    if action == "find":
        return _find(meetings, text)
    if action == "read":
        return _read(meetings, int(inp.get("meeting") or 0), int(inp.get("part") or 1))
    if action == "ask":
        got = meetings.ask.answer(text)
        proof = "; ".join(f"{s['title']} {clock(s['t'])}" for s in got["sources"])
        return redact.fence("FROM THE MEETINGS", got["text"] + (f"\nFrom: {proof}" if proof else ""), 6000)
    if action in ("transcript", "note"):
        if meetings.m is None:
            return "No meeting is being followed, so there is nothing to read or add to."
        if action == "note":
            meetings.m.mark(text)
            return "Noted."
        return redact.fence("CALL", meetings.recent(max(1.0, min(120.0, float(inp.get("minutes") or 5)))), 30000)
    r = meetings.command(str(action))
    return f"Done: the meeting is {r['state']}." if r["ok"] else r["error"]


def _coming(meetings: Meetings, action: str, event: str) -> str:
    meetings.unread = ""
    try:
        if action == "coming":
            rows = [f"event {event_key(ev)} | {datetime.fromtimestamp(times(ev)[0]):%A %Y-%m-%d %H:%M} | {ev.get('title')} | "
                    f"{', '.join(ev.get('attendees') or [])}" for ev in meetings.ahead(days=True)]
            none = meetings.unread or "There is no meeting in the next days."
            return redact.fence("MEETINGS TO COME", "\n".join(rows), 12_000) + ("\n" + meetings.unread).rstrip() if rows else none
        brief = meetings.brief(event)
    except Exception as e:
        return f"The calendar could not be read: {redact.error_text(e, 200)}"
    if brief is None:
        return meetings.unread or ("There is no such meeting in the next days." if event else "There is no meeting in the next days.")
    ev = brief["event"]
    head = f"{ev.get('title')}, {datetime.fromtimestamp(brief['starts']):%A %Y-%m-%d %H:%M}, with " \
           f"{', '.join(ev.get('attendees') or []) or 'nobody named'}"
    return "It is on the screen, with a source at each point. Tell the points that matter, in a few sentences.\n" + \
        redact.fence("BRIEF", f"{head}\n{brief_text(brief)}", 8000)


def _find(meetings: Meetings, words: str) -> str:
    rows, clear = meetings.ask.which(words)
    if not rows:
        return "No meeting fits that. Say so, or ask what else they remember of it."
    there = redact.fence("MEETINGS", "\n".join(map(index_line, rows)), 12_000)
    if words and not clear:
        return (f"{len(rows)} meetings fit, and nothing the user said tells which.\n{there}\nYour reply now is one short question: which of "
                "them do they mean? Name what tells them apart, like the day. Do not read one, do not answer for one, do not take the newest.")
    say = "The newest first." if not words else "It is this one." if len(rows) == 1 else "The first one is meant; the others are near it."
    return f"{say} Read one with read and its number.\n{there}"


def _read(meetings: Meetings, mid: int, part: int) -> str:
    """One part of a record. The first line says how many there are."""
    wiki = meetings.pages.wiki if meetings.pages else None
    if not (whole := record_text(meetings.p.store, mid, wiki)):
        return f"There is no meeting {mid}. Use find."
    some = parts(whole)
    if not 0 < part <= len(some):
        return f"The record of meeting {mid} has {len(some)} part{'s' if len(some) > 1 else ''}."
    more = f" Read part {part + 1} too before you write about the whole of it." if part < len(some) else ""
    page = meetings.p.store.get(mid)["page"]
    files = [str(p) for p in (Path(page), wiki.path(f"raw/{mid}.md")) if p.exists()] if page and wiki else []
    return f"MEETING {mid}, part {part} of {len(some)}.{more}" + (f" Files, for another agent: {', '.join(files)}" if files else "") + \
        "\n" + redact.fence("RECORD OF THE MEETING", some[part - 1], PART + 100)
