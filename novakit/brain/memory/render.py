"""How an item reads: every date and distance worked out by code, the same wherever it is shown."""

from __future__ import annotations

import calendar
import re
from datetime import date, datetime, timedelta

from novakit.core import store as store_mod
from novakit.brain.memory.threats import threat_reason


# ---- dates -----------------------------------------------------------------------------------------
# Each entry is saved with the day it was learned, as "[YYYY-MM-DD] " in front of its text on disk. Callers only ever see
# the text; the prompt shows the date beside it, printed by code. A date mark the model copied into new text (from the
# prompt, where it saw one) is taken off before saving, so dates live in one place.
_STORED_DATE = re.compile(r"^\[(\d{4}-\d{2}-\d{2})\] ")

_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"

_MARK_BODY = rf"[^\[\]()]{{0,24}}(?:\b\d{{4}}-\d{{2}}-\d{{2}}\b|\b\d{{1,2}} {_MONTH}\b|\b{_MONTH} \d{{4}}\b)[^\[\]()]{{0,12}}"

DATE_MARK = re.compile(rf"^\s*[\[(]{_MARK_BODY}[\])]\s*|\s*[\[(]{_MARK_BODY}[\])]\s*$", re.IGNORECASE)

def strip_date_mark(text: str) -> str:
    """text without a leading or trailing date mark ("[2026-11-02]", "(said 2 Nov 2026)", "(since Mar 2027)")."""
    prev = None
    text = (text or "").strip()
    while prev != text:
        prev, text = text, DATE_MARK.sub("", text, count=1).strip()
    return text

def today() -> str:
    return store_mod.now_iso()[:10]

def said_on(day: str, now: str = "") -> str:
    """'2026-11-02' as it is shown next to an entry: '(said 2 Nov 2026)', with how long ago when today is given
    ('(said 2 Nov 2026, 3 weeks ago)'), so nobody works out when something was told."""
    try:
        d = datetime.fromisoformat(day)
    except (TypeError, ValueError):
        return ""
    ago = relative_day(day, now) if now and day[:10] < now[:10] else ""
    return f"(said {d.day} {d:%b %Y}" + (f", {ago})" if ago else ")")

def _plus_days(day: str, n: int) -> str:
    return (datetime.fromisoformat(day) + timedelta(days=n)).date().isoformat()

def _size(a: str, b: str) -> str:
    """The time from day a to day b (a before b) as a person says it, counted on the calendar by code so nobody works
    it out: "3 days", "17 days", "2 months and 16 days", "2 years and 3 months"."""
    d0, d1 = date.fromisoformat(a[:10]), date.fromisoformat(b[:10])
    n = (d1 - d0).days

    def unit(k: int, name: str) -> str:
        return f"{k} {name}{'s' if k != 1 else ''}"
    if n < 60:
        return unit(n, "day")
    months = (d1.year - d0.year) * 12 + d1.month - d0.month - (d1.day < d0.day)
    if months < 18:
        y, m = d0.year + (d0.month - 1 + months) // 12, (d0.month - 1 + months) % 12 + 1
        mark = date(y, m, min(d0.day, calendar.monthrange(y, m)[1]))
        return unit(months, "month") + (f" and {unit((d1 - mark).days, 'day')}" if d1 > mark else "")
    y, m = divmod(months, 12)
    return unit(y, "year") + (f" and {unit(m, 'month')}" if m else "")

def relative_day(when: str, day: str, week: bool = False) -> str:
    """How far a date is from today, as a person says it, with the calendar words worked out by code: "today",
    "tomorrow", "in 12 days", "8 months ago, last year"; with week, a day within two weeks also says which week
    ("in 12 days, Sunday next week")."""
    try:
        d, t = date.fromisoformat(when[:10]), date.fromisoformat(day[:10])
    except (TypeError, ValueError):
        return ""
    n = (d - t).days
    if n == 0:
        return "today"
    if abs(n) == 1:
        return "tomorrow" if n > 0 else "yesterday"
    out = f"in {_size(day, when)}" if n > 0 else f"{_size(when, day)} ago"
    weeks = ((d - timedelta(days=d.weekday())) - (t - timedelta(days=t.weekday()))).days // 7
    if week and abs(n) <= 13 and abs(weeks) <= 1:
        return out + f", {d:%A} " + {0: "this week", 1: "next week", -1: "last week"}[weeks]
    if abs(d.year - t.year) == 1:
        return out + (", last year" if d.year < t.year else ", next year")
    return out

def next_yearly(when: str, day: str) -> str:
    """The next time a day that comes back every year falls on or after day (29 February is 28 February otherwise)."""
    d, t = date.fromisoformat(when[:10]), date.fromisoformat(day[:10])
    for y in (t.year, t.year + 1):
        nxt = date(y, d.month, min(d.day, calendar.monthrange(y, d.month)[1]))
        if nxt >= t:
            return nxt.isoformat()
    return t.isoformat()

