"""Pure geometry and timing for the parts of a drawing that carry words: labels, cards, the written answer, the companion's bubble and the confirmation wait. No AppKit."""
from __future__ import annotations

import math
import re
from novakit.ui.overlay.drawkit import (
    BADGE,
    CARDS,
    CARD_HEADER,
    CARD_WIDTH,
    CLOSE,
    MARK_SPAN,
    MAX_CONFIRM,
    NOTICE_LIMIT,
    REST_OFFSET,
    SPEEDS,
    contains,
    inset,
    intersects,
    line_width,
    near_path,
    opacity,
    path_points,
    union,
)


# ---- metrics shared by the renderer and the click test (DrawMetrics) ----------------------------------------
# measure(text, size, width) -> (w, h) is the companion's real text measure (paint.measure); tests pass a fake.
def label_rect(text, icon, anchor, measure):
    tw, th = measure(text, 12.5, 280.0)
    w, h = tw + 20 + MARK_SPAN + (18 if icon else 0), max(22.0, th + 8)
    return (anchor[0] - w / 2, anchor[1], w, h)


def label_anchor(item, bounds, measure):
    """Where a shape's label pill goes (its top centre): beside the shape when there is room, else under,
    else over. Arrows and lines: at the tail. Steps: left of the badge, else right."""
    p, spec = item["place"], item["spec"]
    _, _, lw, lh = label_rect(spec.get("text") or "", None, (0, 0), measure)
    x, y, w, h = p["rect"]
    if spec["shape"] in ("arrow", "line"):
        a = p["points"][0] if p["points"] else p["anchor"]
        b = p["points"][-1] if p["points"] else p["anchor"]
        return (a[0], a[1] - lh - 8 if a[1] <= b[1] else a[1] + 8)
    if spec["shape"] == "step":
        ax, ay = p["anchor"]
        left = (ax - BADGE / 2 - 6 - lw / 2, ay - lh / 2)
        if bounds is None or left[0] - lw / 2 >= bounds[0] + 8:
            return left
        return (ax + BADGE / 2 + 6 + lw / 2, ay - lh / 2)
    side = (x + w + 10 + lw / 2, y + h / 2 - lh / 2)
    if bounds is None or side[0] + lw / 2 <= bounds[0] + bounds[2] - 8:
        return side
    below = (x + w / 2, y + h + 8)
    if bounds is not None and below[1] + lh + 8 > bounds[1] + bounds[3]:
        return (x + w / 2, y - lh - 8)
    return below


def card_size(text, measure):
    """A note card's size: its text wraps inside CARD_WIDTH, under the "Nova" header."""
    extra = 28.0 + 8.0
    tw, th = measure(text, 12.5, CARD_WIDTH - extra)
    return (min(CARD_WIDTH + 20, max(120.0, tw + extra)), th + 22 + CARD_HEADER)


def place_card(size, near, bounds, margin=16.0, top_inset=40.0):
    """Keep a size box near `near` inside bounds: right of it, else left, else below; then clamped. With no
    target: the top-right corner of the display."""
    bx, by, bw, bh = bounds
    ax0, ay0 = bx + margin, by + top_inset
    ax1, ay1 = bx + bw - margin, by + bh - margin
    sw, sh = size
    if near is not None:
        nx, ny, nw, nh = near
        cands = [(nx + nw + 14, ny), (nx - 14 - sw, ny), (nx, ny + nh + 14)]
        pick = next((c for c in cands if ax0 <= c[0] <= ax1 and ay0 <= c[1] <= ay1
                     and ax0 <= c[0] + sw <= ax1), cands[0])
    else:
        pick = (ax1 - sw, ay0)
    x = min(max(pick[0], ax0), ax1 - sw)
    y = min(max(pick[1], ay0), max(ay0, ay1 - sh))
    return (x, y, sw, sh)


def card_rect(item, size, bounds):
    """Where a card of this size goes on the display with these bounds: a note beside its point, an answer beside
    what it is about, or in the top-right corner when it is about nothing."""
    spec = item["spec"]
    ax, ay = item["place"]["anchor"][:2]
    if spec["shape"] != "answer":
        return place_card(size, (ax - 1, ay - 1, 2, 2), bounds, margin=8, top_inset=8)
    if not spec.get("nums") and not spec.get("el"):
        near = None
    elif item.get("on_element"):
        near = item["place"]["rect"]
    else:
        near = (ax, ay, 0, 0)
    return place_card(size, near, bounds)


