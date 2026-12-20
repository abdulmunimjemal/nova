"""Drawing on the user's screen: shapes, ink, notes, pointing and the written answer card.

A port of Freefall's src/freefall/draw.py (the line grammar, limits, anti-spoofing and the budget) and the
client half of DrawOverlay.swift (element and window following, password fields, user events), adapted to
Nova: the model calls the `draw` tool with lines, coordinates are pixels of the last `look` screenshot
(like click_xy), and element ids are the ones from `see` (e12, w7), written #e12 or e12.

    box X Y W H ["label"]        box #ID ["label"]           (highlight = box)
    circle X Y R ["label"]       circle #ID ["label"]
    ellipse X Y W H ["label"]    ellipse #ID ["label"]
    line X1 Y1 X2 Y2             arrow X1 Y1 X2 Y2 ["label"]  arrow #ID ["label"]
    stroke X1 Y1 X2 Y2 ...       (a smoothed freehand path, 2-48 points)
    step K X Y ["label"]         step K #ID ["label"]         (numbered badge 1-99)
    label X Y "text"             label #ID "text"             (a short tag)
    card X Y "text"              card #ID "text"              (a glass note, \\n for lines)
    text X Y "text"              (plain text with a halo)
    pen X Y DX DY [DX DY ...]    marker X Y DX DY [...]       (ink drawn at a pace, relative moves)
    point X Y ["label"]          point #ID ["label"]          (the companion flies there; X Y snaps to the
                                                               smallest element under it)
    erase @id | erase X Y W H    clear
    answer "markdown"            answer #ID "..." | answer X Y "..."   (the written answer card)

Options after the geometry and text, in any order: @id (or id=name), color=red or color=#RRGGBB[AA] (a bare
colour name works too), keep, icon=star.fill (labels, cards, steps, answers), width=N (1-24), speed=N|slow|
normal|fast (ink), straight (arrows).

Nothing here posts input except Drawer.in_app (drawing inside an app with the mouse), which only builds act
steps and hands them to the act callable: the hands run them through the same safety checks as any step.
"""
from __future__ import annotations

import math
import re
import threading
import time
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from novakit.settings import drawing as drawing_settings
from novakit.ui.overlay import drawkit as K
from novakit.hands import actgrammar
from novakit.hands import apps
from novakit.hands import ax
from novakit.hands import axread
from novakit.hands import guide

# ------------------------------------------------------------------ grammar (Freefall draw.py)
SHAPES = ("box", "highlight", "circle", "ellipse", "line", "arrow", "stroke", "step", "label", "card", "text",
          "pen", "marker", "erase", "answer")
DRAW_VERBS = set(SHAPES) | {"clear"}
SHOW_VERBS = DRAW_VERBS | {"point"}
DRAW_ALIASES = {"rect": "box", "rectangle": "box", "oval": "ellipse", "polyline": "stroke", "highlighter": "marker",
                "badge": "step", "eraser": "erase", "callout": "card", "point_at": "point", "pointer": "point"}
ELEMENT_SHAPES = {"box", "highlight", "circle", "ellipse", "arrow", "step", "label", "card", "answer", "point"}

MAX_LABEL = 120
MAX_TEXT = 120
MAX_CARD = 600
MAX_ANSWER = 4000
MAX_STROKE_POINTS = 48
MAX_INK_MOVES = 64
MAX_STEP = 99
MAX_WIDTH = 24
SPEED_PRESETS = {"slow": 300, "normal": 700, "fast": 1600}
MIN_SPEED, MAX_SPEED = 50, 4000
COLORS = tuple(K.COLORS)
REFUSED_ICONS = K.REFUSED_ICONS
MIN_ALPHA = K.MIN_ALPHA
GUIDE_MARKS = 6              # Guide: the written answer, then at most 6 marks
POINT_HOLD = 6.0             # BuddyModel.guideInkSeconds: a point stays this long
MAX_TYPE_CHARS = 2000        # what Insert may type (commands.MAX_TYPE_CHARS)
# Drawing in an app with the mouse (commands.MAX_STROKES_PER_TURN, MAX_STROKE_POINTS for drags)
MAX_APP_STROKES = 6
MAX_APP_POINTS = 40

