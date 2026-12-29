"""Nova's proactive engine: morning brief, periodic checks, quiet hours, rate limits.

The engine never decides on its own what matters. It gathers new items, removes the
ones already seen, and asks the model through the think(kind, digest) callback that Nova
provides. It then turns the answer into notices and hands them to deliver(notice), which
picks the channel (speech, notification, mascot nudge). Timing is the engine's job:
when to brief, when to check, when to hold a notice back, and how to batch.

Settings are read on every tick (the user changes them by voice), never cached.
"""
from __future__ import annotations

import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from novakit.assistant.todo import iso, to_dt
from novakit.brain.providers import runtime_errors
from novakit.integrations import mailcal as mailcal_mod
from novakit.assistant.proactive_signals import (
    Config,
    _conn,
    _parse_dt,
    at_the_mac,
    check_interval,
    in_meeting,
    is_busy_hours,
    is_quiet,
    read_config,
    screen_is_on,
    suggest_channel,
)
from novakit.assistant.proactive_prompts import make_think  # noqa: F401  (novakit/app/runtime.py reads it here)
from novakit.assistant.proactive_state import (
    K_CALENDAR,
    K_LAST_BRIEF_AT,
    K_LAST_CHECK,
    K_PENDING,
    K_SENT,
    K_URGENT,
    LOG_PATH,
    LOOKAHEAD_MIN,
    MAX_ITEMS_PER_DIGEST,
    MAX_PER_HOUR,
    MAX_URGENT_PER_HOUR,
    MIN_GAP_MIN,
    SERVICES_FRESH_MIN,
    SERVICES_WAIT_MIN,
    _clip,
    _safe,
    log,
    setup_logging,
)
from novakit.assistant.proactive_briefs import ProactiveBriefs


# --------------------------------------------------------------------------- prompts


# --------------------------------------------------------------------------- config


# --------------------------------------------------------------------------- macOS presence


# --------------------------------------------------------------------------- helpers


# --------------------------------------------------------------------------- engine

