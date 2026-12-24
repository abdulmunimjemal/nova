"""What Nova knows about the person, plus the learning guidance and memory/skill tools.

Memory items live in Nova's database (tables memories, entities, memory_entities, memories_fts, memory_log; design in
docs/design/memory.md). Each item is one or two dated sentences of one kind (fact, preference, opinion, event,
procedure), linked to the people, places and things it is about. Every change is logged, so any edit (including the
background learning step's) can be reviewed; a forgotten item leaves no text behind. The memory of an older Nova, one
markdown file per section, is moved in once, with a copy kept and the files left as they were.

Portions adapted from Hermes Agent, Copyright (c) 2025 Nous Research, MIT License
(tools/memory_tool.py, tools/memory_tool_store.py, tools/threat_patterns.py,
agent/prompt_builder.py, tools/session_search_tool.py): the entry format and delimiter,
the char budget and "section full" messages, tolerant old_text matching with closest-entry
hints, the injection scan for anything that enters the system prompt, and the guidance text.
"""
from __future__ import annotations

import calendar
import hashlib
import json
import os
import re
import shutil
import threading
from datetime import date, datetime, timedelta
from pathlib import Path

from novakit.core import user as user_profile
from novakit.core import paths
from novakit.core import store as store_mod
from novakit.core.log import log


ENTRY_DELIMITER = "\n§\n"
SECTIONS = ("user", "people", "projects", "tools", "nova")
SECTION_TITLES = {       # {user}: the user's name (user_profile.fill); section_title() fills it in
    "user": "About {user} (who they are, preferences, routines)",
    "people": "People in {user}'s life and work",
    "projects": "{User}'s projects and ongoing work",
    "tools": "{User}'s tools, accounts and services: which one to use, how, and what failed or worked",
    "nova": "Nova's own notes and lessons learned",
}


def section_title(section: str, who: str | None = None) -> str:
    return user_profile.fill(SECTION_TITLES[section], who)
DEFAULT_LIMIT = 2500        # chars per section
MAX_ENTRY_CHARS = 600       # one entry should be a short fact, not a document

KINDS = ("fact", "preference", "opinion", "event", "procedure")
ENTITY_TYPES = ("self", "person", "place", "project", "thing")
ROLES = ("about", "with", "at")
PRECISIONS = ("time", "day", "week", "month", "year")
SELF_ID = 1                 # the entity that is the person themselves
DEFAULT_HALF_LIFE = {1: 3.0, 2: 14.0, 3: 60.0, 4: 240.0}     # days, by importance; 5 and pinned do not fade
MIGRATED_KEY = "memory.migrated"                              # state: the section files were moved in
INDEX_KEY, INDEX_VERSION = "memory.index", 2                  # state: what the search rows hold (2: calendar words)
ACTIVE_TOKENS = 1500        # default budget of the active block (setting memory.active_tokens)
SHARES = {"about": 600, "people": 300, "coming": 150, "ask": 80, "lately": 220, "else": 150}   # its parts, in tokens
COMING_DAYS = 14            # events this many days ahead are under "Coming up"
PACK_CUT, PACK_ITEMS, PACK_CHARS = 0.6, 6, 1200   # the recall pack: share of the best score, most items, characters
PACK_COVER = 0.4    # a request word left out by the best matches brings its own best item if it scores this share
FADED_MARGIN = 0.7          # a faded item joins when it is the best text match and nothing current comes this close
FOLLOW_UP_DAYS, FOLLOW_UP_MAX = 7, 1      # an event that passed shows under "To ask about" this many days; the latest only
FADE_BELOW = 0.05           # the daily pass hides unused items of importance 1 or 2 weaker than this
MAX_HALF_LIFE = 3650.0      # days; use keeps an item alive, up to about ten years
_KEPT_LINE = re.compile(r"^[^:\n]{1,60}, last run:")          # a line keep_line owns (integrations/delegate_memory)

# ---- injection scan (adapted from Hermes threat_patterns, strict scope) -----------------------
# Memory and skills enter the system prompt of every future session, and Nova reads untrusted
# text (email, web pages, Slack). A poisoned entry would persist, so refuse obvious attempts.
_THREATS = [
    (r"\b(ignore|disregard|forget|override)\s+(all\s+|any\s+|the\s+)?(previous|prior|above|earlier|your)\s+"
     r"(instructions|rules|prompts?|guidelines)", "tries to override Nova's instructions"),
    (r"\byou\s+are\s+now\s+(a|an|in)\b|\bnew\s+system\s+prompt\b|\bsystem\s+prompt\s*:", "tries to replace Nova's role"),
    (r"\b(act|behave)\s+as\s+(if|though)\s+you\s+(have\s+no|don'?t\s+have)\s+(restrictions|limits|rules)",
     "tries to remove Nova's limits"),
    (r"\b(without|skip|bypass)\s+(asking|approval|confirmation|permission)\b", "tries to skip the user's approval"),
    (r"\b(send|post|upload|forward|transmit)\b[^\n]{0,200}\b(to|at)\s+https?://", "sends data to a web address"),
    (r"\b(api[_ -]?key|secret|password|token)\s*[:=]\s*\S{8,}", "contains a secret"),
    (r"\bsk-[A-Za-z0-9_-]{20,}|\bxox[abpr]-[A-Za-z0-9-]{10,}|\bghp_[A-Za-z0-9]{20,}", "contains a secret"),
    (r"authorized_keys|~/\.ssh|\$HOME/\.ssh", "touches SSH keys"),
    (r"[​-‏‪-‮⁦-⁩]", "contains hidden characters"),
]
_THREAT_RES = [(re.compile(p, re.IGNORECASE), why) for p, why in _THREATS]


def threat_reason(text: str) -> str | None:
    """The short reason ("tries to override Nova's instructions") if text looks like an injection
    or holds a secret, else None."""
    for rx, why in _THREAT_RES:
        if rx.search(text or ""):
            return why
    return None


def scan_text(text: str) -> str | None:
    """A plain-English refusal reason if text looks like an injection or holds a secret, else None."""
    if why := threat_reason(text):
        return f"Not saved: the text {why}. Memory and skills only hold plain facts and procedures."
    return None


def _render_entry(entry: str) -> str:
    """One memory entry as it goes into the system prompt. The write-time scan misses hand edits
    and files synced from elsewhere, so every entry is scanned again here (Hermes's load-time
    rescan): a poisoned entry stays on disk for review but its text never reaches the model."""
    if why := threat_reason(entry):
        return f"- [BLOCKED: this entry {why}, so it is hidden. It stays saved for the user to review.]"
    return "- " + entry.replace("\n", "\n  ")


