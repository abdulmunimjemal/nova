"""The draw line grammar (Freefall draw.py): what a line may say, how it is checked, its limits and budget, and the feedback lines the model reads back."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from novakit.hands import actgrammar
from novakit.safety import drawing as drawing_rules


# ------------------------------------------------------------------ grammar (Freefall draw.py)
VERBS = {"box", "highlight", "circle", "ellipse", "line", "arrow", "stroke", "step", "label", "card", "text", "pen",
         "marker", "erase", "answer", "clear", "point"}


DRAW_ALIASES = {"rect": "box", "rectangle": "box", "oval": "ellipse", "polyline": "stroke", "highlighter": "marker",
                "badge": "step", "eraser": "erase", "callout": "card", "point_at": "point", "pointer": "point"}


ELEMENT_SHAPES = {"box", "highlight", "circle", "ellipse", "arrow", "step", "label", "card", "answer", "point"}
LABELED = {"box", "highlight", "circle", "ellipse", "arrow", "step", "point"}
NEEDS_TEXT = {"label", "card", "text", "answer"}
WIDTHS = {"line", "arrow", "stroke", "pen", "marker", "box", "highlight", "circle", "ellipse"}
ICONS = {"label", "card", "step", "answer"}
PACED = {"stroke", "pen", "marker"}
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
COLORS = tuple(drawing_rules.COLORS)
_ID = re.compile(r"[A-Za-z0-9_-]{1,24}")
_ICON = re.compile(r"[a-z0-9.]{1,48}")
_NUM = re.compile(r"-?\d+(?:\.\d+)?")
_ELEM = re.compile(r"#?([ew]\d{1,6})")
_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|[^\s,"\']+')
_SEP = re.compile(r"[\s,]*")
_SMART = str.maketrans({"\u201c": '"', "\u201d": '"', "\u2018": "'", "\u2019": "'"})
_PREFIX = re.compile(r"^\s*(?:[-*\u2022]\s+|\d{1,3}[.)]\s+)")
_COUNTS = {"box": (4,), "highlight": (4,), "ellipse": (4,), "circle": (3,), "line": (4,), "arrow": (4,),
           "label": (2,), "card": (2,), "text": (2,), "step": (2,), "point": (2,), "answer": (0, 2)}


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


@dataclass
class Bad:
    reason: str


@dataclass
class Cmd:
    verb: str
    args: dict

    @property
    def raw(self) -> str:
        """The line in its canonical form, as result lines quote it."""
        return format_line(self)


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
    return round(v) if -(2 ** 31) <= v <= 2 ** 31 - 1 else None


def element_ref(t: str):
    m = _ELEM.fullmatch(t)
    return m.group(1) if m else None


def ink_path(x, y, moves) -> list[tuple]:
    """The points of a pen or marker line: the start, then each relative move added up."""
    pts = [(x, y)]
    for dx, dy in moves:
        x, y = x + dx, y + dy
        pts.append((x, y))
    return pts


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
        text = drawing_rules.strip_links(text)
    else:
        text = " ".join(text.split())
        limit = MAX_TEXT if verb == "text" else MAX_LABEL
        if verb in NEEDS_TEXT and not text:
            return Bad(f"{verb} needs text")
        if len(text) > limit or not text.isprintable():
            return Bad(f"{verb} text must be 1-{limit} printable chars on one line")
    if drawing_rules.asks_for_secret(text):
        return Bad(f"{verb} text asks for a password or code: Nova never asks for one on screen")
    return text


def _options(verb: str, opts: list[str]):
    out: dict[str, Any] = {}
    for o in opts:
        key, eq, value = o.partition("=")
        key = key.lower()
        if o.startswith("@") or (key == "id" and eq):
            name = o[1:] if o.startswith("@") else value
            if not _ID.fullmatch(name):
                return Bad(f"bad id {o!r}: 1-24 letters, digits, - or _")
            out["id"] = name
        elif key == "keep" and not eq:
            out["keep"] = True
        elif key == "straight" and not eq and verb == "arrow":
            out["straight"] = True
        elif (key in ("color", "colour") and eq) or (not eq and key in COLORS):
            c = value if eq else key
            if c.lower() in COLORS:
                out["color"] = c.lower()
            elif drawing_rules.HEX_COLOR.fullmatch(c):
                if len(c) == 9 and int(c[7:], 16) < drawing_rules.MIN_ALPHA:
                    return Bad(f"color {c!r} is nearly invisible: alpha at least {drawing_rules.MIN_ALPHA:02x}")
                out["color"] = c.lower()
            else:
                return Bad(f"unknown color {c!r}: use a name ({', '.join(COLORS[:6])}...) or #RRGGBB")
        elif key == "icon" and eq and verb in ICONS:
            if not _ICON.fullmatch(value):
                return Bad(f"bad icon {value!r}: an SF Symbol name like star.fill")
            if value in drawing_rules.REFUSED_ICONS:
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


def _geometry(verb: str, nums: list[int], opts: dict, size):
    """The args for a line's numbers, checked against the screenshot size (w, h), or a Bad."""
    n, (w, h) = len(nums), size
    known = w is not None and h is not None

    def inside(x, y):
        return not known or (0 <= x < w and 0 <= y < h)

    if verb == "stroke":
        if n % 2 or not 4 <= n <= 2 * MAX_STROKE_POINTS:
            return Bad(_NEEDS["stroke"])
        pts = [[nums[j], nums[j + 1]] for j in range(0, n, 2)]
        return {"pts": pts} if all(inside(x, y) for x, y in pts) else Bad("stroke point outside screenshot")
    if verb in ("pen", "marker"):
        if n % 2 or not 4 <= n <= 2 + 2 * MAX_INK_MOVES:
            return Bad(f"{verb} needs X Y then 1-{MAX_INK_MOVES} moves DX DY")
        x, y, moves = nums[0], nums[1], [[nums[j], nums[j + 1]] for j in range(2, n, 2)]
        pts = ink_path(x, y, moves)
        if not inside(x, y):
            return Bad(f"{verb} start {x},{y} outside screenshot")
        off = next((p for p in pts if not inside(*p)), None)
        if off is not None:
            return Bad(f"{verb} runs outside screenshot at {off[0]},{off[1]}")
        return {"x": x, "y": y, "moves": moves}
    if verb == "erase":
        if n == 0 and list(opts) == ["id"]:
            return {}
        if n != 4 or opts:
            return Bad(_NEEDS["erase"])
    elif n not in _COUNTS[verb]:
        return Bad(_NEEDS[verb])
    if verb in ("line", "arrow"):
        x1, y1, x2, y2 = nums
        if not (inside(x1, y1) and inside(x2, y2)):
            return Bad(f"{verb} point outside screenshot")
        if (x1, y1) == (x2, y2):
            return Bad(f"{verb} needs two different points")
        return {"x1": x1, "y1": y1, "x2": x2, "y2": y2}
    if n == 4:   # box, highlight, ellipse, erase
        x, y, bw, bh = nums
        if not inside(x, y):
            return Bad(f"{verb} corner {x},{y} outside screenshot")
        if bw <= 0 or bh <= 0:
            return Bad(f"{verb} needs positive W H")
        if known and (x + bw > w or y + bh > h):
            return Bad(f"{verb} {x},{y} {bw}x{bh} runs outside screenshot")
        return {"x": x, "y": y, "w": bw, "h": bh}
    if verb == "circle":
        x, y, r = nums
        if not inside(x, y):
            return Bad(f"circle centre {x},{y} outside screenshot")
        if r <= 0:
            return Bad("circle needs a positive R")
        if known and r > max(w, h):
            return Bad("circle R larger than the screenshot")
        return {"x": x, "y": y, "r": r}
    if n == 2:   # step, label, card, text, answer, point at a place
        x, y = nums
        return {"x": x, "y": y} if inside(x, y) else Bad(f"{verb} {x},{y} outside screenshot")
    return {}    # an answer card with no place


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
    return DRAW_ALIASES.get(verb, verb), word, rest.strip()