def human_day(when: str, day: str, precision: str = "") -> str:
    """A date at the grain a person says it at its distance from today, the spoken form first: within two weeks the
    weekday ("Fri 15 Jan"), within two months the day ("15 Jan 2027"), further off the part of the month ("late
    November 2026, the 27th"). A date known only to the month or year says so and gives no day."""
    try:
        d, t = datetime.fromisoformat(when), datetime.fromisoformat(day[:10])
    except (TypeError, ValueError):
        return when or ""
    if precision == "yearly":
        nxt = next_yearly(when, day)
        return f"every year on {d.day} {d:%B}, next on {human_day(nxt, day)}, {relative_day(nxt, day)}"
    if precision == "year":
        return f"{d.year}, month not known"
    if precision == "month":
        return f"{d:%B} {d.year}, day not known"
    if precision == "week":
        return f"the week of {d.day} {d:%b %Y}"
    n = abs((d.date() - t.date()).days)
    clock = f" {d:%H:%M}" if "T" in when else ""
    if n <= 13:
        return f"{d:%a} {d.day} {d:%b}" + (f" {d.year}" if d.year != t.year else "") + clock
    if n <= 60:
        return f"{d:%a} {d.day} {d:%b %Y}{clock}"
    part = "early" if d.day <= 10 else "mid" if d.day <= 20 else "late"
    return f"{part} {d:%B} {d.year} ({d:%a} the {d.day}{_th(d.day)})"

def _th(n: int) -> str:
    return "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")

def _dated(when: str, day: str, precision: str = "") -> str:
    """A date with how far it is from today: "Fri 15 Jan, in 3 days"."""
    return f"{human_day(when, day, precision)}, {relative_day(when, day)}"

def _status(it: dict, day: str) -> str:
    """Where an event stands today, worked out by code (the stored sentence keeps the tense of the day it was
    written): "Is in 3 days", "Is today", "Going on now", "Happened 2 weeks ago"."""
    start = it["happens_at"][:10]
    end = (it.get("ends_at") or "")[:10] or start
    if day < start:
        return f"Is {relative_day(start, day, week=True)}"
    if day <= end:
        return "Is today" if start == end else "Going on now"
    return f"Happened {relative_day(end, day)}"

def render_item(it: dict, day: str, before: list[dict] | tuple = ()) -> str:
    """One item, the same wherever it is shown (the active block, the recall pack, the recall tool), with every date
    and distance worked out by code. An event starts with where it stands today. An item that changed over time is a
    numbered timeline, oldest first, each line with both ends and its length, the one that holds now marked NOW.
    before: the versions it replaced. A text the injection scan flags is hidden (it stays saved for review)."""
    if why := threat_reason(it["text"]):
        return f"[BLOCKED: this entry {why}, so it is hidden. It stays saved for the user to review.]"
    text = it["text"].replace("\n", " ")
    prec = it.get("precision") or ""
    if it.get("valid_until"):
        start = (it.get("valid_from") or it.get("created_at") or "")[:10]
        end = it["valid_until"][:10]
        span = (f"{_from(it, start, day)} to {human_day(end, day)} ({_span(start, end)}, " if start < end
                else f"until {human_day(end, day)} (")
        return f"No longer true, {span}ended {relative_day(end, day)}): {text}"
    if it.get("happens_at") and prec == "yearly":
        body = f"{text} ({human_day(it['happens_at'], day, prec)})"
    elif it.get("happens_at"):
        end = (it.get("ends_at") or "")[:10]
        when = human_day(it["happens_at"], day, prec) + (f" to {human_day(end, day)}" if end > it["happens_at"][:10]
                                                          else "")
        body = f"{_status(it, day)}: {text} ({when})"
    elif it.get("valid_from") and _said(it):
        start = it["valid_from"][:10]
        body = f"{text} (since {human_day(start, day, prec)}, {_span(start, day)})"
    elif it.get("valid_from"):
        body = f"{text} {said_on(it['valid_from'][:10], day)}"
    else:
        body = f"{text} {said_on((it.get('created_at') or '')[:10], day)}".rstrip()
    if not before:
        return body
    lines = ["Changed over time, in order:"]
    olds = sorted(before, key=lambda o: ((o.get("valid_until") or day)[:10], o["id"]))
    for n, (old, nxt) in enumerate(zip(olds, [*olds[1:], it]), 1):
        a, b = _start(old), (old.get("valid_until") or "")[:10] or day
        to = f"to {human_day(b, day)}" if _said(nxt) else f"until said otherwise {human_day(b, day)}"
        span = (f"{_from(old, a, day)} {to} ({_span(a, b)}, ended {relative_day(b, day)})" if a < b
                else f"until {human_day(b, day)} (ended {relative_day(b, day)})")     # learned after it had ended
        lines.append(f"    {n}. {span}: {old['text']}")
    since = _start(it)
    now = body if it.get("happens_at") else text
    head = (f"since {human_day(since, day)} ({_span(since, day)})" if _said(it)
            else f"said {human_day(since, day)}, {relative_day(since, day)}")
    lines.append(f"    {len(lines)}. NOW, {head}: {now}")
    return "\n".join(lines)