_ID = re.compile(r"[A-Za-z0-9_-]{1,24}")
_HEX = re.compile(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{8})")
_ICON = re.compile(r"[a-z0-9.]{1,48}")
_ASKS_SECRET = K.ASKS_SECRET
_NUM = re.compile(r"-?\d+(?:\.\d+)?")
_ELEM = re.compile(r"#?([ew]\d{1,6})")
_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|[^\s,"\']+')
_SEP = re.compile(r"[\s,]*")
_SMART = str.maketrans({"\u201c": '"', "\u201d": '"', "\u2018": "'", "\u2019": "'"})
_PREFIX = re.compile(r"^\s*(?:[-*\u2022]\s+|\d{1,3}[.)]\s+)")
_NUM_COUNT = {"box": 4, "highlight": 4, "ellipse": 4, "circle": 3, "line": 4, "arrow": 4, "label": 2, "card": 2,
              "text": 2}
_NEEDS = {
    "box": "box needs X Y W H or #ID",
    "highlight": "highlight needs X Y W H or #ID",
    "ellipse": "ellipse needs X Y W H or #ID",
    "circle": "circle needs X Y R",
    "line": "line needs X1 Y1 X2 Y2",
    "arrow": "arrow needs X1 Y1 X2 Y2",
    "label": 'label needs X Y "text" or #ID "text"',
    "card": 'card needs X Y "text" or #ID "text"',
    "text": 'text needs X Y "text"',
    "stroke": "stroke needs 2-48 points: X1 Y1 X2 Y2 ...",
    "pen": "pen needs X Y then moves DX DY",
    "marker": "marker needs X Y then moves DX DY",
    "step": "step needs K X Y or K #ID",
    "erase": "erase needs @id or X Y W H",
    "answer": 'answer needs "text" (answer "...", answer #ID "...", answer X Y "...")',
    "point": 'point needs X Y ["label"] or #ID ["label"]',
}
LABELED = {"box", "highlight", "circle", "ellipse", "arrow", "step", "point"}
NEEDS_TEXT = {"label", "card", "text", "answer"}
WIDTHS = {"line", "arrow", "stroke", "pen", "marker", "box", "highlight", "circle", "ellipse"}
ICONS = {"label", "card", "step", "answer"}
PACED = {"stroke", "pen", "marker"}


@dataclass
class Bad:
    reason: str


@dataclass
class Cmd:
    verb: str
    args: dict
    raw: str


asks_for_secret = K.asks_for_secret
strip_links = K.strip_links


def insert_text(text: str) -> str:
    """What Insert types: one line, Unicode control and format characters (bidi overrides, zero-width marks,
    escapes) removed, whitespace collapsed (Freefall session.insert_text)."""
    words = str(text or "").split()
    clean = ("".join(ch for ch in w if unicodedata.category(ch) not in ("Cc", "Cf")) for w in words)
    return " ".join(w for w in clean if w)


def quote(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def tokens(rest: str):
    out: list[str] = []
    i = 0
    while True:
        i = _SEP.match(rest, i).end()
        if i >= len(rest):
            return out
        m = _TOKEN.match(rest, i)
        if not m:
            return Bad("unterminated quoted string")
        out.append(m.group(0))
        i = m.end()


def _quoted(t: str) -> bool:
    return len(t) >= 2 and t[0] in "\"'" and t[-1] == t[0]


def _number(t: str):
    if not _NUM.fullmatch(t):
        return None
    v = float(t)
    if not -(2 ** 31) <= v <= 2 ** 31 - 1:
        return None
    return round(v)


def _elem(t: str):
    m = _ELEM.fullmatch(t)
    return m.group(1) if m else None


def _text(raw: str, verb: str):
    text = actgrammar.unquote(raw)
    if verb in ("card", "answer"):
        limit = MAX_CARD if verb == "card" else MAX_ANSWER
        text = text.strip()
        if not text:
            return Bad(f"{verb} needs text")
        if len(text) > limit:
            return Bad(f"{verb} text longer than {limit} chars")
        if any(not (c.isprintable() or c in "\n\t") for c in text):
            return Bad(f"{verb} text has control characters")
        text = strip_links(text)
    else:
        text = " ".join(text.split())
        limit = MAX_TEXT if verb == "text" else MAX_LABEL
        if verb in NEEDS_TEXT and not text:
            return Bad(f"{verb} needs text")
        if len(text) > limit or not text.isprintable():
            return Bad(f"{verb} text must be 1-{limit} printable chars on one line")
    if asks_for_secret(text):
        return Bad(f"{verb} text asks for a password or code: Nova never asks for one on screen")
    return text


def _options(verb: str, opts: list[str]):
    out: dict[str, Any] = {}
    for o in opts:
        key, eq, value = o.partition("=")
        key = key.lower()
        if o.startswith("@") or key == "id" and eq:
            name = o[1:] if o.startswith("@") else value
            if not _ID.fullmatch(name):
                return Bad(f"bad id {o!r}: 1-24 letters, digits, - or _")
            out["id"] = name
        elif key == "keep" and not eq:
            out["keep"] = True
        elif key == "straight" and not eq and verb == "arrow":
            out["straight"] = True
        elif key in ("color", "colour") and eq or not eq and key in COLORS:
            c = value if eq else key
            if c.lower() in COLORS:
                out["color"] = c.lower()
            elif _HEX.fullmatch(c):
                if len(c) == 9 and int(c[7:], 16) < MIN_ALPHA:
                    return Bad(f"color {c!r} is nearly invisible: alpha at least {MIN_ALPHA:02x}")
                out["color"] = c.lower()
            else:
                return Bad(f"unknown color {c!r}: use a name ({', '.join(COLORS[:6])}...) or #RRGGBB")
        elif key == "icon" and eq and verb in ICONS:
            if not _ICON.fullmatch(value):
                return Bad(f"bad icon {value!r}: an SF Symbol name like star.fill")
            if value in REFUSED_ICONS:
                return Bad(f"icon {value!r} is not allowed: a drawing never wears the system's marks")
            out["icon"] = value
        elif key == "width" and eq and verb in WIDTHS:
            w = _number(value)
            if w is None or not 1 <= w <= MAX_WIDTH:
                return Bad(f"width must be 1-{MAX_WIDTH}")
            out["width"] = w
        elif key == "speed" and eq and verb in PACED:
            s = SPEED_PRESETS.get(value.lower(), _number(value))
            if s is None or not MIN_SPEED <= s <= MAX_SPEED:
                return Bad(f"speed must be slow, normal, fast or {MIN_SPEED}-{MAX_SPEED}")
            out["speed"] = s
        else:
            return Bad(f"unknown {verb} option {o!r}")
    return out


def split_verb(line: str):
    """(verb, verb as written, rest) for one line, lenient like Freefall: bullets, numbering, fences, smart
    quotes, `box(1, 2, 3, 4)`. None for an empty line."""
    s = str(line or "").translate(_SMART).strip()
    s = _PREFIX.sub("", s, count=1).strip().strip("`").strip()
    s = re.sub(r"^([A-Za-z_]+)\((.*)\)\s*;?$", r"\1 \2", s)
    if not s:
        return None
    word, _, rest = s.partition(" ")
    verb = word.lower().rstrip(":")
    verb = DRAW_ALIASES.get(verb, verb)
    return verb, word, rest.strip()


def parse(line: str, size=(None, None)):
    """One draw line. Returns a Cmd, a Bad (with the reason) or None (prose or not a drawing).

    size: (width, height) of the screenshot the pixels refer to, or (None, None) when unknown."""
    sv = split_verb(line)
    if sv is None:
        return None
    verb, verb_word, rest = sv
    if verb not in SHOW_VERBS:
        return None
    raw = f"{verb} {rest}".strip()
    prose_ok = verb_word[:1].isupper() and verb != "answer"
    w, h = size

    def bad(reason):
        return None if prose_ok else Bad(reason)

    def inside(x, y):
        return w is None or h is None or (0 <= x < w and 0 <= y < h)

    if verb == "clear":
        return Cmd("clear", {}, "clear") if not rest else None
    toks = tokens(rest)
    if isinstance(toks, Bad):
        return bad(toks.reason)
    if verb == "answer" and toks and toks[0].startswith(":"):
        toks[0] = toks[0][1:]
        if not toks[0]:
            toks.pop(0)
    first = toks[0] if toks else ""
    starts = bool(first) and (_number(first) is not None or _elem(first) is not None or _quoted(first)
                              or (verb == "erase" and first.startswith("@")))
    if verb == "answer" and toks and not starts:
        body = rest.lstrip(":").strip().replace('"', '\\"')
        toks, starts = ['"' + body + '"'], True
    if not starts:
        return None if prose_ok or verb == "point" and not toks else Bad(_NEEDS.get(verb, f"bad {verb} line"))
    args: dict[str, Any] = {}
    i = 0
    element = None
    nums: list[int] = []
    if verb == "step":
        k = _number(first)
        if k is None:
            return bad(_NEEDS["step"])
        if not 1 <= k <= MAX_STEP:
            return bad(f"step number must be 1-{MAX_STEP}")
        args["n"] = k
        i = 1
    if i < len(toks) and _elem(toks[i]) is not None:
        if verb not in ELEMENT_SHAPES:
            return bad(f"{verb} takes coordinates, not an element id")
        element = _elem(toks[i])
        i += 1
    else:
        while i < len(toks) and (v := _number(toks[i])) is not None:
            nums.append(v)
            i += 1
    text = None
    if i < len(toks) and _quoted(toks[i]):
        text = _text(toks[i], verb)
        if isinstance(text, Bad):
            return bad(text.reason)
        if verb not in LABELED | NEEDS_TEXT:
            return bad(f"{verb} takes no text")
        i += 1
    opts = _options(verb, toks[i:]) if verb != "point" or not toks[i:] else Bad(f"unknown point option {toks[i]!r}")
    if isinstance(opts, Bad):
        return bad(opts.reason)
    if verb in NEEDS_TEXT and text is None:
        return bad(_NEEDS[verb])
    if element is not None:
        args["el"] = element
    else:
        n = len(nums)
        if verb in _NUM_COUNT:
            if n != _NUM_COUNT[verb]:
                return bad(_NEEDS[verb])
        elif verb in ("step", "point"):
            if n != 2:
                return bad(_NEEDS[verb])
        elif verb == "stroke":
            if n % 2 or not 4 <= n <= 2 * MAX_STROKE_POINTS:
                return bad(_NEEDS["stroke"])
        elif verb in ("pen", "marker"):
            if n % 2 or not 4 <= n <= 2 + 2 * MAX_INK_MOVES:
                return bad(f"{verb} needs X Y then 1-{MAX_INK_MOVES} moves DX DY")
        elif verb == "erase":
            if n == 0 and "id" in opts and len(opts) == 1:
                pass
            elif n != 4 or len(opts) != 0:
                return bad(_NEEDS["erase"])
        elif verb == "answer":
            if n not in (0, 2):
                return bad(_NEEDS["answer"])
        if verb in ("box", "highlight", "ellipse") or verb == "erase" and n == 4:
            x, y, bw, bh = nums
            if not inside(x, y):
                return bad(f"{verb} corner {x},{y} outside screenshot")
            if bw <= 0 or bh <= 0:
                return bad(f"{verb} needs positive W H")
            if w is not None and h is not None and (x + bw > w or y + bh > h):
                return bad(f"{verb} {x},{y} {bw}x{bh} runs outside screenshot")
            args.update(x=x, y=y, w=bw, h=bh)
        elif verb == "circle":
            x, y, r = nums
            if not inside(x, y):
                return bad(f"circle centre {x},{y} outside screenshot")
            if r <= 0:
                return bad("circle needs a positive R")
            if w is not None and h is not None and r > max(w, h):
                return bad("circle R larger than the screenshot")
            args.update(x=x, y=y, r=r)
        elif verb in ("line", "arrow"):
            x1, y1, x2, y2 = nums
            if not (inside(x1, y1) and inside(x2, y2)):
                return bad(f"{verb} point outside screenshot")
            if (x1, y1) == (x2, y2):
                return bad(f"{verb} needs two different points")
            args.update(x1=x1, y1=y1, x2=x2, y2=y2)
        elif verb == "stroke":
            pts = [[nums[j], nums[j + 1]] for j in range(0, n, 2)]
            if not all(inside(x, y) for x, y in pts):
                return bad("stroke point outside screenshot")
            args["pts"] = pts
        elif verb in ("pen", "marker"):
            x, y = nums[0], nums[1]
            moves = [[nums[j], nums[j + 1]] for j in range(2, n, 2)]
            cx, cy = x, y
            if not inside(cx, cy):
                return bad(f"{verb} start {x},{y} outside screenshot")
            for dx, dy in moves:
                cx, cy = cx + dx, cy + dy
                if not inside(cx, cy):
                    return bad(f"{verb} runs outside screenshot at {cx},{cy}")
            args.update(x=x, y=y, moves=moves)
        elif n == 2:   # step, label, card, text, answer, point at a place
            x, y = nums
            if not inside(x, y):
                return bad(f"{verb} {x},{y} outside screenshot")
            args.update(x=x, y=y)
    if text is not None:
        args["text" if verb in NEEDS_TEXT else "label"] = text
    args.update(opts)
    cmd = Cmd(verb, args, raw)
    cmd.raw = format_line(cmd)
    return cmd


def format_line(cmd: Cmd) -> str:
    a, verb = cmd.args, cmd.verb
    parts = [verb]
    if verb == "step":
        parts.append(str(a["n"]))
    if "el" in a:
        parts.append("#" + a["el"])
    elif verb in ("box", "highlight", "ellipse", "erase") and "w" in a:
        parts += [str(a[k]) for k in ("x", "y", "w", "h")]
    elif verb == "circle":
        parts += [str(a[k]) for k in ("x", "y", "r")]
    elif verb in ("line", "arrow"):
        parts += [str(a[k]) for k in ("x1", "y1", "x2", "y2")]
    elif verb == "stroke":
        parts += [str(v) for p in a["pts"] for v in p]
    elif verb in ("pen", "marker"):
        parts += [str(a["x"]), str(a["y"])] + [str(v) for m in a["moves"] for v in m]
    elif "x" in a:
        parts += [str(a["x"]), str(a["y"])]
    for key in ("label", "text"):
        if a.get(key):
            parts.append(quote(a[key]))
    if "id" in a:
        parts.append("@" + a["id"])
    for key in ("color", "icon", "width", "speed"):
        if key in a:
            parts.append(f"{key}={a[key]}")
    if a.get("straight"):
        parts.append("straight")
    if a.get("keep"):
        parts.append("keep")
    return " ".join(parts)


# ------------------------------------------------------------------ limits (Freefall DrawBudget)
@dataclass
class DrawBudget:
    """What the model may draw before anything reaches the companion: per_turn lines in one model turn,
    per_window in any window_s seconds, max_kept kept drawings at once, answers_per_turn answer cards."""

    per_turn: int = 12
    per_window: int = 24
    window_s: float = 10.0
    max_kept: int = 8
    answers_per_turn: int = 2
    times: list = field(default_factory=list)
    turn_count: int = 0
    turn_answers: int = 0
    kept: set = field(default_factory=set)
    kept_anonymous: int = 0

    def new_turn(self) -> None:
        self.turn_count = 0
        self.turn_answers = 0

    def check(self, cmd: Cmd, now: float):
        """None when the line may go out (and it is counted), else why not."""
        verb = cmd.verb
        if verb == "clear":
            self.kept.clear()
            self.kept_anonymous = 0
            return None
        if verb == "erase":
            if "id" in cmd.args:
                self.kept.discard(cmd.args["id"])
            return None
        self.times = [t for t in self.times if now - t < self.window_s]
        if self.turn_count >= self.per_turn:
            return f"too many drawings this turn (at most {self.per_turn}); clear or erase first"
        if len(self.times) >= self.per_window:
            return f"drawing too fast (at most {self.per_window} in {self.window_s:.0f} s)"
        if verb == "answer" and self.turn_answers >= self.answers_per_turn:
            return f"at most {self.answers_per_turn} answer cards per turn"
        if cmd.args.get("keep"):
            name = cmd.args.get("id")
            if (name not in self.kept) and len(self.kept) + self.kept_anonymous >= self.max_kept:
                return f"at most {self.max_kept} kept drawings; erase or clear first"
            if name:
                self.kept.add(name)
            else:
                self.kept_anonymous += 1
        elif cmd.args.get("id"):
            self.kept.discard(cmd.args["id"])
        self.turn_count += 1
        self.turn_answers += verb == "answer"
        self.times.append(now)
        return None

    def cleared(self) -> None:
        self.kept.clear()
        self.kept_anonymous = 0

    def release(self, cmd: Cmd) -> None:
        """A kept line counted by check never stayed on screen: its kept slot is free again."""
        if not cmd.args.get("keep") or cmd.verb in ("clear", "erase"):
            return
        if cmd.args.get("id"):
            self.kept.discard(cmd.args["id"])
        elif self.kept_anonymous:
            self.kept_anonymous -= 1

    def dismissed(self, ids) -> None:
        if ids:
            self.kept.difference_update(ids)
        elif self.kept_anonymous:
            self.kept_anonymous -= 1


EVENT_KINDS = ("cleared", "dismissed", "moved", "paused", "resumed")


def feedback_line(kind: str, ids=None, by: str = "user") -> str:
    """One line for the model about a drawing event (Freefall draw.feedback_line)."""
    names = ", ".join("@" + i for i in (ids or [])) or "a drawing"
    if kind == "cleared":
        return ("The user cleared your drawings. Do not draw them again unless asked." if by == "user"
                else "Your drawings were cleared.")
    if kind == "dismissed":
        if by == "client":
            return f"Nova removed {names} (its window or element went away)."
        return f"The user dismissed {names}. Do not draw it again unless asked."
    if kind == "moved":
        return f"{names} moved with its window or element: the screen changed, look again before clicking."
    if kind == "paused":
        return "The user paused drawing: drawings are not shown until they turn it back on. Answer with words."
    if kind == "resumed":
        return "Drawing is back on."
    return f"drawing event {kind}"


# ------------------------------------------------------------------ live readers (real screen, read only)
class LiveScreen:
    """Reads the real screen for drawings. Never posts input."""

    def __init__(self):
        self._readers = None
        self._secure_cache: dict = {}

    def readers(self):
        if self._readers is None:
            self._readers = guide.LiveReaders()
        return self._readers

    def resolve(self, i: str):
        """A lasting handle for an element id from see (ids themselves expire in seconds)."""
        try:
            return self.readers().resolve(i)
        except Exception:
            return None

    def frame(self, handle):
        """{x, y, w, h} now, None when off screen, False when the element is gone."""
        try:
            p = self.readers().probe(handle)
        except Exception:
            return False
        if p is None:
            return False
        return p.get("frame")

    def snap(self, x: float, y: float):
        """The smallest element under a global point and its frame, for `point X Y` (loop._snap)."""
        try:
            h = axread.hit(x, y)
            if h is None:
                return None
            d = ax.attrs(h)
            f = ax.frame_of(d)
            if not f or f["w"] < 2 or f["h"] < 2 or f["w"] * f["h"] > 600 * 400:
                return None
            name = ax.best_name(ax.as_text(d.get("AXTitle")), "", ax.as_text(d.get("AXPlaceholderValue")), "") or \
                ax.as_text(d.get("AXDescription"))
            return {"frame": f, "name": name[:40]}
        except Exception:
            return None

    def secure_fields(self, pid=None, max_nodes: int = 3000, budget_s: float = 0.25):
        """Frames of the front app's password fields (never their values), cached 1.5 s."""
        try:
            pid = pid or apps.front_app().get("pid")
            if not pid:
                return []
            hit = self._secure_cache.get(pid)
            if hit and time.monotonic() - hit[0] < 1.5:
                return hit[1]
            out, seen, t0 = [], 0, time.monotonic()
            stack = list(axread.windows_of(ax.app_element(pid)))
            while stack and seen < max_nodes and time.monotonic() - t0 < budget_s:
                n = stack.pop()
                seen += 1
                d = ax.attrs(n)
                if ax.is_secure(ax.as_text(d.get("AXRole")), ax.as_text(d.get("AXSubrole"))):
                    f = ax.frame_of(d)
                    if f:
                        out.append((f["x"], f["y"], f["w"], f["h"]))
                    continue          # nothing under a password field is read
                stack.extend(ax.children(n, d))
            self._secure_cache[pid] = (time.monotonic(), out)
            return out
        except Exception:
            return []

    def window_at(self, x: float, y: float, exclude_pids=()):
        """The frontmost normal window under a global point that is not Nova's: (window id, (x, y))."""
        try:
            import Quartz as Q
            info = Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements,
                                                Q.kCGNullWindowID) or []
            for w in info:
                if int(w.get("kCGWindowLayer", 1)) != 0 or int(w.get("kCGWindowOwnerPID", 0)) in exclude_pids:
                    continue
                if float(w.get("kCGWindowAlpha", 1)) <= 0:
                    continue
                b = w.get("kCGWindowBounds") or {}
                bx, by, bw, bh = (float(b.get(k, 0)) for k in ("X", "Y", "Width", "Height"))
                if bx <= x <= bx + bw and by <= y <= by + bh:
                    return int(w["kCGWindowNumber"]), (bx, by)
        except Exception:
            pass
        return None

    def window_origin(self, wid: int):
        """The window's top-left now; None when it closed or was minimized."""
        try:
            import Quartz as Q
            info = Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionIncludingWindow, wid) or []
            if not info or not info[0].get("kCGWindowIsOnscreen"):
                return None
            b = info[0].get("kCGWindowBounds") or {}
            return float(b.get("X", 0)), float(b.get("Y", 0))
        except Exception:
            return None

    def display_bounds(self, x: float, y: float):
        try:
            import Quartz as Q
            err, ids, n = Q.CGGetDisplaysWithPoint(Q.CGPointMake(x, y), 1, None, None)
            if n:
                r = Q.CGDisplayBounds(ids[0])
                return (r.origin.x, r.origin.y, r.size.width, r.size.height)
        except Exception:
            pass
        return None


