"""The model's mail and calendar tools (check_email, read_email, draft_email, send_draft, calendar), over everything that is
connected (novakit/integrations/mailcal.py). What could not be read is always said next to what was found."""
from __future__ import annotations

from datetime import datetime, timedelta

from novakit.integrations import mailcal

MAIL, CALENDAR = ("check_email", "read_email", "draft_email", "send_draft"), ("calendar",)
NAMES = MAIL + CALENDAR


def missing(brain) -> set[str]:
    """The tools that have nothing connected to work with now: not offered, so the model uses the app on the screen."""
    m = mailcal.get(brain)
    return {n for names, kind in ((MAIL, "mail"), (CALENDAR, "calendar")) if not m.connected(kind) for n in names}


def _told(lines: list[str], r: mailcal.Reading, empty: str) -> str:
    note = r.note()
    return "\n".join(x for x in ("\n".join(lines) or ("" if note else empty), note) if x)


def run(brain, name: str, inp: dict) -> str:
    m = mailcal.get(brain)
    account, now = str(inp.get("account") or "").strip(), datetime.now().astimezone()
    if name == "check_email":
        since = (now - timedelta(hours=max(1, int(inp.get("hours_back") or 24)))).isoformat()
        r = m.mail(since, str(inp.get("query") or ""), account=account)
        return _told([f"[{x['account']}] id={x.get('id')} {'UNREAD ' if x.get('unread') else ''}from {x.get('from')}: "
                      f"{x.get('subject')} | {str(x.get('snippet') or '')[:160]}" for x in r.items], r, "No emails found.")
    if name == "calendar":
        days = max(0, int(inp.get("days_ahead") or 0))
        end = now.replace(hour=23, minute=59, second=0, microsecond=0) + timedelta(days=days)
        r = m.events(now.isoformat(), end.isoformat(), account)
        return _told([f"[{e['account']}] {e.get('start')} to {e.get('end')}: {e.get('title')}"
                      + (f" ({e.get('location')})" if e.get("location") else "")
                      + (f", my response {e.get('my_response')}" if e.get("my_response") else "") for e in r.items],
                     r, "Nothing on the calendar in that window.")
    if name == "read_email":
        r = m.read(account, str(inp.get("id") or ""))
        if not r.get("ok", True):
            return f"Could not read it: {r.get('error')}"
        return (f"From: {r.get('from')}\nTo: {r.get('to')}\nSubject: {r.get('subject')}\nDate: {r.get('date')}\n\n"
                f"{r.get('body', '')}")
    if name == "draft_email":
        r = m.draft(account, inp.get("to") or "", inp.get("subject") or "", inp.get("body") or "", inp.get("reply_to_id") or None)
        if not r.get("ok"):
            return f"Could not create the draft: {r.get('error')}"
        # Safety: sending this draft needs a new user utterance after it was presented.
        brain.pending_drafts[r["draft_id"]] = brain.user_turns
        return (f"Draft created (id {r['draft_id']}) to {r.get('to')}, subject {r.get('subject')}. "
                f"Read the key part back and ask whether to send it.")
    if name == "send_draft":
        did = inp.get("draft_id", "")
        made_at = brain.pending_drafts.get(did)
        if made_at is None:
            return "Refused: I can only send drafts I created in this conversation."
        if brain.user_turns <= made_at:
            return "Refused: ask the user first and wait for their answer."
        r = m.send(account, did)
        brain.pending_drafts.pop(did, None)
        return "Sent." if r.get("ok") else f"Could not send it: {r.get('error')}"
    return f"Unknown tool {name}."