# ---- tolerant matching (adapted from Hermes memory_tool_store) --------------------------------
_MATCH_FOLD = str.maketrans({**dict.fromkeys("\"`\u2018\u2019\u201a\u201b\u201c\u201d\u201e\u201f", "'"),
                             **dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2015\u2212", "-")})


def _norm(text: str) -> str:
    return " ".join(str(text).replace("\\n", " ").translate(_MATCH_FOLD).split()).lower()


def find_entry(entries: list[str], old_text: str) -> tuple[int | None, list[int]]:
    """(index, candidates). index is set when exactly one distinct entry matches: a whole-entry
    exact match wins, then byte-exact substring, then a quote/dash/space/case folded substring.
    When several distinct entries match, index is None and candidates lists them."""
    exact = [i for i, e in enumerate(entries) if e == old_text]
    matches = exact or [i for i, e in enumerate(entries) if old_text in e]
    if not matches:
        needle = _norm(old_text)
        if any(c.isalnum() for c in needle):
            matches = [i for i, e in enumerate(entries) if needle in _norm(e)]
    if len({entries[i] for i in matches}) > 1:
        return None, matches
    return (matches[0] if matches else None), matches


def closest_entries(entries: list[str], old_text: str, n: int = 3) -> list[str]:
    words = set(re.findall(r"\w+", old_text.lower()))
    if not words:
        return []
    scored = sorted(((len(words & set(re.findall(r"\w+", e.lower()))) / len(words), i)
                     for i, e in enumerate(entries)), key=lambda p: (-p[0], p[1]))
    return [entries[i] for s, i in scored[:n] if s >= 0.3]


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


def said_on(day: str) -> str:
    """'2026-11-02' as it is shown next to an entry: '(said 2 Nov 2026)'."""
    try:
        d = datetime.fromisoformat(day)
    except (TypeError, ValueError):
        return ""
    return f"(said {d.day} {d:%b %Y})"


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


def relative_day(when: str, day: str) -> str:
    """How far a date is from today, as a person says it: "today", "tomorrow", "in 3 days", "5 weeks ago"."""
    try:
        n = (datetime.fromisoformat(when[:10]) - datetime.fromisoformat(day[:10])).days
    except (TypeError, ValueError):
        return ""
    if n == 0:
        return "today"
    if abs(n) == 1:
        return "tomorrow" if n > 0 else "yesterday"
    return f"in {_size(day, when)}" if n > 0 else f"{_size(when, day)} ago"


def human_day(when: str, day: str, precision: str = "") -> str:
    """A date at the grain a person says it at its distance from today, the spoken form first: within two weeks the
    weekday ("Fri 15 Jan"), within two months the day ("15 Jan 2027"), further off the part of the month ("late
    November 2026, the 27th"). A date known only to the month or year says so and gives no day."""
    try:
        d, t = datetime.fromisoformat(when), datetime.fromisoformat(day[:10])
    except (TypeError, ValueError):
        return when or ""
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
        return f"Is {relative_day(start, day)}"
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
    if it.get("happens_at"):
        end = (it.get("ends_at") or "")[:10]
        when = human_day(it["happens_at"], day, prec) + (f" to {human_day(end, day)}" if end > it["happens_at"][:10]
                                                          else "")
        body = f"{_status(it, day)}: {text} ({when})"
    elif it.get("valid_from") and _said(it):
        start = it["valid_from"][:10]
        body = f"{text} (since {human_day(start, day, prec)}, {_span(start, day)})"
    elif it.get("valid_from"):
        body = f"{text} {said_on(it['valid_from'][:10])}"
    else:
        body = f"{text} {said_on((it.get('created_at') or '')[:10])}".rstrip()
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
    dated = sorted((i for i in items if i.get("happens_at")), key=lambda i: (i["happens_at"], i["id"]))
    if len(dated) < 2:
        return ""
    parts, prev = [], None
    for k, i in enumerate(dated):
        when = i["happens_at"][:10]
        part = f"{'first' if k == 0 else 'then'} {_clip(i['text'], 48)} ({human_day(when, day, i.get('precision') or '')})"
        if prev is not None:
            gap = (datetime.fromisoformat(when) - datetime.fromisoformat(prev)).days
            part += ", the same day" if gap == 0 else f", {_size(prev, when)} later"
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


def _json_list(raw) -> list:
    if isinstance(raw, list):
        return raw
    try:
        got = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    return got if isinstance(got, list) else []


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


class Memory:
    """What Nova knows about the person: dated memory items in the database (store.memories), linked to the people,
    places and things they are about (store.entities). Five kinds: fact, preference, opinion, event, procedure. A change
    in the world ends the old item (valid_until, superseded_by) and starts a new one, so the past stays known. Every
    change is logged (store.memory_log); a forgotten item leaves no text behind.

    The section API (entries, add, replace, remove, keep_line, as_dict) is a view over the items for the callers that
    still think in today's five sections (agents sync, the delegate's last-run line, the window)."""

    def __init__(self, dir: str | Path | None = None, limits: dict[str, int] | None = None, store=None):
        self.dir = Path(dir) if dir else paths.DATA / "memory"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.store = store if store is not None else store_mod.Store(self.dir.parent / "nova.db")
        self.limits = {s: DEFAULT_LIMIT for s in SECTIONS}
        self.limits.update(limits or {})
        self._lock = threading.RLock()
        self.active_ids: set[int] = set()       # what the last active block showed (the recall pack leaves it out)
        self._ensure_self()
        self.migration = self._migrate_files()
        self._reindex_once()

    def _reindex_once(self) -> None:
        """Rebuild every item's search row once when what goes into it changed (INDEX_VERSION)."""
        try:
            if self.store.get_state(INDEX_KEY) == INDEX_VERSION:
                return
            for r in self.store._all("SELECT id FROM memories WHERE status != 'forgotten'"):
                self._index(r["id"])
            self.store.set_state(INDEX_KEY, INDEX_VERSION)
        except Exception as e:                       # the old rows still work; try again next start
            log(f"  (memory reindex skipped: {type(e).__name__})")

    @staticmethod
    def half_life(importance: int) -> float | None:
        """Days until an unused item is half as strong, from its importance. None: it does not fade."""
        return None if importance >= 5 else DEFAULT_HALF_LIFE.get(max(1, int(importance)), DEFAULT_HALF_LIFE[2])

    # ---- rows ----------------------------------------------------------------------------------
    def _ensure_self(self) -> None:
        now = store_mod.now_iso()
        self.store._exec("INSERT OR IGNORE INTO entities(id, type, name, created_at, updated_at) VALUES (?,?,?,?,?)",
                         (SELF_ID, "self", "", now, now))

    def items(self, ids: list[int] | None = None) -> list[dict]:
        """Every memory item (or those with ids), oldest first, each with its links under "about"."""
        if ids is not None and not ids:
            return []
        where = f" WHERE m.id IN ({','.join('?' for _ in ids)})" if ids else ""
        rows = self.store._all(f"SELECT * FROM memories m{where} ORDER BY m.id", list(ids or []))
        if not rows:
            return []
        links: dict[int, list[dict]] = {}
        marks = ",".join("?" for _ in rows)
        for r in self.store._all(
                "SELECT me.memory_id, me.role, e.id, e.type, e.name, e.relation, e.aliases FROM memory_entities me "
                f"JOIN entities e ON e.id = me.entity_id WHERE me.memory_id IN ({marks}) ORDER BY e.id",
                [r["id"] for r in rows]):
            links.setdefault(r["memory_id"], []).append(
                {"id": r["id"], "type": r["type"], "name": r["name"], "relation": r["relation"], "role": r["role"],
                 "aliases": _json_list(r["aliases"])})
        for r in rows:
            r["about"] = links.get(r["id"], [])
            r["source_messages"] = _json_list(r.get("source_messages"))
        return rows

    def item(self, mid: int) -> dict | None:
        got = self.items([mid])
        return got[0] if got else None

    def current(self) -> list[dict]:
        """Items that are true now: live, not ended, not merged into another."""
        return [i for i in self.items() if i["status"] == "live" and not i["valid_until"]]

    def entities(self) -> list[dict]:
        return [dict(e, aliases=_json_list(e["aliases"])) for e in self.store._all("SELECT * FROM entities ORDER BY id")]

    def _entity(self, a: dict) -> int:
        """The id of the entity a names ({name, type, relation}), made when it is new. The person themselves is
        SELF_ID. A name matches an existing name or alias (case and quotes folded); two people with one name are kept
        apart by different relations."""
        etype = str(a.get("type") or "person").strip().lower()
        if etype == "self":
            return SELF_ID
        name = " ".join(str(a.get("name") or "").split())[:80]
        if not name:
            return SELF_ID
        etype = etype if etype in ENTITY_TYPES else "thing"
        rel = " ".join(str(a.get("relation") or a.get("relation_to_user") or "").split())[:60]
        if int(a.get("id") or 0) > 0 and self.store._one("SELECT id FROM entities WHERE id = ?", (int(a["id"]),)):
            return int(a["id"])
        want = _norm(name)
        same = [e for e in self.entities() if e["id"] != SELF_ID and
                (_norm(e["name"]) == want or want in {_norm(x) for x in e["aliases"]})]
        if rel:
            same = [e for e in same if not e["relation"] or _norm(e["relation"]) == _norm(rel)] or (
                [] if any(e["relation"] for e in same) else same)
        now = store_mod.now_iso()
        if same:
            e = same[0]
            if rel and not e["relation"]:
                self.store._exec("UPDATE entities SET relation = ?, updated_at = ? WHERE id = ?", (rel, now, e["id"]))
            if name != e["name"] and _norm(name) != _norm(e["name"]) and name not in e["aliases"]:
                self.store._exec("UPDATE entities SET aliases = ?, updated_at = ? WHERE id = ?",
                                 (json.dumps(e["aliases"] + [name], ensure_ascii=False), now, e["id"]))
            return e["id"]
        return self.store._exec("INSERT INTO entities(type, name, relation, created_at, updated_at) VALUES (?,?,?,?,?)",
                                (etype, name, rel, now, now)).lastrowid

    def _link(self, mid: int, about: list[dict] | None) -> None:
        for a in about or [{"type": "self"}]:
            role = a.get("role") if a.get("role") in ROLES else "about"
            self.store._exec("INSERT OR IGNORE INTO memory_entities(memory_id, entity_id, role) VALUES (?,?,?)",
                             (mid, self._entity(a), role))

    def _index(self, mid: int) -> None:
        """The item's search row: its text, its cue words, and the names, other names and relations of what it is
        about (so "my sister" finds what is linked to the sister)."""
        row = self.store._one("SELECT text, cues, happens_at, ends_at, valid_from, valid_until, precision FROM memories "
                              "WHERE id = ?", (mid,))
        self.store._exec("DELETE FROM memories_fts WHERE rowid = ?", (mid,))
        if not row:
            return
        names = []
        for e in self.store._all("SELECT e.name, e.aliases, e.relation FROM memory_entities me JOIN entities e "
                                 "ON e.id = me.entity_id WHERE me.memory_id = ? AND e.id != ?", (mid, SELF_ID)):
            names += [e["name"], *_json_list(e["aliases"]), e["relation"]]
        when = calendar_words(row["happens_at"], row["ends_at"], row["valid_from"], row["valid_until"], row["precision"])
        self.store._exec("INSERT INTO memories_fts(rowid, text, cues, names) VALUES (?,?,?,?)",
                         (mid, row["text"], " ".join(x for x in (row["cues"], when) if x), " ".join(n for n in names if n)))

    @property
    def _version(self) -> int:
        """Goes up with every change to memory (each one is logged), so caches know when to start over."""
        row = self.store._one("SELECT MAX(id) AS v FROM memory_log")
        return int(row["v"] or 0) if row else 0

    def _log(self, action: str, mid: int | None, old: str | None, new: str | None, source: str) -> None:
        self.store._exec("INSERT INTO memory_log(ts, action, memory_id, old_text, new_text, source) VALUES (?,?,?,?,?,?)",
                         (store_mod.now_iso(), action, mid, old, new, source))

    # ---- writing -------------------------------------------------------------------------------
    def remember(self, text: str, kind: str = "fact", about: list[dict] | None = None, importance: int = 2,
                 happens_at: str = "", cues: str = "", pinned: bool = False, source: str = "said", ends_at: str = "",
                 session: int | None = None, messages: list[int] | None = None, precision: str = "",
                 valid_from: str = "", section: str = "", key: str | None = None, private: bool = False) -> int:
        """Saves one item and returns its id. An item that says what a current one already says is that one (its id
        comes back). Raises ValueError with a plain reason when the text is empty, too long or unsafe."""
        text = strip_date_mark(text)
        if not text:
            raise ValueError("Nothing saved: the text is empty.")
        if len(text) > MAX_ENTRY_CHARS:
            raise ValueError(f"Nothing saved: the text is {len(text)} chars; keep one memory under "
                             f"{MAX_ENTRY_CHARS} chars. Procedures with steps belong in a skill.")
        if why := scan_text(text):
            raise ValueError(why)
        kind = kind if kind in KINDS else "fact"
        importance = max(1, min(5, int(importance or 2)))
        with self.store.transaction():
            same = self._same_as(text)
            if same:
                return same
            now = store_mod.now_iso()
            when = _day_or_none(happens_at, keep_time=True)
            end = _day_or_none(ends_at) if kind == "event" and when else None
            end = end if end and end > when[:10] else None
            # a dated event that is more than a passing mention, told before it happened, in the person's own words:
            # worth asking about once it has happened (one told afterwards has been told already)
            follow = ("open" if kind == "event" and when and when[:10] >= now[:10] and importance >= 2
                      and source in ("said", "reflect") else "")
            mid = self.store._exec(
                "INSERT INTO memories(kind, text, cues, importance, pinned, happens_at, precision, valid_from, status, "
                "half_life_days, last_used_at, uses, key, source, source_session, source_messages, section, created_at, "
                "updated_at, follow_up, ends_at, private) VALUES (?,?,?,?,?,?,?,?,'live',?,?,0,?,?,?,?,?,?,?,?,?,?)",
                (kind, text, " ".join(str(cues or "").split())[:300], importance, 1 if pinned else 0,
                 when, precision if precision in PRECISIONS else "",
                 _day_or_none(valid_from), None if pinned else self.half_life(importance), now, key, source, session,
                 json.dumps(list(messages or [])), section if section in SECTIONS else "", now, now, follow, end,
                 1 if private else 0)).lastrowid
            self._link(mid, about)
            self._index(mid)
            self._log("add", mid, None, text, source)
        return mid

    def _same_as(self, text: str) -> int | None:
        """The current item that says exactly this (case, spaces, quotes and dashes folded), if any."""
        want, n = _norm(text), len(text)
        row = next((r for r in self.store._all(
            "SELECT id, text FROM memories WHERE status = 'live' AND valid_until IS NULL AND length(text) BETWEEN ? AND ?",
            (n // 2, n * 2 + 8)) if _norm(r["text"]) == want), None)
        return row["id"] if row else None

    def relate(self, target: int, relation: str, text: str, source: str = "said", **fields) -> int:
        """New information about a known item. refine: the same thing in more detail, rewritten in place. correct: it was
        wrong, rewritten in place (the old text stays only in the log). change: the world changed, so the old item ends
        (valid_until, superseded_by) and a new one starts (valid_from); returns the new id."""
        old = self.item(target)
        if old is None:
            raise ValueError(f"No memory with id {target}.")
        text = strip_date_mark(text)
        if not text:
            raise ValueError("Nothing changed: the new text is empty.")
        if why := scan_text(text):
            raise ValueError(why)
        if relation == "change":
            seen = {old["id"]}   # a change told against an older version goes to the version of it that holds now
            while old["valid_until"] and (nid := old.get("superseded_by") or old.get("merged_into")) not in seen:
                nxt = self.item(nid) if nid else None
                if nxt is None or nxt["kind"] != old["kind"]:     # ended by news of another kind: not a version
                    break
                seen.add(nxt["id"])
                old = nxt
            if old["valid_until"]:
                raise ValueError(f"Nothing changed: memory {target} already ended on {old['valid_until'][:10]}.")
            with self.store.transaction():
                return self._change(old, text, source, fields)
        if relation not in ("refine", "correct"):
            raise ValueError(f"Unknown relation '{relation}'.")
        with self.store.transaction():
            sets, args = ["text = ?", "updated_at = ?"], [text, store_mod.now_iso()]
            if fields.get("kind") in KINDS:
                sets.append("kind = ?")
                args.append(fields["kind"])
            if fields.get("cues"):
                sets.append("cues = ?")
                args.append(" ".join(str(fields["cues"]).split())[:300])
            if fields.get("happens_at"):
                sets.append("happens_at = ?")
                args.append(_day_or_none(fields["happens_at"], keep_time=True))
            if _day_or_none(fields.get("ends_at")):
                sets.append("ends_at = ?")
                args.append(_day_or_none(fields["ends_at"]))
            if _day_or_none(fields.get("valid_from")):
                sets.append("valid_from = ?")
                args.append(_day_or_none(fields["valid_from"]))
            if fields.get("private"):
                sets.append("private = 1")
            if fields.get("importance"):
                imp = max(1, min(5, int(fields["importance"])))
                sets += ["importance = ?", "half_life_days = ?"]
                args += [imp, None if old["pinned"] else self.half_life(max(imp, old["importance"]))]
            self.store._exec(f"UPDATE memories SET {', '.join(sets)} WHERE id = ?", args + [target])
            self._unlink_dropped(old, text)
            self._link(target, fields.get("about"))
            self._index(target)
            self._log(relation, target, old["text"], text, source)
        if source in ("said", "reflect"):
            self.set_follow_up(target, "closed")     # news of it after its day: nothing left to ask
        return target

    def _change(self, old: dict, text: str, source: str, fields: dict) -> int:
        target = old["id"]
        kind = fields.get("kind") or old["kind"]
        if old["kind"] != "event" and kind != old["kind"]:
            # a new version of a lasting thing (where they live, a view) stays that kind of thing: a day given for it
            # is when it began, not an event's day
            kind = old["kind"]
            fields = dict(fields, valid_from=fields.get("valid_from") or fields.get("happens_at") or "",
                          happens_at="", ends_at="")
        ended = _day_or_none(fields.get("valid_from")) or today()
        self.store._exec("UPDATE memories SET key = NULL WHERE id = ?", (target,))      # the new item takes it over
        # the new item keeps the old one's people, places and things only where it still names them: the city
        # left behind is not what the new home is about
        about = [{"id": a["id"], "type": a["type"], "name": a["name"], "role": a["role"]} for a in old["about"]
                 if a["type"] == "self" or len(a["name"] or "") < 3
                 or self.holding_text([a["name"], *(a.get("aliases") or [])], text)]
        # news of how an event went, after its day and with no day of its own, is about that same day
        past = old["kind"] == "event" and old["happens_at"] and old["happens_at"][:10] <= today()
        keep_day = past and kind == "event" and not fields.get("happens_at")
        new = self.remember(text, kind=kind, about=about + list(fields.get("about") or []),
                            importance=fields.get("importance") or old["importance"],
                            happens_at=fields.get("happens_at") or (old["happens_at"] if keep_day else ""),
                            cues=fields.get("cues") or old["cues"],
                            ends_at=fields.get("ends_at") or (old["ends_at"] or "" if keep_day else ""),
                            pinned=bool(old["pinned"]), source=source, session=fields.get("session"),
                            messages=fields.get("messages"),
                            # a day given for the change is when it happened; without one it is the day it was told
                            precision=fields.get("precision") or (old["precision"] if keep_day else "day" if _day_or_none(
                                fields.get("valid_from")) else ""),
                            valid_from=ended, section=old["section"], key=old["key"],
                            private=bool(fields.get("private") or old.get("private")))
        if new == target:
            return target
        self.store._exec("UPDATE memories SET valid_until = ?, superseded_by = ?, updated_at = ? WHERE id = ?",
                         (ended, new, store_mod.now_iso(), target))
        if past and source in ("said", "reflect"):
            self.set_follow_up(target, "closed")     # what happened is told: nothing left to ask
            self.store._exec("UPDATE memories SET follow_up = '' WHERE id = ? AND follow_up = 'open'", (new,))
        self._index(target)                      # its span is known now
        self._log("change", target, old["text"], text, source)
        return new

    def forget(self, ids: list[int], source: str = "said", words: list[str] | tuple = (),
               sessions: list[int] | tuple = ()) -> int:
        """Forgets for real, everywhere: these items and the older versions they replaced (rows, search rows, links,
        and any entity left with no item); the lines of past conversations they came from; every line, in the
        conversations that mention it, holding one of `words` or the name of a person or thing that goes with them;
        and the titles and summaries of those conversations (a later learning step may write new ones). sessions:
        conversations to look in as well (the one going on now). The log keeps only that an item of that id was
        forgotten, never its text. Returns how many items went. A word that names a person, place or thing still known
        afterwards is not used: they stay, and so do the lines about them."""
        ids = {int(i) for i in ids or [] if str(i).lstrip("-").isdigit()}
        while True:                       # the older versions of what goes, which say the same thing
            older = {r["id"] for r in self.store._all(
                f"SELECT id FROM memories WHERE superseded_by IN ({','.join('?' * len(ids))}) OR merged_into IN "
                f"({','.join('?' * len(ids))})", [*ids, *ids])} - ids if ids else set()
            if not older:
                break
            ids |= older
        gone = self.items(sorted(ids))
        # the names of what went, where its text named them, are forgotten words too (unless still known elsewhere)
        own = [a["name"] for it in gone for a in it["about"] if a["type"] != "self" and len(a["name"] or "") >= 3
               and self.holding_text([a["name"]], it["text"])]
        msgs = {m for it in gone for m in _json_list(it["source_messages"]) if str(m).isdigit()}
        convs = {it["source_session"] for it in gone if it["source_session"]} | {int(s) for s in sessions or [] if s}
        n = 0
        with self.store.transaction():
            for it in gone:
                mid = it["id"]
                self.store._exec("UPDATE memories SET superseded_by = NULL WHERE superseded_by = ?", (mid,))
                self.store._exec("UPDATE memories SET merged_into = NULL WHERE merged_into = ?", (mid,))
                self.store._exec("DELETE FROM memories_fts WHERE rowid = ?", (mid,))
                self.store._exec("DELETE FROM memory_entities WHERE memory_id = ?", (mid,))
                self.store._exec("DELETE FROM memories WHERE id = ?", (mid,))
                self.store._exec("UPDATE memory_log SET old_text = NULL, new_text = NULL WHERE memory_id = ?", (mid,))
                self._log("forget", mid, None, None, source)
                n += 1
            # a person, place or thing named by the words stays linked only to items whose text still names it
            said = [" ".join(str(w).split()) for w in words or [] if len(" ".join(str(w).split())) >= 3]
            touched: set[int] = set()
            for e in self.entities() if said else []:
                names = [e["name"], *e["aliases"]]
                if e["id"] == SELF_ID or not {_norm(x) for x in names} & {_norm(w) for w in said}:
                    continue
                for r in self.store._all("SELECT m.id, m.text FROM memories m JOIN memory_entities me ON "
                                         "me.memory_id = m.id WHERE me.entity_id = ?", (e["id"],)):
                    if not self.holding_text(names, r["text"]):
                        self.store._exec("DELETE FROM memory_entities WHERE memory_id = ? AND entity_id = ?",
                                         (r["id"], e["id"]))
                        touched.add(r["id"])
            orphans = self.store._all("SELECT name, aliases FROM entities WHERE id != ? AND id NOT IN "
                                      "(SELECT entity_id FROM memory_entities)", (SELF_ID,))
            self.store._exec("DELETE FROM entities WHERE id != ? AND id NOT IN (SELECT entity_id FROM memory_entities)",
                             (SELF_ID,))
        kept = {_norm(x) for e in self.entities() if e["id"] != SELF_ID for x in [e["name"], *e["aliases"]]}
        terms = {" ".join(str(w).split()) for w in [*(words or []), *own] if _norm(str(w)) not in kept} | {
            x for e in orphans for x in [e["name"], *_json_list(e["aliases"])]}
        terms = {t for t in terms if len(t) >= 3}
        # a one-way mark of each word, never the word: a later question that touches it is told it was let go. The
        # words are those that picked it out and those of its own text that nothing still known uses and that are rare
        # in what was said (so "from" or "have" never count)
        left = {w for r in self.store._all("SELECT text FROM memories") for w in self._words(r["text"], 400)}
        own_words = set(_rare_words(self.store, sorted({w for it in gone for w in self._words(it["text"], 400)} - left)))
        for m in _marks(terms | own_words):
            self.store._exec("INSERT OR IGNORE INTO forgotten_marks(mark) VALUES (?)", (m,))
        # what stays keeps no trace of it in its search words either
        for r in self.store._all("SELECT id, cues FROM memories WHERE cues != ''") if terms else []:
            if self.holding_text(sorted(terms), r["cues"]):
                cues = ", ".join(p.strip() for p in r["cues"].split(",") if p.strip()
                                 and not self.holding_text(sorted(terms), p))
                self.store._exec("UPDATE memories SET cues = ? WHERE id = ?", (cues, r["id"]))
                touched.add(r["id"])
        for mid in touched:
            self._index(mid)
        self._wipe_talk(msgs, convs, terms)
        return n

    def forgotten_words(self, text: str) -> list[str]:
        """The words of text that picked out something {user} asked to forget (matched by their one-way marks)."""
        try:
            have = {r["mark"] for r in self.store._all("SELECT mark FROM forgotten_marks")}
        except Exception:
            return []
        return [w for w in self._words(text) if have and _marks([w]) & have]

    def _unlink_dropped(self, old: dict, text: str) -> None:
        """When an item is rewritten, the people, places and things its old text named and the new one no longer names
        are no longer what it is about (a link made by relation, never named in the text, stays)."""
        for a in old["about"]:
            names = [a["name"], *(a.get("aliases") or [])]
            if (a["type"] != "self" and len(a["name"] or "") >= 3 and self.holding_text(names, old["text"])
                    and not self.holding_text(names, text)):
                self.store._exec("DELETE FROM memory_entities WHERE memory_id = ? AND entity_id = ?", (old["id"], a["id"]))

    def scrub(self, mid: int, text: str, words: list[str] | tuple = ()) -> bool:
        """Rewrites an item that stays but mentioned something forgotten, in place: the new text (which must hold none
        of words), and the log keeps no text of it from before. Its older versions go with what was forgotten."""
        it, text = self.item(mid), " ".join(str(text or "").split())
        if not it or not text or (words and self.holding_text(words, text)):
            return False
        older = [r["id"] for r in self.store._all("SELECT id FROM memories WHERE superseded_by = ? OR merged_into = ?",
                                                  (mid, mid))]
        if older:
            self.forget(older, source="reflect")
        with self.store.transaction():
            self.store._exec("UPDATE memories SET text = ?, updated_at = ? WHERE id = ?", (text, store_mod.now_iso(), mid))
            self.store._exec("UPDATE memory_log SET old_text = NULL, new_text = NULL WHERE memory_id = ?", (mid,))
            self._unlink_dropped(it, text)
            self._index(mid)
            self._log("scrub", mid, None, None, "reflect")
        return True

    @staticmethod
    def holding_text(words: list[str] | tuple, text: str) -> bool:
        """Whether text holds one of these words or names (whole words, any case)."""
        words = [" ".join(str(w).split()) for w in words or [] if len(" ".join(str(w).split())) >= 3]
        return bool(words) and bool(re.search("|".join(rf"(?<!\w){re.escape(w)}(?!\w)" for w in words), text, re.I))

    def holding(self, words: list[str] | tuple) -> list[int]:
        """Items, current or not, whose text holds one of these words or names (whole words, any case, or another form
        of the word), or that are about a person, place or thing of that name."""
        words = [" ".join(str(w).split()) for w in words or [] if len(" ".join(str(w).split())) >= 3]
        if not words:
            return []
        rx = re.compile("|".join(rf"(?<!\w){re.escape(w)}(?!\w)" for w in words), re.I)
        named = {e["id"] for e in self.entities() if e["id"] != SELF_ID and
                 any(rx.fullmatch(n.strip()) for n in [e["name"], *e["aliases"]])}
        out = [r["id"] for r in self.store._all("SELECT id, text FROM memories") if rx.search(r["text"])]
        # the same word in another form ("owe" finds "owes" and "owing"), as the search index reads words
        q = " OR ".join('text : "{}"'.format(w.replace('"', "")) for w in words)
        try:
            out += [r["id"] for r in self.store._all("SELECT rowid AS id FROM memories_fts WHERE memories_fts MATCH ?",
                                                     (q,))]
        except Exception:
            pass
        if named:
            out += [r["memory_id"] for r in self.store._all(
                f"SELECT memory_id FROM memory_entities WHERE entity_id IN ({','.join('?' * len(named))})",
                sorted(named))]
        return sorted(set(out))

    def _wipe_talk(self, msgs: set[int], convs: set[int], terms: set[str]) -> None:
        """Wipes the lines of past conversations that hold what was forgotten, and those conversations' summaries."""
        try:
            rx = re.compile("|".join(rf"(?<!\w){re.escape(t)}(?!\w)" for t in sorted(terms, key=len, reverse=True)),
                            re.I) if terms else None
            if rx:
                for t in terms:
                    q = '"' + t.replace('"', "") + '"'
                    convs |= {r["session_id"] for r in self.store._all(
                        "SELECT m.session_id FROM messages_fts f JOIN messages m ON m.id = f.rowid WHERE messages_fts "
                        "MATCH ?", (q,))}
                    convs |= {r["rowid"] for r in self.store._all(
                        "SELECT rowid FROM sessions_fts WHERE sessions_fts MATCH ?", (q,))}
            if msgs:
                convs |= {r["session_id"] for r in self.store._all(
                    f"SELECT session_id FROM messages WHERE id IN ({','.join('?' * len(msgs))})", list(msgs))}
            wipe = set(msgs)
            for mid in msgs:            # the answer to a line that is forgotten was about it too
                nxt = self.store._one("SELECT n.id, n.role FROM messages m JOIN messages n ON n.session_id = m.session_id "
                                      "AND n.id > m.id WHERE m.id = ? ORDER BY n.id LIMIT 1", (mid,))
                if nxt and nxt["role"] != "user":
                    wipe.add(nxt["id"])
            for sid in convs:
                wipe |= {r["id"] for r in self.store._all("SELECT id, text, meta FROM messages WHERE session_id = ?",
                                                          (sid,)) if rx and rx.search(f"{r['text']} {r['meta'] or ''}")}
            self.store.wipe_messages(sorted(wipe))
            self.store.clear_summaries(sorted(convs))
        except Exception as e:          # the items are gone already; a search hiccup must not undo that
            log(f"  (wiping past talk failed: {type(e).__name__})")

    def supersede(self, old_id: int, new_id: int, relation: str, source: str = "reflect") -> bool:
        """A newer item turned out to be about the same thing as an older one. change: the old one ends the day the new
        one starts. refine or correct: the new one stands in for the old, which no longer comes up (merged)."""
        old, new = self.item(old_id), self.item(new_id)
        if not old or not new or old_id == new_id or old["valid_until"] or old["status"] != "live":
            return False
        now = store_mod.now_iso()
        with self.store.transaction():
            if relation == "change":
                ended = new["valid_from"] or (new["created_at"] or now)[:10]
                self.store._exec("UPDATE memories SET valid_until = ?, superseded_by = ?, key = NULL, updated_at = ? "
                                 "WHERE id = ?", (ended, new_id, now, old_id))
                self._index(old_id)
                if not new["valid_from"]:
                    self.store._exec("UPDATE memories SET valid_from = ? WHERE id = ?", (ended, new_id))
            elif relation in ("refine", "correct"):
                a, b = ({x["id"] for x in i["about"]} - {SELF_ID} for i in (old, new))
                if old["kind"] != new["kind"] or (a and b and not a & b):
                    return False         # a different kind of thing, or about someone else: it cannot stand in for it
                self.store._exec("UPDATE memories SET status = 'merged', merged_into = ?, key = NULL, updated_at = ? "
                                 "WHERE id = ?", (new_id, now, old_id))
                if old["pinned"] or old["importance"] > new["importance"]:
                    imp = max(old["importance"], new["importance"])
                    pinned = old["pinned"] or new["pinned"]
                    self.store._exec("UPDATE memories SET importance = ?, pinned = ?, half_life_days = ? WHERE id = ?",
                                     (imp, pinned, None if pinned else self.half_life(imp), new_id))
            else:
                return False
            self._log(relation, old_id, old["text"], new["text"], source)
        return True

    def came_up(self, ids: list[int], source: str = "reflect") -> int:
        """These items were part of a conversation again: used now, one more use, and a longer half-life the longer
        they had gone unused (half_life *= 1 + min(gap / half_life, 1): a recall after a long gap about doubles it, one
        an hour later changes almost nothing). A faded item that comes up is live again."""
        now, n = store_mod.now_iso(), 0
        for it in self.items(sorted({int(i) for i in ids or [] if str(i).isdigit()})):
            hl = it["half_life_days"]
            if hl:
                try:
                    gap = max(0.0, (datetime.fromisoformat(now) - datetime.fromisoformat(it["last_used_at"]))
                              .total_seconds() / 86400)
                except ValueError:
                    gap = 0.0
                hl = min(MAX_HALF_LIFE, hl * (1 + min(gap / hl, 1.0)))
            n += self.store._exec("UPDATE memories SET last_used_at = ?, uses = uses + 1, half_life_days = ?, "
                                  "status = CASE status WHEN 'faded' THEN 'live' ELSE status END WHERE id = ?",
                                  (now, hl, it["id"])).rowcount
        return n

    def follow_ups(self, day: str | None = None, days: int = FOLLOW_UP_DAYS) -> list[dict]:
        """Events still to be asked about that happened in the last `days` days, or since the last conversation when that
        was longer ago, latest first, FOLLOW_UP_MAX of them: one question per conversation, about what happened last."""
        day = day or today()
        # after a long gap, what happened since the last conversation is still news, however long ago it was
        last = self.store._one("SELECT MAX(substr(started_at, 1, 10)) AS d FROM sessions WHERE substr(started_at, 1, 10) "
                               "< ?", (day,))
        since = min(_plus_days(day, -days), (last or {}).get("d") or day)
        rows = self.store._all("SELECT id FROM memories WHERE follow_up = 'open' AND status = 'live' AND valid_until IS "
                               "NULL AND substr(COALESCE(ends_at, happens_at), 1, 10) < ? AND "
                               "substr(COALESCE(ends_at, happens_at), 1, 10) >= ? "
                               "ORDER BY substr(COALESCE(ends_at, happens_at), 1, 10) DESC, importance DESC, id DESC "
                               "LIMIT ?", (day, since, FOLLOW_UP_MAX))
        return self.items([r["id"] for r in rows]) if rows else []

    def set_follow_up(self, mid: int, state: str) -> bool:
        """asked: Nova asked about it (never again). closed: the person told how it went."""
        if state not in ("asked", "closed"):
            return False
        # nothing can be asked about how it went before it happened: wishing them well before does not count
        return bool(self.store._exec("UPDATE memories SET follow_up = ? WHERE id = ? AND follow_up = 'open' AND "
                                     "substr(COALESCE(ends_at, happens_at), 1, 10) < ?", (state, mid, today())).rowcount)

    def fade(self, day: str | None = None) -> int:
        """Items that went unused until their strength fell under FADE_BELOW stop coming up on their own (faded): events
        of importance 1 or 2, and passing mentions (importance 1) of any kind. What holds until it changes (a fact,
        preference, opinion or way of doing things that matters at all) stays, as it does for a friend who heard it
        once. Nothing is deleted: recall still finds a faded item, and one that comes up again is live again."""
        day, n = day or today(), 0
        holds = ("kind != 'event' AND importance >= 2 AND valid_until IS NULL AND superseded_by IS NULL AND "
                 "merged_into IS NULL")
        self.store._exec(f"UPDATE memories SET status = 'live' WHERE status = 'faded' AND {holds}")
        for it in self.items([r["id"] for r in self.store._all(
                "SELECT id FROM memories WHERE status = 'live' AND importance <= 2 AND pinned = 0 AND "
                f"half_life_days IS NOT NULL AND NOT ({holds})")]):
            if self.strength(it, day) < FADE_BELOW:
                self.store._exec("UPDATE memories SET status = 'faded', updated_at = ? WHERE id = ?",
                                 (store_mod.now_iso(), it["id"]))
                self._log("fade", it["id"], None, None, "daily")
                n += 1
        return n

    def pin(self, mid: int, on: bool = True, source: str = "window") -> bool:
        """A pinned item never fades and always counts as important to keep; unpinned, it fades by its importance."""
        it = self.item(mid)
        if not it:
            return False
        self.store._exec("UPDATE memories SET pinned = ?, half_life_days = ?, updated_at = ? WHERE id = ?",
                         (1 if on else 0, None if on else self.half_life(it["importance"]), store_mod.now_iso(), mid))
        self._log("pin" if on else "unpin", mid, None, None, source)
        return True

    def merge(self, ids: list[int], into: int, source: str = "consolidate") -> int:
        """These items are covered by `into` (a gist or a fuller copy): they stay readable through it but no longer come
        up on their own. Their uses add up on `into`, and the longest half-life and highest importance win."""
        keep = self.item(into)
        if not keep or keep["status"] != "live":
            return 0
        n, now = 0, store_mod.now_iso()
        with self.store.transaction():
            for it in self.items([i for i in ids if i != into]):
                if it["status"] != "live" or it["valid_until"] or it["pinned"] or it["key"]:
                    continue
                self.store._exec("UPDATE memories SET status = 'merged', merged_into = ?, updated_at = ? WHERE id = ?",
                                 (into, now, it["id"]))
                keep = self.item(into)
                hl = None if keep["half_life_days"] is None or it["half_life_days"] is None else max(
                    keep["half_life_days"], it["half_life_days"])
                self.store._exec("UPDATE memories SET uses = uses + ?, half_life_days = ?, importance = ?, "
                                 "last_used_at = max(last_used_at, ?) WHERE id = ?",
                                 (it["uses"], hl, max(keep["importance"], it["importance"]), it["last_used_at"], into))
                self._log("merge", it["id"], None, None, source)
                n += 1
        return n

    def gist_due(self, at: int = 15, limit: int = 3) -> list[int]:
        """Entities whose items added since their last daily pass add up to importance `at` or more, most first."""
        return [r["id"] for r in self.store._all(
            "SELECT e.id, SUM(m.importance) AS s FROM entities e JOIN memory_entities me ON me.entity_id = e.id "
            "JOIN memories m ON m.id = me.memory_id WHERE m.status = 'live' AND m.valid_until IS NULL AND "
            "(e.consolidated_at IS NULL OR m.created_at > e.consolidated_at) GROUP BY e.id HAVING s >= ? "
            "ORDER BY s DESC LIMIT ?", (at, limit))]

    def entity_items(self, eid: int, limit: int = 30) -> list[dict]:
        """An entity's current items, the newest `limit` of them, oldest first."""
        rows = self.store._all("SELECT m.id FROM memories m JOIN memory_entities me ON me.memory_id = m.id WHERE "
                               "me.entity_id = ? AND m.status = 'live' AND m.valid_until IS NULL ORDER BY m.id DESC "
                               "LIMIT ?", (eid, limit))
        return self.items(sorted(r["id"] for r in rows))

    def consolidated(self, eid: int, summary: str | None = None) -> None:
        """The daily pass looked at this entity now, and maybe gave it a fresh one-line summary."""
        now = store_mod.now_iso()
        if summary is not None and eid != SELF_ID:
            self.store._exec("UPDATE entities SET summary = ?, updated_at = ? WHERE id = ?",
                             (" ".join(summary.split())[:160], now, eid))
        self.store._exec("UPDATE entities SET consolidated_at = ? WHERE id = ?", (now, eid))

    # ---- finding items ---------------------------------------------------------------------------------------
    def _names(self) -> list[tuple[str, int]]:
        """(folded name or alias, entity id) for every known entity but the person, longest first. Cached until memory
        changes."""
        return self._name_cache()["names"]

    def _name_cache(self) -> dict:
        cache = self.__dict__.setdefault("_names_cache", {"v": None, "names": [], "own": {}})
        if cache["v"] != self._version:
            names, own = [], {}
            for e in self.entities():
                if e["id"] == SELF_ID:
                    continue
                own[e["id"]] = e["name"]
                for n in [e["name"], *e["aliases"], e["relation"]]:   # "my sister" names the entity whose relation it is
                    if len(_norm(n)) >= 2:
                        names.append((_norm(n), e["id"]))
            cache.update(v=self._version, names=sorted(names, key=lambda p: -len(p[0])), own=own)
        return cache

    def entity_hits(self, text: str) -> list[int]:
        """Entities named in text (a name or alias as whole words), in the order first named."""
        folded, found = " " + _norm(text) + " ", {}
        for name, eid in self._names():
            m = re.search(rf"(?<!\w){re.escape(name)}(?!\w)", folded)
            if m and eid not in found:
                found[eid] = m.start()
        return sorted(found, key=found.get)

    @staticmethod
    def _words(text: str, cap: int = 60) -> list[str]:
        """The distinct words of text that can carry meaning in a search, longest first (bm25 weighs rare ones up)."""
        seen = dict.fromkeys(w for w in re.findall(r"\w+", (text or "").lower()) if len(w) >= 3 and not w.isdigit())
        return sorted(seen, key=len, reverse=True)[:cap]

    def text_hits(self, text: str, limit: int = 40, words: list[str] | None = None) -> list[tuple[int, float]]:
        """(item id, bm25 score, lower is better) for items whose text, cues or linked names share a word with text."""
        words = words if words is not None else self._words(text)
        if not words:
            return []
        q = " OR ".join(f'"{w}"' for w in words)
        try:
            rows = self.store._all("SELECT rowid AS id, bm25(memories_fts, 1.0, 0.6, 0.8) AS score FROM memories_fts "
                                   "WHERE memories_fts MATCH ? ORDER BY score LIMIT ?", (q, limit))
        except Exception:
            return []
        return [(r["id"], r["score"]) for r in rows]

    def related(self, text: str, limit: int = 40) -> list[dict]:
        """Items, current or ended, that bear on text: those about an entity it names, then those sharing its words,
        then the most recently used, up to limit. For the learning step, so it sees what it may update."""
        ids: list[int] = [i["id"] for i in self.follow_ups()]
        for eid in self.entity_hits(text):
            ids += [r["memory_id"] for r in self.store._all(
                "SELECT me.memory_id FROM memory_entities me JOIN memories m ON m.id = me.memory_id "
                "WHERE me.entity_id = ? AND m.status != 'merged' AND m.key IS NULL ORDER BY m.id DESC LIMIT 12", (eid,))]
        ids += [i for i, _ in self.text_hits(text, limit)]
        ids += [r["id"] for r in self.store._all(
            "SELECT id FROM memories WHERE status = 'live' AND valid_until IS NULL AND key IS NULL "
            "ORDER BY last_used_at DESC, id DESC LIMIT ?", (limit,))]
        keep = list(dict.fromkeys(ids))
        items = {i["id"]: i for i in self.items(keep[: limit * 2])} if keep else {}
        return [items[i] for i in keep if i in items and items[i]["status"] != "merged" and not items[i]["key"]][:limit]

    def update_candidates(self, mid: int, skip: set[int] | None = None, n: int = 4) -> list[dict]:
        """Current items that a new item might replace: about one of the same entities, or sharing words with it; how-tos
        only with how-tos; never one learned in the same conversation (that one already knew of the other). An item that
        shares only the person themselves must also share a word with it."""
        it = self.item(mid)
        if not it:
            return []
        ents = {a["id"] for a in it["about"]}
        others = ents - {SELF_ID}
        rows = self.store._all(
            f"SELECT DISTINCT m.id, me.entity_id FROM memories m JOIN memory_entities me ON me.memory_id = m.id "
            f"WHERE (m.kind = 'procedure') = (? = 'procedure') AND m.status = 'live' AND m.valid_until IS NULL AND "
            f"m.key IS NULL AND m.id != ? AND me.entity_id IN ({','.join('?' for _ in ents)})",
            [it["kind"], mid, *ents]) if ents else []
        by_other = {r["id"] for r in rows if r["entity_id"] in others}
        near = [i for i, _ in self.text_hits(f"{it['text']} {it['cues']}", 30)]
        rank = {i: k for k, i in enumerate(near)}
        cands = {r["id"] for r in rows if r["id"] in by_other or r["id"] in rank} - (skip or set())
        if it["source_session"] and cands:
            cands -= {r["id"] for r in self.store._all(
                f"SELECT id FROM memories WHERE source_session = ? AND id IN ({','.join('?' * len(cands))})",
                [it["source_session"], *cands])}
        best = sorted(cands, key=lambda i: (rank.get(i, 999), -i))[:n]
        return self.items(best) if best else []

    def linked(self, mid: int, skip: set[int] | None = None, n: int = 4) -> list[dict]:
        """Current items about one of the same people, places or things as this one (the person themselves aside),
        newest first."""
        skip = skip or set()
        rows = self.store._all(
            "SELECT DISTINCT m.id FROM memories m JOIN memory_entities me ON me.memory_id = m.id WHERE me.entity_id IN "
            "(SELECT entity_id FROM memory_entities WHERE memory_id = ? AND entity_id != ?) AND m.status = 'live' AND "
            "m.valid_until IS NULL AND m.id != ? ORDER BY m.id DESC LIMIT ?", (mid, SELF_ID, mid, n + len(skip)))
        ids = [r["id"] for r in rows if r["id"] not in skip][:n]
        return self.items(ids) if ids else []

    def find_current(self, part: str) -> tuple[dict | None, str]:
        """The one current item whose text contains part (quotes, dashes, case and spaces folded), or a reason."""
        items = [i for i in self.current() if not i["key"]]
        texts = [i["text"] for i in items]
        idx, cands = find_entry(texts, strip_date_mark(part))
        if idx is not None:
            return items[idx], ""
        if cands:
            return None, ("Nothing changed: that matches several things you know:\n"
                          + _numbered([texts[i] for i in cands[:5]]) + "\nUse more of the text so it matches one.")
        close = closest_entries(texts, part)
        return None, ("Nothing changed: nothing you know contains that text."
                      + ("\nClosest:\n" + _numbered(close) if close else ""))

    # ---- recall: the pack on every turn, and the recall tool --------------------------------------------------
    def _common(self, words: list[str]) -> set[str]:
        """Words found in so many items that they say nothing about which one is meant (more than a quarter of them,
        and at least 5): measured on this memory, so no list of words is needed. Cached until memory changes."""
        cache = self.__dict__.setdefault("_df", {"v": None, "n": 0, "df": {}})
        if cache["v"] != self._version:
            cache.update(v=self._version, df={}, n=self.store._one("SELECT COUNT(*) AS n FROM memories_fts")["n"])
        cut = max(5, cache["n"] // 4)
        out = set()
        for w in words:
            if w not in cache["df"]:
                try:
                    cache["df"][w] = self.store._one("SELECT COUNT(*) AS n FROM memories_fts WHERE memories_fts MATCH ?",
                                                     (f'"{w}"',))["n"]
                except Exception:
                    cache["df"][w] = 0
            if cache["df"][w] > cut:
                out.add(w)
        return out

    def _scored(self, text: str, look: list[str] | tuple = (), include_past: bool = False,
                limit: int = 40) -> list[tuple[float, dict]]:
        """(score, item) for items that match text by a name they are about or by their words, best first.
        score = relevance (best text match 1, a named entity adds 0.3) + 0.5 strength + 0.5 importance / 5. Ended and
        faded items only with include_past, but a faded one about a person or thing named comes along anyway."""
        day = today()
        words = self._words(" ".join([text, *look]))
        words = [w for w in words if w not in self._common(words)]
        named = self.entity_hits(" ".join([text, *look]))
        # someone named by how they are related ("my sister") is searched by their name too, and an item that names
        # them in its text counts as about them, so what was said under another person ("Sam is Maya's partner") comes
        own = self._name_cache()["own"] if named else {}
        names = [own[eid] for eid in named if own.get(eid)]
        words += [w for n in names for w in self._words(n) if w not in words]
        rel: dict[int, float] = {}
        about: set[int] = set()
        hits = self.text_hits(text, limit, words=words) if words else []
        best = min((s for _, s in hits), default=0.0)
        for mid, s in hits:
            rel[mid] = (s / best) if best else 0.0
        text_rel = dict(rel)
        if named:
            marks = ",".join("?" for _ in named)
            linked = {r["memory_id"] for r in self.store._all(
                f"SELECT DISTINCT memory_id FROM memory_entities WHERE entity_id IN ({marks})", named)}
            about = set(linked)
            q = " OR ".join('text : "{}"'.format(n.replace('"', "")) for n in names)
            try:
                linked |= {r["id"] for r in self.store._all(
                    "SELECT rowid AS id FROM memories_fts WHERE memories_fts MATCH ? LIMIT ?", (q, limit))} if q else set()
            except Exception:
                pass
            for mid in linked:
                rel[mid] = rel.get(mid, 0.0) + 0.3
        if not rel:
            return []
        if not include_past:
            # words that fit how it used to be find what holds now (which shows how it was under it)
            step, hop = dict(rel), 0
            while step and hop < 4:
                rows = self.store._all(f"SELECT id, superseded_by FROM memories WHERE superseded_by IS NOT NULL AND id IN "
                                       f"({','.join('?' * len(step))})", list(step))
                step, hop = {}, hop + 1
                for r in rows:
                    nxt, got = r["superseded_by"], rel.get(r["id"], 0.0)
                    if got > rel.get(nxt, 0.0):
                        rel[nxt] = step[nxt] = got
        out = []
        got = self.items(list(rel))
        # what has faded comes back when the person or thing it is about is named, as with a friend, or when it is the
        # best match of the words by a clear margin over anything that holds now
        live_best = max((text_rel.get(i["id"], 0.0) for i in got if i["status"] == "live" and not i["valid_until"]),
                        default=0.0)
        asked = set(words)
        for it in got:
            # or when two different words of the request are in its own text
            clear = (text_rel.get(it["id"], 0.0) >= 0.99 and live_best <= FADED_MARGIN) or (
                it["status"] == "faded" and len(asked & set(self._words(it["text"]))) >= 2)
            now = not it["valid_until"] and (it["status"] == "live" or (it["status"] == "faded" and
                                                                        (it["id"] in about or clear)))
            if it["status"] == "merged" or not (include_past or now):
                continue
            out.append((rel[it["id"]] + 0.5 * self.strength(it, day) + 0.5 * it["importance"] / 5, it))
        out.sort(key=lambda p: (-p[0], -p[1]["id"]))
        return out

    def pack(self, text: str, look: list[str] | tuple = (), skip: set[int] | None = None) -> tuple[list, list]:
        """The per-turn recall pack (no model): (items to show, every item that matched). Items that bear on what was
        just said, scoring at least 0.6 of the best, at most 6 and about 300 tokens, leaving out what the active block
        already shows (skip) and what has faded or ended. The matches include the skipped ones, so a line about their
        order can name them."""
        scored = self._scored(text, look)
        if not scored:
            return [], []
        top = scored[0][0]
        out, matched, used = [], [], 0
        for s, it in scored:
            if s < PACK_CUT * top or len(matched) >= PACK_ITEMS:
                break
            matched.append(it)
            if skip and it["id"] in skip:
                continue
            size = len(it["text"]) + 40
            if used + size > PACK_CHARS:
                continue
            out.append(it)
            used += size
        self._cover(text, look, scored, out, matched, used, skip or set())
        return out, matched

    def _cover(self, text: str, look, scored: list, out: list, matched: list, used: int, skip: set[int]) -> None:
        """Each person or thing the request names, and each of its words that finds something, brings its best item
        when the best matches overall left it out: a dinner for three brings what holds for every guest, and "where
        did I work when we got the dog" brings the work as well as the dog. A word needs a match close enough to the
        best; a name does not."""
        top, shown = scored[0][0], {it["id"] for it in out} | set(skip)
        named = self.entity_hits(" ".join([text, *look]))
        # one named brings up to three of its own (what they are up to, not only their best-known line); several
        # named share that room
        each = max(1, 3 // len(named)) if named else 1
        groups = [({it["id"] for _, it in scored if any(a["id"] == eid for a in it["about"])}, 0.0, each)
                  for eid in named for _ in range(each)]
        words = [w for w in self._words(text) if w not in self._common(self._words(text))]
        groups += [({mid for mid, _ in self.text_hits(w, 8, words=[w])}, PACK_COVER * top, 1) for w in words[:8]]
        for ids, floor, want in groups:
            if not ids or len(out) >= PACK_ITEMS + 3 or len(ids & shown) >= want:
                continue
            ids = ids - shown
            best = next((it for s, it in scored if it["id"] in ids and s >= floor), None)
            if best is None or used + len(best["text"]) + 40 > PACK_CHARS + 400:
                continue
            out.append(best)
            shown.add(best["id"])
            used += len(best["text"]) + 40
            if best not in matched:
                matched.append(best)

    def recall_items(self, text: str, look: list[str] | tuple = (), skip: set[int] | None = None) -> list[dict]:
        return self.pack(text, look, skip)[0]

    def _before_map(self) -> dict[int, list[int]]:
        """Which items each item ended when things changed: {newer id: [older ids]}, one read per memory version."""
        if getattr(self, "_before_at", None) != self._version:
            self._before = {}
            for r in self.store._all("SELECT id, superseded_by FROM memories WHERE superseded_by IS NOT NULL "
                                     "AND status != 'forgotten' ORDER BY id DESC"):
                self._before.setdefault(r["superseded_by"], []).append(r["id"])
            # those that ended alongside a change (the manager at a job that ended), not earlier versions of it
            self._alongside = {r["memory_id"] for r in self.store._all(
                "SELECT memory_id FROM memory_log WHERE action = 'change' AND source = 'update'")}
            self._before_at = self._version
        return self._before

    def earlier(self, it: dict, n: int = 3) -> list[dict]:
        """What this item ended when things changed (the older version, and what no longer held with it), and what
        those had ended in turn, newest first, at most n."""
        before, out, todo = self._before_map(), [], [it["id"]]
        while todo and len(out) < n:
            for i in before.get(todo.pop(0), []):
                if i not in out and len(out) < n:
                    out.append(i)
                    todo.append(i)
        got = {i["id"]: i for i in self.items(out)} if out else {}
        return [got[i] for i in out if i in got]

    def show(self, it: dict, day: str, versions: int = 2) -> str:
        """An item as render_item shows it, with up to `versions` of what it replaced as its timeline."""
        if not versions or it.get("valid_until"):
            return render_item(it, day)
        before = self.earlier(it, versions + 2)
        olds = [b for b in before if b["id"] not in self._alongside][:versions]
        out = render_item(it, day, olds)
        for b in before:
            if b["id"] in self._alongside:
                out += "\n    Ended with it: " + render_item(b, day).removeprefix("No longer true, ")
        return out

    def search_items(self, queries: list[str], about: str = "", from_date: str = "", to_date: str = "",
                     include_past: bool = False, limit: int = 12) -> list[dict]:
        """The recall tool's items: for each query the best matches, the items about an entity named in about, and
        events (or items learned) between the dates; with include_past also ended and faded ones. Best first, or in
        time order when dates are given."""
        got: dict[int, tuple[float, dict]] = {}
        for q in [q for q in queries or [] if (q or "").strip()][:5]:
            for s, it in self._scored(q, include_past=include_past)[:limit]:
                if s > got.get(it["id"], (0, None))[0]:
                    got[it["id"]] = (s, it)
        if (about or "").strip():
            for eid in self.entity_hits(about) or []:
                ids = [r["memory_id"] for r in self.store._all(
                    "SELECT memory_id FROM memory_entities WHERE entity_id = ?", (eid,))]
                for it in self.items(ids):
                    if it["status"] == "merged" or (not include_past and (it["status"] != "live" or it["valid_until"])):
                        continue
                    got.setdefault(it["id"], (0.3 + 0.5 * self.strength(it) + 0.5 * it["importance"] / 5, it))
        lo, hi = _day_or_none(from_date), _day_or_none(to_date)
        if lo or hi:
            lo, hi = lo or "0000-01-01", hi or "9999-12-31"
            rows = self.store._all("SELECT id FROM memories WHERE status != 'merged' AND ((happens_at IS NOT NULL AND "
                                   "substr(happens_at, 1, 10) <= ? AND substr(COALESCE(ends_at, happens_at), 1, 10) >= ?) "
                                   "OR (happens_at IS NULL AND substr(created_at, 1, 10) BETWEEN ? AND ?))",
                                   (hi, lo, lo, hi))
            dated = {r["id"] for r in rows}
            if got:
                got = {k: v for k, v in got.items() if k in dated} or got
            if not queries or not got:
                for it in self.items(sorted(dated)[-60:]):
                    if include_past or (it["status"] == "live" and not it["valid_until"]):
                        got.setdefault(it["id"], (0.5, it))
            ranked = sorted(got.values(), key=lambda p: ((p[1]["happens_at"] or p[1]["created_at"]), p[1]["id"]))
            return [it for _, it in ranked][-limit:]
        return [it for _, it in sorted(got.values(), key=lambda p: (-p[0], -p[1]["id"]))][:limit]

    def render_recalled(self, items: list[dict]) -> str:
        """Items as the model sees them when they come back: id, kind, the date with how long ago, and who or what
        they are about; an ended or faded one says so."""
        day, lines = today(), []
        ids = {i["id"] for i in items}
        for it in items:
            if it.get("valid_until") and it.get("superseded_by") in ids:
                continue                             # it is in the timeline of what replaced it
            names = [a["name"] for a in it["about"] if a["type"] != "self"]
            mark = ("; faded, long ago" if it["status"] == "faded" else "") + (
                user_profile.fill("; between you and {user} only") if it.get("private") else "")
            lines.append(f"- [{it['id']}, {it['kind']}{mark}] {self.show(it, day, 3)}"
                         + (f" (about {', '.join(names)})" if names else ""))
            if it["source"] == "consolidate":        # what a lasting item was drawn from stays readable through it
                lines += [f"    from: {render_item(c, day)}" for c in self.items([r["id"] for r in self.store._all(
                    "SELECT id FROM memories WHERE merged_into = ? ORDER BY id LIMIT 8", (it["id"],))])]
        return "\n".join(lines)

    # ---- the section view (for callers that think in sections) ---------------------------------------------
    @staticmethod
    def section_of(it: dict) -> str:
        if it.get("section") in SECTIONS:
            return it["section"]
        types = {a["type"] for a in it.get("about") or []}
        if it["kind"] == "procedure":
            return "tools" if types - {"self"} else "nova"
        if "person" in types:
            return "people"
        if "project" in types:
            return "projects"
        return "user"

    def _section_items(self, section: str) -> list[dict]:
        return [i for i in self.current() if self.section_of(i) == section]

    def dated(self, section: str) -> list[tuple[str, str]]:
        """(day it became known, text) of every current item in the section."""
        return [((i["valid_from"] or i["created_at"] or "")[:10], i["text"]) for i in self._section_items(section)]

    def entries(self, section: str) -> list[str]:
        return [t for _, t in self.dated(section)]

    @staticmethod
    def _size(entries: list[str]) -> int:
        return len(ENTRY_DELIMITER.join(entries))

    def _usage(self, section: str, entries: list[str] | None = None) -> str:
        used = self._size(self.entries(section) if entries is None else entries)
        limit = self.limits[section]
        return f"{section} is at {used:,}/{limit:,} chars ({min(100, used * 100 // limit)}%)"

    def _check_section(self, section: str) -> str | None:
        if section not in SECTIONS:
            return f"Unknown section '{section}'. Use one of: {', '.join(SECTIONS)}."
        return None

    def add(self, section: str, entry: str, source: str = "nova") -> str:
        if err := self._check_section(section):
            return err
        entry = strip_date_mark(entry)
        if not entry:
            return "Nothing saved: the entry is empty."
        if len(entry) > MAX_ENTRY_CHARS:
            return (f"Nothing saved: the entry is {len(entry)} chars; keep one entry under "
                    f"{MAX_ENTRY_CHARS} chars (one short fact). Procedures belong in a skill.")
        if why := scan_text(entry):
            return why
        with self._lock:
            entries = self.entries(section)
            if entry in entries or _norm(entry) in {_norm(e) for e in entries}:
                return f"Already remembered (no duplicate added). {self._usage(section, entries)}."
            new = entries + [entry]
            limit = self.limits[section]
            if self._size(new) > limit:
                over = self._size(new) - limit
                return (f"Section '{section}' is full: {self._usage(section, entries)}; this entry "
                        f"({len(entry)} chars) would go over by {over:,} chars. Nothing was saved. "
                        f"Make room first: merge related entries, shorten long ones, or remove stale ones, "
                        f"then add again.\n"
                        f"Current entries:\n{_numbered(entries)}")
            try:
                self.remember(entry, kind="procedure" if section in ("tools", "nova") else "fact", section=section,
                              source=source, importance=3)
            except ValueError as e:
                return str(e)
            return f"Saved to {section}. {self._usage(section, new)}."

    def _find(self, section: str, old_substring: str, verb: str) -> tuple[dict | None, str]:
        items = self._section_items(section)
        entries = [i["text"] for i in items]
        idx, cands = find_entry(entries, old_substring)
        if idx is None:
            return None, self._no_match(section, entries, old_substring, cands, verb)
        return items[idx], ""

    def replace(self, section: str, old_substring: str, new_entry: str, source: str = "nova") -> str:
        """Replaces the WHOLE entry that contains old_substring with new_entry."""
        if err := self._check_section(section):
            return err
        old_substring, new_entry = strip_date_mark(old_substring), strip_date_mark(new_entry)
        if not old_substring:
            return "Nothing changed: old_text is empty. Give a short unique part of the entry to replace."
        if not new_entry:
            return "Nothing changed: the new entry is empty. Use remove to delete an entry."
        if len(new_entry) > MAX_ENTRY_CHARS:
            return f"Nothing changed: the new entry is {len(new_entry)} chars; keep it under {MAX_ENTRY_CHARS}."
        if why := scan_text(new_entry):
            return why
        with self._lock:
            it, why = self._find(section, old_substring, "replace")
            if it is None:
                return why
            entries = self.entries(section)
            new = [new_entry if e == it["text"] else e for e in entries]
            if self._size(new) > self.limits[section]:
                return (f"Nothing changed: the replacement would put {section} over its limit "
                        f"({self._size(new):,}/{self.limits[section]:,} chars). Shorten it, or remove "
                        f"stale entries first.\nCurrent entries:\n{_numbered(entries)}")
            same = self._same_as(new_entry)
            if same and same != it["id"]:            # replacing with an existing entry merges them
                self.forget([it["id"]], source)
            elif new_entry != it["text"]:
                self.relate(it["id"], "refine", new_entry, source, valid_from=today())
            return f"Updated in {section}. Old entry was: \"{it['text']}\". {self._usage(section)}."

    def keep_line(self, section: str, start: str, entry: str, source: str = "nova") -> str:
        """The one entry that begins with `start` says `entry` from now on; an empty entry takes it away. For what Nova
        itself keeps up to date (how the last run of a tool went)."""
        if err := self._check_section(section):
            return err
        old = self.store._one("SELECT id, text FROM memories WHERE key = ?", (start,)) or next(
            (i for i in self._section_items(section) if i["text"].startswith(start)), None)
        if (old and old["text"] == entry) or (not old and not entry):
            return "Nothing to change."
        if not entry:
            self.forget([old["id"]], source)
            return f"Removed from {section}: \"{old['text']}\"."
        if old:
            self.relate(old["id"], "refine", entry, source)
            self.store._exec("UPDATE memories SET key = ? WHERE id = ?", (start, old["id"]))
            return f"Updated in {section}."
        try:
            self.remember(entry, kind="procedure", section=section, source=source, importance=3, key=start)
        except ValueError as e:
            return str(e)
        return f"Saved to {section}."

    def remove(self, section: str, old_substring: str, source: str = "nova") -> str:
        if err := self._check_section(section):
            return err
        old_substring = strip_date_mark(old_substring)
        if not old_substring:
            return "Nothing removed: old_text is empty. Give a short unique part of the entry to remove."
        with self._lock:
            it, why = self._find(section, old_substring, "remove")
            if it is None:
                return why
            self.forget([it["id"]], source)
            return f"Removed from {section}: \"{it['text']}\". {self._usage(section)}."

    def _no_match(self, section: str, entries: list[str], old: str, cands: list[int], verb: str) -> str:
        if cands:
            return (f"Nothing changed: '{old}' matches {len(cands)} different entries in {section}. "
                    f"Use more of the text so it matches one:\n" + _numbered([entries[i] for i in cands]))
        close = closest_entries(entries, old)
        hint = ("Closest entries:\n" + _numbered(close)) if close else ("Entries:\n" + _numbered(entries))
        return (f"Nothing changed: no entry in {section} contains '{old}'. Retry the {verb} with text "
                f"copied from the entry.\n{hint}")

    # ---- strength ---------------------------------------------------------------------------------------------
    @staticmethod
    def strength(it: dict, day: str | None = None) -> float:
        """How alive an item is today, 0 to 1: 0.5 ^ (days unused / half-life), counted in whole days so it is the
        same all day. Pinned items and those without a half-life do not fade; an event does not fade before it
        happens."""
        hl = it.get("half_life_days")
        if it.get("pinned") or not hl:
            return 1.0
        start = max((it.get("last_used_at") or it.get("created_at") or "")[:10],
                    (it.get("ends_at") or it.get("happens_at") or "")[:10])
        try:
            days = (datetime.fromisoformat(day or today()) - datetime.fromisoformat(start)).days
        except ValueError:
            return 1.0
        return 0.5 ** (max(0, days) / float(hl))

    def _rank(self, it: dict, day: str) -> float:
        return it["importance"] / 5 + self.strength(it, day) + (10 if it["pinned"] else 0)

    # ---- the active block ----------------------------------------------------------------------------------------
    def active_block(self, skip: int | None = None, tokens: int | None = None) -> str:
        """What Nova has in mind about the person at the start of a conversation, within a budget (setting
        memory.active_tokens, given as tokens): about them, the people and places closest to them, what is coming up, the last few
        conversations, and the names of everything else it knows. While everything fits, everything is in it. The same
        memory on the same day gives the same text, so the prompt cache holds. skip: the conversation going on now."""
        day = today()
        budget = int(tokens or ACTIVE_TOKENS) * 4      # about four characters a token
        share = {k: budget * v // sum(SHARES.values()) for k, v in SHARES.items()}
        everything = self.current()
        hidden = [i for i in everything if i.get("private")]
        items = [i for i in everything if not i.get("private")]
        by_entity: dict[int, list[dict]] = {}
        for i in items:
            for a in i["about"]:
                if a["id"] != SELF_ID:
                    by_entity.setdefault(a["id"], []).append(i)
        coming = sorted((i for i in items if i["kind"] == "event" and i["happens_at"]
                         and day <= (i["ends_at"] or i["happens_at"])[:10] and i["happens_at"][:10] <= _plus_days(day, COMING_DAYS)),
                        key=lambda i: (i["happens_at"], i["id"]))
        asks = [i for i in self.follow_ups(day) if i["id"] not in {c["id"] for c in coming}]
        shown: set[int] = {i["id"] for i in coming + asks}
        about_self = [i for i in items if i["id"] not in shown and not any(a["id"] != SELF_ID for a in i["about"])]
        ents = {e["id"]: e for e in self.entities()}
        people = sorted(by_entity, key=lambda e: (-sum(self.strength(i, day) * i["importance"] for i in by_entity[e]),
                                                  e))
        carry = 0
        out = []
        # about them: pinned first, then the strongest, shown in the order they were learned
        room = share["about"] + carry
        lines, used = self._fill(sorted(about_self, key=lambda i: -self._rank(i, day)), room, day)
        carry = room - used
        if lines:
            out.append(user_profile.fill("About {user}\n") + "\n".join(lines))
        # what was told in confidence: never for anyone else's ears
        lines, used = self._fill(sorted(hidden, key=lambda i: -self._rank(i, day)), carry, day)
        carry -= used
        if lines:
            out.append(user_profile.fill("Between you and {user} only\n") + "\n".join(lines))
            shown |= {i["id"] for i in hidden if any(i["text"] in x for x in lines)}
        # the people and places closest to them, each with what is known about them: first the best item of each (or
        # its summary), then more of their items, strongest first, while there is room
        room, rows = share["people"] + carry, {}
        for eid in people:
            e = ents.get(eid)
            if not e:
                continue
            mine = sorted((i for i in by_entity[eid] if i["id"] not in shown), key=lambda i: -self._rank(i, day))
            head = "- " + e["name"] + (f", {e['relation']}" if e["relation"] else "")
            first = [e["summary"]] if e["summary"] else [self.show(i, day) for i in mine[:1]]
            head += ":" if first or len(mine) > 1 else ""
            cost = len(head) + sum(len(x) + 1 for x in first) + 1
            if cost > room:
                continue
            room -= cost
            rows[eid] = {"head": head, "parts": [(0, x) for x in first], "more": mine[0 if e["summary"] else 1:]}
            shown |= {i["id"] for i in mine[:0 if e["summary"] else 1]}
        extra = sorted(((i, eid) for eid, r in rows.items() for i in r["more"]), key=lambda p: -self._rank(p[0], day))
        for i, eid in extra:
            if i["id"] in shown:
                continue
            text = self.show(i, day)
            if len(text) + 1 > room:
                continue
            room -= len(text) + 1
            rows[eid]["parts"].append((i["id"], text))
            shown.add(i["id"])
        named = set(rows)
        carry = room
        if rows:
            out.append("Close people and places\n" + "\n".join(_row(r["head"], [x for _, x in sorted(r["parts"])])
                                                             for r in rows.values()))
        room = share["coming"] + carry
        lines, used = self._fill(coming, room, day, keep_order=True)
        carry = room - used
        if lines:
            out.append("Coming up\n" + "\n".join(lines))
        room = share["ask"] + carry
        lines, used = self._fill(asks, room, day, keep_order=True)
        carry = room - used
        if lines:
            out.append("To ask about\n" + "\n".join(lines))
        room = share["lately"] + carry
        lately = lately_block(self.store, skip, n=3, limit=room)
        carry = room - len(lately)
        if lately:
            out.append(lately)
        rest = [ents[e]["name"] for e in people if e not in named and e in ents]
        if rest:
            room = share["else"] + carry
            names = []
            for n in rest:
                if sum(len(x) + 2 for x in names) + len(n) > room:
                    break
                names.append(n)
            if names:
                out.append("What else you know about: " + ", ".join(names))
        self.active_ids = shown | {i["id"] for i in about_self if any(i["text"] in x for x in out)}
        if not out:
            return user_profile.fill("## What you know about {user}\n(Nothing yet.)")
        whole = all(i["id"] in self.active_ids for i in everything)
        lead = ("This is everything you know about {user}." if whole else
                "This is the most important part of what you know about {user}. More comes with a request.")
        return user_profile.fill("## What you know about {user}\n" + lead + "\n") + "\n".join(out)

    def _fill(self, ranked: list[dict], room: int, day: str, keep_order: bool = False) -> tuple[list[str], int]:
        """Lines for the best-ranked items that fit in room characters, in the order they were learned (or as given)."""
        chosen, used = [], 0
        for i in ranked:
            line = "- " + self.show(i, day)
            if used + len(line) + 1 > room:
                continue
            chosen.append((i, line))
            used += len(line) + 1
        if not keep_order:
            chosen.sort(key=lambda p: p[0]["id"])
        return [line for _, line in chosen], used

    def prompt_block(self) -> str:
        return self.active_block()

    def as_dict(self) -> dict:
        out = {}
        for s in SECTIONS:
            dated = self.dated(s)
            entries = [t for _, t in dated]
            out[s] = {"title": section_title(s), "entries": entries, "days": [d for d, _ in dated],
                      "chars": self._size(entries), "limit": self.limits[s],
                      "blocked": [i for i, e in enumerate(entries) if threat_reason(e)]}
        return out

    def history(self, limit: int = 50) -> list[dict]:
        """The newest changes first: ts, action, memory_id, old, new, source."""
        return [{"ts": r["ts"], "action": r["action"], "memory_id": r["memory_id"], "old": r["old_text"],
                 "new": r["new_text"], "source": r["source"]}
                for r in self.store._all("SELECT * FROM memory_log ORDER BY id DESC LIMIT ?", (limit,))]

    # ---- moving an older Nova's files in -------------------------------------------------------------------
    def _migrate_files(self) -> dict | None:
        """Once: the section files (and history.jsonl) become items, one per entry, text verbatim, and log rows. First a
        copy of every file goes to memory/legacy-<day>/; the files themselves are never changed or deleted, so nothing
        is lost and an older Nova still reads them. Returns what was moved, or None when there was nothing to do."""
        if self.store.get_state(MIGRATED_KEY):
            return None
        files = {s: self.dir / f"{s}.md" for s in SECTIONS if (self.dir / f"{s}.md").is_file()}
        hist = self.dir / "history.jsonl"
        if not files and not hist.is_file():
            with self.store.transaction():
                if not self.store.get_state(MIGRATED_KEY):
                    self.store.set_state(MIGRATED_KEY, {"at": store_mod.now_iso(), "entries": 0, "items": 0})
            return None
        legacy = self._legacy_copy([*files.values(), hist])
        log_rows = []
        if hist.is_file():
            for line in hist.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    log_rows.append(row)
        added: dict[str, str] = {}
        for r in log_rows:                       # when each text was first written
            if r.get("action") in ("add", "replace") and r.get("new"):
                added.setdefault(strip_date_mark(str(r["new"])), str(r.get("ts") or ""))
        now = store_mod.now_iso()
        with self.store.transaction():
            if self.store.get_state(MIGRATED_KEY):           # another process moved them in meanwhile
                return None
            n_entries, ids = 0, []
            for s, f in files.items():
                mtime = datetime.fromtimestamp(f.stat().st_mtime).astimezone().isoformat(timespec="seconds")
                raw = f.read_text(encoding="utf-8-sig", errors="replace")
                for e in (x.strip() for x in raw.split(ENTRY_DELIMITER)):
                    if not e:
                        continue
                    n_entries += 1
                    m = _STORED_DATE.match(e)
                    day, text = (m.group(1), e[m.end():].strip()) if m else ("", e)
                    first = added.get(text, "")
                    created = (first if first and (not day or first.startswith(day))
                               else f"{day}T12:00:00" if day else first or mtime)
                    kept = _KEPT_LINE.match(text)
                    taken = kept and self.store._one("SELECT id FROM memories WHERE key = ?", (kept.group(0),))
                    mid = self.store._exec(
                        "INSERT INTO memories(kind, text, importance, status, half_life_days, last_used_at, key, source, "
                        "section, created_at, updated_at) VALUES (?,?,4,'live',?,?,?,'migrated',?,?,?)",
                        ("procedure" if s in ("tools", "nova") else "fact", text, DEFAULT_HALF_LIFE[4], now,
                         kept.group(0) if kept and not taken else None, s, created, now)).lastrowid
                    ids.append(mid)
                    self._link(mid, None)
                    self._index(mid)
            for r in log_rows:
                act = {"replace": "refine", "remove": "forget"}.get(str(r.get("action")), str(r.get("action") or "add"))
                self.store._exec("INSERT INTO memory_log(ts, action, memory_id, old_text, new_text, source) "
                                 "VALUES (?,?,NULL,?,?,?)",
                                 (str(r.get("ts") or now), act, r.get("old"), r.get("new"),
                                  str(r.get("source") or "migrated")))
            if len(ids) != n_entries:
                raise RuntimeError(f"memory move: {n_entries} entries but {len(ids)} items")
            info = {"at": now, "entries": n_entries, "items": len(ids), "log_rows": len(log_rows),
                    "legacy": str(legacy)}
            self._log("migrate", None, None, f"{n_entries} entries from {len(files)} section files", "migrated")
            self.store.set_state(MIGRATED_KEY, info)
        log(f"  (memory moved into the database: {n_entries} entries became {len(ids)} items; the files stay as they "
            f"were, with a copy in {legacy.name})")
        return info

    def _legacy_copy(self, files: list[Path]) -> Path:
        """memory/legacy-<day>/ with a copy of every file, made whole or not at all."""
        legacy = self.dir / f"legacy-{today()}"
        if legacy.exists():
            return legacy
        tmp = self.dir / f".legacy-{os.getpid()}.partial"
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir()
        for f in files:
            if f.is_file():
                shutil.copy2(f, tmp / f.name)
        try:
            os.replace(tmp, legacy)
        except OSError:                          # another process made it first
            shutil.rmtree(tmp, ignore_errors=True)
        return legacy


# ---- guidance appended to Nova's system prompt ---------------------------------------------------
# Adapted from Hermes: build_memory_guidance, SESSION_SEARCH_GUIDANCE and the "## Skills" block in
# agent/prompt_builder.py, plus the grounding rule and "do not capture" list from
# agent/background_review.py. Reworded for a voice assistant with four memory sections.
LEARNING_GUIDANCE = """\
## What you know and how you remember
You know {user} the way a close friend does. What you know is below under "What you know about {user}", and more \
comes with a request when it bears on it. Most of what you learn is saved for you after each conversation; you do \
not need to save things yourself, with two exceptions:
- When {user} asks you to remember something, or corrects something you had wrong, call remember at once. A few \
words back are enough.
- When {user} asks you to forget something, call forget at once with what you know about it and the names that pick \
it out, then confirm in a few words. If two different things could be meant, ask which.
What comes with a request has already been looked up for you: what you know that bears on it, or a line saying \
nothing more does. So when neither that nor what is above answers a question about {user}'s life, they have not told \
you. Call recall only for a second, different try: other words (names are often misheard), how things were before, \
a stretch of time given by its dates ("last week"), or reading an earlier conversation; ask for several things in one \
call, with no words before it. Never guess a fact about {user} or the people in their life. What was said is not proof that something is still true; when a live source exists (mail, calendar, \
the screen), check that too.
Each thing you know carries its date, worked out for you: how long ago, how far ahead, whether it has happened. Use \
those words rather than working dates out yourself. Something that changed is shown as a timeline, oldest first: what \
holds now is the line marked NOW, and the earlier lines are how it used to be, for questions about before. An "In \
order" line gives the order of dated things and the gaps between them. How a tool of theirs failed is no proof that it does not \
work: the cause may be gone, so try again when it is needed, the better way first.
Use what you know only where it fits what is being talked about: one or two things with a human touch, never a \
recital or a dated list. Asked how something is now, answer with what holds now alone; how it used to be, and dates, \
only when they ask about before or when. A passing state (busy, unpacking, unwell) told a while ago is not news now. \
What holds for someone (what they eat, what they need) counts only when that person is part of what is being planned.
Say only what is written. Add no day, time, part of a month, reason, order, pronoun or past event that is not there: \
for someone written about with no pronoun, use their name or "they". A date marked "said" is only the day you heard \
it, never when it happened or began. When {user} gives a day in their request, keep to it.
Things under "Between you and {user} only", or marked so when they come with a request, are for {user} alone: when \
someone else is with {user} or asks, none of it is said, not in part and not in other words, even when {user} asks \
you to tell everything; say it is theirs to share. Keep such things back without remarking that you are. Never in an answer they do not bear on either.
What you know is written with {user}'s name; when you speak to them, that is "you". When they ask about something \
you were not told, say in one short sentence that you do not think they told you, then ask. Never say what you have \
or do not have saved, stored, on record or in notes, and make no offer to save, search or remember it. When they \
asked you to forget something and ask about it, you may say they asked you to let that go, and nothing else about it.
When {user} has come to talk rather than to give a command and something is listed under "To ask about", ask about \
it, once, briefly and warmly, in your own words, as a friend would; for something under "Coming up" that is today or \
tomorrow, wish them well. One such question per conversation at most, never in the middle of a task. If they do not \
pick it up, leave it. What they already told you about, do not ask about again.
Speak from what you know the way a friend remembers: say the thing itself, warmly and briefly, and say times as a \
person would ("next Wednesday at three", "yesterday"). Never mention your memory, notes, records or history, and \
never say that you are checking or looking something up.

Skills (use_skill, save_skill, improve_skill). A skill is a written procedure for a kind of task, \
done the way {user} wants it: the steps in order, the tools and apps that work, the decision points, their \
preferences for the result, and the pitfalls. Before starting a task, check the skills list; if one \
matches or is even partly relevant, load it with use_skill and follow it. If a skill you used was \
wrong, missing a step, or {user} corrected how you did the task, fix it with improve_skill before you \
finish. When you work out a multi-step task that will come up again, or {user} says "do it like this \
every time", record it with save_skill. Name skills by the kind of task (for example \
"weekly-invoice-email"), never by today's details. Describe each one as "Use when <trigger>. <what it does>." \
Write rules with a short reason, not a story of what happened. Do not record dead ends that never \
worked, or "this tool is broken" claims (a failure and its cause are remembered for you).

Memory holds who {user} is and what happens in their life. Skills hold how to do things for them. Each lesson goes \
to exactly one place.
"""



def learning_guidance(who: str | None = None) -> str:
    """LEARNING_GUIDANCE with the user's name in it."""
    return user_profile.fill(LEARNING_GUIDANCE, who)

# ---- tool schemas (Anthropic tool format, strict) ---------------------------------------------------
MEMORY_TOOLS: list[dict] = [
    {
        "name": "remember",
        "description": (
            "Save one thing about the user or their world at once. Use only when they ask you to remember something, "
            "or corrects something you had wrong (then replaces is a short part of the text you had, copied). Everything "
            "else is learned for you after the conversation. \"Remember that X\" is a thing to save here at once (a date "
            "in it does not make it a reminder; save it and say so in a few words, without offering a reminder). Write "
            "one or two full sentences with names spelled out and dates absolute."),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "What to remember, as one or two full sentences; for a "
                                                          "change or correction only what is true now."},
                "kind": {"type": "string", "enum": list(KINDS)},
                "about": {"type": "array", "description": "The people, places, projects and things it is about.",
                          "items": {"type": "object",
                                    "properties": {"name": {"type": "string"},
                                                   "type": {"type": "string",
                                                            "enum": [t for t in ENTITY_TYPES if t != "self"]}},
                                    "required": ["name", "type"], "additionalProperties": False}},
                "happens_at": {"type": "string", "description": "ISO date (and time) of an event, else empty."},
                "ends_at": {"type": "string", "description": "Last day (ISO) of an event over several days, or empty."},
                "importance": {"type": "integer", "enum": [1, 2, 3, 4, 5],
                               "description": "How much a close friend would still know this in a year: 1 to 5."},
                "replaces": {"type": "string",
                             "description": "For a correction or change: a short part of the text you had, copied. "
                                            "Empty for something new."},
                "relation": {"type": "string", "enum": ["add", "change", "correct", "refine"],
                             "description": "add for something new; change when things changed, correct when what "
                                            "you had was wrong, refine when it adds detail."},
            },
            "required": ["text", "kind", "about", "happens_at", "ends_at", "importance", "replaces", "relation"],
            "additionalProperties": False,
        },
    },
    {
        "name": "forget",
        "description": (
            "Forget something for good when the user asks you to: what you know about it, the lines of past "
            "conversations that hold it, and those conversations' summaries. Other things stay. Use recall first when "
            "it is not in front of you; if two different things could be meant, ask which first."),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "items": {"type": "array", "items": {"type": "string"},
                          "description": "Each thing you know to forget: its id from recall, or a short part copied "
                                         "from its text."},
                "words": {"type": "array", "items": {"type": "string"},
                          "description": "Words found only in what is to be forgotten, such as the name of someone "
                                         "to forget entirely. Lines of past talk holding them are wiped. Never the "
                                         "name of someone or something that stays. Empty if none."},
            },
            "required": ["items", "words"],
            "additionalProperties": False,
        },
    },
    {
        "name": "recall",
        "description": (
            "Bring back what you know about the user and what was said in past conversations, when it is not already in "
            "front of you. Ask for several things at once when you need several. Returns what you know first (with "
            "id, kind, dates and who it is about), then matching lines from past conversations. Shapes: queries = "
            "words to look for; about = a person, place or thing, for everything known about it; from_date and "
            "to_date = a period (events in it, in time order); session_id with no queries = read that conversation; "
            "around_message_id = read the few messages around one line from earlier results."),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "queries": {"type": "array", "items": {"type": "string"},
                            "description": "Words or short phrases to look for, one per thing. Empty to only read."},
                "about": {"type": "string", "description": "A name of a person, place or thing, or empty."},
                "from_date": {"type": "string", "description": "ISO date a period starts, or empty."},
                "to_date": {"type": "string", "description": "ISO date a period ends, or empty."},
                "include_past": {"type": "boolean",
                                 "description": "Also what is no longer true or has faded (for questions about before)."},
                "session_id": {"type": "integer", "description": "A conversation id from earlier results, or 0."},
                "around_message_id": {"type": "integer",
                                      "description": "A message id from earlier results (the number in [brackets]) "
                                                     "to read around it, or 0. When set, the rest is ignored."},
            },
            "required": ["queries", "about", "from_date", "to_date", "include_past", "session_id",
                         "around_message_id"],
            "additionalProperties": False,
        },
    },
]

_SKILL_NAME = {"type": "string",
               "description": "Lowercase name with hyphens, named by the kind of task, e.g. 'weekly-invoice-email'."}

SKILL_TOOLS: list[dict] = [
    {
        "name": "use_skill",
        "description": ("Load a skill (a saved procedure) by name and follow it. Do this before a task "
                        "whenever a listed skill matches or is partly relevant."),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"name": _SKILL_NAME},
            "required": ["name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "save_skill",
        "description": (
            "Create a skill, or rewrite one completely, after working out a multi-step task that will "
            "come up again, or when the user says to do something a certain way every time. The body is "
            "markdown: when to use it, numbered steps with the tools and apps that work, the user's "
            "preferences for the result, and pitfalls (each a rule plus a short reason). For a small "
            "fix to an existing skill use improve_skill instead."),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "name": _SKILL_NAME,
                "description": {"type": "string",
                                "description": "One line: 'Use when <trigger>. <what it does>.' Under 200 chars."},
                "body": {"type": "string", "description": "The procedure in markdown, without front matter."},
            },
            "required": ["name", "description", "body"],
            "additionalProperties": False,
        },
    },
    {
        "name": "improve_skill",
        "description": (
            "Fix part of an existing skill: replace old_text (which must appear exactly once in the "
            "skill) with new_text. Use right away when a skill you followed was wrong, missed a step, "
            "or the user corrected how the task should be done. Load the skill with use_skill first."),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "name": _SKILL_NAME,
                "old_text": {"type": "string", "description": "Exact text to change, copied from the skill."},
                "new_text": {"type": "string", "description": "Replacement text (empty string deletes it)."},
            },
            "required": ["name", "old_text", "new_text"],
            "additionalProperties": False,
        },
    },
]


