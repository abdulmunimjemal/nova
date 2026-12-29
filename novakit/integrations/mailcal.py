"""The user's mail and calendar, over everything that is connected: the gws program where it is signed in (the quickest), and
every service that holds them in a program of theirs (mail_services.py). An address that both have is read once, with gws, and
over the service when gws fails.

One place reads them, for the tools (check_email, calendar...), the morning brief, the regular checks and the meeting
briefs. A source that could not be read is never taken for an empty one: every reading says what it found AND which
sources it could not read, with the reason, and the caller passes both on.
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Callable, NamedTuple

from novakit.core.log import log as nova_log
from novakit.integrations import connectors, delegate, mail_services
from novakit.integrations.connectors._common import ON_SCREEN, parse_iso, short
from novakit.safety.redact import redact

K_READ = "mail.read_at"                  # {source: until when its mail was read}: one that failed is read from there
BACK = timedelta(days=3)                 # at most this far back after a source could not be read for a while


class Reading(NamedTuple):
    """items: mail newest first, events in order of time. problems: {source: why it could not be read}."""
    items: list
    problems: dict
    sources: list

    def note(self) -> str:
        """For the model, "" when everything was read."""
        if not self.problems:
            return ""
        why = "; ".join(f"{k}: {v}" for k, v in self.problems.items())
        rest = [s for s in self.sources if s not in self.problems]
        if rest:
            return f"COULD NOT BE READ: {why}\nWhat is here is only from {', '.join(rest)}. Say so, never that the rest is empty."
        return f"COULD NOT BE READ: {why}\nSo you do not know what is there: never say that it is empty or clear. {ON_SCREEN}"


class Source:
    """One account that Nova reads with the gws program. spare: the same one in the user's services, for when gws fails."""

    def __init__(self, google, account: str, spare: list | None = None):
        self.g, self.name, self.spare = google, account, spare or []

    def _or(self, do: Callable[[], list], otherwise: Callable) -> list:
        try:
            return do()
        except Exception:
            if not self.spare:
                raise
            return otherwise(self.spare[0])

    def events(self, start: str, end: str, asked: bool = True) -> list[dict]:
        return self._or(lambda: self.g.events(self.name, start, end), lambda s: s.events(start, end, asked))

    def mail(self, since: str, query: str = "", limit: int = 0, asked: bool = True) -> list[dict]:
        return self._or(lambda: self.g.new_mail(self.name, since, **{k: v for k, v in (("query", query), ("limit", limit)) if v}),
                        lambda s: s.mail(since, query, limit or 15, asked))

    def read(self, mid: str) -> dict:
        return self.g.read_mail(self.name, mid)

    def draft(self, to: str, subject: str, body: str, reply_to: str | None = None) -> dict:
        return self.g.create_draft(self.name, to, subject, body, in_reply_to=reply_to)

    def send(self, draft_id: str) -> dict:
        return self.g.send_draft(self.name, draft_id)


def _when(value) -> float:
    try:
        return parse_iso(value).timestamp()
    except (TypeError, ValueError):
        return 0.0


