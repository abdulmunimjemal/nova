"""Mail and calendar in the services the user connected to a program of theirs (services.py), as sources for mailcal.py.

There is no adapter for any product: the scan says which services hold the person's own mail or calendar, and a look is one
small job with the look-up tools of that service and the shape of the answer. That takes some seconds and a little of the
user's model, so what was read is kept for a while, a look that runs is shared by everyone who asks, and a turn never waits
long: it says that it is still being read. A draft is kept by Nova and reaches the service only when it is sent.
"""
from __future__ import annotations

import threading
import uuid
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Callable

from novakit.integrations import mcp_find
from novakit.integrations.connectors import google_mail as Gmail
from novakit.integrations.service_accounts import direct, owner

K_DRAFTS = "mail.drafts"
ASKED = timedelta(minutes=10)            # how old an answer may be when the user asks
PATIENCE_S = 20.0                        # how long a turn waits; the look goes on and is kept
AGENT_GAP = timedelta(minutes=180)       # between two looks by themselves over Claude Code, which takes of the user's plan
AGAIN = timedelta(minutes=30)            # after one that failed
AT_ONCE = 10                             # mails in one answer to the user: every one takes time to write down
DAYS = 8                                 # the calendar is read this far at once

TOLD = ("{what}\nUse only {service}. Leave a field empty when it is not "
        "known, never guess. When it could not be read, say why in error, in a few words; else leave error empty. none: true only when the "
        "service itself says that no {kind} is connected in it at all.")
EVENTS = ("Every event in the person's own calendars from {start} to {end}, not only the first page. attendees: names, or addresses without a "
          "name. start and end: with their offset from UTC, like 2026-05-04T09:30:00+02:00, or the day alone. link: where to join the call. my_response: accepted, declined, tentative or needsAction. about: the event's own text, shortened.")
MAIL = ("The person's received mail since {since}{query}: the {limit} newest at most, in any order. Nothing from spam or bin. id: the exact id that its "
        "tools need to open this mail later. date: as the service gives it. snippet: its first words, at most 100 characters. unread: whether it is unread. mailbox: the address of the person's that it is in.")
ONE = ("Open the mail with the id {id}{box} . call: when the tool calls are numbered, the number of the one whose answer holds its whole text; leave body empty then. "
       "Else 0, and body: its text as it is, without the quoted older mails when that is long.")
SEND = ("Send one mail now, exactly as it is here, and change nothing else. The person has read it and said yes.{reply}\nTo: {to}\nSubject: "
        "{subject}\nText:\n{body}\n\nsent: true only when the service confirmed that it was sent.")


def _object(fields: dict, required: list) -> dict:
    return {"type": "object", "additionalProperties": False, "required": required,
            "properties": {k: {"type": v} if isinstance(v, str) else v for k, v in fields.items()}}


def _shape(**fields) -> dict:
    """An answer with these fields, and error and none."""
    return _object({**fields, "error": "string", "none": "boolean"}, [*fields, "error", "none"])


def _rows(**fields) -> dict:
    """An answer with a list of items that have these fields."""
    return _shape(items={"type": "array", "items": _object(fields, list(fields))})


S, NAMES = "string", {"type": "array", "items": {"type": "string"}}
EVENTS_SHAPE = _rows(id=S, title=S, start=S, end=S, all_day="boolean", location=S, attendees=NAMES, link=S, my_response=S, about=S)
MAIL_SHAPE = _rows(**{"id": S, "from": S, "subject": S, "date": S, "snippet": S, "unread": "boolean", "mailbox": S})
ONE_SHAPE = _shape(**{"from": S, "to": S, "subject": S, "date": S, "body": S, "call": "integer"})
SEND_SHAPE = _shape(sent="boolean")


def moment(value) -> datetime | None:
    """A time as a service gives it (ISO, the form of mail, or seconds), with the Mac's own offset when it has none."""
    s = str(value or "").strip()
    for read in (datetime.fromisoformat, parsedate_to_datetime, lambda s: datetime.fromtimestamp(float(s) / (1000 if float(s) > 1e11 else 1))):
        try:
            return read(s).astimezone()
        except (ValueError, TypeError, OverflowError, OSError):
            continue
    return None


class Unread(Exception):
    """Why a source could not be read, in words for the user."""