class Mapper:
    """The model's numbers to global points, through Nova's computer tool state. Numbers are pixels of the
    last look screenshot, or the 0-1000 grid for models that write on it (the same space as the hands'
    click_xy: actgrammar.coordinate_space)."""

    def __init__(self, computer, space=None):
        self.c = computer
        self.space = space or (lambda: "pixels")     # callable -> "pixels" | "norm1000"

    def grid(self) -> bool:
        try:
            return self.space() == "norm1000"
        except Exception:
            return False

    def _pixels(self):
        try:
            return self.c.size
        except Exception:
            return (None, None)

    def size(self):
        return (1000, 1000) if self.grid() else self._pixels()

    def scale(self):
        return float(getattr(self.c, "scale", 1.0) or 1.0)

    def to_global(self, x, y):
        if self.grid():
            w, h = self._pixels()
            x, y = actgrammar.grid_to_px(x, w), actgrammar.grid_to_px(y, h)
        p = self.c.to_global([x, y])
        return float(p.x), float(p.y)

    def length(self, v, axis="x"):
        """A length (a width, a height, a radius) in points."""
        if self.grid():
            w, h = self._pixels()
            v = actgrammar.grid_len_to_px(v, w if axis == "x" else h)
        return float(v) / self.scale()


# ------------------------------------------------------------------ the drawer
class Drawer:
    """Checks draw lines, resolves them to global points and sends them to the companion; follows elements
    and windows 8 times a second; turns the companion's events into feedback lines for the model."""

    def __init__(self, companion=None, settings=None, mapper=None, screen=None, act=None, type_text=None,
                 guide_active=None, forward=None, clock=time.monotonic, own_pids=None, start_tracker=True):
        self.companion = companion
        self.settings = settings or (lambda: {})      # callable -> the settings dict (drawing, companion)
        self.mapper = mapper
        self.screen = screen or LiveScreen()
        self.act = act                                 # callable(steps) -> str: the hands (in-app drawing)
        self.type_text = type_text                     # callable(text, approved) -> str: Insert, gated
        self.guide_active = guide_active or (lambda: False)
        self.forward = forward or (lambda ev: None)    # companion events Nova itself handles (stop, confirm)
        self.clock = clock
        self.own_pids = own_pids or (lambda: ())
        self.budget = DrawBudget()
        self._turn = None
        self._lock = threading.RLock()
        self._feedback: list[str] = []
        self._tracked: dict[str, dict] = {}            # drawing id -> {handle|window, until, ...}
        self._seq = 0
        self._pending_insert: dict[str, str] = {}
        self._tracker = None
        self._start_tracker = start_tracker
        self._last_sync = None

    # ---- settings ---------------------------------------------------------------------------------
    def _drawing(self) -> dict:
        try:
            return dict(self.settings().get("drawing") or {})
        except Exception:
            return {}

    def enabled(self) -> bool:
        return bool(self._drawing().get("enabled", True))

    def sync_settings(self) -> None:
        """Tell the companion what the settings say (on start and after every change)."""
        try:
            s = self.settings() or {}
        except Exception:
            s = {}
        msg = drawing_settings.companion_message(s)
        if msg != self._last_sync:
            self._last_sync = msg
            self._send(msg)

    def _send(self, msg: dict) -> None:
        c = self.companion
        if c is None:
            return
        try:
            c.send(msg)
        except Exception:
            pass

    # ---- feedback -----------------------------------------------------------------------------------
    def take_feedback(self) -> list[str]:
        with self._lock:
            out, self._feedback = self._feedback, []
        return out

    def _note(self, line: str) -> None:
        with self._lock:
            if line not in self._feedback:
                self._feedback.append(line)

    # ---- the tool ---------------------------------------------------------------------------------------
    def run(self, lines, *, guide: bool = False, turn=None, in_app: bool = False) -> str:  # noqa: C901
        """Run draw lines. Returns one result line per drawing line, plus earlier drawing events."""
        if isinstance(lines, str):
            lines = lines.splitlines()
        lines = [str(x) for x in (lines or []) if str(x).strip()]
        if not lines:
            return "Nothing to draw: give one or more lines."
        if turn is not None and turn != self._turn:
            self._turn = turn
            self.budget.new_turn()
        self.sync_settings()
        if in_app:
            return self.in_app(lines, guide=guide)
        out = [f"[drawing event] {f}" for f in self.take_feedback()]
        size = self.mapper.size() if self.mapper else (None, None)
        marks = 0
        for line in lines:
            cmd = parse(line, size)
            if cmd is None:
                out.append(f"{line[:60]!r}: not a drawing line, ignored")
                continue
            if isinstance(cmd, Bad):
                out.append(f"{line[:60]!r} refused: {cmd.reason}")
                continue
            if guide and cmd.verb not in ("answer", "clear", "erase"):
                marks += 1
                if marks > GUIDE_MARKS:
                    out.append(f"{cmd.raw[:60]} skipped: at most {GUIDE_MARKS} marks with a guide answer")
                    continue
            try:
                out.append(self._one(cmd))
            except Exception as e:  # a reader failed: never raise into the model's turn
                self.budget.release(cmd)
                out.append(f"{cmd.raw[:60]} failed: {type(e).__name__}")
        return "\n".join(out)

    def answer(self, text: str, at: str = "", turn=None, guide: bool = False) -> str:
        """The written answer card: answer "text" (at: an element id or "X Y" pixels to place it beside)."""
        at = str(at or "").strip()
        line = "answer " + (f"#{at.lstrip('#')} " if _elem(at.lstrip("#")) else (f"{at} " if at else "")) + \
            quote(str(text or ""))
        return self.run([line], turn=turn, guide=guide)

    def _one(self, cmd: Cmd) -> str:  # noqa: C901
        a, verb = cmd.args, cmd.verb
        if verb == "point":
            return self._point(cmd)
        if verb == "clear":
            self.budget.check(cmd, self.clock())
            self._send({"cmd": "clear_drawings"})
            with self._lock:
                self._tracked.clear()
            return "cleared"
        if verb == "erase":
            self.budget.check(cmd, self.clock())
            if "id" in a and "w" not in a:
                self._send({"cmd": "erase", "name": a["id"]})
                return f"erased @{a['id']}"
            x, y, w, h = self._rect_px(a["x"], a["y"], a["w"], a["h"])
            self._send({"cmd": "erase", "rect": [x, y, w, h]})
            return "erased drawings there"
        if not self.enabled():
            return f"{cmd.raw[:60]} refused: draw_paused: the user turned drawing off; answer in words"
        why = self.budget.check(cmd, self.clock())
        if why:
            return f"{cmd.raw[:60]} refused: {why}"
        spec, handle, el = self._spec(cmd)
        if spec is None:
            self.budget.release(cmd)
            return f"{cmd.raw[:60]} refused: {handle}"
        place = K.place(spec, element=el, bounds=self.screen.display_bounds(*self._centre(spec, el)))
        if K.covers(place, spec["shape"], self.screen.secure_fields()):
            self.budget.release(cmd)
            return f"{cmd.raw[:60]} refused: it would cover a password field"
        window = None
        if handle is None and place is not None:
            got = self.screen.window_at(*place["anchor"], exclude_pids=tuple(self.own_pids()))
            if got:
                window, origin = got
                spec["window"] = window
                self._track(spec["id"], window=window, origin=origin, keep=bool(a.get("keep")))
        if handle is not None:
            self._track(spec["id"], handle=handle, frame=el, keep=bool(a.get("keep")))
        self._send({"cmd": "draw", "spec": spec})
        name = f" @{a['id']}" if a.get("id") else ""
        follow = " (follows the element)" if handle is not None else (" (moves with its window)" if window else "")
        life = "kept until erased" if a.get("keep") or verb == "answer" else f"fades after {K.LIFE:.0f} s"
        return f"{K.done_words(spec)}{name}: {life}{follow}"

    def _point(self, cmd: Cmd) -> str:
        a = cmd.args
        label = a.get("label")
        if "el" in a:
            h = self.screen.resolve(a["el"])
            f = self.screen.frame(h) if h is not None else False
            if not f:
                return f"point #{a['el']} refused: {a['el']} is not on screen now; see again"
            gx, gy = f["x"] + f["w"] / 2, f["y"] + f["h"] / 2
            where = f"#{a['el']}"
        else:
            gx, gy = self.mapper.to_global(a["x"], a["y"]) if self.mapper else (float(a["x"]), float(a["y"]))
            snap = self.screen.snap(gx, gy)
            where = f"{a['x']},{a['y']}"
            if snap:
                f = snap["frame"]
                gx, gy = f["x"] + f["w"] / 2, f["y"] + f["h"] / 2
                label = label or snap["name"] or None
                where += f" (snapped to {snap['name']!r})" if snap["name"] else " (snapped to the element there)"
        self._send({"cmd": "point", "x": round(gx, 2), "y": round(gy, 2), "label": label, "hold": POINT_HOLD})
        return f"pointed at {where}" + (f' "{label}"' if label else "")

    # ---- geometry ---------------------------------------------------------------------------------------
    def _new_id(self) -> str:
        with self._lock:
            self._seq += 1
            return f"d{self._seq}"

    def _g(self, x, y):
        return self.mapper.to_global(x, y) if self.mapper else (float(x), float(y))

    def _len(self, v, axis="x"):
        m = self.mapper
        if m is None:
            return float(v)
        return m.length(v, axis) if hasattr(m, "length") else float(v) / m.scale()

    def _rect_px(self, x, y, w, h):
        gx, gy = self._g(x, y)
        return [round(gx, 2), round(gy, 2), round(self._len(w, "x"), 2), round(self._len(h, "y"), 2)]

    def _centre(self, spec, el):
        if el:
            return el[0] + el[2] / 2, el[1] + el[3] / 2
        n = spec.get("nums") or []
        return (n[0], n[1]) if len(n) >= 2 else (0.0, 0.0)

    def _spec(self, cmd: Cmd):
        """(spec in global points, element handle or None, element frame or None); (None, reason) on failure."""
        a, verb = cmd.args, cmd.verb
        shape = verb
        spec: dict[str, Any] = {"id": self._new_id(), "shape": shape, "name": a.get("id"), "nums": []}
        for k in ("color", "icon", "width", "speed"):
            if k in a:
                spec[k] = a[k]
        if a.get("keep"):
            spec["keep"] = True
        if a.get("straight"):
            spec["straight"] = True
        if verb == "step":
            spec["step"] = a["n"]
        text = a.get("text") or a.get("label")
        if text:
            spec["text"] = text
        if "el" in a:
            h = self.screen.resolve(a["el"])
            f = self.screen.frame(h) if h is not None else False
            if not f:
                return None, f"{a['el']} is not on screen now; see again", None
            el = (f["x"], f["y"], f["w"], f["h"])
            spec["el"] = {"x": el[0], "y": el[1], "w": el[2], "h": el[3]}
            return spec, h, el
        if verb in ("box", "highlight", "ellipse"):
            spec["nums"] = self._rect_px(a["x"], a["y"], a["w"], a["h"])
        elif verb == "circle":
            gx, gy = self._g(a["x"], a["y"])
            spec["nums"] = [round(gx, 2), round(gy, 2), round(self._len(a["r"]), 2)]
        elif verb in ("line", "arrow"):
            p, q = self._g(a["x1"], a["y1"]), self._g(a["x2"], a["y2"])
            spec["nums"] = [round(v, 2) for v in (*p, *q)]
        elif verb == "stroke":
            spec["nums"] = [round(v, 2) for x, y in a["pts"] for v in self._g(x, y)]
        elif verb in ("pen", "marker"):
            x, y = a["x"], a["y"]
            pts = [self._g(x, y)]
            for dx, dy in a["moves"]:
                x, y = x + dx, y + dy
                pts.append(self._g(x, y))
            if K.polyline_length(pts) < 1:
                return None, f"{verb} needs a path longer than one pixel", None
            spec["nums"] = [round(v, 2) for p in pts for v in p]
        elif "x" in a:
            spec["nums"] = [round(v, 2) for v in self._g(a["x"], a["y"])]
        return spec, None, None

    # ---- following elements and windows (DrawOverlayController.track / apply) ----------------------------------
    def _track(self, did, *, handle=None, frame=None, window=None, origin=None, keep=False):
        until = math.inf if keep else self.clock() + K.SHAPE_DRAW_TIME + K.LIFE + K.FADE_OUT + 1.0
        with self._lock:
            self._tracked[did] = {"handle": handle, "frame": frame, "window": window, "origin": origin,
                                  "until": until, "moved_at": None}
        if self._start_tracker and (self._tracker is None or not self._tracker.is_alive()):
            self._tracker = threading.Thread(target=self._track_loop, name="nova-draw-track", daemon=True)
            self._tracker.start()

    def _track_loop(self):
        while True:
            time.sleep(K.TRACK_EVERY)
            with self._lock:
                if not self._tracked:
                    self._tracker = None
                    return
            try:
                self.track_once()
            except Exception:
                pass

    def track_once(self):
        """One pass: move drawings whose element or window moved, drop the ones whose went away, and report
        moves once they settled (one feedback line, not one per tick)."""
        now = self.clock()
        with self._lock:
            items = list(self._tracked.items())
        moved_names = []
        for did, t in items:
            if now > t["until"]:
                with self._lock:
                    self._tracked.pop(did, None)
                continue
            if t["handle"] is not None:
                f = self.screen.frame(t["handle"])
                if f is False:               # gone: the drawing goes too
                    self._send({"cmd": "dismiss", "id": did, "by": "client"})
                    with self._lock:
                        self._tracked.pop(did, None)
                    self._note(feedback_line("dismissed", None, "client"))
                    continue
                if f is None:
                    continue                 # scrolled out of view for now
                nf = (f["x"], f["y"], f["w"], f["h"])
                old = t["frame"]
                if old is None or any(abs(p - q) > 1 for p, q in zip(nf, old)):
                    t["frame"] = nf
                    t["moved_at"] = now
                    self._send({"cmd": "move", "id": did, "el": {"x": nf[0], "y": nf[1], "w": nf[2], "h": nf[3]}})
            elif t["window"] is not None:
                o = self.screen.window_origin(t["window"])
                if o is None:
                    self._send({"cmd": "dismiss", "id": did, "by": "client"})
                    with self._lock:
                        self._tracked.pop(did, None)
                    self._note(feedback_line("dismissed", None, "client"))
                    continue
                dx, dy = o[0] - t["origin"][0], o[1] - t["origin"][1]
                if abs(dx) > 0.5 or abs(dy) > 0.5:
                    t["origin"] = o
                    t["moved_at"] = now
                    self._send({"cmd": "shift", "id": did, "dx": round(dx, 2), "dy": round(dy, 2)})
            if t["moved_at"] is not None and now - t["moved_at"] >= K.SETTLE:
                t["moved_at"] = None
                moved_names.append(did)
        if moved_names:
            self._note(feedback_line("moved"))

    # ---- events from the companion ------------------------------------------------------------------------------
    def on_event(self, ev: dict) -> None:
        """Called on the companion's reader thread."""
        kind = ev.get("event")
        if kind == "draw":
            what, by = ev.get("kind"), ev.get("by", "user")
            names = [n for n in ev.get("names") or [] if isinstance(n, str)]
            with self._lock:
                for i in ev.get("ids") or []:
                    self._tracked.pop(i, None)
            if what == "cleared":
                self.budget.cleared()
                with self._lock:
                    self._tracked.clear()
                self._note(feedback_line("cleared", by=by))
            elif what == "dismissed":
                self.budget.dismissed(names)
                if by == "user":
                    self._note(feedback_line("dismissed", names, by))
            elif what in ("paused", "resumed"):
                self._set_enabled(what == "resumed")
                if what == "paused":
                    self.budget.cleared()
                    with self._lock:
                        self._tracked.clear()
                self._note(feedback_line(what))
            return
        if kind == "insert":
            self.insert(str(ev.get("text") or ""))
            return
        if kind == "confirm" and str(ev.get("id") or "").startswith("insert-"):
            text = self._pending_insert.pop(str(ev["id"]), None)
            if text is not None and ev.get("approved"):
                self.insert(text, approved=True)
            return
        self.forward(ev)

    def _set_enabled(self, on: bool) -> None:
        st = getattr(self, "settings_store", None)
        if st is not None:
            try:
                st.update({"drawing.enabled": on}, source="companion menu")
            except Exception:
                pass

    def esc(self) -> None:
        """Esc once: every drawing goes (Freefall ClientSession). The companion also watches Esc itself."""
        self._send({"cmd": "clear_drawings", "by": "user"})

    # ---- Insert from the answer card ---------------------------------------------------------------------------
    def insert(self, text: str, approved: bool = False) -> str:
        """Type an answer into the focused field, through the hands and their safety check. Guide mode never
        acts, so Insert is refused there (as in Freefall)."""
        clean = insert_text(text)
        if not clean or len(clean) > MAX_TYPE_CHARS:
            self._notice("Insert did not run")
            return "Insert refused: empty or too long."
        if self.guide_active():
            self._notice("Guide mode never types")
            return "Insert refused: guide mode never acts."
        if self.type_text is None:
            self._notice("Insert did not run")
            return "Insert is not available."
        try:
            out = str(self.type_text(clean, approved) or "")
        except Exception as e:
            if type(e).__name__ == "NeedsApproval":
                with self._lock:
                    self._seq += 1
                    cid = f"insert-{self._seq}"
                self._pending_insert[cid] = clean
                self._send({"cmd": "confirm", "id": cid, "summary": K.fit("Type the answer: " + str(e), 60)})
                return f"Insert waits for a yes: {e}"
            self._notice("Insert did not run")
            return f"Insert did not run: {e}"
        if re.search(r"refused|could not|stopped", out, re.I):
            self._notice("Insert did not run")
        return out

    def _notice(self, text: str) -> None:
        self._send({"cmd": "notice", "text": K.fit(text)})

    # ---- drawing inside an app with the mouse ----------------------------------------------------------------------
    def in_app(self, lines, guide: bool = False) -> str:
        """stroke, pen, marker and line lines drawn IN the app (a canvas, paint program, whiteboard) by the hands:
        hold the mouse at the first point, move along the path, release. At most 6 strokes and 40 points per
        stroke in one call. Guide mode never acts."""
        if guide or self.guide_active():
            return "Refused: guide mode never acts. Draw on the overlay instead, and let the user do it."
        if self.act is None:
            return "Drawing in an app is not available."
        size = self.mapper.size() if self.mapper else (None, None)
        steps, out, strokes = [], [], 0
        for line in lines:
            cmd = parse(line, size)
            if cmd is None or isinstance(cmd, Bad):
                out.append(f"{line[:60]!r} refused: {cmd.reason if isinstance(cmd, Bad) else 'not a drawing line'}")
                continue
            pts = path_pixels(cmd)
            if pts is None:
                out.append(f"{cmd.raw[:60]} refused: in the app only line, stroke, pen and marker draw")
                continue
            if strokes >= MAX_APP_STROKES:
                out.append(f"{cmd.raw[:60]} skipped: at most {MAX_APP_STROKES} strokes at once; draw the rest next")
                continue
            if len(pts) > MAX_APP_POINTS:
                out.append(f"{cmd.raw[:60]} skipped: at most {MAX_APP_POINTS} points in one stroke")
                continue
            strokes += 1
            steps += mouse_steps(pts)
        if not steps:
            return "\n".join(out) or "Nothing to draw."
        res = self.act(steps)
        return "\n".join(out + [str(res)])