def close_rect(item):
    """The close button of a drawing: its top-right corner."""
    p, shape = item["place"], item["spec"]["shape"]
    if shape in ("arrow", "line"):
        c = p["points"][0] if p["points"] else p["anchor"]
    elif shape in ("step", "label", "text"):
        c = (p["anchor"][0] + 14, p["anchor"][1] - 14)
    else:
        x, y, w, _ = p["rect"]
        c = (x + w, y)
    return (c[0] - CLOSE / 2, c[1] - CLOSE / 2, CLOSE, CLOSE)


def solids(item, bounds, measure):
    spec, a = item["spec"], item["place"]["anchor"]
    shape, text = spec["shape"], spec.get("text") or ""
    if shape == "step":
        out = [(a[0] - 13, a[1] - 13, 26, 26)]
        if text:
            at = label_anchor(item, bounds, measure)
            if spec.get("icon"):
                at = (at[0] + 9, at[1])
            out.append(label_rect(text, spec.get("icon"), at, measure))
        return out
    if shape == "label":
        return [label_rect(text, spec.get("icon"), a, measure)]
    if shape == "text":
        tw, th = measure(text, 15.0, 1000.0)
        return [(a[0], a[1] - th / 2, tw + MARK_SPAN, th)]
    if text:
        return [label_rect(text, None, label_anchor(item, bounds, measure), measure)]
    return []


def hit(p, items, cards, hover, t, bounds_fn, measure):
    """What is under p, topmost first: ("close"|"card"|"shape", id) or None. Cards take their whole card;
    shapes only their outline (a 12 pt band), label, badge or close button, so the inside of a box stays
    click-through for the app under it."""
    if hover:
        it = next((i for i in items if i["id"] == hover), None)
        if it is not None and it["spec"]["shape"] not in CARDS and contains(inset(close_rect(it), -3, -3), p):
            return ("close", hover)
    for it in reversed(items):
        if opacity(it, t) <= 0.3:
            continue
        if it["spec"]["shape"] in CARDS:
            r = cards.get(it["id"])
            if r is not None and contains(r, p):
                return ("card", it["id"])
            continue
        if any(contains(r, p) for r in solids(it, bounds_fn(it["place"]["anchor"]), measure)):
            return ("shape", it["id"])
        pts = path_points(it["spec"], it["place"])
        if pts and near_path(p, pts, max(12.0, line_width(it["spec"]) + 8)):
            return ("shape", it["id"])
    return None


# ---- secure fields (SecureFields.covers) --------------------------------------------------------------------
def covers(place_, shape, fields):
    """True when the drawing's ink would cover part of a password field."""
    if not fields or place_ is None:
        return False
    if shape in ("step", "label", "text", "card", "answer"):
        ax, ay = place_["anchor"]
        r = union((ax - 14, ay - 14, 28, 28), place_["rect"])
    else:
        r = inset(place_["rect"], -4, -4)
    return any(intersects(f, r) for f in fields)


# ---- the answer card's text (AnswerBlock) ---------------------------------------------------------------------
def answer_blocks(text):
    """A small Markdown subset: [("heading", level, text) | ("paragraph", text) | ("bullet", text) |
    ("numbered", n, text) | ("code", text) | ("rule",)]."""
    out, para, code = [], [], None

    def flush():
        if para:
            out.append(("paragraph", " ".join(para)))
            para.clear()

    for raw in str(text).replace("\r\n", "\n").split("\n"):
        line = raw.strip()
        if line.startswith("```"):
            if code is not None:
                out.append(("code", "\n".join(code)))
                code = None
            else:
                flush()
                code = []
            continue
        if code is not None:
            code.append(raw)
            continue
        if not line:
            flush()
            continue
        m = re.match(r"^(#{1,3})\s+", line)
        if m:
            flush()
            out.append(("heading", len(m.group(1)), line[m.end():]))
        elif line in ("---", "***"):
            flush()
            out.append(("rule",))
        elif re.match(r"^[-*•]\s+", line):
            flush()
            out.append(("bullet", re.sub(r"^[-*•]\s+", "", line)))
        elif re.match(r"^\d{1,3}[.)]\s+", line):
            flush()
            m = re.match(r"^(\d{1,3})[.)]\s+", line)
            out.append(("numbered", int(m.group(1)), line[m.end():]))
        else:
            para.append(line)
    if code is not None:
        out.append(("code", "\n".join(code)))
    flush()
    return out