def _shortest(it: dict) -> int:
    """No item is shown shorter than this (its text, or the note that hides a blocked one)."""
    return min(len(it["text"]), 80)

def _start(it: dict) -> str:
    return (it.get("valid_from") or it.get("created_at") or "")[:10]

def _said(it: dict) -> bool:
    """Whether the day an item began came from the person's words (it has a precision), not from the day it was told."""
    return bool(it.get("valid_from") and it.get("precision"))

def _from(it: dict, start: str, day: str) -> str:
    return f"from {human_day(start, day)}" if _said(it) else f"said {human_day(start, day)}"

def _span(a: str, b: str) -> str:
    try:
        n = (datetime.fromisoformat(b[:10]) - datetime.fromisoformat(a[:10])).days
    except (TypeError, ValueError):
        return ""
    return "under a day" if n <= 0 else _size(a, b)

def in_order(items: list[dict], day: str) -> str:
    """One line with dated matches in time order and the gaps between them, so order and gap questions need no
    arithmetic: "In order: first the race (27 Nov 2026), then the visit (12 Dec 2026), 15 days later." "" under two."""
    dated = sorted((i for i in items if i.get("happens_at") and i.get("precision") != "yearly"),
                   key=lambda i: (i["happens_at"], i["id"]))
    if len(dated) < 2:
        return ""
    parts, prev, first = [], None, dated[0]["happens_at"][:10]
    for k, i in enumerate(dated):
        when = i["happens_at"][:10]
        part = f"{'first' if k == 0 else 'then'} {_clip(i['text'], 48)} ({human_day(when, day, i.get('precision') or '')})"
        if prev is not None:
            gap = (datetime.fromisoformat(when) - datetime.fromisoformat(prev)).days
            part += ", the same day" if gap == 0 else f", {_size(prev, when)} later"
            if k > 1 and when > first:              # and from the first, so no gap needs adding up
                part += f" ({_size(first, when)} after the first)"
        parts.append(part)
        prev = when
    return "In order: " + ", ".join(parts) + "."

def calendar_words(happens_at: str | None, ends_at: str | None, valid_from: str | None, valid_until: str | None,
                   precision: str = "") -> str:
    """The calendar's words for an item's own dates, formatted from them by code: each month and year its days fall in
    (at most 12) and the weekday of a day, so a question about a month or a day finds its items by the plain search."""
    start = _day_or_none(happens_at) or _day_or_none(valid_from)
    if not start:
        return ""
    end = _day_or_none(ends_at) if happens_at else _day_or_none(valid_until)
    d0 = datetime.fromisoformat(start)
    d1 = max(d0, datetime.fromisoformat(end)) if end else d0
    words, y, m = [], d0.year, d0.month
    for _ in range(12):
        words += [datetime(y, m, 1).strftime("%B"), str(y)]
        if (y, m) >= (d1.year, d1.month):
            break
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    if happens_at and precision in ("", "day", "time"):
        words.append(d0.strftime("%A"))
    return " ".join(dict.fromkeys(words))

def _row(head: str, parts: list[str]) -> str:
    """One person or place in the active block: its one-line parts after the name, a timeline on lines below."""
    one = [p for p in parts if "\n" not in p]
    more = [p for p in parts if "\n" in p]
    return " ".join([head, *one]) + "".join("\n  " + p.replace("\n", "\n  ") for p in more)

def _numbered(entries: list[str]) -> str:
    return "\n".join(f"  {i + 1}. {e}" for i, e in enumerate(entries)) or "  (empty)"

def stamp(ts: str, full: bool = False) -> str:
    """A stored timestamp as people say it: "Mon 2 Nov 2026 19:40", or with full "Monday 2 November 2026, 19:40"."""
    try:
        d = datetime.fromisoformat(ts)
    except (TypeError, ValueError):
        return (ts or "")[:16].replace("T", " ")
    if full:
        return f"{d:%A} {d.day} {d:%B %Y, %H:%M}"
    return f"{d:%a} {d.day} {d:%b %Y %H:%M}"


def _day_or_none(value, keep_time: bool = False) -> str | None:
    """A date the model or a caller gave, as stored: "2027-01-15" (or "2027-01-15T15:00" with keep_time), else None."""
    value = str(value or "").strip()
    m = re.match(r"^(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}:\d{2}))?", value)
    if not m:
        return None
    try:
        datetime.fromisoformat(m.group(1))
    except ValueError:
        return None
    return f"{m.group(1)}T{m.group(2)}" if keep_time and m.group(2) else m.group(1)

def _clip(text: str, n: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 3] + "..."