class MailCalendar:
    """google: the gws connector (or a stand-in), None without it. state: Nova's store. services: services.Services or None."""

    def __init__(self, google=connectors.google, state=None, now: Callable[[], datetime] = datetime.now,
                 log: Callable[[str], None] = nova_log, services=None):
        self.google, self.state, self.now, self.log, self.services = google, state, now, log, services
        self._lock = threading.Lock()
        self._kept = mail_services.Kept(now)
        self._emails: dict[str, str] | None = None       # {gws account: address}, asked once
        self._from: dict[str, str] = {}                  # {mail id: the source it was seen in}

    # ---- what there is
    def sources(self, kind: str) -> list:
        """Everything that holds this kind ("mail" or "calendar")."""
        g, own = self.google, []
        if g is not None and (not hasattr(g, "configured") or g.configured()):
            own = list(g.signed_in() if hasattr(g, "signed_in") else g.accounts())
        others = mail_services.sources(self.services, kind, self._kept, self.state) if self.services is not None else []
        emails = self._addresses() if own and others else {}
        spare = {n: [s for s in others if s.who.lower() == emails.get(n)] for n in own}
        used = [s.id for some in spare.values() for s in some]
        return [Source(g, n, spare[n]) for n in own] + [s for s in others if s.id not in used]

    def _addresses(self) -> dict[str, str]:
        with self._lock:
            if self._emails is None:
                try:
                    self._emails = self.google.emails() if hasattr(self.google, "emails") else {}
                except Exception:
                    self._emails = {}
            return self._emails

    def connected(self, kind: str = "") -> bool:
        g, kinds = self.google, (kind,) if kind else ("mail", "calendar")
        return bool(g is not None and (not hasattr(g, "configured") or g.configured())
                    or self.services is not None and any(self.services.holding(k) for k in kinds))

    def _named(self, kind: str, account: str) -> list[Source]:
        """The sources that the account's name means; all of them for none or "all", the value the tools document."""
        some, key = self.sources(kind), str(account or "").strip().lower()
        if key in ("", "all"):
            return some
        return [s for s in some if s.name.lower() == key] or [s for s in some if key in s.name.lower()]

    # ---- reading
    def _read(self, kind: str, account: str, read: Callable[[Source], list]) -> Reading:
        """Every source at the same time."""
        some = self._named(kind, account)
        if not some:
            return Reading([], {account or kind: self._missing(kind, account)}, [])
        items, problems = [], {}

        def one(s: Source):
            try:
                return [{**x, "account": s.name} for x in read(s) if isinstance(x, dict)], ""
            except Exception as e:
                self.log(f"  (could not read {s.name}: {type(e).__name__})")
                return [], short(redact(str(e)), 240) or type(e).__name__
        with ThreadPoolExecutor(max_workers=min(8, len(some))) as pool:
            for s, (got, why) in zip(some, pool.map(one, some)):
                items += got
                if why:
                    problems[s.name] = why
        if kind == "mail":
            self._from = dict(list({**self._from, **{str(x.get("id")): x["account"] for x in items}}.items())[-500:])
        seen, once = set(), []                           # what a service shows that is here already is the same event or mail
        own = {s.name for s in some if isinstance(s, Source)}
        for x in items:
            at = _when(x.get("start") or x.get("date"))
            k = (at, str(x.get("title") or x.get("subject")).strip().lower(), str(x.get("from") or "").lower()) if at else id(x)
            if k not in seen or x["account"] in own:
                seen.add(k)
                once.append(x)
        return Reading(once, problems, [s.name for s in some])

    def _missing(self, kind: str, account: str) -> str:
        have = ", ".join(s.name for s in self.sources(kind))
        return f"there is no {kind} account called {account}, only {have}." if have else f"no {kind} is connected to you."

    def events(self, start: str, end: str, account: str = "", asked: bool = True) -> Reading:
        """asked: the user waits for it; else it is for a regular look, which may take its time and needs no newer reading."""
        r = self._read("calendar", account, lambda s: s.events(start, end, asked))
        return r._replace(items=sorted(r.items, key=lambda e: _when(e.get("start"))))

    def mail(self, since: str, query: str = "", limit: int = 15, account: str = "") -> Reading:
        r = self._read("mail", account, lambda s: s.mail(since, query, limit))
        return r._replace(items=sorted(r.items, key=lambda m: _when(m.get("date")), reverse=True))

    def new_mail(self, since: datetime) -> Reading:
        """For the regular checks. A source that could not be read last time is read from where it was left."""
        left = dict((self.state.get_state(K_READ, None) if self.state is not None else None) or {})

        def start(s: Source) -> datetime:
            try:
                return max(min(datetime.fromisoformat(left[s.name]), since), self.now() - BACK)
            except (KeyError, TypeError, ValueError):
                return since
        if not self.connected("mail"):
            return Reading([], {}, [])
        r = self._read("mail", "", lambda s: s.mail(start(s).astimezone().isoformat(), asked=False))
        now_left = {n: left.get(n) or since.isoformat() for n in r.problems}
        if self.state is not None and now_left != left:
            with self._lock:
                self.state.set_state(K_READ, now_left)
        return r

    # ---- one mail
    def _one(self, account: str, do: Callable[[Source], dict], mid: str | None = None) -> dict:
        s = next(iter(self._named("mail", account or self._from.get(str(mid), ""))), None)
        try:
            return do(s) if s else {"ok": False, "error": self._missing("mail", account)}
        except Exception as e:
            return {"ok": False, "error": short(redact(str(e)), 240) or type(e).__name__}

    def read(self, account: str, mid: str) -> dict:
        return self._one(account, lambda s: s.read(mid), mid)

    def draft(self, account: str, to: str, subject: str, body: str, reply_to: str | None = None) -> dict:
        r = self._one(account, lambda s: {"account": s.name, **s.draft(to, subject, body, reply_to)}, reply_to)
        if r.get("draft_id"):
            self._from[r["draft_id"]] = r["account"]
        return r

    def send(self, account: str, draft_id: str) -> dict:
        return self._one(account, lambda s: s.send(draft_id), draft_id)


def get(brain) -> MailCalendar:
    """The one of this Nova."""
    m = getattr(brain, "mailcal", None)
    if m is None:
        try:
            services = delegate.get(brain).services
        except Exception:
            services = None
        m = brain.mailcal = MailCalendar(state=getattr(brain, "store", None), services=services)
    return m
