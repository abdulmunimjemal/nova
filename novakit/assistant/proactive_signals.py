"""When Nova may speak up: the settings read for it, quiet hours and busy hours, and what the Mac says about the person being at it or in a meeting."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from datetime import time as dtime
from novakit.assistant.proactive_prompts import CHECK_STYLES
from novakit.assistant.proactive_state import ACTIVE_IDLE_S, K_CALENDAR, log


@dataclass
class Config:
    """What the user sets (novakit/settings: brief, quiet_hours, urgent_breaks_quiet_hours, checks, rules)."""
    brief_enabled: bool = True
    brief_time: dtime = dtime(8, 30)
    quiet_start: dtime = dtime(22, 0)
    quiet_end: dtime = dtime(7, 0)
    urgent_in_quiet: bool = True
    checks_enabled: bool = True
    check_style: str = "balanced"   # checks.style: quiet | balanced | eager (how much to tell)
    busy_days: tuple = (0, 1, 2, 3, 4)
    busy_start: dtime = dtime(9, 0)
    busy_end: dtime = dtime(19, 0)
    busy_every: int = 30
    other_every: int = 120
    rules: list = field(default_factory=list)


DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _hhmm(v, default: dtime) -> dtime:
    """"HH:MM", as the settings keep times; default when it is not one."""
    try:
        h, m = str(v).split(":")
        return dtime(int(h), int(m))
    except (TypeError, ValueError):
        return default


def _minutes(v, default: int) -> int:
    try:
        return max(1, int(v))
    except (TypeError, ValueError):
        return default


def read_config(settings) -> Config:
    """The settings (a Settings object or a plain dict) as a Config; what is not set keeps its default. Read on every
    tick: the user changes them by voice."""
    s = (settings if settings is None or isinstance(settings, dict) else settings.get()) or {}
    c = Config()
    b = s.get("brief") or {}
    c.brief_enabled = bool(b.get("enabled", True))
    c.brief_time = _hhmm(b.get("time"), c.brief_time)
    q = s.get("quiet_hours")
    if isinstance(q, (list, tuple)) and len(q) == 2:
        c.quiet_start, c.quiet_end = _hhmm(q[0], c.quiet_start), _hhmm(q[1], c.quiet_end)
    elif q is not None:
        c.quiet_start = c.quiet_end = dtime(0, 0)  # turned off: an empty window
    c.urgent_in_quiet = bool(s.get("urgent_breaks_quiet_hours", c.urgent_in_quiet))
    ch = s.get("checks") or {}
    c.checks_enabled = bool(ch.get("enabled", True))
    c.check_style = ch.get("style") if ch.get("style") in CHECK_STYLES else "balanced"
    days = {str(d)[:3].lower() for d in ch.get("busy_days") or []}
    c.busy_days = tuple(i for i, d in enumerate(DAYS) if d in days) or c.busy_days
    c.busy_start, c.busy_end = _hhmm(ch.get("busy_start"), c.busy_start), _hhmm(ch.get("busy_end"), c.busy_end)
    c.busy_every = _minutes(ch.get("busy_every_min"), c.busy_every)
    c.other_every = _minutes(ch.get("other_every_min"), c.other_every)
    c.rules = [str(r) for r in s.get("rules") or [] if str(r).strip()]
    return c


def in_window(t: dtime, start: dtime, end: dtime) -> bool:
    """True if time t is in [start, end), handling windows that cross midnight."""
    if start == end:
        return False
    if start < end:
        return start <= t < end
    return t >= start or t < end


def is_quiet(now: datetime, cfg: Config) -> bool:
    return in_window(now.time(), cfg.quiet_start, cfg.quiet_end)


def is_busy_hours(now: datetime, cfg: Config) -> bool:
    return now.weekday() in cfg.busy_days and in_window(now.time(), cfg.busy_start, cfg.busy_end)


def check_interval(now: datetime, cfg: Config) -> timedelta:
    return timedelta(minutes=cfg.busy_every if is_busy_hours(now, cfg) else cfg.other_every)


def _quartz():
    try:
        import Quartz  # type: ignore
        return Quartz
    except Exception:  # pragma: no cover - only without pyobjc
        return None


def screen_is_on() -> bool:
    """Screen awake and unlocked, with a GUI session on the console."""
    Q = _quartz()
    if Q is None:
        return True
    try:
        d = Q.CGSessionCopyCurrentDictionary()
        if not d:
            return False
        if d.get("CGSSessionScreenIsLocked"):
            return False
        if d.get("kCGSSessionOnConsoleKey") is False:
            return False
        if Q.CGDisplayIsAsleep(Q.CGMainDisplayID()):
            return False
        return True
    except Exception:
        log.exception("screen_is_on failed")
        return True


def seconds_since_input() -> float:
    Q = _quartz()
    if Q is None:
        return 0.0
    try:
        return float(Q.CGEventSourceSecondsSinceLastEventType(
            Q.kCGEventSourceStateCombinedSessionState, Q.kCGAnyInputEventType))
    except Exception:
        log.exception("seconds_since_input failed")
        return 0.0


def at_the_mac() -> bool:
    """Screen awake and unlocked, and keyboard or mouse input within ACTIVE_IDLE_S."""
    return screen_is_on() and seconds_since_input() <= ACTIVE_IDLE_S


def _parse_dt(v) -> datetime | None:
    """Parse an ISO string to naive local time. Date-only values (all-day) return None."""
    if isinstance(v, datetime):
        dt = v
    elif isinstance(v, dict):
        return _parse_dt(v.get("dateTime") or v.get("date_time"))
    elif isinstance(v, str) and "T" in v:
        try:
            dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt


def event_is_meeting(ev: dict) -> bool:
    """A timed event with other people or a call link. Solo blocks (lunch, focus) do not count."""
    if _parse_dt(ev.get("start")) is None:
        return False
    if ev.get("declined") or str(ev.get("response") or ev.get("my_response") or "").lower() == "declined":
        return False
    att = ev.get("attendees") or []
    return bool(ev.get("link") or ev.get("hangoutLink") or (isinstance(att, list) and len(att) > 1))


def meeting_now(events: list[dict], now: datetime) -> dict | None:
    for ev in events or []:
        s, e = _parse_dt(ev.get("start")), _parse_dt(ev.get("end"))
        if s is None or not event_is_meeting(ev):
            continue
        e = e or s + timedelta(minutes=30)
        if s <= now < e:
            return ev
    return None


def _conn(connectors, name: str):
    if connectors is None:
        return None
    if isinstance(connectors, dict):
        return connectors.get(name)
    return getattr(connectors, name, None)


def today(now: datetime) -> tuple[str, str]:
    """When the day starts and ends."""
    start = datetime.combine(now.date(), dtime(0, 0))
    return start.astimezone().isoformat(), (start + timedelta(days=1)).astimezone().isoformat()


def in_meeting(store, now: datetime | None = None) -> bool:
    """A meeting on the calendar the engine keeps in the store (no network) is happening now. A call that is not on the
    calendar shows as another app recording from the microphone: Nova adds that through in_meeting_fn."""
    try:
        return meeting_now((store.get_state(K_CALENDAR, None) or {}).get("events") or [], now or datetime.now()) is not None
    except Exception:
        log.exception("calendar meeting check failed")
        return False


def suggest_channel(notice: dict) -> str:
    """A suggestion for Nova's deliver(): "speak" or "notify".
    Speak urgent alerts, the brief, and check updates unless checks.style is quiet (the brief and updates only while
    the user is at the Mac); never in a meeting or call, never during quiet hours; everything else is a notification
    plus mascot nudge."""
    ctx = notice.get("context") or {}
    if ctx.get("in_meeting") or ctx.get("quiet_hours"):
        return "notify"
    if notice.get("urgency") == "urgent" and notice.get("spoken"):
        return "speak"
    if notice.get("kind") == "brief" and ctx.get("user_active"):
        return "speak"
    if notice.get("kind") == "update" and ctx.get("speak_updates") and notice.get("spoken") and ctx.get("user_active"):
        return "speak"   # checks.style balanced or eager: a short spoken heads-up while they are at the Mac
    return "notify"
