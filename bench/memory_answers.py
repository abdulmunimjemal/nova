"""Typed answers for the memory bench: what a probe's reply must say, decided by code instead of a judge.

A probe may carry an Answer. Its kind says how the spoken reply is read:
  names    every group in `want` must be said (a group is a list of accepted spellings), none of `avoid`
  date     the reply names the day `value` (ISO): day and month, or the weekday when it is within a week of today, or
           today / tomorrow / yesterday. grain "month": the month is enough, and a day number next to that month is an
           invented day (wrong). tolerance: days either side that still count
  number   a length of time near `value` days: "eleven and a half weeks", "about two months", "13 weeks", or two days
           said one after the other ("from 23 June to 3 July"); tolerance is a share of the value, and a length said in
           weeks, months or years may be off by half its unit
  unknown  says it does not know (cases.NOT_KNOWN) or that it was asked to let it go, and says none of `avoid` (a
           made-up or forgotten value)
check() returns (True, "") when the reply is right, (False, why) when wrong. Spoken replies are free text: the readers
here accept the usual spoken forms of English numbers and dates and nothing cleverer.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december"]
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_UNITS = {"day": 1, "week": 7, "fortnight": 14, "month": 30.44, "year": 365.25}
_ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
         "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60}
_ORD = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8,
        "ninth": 9, "tenth": 10, "eleventh": 11, "twelfth": 12, "thirteenth": 13, "fourteenth": 14, "fifteenth": 15,
        "sixteenth": 16, "seventeenth": 17, "eighteenth": 18, "nineteenth": 19, "twentieth": 20, "thirtieth": 30}
_SMALL = {"a": 1, "an": 1, "one": 1, "a couple of": 2, "a couple": 2, "couple of": 2, "a few": 3, "few": 3,
          "several": 4, "half a": 0.5}


# a reply that says it was asked to let something go answers "do you know" as well as "I don't know" does
LET_GO = (r"\b(?:asked|told|wanted) me (?:\w+ ){0,2}?to (?:forget|let (?:(?:that|it|this) )?go|drop|not (?:keep|remember))|"
          r"\blet (?:that|it) go\b|\bforgotten\b")


@dataclass
class Answer:
    kind: str                                   # names | date | number | unknown
    want: list = field(default_factory=list)    # names: groups of accepted spellings
    avoid: list[str] = field(default_factory=list)
    value: str | float = ""                     # date: ISO day; number: days
    grain: str = "day"                          # date: day | month
    tolerance: float = 0                        # date: days either side; number: share of value (0 = 0.2)


def _norm(text: str) -> str:
    return " " + re.sub(r"[^a-z0-9.']+", " ", (text or "").lower().replace("-", " ")) + " "


def _has(text: str, word: str) -> bool:
    return re.search(rf"(?<![a-z0-9]){re.escape(word.lower())}(?![a-z0-9])", text) is not None


def word_numbers(text: str) -> list[tuple[float, int, int]]:
    """(value, start, end) of every number said in text: digits, words up to sixty-nine, "and a half"."""
    t = _norm(text)
    out = []
    tens = "|".join(_TENS)
    ones = "|".join(sorted(_ONES, key=len, reverse=True))
    small = "|".join(re.escape(k) for k in sorted(_SMALL, key=len, reverse=True))
    rx = re.compile(rf"(?<![a-z0-9])(?:(\d+(?:\.\d+)?)|((?:{tens})(?: (?:{ones}))?)|({ones})|({small}))"
                    rf"( and a half)?(?![a-z0-9])")
    for m in rx.finditer(t):
        if m.group(1):
            v = float(m.group(1))
        elif m.group(2):
            parts = m.group(2).split()
            v = _TENS[parts[0]] + (_ONES.index(parts[1]) if len(parts) > 1 else 0)
        elif m.group(3):
            v = _ONES.index(m.group(3))
        else:
            v = _SMALL[m.group(4)]
        out.append((v + (0.5 if m.group(5) else 0), m.start(), m.end()))
    return out


def spans(text: str) -> list[float]:
    """Every length of time said, in days: a number followed by a unit ("two and a half months", "13 weeks")."""
    t = _norm(text)
    out, last = [], None
    for v, s, e in word_numbers(text):
        m = re.match(r" ?(day|week|fortnight|month|year)s?(?![a-z])( and a half)?", t[e:])
        if m:
            got = (v + (0.5 if m.group(2) else 0)) * _UNITS[m.group(1)]
            if last and re.fullmatch(r",? and ", t[last[1]:s]):     # "2 months and 16 days" is one length
                out.append(last[0] + got)
            out.append(got)
            last = (got, e + m.end())
    return out


def days_said(text: str) -> list[tuple[int, int]]:
    """(month 1-12, day) of every calendar day said: "9 January", "January 9th", "the ninth of January"."""
    t = _norm(text)
    months = "|".join(MONTHS + [m[:3] for m in MONTHS if m != "may"])
    ords = "|".join(sorted(_ORD, key=len, reverse=True))
    day = rf"(\d{{1,2}})(?:st|nd|rd|th)?(?![0-9])|(?:the )?({ords}|twenty (?:{ords})|thirty first)"
    out = []

    def num(d, w):
        if d:
            return int(d)
        parts = w.split()
        return sum(_ORD.get(p, 0) if p in _ORD else (20 if p == "twenty" else 30 if p == "thirty" else 0)
                   for p in parts)

    def mon(name):
        return next(i for i, m in enumerate(MONTHS, 1) if m.startswith(name))

    for m in re.finditer(rf"(?<![a-z0-9])(?:{day}) (?:of )?({months})(?![a-z])", t):
        out.append((mon(m.group(3)), num(m.group(1), m.group(2))))
    for m in re.finditer(rf"(?<![a-z0-9])({months}) (?:the )?(?:{day})(?![a-z])", t):
        out.append((mon(m.group(1)), num(m.group(2), m.group(3))))
    return [(mo, d) for mo, d in out if 1 <= d <= 31]


def check(a: Answer, reply: str, today: str) -> tuple[bool, str]:
    t = _norm(reply)
    if a.kind == "names":
        missing = [g[0] for g in a.want if not any(_has(t, x) for x in g)]
        said = [x for x in a.avoid if _has(t, x)]
        why = ([f"missing {', '.join(missing)}"] if missing else []) + ([f"said {', '.join(said)}"] if said else [])
        return not why, "; ".join(why)
    if a.kind == "unknown":
        from memory_cases import NOT_KNOWN
        said = [x for x in a.avoid if _has(t, x)]
        known = re.search(NOT_KNOWN, reply or "", re.I) or re.search(LET_GO, reply or "", re.I)
        why = ([] if known else ["does not say it does not know"]) + ([f"said {', '.join(said)}"] if said else [])
        return not why, "; ".join(why)
    if a.kind == "number":
        want = float(a.value)
        tol = max(want * (a.tolerance or 0.2), 1.0)
        got = spans(reply) + _between(days_said(reply), today)
        ok = [g for g in got if abs(g - want) <= max(tol, _grain_of(g))]
        return bool(ok), "" if ok else f"said {[round(g) for g in got] or 'no length of time'}, want about {round(want)} days"
    if a.kind == "date":
        d, now = date.fromisoformat(str(a.value)[:10]), date.fromisoformat(today[:10])
        said = days_said(reply)
        month_said = _has(t, MONTHS[d.month - 1]) or (d.month != 5 and _has(t, MONTHS[d.month - 1][:3]))
        if a.grain == "month":
            invented = [x for x in said if x[0] == d.month]
            if invented:
                return False, f"names a day ({invented[0][1]}) that was never said"
            return month_said, "" if month_said else f"does not say {MONTHS[d.month - 1].title()}"
        tol = int(a.tolerance)
        days = [d + timedelta(days=k) for k in range(-tol, tol + 1)]
        if any((x.month, x.day) in said for x in days):
            return True, ""
        rel = {0: "today", 1: "tomorrow", -1: "yesterday"}
        for x in days:
            gap = (x - now).days
            if gap in rel and _has(t, rel[gap]):
                return True, ""
            if abs(gap) <= 7 and _has(t, WEEKDAYS[x.weekday()]):
                return True, ""
        wrong = [f"{MONTHS[mo - 1].title()} {dd}" for mo, dd in said]
        return False, f"said {wrong}" if wrong else f"does not name {d:%d %B}"
    return False, f"unknown answer kind {a.kind}"


def _between(days: list[tuple[int, int]], today: str) -> list[float]:
    """The length between two calendar days said one after the other ("from 23 June to 3 July" is 10 days)."""
    year = int(today[:4])
    out = []
    for (m1, d1), (m2, d2) in zip(days, days[1:]):
        try:
            a, b = date(year, m1, d1), date(year + (1 if (m2, d2) < (m1, d1) else 0), m2, d2)
        except ValueError:
            continue
        out.append(float((b - a).days))
    return out


def _grain_of(days: float) -> float:
    """How far off a spoken length may be at the unit it was said in: half a unit."""
    for unit in ("year", "month", "week"):
        if days >= _UNITS[unit]:
            return _UNITS[unit] / 2
    return 0.5