def path_pixels(cmd: Cmd):
    """The pixel path of a line, stroke, pen or marker line; None for other shapes."""
    a = cmd.args
    if cmd.verb == "line":
        return [(a["x1"], a["y1"]), (a["x2"], a["y2"])]
    if cmd.verb == "stroke":
        return [tuple(p) for p in a["pts"]]
    if cmd.verb in ("pen", "marker"):
        x, y = a["x"], a["y"]
        pts = [(x, y)]
        for dx, dy in a["moves"]:
            x, y = x + dx, y + dy
            pts.append((x, y))
        return pts
    return None


def mouse_steps(pts):
    """Act steps for one stroke: hold the left button at the first point, move through the rest, release.
    Coordinates are pixels of the last look screenshot, like click_xy. These are the hands' hold, move and
    release steps (Freefall: hold mouse left / move X Y / release mouse)."""
    (x0, y0), rest = pts[0], pts[1:]
    return ([{"do": "hold_mouse", "button": "left", "x": x0, "y": y0}]
            + [{"do": "move", "x": x, "y": y} for x, y in rest]
            + [{"do": "release_mouse", "button": "left"}])


# ------------------------------------------------------------------ tool definitions (the model's view)
DRAW_TOOL_DESC = (
    "Mark up the user's screen with an overlay: shown, never clicked; nothing in the app changes. One drawing "
    "per line. X Y numbers are in the same space as click_xy (pixels of the last look screenshot); #ID is an element id from see (e12, w7) and the drawing "
    "then follows the element. Lines: box X Y W H \"label\" | box #ID \"label\"; circle X Y R; ellipse X Y W H; "
    "arrow X1 Y1 X2 Y2 \"label\" | arrow #ID; line X1 Y1 X2 Y2; stroke X1 Y1 X2 Y2 ...; step K X Y \"label\" | "
    "step K #ID (numbered badge); label X Y \"text\"; card X Y \"text\" (a note, \\n for lines); text X Y \"text\"; "
    "pen X Y DX DY ... (ink drawn at a pace; marker is a wide highlighter); point X Y \"label\" | point #ID "
    "(the companion flies there; X Y snaps to the element under it); erase @id | erase X Y W H; clear; "
    "answer \"markdown\" (the written answer card). Options at the end: @id (the same @id redraws it in a new "
    "place), color=red or #RRGGBB, keep (stays until erased; else it fades after 6 s), width=N, "
    "speed=slow|fast, straight, icon=star.fill. Labels 1-5 words. Just before a step the user should see "
    "coming (sending, deleting, a hard-to-find control), box or arrow its target with a 1-3 word label, then "
    "act. Never ask for a password or code in a drawing. in_app true draws line, stroke and pen paths INSIDE "
    "the app with the mouse (a canvas, paint program, whiteboard): pick the app's pen or brush first; at most "
    "6 strokes and 40 points per stroke at once; never draw a signature or initials unless the user clearly "
    "confirmed they want you to sign for them. Your own drawings (outlines, arrows, numbered badges, labels and "
    "cards marked with Nova's N, and the answer card) may appear in later screenshots so you can check them; they are "
    "not part of the app: never click them or read them as app content. You can draw: never reply that you cannot."
)
DRAW_TOOL = {
    "name": "draw", "description": DRAW_TOOL_DESC, "strict": False, "eager_input_streaming": True,
    "input_schema": {"type": "object", "properties": {
        "lines": {"type": "array", "items": {"type": "string"}, "description": "Draw lines, one per item."},
        "in_app": {"type": "boolean", "description": "Draw inside the app with the mouse instead of the overlay."}},
        "required": ["lines"], "additionalProperties": False},
}
ANSWER_TOOL = {
    "name": "show_answer",
    "description": (
        "Show a written answer card on screen (Markdown: ## headings, 1. steps, - lists, `code`, **bold**; up to "
        "4000 characters). Use it when the user asks a question whose answer is worth reading, not only hearing: "
        "steps, settings, values, shortcuts, code. Say a short version out loud. The card has Copy and Insert "
        "(types it into the field the user is in, after the safety check) and stays until closed. at: an element "
        "id from see, or 'X Y' pixels of the last look, to place it beside; empty for the top-right corner. Never "
        "ask for a password or code in it."),
    "strict": False, "eager_input_streaming": True,
    "input_schema": {"type": "object", "properties": {
        "text": {"type": "string"}, "at": {"type": "string"}}, "required": ["text"], "additionalProperties": False},
}