def parse(line: str, size=(None, None)):
    """One draw line. Returns a Cmd, a Bad (with the reason) or None (prose or not a drawing).
    size: (width, height) of the screenshot the pixels refer to, or (None, None) when unknown.
    A capitalised verb with bad arguments ("Box the total...") is prose, not a refusal."""
    sv = split_verb(line)
    if sv is None or sv[0] not in VERBS:
        return None
    verb, verb_word, rest = sv
    prose_ok = verb_word[:1].isupper() and verb != "answer"

    def bad(reason):
        return None if prose_ok else Bad(reason)

    if verb == "clear":
        return Cmd("clear", {}) if not rest else None
    toks = tokens(rest)
    if isinstance(toks, Bad):
        return bad(toks.reason)
    if verb == "answer" and toks and toks[0].startswith(":"):
        toks[0] = toks[0][1:]
        if not toks[0]:
            toks.pop(0)
    first = toks[0] if toks else ""
    starts = bool(first) and (_number(first) is not None or element_ref(first) is not None or _quoted(first)
                              or (verb == "erase" and first.startswith("@")))
    if verb == "answer" and toks and not starts:   # an unquoted answer: the whole rest is its text
        toks, starts = [actgrammar.quote(rest.lstrip(":").strip())], True
    if not starts:
        return None if prose_ok or (verb == "point" and not toks) else Bad(_NEEDS[verb])
    args: dict[str, Any] = {}
    i = 0
    if verb == "step":
        k = _number(first)
        if k is None:
            return bad(_NEEDS["step"])
        if not 1 <= k <= MAX_STEP:
            return bad(f"step number must be 1-{MAX_STEP}")
        args["n"], i = k, 1
    element, nums = None, []
    if i < len(toks) and element_ref(toks[i]) is not None:
        if verb not in ELEMENT_SHAPES:
            return bad(f"{verb} takes coordinates, not an element id")
        element = element_ref(toks[i])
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
    if verb == "point" and toks[i:]:
        return bad(f"unknown point option {toks[i]!r}")
    opts = _options(verb, toks[i:])
    if isinstance(opts, Bad):
        return bad(opts.reason)
    if verb in NEEDS_TEXT and text is None:
        return bad(_NEEDS[verb])
    if element is not None:
        args["el"] = element
    else:
        geometry = _geometry(verb, nums, opts, size)
        if isinstance(geometry, Bad):
            return bad(geometry.reason)
        args.update(geometry)
    if text is not None:
        args["text" if verb in NEEDS_TEXT else "label"] = text
    args.update(opts)
    return Cmd(verb, args)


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
            parts.append(actgrammar.quote(a[key]))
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


