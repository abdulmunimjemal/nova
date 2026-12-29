"""The morning brief and the meeting heads-up: when they are due, how they are made, and how they are offered."""
from __future__ import annotations

from datetime import datetime, timedelta
from novakit.assistant.todo import iso, to_dt
from novakit.assistant.proactive_signals import (
    Config,
    _parse_dt,
    event_is_meeting,
    is_quiet,
    today,
)
from novakit.assistant.proactive_prompts import make_think  # noqa: F401  (novakit/app/runtime.py reads it here)
from novakit.assistant.proactive_state import (
    HEADSUP_MIN,
    K_BRIEF_OFFERED,
    K_CALENDAR,
    K_HEADSUP,
    K_LAST_BRIEF,
    K_LAST_BRIEF_AT,
    K_LAST_CHECK,
    K_PENDING,
    _safe,
    log,
)


class ProactiveBriefs:
    """The morning brief and the meeting heads-up: when they are due, how they are made, and how they are offered."""

    def _refresh_calendar(self, now: datetime, force: bool = False) -> None:
        if not _safe(lambda: self.mailcal.connected("calendar"), False):
            return
        cal = self._get(K_CALENDAR, {}) or {}
        fresh = (self._cal_fetched_at and now - self._cal_fetched_at < timedelta(minutes=15)
                 and cal.get("date") == now.date().isoformat())
        if fresh and not force:
            return
        self._cal_fetched_at = now
        r = self.mailcal.events(*today(now), asked=False)
        # What could not be read now is as it was when it was read last today.
        old = [ev for ev in cal.get("events") or [] if cal.get("date") == now.date().isoformat() and ev.get("account") in r.problems]
        self._set(K_CALENDAR, {"date": now.date().isoformat(), "fetched_at": iso(now), "problems": r.problems, "events": [
            {k: ev.get(k) for k in ("id", "title", "start", "end", "all_day", "location", "link", "attendees", "series", "about",
                                     "html_link", "account", "declined", "my_response") if k in ev}
            for ev in r.items + old]})

    def _meeting_heads_up(self, now: datetime, cfg: Config) -> None:
        """A few minutes before each meeting, like a human assistant: say it, offer to open the call."""
        if is_quiet(now, cfg):
            return
        cal = self._get(K_CALENDAR, {}) or {}
        told = set(self._get(K_HEADSUP, []) or [])
        for ev in cal.get("events") or []:
            if ev.get("all_day") or not event_is_meeting(ev):
                continue
            start = _parse_dt(ev.get("start"))
            mins = (start - now).total_seconds() / 60
            key = f"{ev.get('id') or ev.get('title')}@{ev.get('start')}"
            if key in told or not (0 < mins <= HEADSUP_MIN + 0.5):
                continue
            told.add(key)
            self._set(K_HEADSUP, sorted(told)[-50:])
            title = ev.get("title") or "Your meeting"
            link = ev.get("link") or ev.get("location") or ""
            n = max(1, round(mins))
            spoken = f"{title} starts in {n} minute{'s' if n != 1 else ''}." + (" Say open it to join." if link else "")
            body = f"{title} at {start:%H:%M}." + (f" Call link: {link}" if link else "")
            self._deliver(self._make_notice("meeting", "urgent", f"{title} in {n} min", body, spoken, cfg, False,
                                            {"event": {k: ev.get(k) for k in ("title", "start", "link", "location")}}))

    def _brief_due(self, now: datetime, cfg: Config) -> bool:
        if not cfg.brief_enabled:
            return False
        if self._get(K_LAST_BRIEF) == now.date().isoformat():
            return False
        if now.time() < cfg.brief_time or is_quiet(now, cfg):
            return False
        if self._get(K_BRIEF_OFFERED) == now.date().isoformat():
            return False  # the catch-up offered it after a sleep: given when they ask for it (morning_brief)
        if self.held is not None and self.held(datetime.combine(now.date(), cfg.brief_time)):
            return False  # brief time passed while the Mac slept: the catch-up offers it instead
        if self._brief_retry_after and now < self._brief_retry_after:
            return False
        if not self._user_active():
            return False  # laptop closed or not in use: wait for the first use after brief time
        return not self._meeting()

    def brief_missed(self, in_gap, now: datetime | None = None) -> datetime | None:
        """Today's brief time, when it passed inside a gap (in_gap(when)) and today's brief was not given."""
        now = now or self.now()
        cfg = self.cfg()
        at = datetime.combine(now.date(), cfg.brief_time)
        if not cfg.brief_enabled or at > now or self._get(K_LAST_BRIEF) == now.date().isoformat():
            return None
        if self._get(K_BRIEF_OFFERED) == now.date().isoformat() or not self.has_connector():
            return None
        return at if in_gap(at) else None

    def offer_brief(self, now: datetime | None = None) -> None:
        """The catch-up offered today's brief: it is not given on its own today; the user asks for it."""
        self._set(K_BRIEF_OFFERED, (now or self.now()).date().isoformat())

    # ---------------------------------------------------------------- brief
    def run_brief_now(self, deliver: bool = True) -> dict | None:
        """Make the brief now (menu item or voice command). Bypasses the time, quiet-hour and
        meeting rules and counts as today's brief. With deliver=False the caller speaks it."""
        with self._lock:
            return self._do_brief(self.cfg(), manual=True, deliver=deliver)

    def _do_brief(self, cfg: Config, manual: bool, deliver: bool = True) -> dict | None:
        now = self.now()
        self._refresh_calendar(now, force=True)
        events = (self._get(K_CALENDAR, {}) or {}).get("events") or []
        last_brief_at = to_dt(self._get(K_LAST_BRIEF_AT))
        since = max(last_brief_at or now - timedelta(hours=24), now - timedelta(hours=36))
        items = self._collect_new(since, now, cfg)
        mail = [i for i in items if i["type"] == "email" and i.get("unread") is not False]
        others = [i for i in items if i["type"] not in ("email", "event_soon")]
        active, waiting = self._tasks()
        pending = self._get(K_PENDING, []) or []
        if not manual and not self.has_connector() and not (events or items or active or waiting or pending):
            # Nothing to read and nothing to say (a new Mac with no account): no model call, no "Google is not
            # connected" line. Counted as today's brief so it is not retried every tick.
            self._set(K_LAST_BRIEF, now.date().isoformat())
            log.info("brief skipped: no connector and nothing to say")
            return None
        digest = {
            **self._context(now, cfg),
            "kind": "brief",
            "calendar_today": sorted(
                [{"title": e.get("title"), "start": e.get("start"), "end": e.get("end"),
                  "account": e.get("account"), "location": e.get("location"),
                  "is_meeting": event_is_meeting(e)} for e in events],
                key=lambda e: str(e.get("start") or "")),
            "unread_mail": self._public(mail),
            "messages": self._public(others),
            "open_tasks": active,
            "waiting_on_user": waiting,
            "held_overnight": [{"title": p.get("title"), "body": p.get("body")} for p in pending],
            "could_not_read": {**self._connector_status(), **self.unread},
        }
        try:
            out = self.think("brief", digest) or {}
        except Exception as e:
            self._failed("brief", e)
            log.exception("brief think failed")
            self._brief_retry_after = now + timedelta(minutes=10)
            return None
        if self._stop.is_set() and not manual:
            return None
        written = str(out.get("written") or "").strip()
        spoken = str(out.get("spoken") or "").strip()
        if not written and not spoken:
            log.warning("brief came back empty")
            self._brief_retry_after = now + timedelta(minutes=10)
            return None
        self._brief_retry_after = None
        self.last_error = self.last_error_at = None
        self._set(K_LAST_BRIEF, now.date().isoformat())
        self._set(K_LAST_BRIEF_AT, iso(now))
        self._set(K_LAST_CHECK, iso(now))  # the brief covers everything up to now
        self._set(K_PENDING, [])
        for it in items:
            self._mark_seen(it)
        suggested = [t for t in (out.get("suggested_tasks") or []) if isinstance(t, dict) and t.get("title")]
        notice = self._make_notice(
            kind="brief", urgency="normal", title=str(out.get("title") or "Your morning brief"),
            body=written or spoken, spoken=spoken, cfg=cfg, manual=manual,
            meta={"suggested_tasks": suggested, "items": len(items), "date": now.date().isoformat()})
        log.info("brief ready (%d items, manual=%s)", len(items), manual)
        if deliver:
            self._deliver(notice)
        return notice
