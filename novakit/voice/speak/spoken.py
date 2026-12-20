"""Numbers as words before the voice model reads them: voice models misread digits ("8:15 pm" came out as
"A Win Fee" and "14" as "Fort" in the 18 Dec bench). Times, money, percentages, degrees, ordinals, years,
decimals and plain numbers; long digit runs (phone numbers, codes) are read digit by digit."""
from __future__ import annotations

import re

ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
        "seventeen eighteen nineteen").split()
TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
BIG = ((10 ** 12, "trillion"), (10 ** 9, "billion"), (10 ** 6, "million"), (1000, "thousand"))
ORD = {"one": "first", "two": "second", "three": "third", "five": "fifth", "eight": "eighth", "nine": "ninth",
       "twelve": "twelfth"}
DIGIT = dict(zip("0123456789", "oh one two three four five six seven eight nine".split()))
CURRENCY = {"$": ("dollar", "dollars", "cent", "cents"), "€": ("euro", "euros", "cent", "cents"),
            "£": ("pound", "pounds", "penny", "pence")}


def words(n: int) -> str:
    """An integer in words: 1234 -> one thousand two hundred thirty-four."""
    if n < 0:
        return "minus " + words(-n)
    if n < 20:
        return ONES[n]
    if n < 100:
        return TENS[n // 10] + ("-" + ONES[n % 10] if n % 10 else "")
    if n < 1000:
        return ONES[n // 100] + " hundred" + (" " + words(n % 100) if n % 100 else "")
    for size, name in BIG:
        if n >= size:
            return words(n // size) + " " + name + (" " + words(n % size) if n % size else "")
    return str(n)


def ordinal(n: int) -> str:
    w = words(n)
    head, _, last = w.rpartition(" ") if " " in w else ("", "", w)
    pre, dash, tail = last.rpartition("-")
    if tail in ORD:
        tail = ORD[tail]
    elif tail.endswith("y"):
        tail = tail[:-1] + "ieth"
    else:
        tail += "th"
    return (head + " " if head else "") + pre + dash + tail


def year(n: int) -> str:
    """2026 -> twenty twenty-six, 1905 -> nineteen oh five, 2000 -> two thousand, 2008 -> two thousand eight."""
    hi, lo = divmod(n, 100)
    if lo == 0:
        return words(n) if n % 1000 == 0 else words(hi) + " hundred"
    if 2000 <= n < 2010:
        return words(n)
    return words(hi) + " " + ("oh " + ONES[lo] if lo < 10 else words(lo))


def _time(m: re.Match) -> str:
    h, mins, ampm = int(m.group(1)), int(m.group(2)), (m.group(3) or "").lower().replace(".", "")
    out = words(h) + (" o'clock" if mins == 0 and not ampm else "" if mins == 0 else
                      " oh " + ONES[mins] if mins < 10 else " " + words(mins))
    end = "." if (m.group(3) or "").endswith(".") else ""     # "8:15 pm." keeps the sentence's full stop
    return out + (" " + " ".join(ampm) if ampm else "") + end


def _money(m: re.Match) -> str:
    one, many, cent, cents = CURRENCY[m.group(1)]
    whole = int(m.group(2).replace(",", ""))
    suffix = {"k": " thousand", "m": " million", "b": " billion", "bn": " billion"}.get((m.group(4) or "").lower(), "")
    if suffix:
        return words(whole) + suffix + " " + many
    out = words(whole) + " " + (one if whole == 1 else many)
    frac = m.group(3)
    if frac and int(frac):
        c = int(frac.ljust(2, "0")[:2])
        out += " " + words(c) + " " + (cent if c == 1 else cents)
    return out


def _decimal(m: re.Match) -> str:
    whole, frac = m.group(1).replace(",", ""), m.group(2)
    return words(int(whole)) + " point " + " ".join(ONES[int(d)] for d in frac)


def _number(m: re.Match) -> str:
    raw = m.group(0)
    digits = raw.replace(",", "")
    if len(digits) > 1 and digits.startswith("0") or len(digits) > 12:
        return " ".join(DIGIT[d] if d != "0" else "zero" for d in digits)
    n = int(digits)
    if "," not in raw and len(digits) == 4 and 1100 <= n <= 2099:
        return year(n)
    return words(n)


_TIME = re.compile(r"\b(\d{1,2}):(\d{2})(?:\s*([ap]\.?m\.?))?(?![\d:])", re.I)
_HOUR_AMPM = re.compile(r"\b(\d{1,2})\s*([ap])\.?m\.?(?=\W|$)", re.I)
_MONEY = re.compile(r"([$€£])\s?(\d[\d,]*)(?:\.(\d{1,2}))?(?:\s?(k|m|bn|b)\b)?", re.I)
_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s?%")
_DEGREES = re.compile(r"(-?\d+(?:\.\d+)?)\s?°\s?([CF])?\b")
_ORDINAL = re.compile(r"\b(\d+)(st|nd|rd|th)\b", re.I)
_PHONE = re.compile(r"(?<![\w.])\+?\d[\d\s().-]{6,}\d(?!\w)(?!\.\d)")
_DECIMAL = re.compile(r"\b(\d[\d,]*)\.(\d+)\b")
_NUMBER = re.compile(r"\b\d{1,3}(?:,\d{3})+\b|\b\d+\b")
_NEG = re.compile(r"(?<![\w-])-(?=\d)")


def _phone(m: re.Match) -> str:
    digits = re.sub(r"\D", "", m.group(0))
    if len(digits) < 7 or re.fullmatch(r"\d{1,3}(,\d{3})+", m.group(0).strip()):
        return m.group(0)
    return ("plus " if m.group(0).lstrip().startswith("+") else "") + " ".join(
        DIGIT[d] if d != "0" else "zero" for d in digits)


def say_numbers(text: str) -> str:
    """Every number in the text as words, for the voice model. Text without digits comes back unchanged."""
    s = str(text or "")
    if not re.search(r"\d", s):
        return s
    s = _TIME.sub(_time, s)
    s = _HOUR_AMPM.sub(lambda m: words(int(m.group(1))) + " " + m.group(2).lower() + " m" +
                       ("." if m.group(0).endswith(".") else ""), s)
    s = _MONEY.sub(_money, s)
    s = _DEGREES.sub(lambda m: _num_words(m.group(1)) + " degrees" +
                     ({"C": " Celsius", "F": " Fahrenheit"}.get((m.group(2) or "").upper(), "")), s)
    s = _PERCENT.sub(lambda m: _num_words(m.group(1)) + " percent", s)
    s = _ORDINAL.sub(lambda m: ordinal(int(m.group(1))), s)
    s = _PHONE.sub(_phone, s)
    s = _NEG.sub("minus ", s)
    s = _DECIMAL.sub(_decimal, s)
    return _NUMBER.sub(_number, s)


def _num_words(x: str) -> str:
    neg = x.startswith("-")
    x = x.lstrip("-")
    w = _DECIMAL.sub(_decimal, x) if "." in x else words(int(x))
    return ("minus " if neg else "") + w


_PAUSE = re.compile(r"<p:\d+>")
_PAUSE_SPLIT = re.compile(r"(<p:\d+>)")


def clean_for_speech(s: str) -> str:
    """A written sentence as the voice should read it: no markdown or links, numbers as words. Pause tags like
    <p:500> stay (the voice turns them into silence)."""
    s = re.sub(r"<p:(\d+)\s*(?=\s|$)", r"<p:\1>", s)        # repair an unclosed pause tag
    s = re.sub(r"(?<!<p:\d{3})>", "", s)                    # drop stray '>' but keep <p:500>
    s = re.sub(r"[*_#`~|]", "", s)
    s = re.sub(r"https?://\S+", "a link", s)
    s = "".join(part if _PAUSE.fullmatch(part) else say_numbers(part) for part in _PAUSE_SPLIT.split(s))
    return re.sub(r"\s+", " ", s).strip()