class Kept:
    """What was read, by source and question, and the looks that run now."""

    def __init__(self, now: Callable[[], datetime]):
        self.now, self._lock = now, threading.Lock()
        self._got: dict[tuple, dict] = {}
        self._runs: dict[tuple, threading.Event] = {}

    def last(self, key: tuple) -> dict | None:
        return self._got.get(key)

    def item(self, of: tuple, iid: str) -> dict:
        """One thing that was read there, {} when it is not kept."""
        return next((x for k, g in list(self._got.items()) if k[:len(of)] == of for x in g["items"] if x.get("id") == iid), {})

    def get(self, key: tuple, read: Callable[[], list], old: timedelta, patience: float | None, fits: Callable[[dict], bool] = lambda g: True,
            **more) -> list:
        with self._lock:
            g = self._got.get(key)
            if g and fits(g) and self.now() - g["at"] < (old if not g["why"] else min(old, AGAIN) if patience is None else timedelta(0)):
                if g["why"]:
                    raise Unread(g["why"])
                return g["items"]
            over = self._runs.get(key)
            if over is None:
                over = self._runs[key] = threading.Event()
                threading.Thread(target=self.run_gws, args=(key, read, over, more), name="nova-mail-services", daemon=True).start()
        if not over.wait(patience):
            raise Unread("it is still being read; ask for it again in a minute")
        g = self._got[key]
        if g["why"]:
            raise Unread(g["why"])
        return g["items"]

    def run_gws(self, key: tuple, read: Callable[[], list], over: threading.Event, more: dict) -> None:
        at, items, why = self.now(), [], ""
        try:
            items = read()
        except Exception as e:
            why = str(e)[:200] or type(e).__name__
        with self._lock:
            before = self._got.get(key) or {}
            self._got[key] = {"at": at, "items": items, "why": why, "good": before.get("good") if why else at, **more}
            for k in [k for k, g in self._got.items() if at - g["at"] > timedelta(days=1)]:
                del self._got[k]
            self._runs.pop(key, None)
        over.set()


