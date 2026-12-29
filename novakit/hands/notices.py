"""What the Mac's notifications say, for a task that needs it (a one-time code that came by message or mail).

Where it reads: the banners the system shows, through Accessibility, which Nova already has. No new permission, no
database (the notification database and the messages database both need Full Disk Access, which Nova does not ask
for). A banner is on screen for a few seconds, so a short look every second or two catches what arrives; what was
caught is kept only in memory, for KEEP_S seconds, and is never written anywhere: not a log, a memory, a history or
the activity feed. The setting notifications.read turns the whole thing off (the store is then emptied).

A code is found by its shape alone, in any language: a group of 4 to 10 digits (also Arabic-Indic and other digit
systems, or two or three groups split by one space or hyphen), or a short mix of letters and digits that holds a
digit. Dates, times, amounts and decimals are not candidates. When a notification holds more than one candidate, the
model reads the text and decides: both come back, with the words around them.
"""
from __future__ import annotations

import re
import threading
import time
import unicodedata
from dataclasses import dataclass, field

from novakit.hands import ax
from novakit.safety import redact

KEEP_S = 300                  # a notification is forgotten this long after it arrived
MAX_KEPT = 30
TEXT_CAP = 400
LOOK_S = 1.5
MARKS = {"AXNotificationCenterBanner", "AXNotificationCenterAlert", "AXNotificationCenterAlertStack"}
_GROUP = re.compile(r"(?<![\w.,:/+])(?<!\d-)(?:\d{4,10}|\d{2,5}(?:[ \-]\d{2,5}){1,2})(?![\w]|[.,:/\-]\s?\d)")
_MIXED = re.compile(r"(?<![\w.,:/\-])(?=[^\W_]*\d)(?=[^\W_]*[^\W\d_])[^\W_]{4,10}(?![\w])")


def _ascii_digits(s: str) -> str:
    return "".join(str(unicodedata.digit(c)) if c.isdigit() and not c.isascii() else c for c in s)


def _beside_symbol(text: str, a: int, b: int) -> bool:
    """A number next to a currency sign or a percent sign is an amount, not a code."""
    before, after = text[max(0, a - 2):a].strip()[-1:], text[b:b + 2].strip()[:1]
    return any(c and (unicodedata.category(c) == "Sc" or c in "%‰") for c in (before, after))


def found(text: str) -> list[tuple[int, int, str]]:
    """(start, end, value) of each group in text that a notification would present as a code, in order."""
    out: list[tuple[int, int, str]] = []
    for m in _GROUP.finditer(text):
        raw = m.group(0)
        digits = _ascii_digits(re.sub(r"[ \-]", "", raw))
        if not 4 <= len(digits) <= 10 or _beside_symbol(text, m.start(), m.end()):
            continue
        if len({len(p) for p in re.split(r"[ \-]", raw)}) > 1:
            continue                      # a split code has equal parts; "2024-12-24" and "555 123 4567" are not codes
        out.append((m.start(), m.end(), digits))
    taken = [(m.start(), m.end()) for m in _GROUP.finditer(text)]
    for m in _MIXED.finditer(text):
        if any(a <= m.start() < b for a, b in taken):
            continue
        out.append((m.start(), m.end(), _ascii_digits(m.group(0))))
    return sorted(out)


def candidates(text: str) -> list[str]:
    """The groups in text that a notification would present as a code, in the order they appear (ASCII digits)."""
    seen: set[str] = set()
    return [v for _, _, v in found(text) if not (v in seen or seen.add(v))]


def mask(text: str) -> str:
    """text with every candidate code replaced by a mark: what may be shown, kept or put in a prompt."""
    out, at = [], 0
    for a, b, _ in found(text):
        if a >= at:
            out.append(text[at:a] + "[code]")
            at = b
    return "".join(out) + text[at:]


@dataclass
class Notice:
    text: str
    at: float
    codes: list[str]
    parts: list[str] = field(default_factory=list)     # the banner's own lines (who, what), until the code is masked
    new: bool = True                                   # not yet looked at by the watcher