def inline_runs(text):
    """Inline **bold**, *italic* and `code` as [(text, style)], style in plain|bold|italic|code. Links never
    survive: the brain already turned them into their plain text."""
    out = []
    for m in re.finditer(r"\*\*([^*]+)\*\*|`([^`]+)`|\*([^*]+)\*|([^*`]+|[*`])", str(text)):
        if m.group(1):
            out.append((m.group(1), "bold"))
        elif m.group(2):
            out.append((m.group(2), "code"))
        elif m.group(3):
            out.append((m.group(3), "italic"))
        else:
            out.append((m.group(4), "plain"))
    return out


# ---- notices (CompanionNotice.fit) ------------------------------------------------------------------------------
def fit(text, limit=NOTICE_LIMIT):
    """One line within limit characters: whole words, then an ellipsis. Never cut mid-word."""
    one = " ".join(str(text or "").split())
    if len(one) <= limit:
        return one
    out = ""
    for word in one.split(" "):
        nxt = word if not out else out + " " + word
        if len(nxt) > limit - 1:
            break
        out = nxt
    if not out:
        out = one[:limit - 1]   # one long word
    out = out.rstrip(",;:-")
    return out + "…"


# ---- bubble and confirmation timing (BuddyModel) ---------------------------------------------------------------------
SLOW = 0.45   # Theme.Duration.slow


def bubble_visible(text, style, start, t):
    """Characters shown: a reply types on at 22 ms a character (0.9 s at most); a transcript shows at once."""
    if style != "say":
        return len(text)
    per = min(0.022, 0.9 / max(1, len(text)))
    return min(len(text), max(0, int((t - start) / per)))


def bubble_fade_start(text, start):
    typed = min(0.9, 0.022 * len(text))
    return start + typed + 3 + 0.04 * len(text.split())


def bubble_opacity(text, style, start, t):
    if style != "say":
        return 1.0
    f = bubble_fade_start(text, start)
    return 1.0 if t < f else max(0.0, 1 - (t - f) / SLOW)


def bubble_expired(text, style, start, t):
    return style == "say" and t > bubble_fade_start(text, start) + SLOW


def confirm_wait(requested, limit):
    """The pill waits the shorter of what was asked and the setting; nonsense falls back to the 10 s cap."""
    def ok(v):
        return isinstance(v, (int, float)) and math.isfinite(v) and v > 0
    cap = float(limit) if ok(limit) else MAX_CONFIRM
    asked = float(requested) if ok(requested) else cap
    return max(1.0, min(asked, cap, MAX_CONFIRM))


def confirm_remaining(c, t):
    """Seconds left; hovering the pill pauses the countdown."""
    paused = c.get("paused_for", 0.0) + ((t - c["hover_start"]) if c.get("hover_start") is not None else 0.0)
    return max(0.0, c["total"] - (t - c["start"] - paused))


def confirm_hover(c, inside, t):
    if inside and c.get("hover_start") is None:
        c["hover_start"] = t
    elif not inside and c.get("hover_start") is not None:
        c["paused_for"] = c.get("paused_for", 0.0) + t - c["hover_start"]
        c["hover_start"] = None
    return c


# ---- the idle companion follows the pointer (BuddyModel.advance) ---------------------------------------------------
def follow_step(tip, vel, pointer, dt):
    """A critically damped spring toward pointer + REST_OFFSET. Returns (tip, velocity)."""
    tx, ty = pointer[0] + REST_OFFSET[0], pointer[1] + REST_OFFSET[1]
    k = 120.0
    damp = 2 * math.sqrt(k) * 0.72
    ax = k * (tx - tip[0]) - damp * vel[0]
    ay = k * (ty - tip[1]) - damp * vel[1]
    vx, vy = vel[0] + ax * dt, vel[1] + ay * dt
    return (tip[0] + vx * dt, tip[1] + vy * dt), (vx, vy)


def speed_factor(name):
    return SPEEDS.get(str(name or "normal").lower(), 1.0)


# ---- words for history and tool results (DrawWords) --------------------------------------------------------------
def done_words(spec):
    shape, text = spec["shape"], spec.get("text") or ""
    what = {"box": "Highlighted", "highlight": "Highlighted", "circle": "Circled", "ellipse": "Circled",
            "line": "Drew a line", "arrow": "Drew an arrow", "stroke": "Drew", "pen": "Drew", "marker": "Marked",
            "step": f"Showed step {spec.get('step') or 1}", "label": "Labelled", "text": "Labelled",
            "card": "Showed a note"}.get(shape)
    if shape == "erase":
        return "Erased a drawing"
    if shape == "answer":
        return "Answered"
    if not text or shape == "card":
        return what or shape
    return f'{what} "{text[:40]}"'