def path_pixels(cmd: Cmd):
    """The pixel path of a line, stroke, pen or marker line; None for other shapes."""
    a = cmd.args
    if cmd.verb == "line":
        return [(a["x1"], a["y1"]), (a["x2"], a["y2"])]
    if cmd.verb == "stroke":
        return [tuple(p) for p in a["pts"]]
    if cmd.verb in ("pen", "marker"):
        return ink_path(a["x"], a["y"], a["moves"])
    return None


def mouse_steps(pts):
    """Act steps for one stroke: hold the left button at the first point, move through the rest, release.
    Coordinates are pixels of the last look screenshot, like click_xy (Freefall: hold mouse left / move X Y /
    release mouse)."""
    (x0, y0), rest = pts[0], pts[1:]
    return ([{"do": "hold_mouse", "button": "left", "x": x0, "y": y0}]
            + [{"do": "move", "x": x, "y": y} for x, y in rest]
            + [{"do": "release_mouse", "button": "left"}])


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
            self.cleared()
            return None
        if verb == "erase":
            self.kept.discard(cmd.args.get("id"))
            return None
        self.times = [t for t in self.times if now - t < self.window_s]
        if self.turn_count >= self.per_turn:
            return f"too many drawings this turn (at most {self.per_turn}); clear or erase first"
        if len(self.times) >= self.per_window:
            return f"drawing too fast (at most {self.per_window} in {self.window_s:.0f} s)"
        if verb == "answer" and self.turn_answers >= self.answers_per_turn:
            return f"at most {self.answers_per_turn} answer cards per turn"
        name = cmd.args.get("id")
        if cmd.args.get("keep"):
            if name not in self.kept and len(self.kept) + self.kept_anonymous >= self.max_kept:
                return f"at most {self.max_kept} kept drawings; erase or clear first"
            if name:
                self.kept.add(name)
            else:
                self.kept_anonymous += 1
        elif name:
            self.kept.discard(name)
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