class ServiceSource:
    """The mail or the calendar of one account in one service; chain: the ways to it, the best first."""

    def __init__(self, services, kind: str, chain: list[dict], kept: Kept, state, name: str):
        self.services, self.kind, self.chain, self.kept, self.state = services, kind, chain, kept, state
        self.who, self.name = chain[0]["who"], name
        self.id = f"{owner(chain[0])}|{mcp_find.key(chain[0]['label'])}"

    def _ask(self, what: str, shape: dict, changes: bool = False) -> dict:
        def one(row: dict) -> dict:
            got = self.services.read([row], TOLD.format(what=what, service=row["label"], kind=self.kind), shape, changes=changes)
            if got.get("none") and not got.get("items") and not changes:
                self.services.holds_none(row, self.kind)
                raise Unread(f"no {self.kind} is connected in it")
            if got.get("error") and not got.get("items") and not changes:      # after a try to change something no other way follows
                raise Unread(str(got["error"])[:200])
            return got
        return self.services.first(self.chain, one)

    def _gap(self, asked: bool) -> tuple[timedelta, float | None]:
        """(how old an answer may be, how long to wait for a new one)."""
        if asked:
            return ASKED, PATIENCE_S
        every = timedelta(minutes=self.services.cfg()["every"]) - timedelta(minutes=2)       # so that each check finds a new one
        return (every if direct(self.chain[0]) else max(every, AGENT_GAP)), None

    def events(self, start: str, end: str, asked: bool = True) -> list[dict]:
        a, b, now = moment(start), moment(end), self.kept.now().astimezone()
        day = now.replace(hour=0, minute=0, second=0, microsecond=0)
        first, last = day - timedelta(days=1), day + timedelta(days=DAYS)
        usual = first <= a and b <= last
        if not usual:
            first, last = a, b
        key = (self.id, "calendar", first.date(), "" if usual else last.isoformat())
        got = self.kept.get(key, lambda: self._ask(EVENTS.format(start=first.isoformat(), end=last.isoformat()), EVENTS_SHAPE).get("items") or [],
                            *self._gap(asked))
        out = []
        for e in got:
            s, t = moment(e.get("start")), moment(e.get("end"))
            if s is None or (s < b and (t or s + timedelta(minutes=1)) > a):      # a time that cannot be read is shown as it is
                out.append({**e, "title": e.get("title") or "(no title)"})
        return out

    def mail(self, since: str, query: str = "", limit: int = AT_ONCE, asked: bool = True) -> list[dict]:
        a, key = moment(since), (self.id, "mail", query)
        last = self.kept.last(key)
        start = min(a, last["good"].astimezone() - timedelta(minutes=5)) if last and last.get("good") and not asked else a
        got = self.kept.get(key, lambda: self._ask(MAIL.format(since=start.isoformat(), limit=min(limit, AT_ONCE) if asked else 2 * AT_ONCE, query=f", only what fits: {query}" if query else ""),
                                                   MAIL_SHAPE).get("items") or [],
                            *self._gap(asked), fits=lambda g: not asked or g["since"] <= a, since=start)
        got = [{"to": m.get("mailbox") or "", **m, "date": t.isoformat() if (t := moment(m.get("date"))) else m.get("date")} for m in got]
        return [m for m in got if not asked or (moment(m["date"]) or a) >= a]

    def read(self, mid: str) -> dict:
        got = dict(self._ask(ONE.format(id=mid, box=self._box(self._mail(mid))), ONE_SHAPE))
        results, n = got.get("results") or [], got.get("call")
        if isinstance(n, int) and 0 < n <= len(results):              # its text was not typed again by the model
            got["body"] = Gmail.clean_body(results[n - 1])
        if not got.get("body"):
            return {"ok": False, "error": "its text could not be read"}
        return {"ok": True, **{k: got.get(k) for k in ("from", "to", "subject", "date", "body")}}

    def _mail(self, mid: str) -> dict:
        return self.kept.item((self.id, "mail"), mid)

    @staticmethod
    def _box(mail: dict) -> str:
        return f" in the mailbox {mail['mailbox']}" if mail.get("mailbox") else ""

    # ---- a draft: kept here until the user's yes
    def draft(self, to: str, subject: str, body: str, reply_to: str | None = None) -> dict:
        of = self._mail(reply_to) if reply_to else {}
        to, title = to or of.get("from") or "", of.get("subject") or ""
        subject = subject or (title if title.lower().startswith("re:") else f"Re: {title}" if title else "")
        if not to or self.state is None:
            return {"ok": False, "error": "say who it is for" if not to else "there is no place to keep a draft"}
        did = f"nova-{uuid.uuid4().hex[:12]}"
        have = dict(self.state.get_state(K_DRAFTS, {}) or {})
        have[did] = {"to": to, "subject": subject, "body": body, "reply_to": reply_to or "", "box": self._box(of)}
        self.state.set_state(K_DRAFTS, dict(list(have.items())[-20:]))
        return {"ok": True, "draft_id": did, "to": to, "subject": subject}

    def send(self, draft_id: str) -> dict:
        have = dict((self.state.get_state(K_DRAFTS, {}) if self.state is not None else {}) or {})
        d = have.pop(draft_id, None)
        if d is None:
            return {"ok": False, "error": "that draft is gone"}
        got = self._ask(SEND.format(reply=f" It answers the mail with the id {d['reply_to']}{d['box']}, in the same thread." if d["reply_to"] else "", **{
            k: d[k] for k in ("to", "subject", "body")}), SEND_SHAPE, changes=True)
        if got.get("sent") is not True:
            return {"ok": False, "error": got.get("error") or "the service did not confirm it; look in the sent mail before trying again"}
        self.state.set_state(K_DRAFTS, have)
        return {"ok": True}


def sources(services, kind: str, kept: Kept, state) -> list[ServiceSource]:
    """Every account that holds this kind of thing, each with all the ways to it."""
    by: dict[tuple, list] = {}
    for r in services.holding(kind):
        by.setdefault((mcp_find.key(r["label"]), owner(r)), []).append(r)
    chains = [sorted(rows, key=lambda r: not direct(r)) for rows in by.values()]
    labels = [c[0]["label"] for c in chains]
    return [ServiceSource(services, kind, c, kept, state, c[0]["label"] if labels.count(c[0]["label"]) == 1 else f"{c[0]['label']} ({c[0]['who']})")
            for c in chains]
