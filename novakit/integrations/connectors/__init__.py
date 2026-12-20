"""Nova's connectors: Google (Gmail, Calendar) for both accounts, Slack and Notion.

Public API (all return plain dicts and lists, never raise on "not configured"):
  all_status() -> {"google": {"personal": "ok"|problem, "work": ...}, "slack": "ok"|steps, "notion": ...}
  digest_since(since_iso, horizon_hours=24) -> one compact dict for the proactive engine
  lookups() -> every place that is connected and can be searched (_common.Lookup)
  google, slack, notion submodules for direct use (read_mail, create_draft, send_draft, events, ...)
"""
from __future__ import annotations

import concurrent.futures as cf
import datetime as dt
import logging

from . import google, notion, slack
from ._common import Lookup, parse_iso, short

log = logging.getLogger("nova.connectors")

__all__ = ["all_status", "digest_since", "lookups", "google", "slack", "notion"]


def all_status(deep: bool = True) -> dict:
    with cf.ThreadPoolExecutor(max_workers=3) as pool:
        g = pool.submit(google.status, deep)
        s = pool.submit(slack.status)
        n = pool.submit(notion.status)
        return {"google": _safe(g, {}), "slack": _safe(s, "unknown"), "notion": _safe(n, "unknown")}


def lookups() -> list[Lookup]:
    return [x for mod in (google, slack, notion) if mod.configured() for x in mod.lookups()]


def _safe(fut, default):
    try:
        return fut.result(timeout=120)
    except Exception as e:  # a broken connector must never take Nova down
        log.warning("connector failed: %s", e)
        return default if default != "unknown" else f"Check failed: {short(str(e), 160)}"


def _mail_item(account: str, m: dict) -> dict:
    sender = m.get("from", "")
    return {
        "source": "gmail", "account": account, "id": m.get("id", ""), "thread_id": m.get("thread_id", ""),
        "from": sender, "subject": m.get("subject", ""), "date": m.get("date", ""),
        "unread": m.get("unread", False),
        "important": "IMPORTANT" in (m.get("labels") or []),
        "category": next((l.split("_", 1)[1].lower() for l in m.get("labels") or []
                          if l.startswith("CATEGORY_")), ""),
        "text": short(f"From {sender}: {m.get('subject', '')} - {m.get('snippet', '')}", 280),
    }


def _event_item(account: str, e: dict) -> dict:
    when = e.get("start", "")
    return {
        "source": "calendar", "account": account, "id": e.get("id", ""),
        "title": e.get("title", ""), "start": when, "end": e.get("end", ""), "all_day": e.get("all_day", False),
        "link": e.get("link", ""), "my_response": e.get("my_response"),
        "text": short(f"{e.get('title', '')} at {when}"
                      + (f" with {', '.join(e['attendees'][:5])}" if e.get("attendees") else ""), 240),
    }


def _start_key(value: str) -> float:
    try:
        return parse_iso(value).timestamp()
    except (ValueError, TypeError):
        return 0.0


def digest_since(since_iso, horizon_hours: float = 24, accounts: list[str] | None = None) -> dict:
    """New mail (all Google accounts) since `since_iso`, events from now through the next
    `horizon_hours`, and Slack and Notion items since `since_iso`. Unconfigured sources are skipped.

    {"since": iso, "generated": iso,
     "mail": [...], "events": [...], "slack": [...], "notion": [...],
     "skipped": {"slack": "not connected", ...}, "errors": {"gmail:work": "...", ...}}
    Every item has source, account, id and a short text.
    """
    since = parse_iso(since_iso)
    now = dt.datetime.now(dt.timezone.utc)
    until = now + dt.timedelta(hours=horizon_hours)
    accts = accounts or google.accounts()
    out = {"since": since.isoformat(), "generated": now.isoformat(),
           "mail": [], "events": [], "slack": [], "notion": [], "skipped": {}, "errors": {}}

    jobs = {}
    with cf.ThreadPoolExecutor(max_workers=6) as pool:
        for a in accts:
            jobs[("gmail", a)] = pool.submit(google.new_mail, a, since.isoformat(), raise_errors=True)
            jobs[("calendar", a)] = pool.submit(google.events, a, now.isoformat(), until.isoformat(),
                                                     raise_errors=True)
        if slack.read_token("slack"):
            jobs[("slack", "")] = pool.submit(slack.digest_since, since.isoformat())
        else:
            out["skipped"]["slack"] = "not connected"
        if notion.read_token("notion"):
            jobs[("notion", "")] = pool.submit(notion.digest_since, since.isoformat())
        else:
            out["skipped"]["notion"] = "not connected"

        for (kind, acct), fut in jobs.items():
            try:
                res = fut.result(timeout=150)
            except Exception as e:
                out["errors"][f"{kind}:{acct}" if acct else kind] = short(str(e), 200)
                continue
            if kind == "gmail":
                out["mail"].extend(_mail_item(acct, m) for m in res)
            elif kind == "calendar":
                out["events"].extend(_event_item(acct, e) for e in res)
            else:
                out[kind] = res

    out["mail"].sort(key=lambda m: m["date"], reverse=True)
    out["events"].sort(key=lambda e: _start_key(e["start"]))
    return out