class Proactive(ProactiveBriefs):
    """Background scheduler for the morning brief and periodic checks.

    Proactive(store, settings, connectors, think, deliver, is_user_active=None, *,
              is_screen_on=None, in_meeting_fn=None, now=None, tick_seconds=20, log_path=LOG_PATH)

    - think(kind, digest) -> dict, kind "brief" or "check" (use PROMPTS[kind] for prompt and schema).
    - deliver(notice) -> optional str (the channel used; stored with store.mark_notice).
    - is_user_active() -> bool, is_screen_on() -> bool: default macOS; in_meeting_fn() -> bool: default the calendar.
    - now() -> naive local datetime (inject a fake clock in tests).
    """

    def __init__(self, store, settings, connectors, think: Callable[[str, dict], dict],
                 deliver: Callable[[dict], Any], is_user_active: Callable[[], bool] | None = None, *,
                 is_screen_on: Callable[[], bool] | None = None,
                 in_meeting_fn: Callable[[], bool] | None = None,
                 now: Callable[[], datetime] | None = None,
                 tick_seconds: float = 20, log_path: Path | str | None = LOG_PATH, services=None, mailcal=None,
                 deferred: Callable[[], Any] | None = None):
        self.services = services             # what the user connected to their own agent (novakit/integrations/services.py)
        self._services_wait: datetime | None = None
        self.store, self.settings, self.connectors = store, settings, connectors
        self.think, self.deliver = think, deliver
        # () -> why the model cannot be asked now (no connection, no credit), or None: runtime_errors.TRACKER.deferred
        self._deferred_fn = deferred or runtime_errors.TRACKER.deferred
        self._user_active_fn = is_user_active or at_the_mac
        self._screen_on_fn = is_screen_on or screen_is_on
        self._in_meeting_fn = in_meeting_fn or (lambda: in_meeting(self.store, self.now()))
        self.now = now or datetime.now
        # the mail and calendar of everything that is connected
        self.mailcal = mailcal or mailcal_mod.MailCalendar(_conn(connectors, "google"), store, self.now)
        self.tick_seconds = tick_seconds
        self.log_path = log_path
        self._stop = threading.Event()
        self._job = None
        self._lock = threading.RLock()
        self._brief_retry_after: datetime | None = None
        self._cal_fetched_at: datetime | None = None
        self.last_error: str | None = None
        self.last_error_at: str | None = None
        self.waiting_for: str | None = None   # why the last tick left the model alone (a keydoctor code), else None
        self.unread: dict[str, str] = {}     # what the last look could not read, and why
        self.held: Callable[[datetime], bool] | None = None   # came due while the Mac slept (the catch-up)

    # ---------------------------------------------------------------- lifecycle
    def start(self, clock) -> None:
        """Looks now and every tick_seconds on the clockwork; each look may ask the model, so it runs on a short
        thread of its own. A failing look waits longer each time (the clockwork's backoff)."""
        if self._job is not None and not self._job.cancelled:
            return
        if self.log_path:
            try:
                setup_logging(Path(self.log_path))
            except Exception:
                pass
        self._stop.clear()
        self._job = clock.every("proactive", self.tick_seconds, self.tick, slow=True, first=0)
        log.info("proactive engine started")

    def stop(self) -> None:
        """No look starts after this. A model call in flight finishes in the background but nothing more is
        delivered after stop()."""
        self._stop.set()
        if self._job is not None:
            self._job.cancel()
        log.info("proactive engine stopped")

    def poke(self) -> None:
        """Run a tick soon (for example right after the laptop wakes or settings change)."""
        if self._job is not None:
            self._job.poke()

    # ---------------------------------------------------------------- presence
    def cfg(self) -> Config:
        return read_config(self.settings)

    def _user_active(self) -> bool:
        return bool(_safe(self._user_active_fn, False))

    def _screen_on(self) -> bool:
        return bool(_safe(self._screen_on_fn, True))

    def _meeting(self) -> bool:
        return bool(_safe(self._in_meeting_fn, False))

    # ---------------------------------------------------------------- state
    def _get(self, key, default=None):
        try:
            v = self.store.get_state(key, default)
            return default if v is None else v
        except Exception:
            log.exception("get_state(%s) failed", key)
            return default

    def _set(self, key, value) -> None:
        try:
            self.store.set_state(key, value)
        except Exception:
            log.exception("set_state(%s) failed", key)

    # ---------------------------------------------------------------- tick
    def tick(self) -> None:
        """One scheduling step. Safe to call directly (tests drive it with a fake clock)."""
        if self._stop.is_set():
            return
        with self._lock:
            cfg = self.cfg()  # re-read every tick
            now = self.now()
            if not self._screen_on():
                return  # asleep or locked: skip; the next unlocked tick catches up once
            why = _safe(self._deferred_fn, None)
            self.waiting_for = getattr(why, "code", None) if why else None
            if why:
                # No connection or no credit: no mail or calendar read, no model call. It tries again once the back-off
                # ends or any call anywhere has worked. What is already held may still be delivered.
                self._meeting_heads_up(now, cfg)
                self._flush_pending(cfg, manual=False)
                return
            self._refresh_calendar(now)
            self._meeting_heads_up(now, cfg)
            brief = self._brief_due(now, cfg)
            if self._look_in_services(now, cfg, brief):
                return  # the brief waits for it
            if brief:
                self._do_brief(cfg, manual=False)
                return
            if self._check_due(now, cfg):
                self._do_check(cfg, manual=False)
            self._flush_pending(cfg, manual=False)

    def _failed(self, what: str, e: BaseException) -> None:
        """Keep the last failure where the status view can show it. Nothing is said aloud."""
        self.last_error = f"{what}: {type(e).__name__}: {e}"
        self.last_error_at = iso(self.now())

    def status(self) -> dict:
        """What the status view shows: the last error and when, the last brief and check, and why the engine is waiting."""
        return {"last_error": self.last_error, "last_error_at": self.last_error_at,
                "last_brief_at": self._get(K_LAST_BRIEF_AT), "last_check_at": self._get(K_LAST_CHECK),
                "waiting_for": self.waiting_for}

    def _configured(self, name: str) -> bool:
        """The connector is set up on this Mac (its cheap local check)."""
        mod = _conn(self.connectors, name)
        return mod is not None and bool(_safe(mod.configured, False))

    def has_connector(self) -> bool:
        return bool(_safe(self.mailcal.connected, False)) or any(self._configured(n) for n in ("slack", "notion")) or self._has_services()

    def _has_services(self) -> bool:
        return self.services is not None and bool(_safe(self.services.configured, False))

    def _look_in_services(self, now: datetime, cfg: Config, brief: bool) -> bool:
        """Start reading the user's services when it is time (in the background; the next check gets what it finds).
        True while a due brief should wait for it."""
        if not cfg.checks_enabled or not self._has_services():
            return False
        age = _safe(self.services.age, None)
        old = age is None or age > timedelta(minutes=SERVICES_FRESH_MIN)
        if (brief and old or not is_quiet(now, cfg) and _safe(self.services.due, False)) and not self.services.reading:
            if _safe(lambda: self.services.refresh(self.services.since(), lambda found: self.poke()), False) and brief:
                self._services_wait = now
        if brief and self.services.reading:
            self._services_wait = self._services_wait or now
            return now - self._services_wait < timedelta(minutes=SERVICES_WAIT_MIN)
        self._services_wait = None
        return False


    def _check_due(self, now: datetime, cfg: Config) -> bool:
        if not cfg.checks_enabled:
            return False
        if not self.has_connector():
            return False  # nothing to read: no check, no model call (a new Mac before any account is added)
        if is_quiet(now, cfg) and not cfg.urgent_in_quiet:
            return False  # nothing could be delivered; the first check after quiet hours covers it
        if self._has_services() and _safe(self.services.fresh, False):
            return True  # something new was read in their services
        last = to_dt(self._get(K_LAST_CHECK))
        return last is None or now - last >= check_interval(now, cfg)

    # ---------------------------------------------------------------- gathering
    def _collect_new(self, since: datetime, now: datetime, cfg: Config) -> list[dict]:
        """New, unseen items since `since` from every connector, newest first, capped."""
        items: list[dict] = []
        since_iso = iso(since - timedelta(minutes=5))  # small overlap; dedupe removes repeats
        self.unread = {}
        if _safe(self.mailcal.connected, False):
            mail = self.mailcal.new_mail(since - timedelta(minutes=5))
            self.unread = {f"mail of {k}": v for k, v in mail.problems.items()}
            for m in mail.items:
                if not m.get("id"):
                    continue
                acc = m["account"]
                src = f"mail:{acc}"
                if self.store.seen(src, str(m["id"])):
                    continue
                items.append({
                    "id": f"{src}:{m['id']}", "_src": src, "_key": str(m["id"]),
                    "type": "email", "account": acc, "from": _clip(m.get("from"), 120),
                    "to": _clip(m.get("to"), 160), "subject": _clip(m.get("subject"), 200),
                    "snippet": _clip(m.get("snippet")), "date": m.get("date"),
                    "unread": m.get("unread"), "labels": m.get("labels") or [],
                    "_thread_id": m.get("thread_id"), "_raw_id": m["id"],
                })
            horizon = now + timedelta(minutes=LOOKAHEAD_MIN)
            cal = self._get(K_CALENDAR, {}) or {}
            if cal.get("date") == now.date().isoformat():
                self.unread.update({f"calendar of {k}": v for k, v in (cal.get("problems") or {}).items()})
            for ev in cal.get("events") or []:
                s = _parse_dt(ev.get("start"))
                if s is None or not (now <= s <= horizon):
                    continue
                key = f"{ev.get('id')}@{ev.get('start')}"
                if self.store.seen("event", key):
                    continue
                items.append({"id": f"event:{key}", "_src": "event", "_key": key, "type": "event_soon",
                              "account": ev.get("account"), "title": _clip(ev.get("title"), 200),
                              "start": ev.get("start"), "end": ev.get("end"),
                              "location": _clip(ev.get("location"), 160), "has_link": bool(ev.get("link")),
                              "attendees": len(ev.get("attendees") or [])})
        for name in ("slack", "notion"):
            if not self._configured(name):
                continue
            try:
                found = _conn(self.connectors, name).digest_since(since_iso) or []
            except Exception as e:
                found, self.unread[name] = [], _clip(str(e), 200) or type(e).__name__
            for it in found:
                if not isinstance(it, dict) or not it.get("id"):
                    continue
                if self.store.seen(name, str(it["id"])):
                    continue
                clean = {k: (_clip(v) if isinstance(v, str) else v) for k, v in it.items() if k != "id"}
                items.append({**clean, "id": f"{name}:{it['id']}", "_src": name, "_key": str(it["id"]),
                              "type": clean.get("type") or name})
        for it in (_safe(self.services.digest_since, []) or []) if self.services is not None else []:
            if not self.store.seen("service", it["id"]):
                items.append({**it, "id": f"service:{it['id']}", "_src": "service", "_key": it["id"]})
        items.sort(key=lambda x: str(x.get("date") or x.get("ts") or x.get("start") or ""), reverse=True)
        return items[:MAX_ITEMS_PER_DIGEST]

    def _tasks(self) -> tuple[list, list]:
        def slim(t):
            return {k: t.get(k) for k in ("id", "title", "details", "due_at", "status") if k in t}
        active = _safe(lambda: self.store.list_tasks(status="active"), []) or []
        waiting = _safe(lambda: self.store.list_tasks(status="waiting_on_user"), []) or []
        return [slim(t) for t in active][:30], [slim(t) for t in waiting][:30]

    def _recent_notices(self) -> list:
        ns = _safe(lambda: self.store.list_notices(limit=12), []) or []
        return [{"title": n.get("title"), "kind": n.get("kind"), "ts": n.get("ts") or n.get("created_at")}
                for n in ns if isinstance(n, dict)]

    @staticmethod
    def _public(items: list[dict]) -> list[dict]:
        return [{k: v for k, v in it.items() if not k.startswith("_")} for it in items]

    def _context(self, now: datetime, cfg: Config) -> dict:
        return {"now": now.strftime("%A %d %B %Y, %H:%M"), "quiet_hours": is_quiet(now, cfg),
                "busy_hours": is_busy_hours(now, cfg), "rules": cfg.rules}

    def _connector_status(self) -> dict:
        out = {}
        for name in ("slack", "notion"):
            if not self._configured(name):
                continue      # never set up: not a problem to report every day
            st = _safe(_conn(self.connectors, name).status, None)
            if st not in (None, "ok", {}):
                out[name] = st
        return out


    # ---------------------------------------------------------------- check
    def run_check_now(self, deliver: bool = True) -> dict:
        """Check everything now (menu or voice). Delivers what it finds right away, including held
        notices, ignoring rate limits and meeting holds (the user asked)."""
        with self._lock:
            return self._do_check(self.cfg(), manual=True, deliver=deliver)

    def look_now(self) -> list[str]:
        """The user asked what is new: read their services too. It takes about a minute, so the names of the services
        come back at once and what is found (or that nothing is) is delivered when it is there."""
        names = (_safe(lambda: self.services.labels(asked=True), []) or []) if self.services is not None else []
        if not names:
            return []

        def done(found: list) -> None:
            if self._stop.is_set():
                return
            with self._lock:
                r = self._do_check(self.cfg(), manual=True)
                if not r["notices"]:
                    n = "Nothing there needs you right now."
                    self._deliver(self._make_notice("update", "normal", "Looked in your services", f"{n} ({', '.join(names)})",
                                                    f"I looked in {', '.join(names)}. {n}", self.cfg(), True))
        started = _safe(lambda: self.services.refresh(self.services.since(), done, asked=True), False)
        return names if started or self.services.reading else []

    def _do_check(self, cfg: Config, manual: bool, deliver: bool = True) -> dict:
        now = self.now()
        last = to_dt(self._get(K_LAST_CHECK))
        since = last or now - max(check_interval(now, cfg), timedelta(hours=2))
        items = self._collect_new(since, now, cfg)
        result = {"at": iso(now), "since": iso(since), "new_items": len(items), "decision": "nothing",
                  "reason": "", "notices": [], "tasks_added": [], "drafts": [], "not_read": dict(self.unread)}
        if not items:
            self._set(K_LAST_CHECK, iso(now))
            result["reason"] = "nothing new"
            if manual:
                self._flush_pending(cfg, manual=True, deliver=deliver, result=result)
            return result
        active, waiting = self._tasks()
        digest = {**self._context(now, cfg), "kind": "check", "style": cfg.check_style, "in_meeting": self._meeting(),
                  "items": self._public(items), "open_tasks": active, "waiting_on_user": waiting,
                  "recent_notices": self._recent_notices()}
        try:
            out = self.think("check", digest) or {}
        except Exception as e:
            # Leave items unseen so the next scheduled check retries them; do not hammer the API.
            self._set(K_LAST_CHECK, iso(now))
            self._failed("check", e)
            log.exception("check think failed")
            result["reason"] = "error"
            return result
        self.last_error = self.last_error_at = None
        self._set(K_LAST_CHECK, iso(now))
        for it in items:
            self._mark_seen(it)
        if self._stop.is_set() and not manual:
            return result
        urgent, normal = self._apply_actions(out, items, active + waiting, now, result)
        log.info("check: %d new, decision=%s, urgent=%d, normal=%d, tasks=%d, drafts=%d. %s",
                 len(items), result["decision"], len(urgent), len(normal), len(result["tasks_added"]),
                 len(result["drafts"]), result["reason"])

        self._deliver_urgent(urgent, normal, now, cfg, manual, deliver, result)
        if normal:
            pending = (self._get(K_PENDING, []) or []) + normal
            self._set(K_PENDING, pending)
        self._flush_pending(cfg, manual=manual, deliver=deliver, result=result)
        return result

    def _apply_actions(self, out: dict, items: list, open_tasks: list, now, result: dict) -> tuple[list, list]:
        """Carry out what the model decided for a check: add tasks, draft replies, and sort notices into
        (urgent, normal). Fills result in place."""
        by_id = {it["id"]: it for it in items}
        result["decision"] = str(out.get("decision") or "nothing")
        result["reason"] = str(out.get("reason") or "")
        urgent, normal = [], []
        open_titles = {str(t.get("title") or "").strip().lower() for t in open_tasks}
        for a in out.get("items") or []:
            if not isinstance(a, dict):
                continue
            act = a.get("action")
            if act == "add_task":
                title = str(a.get("title") or "").strip()
                if title and title.lower() not in open_titles:
                    tid = _safe(lambda: self.store.add_task(
                        title, details=str(a.get("task_details") or a.get("body") or ""), status="active",
                        source="nova", due_at=(a.get("task_due") or None)), None)
                    open_titles.add(title.lower())
                    result["tasks_added"].append({"id": tid, "title": title})
            elif act == "draft_reply":
                d = self._make_draft(a, by_id)
                if d:
                    result["drafts"].append(d)
                    normal.append({"title": str(a.get("title") or f"Draft reply ready: {d['subject']}"),
                                   "body": str(a.get("body") or "I drafted a reply. Say send it or edit it."),
                                   "source_ids": a.get("source_ids") or [], "ts": iso(now),
                                   "meta": {"approval": {"action": "send_draft", **d}}})
            elif act in ("notify", "urgent"):
                entry = {"title": str(a.get("title") or "Something for you"), "body": str(a.get("body") or ""),
                         "spoken": str(a.get("spoken") or ""), "source_ids": a.get("source_ids") or [],
                         "ts": iso(now), "meta": {}}
                (urgent if act == "urgent" else normal).append(entry)
        return urgent, normal

    def _deliver_urgent(self, urgent: list, normal: list, now, cfg: Config, manual: bool, deliver: bool,
                        result: dict) -> None:
        """Send urgent notices now, or move them to the normal queue (quiet hours, alert storms)."""
        quiet = is_quiet(now, cfg)
        for u in urgent:
            if quiet and not cfg.urgent_in_quiet and not manual:
                normal.append(u)  # hold for the morning
                continue
            if not manual and len(self._last_hour(K_URGENT, now)) >= MAX_URGENT_PER_HOUR:
                normal.append(u)  # safety valve against alert storms
                continue
            n = self._make_notice("alert", "urgent", u["title"], u["body"], u["spoken"], cfg, manual,
                                  {"source_ids": u["source_ids"]})
            if deliver:
                self._deliver(n)
                self._log_sent(K_URGENT, now)
            result["notices"].append(n)

    def _make_draft(self, a: dict, by_id: dict) -> dict | None:
        ref = a.get("reply_to_item") or next(iter(a.get("source_ids") or []), "")
        it = by_id.get(ref)
        body = str(a.get("draft_body") or "").strip()
        if not it or it.get("type") != "email" or not body:
            log.info("draft skipped (item %r not an email in this digest, or empty body)", ref)
            return None
        subj = it.get("subject") or ""
        subj = subj if subj.lower().startswith("re:") else f"Re: {subj}".strip()
        to = it.get("from") or ""
        res = _safe(lambda: self.mailcal.draft(it["account"], to, subj, body, it.get("_raw_id")), None)
        if not isinstance(res, dict):
            return None
        draft_id = res.get("id") or res.get("draft_id") or (res.get("draft") or {}).get("id")
        if not draft_id:
            log.warning("create_draft returned no id: %s", _clip(res, 200))
            return None
        return {"account": it["account"], "draft_id": draft_id, "to": to, "subject": subj,
                "body": body, "item_id": ref}

    def _mark_seen(self, it: dict) -> None:
        _safe(lambda: self.store.mark_seen(it["_src"], it["_key"]), None)

    # ---------------------------------------------------------------- rate limit and delivery
    def _last_hour(self, key: str, now: datetime) -> list[datetime]:
        """When notices of this log were delivered in the last hour."""
        return [t for t in map(to_dt, self._get(key, []) or []) if t and t > now - timedelta(hours=1)]

    def _log_sent(self, key: str, now: datetime) -> None:
        self._set(key, [iso(t) for t in self._last_hour(key, now)] + [iso(now)])

    def _rate_ok(self, now: datetime) -> bool:
        sent = self._last_hour(K_SENT, now)
        return len(sent) < MAX_PER_HOUR and not (sent and now - max(sent) < timedelta(minutes=MIN_GAP_MIN))

    def _flush_pending(self, cfg: Config, manual: bool, deliver: bool = True, result: dict | None = None) -> None:
        pending = self._get(K_PENDING, []) or []
        if not pending:
            return
        now = self.now()
        if not manual:
            if is_quiet(now, cfg):
                return  # held for the morning brief
            if not self._rate_ok(now):
                return
            if not self._user_active():
                return
            if self._meeting():
                return  # hold non-urgent notices until the call ends
        notice = self._batch_notice(pending, cfg, manual)
        self._set(K_PENDING, [])
        if deliver:
            self._deliver(notice)
            self._log_sent(K_SENT, now)
        if result is not None:
            result["notices"].append(notice)

    def _batch_notice(self, pending: list[dict], cfg: Config, manual: bool) -> dict:
        approvals = [p["meta"]["approval"] for p in pending if (p.get("meta") or {}).get("approval")]
        sources = [s for p in pending for s in (p.get("source_ids") or [])]
        if len(pending) == 1:
            p = pending[0]
            spoken = p.get("spoken") or (p.get("body") or p["title"])
            return self._make_notice("update", "normal", p["title"], p.get("body") or "", spoken, cfg, manual,
                                     {"source_ids": sources, "approvals": approvals})
        title = f"{len(pending)} things for you"
        body = "\n".join(f"- {p['title']}: {p.get('body') or ''}".rstrip(": ") for p in pending)
        spoken = f"{len(pending)} things came in. " + " ".join(
            (p.get("spoken") or p.get("body") or p["title"]).strip() for p in pending)
        return self._make_notice("update", "normal", title, body, spoken, cfg, manual,
                                 {"source_ids": sources, "approvals": approvals, "batched": len(pending)})

    def _make_notice(self, kind, urgency, title, body, spoken, cfg: Config, manual: bool, meta=None) -> dict:
        now = self.now()
        ctx = {"quiet_hours": is_quiet(now, cfg) and not manual, "in_meeting": self._meeting(),
               "user_active": self._user_active(), "manual": manual, "speak_updates": cfg.check_style != "quiet"}
        nid = _safe(lambda: self.store.add_notice(kind, title, body, urgency=urgency,
                                                  meta={**(meta or {}), "spoken": spoken}), None)
        notice = {"id": nid, "kind": kind, "urgency": urgency, "title": title, "body": body,
                  "spoken": spoken, "meta": meta or {}, "context": ctx, "at": iso(now)}
        notice["suggested_channel"] = suggest_channel(notice)
        return notice

    def _deliver(self, notice: dict) -> None:
        try:
            via = self.deliver(notice)
        except Exception:
            log.exception("deliver failed for %r", notice.get("title"))
            return
        if notice.get("id") is not None:
            _safe(lambda: self.store.mark_notice(notice["id"], delivered_via=via or notice.get(
                "suggested_channel")), None)