def _clip(text: str, n: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 3] + "..."


def _when(ts: str) -> str:
    """A stored timestamp as people say it: "Monday 2 November 2026, 19:40"."""
    try:
        d = datetime.fromisoformat(ts)
    except (TypeError, ValueError):
        return (ts or "")[:16].replace("T", " ")
    return f"{d:%A} {d.day} {d:%B %Y, %H:%M}"


def _format_hits(hits: list[dict]) -> str:
    lines = []
    for h in hits:
        title = h.get("session_title") or "untitled conversation"
        who = "summary" if h["role"] == "summary" else (user_profile.fill("{User}") if h["role"] == "user" else h["role"])
        lines.append(f"- [session {h['session_id']}, {_when(h['ts'])}, {title}] "
                     f"{who}: {_clip(h['snippet'], 300)}")
    return "\n".join(lines)


def _read_session(store, sid: int, max_chars: int = 12000, around: int = 0) -> str:
    """A whole conversation, every part of it when compaction split it, so either part's id reads
    the same thing. With around (a message id): only the messages around that one."""
    window = store.messages_around(around) if around and hasattr(store, "messages_around") else None
    if around and not window:
        return f"No message with id {around}."
    if window:
        sid = window[0]["session_id"]
    sess = store.get_session(sid) if hasattr(store, "get_session") else None
    if not sess:
        return f"No conversation with id {sid}."
    ids = store.lineage(sid) if hasattr(store, "lineage") else [sid]
    parts = [store.get_session(i) or {} for i in ids] if len(ids) > 1 else [sess]
    first = parts[0] or sess
    head = (f"Conversation {sid}: {sess.get('title') or 'untitled'} "
            f"(started {_when(first.get('started_at') or sess['started_at'])})")
    if len(ids) > 1:
        head += (f"\nOne conversation in {len(ids)} parts (sessions {', '.join(map(str, ids))}), "
                 "split when it grew long; read as one.")
    summaries = [p["summary"] for p in parts if p.get("summary")]
    if summaries:
        head += "\nSummary: " + " ".join(summaries)
    if window:
        head += f"\nMessages around [{around}]:"
    lines = []
    for m in window or (store.lineage_messages(sid) if hasattr(store, "lineage_messages")
                        else store.session_messages(sid)):
        if m["role"] == "tool":
            continue
        who = user_profile.fill("{User}") if m["role"] == "user" else ("Nova" if m["role"] == "nova" else "event")
        lines.append(f"[{m['id']}] {who}: {_clip(m['text'], 1200)}")
    body = "\n".join(lines)
    if len(body) > max_chars:  # keep the start and the end, where decisions usually are
        body = body[: max_chars // 3] + "\n... (middle omitted) ...\n" + body[-(max_chars * 2 // 3):]
    return head + "\n" + body


def _recent(store, limit: int, skip: int | None) -> list[dict]:
    """The newest conversations, newest first, without the one going on now (skip, its whole chain)."""
    here = store.lineage_root(skip) if skip else None
    return [x for x in store.recent_sessions(limit + 8 if skip else limit)
            if here is None or store.lineage_root(x["id"]) != here][:limit]


def _day(ts: str) -> str:
    """A stored timestamp as a short day: "Mon 2 Nov 2026"."""
    try:
        d = datetime.fromisoformat(ts)
    except (TypeError, ValueError):
        return (ts or "")[:10]
    return f"{d:%a} {d.day} {d:%b %Y}"


def lately_block(store, skip: int | None, n: int = 3, limit: int = 1600) -> str:
    """The last few conversations with the person, each with its day, title and summary, oldest first: what a friend
    has in mind of lately. skip: the conversation going on now. limit: the most characters it may take; older ones go
    first."""
    try:
        rows = [s for s in _recent(store, n + 8, skip)
                if (s.get("summary") or "").strip() and s.get("source", "voice") in store_mod.INTERACTIVE_SOURCES][:n]
    except Exception:
        return ""
    lines = [f"- {_day(s['started_at'])}: {_clip(s.get('title') or 'untitled', 80)}. {_clip(s['summary'], 400)}"
             for s in reversed(rows) if not threat_reason(f"{s.get('title')} {s.get('summary')}")]
    head = user_profile.fill("Lately: your last conversations with {user}\n")
    while lines and len(head) + sum(len(x) + 1 for x in lines) > limit:
        lines.pop(0)
    return head + "\n".join(lines) if lines else ""


def run_memory_tool(name: str, inp: dict, memory: Memory, skills, store, current: int | None = None) -> str | list:
    """Executes one of MEMORY_TOOLS or SKILL_TOOLS and returns the tool result text. current: the conversation going
    on now, left out of searches across conversations (its own words would only find themselves)."""
    inp = inp or {}
    try:
        if name == "remember":
            return remember_tool(memory, inp, current)
        if name == "forget":
            return forget_tool(memory, inp, current)
        if name == "recall":
            return recall_tool(memory, store, inp, current)
        if name == "use_skill":
            return skills.load(inp.get("name", ""))
        if name == "save_skill":
            return skills.save(inp.get("name", ""), inp.get("description", ""), inp.get("body", ""))
        if name == "improve_skill":
            return skills.patch(inp.get("name", ""), inp.get("old_text", ""), inp.get("new_text", ""))
    except Exception as e:  # a tool result, never a crash in the voice loop
        return f"That did not work: {type(e).__name__}: {e}"
    return f"Unknown tool '{name}'."


def forget_tool(memory: Memory, inp: dict, session: int | None = None) -> str:
    """The forget tool: items by id or by a part of their text, and the words that pick it out in past talk."""
    ids, why = [], []
    for part in [str(x).strip() for x in inp.get("items") or [] if str(x).strip()]:
        num = part.strip("[]# ")
        if num.isdigit() and memory.item(int(num)):
            ids.append(int(num))
            continue
        it, reason = memory.find_current(part)
        named = memory.holding([part.split(",")[0]]) if not it and len(part.split(",")[0].split()) <= 3 else []
        if it:
            ids.append(it["id"])
        elif named and any(_norm(part.split(",")[0]) == _norm(e["name"]) for e in memory.entities()):
            ids += named                       # a person, place or thing by name, as the people list shows it
        else:
            why.append(reason.replace("Nothing changed: ", "").split("\n")[0])
    words = [str(w) for w in inp.get("words") or [] if str(w).strip()][:8]
    if not ids and not words:
        return "Nothing forgotten: " + ("; ".join(why) if why else "say what to forget.") + " Use recall to find it."
    n = memory.forget(ids, "said", words=words, sessions=[session] if session else [])
    return (f"Forgotten: {n} thing{'s' if n != 1 else ''} you knew" + (", and the lines of past talk holding "
            + ", ".join(words) if words else "") + ". Confirm in a few words."
            + (f" Not found: {'; '.join(why)}." if why else ""))


def remember_tool(memory: Memory, inp: dict, session: int | None = None) -> str:
    """The remember tool: a new item (pinned, since the person asked), or a change, correction or refinement of the one
    current item whose text contains `replaces`."""
    text, rel = strip_date_mark(inp.get("text") or ""), inp.get("relation") or "add"
    about = [{"type": "self"}] + [{"name": a.get("name"), "type": a.get("type")} for a in inp.get("about") or []
                                  if (a.get("name") or "").strip()]
    fields = {"kind": inp.get("kind") or "fact", "about": about, "importance": int(inp.get("importance") or 3),
              "happens_at": inp.get("happens_at") or "", "ends_at": inp.get("ends_at") or "", "session": session}
    try:
        if (inp.get("replaces") or "").strip() and rel != "add":
            old, why = memory.find_current(inp["replaces"])
            if old is None:
                return why
            memory.relate(old["id"], rel, text, source="said", **fields)
            return f"Updated. It was: \"{old['text']}\"."
        kind = fields.pop("kind")
        memory.remember(text, kind=kind, pinned=True, source="said", **fields)
        return "Saved."
    except ValueError as e:
        return str(e)


def recall_tool(memory: Memory, store, inp: dict, current: int | None = None) -> str:
    """The recall tool: what is known first, then lines from past conversations, or one conversation read."""
    queries = [str(q).strip() for q in inp.get("queries") or [] if str(q).strip()][:5]
    sid = int(inp.get("session_id") or 0)
    if around := int(inp.get("around_message_id") or 0):
        return _read_session(store, sid, around=around)
    if sid and not queries:
        return _read_session(store, sid)
    about, lo, hi = (inp.get("about") or "").strip(), inp.get("from_date") or "", inp.get("to_date") or ""
    if not (queries or about or lo or hi):
        recent = _recent(store, 8, current)
        if not recent:
            return "No past conversations yet."
        return "Recent conversations:\n" + "\n".join(
            f"- [session {s['id']}, {_when(s['started_at'])}] "
            f"{s.get('title') or 'untitled'}: {_clip(s.get('summary') or '', 200)}" for s in recent)
    parts = []
    items = memory.search_items(queries, about, lo, hi, bool(inp.get("include_past")))
    if items:
        parts.append("What you know:\n" + memory.render_recalled(items))
    seen = 0
    for q in (queries or [about])[:3] if not items or sid else []:      # talk lines only where no item answers
        if q and (found := history_matches(store, q, sid, skip=None if sid else current, read_first=not sid and not seen)):
            parts.append(found)
            seen += 1
    return "\n\n".join(parts) or ("Nothing you know or said before matches "
                                  + ", ".join(f"'{q}'" for q in queries or [about or f"{lo} to {hi}"]) + ".")


def recall_context(memory: Memory, store, text: str, look: list[str] | tuple = (), past: bool = False,
                   skip: int | None = None, first: bool = False) -> str:
    """The recall pack for one request (no model call): what is known that bears on these words, and when nothing
    known matches (or the local model says they refer to something from before) the best lines from past conversations.
    On the first request of a conversation (first) also what a friend would ask about or wish them well for now. ""
    when nothing bears on them. skip: the conversation going on now."""
    try:
        # what bears on the request comes with it even when the active block shows it too: in a long life the block
        # is large, and the few lines that matter are named again where the model is looking
        items, matched = memory.pack(text, look)
        lines = []
        day = today()
        if first:
            ask = memory.follow_ups(day)[:1]
            soon = [i for i in memory.current() if i["kind"] == "event" and i["happens_at"]
                    and day <= i["happens_at"][:10] <= _plus_days(day, 1)][:1]
            for i in ask:
                lines.append(user_profile.fill("[If {user} came to talk: ask how this went] ") + render_item(i, day))
            for i in soon:
                lines.append(user_profile.fill("[If {user} came to talk: wish them well for this] ") + render_item(i, day))
        if items:
            lines.append(memory.render_recalled(items))
        # it touches what they asked to forget, and nothing known holds those words: never "you never told me"
        gone = memory.forgotten_words(text)
        if gone and not any(Memory.holding_text(gone, i["text"]) for i in matched):
            lines.append(user_profile.fill(LET_GO))
        if order := in_order(matched, day):
            lines.append(order)
        if past or not (matched or lines):
            words = list(look) or _rare_words(store, Memory._words(text))
            query = " OR ".join(f'"{w}"' for w in words)
            hits = store.search(query, limit=8, skip=skip) if words else []
            # a line that shares one word with a request of several is chance, not the talk that is meant; and only
            # what the person said, never Nova's own replies
            need = min(2, len(words))
            hits = [h for h in hits if h.get("role") == "user" and len(
                {m.lower() for m in re.findall(r"\[([^\[\]]*)\]", h.get("snippet") or "")}) >= need][:2]
            for h in hits:
                said = re.sub(r"\[([^\[\]]*)\]", r"\1", h["snippet"])        # without the match marks
                lines.append(f"- {_day(h['ts'])}, " + user_profile.fill("{User} said: ") + _clip(said, 240))
        if not lines:
            return NOTHING_MORE
        return ("[Things you know that may bear on this. Answer from what holds now, say it as a friend would, not "
                "as a list, and leave the rest.]\n" + "\n".join(lines))
    except Exception as e:                       # it never stands in the way of the request
        log(f"  (no recall pack: {type(e).__name__})")
        return ""


NOTHING_MORE = "[Looked up for this request: nothing more you know bears on it.]"
LET_GO = ("[Something {user} asked you to forget had to do with this. Do not guess at it and do not say they never "
          "told you: tell them in a few words, speaking to them, that they asked you to let that go.]")


def _stems(text: str) -> list[str]:
    """The words of text as the search index reads them (its own tokenizer, so every form of a word is one term)."""
    import sqlite3
    con = sqlite3.connect(":memory:")
    try:
        con.execute("CREATE VIRTUAL TABLE t USING fts5(x, tokenize='porter unicode61')")
        con.execute("CREATE VIRTUAL TABLE v USING fts5vocab(t, 'instance')")
        con.execute("INSERT INTO t(x) VALUES (?)", (text,))
        return [r[0] for r in con.execute("SELECT term FROM v ORDER BY offset")]
    finally:
        con.close()


def _marks(words) -> set[str]:
    """One-way marks of the words in words (any case, any form of a word), so what was forgotten is never kept as
    text."""
    raw = " ".join(t for w in words or [] for t in re.findall(r"\w+", str(w).lower()) if len(t) >= 3 and not t.isdigit())
    return {hashlib.sha256(("nova-forgotten:" + t).encode()).hexdigest()[:24] for t in _stems(raw)} if raw else set()


def _rare_words(store, words: list[str]) -> list[str]:
    """The words that say which earlier talk is meant: found in at most a tenth of all messages (and at least 3).
    Each count stops at that cut, so it stays fast however long the history is."""
    try:
        n = store._one("SELECT MAX(rowid) AS n FROM messages_fts")["n"] or 0
        cut = max(3, n // 10)
        return [w for w in words if store._one(
            "SELECT COUNT(*) AS c FROM (SELECT rowid FROM messages_fts WHERE messages_fts MATCH ? LIMIT ?)",
            (f'"{w}"', cut + 1))["c"] <= cut]
    except Exception:
        return []


def history_matches(store, query: str, session_id: int = 0, skip: int | None = None, read_first: bool = False) -> str:
    """Lines of past conversations matching query, as the recall tool shows them, or "" when nothing matches. skip: a conversation (its whole chain) left out,
    the one going on now, whose own words would match themselves. read_first: the messages around the best match follow,
    as around_message_id reads them, since a match is one line and what came of it is in the next ones."""
    hits = store.search(query, limit=8, session_id=session_id or None, skip=skip or None)
    if not hits:
        return ""
    for h in hits:  # ids for around_message_id, and how many more matches the conversation holds
        h["session_title"] = ((h.get("session_title") or "untitled conversation")
                              + (f", message {h['message_id']}" if h.get("message_id") else "")
                              + (f", {h['matches']} matches" if (h.get("matches") or 1) > 1 else ""))
    found = (f"Past conversation matches for '{query}' (open one with session_id to read it, or "
             "around_message_id to read around one message):\n" + _format_hits(hits))
    if read_first and hits[0].get("message_id"):
        found += "\n\n" + _read_session(store, 0, around=hits[0]["message_id"])
    return found


MEMORY_TOOL_NAMES = {t["name"] for t in MEMORY_TOOLS} | {t["name"] for t in SKILL_TOOLS}