class Notices:
    """The notifications seen lately, in memory only. `reader` returns the text of each banner showing now."""

    def __init__(self, reader=None, enabled=lambda: True, clock=time.time, limits=lambda: (MAX_KEPT, KEEP_S)):
        """limits() is (how many notices, how many seconds) the rolling list keeps; a code lasts KEEP_S either way."""
        self.reader, self.enabled, self.clock, self.limits = reader or read_banners, enabled, clock, limits
        self.lock = threading.Lock()
        self.items: list[Notice] = []
        self.task_start: float | None = None

    # ---- what arrives
    def note(self, texts: list[str]) -> None:
        now = self.clock()
        with self.lock:
            self._expire(now)
            for t in texts:
                parts = [" ".join(str(p).split()) for p in t] if isinstance(t, (list, tuple)) else None
                t = " ".join(str(t if parts is None else " ".join(parts) or "").split())[:TEXT_CAP * 2]
                if len(t) < 2 or any(i.text == t for i in self.items):
                    continue
                self.items.append(Notice(t, now, candidates(t), [p for p in parts or [] if p]))
            del self.items[:-self.limits()[0]]

    def look(self) -> None:
        """One look at the banners on screen (a job on the clockwork)."""
        if not self.enabled():
            self.clear()
            return
        try:
            self.note(self.reader())
        except Exception:
            pass                     # never a word of a notification in an error

    def clear(self) -> None:
        with self.lock:
            self.items = []

    def _expire(self, now: float) -> None:
        """Past KEEP_S a notice keeps only its masked words: its code is gone for good. Past the rolling limit it goes."""
        keep = max(KEEP_S, self.limits()[1])
        self.items = [i for i in self.items if now - i.at <= keep]
        for i in self.items:
            if i.codes and now - i.at > KEEP_S:
                i.text, i.codes, i.parts = mask(i.text), [], [mask(p) for p in i.parts]

    # ---- what the agent reads
    def context(self) -> str:
        """The rolling list for the model's context: newest last, codes masked, nothing on disk. "" when empty."""
        if not self.enabled():
            return ""
        n_max, secs = self.limits()
        now = self.clock()
        with self.lock:
            self._expire(now)
            rows = [i for i in self.items if now - i.at <= secs][-n_max:]
        return "\n".join(f"{max(0, int((now - i.at) // 60))} min ago: {redact.redact_provider_text(mask(i.text))[:200]}"
                         for i in rows)

    def fresh(self) -> list[Notice]:
        """The notices the watcher has not looked at yet; they count as looked at from now."""
        with self.lock:
            out = [i for i in self.items if i.new]
            for i in out:
                i.new = False
            return out

    def recent(self, minutes: float = 5) -> list[Notice]:
        if not self.enabled():
            self.clear()
            return []
        now = self.clock()
        with self.lock:
            self._expire(now)
            return [i for i in self.items if now - i.at <= min(minutes * 60, KEEP_S)]

    def task_began(self, at: float | None = None) -> None:
        self.task_start = self.clock() if at is None else at

    def newest_code(self) -> Notice | None:
        """The newest notice with a candidate code that arrived after the task began (None with no task)."""
        if self.task_start is None:
            return None
        for n in reversed(self.recent()):
            if n.at >= self.task_start and n.codes:
                return n
        return None

    def report(self, minutes: float = 5) -> str:
        if not self.enabled():
            return "Reading notifications is turned off (setting notifications.read)."
        got = self.recent(minutes)
        if not got:
            return "No notification arrived in the last few minutes."
        now, lines = self.clock(), []
        for n in reversed(got):
            text = redact.redact_provider_text(n.text)[:TEXT_CAP]
            code = f" | possible codes: {', '.join(n.codes)}" if n.codes else ""
            lines.append(f"{max(0, int(now - n.at))} s ago: {text}{code}")
        return "\n".join(lines)

    def offer(self) -> str:
        """For a one-time-code field: the newest candidate that arrived after the task began, else ""."""
        n = self.newest_code()
        if n is None:
            return ""
        age = max(0, int(self.clock() - n.at))
        return (f"A notification arrived {age} s ago with possible code {' or '.join(n.codes)}. If it is the code "
                "this field wants, type it; read recent_notifications first when unsure which group it is.")


# ---- the real reader: banners of the system's notification process, through Accessibility
def _notification_pid() -> int | None:
    import AppKit
    for a in AppKit.NSWorkspace.sharedWorkspace().runningApplications():
        if str(a.bundleIdentifier() or "") == "com.apple.notificationcenterui":
            return int(a.processIdentifier())
    return None


def _texts(el, limit: int = 120) -> list[str]:
    out, stack, seen = [], [el], 0
    while stack and seen < limit:
        n = stack.pop()
        seen += 1
        d = ax.attrs(n)
        role, subrole = ax.as_text(d.get("AXRole")), ax.as_text(d.get("AXSubrole"))
        if ax.is_secure(role, subrole):
            continue
        if role == "AXStaticText":
            v = ax.as_text(ax.attr(n, "AXValue"))
            if v:
                out.append(v)
        stack.extend(reversed(ax.children(n, d)))
    return out


def read_banners() -> list[str]:
    """One text per banner or alert showing now (a window with none marked counts as one); [] when nothing shows."""
    pid = _notification_pid()
    if not pid or not ax.trusted():
        return []
    texts = []
    for w in ax.children(ax.app_element(pid)):
        banners, stack = [], [w]
        while stack and len(banners) < 10:
            n = stack.pop()
            d = ax.attrs(n)
            if ax.as_text(d.get("AXSubrole")) in MARKS:
                banners.append(n)
            else:
                stack.extend(ax.children(n, d))
        for b in banners or [w]:
            t = _texts(b)
            if t:
                texts.append(t)
    return texts


NOTICES = Notices()


def start(clock, enabled, limits=None) -> Notices:
    """Look every second or two on the clockwork's own thread: another process's windows may stall."""
    NOTICES.enabled = enabled
    if limits:
        NOTICES.limits = limits
    NOTICES.job = clock.every("notices", LOOK_S, NOTICES.look, slow=True)
    return NOTICES
